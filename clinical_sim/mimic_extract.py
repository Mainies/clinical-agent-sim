"""Local MIMIC-IV table selection. No generated text or inferred clinical events."""
import hashlib
from pathlib import Path
import re

from .clinical_time import sql_clock

RULES = Path(__file__).resolve().parents[1] / 'config/mimic/infection-v1.json'
VITALS = '220045 220050 220051 220052 220179 220180 220181 220210 220277 223761 223762'.split()
STRICT = ('labs', 'medication_events', 'microbiology_results', 'icu_vitals')
CONTEXT = ('triage', 'ed_vitals_charttime_only', 'home_medications_charttime_only',
           'ed_phase_labs_available_by_cutoff')


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def token(kind, *parts):
    return hashlib.sha256(':'.join(('mimic-iv', kind, *parts)).encode()).hexdigest()


def file_version(path):
    # Reads can advance atime even when the bytes and metadata are unchanged.
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def attach(db, directory, names, sources):
    for name in names.split():
        files = [directory / (name + suffix) for suffix in ('.csv.gz', '.csv', '.parquet')]
        found = [p for p in files if p.is_file()]
        if len(found) != 1:
            raise ValueError(f'Expected exactly one CSV, CSV.gz or Parquet table for {name}')
        path = found[0].resolve()
        sources[name] = (path, file_version(path), checksum(path))
        if any(ch in str(path) for ch in '*?[]'):
            raise ValueError('Input paths must be literal paths without glob characters')
        if path.suffix == '.parquet':
            db.read_parquet(str(path)).create_view(name)
        else:
            db.read_csv(str(path), header=True, all_varchar=True, sample_size=20480,
                        quotechar='"', escapechar='"', delimiter=',').create_view(name)


def matches(version, code, title, rule):
    if version != rule['icd_version'] or (version == 10 and re.fullmatch(r'T[A-Z0-9]{5}S', code)):
        return False
    return ((code[:3] in rule['categories'] or code.startswith(tuple(rule['prefixes'])))
            and not code.startswith(tuple(rule['exclude_prefixes']))
            and (rule['title_contains'] or '').casefold() in (title or '').casefold())


def select(db, rules, limit, include=None, exclude=None):
    """Select first-listed codes, then apply the landmark and sample whole people."""
    db.execute('CREATE TEMP TABLE membership(subject VARCHAR PRIMARY KEY, allowed BOOLEAN)')
    members = [(s, True) for s in (include or ())] + [(s, False) for s in (exclude or ())]
    if members:
        db.executemany('INSERT INTO membership VALUES (?, ?)', members)
    db.execute('CREATE TEMP TABLE eligible_codes(version INTEGER, code VARCHAR)')
    if rules is not None:
        dictionary = db.execute('SELECT icd_version, icd_code, long_title FROM d_icd_diagnoses').fetchall()
        by_category = {}
        prefixes = []
        for rule in rules:
            for cat in rule['categories']:
                by_category.setdefault(cat, []).append(rule)
            if rule['prefixes']:
                prefixes.append(rule)
        matched = set()
        for version, raw, title in dictionary:
            code = raw.strip().upper().replace('.', '')
            if any(matches(int(version), code, title, r)
                   for r in by_category.get(code[:3], []) + prefixes):
                matched.add((int(version), code))
        if not matched:
            raise ValueError('No dictionary codes matched the screen')
        db.executemany('INSERT INTO eligible_codes VALUES (?,?)', sorted(matched))
    db.execute(f"""
        CREATE TEMP TABLE screened AS
        WITH first_codes AS (
            SELECT subject_id, hadm_id, count(*) AS n, bool_or(c.code IS NOT NULL) AS hit,
                   min(icd_version::VARCHAR || '/' || icd_code) AS first_code
            FROM diagnoses_icd d LEFT JOIN eligible_codes c
              ON d.icd_version::INTEGER=c.version AND upper(replace(trim(d.icd_code),'.',''))=c.code
            WHERE seq_num::INTEGER=1 GROUP BY subject_id,hadm_id
        ), base AS (
            SELECT a.subject_id,a.hadm_id,a.admission_type,trim(a.admittime::VARCHAR) AS admission_clock,
                   {sql_clock('a.admittime')} AS start_at,
                   start_at + INTERVAL '24 hours' AS cutoff, {sql_clock('a.dischtime')} AS discharged,
                   {sql_clock('a.deathtime')} AS died,
                   nullif(trim(a.deathtime::VARCHAR), '') IS NOT NULL AS has_death_clock, p.gender,
                   p.anchor_age::INT + year(start_at) - p.anchor_year::INT AS approximate_age,
                   p.anchor_age::INT >= 90 AS age_top_coded, f.n,f.hit,f.first_code,
                   p.subject_id IS NOT NULL AS linked
            FROM admissions a LEFT JOIN patients p USING(subject_id)
            LEFT JOIN first_codes f ON f.subject_id=a.subject_id AND f.hadm_id=a.hadm_id
        )
        SELECT *, CASE
          WHEN subject_id::VARCHAR IN (SELECT subject FROM membership WHERE NOT allowed)
            THEN 'excluded_patient'
          WHEN ? AND subject_id::VARCHAR NOT IN (SELECT subject FROM membership WHERE allowed)
            THEN 'outside_patient_list'
          WHEN NOT linked OR hadm_id IS NULL THEN 'missing_link'
          WHEN ? AND n>1 THEN 'ambiguous_first'
          WHEN ? AND NOT coalesce(hit,false) THEN 'outside_screen'
          WHEN start_at IS NULL OR discharged IS NULL OR discharged<start_at THEN 'invalid_interval'
          WHEN has_death_clock AND died IS NULL THEN 'uncertain_death_time'
          WHEN died<=cutoff THEN 'died_by_cutoff'
          WHEN discharged<cutoff THEN 'left_before_cutoff'
          ELSE 'eligible' END AS reason FROM base
    """, [include is not None, rules is not None, rules is not None])
    db.execute("""CREATE TEMP TABLE cohort AS SELECT * FROM screened WHERE reason='eligible'
                  QUALIFY dense_rank() OVER (ORDER BY md5(subject_id::VARCHAR),subject_id)<=?""",
               [limit if limit is not None else 2**63-1])
    db.execute('CREATE UNIQUE INDEX unique_admission ON cohort(hadm_id)')
    return dict(db.execute('SELECT reason,count(*) FROM screened GROUP BY reason').fetchall())


def link_ed(db, enabled):
    if not enabled:
        db.execute('CREATE TEMP TABLE visits AS SELECT *,NULL::TIMESTAMP AS arrival FROM cohort')
        return
    db.execute(f"""
        CREATE TEMP TABLE linked_ed AS
        WITH times AS (
            SELECT c.hadm_id,c.start_at,c.cutoff,e.stay_id,
                   trim(e.intime::VARCHAR) AS arrival_clock,
                   {sql_clock('e.intime')} AS arrival,{sql_clock('e.outtime')} AS departure
            FROM cohort c JOIN edstays e ON c.subject_id=e.subject_id AND c.hadm_id=e.hadm_id
        ), eligible AS (
            SELECT *, CASE
                WHEN arrival IS NULL OR departure IS NULL OR departure<arrival THEN 'uncertain'
                WHEN arrival>start_at OR departure>cutoff THEN 'outside_stay'
            END AS exclusion FROM times
        )
        SELECT *, coalesce(exclusion, CASE WHEN row_number() OVER (
            PARTITION BY hadm_id,exclusion ORDER BY arrival DESC,stay_id
        )=1 THEN 'selected' ELSE 'superseded' END) AS bucket FROM eligible
    """)
    db.execute("""INSERT INTO clock_counts
                  SELECT hadm_id,'edstays',bucket,count(*) FROM linked_ed GROUP BY hadm_id,bucket""")
    db.execute("""
        CREATE TEMP TABLE visits AS
        SELECT c.*,e.stay_id,e.arrival_clock,e.arrival,e.departure
        FROM cohort c LEFT JOIN linked_ed e ON c.hadm_id=e.hadm_id AND e.bucket='selected'
    """)


def timed(db, section, table, fields, joins='', where='true'):
    # Only allowlisted fields enter the row. Classify before projecting to relative hours.
    first, second = ('administration_hour', 'documentation_hour') if section == 'medication_events' else (
        'observed_hour', 'available_hour')
    early = ("WHEN observed>=arrival AND observed<start_at THEN 'ed_phase_labs_available_by_cutoff'"
             if section == 'labs' else '')
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE batch AS
        WITH linked AS (
          SELECT c.hadm_id,c.start_at,c.cutoff,c.arrival,
                 trim(e.charttime::VARCHAR) AS event_clock,trim(e.storetime::VARCHAR) AS stored_clock,
                 {sql_clock('e.charttime')} AS observed,{sql_clock('e.storetime')} AS available,{fields}
          FROM {table} e JOIN visits c ON e.subject_id=c.subject_id AND e.hadm_id=c.hadm_id
          {joins} WHERE {where}
        )
        SELECT hadm_id, CASE
          WHEN observed IS NULL OR available IS NULL OR available<observed THEN 'uncertain'
          WHEN observed>cutoff THEN 'future_event'
          WHEN available>cutoff THEN 'late_record'
          {early}
          WHEN observed<start_at THEN 'before_admission'
          ELSE '{section}' END AS bucket,
          (epoch_us(observed)-epoch_us(start_at))/3600000000.0 AS {first},
          (epoch_us(available)-epoch_us(start_at))/3600000000.0 AS {second},
          * EXCLUDE(hadm_id,start_at,cutoff,arrival,observed,available)
        FROM linked
    """)
    db.execute("""INSERT INTO clock_counts
                  SELECT hadm_id,?,bucket,count(*) FROM batch GROUP BY hadm_id,bucket""", [section])
    counts = dict(db.execute('SELECT bucket,count(*) FROM batch GROUP BY bucket').fetchall())
    # Field names come only from the explicit projections above.
    names = [col[0] for col in db.execute('SELECT * FROM batch LIMIT 0').description][2:]
    fields = ','.join(f'"{name}" := "{name}"' for name in names)
    db.execute(f"""INSERT INTO events SELECT hadm_id,bucket,to_json(struct_pack({fields}))
                   FROM batch WHERE bucket IN (?, 'ed_phase_labs_available_by_cutoff')""", [section])
    return counts


def extract(db, icu, ed):
    # A one-to-many dictionary join would inflate both the event and audit counts.
    for table in (['d_labitems', 'd_items'] if icu else ['d_labitems']):
        if db.execute(f'SELECT 1 FROM {table} WHERE itemid IS NOT NULL '
                      'GROUP BY itemid HAVING count(*) > 1 LIMIT 1').fetchone():
            raise ValueError(f'Duplicate itemid in {table}')
    db.execute('CREATE TEMP TABLE clock_counts(hadm_id VARCHAR, stream VARCHAR, bucket VARCHAR, n BIGINT)')
    link_ed(db, ed)
    db.execute('CREATE TEMP TABLE events(hadm_id VARCHAR, section VARCHAR, payload VARCHAR)')
    audit = {}
    audit['labs'] = timed(db, 'labs', 'labevents', """
        e.labevent_id AS source_event_id,e.itemid::VARCHAR AS itemid,d.label,d.fluid,
        e.value,e.valuenum,e.valueuom AS unit,e.ref_range_lower,e.ref_range_upper,e.flag,e.comments""",
        'LEFT JOIN d_labitems d ON d.itemid=e.itemid')
    audit['medication_events'] = timed(db, 'medication_events', 'emar',
                                       'e.medication,e.event_txt')
    audit['microbiology_results'] = timed(db, 'microbiology_results', 'microbiologyevents', """
        e.microevent_id AS source_event_id,e.micro_specimen_id,e.spec_type_desc,e.test_name,
        e.org_name,e.ab_name,e.interpretation,e.quantity,e.comments""")
    if icu:
        audit['icu_vitals'] = timed(db, 'icu_vitals', 'chartevents',
            'e.itemid::VARCHAR AS itemid,d.label,e.value,e.valuenum,e.valueuom AS unit',
            'LEFT JOIN d_items d ON e.itemid=d.itemid', f'e.itemid IN {tuple(VITALS)}')
    if ed:
        vital = 'e.temperature,e.heartrate,e.resprate,e.o2sat,e.sbp,e.dbp'
        for section, table, fields in [
            ('triage', 'triage', 'e.chiefcomplaint,e.acuity,e.pain,' + vital),
            ('ed_vitals_charttime_only', 'vitalsign', vital),
            ('home_medications_charttime_only', 'medrecon', 'e.name'),
        ]:
            triage = section == 'triage'
            clock = 'c.arrival' if triage else sql_clock('e.charttime')
            original = 'c.arrival_clock' if triage else 'trim(e.charttime::VARCHAR)'
            key = 'arrival_hour' if triage else 'chart_hour'
            db.execute(f"""
                CREATE OR REPLACE TEMP TABLE ed_batch AS
                SELECT c.hadm_id,
                    CASE WHEN observed IS NULL THEN 'uncertain'
                         WHEN observed BETWEEN c.arrival AND c.departure THEN '{section}'
                         ELSE 'outside_stay' END AS bucket,
                    to_json(payload) AS payload
                FROM visits c JOIN {table} e ON c.subject_id=e.subject_id AND c.stay_id=e.stay_id,
                LATERAL (SELECT {clock} AS observed) t,
                LATERAL (SELECT (epoch_us(observed)-epoch_us(c.start_at))/3600000000.0 AS {key},
                                {original} AS event_clock,{fields}) payload
            """)
            db.execute("""INSERT INTO clock_counts
                          SELECT hadm_id,?,bucket,count(*) FROM ed_batch GROUP BY hadm_id,bucket""", [section])
            db.execute('INSERT INTO events SELECT * FROM ed_batch WHERE bucket=?', [section])
            audit[section] = dict(db.execute('SELECT bucket,count(*) FROM ed_batch GROUP BY bucket').fetchall())
    return audit
