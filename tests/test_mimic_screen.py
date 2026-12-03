import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import screen_mimic_id as screen
from scripts.screen_mimic_id import partition_timed, reference_packet, validate_review
from scripts.continue_mimic_screen import mark_rows, inspect_response, load_stage


class MimicScreenTests(unittest.TestCase):
    def test_explicit_row_pointers_preserve_values_and_resolve(self):
        original={'a/b':[{'value':'synthetic','t~x':{'value':3}}]}
        labelled=mark_rows(original)
        self.assertNotIn('_evidence_pointer',original['a/b'][0])
        self.assertEqual(labelled['a/b'][0]['_evidence_pointer'],'/a~1b/0')
        self.assertEqual(screen.resolve(labelled,labelled['a/b'][0]['t~x']['_evidence_pointer'])['value'],3)
        with self.assertRaises(ValueError): screen.resolve({'rows':[1,2]},'/rows/-1')
        with self.assertRaises(ValueError): screen.resolve({'rows':[1,2]},'/rows/01')

    def test_invalid_saved_citations_remain_flagged_not_silently_repaired(self):
        value={'summary':'','diagnostic_level':'syndrome_only','leading_diagnoses':[
            {'diagnosis':'synthetic','reason':'','evidence':['/nonexistent/42']}],
            'missing_discriminators':[],'management_support':'insufficient',
            'management_limits':'','strict_only_assessment':'','useful_question':''}
        response={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}
        parsed,audit=inspect_response(response,{'actual':[1]},'blind')
        self.assertEqual(parsed,value)
        self.assertEqual(audit['status'],'validation_failure')
        self.assertFalse(audit['citations'][0]['resolves'])
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);screen.write(d/'blind.request.json',{'already':'attempted'})
            self.assertEqual(load_stage(d,'blind')[1]['status'],'attempted_without_saved_response')

    def test_cutoff_uses_collection_and_availability_not_future_rows(self):
        rows=[{'observed_hour':a,'available_hour':b,'value':'synthetic'} for a,b in
              [(0,0),(23,24),(24,24),(2,25),(25,26),(-2,1),(None,2),(2,None),(5,4)]]
        split=partition_timed(rows)
        self.assertEqual(len(split['visible']),3)
        self.assertEqual(len(split['collected_by_24h_reported_later']),1)
        self.assertEqual(len(split['collected_after_24h']),1)
        self.assertEqual(len(split['before_admission']),1)
        self.assertEqual(len(split['timing_uncertain']),3)
        self.assertEqual(sum(map(len,split.values())),len(rows))

    def test_later_lab_reduction_retains_edges_abnormal_and_source_pointers(self):
        rows=[{'itemid':'test','flag':'abnormal' if i==2 else None,'value':str(i)} for i in range(5)]
        source={'labs':{'later':rows},'recorded_prescriptions':[], 'microbiology':{'later':[{'result':'synthetic'}]},'orders':[], 'coded_procedures':[]}
        packet=reference_packet({'hidden':'private'},source)
        self.assertEqual([r['value'] for r in packet['trajectory']['labs']],['0','2','4'])
        self.assertEqual(packet['trajectory']['labs'][1]['source_pointer'],'/labs/later/2')
        self.assertEqual(len(source['labs']['later']),5)
        self.assertEqual(packet['trajectory']['microbiology'],source['microbiology'])

    def test_invalid_citation_is_rejected_not_accepted_as_screening(self):
        review={'summary':'','diagnostic_level':'syndrome_only','leading_diagnoses':[
            {'diagnosis':'synthetic','reason':'','evidence':['/missing']}],
            'missing_discriminators':[],'management_support':'insufficient',
            'management_limits':'','strict_only_assessment':'','useful_question':''}
        with self.assertRaises(KeyError): validate_review(review,{'visible':1},'blind')
        review['leading_diagnoses'][0]['evidence']=['/visible']
        validate_review(review,{'visible':1},'blind')

    def test_model_stages_keep_hindsight_out_of_blind_request(self):
        blind={'summary':'Synthetic','diagnostic_level':'syndrome_only','leading_diagnoses':[],
               'missing_discriminators':[],'management_support':'insufficient',
               'management_limits':'Unknown','strict_only_assessment':'Limited','useful_question':'Summarize'}
        retrospective={'reference_diagnosis':'PRIVATE_MARKER','reference_support_at_24h':'not_established',
            'later_test_evidence':[],'not_observable':[],'diagnosis_rubric_draft':{},
            'management_rubric_draft':{},'review_recommendation':'summary_only','review_reason':'Missing history'}
        requests=[]
        real=screen.ChatModel
        class Fake:
            def __init__(self,config): self.config=config
            def prepare(self,payload): return real(self.config).prepare(payload)
            def complete(self,payload,timeout):
                requests.append(payload)
                result=blind if len(requests)==1 else retrospective
                return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result)}}], 'usage':{'total_tokens':10}}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);case=root/'case-001';(case/'private').mkdir(parents=True)
            screen.write(case/'visible.json',{'public':'Synthetic fever'})
            screen.write(case/'private/reference.json',{'label':'PRIVATE_MARKER'})
            screen.write(case/'private/trajectory.json',{'labs':{},'recorded_prescriptions':[], 'microbiology':{},'orders':[],'coded_procedures':[]})
            c={'id':'case-001',**{key:screen.sha(case/name) for name,key in [('visible.json','visible_sha256'),('private/reference.json','reference_sha256'),('private/trajectory.json','trajectory_sha256')]}}
            screen.write(root/'manifest.private.json',{'status':'prepared','cases':[c],'max_model_calls':2,'model_calls_attempted':0})
            with patch.object(screen,'ChatModel',Fake),patch.object(screen,'read_key',return_value='SYNTHETIC_SECRET'),patch.object(screen,'render'),contextlib.redirect_stdout(io.StringIO()):
                result=screen.run(root,root/'.env')
            self.assertEqual(result['reviewed'],1)
            self.assertNotIn('PRIVATE_MARKER',json.dumps(requests[0]))
            self.assertIn('PRIVATE_MARKER',json.dumps(requests[1]))
            self.assertFalse(requests[0]['store'])
            self.assertEqual([r['max_output_tokens'] for r in requests],[1536,3072])
            self.assertNotIn('SYNTHETIC_SECRET',(root/'manifest.private.json').read_text())
            with self.assertRaises(ValueError): screen.run(root,root/'.env')


if __name__=='__main__': unittest.main()
