import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from clinical_sim.clinical_views import build_views
from clinical_sim.fhir_access import decoded_attachments
from clinical_sim.reference_patient import BASE, END, ID, build, compile_chart, review_tasks, stamp
from clinical_sim.snapshot import load_snapshot


def references(value):
    if isinstance(value, dict):
        if 'reference' in value:
            yield value['reference']
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


class MorningHandover(unittest.TestCase):
    def test_reproducible_snapshot_and_private_anchors(self):
        with TemporaryDirectory() as tmp:
            outputs = []
            for name in ('a', 'b'):
                root = Path(tmp)/name
                case = json.loads(build(root).read_text())['cases'][0]
                access, pin = load_snapshot(root/case['bundle'], BASE, case['bundle_sha256'])
                outputs.append(pin)
                private = root/ID/'private'
                key = json.loads((private/'review.json').read_text())
                self.assertEqual(pin, key['bundle_sha256'])
                self.assertEqual(set(key['tasks']), {q['id'] for q in json.loads(
                    (root/ID/'questions.json').read_text())})
                public = json.dumps([access.public_bundle, access.snapshot_info])
                for task in key['tasks'].values():
                    self.assertTrue(set(task['sources']) <= access.expected.keys())
                    self.assertNotIn(task['guidance'], public)
                timeline = json.loads((private/'timeline.json').read_text())
                self.assertEqual({e['reference'] for e in timeline}, access.expected.keys())
                self.assertTrue(all(e['snapshot_version_known_by'] <= stamp(END) for e in timeline))
                self.assertTrue(set(references(access.public_bundle)) <= access.expected.keys())
            self.assertEqual(*outputs)

    def test_historical_result_cannot_become_current_and_hold_has_no_dose(self):
        bundle, _, refs = compile_chart()
        records = {e['request']['url']: e['resource'] for e in bundle['entry']}
        historical = records[refs['r1']]
        self.assertIn('Escherichia', historical['conclusion'])
        for key in ('r2', 'r3'):
            pending = records[refs[key]]
            self.assertNotEqual(historical['encounter'], pending['encounter'])
            self.assertEqual(pending['status'], 'registered')
            self.assertFalse({'result', 'conclusion', 'presentedForm'} & pending.keys())
        views = build_views(list(records.values()))
        omitted = [records[r['ref']] for r in views['medication_administration'] if r['status'] == 'not-done']
        self.assertEqual(len(omitted), 2)
        self.assertTrue(all('dosage' not in r and r['statusReason'] for r in omitted))
        self.assertIn('stopped ramipril', decoded_attachments(records[refs['n5']])[0]['text'])
        _, review = review_tasks(refs)
        self.assertEqual([records[r]['valueQuantity']['value'] for r in review['renal']['sources']],
                         [112, 184, 161, 138])
