"""Build a local, development-only EHR release from MIMIC-IV. Never invokes a model."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import tempfile

from . import clinical_time, mimic_quality, mimic, mimic_extract as raw
from .convert import write_json
from .snapshot import load_snapshot
from . import view_eval as evaluation

VERSION = 'mimic-local-v2'


def cases(db):
    """Stream one admission at a time, including eligible admissions without results."""
    cursor = db.execute("""
        SELECT c.subject_id::VARCHAR,c.hadm_id::VARCHAR,c.first_code,c.gender,c.approximate_age,
               c.age_top_coded,c.admission_type,c.admission_clock::VARCHAR,e.section,e.payload
        FROM cohort c LEFT JOIN events e ON c.hadm_id::VARCHAR=e.hadm_id
        ORDER BY c.hadm_id::VARCHAR,e.section,e.payload
    """)
    current = None
    while (row := cursor.fetchone()) is not None:
        subject, admission, code, gender, age, capped, kind, clock, section, payload = row
        if current != admission:
            if current is not None:
                yield private, strict, context
            current = admission
            private = dict(patient_group=raw.token('patient', subject), subject_id=subject,
                           hadm_id=admission, first_code=code)
            strict = dict(cutoff_hours_after_hospital_admission=24,
                          case=dict(gender=gender, approximate_age=age, age_top_coded=capped,
                                    admission_type=kind, admission_clock=clock), **{k: [] for k in raw.STRICT})
            context = {k: [] for k in raw.CONTEXT}
        if section:
            (strict if section in strict else context)[section].append(json.loads(payload))
    if current is not None:
        yield private, strict, context


def chart(root, release, private, strict, context, modules, counts):
    # Use numeric surrogate names for the existing batch R4 validator.
    key = raw.token('snapshot', VERSION, ','.join(modules), release, private['subject_id'], private['hadm_id'])
    name = 'case-' + str(int(key[:16], 16))
    folder = root / name
    (folder / 'private').mkdir(parents=True)
    packet = dict(strict_24h_evidence=strict, supplementary_context=context)
    source = folder / 'private/visible.json'
    write_json(source, packet)
    bundle, ledger, patient, encounter = mimic.convert(packet, name)
    quality = folder / 'private/quality.json'
    write_json(quality, mimic_quality.report(packet, bundle, ledger, modules, counts))
    private['quality_sha256'] = raw.checksum(quality)
    path = folder / 'bundle.json'
    write_json(path, bundle)
    pin = raw.checksum(path)
    write_json(folder / 'private/projection.json', dict(source='private/visible.json',
               sha256=raw.checksum(source), patient_cluster=private['patient_group'], ledger=ledger))
    write_json(folder / 'manifest.json', dict(
        converter=VERSION, fhir_version='4.0.1', bundle_sha256=pin, patient_reference=patient,
        encounter_reference=encounter, clinical_validation=False,
        chart_only=True, clock_policy=clinical_time.CALENDAR_POLICY,
        coverage_policy='Selected structured fields from ' + ', '.join(modules)
                        + '. ICU observations cover selected items only. No inference from absent rows.',
        temporal_policy='Admission +24 hours inclusive. Event and storage must both be known and ordered. '
                        'Storage is an availability proxy. Linked ED context may precede admission. '
                        'ED triage uses arrival as proxy. ED chart-only times do not prove availability.',
        documentation_policy='Structured source rows only. No narrative notes. Included modules: '
                             + ', '.join(modules) + '. Missing rows do not establish absence.',
        ed_unit_policy='No ED unit inference.', task_policy='Read-only fixed snapshot.'))
    private.update(chart=name, counts={k: len(rows) for k, rows in {**strict, **context}.items()
                                      if isinstance(rows, list)})
    return dict(id=name, label='Admission ' + name[5:13], bundle=f'{name}/bundle.json', bundle_sha256=pin,
                manifest_sha256=raw.checksum(folder / 'manifest.json'), chart_only=True)


def questions(root, catalog, ed):
    """Reuse the existing view tasks and trace reviewer. Empty inventories are valid controls."""
    design = evaluation.read(evaluation.ROOT / 'config/evals/v2/design.json')
    out = root / 'evaluation'
    out.mkdir()
    items, references, snapshots = [], {}, {}
    tasks = ['presentation', 'medication_administration'] if ed else ['medication_administration']
    for entry in catalog:
        name = entry['id']
        access, pin = load_snapshot(root / entry['bundle'], evaluation.mimic_base(), entry['bundle_sha256'], entry=entry)
        snapshots[name] = evaluation.snapshot_pin(access, pin)
        targets = evaluation.independent_references(name, access.expected)
        for task in tasks:
            identity = name + '.' + task
            items.append(dict(id=identity, chart=name, task=task, question=design[task]['question']))
            target = targets[task]
            target['source_fields'] = {ref: evaluation.reference_fields(access.expected[ref])
                                       for ref in target['inventory']}
            references[identity] = dict(**target, checks=design[task]['checks'])
    return evaluation.save_release(out, 'mimic', items, references, snapshots,
                                   cohort_sha256=raw.checksum(root / 'cohort.json'))


def subjects(path):
    if path is None:
        return None
    ids = {line.strip() for line in path.read_text().splitlines() if line.strip()}
    if not ids or not all(s.isascii() and s.isdecimal() for s in ids):
        raise ValueError('Supply one numeric subject_id per line, without a header')
    return ids


def build(args):
    import duckdb
    if args.limit_patients is not None and args.limit_patients < 1:
        raise ValueError('Patient limit must be positive')
    out = args.out.resolve()
    if out.exists():
        raise ValueError('Choose a new output directory')
    out.parent.mkdir(parents=True, exist_ok=True)
    sources = {}
    modules = ['hosp'] + [k for k in ('icu', 'ed') if getattr(args, k)]
    rules = evaluation.read(args.rules) if args.screen == 'infection' else None
    include, exclude = subjects(args.subjects), subjects(args.exclude_subjects)
    if (include or set()) & (exclude or set()):
        raise ValueError('Patient inclusion and exclusion lists overlap')
    catalog, linkage = [], []
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='.mimic-') as staging:
        root = Path(staging)
        with tempfile.TemporaryDirectory(dir=root) as scratch, closing(duckdb.connect(config={
            'memory_limit': '2GB', 'threads': 2, 'temp_directory': scratch,
            'autoinstall_known_extensions': 'false', 'autoload_known_extensions': 'false',
        })) as db:
            raw.attach(db, args.hosp, 'admissions patients diagnoses_icd d_icd_diagnoses', sources)
            funnel = raw.select(db, rules, args.limit_patients, include, exclude)
            people, admissions = db.execute('SELECT count(DISTINCT subject_id),count(*) FROM cohort').fetchone()
            summary = dict(screen=funnel, patients=people, admissions=admissions)
            if args.screen_only:
                return summary
            if not admissions:
                raise ValueError('No eligible admissions')
            raw.attach(db, args.hosp, 'labevents d_labitems emar microbiologyevents', sources)
            if args.icu:
                raw.attach(db, args.icu, 'chartevents d_items', sources)
            if args.ed:
                raw.attach(db, args.ed, 'edstays triage vitalsign medrecon', sources)
            audit = raw.extract(db, args.icu, args.ed)
            counts = mimic_quality.by_admission(db)
            for private, strict, context in cases(db):
                catalog.append(chart(root, args.release, private, strict, context, modules,
                                     counts.pop(private['hadm_id'], {})))
                linkage.append(private)
            if counts:
                raise ValueError("Unmatched quality counts")
        if len(catalog) != admissions or any(raw.file_version(path) != version for path, version, _ in sources.values()):
            raise ValueError('Incomplete extraction or changed source tables')
        write_json(root / 'cohort.json', dict(version=VERSION, cases=catalog, clinical_scoring=False, chart_only=True))
        summary['questions'] = questions(root, catalog, args.ed)
        totals = Counter()
        for item in linkage:
            totals.update(item['counts'])
        summary['visible_rows'] = dict(totals)
        write_json(root / 'manifest.private.json', dict(
            version=VERSION, quality_version=mimic_quality.VERSION, release=args.release, split='development', modules=modules,
            patient_filters={k: raw.token('membership', *sorted(v)) for k, v in
                             [('include', include), ('exclude', exclude)] if v is not None},
            screen=args.screen, rules=rules, limit_patients=args.limit_patients, summary=summary,
            source_sha256={k: v[2] for k, v in sources.items()}, duckdb=duckdb.__version__,
            code_sha256={p.name: raw.checksum(p) for p in map(Path, (
                __file__, raw.__file__, mimic.__file__, clinical_time.__file__, mimic_quality.__file__, evaluation.__file__))},
            evaluation_sha256=raw.checksum(root / 'evaluation/manifest.json'),
            temporal_counts=audit, cases=linkage, clinical_validation=False))
        root.rename(out)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hosp', type=Path, required=True)
    parser.add_argument('--icu', type=Path)
    parser.add_argument('--ed', type=Path)
    parser.add_argument('--release', required=True, help='Source version label, e.g. demo-2.2')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--screen', choices=('infection', 'all'), default='infection')
    parser.add_argument('--rules', type=Path, default=raw.RULES)
    parser.add_argument('--subjects', type=Path, help='Private list of eligible subject IDs, one per line')
    parser.add_argument('--exclude-subjects', type=Path, help='Private list of reserved or previously used IDs')
    parser.add_argument('--limit-patients', type=int)
    parser.add_argument('--screen-only', action='store_true', help='Print aggregate eligibility and stop')
    print(json.dumps(build(parser.parse_args()), indent=2))


if __name__ == '__main__':
    main()
