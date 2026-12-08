"""Public chart scope and host-only publication checks shared by all entry points."""

from functools import lru_cache
import hashlib
import json
import re
from pathlib import Path

PUBLIC_FIELDS = (
    'temporal_policy', 'task_policy', 'encounter_reference', 'encounter_period',
    'documentation_policy', 'ed_unit_policy', 'clock_policy', 'coverage_policy',
)


def restricted(metadata):
    """Allow an older local MIMIC release to keep its original chart-only policy."""
    flag = metadata.get('chart_only', False)
    if not isinstance(flag, bool):
        raise ValueError('Expected a boolean chart_only policy')
    return flag or any(str(metadata.get(key, '')).startswith('mimic-local-v')
                       for key in ('version', 'converter'))


@lru_cache(maxsize=4)
def _catalog(path, revision):
    # One index per file revision, so loading a cohort does not rescan it per case.
    raw = path.read_bytes()
    manifest = path.with_name('manifest.json')
    if manifest.is_file():
        release = json.loads(manifest.read_bytes())
        if 'cohort_sha256' in release and release['cohort_sha256'] != _digest(raw):
            raise ValueError('Registered cohort hash mismatch')
    catalog = json.loads(raw)
    entries = {}
    for item in catalog['cases']:
        bundle = (path.parent / item['bundle']).resolve()
        if bundle in entries:
            raise ValueError('Duplicate bundle in cohort')
        entries[bundle] = item
    return restricted(catalog), entries


def _membership(path):
    # Also inspect the adjacent catalog for direct loads of cohort/chart/bundle.json.
    for root in (path.parent, path.parent.parent):
        catalog = root / 'cohort.json'
        if catalog.is_file():
            manifest = root / 'manifest.json'
            revision = (catalog.stat().st_ctime_ns, manifest.stat().st_ctime_ns if manifest.exists() else None)
            policy, entries = _catalog(catalog, revision)
            if path in entries:
                yield policy, entries[path]


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _metadata(path, entry):
    manifest_path = path.with_name('manifest.json')
    raw = manifest_path.read_bytes() if manifest_path.exists() else None
    manifest = json.loads(raw) if raw is not None else {}
    chart_only = restricted(manifest)
    memberships = list(_membership(path))
    if entry is not None:
        memberships.append((False, entry))
    for inherited, item in memberships:
        chart_only |= inherited or restricted(item)
        if 'manifest_sha256' in item and (raw is None or _digest(raw) != item['manifest_sha256']):
            raise ValueError('Cohort chart manifest hash mismatch')
        if 'validation' in item and validation_binding(path, item['bundle_sha256']) != item['validation']:
            raise ValueError('Registered validation changed')
    if raw is not None and not manifest.get('bundle_sha256'):
        raise ValueError('Missing bundle hash in provenance manifest')
    return manifest, chart_only, memberships


def is_chart_only(path, *, entry=None):
    """Check host policy before configuring any model, including direct bundle opens."""
    return _metadata(Path(path).resolve(), entry)[1]


def read_publication(path, expected_digest=None, *, entry=None):
    """Verify all available pins. Bare development fixtures retain ad-hoc loading."""
    path = Path(path).resolve()
    raw = path.read_bytes()
    digest = _digest(raw)
    manifest, chart_only, memberships = _metadata(path, entry)
    if (expected_digest is not None and digest != expected_digest) or any(
            item['bundle_sha256'] != digest for _, item in memberships):
        raise ValueError('Cohort bundle hash mismatch')
    if manifest and manifest['bundle_sha256'] != digest:
        raise ValueError('Bundle differs from its provenance manifest')
    return json.loads(raw), digest, manifest, chart_only


def load_snapshot(path, base, expected_digest=None, *, entry=None):
    from .fhir_access import FhirAccess

    bundle, digest, manifest, chart_only = read_publication(path, expected_digest, entry=entry)
    return FhirAccess(bundle, base, snapshot_info=manifest, chart_only=chart_only), digest


def validation_binding(path, digest):
    """Verify a validator receipt or explicitly identify an older, unbound outcome."""
    outcome_path = Path(path).parent / 'validation/outcome.json'
    raw = outcome_path.read_bytes()
    outcome = json.loads(raw)
    if outcome.get('resourceType') != 'OperationOutcome' or not isinstance(outcome.get('issue'), list):
        raise ValueError('Expected a FHIR validation OperationOutcome')
    if any(not isinstance(i, dict) or i.get('severity') not in ('warning', 'information')
           for i in outcome['issue']):
        raise ValueError('Source chart has FHIR validation errors')
    binding = {'outcome_sha256': _digest(raw), 'binding': 'legacy-unbound'}
    receipt_path = outcome_path.with_suffix('.receipt.json')
    if receipt_path.exists():
        receipt_bytes = receipt_path.read_bytes()
        receipt = json.loads(receipt_bytes)
        if (receipt.get('version') != 'base-r4/1' or receipt.get('successful') is not True
                or receipt.get('bundle_sha256') != digest
                or receipt.get('outcome_sha256') != binding['outcome_sha256']
                or not re.fullmatch('[0-9a-f]{64}', str(receipt.get('validator_sha256')))):
            raise ValueError('Validation receipt does not match successful validation of this bundle')
        binding.update(binding='base-r4/1', receipt_sha256=_digest(receipt_bytes))
    elif Path(path).with_name('manifest.json').is_file():
        manifest = json.loads(Path(path).with_name('manifest.json').read_bytes())
        if manifest.get('converter') == 'mimic-local-v2':
            raise ValueError('This release requires a bound R4 validation receipt')
    return binding
