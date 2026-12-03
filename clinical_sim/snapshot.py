"""Shared public bundle and manifest boundary for both entry points."""
import hashlib
import json
from pathlib import Path

from .fhir_access import FhirAccess

PUBLIC_FIELDS = ('temporal_policy', 'task_policy', 'encounter_reference', 'encounter_period',
                 'documentation_policy', 'ed_unit_policy')


def load_snapshot(path, base, expected_digest=None):
    path = Path(path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_digest is not None and digest != expected_digest:
        raise ValueError('Cohort bundle hash mismatch')
    manifest_path = path.with_name('manifest.json')
    info = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if manifest.get('bundle_sha256') != digest:
            raise ValueError('Bundle differs from its provenance manifest')
        info = {k: manifest[k] for k in PUBLIC_FIELDS if k in manifest}
    return FhirAccess(json.loads(raw), base, snapshot_info=info), digest
