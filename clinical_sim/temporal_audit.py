"""Offline MIMIC demo timing audit. Only aggregate statistics leave this process.

Run with the trusted MIMIC workbench interpreter (DuckDB and pandas).
No chart writes, model calls, record exports or retrospective review packets.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

from .mimic import EXT

STRICT = ('labs', 'icu_vitals', 'medication_events', 'microbiology_results')
ED_LABS = 'ed_phase_labs_available_by_cutoff'
WEAK = ('triage', 'ed_vitals_charttime_only', 'home_medications_charttime_only')
LANDMARKS = (0, 6, 12, 24, 48, 72)
TABLES = dict(labs='hosp.labevents', icu_vitals='icu.chartevents',
              medication_events='hosp.emar', microbiology_results='hosp.microbiologyevents')


def read(path):
    return json.loads(path.read_text())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(path, expected):
    with path.open('rb') as stream:
        check(hashlib.file_digest(stream, 'sha256').hexdigest() == expected, 'Changed input ' + path.name)


def rows(db, sql):
    cursor = db.execute(sql)
    keys = [d[0] for d in cursor.description]
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def load_raw(db, work, manifest):
    # Match the historical source manifest by relative suffix so relocated copies work.
    base = work / 'data/mimic-iv-demo-2.2'
    ed = work / 'data/mimic-iv-ed-demo-2.2/raw'
    def pinned(path):
        suffix = '/' + str(path.relative_to(work))
        hashes = [s['sha256'] for s in manifest['sources'] if s['path'].endswith(suffix)]
        check(len(hashes) == 1, 'Missing or ambiguous source pin')
        verify(path, hashes[0])
    for name in ('assessment', 'screening', 'enrichment'):
        pinned(work / 'src/mimic_local' / (name + '.py'))
    pinned(base / 'build.json')
    pinned(ed / 'SHA256SUMS.txt')
    pinned(work / 'config/id_screen_rules.json')
    sys.path.insert(0, str(work / 'src'))
    from mimic_local.assessment import prepare_assessment, VITAL_ITEMS
    from mimic_local.enrichment import attach_ed_demo, prepare_enrichment
    from mimic_local.screening import prepare_screen
    build = read(base / 'build.json')
    check((build['slug'], build['version']) == ('mimic-iv-demo', '2.2'), 'Unexpected source')
    for module in ('hosp', 'icu'):
        db.execute('CREATE SCHEMA ' + module)
    for name, info in build['tables'].items():
        path = base / info['source']
        verify(path, info['source_sha256'])
        # Read original compressed CSV, retaining string identifiers and nulls.
        db.read_csv(str(path), header=True, all_varchar=True, sample_size=-1).create('source_csv')
        db.execute(f'CREATE TABLE {name} AS FROM source_csv')
        db.execute('DROP TABLE source_csv')
        check(db.execute(f'SELECT count(*) FROM {name}').fetchone()[0] == info['rows'], 'Raw row count changed')
    attach_ed_demo(db, ed)
    prepare_screen(db, read(work / 'config/id_screen_rules.json'))
    prepare_assessment(db)
    prepare_enrichment(db)
    db.execute("""CREATE TEMP TABLE cohort AS
        SELECT c.*, 'case-' || lpad(row_number() over(order by c.hadm_id)::varchar,3,'0') AS packet
        FROM assessment_cases c JOIN screen_admissions s USING(subject_id,hadm_id)
        WHERE s.infection_first AND s.eligibility='eligible'""")
    ids = rows(db, 'SELECT packet,subject_id FROM cohort ORDER BY packet')
    check(len(ids) == len(manifest['cases']), 'Cohort size changed')
    for row, case in zip(ids, manifest['cases']):
        cluster = hashlib.sha256(('mimic-demo-2.2:' + row['subject_id']).encode()).hexdigest()[:16]
        check((row['packet'], cluster) == (case['id'], case['patient_cluster']), 'Admission linkage changed')
    return ','.join("'" + x + "'" for x in VITAL_ITEMS)


def inventory(db):
    """Count populated clocks on exactly linked rows, before extraction filters."""
    result = {}
    for schema, name in db.execute("""SELECT table_schema,table_name FROM information_schema.tables
                                    WHERE table_schema IN ('hosp','icu','ed') ORDER BY 1,2""").fetchall():
        table = schema + '.' + name
        columns = [r[0] for r in db.execute('DESCRIBE ' + table).fetchall()]
        clocks = [k for k in columns if 'time' in k or 'date' in k]
        if 'hadm_id' in columns and 'subject_id' in columns:
            join = 'JOIN cohort c USING(subject_id,hadm_id)'
        elif schema == 'ed' and 'stay_id' in columns:
            join = 'JOIN ed.edstays s USING(subject_id,stay_id) JOIN cohort c USING(subject_id,hadm_id)'
        else:
            continue
        fields = ''.join(f',count(e.{k}) AS {k}' for k in clocks)
        result[table] = rows(db, f'SELECT count(*) AS n,count(distinct c.case_id) AS admissions{fields} FROM {table} e {join}')[0]
    return result


def bucket(event, stored, numeric=True):
    if event is None:
        return 'missing_event'
    if event < 0:
        return 'pre'
    if event > 86400:
        return 'after'
    if stored is None:
        return 'missing_store'
    if stored < event:
        return 'reversed'
    if stored > 86400:
        return 'late'
    return 'included' if numeric else 'non_numeric'


def seconds(hour):
    if hour is None:
        return None
    value = hour * 3600
    check(abs(value - round(value)) < 1e-7, 'Unexpected subsecond offset')
    return round(value)


def key(section, packet, row):
    event = next(row[k] for k in ('observed_hour','administration_hour','chart_hour','arrival_hour') if k in row)
    stored = row.get('available_hour', row.get('documentation_hour'))
    if section in ('labs', 'microbiology_results'):
        identity = (str(row['source_event_id']),)
    elif section in ('icu_vitals', ED_LABS):
        identity = (str(row['itemid']), float(row['value']), row['unit'])
    elif section == 'medication_events':
        identity = (row['medication'], row['event_txt'])
    elif section == 'home_medications_charttime_only':
        identity = (row['name'],)
    else:
        identity = tuple(sorted((k,v) for k,v in row.items() if not k.endswith('_hour')))
    return packet, seconds(event), seconds(stored), identity


def inspect_bundle(packet, visible, bundle, projected, stats):
    expected = {'/strict_24h_evidence/case': visible['strict_24h_evidence']['case']}
    for section in (*STRICT, ED_LABS, *WEAK):
        group = 'strict_24h_evidence' if section in STRICT else 'supplementary_context'
        for i, row in enumerate(visible[group][section]):
            expected[f'/{group}/{section}/{i}'] = row
    encounters = 0
    for entry in bundle['entry']:
        r = entry['resource']
        ext = {x['url'][len(EXT):]: x for x in r.get('extension', []) if x['url'].startswith(EXT)}
        check(len(ext) == sum(x['url'].startswith(EXT) for x in r.get('extension', [])), 'Duplicate local extension')
        native = any(r.get(k) for k in ('effectiveDateTime','effectiveInstant','issued','dateAsserted'))
        native |= any(r.get(k, {}).get(bound) is not None for k in ('period','effectivePeriod','effectiveTiming') for bound in ('start','end'))
        stats['native_clocks'] += int(native)
        if r['resourceType'] == 'Encounter':
            encounters += 1
            check(ext['cutoff-hour']['valueDecimal'] == 24, 'Wrong landmark')
            continue
        pointer = ext['source-pointer']['valueString']
        original = expected.pop(pointer)
        check(json.loads(ext['source-row']['valueString']) == original, 'Source-row mismatch')
        if pointer.endswith('/case'):
            continue
        section = pointer.split('/')[2]
        check(ext['time-assurance']['valueString'], 'Missing timing assurance')
        item = key(section, packet, original)
        for field, value in zip(('observed-hour','available-hour'), item[1:3]):
            actual = ext.get(field, {}).get('valueDecimal')
            check(seconds(actual) == value, 'Incorrect or missing FHIR time')
            stats[field] += int(actual is not None)
        if section == 'medication_events':
            nested = [e['valueDecimal'] for e in r['effectivePeriod']['extension'] if e['url'] == EXT+'observed-hour']
            check(list(map(seconds,nested)) == [item[1]], 'Inconsistent medication time')
        projected[section][item] += 1
    check(not expected and encounters == 1, 'Missing projection or encounter')
    stats['resources'] += len(bundle['entry'])


def published(screen, manifest, ehr, fhir_base=None):
    by_hash = {}
    for item in read(ehr/'cohort.json')['cases']:
        path = ehr/item['bundle']
        meta = read(path.with_name('manifest.json'))
        if meta['converter'] != 'mimic-frozen-packet/0.3-original-data':
            continue
        verify(path, item['bundle_sha256'])
        check(item['bundle_sha256'] == meta['bundle_sha256'], 'Bundle manifest mismatch')
        digest = meta['source_visible_sha256']
        check(digest not in by_hash, 'Duplicate packet')
        by_hash[digest] = path
    projected, stats = defaultdict(Counter), Counter()
    for case in manifest['cases']:
        path = screen/case['id']/'visible.json'
        verify(path, case['visible_sha256'])
        bundle = read(by_hash.pop(case['visible_sha256']))
        inspect_bundle(case['id'], read(path), bundle, projected, stats)
        if fhir_base:
            from .fhir_access import FhirAccess
            access = FhirAccess(bundle, fhir_base)
            live = access.chart()['resources']
            for resource in live:
                expected = access.expected[resource['resourceType'] + '/' + resource['id']]
                check(resource.get('extension') == expected.get('extension'), 'Live extension mismatch')
            stats['live_resources_verified'] += len(live)
    check(not by_hash, 'Unexpected extra MIMIC charts')
    return projected, stats


def summary(items):
    return dict(rows=len(items), admissions=len({x[0] for x in items}))


def strict_audit(db, vitals, projected):
    details = {
        'labs': 'e.labevent_id AS source_event_id',
        'microbiology_results': 'e.microevent_id AS source_event_id',
        'medication_events': 'e.medication,e.event_txt',
        'icu_vitals': 'e.itemid,try_cast(e.valuenum AS DOUBLE) AS value,e.valueuom AS unit',
    }
    result, timed = {}, defaultdict(list)
    for section, table in TABLES.items():
        where = f'WHERE e.itemid IN ({vitals})' if section == 'icu_vitals' else ''
        data = rows(db, f"""SELECT c.packet,epoch(e.charttime::timestamp-c.admittime) AS t,
            epoch(e.storetime::timestamp-c.admittime) AS a,{details[section]}
            FROM {table} e JOIN cohort c USING(subject_id,hadm_id) {where}""")
        import math
        reasons, retained = Counter(), Counter()
        for row in data:
            t, a = row['t'], row['a']
            numeric = section != 'icu_vitals' or (row['value'] is not None and math.isfinite(row['value']))
            reason = bucket(t, a, numeric)
            reasons[reason] += 1
            if reason == 'included':
                retained[key(section, row['packet'], dict(row, observed_hour=t/3600, available_hour=a/3600))] += 1
            if numeric and t is not None and t >= 0 and a is not None and a >= t:
                timed[section].append((row['packet'], t, a))
        check(retained == projected[section], 'Raw clock mismatch in ' + section)
        result[section] = dict(raw=len(data), reasons=reasons,
            full_stay_reversed=sum(r['a'] is not None and r['t'] is not None and r['a'] < r['t'] for r in data))
    return result, timed


def ed_audit(db, projected):
    for section, view in zip((*WEAK, ED_LABS), ('triage','ed_vitals','home_medications','ed_labs')):
        data = rows(db, f'SELECT c.packet,v.* EXCLUDE(case_id) FROM review_{view} v JOIN cohort c USING(case_id)')
        expected = Counter(key(section, r['packet'], {k:v for k,v in r.items() if k != 'packet'}) for r in data)
        check(expected == projected[section], 'ED timing mismatch in ' + section)
    result = rows(db, """SELECT count(*) AS linked, count(*) FILTER (WHERE ed_outtime>c.admittime) AS exit_after_admit,
        median(epoch(c.admittime-ed_intime)/3600) AS median_arrival_lead_hours
        FROM review_ed_links e JOIN cohort c USING(case_id)""")[0]
    result['home_before_distinct'] = db.execute("""SELECT count(*) FROM ed.medrecon e
        JOIN review_ed_links l USING(subject_id,stay_id) JOIN cohort c USING(case_id)
        WHERE e.charttime::timestamp BETWEEN l.ed_intime AND l.cutoff""").fetchone()[0]
    result['lab_window'] = rows(db, """SELECT count(*) AS pre_admission_in_ed_window,
        count(*) FILTER (WHERE e.storetime::timestamp BETWEEN e.charttime::timestamp AND c.cutoff) AS paired_by_24,
        count(*) FILTER (WHERE e.storetime::timestamp>c.cutoff) AS later,
        count(*) FILTER (WHERE e.storetime::timestamp IS NULL OR e.storetime::timestamp<e.charttime::timestamp) AS uncertain
        FROM hosp.labevents e JOIN review_ed_links l USING(subject_id,hadm_id)
        JOIN cohort c ON c.case_id=l.case_id
        WHERE e.charttime::timestamp>=l.ed_intime AND e.charttime::timestamp<c.admittime""")[0]
    result['ed_exit_after_landmark'] = {h: db.execute(f'''
        SELECT count(*) FROM review_ed_links e JOIN cohort c USING(case_id)
        WHERE e.ed_outtime>c.admittime+INTERVAL '{h} hours' ''').fetchone()[0] for h in LANDMARKS if h<=24}
    return result


def delay(items):
    mins = sorted((a-t)/60 for _,t,a in items)
    import math
    return dict(**summary(items), median_minutes=round(median(mins),2),
                p90_minutes=round(mins[math.ceil(.9*len(mins))-1],2),
                zero_lag=mins.count(0), over_six_hours=sum(x>360 for x in mins))


def landmark(items, hours):
    cutoff = hours*3600
    visible = [r for r in items if r[2] <= cutoff]
    premature = [r for r in items if r[1] <= cutoff < r[2]]
    counts = Counter(r[0] for r in visible)
    return dict(visible=summary(visible), premature=summary(premature),
                median_rows_nonempty=median(counts.values()) if counts else None)


def linkage(db):
    """Sensitivity analysis only. Never assign a lab by subject and time."""
    db.execute("""CREATE TEMP TABLE candidates AS
        SELECT c.packet, e.labevent_id,
            CASE WHEN e.hadm_id IS NULL THEN 'unassigned'
                 WHEN e.hadm_id=c.hadm_id THEN 'exact' ELSE 'different_admission' END AS link,
            e.storetime::timestamp BETWEEN e.charttime::timestamp AND c.admittime AS by_admit,
            e.storetime::timestamp BETWEEN e.charttime::timestamp AND c.cutoff AS by_day,
            isfinite(try_cast(e.valuenum AS DOUBLE)) AS numeric_value
        FROM review_ed_links l JOIN cohort c USING(case_id)
        JOIN hosp.labevents e ON e.subject_id=c.subject_id
        WHERE e.charttime::timestamp>=l.ed_intime AND e.charttime::timestamp<c.admittime""")
    groups = rows(db, """SELECT link,count(*) AS candidate_pairs,count(distinct packet) AS admissions,
        count(*) FILTER(WHERE by_admit) AS known_at_admit,
        count(distinct packet) FILTER(WHERE by_admit) AS admissions_at_admit,
        count(*) FILTER(WHERE by_day) AS known_by_day,
        count(*) FILTER(WHERE by_admit AND numeric_value) AS numeric_at_admit,
        count(distinct packet) FILTER(WHERE by_admit AND numeric_value) AS numeric_admissions_at_admit
        FROM candidates GROUP BY link ORDER BY link""")
    potential = rows(db, """SELECT count(distinct packet) AS admissions,count(*) AS candidate_pairs,
        count(distinct labevent_id) AS unique_lab_rows FROM candidates
        WHERE link IN ('exact','unassigned') AND by_admit""")[0]
    return dict(groups=groups, exploratory_union_at_admission=potential)


def still_admitted(db):
    return {h:{r[0] for r in db.execute(f"""SELECT c.packet FROM cohort c
        JOIN hosp.admissions a USING(subject_id,hadm_id)
        WHERE a.dischtime::timestamp>=c.admittime+INTERVAL '{h} hours'
        AND (a.deathtime IS NULL OR a.deathtime::timestamp>c.admittime+INTERVAL '{h} hours')""").fetchall()}
        for h in LANDMARKS}


def additional(db, vitals):
    # A timestamp in this window does not establish availability of other row fields.
    clocks = {'hosp.poe':'ordertime','hosp.prescriptions':'starttime','hosp.pharmacy':'entertime',
              'hosp.transfers':'intime','hosp.services':'transfertime','icu.icustays':'intime',
              'icu.inputevents':'starttime','icu.outputevents':'charttime','icu.procedureevents':'starttime',
              'icu.chartevents':'charttime','icu.datetimeevents':'charttime','icu.ingredientevents':'starttime',
              'hosp.emar':'scheduletime'}
    out = {}
    for table, clock in clocks.items():
        extra = f' AND e.itemid NOT IN ({vitals})' if table == 'icu.chartevents' else ''
        out[table] = dict(clock=clock, **rows(db, f"""SELECT count(*) AS n,count(distinct c.packet) AS admissions
            FROM {table} e JOIN cohort c USING(subject_id,hadm_id)
            WHERE e.{clock}::timestamp BETWEEN c.admittime AND c.cutoff {extra}""")[0])
    return out


def audit(work, screen, ehr, fhir_base=None):
    import duckdb
    manifest = read(screen/'manifest.private.json')
    projected, stats = published(screen, manifest, ehr, fhir_base)
    with duckdb.connect(config={'threads':2, 'memory_limit':'2GB', 'autoinstall_known_extensions':'false',
                                'autoload_known_extensions':'false'}) as db:
        vitals = load_raw(db, work, manifest)
        flow, timed = strict_audit(db, vitals, projected)
        ed = ed_audit(db, projected)
        ed['linkage_sensitivity'] = linkage(db)
        inpatient = still_admitted(db)
        raw, extra = inventory(db), additional(db, vitals)
    retained = {k:[x[:3] for x in v.elements()] for k,v in projected.items()}
    paired = [r for k in (*STRICT,ED_LABS) for r in retained[k]]
    weak = [r for k in WEAK for r in retained[k]]
    strict = [r for k in STRICT for r in timed[k]]
    stats = dict(stats)
    stats['same_store_second_groups'] = sum(n>1 for n in Counter((p,a) for p,t,a in paired).values())
    stats['paired_rows_with_subminute_offset'] = sum(bool(t%60 or a%60) for p,t,a in paired)
    stats['same_store_second_rows'] = sum(n for n in Counter((p,a) for p,t,a in paired).values() if n>1)
    stats.update(paired=summary(paired), weak=summary(weak),
                 strict=summary([r for r in strict if r[2]<=86400]),
                 duplicate_match_excess={k:v.total()-len(v) for k,v in projected.items()})
    inpatient_summary = {}
    for h, eligible in inpatient.items():
        seen = [(p,t,a) for p,t,a in strict if p in eligible and a<=h*3600]
        recent = [r for r in seen if r[2]>(h-24)*3600]
        inpatient_summary[h] = dict(eligible=len(eligible), cumulative=summary(seen),
                                    stored_last_24h=summary(recent))
    return dict(version=2, inpatient=inpatient_summary, duckdb=duckdb.__version__, admissions=manifest['admissions'],
                patients=manifest['unique_patients'], inventory=raw, strict_flow=flow, ed=ed,
                additional_first_day=extra, verified_fhir=stats,
                sections={k:summary(v) for k,v in retained.items()},
                retained_lags={k:delay(retained[k]) for k in (*STRICT,ED_LABS)},
                frozen_landmarks={h:dict(**landmark(paired,h), weak_proxy=summary([r for r in weak if r[1]<=h*3600]))
                                  for h in LANDMARKS if h<=24},
                raw_landmarks={h:{k:landmark(v,h) for k,v in dict(timed,total=strict).items()} for h in LANDMARKS})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbench', required=True, type=Path)
    parser.add_argument('--screen', type=Path, default=Path('outputs/mimic-id-screen/v0.2'))
    parser.add_argument('--ehr', type=Path, default=Path('outputs/ehr-fhir-r4/v0.1-source-only'))
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--fhir-base', help='Also compare every registered MIMIC resource on loopback HAPI')
    args = parser.parse_args()
    report = audit(args.workbench.resolve(), args.screen, args.ehr, args.fhir_base)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as f:
        json.dump(report,f,indent=2)
        f.write('\n')
    print('Verified raw timing, packet rows and registered FHIR for', report['admissions'], 'admissions')


if __name__ == '__main__':
    main()
