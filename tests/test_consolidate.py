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
