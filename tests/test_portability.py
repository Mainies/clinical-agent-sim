"""Synthetic checks for the matched triage release. No patient data or server needed."""
import json
import unittest

from clinical_sim.mimic import CODE
from clinical_sim.portability import FIELDS, project, wrap
from clinical_sim.portability_trial import grade, summarise


def field(system, code, **values):
    return dict(code=dict(coding=[dict(system=system, code=code)]), **values)


class PortabilityTests(unittest.TestCase):
    def test_matched_projection_drops_unrelated_data_and_rejects_disagreement(self):
        missing = dict(dataAbsentReason=dict(coding=[dict(code='unknown')]))
        panel = field(CODE+'mimic-ed-table', 'triage', category=[], status='unknown', component=[
            field(CODE+'mimic-ed-field', 'chiefcomplaint', valueString='Head ache'),
            field(CODE+'mimic-ed-field', 'acuity', **missing),
            field(CODE+'mimic-ed-field', 'other', valueString='PRIVATE')])
        rows = [field('http://loinc.org', '8661-1', status='final', valueString='head ache',
                      partOf=[dict(reference='Procedure/PRIVATE')]),
                field('http://loinc.org', '56839-4', status='final', **missing)]
        raw = dict(chiefcomplaint='Head  ache', acuity='')
        charts, truth = project(panel, rows, raw)
        self.assertIsNone(truth['acuity'])
        for name, count in [('panel', 1), ('separate', 2)]:
            bundle, refs = wrap(name, charts[name])
            self.assertEqual(len(refs), count)
            self.assertNotIn('PRIVATE', json.dumps(bundle))
        with self.assertRaisesRegex(ValueError, 'official_field'):
            project(panel, rows+rows, raw)
        with self.assertRaisesRegex(ValueError, 'value_disagreement'):
            project(panel, rows, dict(raw, acuity='2'))

    def test_missing_value_and_final_evidence_are_separate(self):
        truth = dict(chiefcomplaint='Head ache', acuity=None)
        refs = {k:'Observation/'+k for k in FIELDS}
        answer = {k:dict(value=v, source='['+refs[k]+']') for k,v in truth.items()}
        result = dict(status='completed', answer=json.dumps(answer),
                      citations={v:'retrieved' for v in refs.values()})
        self.assertTrue(grade(result, truth, refs)['supported_exact'])
        result['citations'][refs['acuity']] = 'earlier_only'
        score = grade(result, truth, refs)
        self.assertTrue(score['acuity'])
        self.assertFalse(score['supported_exact'])
        answer['acuity']['value'] = '2'
        self.assertFalse(grade(dict(result, answer=json.dumps(answer)), truth, refs)['acuity'])
        for invalid in ['{}', 'prose', '{"acuity":1,"acuity":2}']:
            self.assertFalse(grade(dict(result, answer=invalid), truth, refs)['format_valid'])
        self.assertIsNone(grade(dict(status='infrastructure_failure'), truth, refs))

    def test_weight_patients_equally_and_keep_unrun_in_denominator(self):
        rows = []
        for case, cluster, difference in [('a','one',1), ('b','one',1), ('c','two',-1), ('d','three',0)]:
            for arm in ('panel','separate'):
                complete = case != 'd' or arm == 'panel'
                passed = (arm == 'separate') == (difference == 1)
                rows.append(dict(case=case, cluster=cluster, arm=arm, missing_acuity=False,
                                 all_sources_in_last_request=True, status='completed' if complete else 'unrun',
                                 scores=dict(supported_exact=passed) if complete else None))
        result = summarise(rows, 'scripted')
        self.assertEqual(result['patient_mean_separate_minus_panel'], 0)
        self.assertEqual(result['complete_pairs'], 3)
        self.assertEqual(result['arms']['separate']['planned'], 4)
        self.assertEqual(result['arms']['separate']['scored'], 3)
