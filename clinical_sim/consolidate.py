"""Register existing source-only charts in one EMR without changing FHIR evidence."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from .convert import write_json
from .snapshot import read_publication, restricted, validation_binding


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def content_id(value):
    canonical = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(canonical).hexdigest()


def sources(cohorts, bundles):
    for cohort in cohorts:
        cohort = Path(cohort).resolve()
        catalog = json.loads(cohort.read_bytes())
        for item in catalog['cases']:
            path = (cohort.parent / item['bundle']).resolve()
            if cohort.parent not in path.parents:
                raise ValueError('Outside source cohort')
            yield path, item, restricted(catalog)
    for path in bundles:
        yield Path(path).resolve(), None, False


def private_links(folder):
    # Paths in ledgers are relative to the original chart. Preserve that context
    # in the private registration record, without importing private case files.
    return {name: sha(folder / 'private' / name)
            for name in ('projection.json', 'quality.json', 'conversion-ledger.json', 'source-ledger.json')
            if (folder / 'private' / name).is_file()}


def consolidate(output, cohorts=(), bundles=()):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('Use a new versioned output directory')
    prepared, refs, counts = [], set(), Counter()
    chart_only = False
    for path, item, inherited in sources(cohorts, bundles):
        if output == path.parent or path.parent in output.parents:
            raise ValueError('Output must be separate from source artifacts')
        manifest_pin = sha(path.with_name('manifest.json'))
        bundle, digest, manifest, limited = read_publication(path, entry=item)
        chart_only |= inherited or limited
        validation = validation_binding(path, digest)
        resources = [e['resource'] for e in bundle['entry']]
        identities = {f"{r['resourceType']}/{r['id']}" for r in resources}
        if len(identities) != len(resources) or refs & identities:
            raise ValueError('Overlapping resource identities require explicit reconciliation')
        patients = {ref for ref in identities if ref.startswith('Patient/')}
        if patients != {manifest.get('patient_reference')}:
            raise ValueError('Expected exactly the patient named in the manifest')
        refs.update(identities)
        counts.update(r['resourceType'] for r in resources)
        prepared.append((path, digest, manifest, manifest_pin, validation))
    if not prepared:
        raise ValueError('No charts supplied')

    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.emr-registration-', dir=output.parent))
    try:
        cases, ledger = [], []
        for index, (path, digest, manifest, manifest_pin, validation) in enumerate(prepared, 1):
            identity = f'chart-{index:03d}'
            destination = staging / identity
            (destination / 'validation').mkdir(parents=True)
            bundle = destination / 'bundle.json'
            shutil.copyfile(path, bundle)
            source = path.with_name('manifest.json')
            published = destination / 'manifest.json'
            # The workspace uses one model connection. Keep a mixed release
            # chart-only even if someone later opens an individual chart.
            if chart_only and manifest.get('chart_only') is not True:
                write_json(published, dict(manifest, chart_only=True))
            else:
                shutil.copyfile(source, published)
            files = ['outcome.json']
            if 'receipt_sha256' in validation:
                files.append('outcome.receipt.json')
            for name in files:
                shutil.copyfile(path.parent / 'validation' / name, destination / 'validation' / name)
            if (sha(bundle) != digest or sha(source) != manifest_pin
                    or validation_binding(bundle, digest) != validation):
                raise ValueError('Source changed during registration')
            pins = dict(bundle_sha256=digest, manifest_sha256=sha(published),
                        chart_only=chart_only, validation=validation)
            cases.append(dict(id=identity, label=f'Patient {index:03d}',
                              bundle=identity + '/bundle.json', snapshot_id=content_id(pins), **pins))
            ledger.append(dict(chart_id=identity, source_bundle=str(path), bundle_sha256=digest,
                               source_manifest_sha256=manifest_pin, linkage_sha256=private_links(path.parent),
                               patient_reference=manifest['patient_reference']))
        # Aliases and absolute source paths have no bearing on release identity.
        release_id = content_id(sorted(case['snapshot_id'] for case in cases))
        cohort = staging / 'cohort.json'
        write_json(cohort, dict(cases=cases, release_id=release_id, chart_only=chart_only))
        (staging / 'private').mkdir(mode=0o700)
        registration = staging / 'private/registration.json'
        write_json(registration, ledger)
        write_json(staging / 'manifest.json', dict(
            schema_version='emr-registration/2.0', release_id=release_id, chart_only=chart_only,
            cohort_sha256=sha(cohort), registration_sha256=sha(registration),
            legacy_unbound_count=sum(c['validation']['binding'] == 'legacy-unbound' for c in cases),
            chart_count=len(cases), resource_counts=dict(counts), clinical_content_changed=False,
            policy='One patient list and FHIR endpoint. Source evidence boundaries remain per chart. '
                   'Display labels are local aliases, not clinical names or MRNs.'))
        if output.exists():
            raise ValueError('Output appeared during registration')
        staging.rename(output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return dict(charts=len(prepared), resource_counts=dict(counts), output=str(output),
                release_id=release_id, chart_only=chart_only)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('--cohort',action='append',default=[],type=Path)
    p.add_argument('--bundle',action='append',default=[],type=Path)
    a=p.parse_args()
    print(json.dumps(consolidate(a.output,a.cohort,a.bundle),indent=2))
