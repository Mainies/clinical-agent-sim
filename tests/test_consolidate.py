import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from clinical_sim.consolidate import consolidate
from clinical_sim.convert import convert, write_json
from clinical_sim.app import Workspace
from test_conversion import fixture


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bundles=[]
        for i in range(2):
            source=self.root/f'source-{i}.json';write_json(source,fixture())
            out=self.root/f'original-{i}';convert(source,out)
            (out/'validation').mkdir()
            write_json(out/'validation/outcome.json',{'resourceType':'OperationOutcome','issue':[]})
            self.bundles.append(out/'bundle.json')

    def test_same_endpoint_and_schema_without_changing_evidence_or_exposing_source_classes(self):
        target=self.root/'emr'
        result=consolidate(target,bundles=self.bundles)
        self.assertEqual(result['charts'],2)
        w=Workspace(cohort=target/'cohort.json',fhir_base='http://127.0.0.1:8088/fhir')
        first=w.access('chart-001')
        for index,path in enumerate(self.bundles,1):
            identity=f'chart-{index:03d}'
            w.select_case(identity)
            self.assertEqual(w.access(identity).base,first.base)
            self.assertEqual((target/identity/'bundle.json').read_bytes(),path.read_bytes())
        self.assertNotEqual(w.patient,first.patient_ref)
        self.assertEqual(first.patient_ref,json.loads(self.bundles[0].with_name('manifest.json').read_text())['patient_reference'])
        self.assertEqual(set(w.status()['cases'][0]),{'id','label'})
        with self.assertRaises(ValueError): w.access('chart-001')
        with self.assertRaises(ValueError): consolidate(target,bundles=self.bundles)

    def test_overlap_hash_changes_and_validation_errors_fail_before_output(self):
        target=self.root/'emr'
        with self.assertRaises(ValueError): consolidate(target,bundles=[self.bundles[0]]*2)
        self.assertFalse(target.exists())
        original=self.bundles[0].read_bytes()
        self.bundles[0].write_text('{}')
        with self.assertRaises(ValueError): consolidate(target,bundles=self.bundles)
        self.assertFalse(target.exists())
        self.bundles[0].write_bytes(original)
        write_json(self.bundles[0].parent/'validation/outcome.json',{'issue':[{'severity':'error'}]})
        with self.assertRaises(ValueError): consolidate(target,bundles=self.bundles)
        self.assertFalse(target.exists())

    def test_mixed_release_preserves_scope_restrictions_and_order_independent_identity(self):
        from clinical_sim.snapshot import load_snapshot
        from clinical_sim.fhir_access import FhirAccess

        source = self.bundles[1].with_name('manifest.json')
        manifest = json.loads(source.read_bytes())
        manifest.update(converter='mimic-local-v1', documentation_policy='Structured only',
                        ed_unit_policy='No inference', clock_policy='Relative', coverage_policy='Partial',
                        private_label='hidden')
        write_json(source, manifest)
        root = self.root / 'mixed'
        result = consolidate(root, bundles=self.bundles)
        reordered = consolidate(self.root / 'other', bundles=reversed(self.bundles))
        self.assertEqual(result['release_id'], reordered['release_id'])
        self.assertTrue(result['chart_only'])
        release = json.loads((root / 'manifest.json').read_bytes())
        self.assertEqual(release['legacy_unbound_count'], 2)
        self.assertTrue(FhirAccess(root / 'chart-001/bundle.json').chart_only)
        path = root / 'chart-002/bundle.json'
        access, _ = load_snapshot(path, 'http://localhost/fhir')
        self.assertTrue(access.chart_only)
        for key in ('documentation_policy', 'ed_unit_policy', 'clock_policy', 'coverage_policy'):
            self.assertEqual(access.snapshot_info[key], manifest[key])
        self.assertNotIn('private_label', access.snapshot_info)
        self.assertNotIn('chart_only', access.snapshot_info)
        self.assertFalse((path.parent / 'private/reference.json').exists())
        again = consolidate(self.root / 'again', cohorts=[root / 'cohort.json'])
        self.assertEqual(again['release_id'], result['release_id'])
        path.with_name('manifest.json').unlink()
        with self.assertRaisesRegex(ValueError, 'manifest hash'):
            FhirAccess(path)

    def test_receipt_is_bound_to_bundle_and_outcome_then_pinned_on_registration(self):
        from clinical_sim.consolidate import sha
        from clinical_sim.snapshot import load_snapshot

        path = self.bundles[0]
        outcome = path.parent / 'validation/outcome.json'
        receipt = outcome.with_suffix('.receipt.json')
        evidence = dict(version='base-r4/1', successful=True, validator_sha256='1' * 64,
                        bundle_sha256=sha(self.bundles[1]), outcome_sha256=sha(outcome))
        write_json(receipt, evidence)
        target = self.root / 'bound'
        with self.assertRaisesRegex(ValueError, 'Validation receipt'):
            consolidate(target, bundles=[path])
        write_json(receipt, dict(evidence, bundle_sha256=sha(path)))
        consolidate(target, bundles=[path])
        published = target / 'chart-001/bundle.json'
        load_snapshot(published, 'http://localhost/fhir')
        (published.parent / 'validation/outcome.receipt.json').unlink()
        with self.assertRaisesRegex(ValueError, 'validation changed'):
            load_snapshot(published, 'http://localhost/fhir')
        catalog = target / 'cohort.json'
        catalog.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'cohort hash'):
            load_snapshot(published, 'http://localhost/fhir')
