import copy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from clinical_sim.mimic import convert, EXT
from clinical_sim.app import Workspace
from clinical_sim.agent import ModelConfig


def fixture():
    return {'strict_24h_evidence':{'case':{'case_id':'synthetic','gender':'F','approximate_age':40,'admission_type':'EMERGENCY'},
        'cutoff_hours_after_hospital_admission':24,'limitations':['Synthetic fixture only'],
        'labs':[{'label':'Synthetic test','itemid':1,'observed_hour':0,'available_hour':24,'value':'<5','valuenum':5,'unit':'mg/L','ref_range_lower':0,'ref_range_upper':10}],
        'icu_vitals':[], 'microbiology_results':[],
        'medication_events':[{'administration_hour':1,'documentation_hour':2,'medication':'Synthetic drug','event_txt':'Not Given'}]},
        'supplementary_context':{'warning':'Weaker timing','triage_time_proxy':'Arrival',
        'triage':[{'arrival_hour':-2,'chiefcomplaint':'Synthetic symptom'}],
        'ed_vitals_charttime_only':[], 'home_medications_charttime_only':[],
        'ed_phase_labs_available_by_cutoff':[{'label':'ED test','observed_hour':-1,'available_hour':3,'value':'0','unit':'mg/L'}]}}


class ProjectionTests(unittest.TestCase):
    def test_semantics_and_every_source_row_preserved(self):
        visible=fixture();bundle,ledger,_,_=convert(visible,'a')
        resources={e['request']['url']:e['resource'] for e in bundle['entry']}
        self.assertEqual(len(ledger),5)
        for item in ledger:
            original=visible
            for part in item['pointer'].strip('/').split('/'):
                original=original[int(part)] if isinstance(original,list) else original[part]
            encoded=next(e['valueString'] for e in resources[item['resource']]['extension'] if e['url']==EXT+'source-row')
            self.assertEqual(json.loads(encoded),original)
        lab=next(r for r in resources.values() if r.get('code',{}).get('text')=='Synthetic test')
        self.assertEqual(lab['valueString'],'<5');self.assertNotIn('valueQuantity',lab)
        self.assertIn('0 to 10',lab['referenceRange'][0]['text'])
        med=next(r for r in resources.values() if r['resourceType']=='MedicationAdministration')
        self.assertEqual(med['status'],'unknown');self.assertIn('Not Given',med['note'][0]['text'])
        self.assertNotIn('start',med['effectivePeriod'])
        self.assertNotIn('birthDate',next(r for r in resources.values() if r['resourceType']=='Patient'))

    def test_cutoff_rejects_future_information_and_preserves_negative_ed_time(self):
        for section,field in [('labs','available_hour'),('medication_events','documentation_hour')]:
            visible=fixture();visible['strict_24h_evidence'][section][0][field]=25
            with self.assertRaises(ValueError): convert(visible,'a')
        visible=fixture();visible['supplementary_context']['triage'][0]['arrival_hour']=25
        with self.assertRaises(ValueError): convert(visible,'a')
        bundle,_,_,_=convert(fixture(),'a')
        self.assertTrue(any(e.get('valueDecimal')==-1 for row in bundle['entry'] for e in row['resource'].get('extension',[])))

    def test_private_reference_ignored_and_admissions_isolated(self):
        visible=fixture();visible['private']={'diagnosis':'SECRET-REFERENCE'}
        first,_,patient,_=convert(visible,'a');second,_,other,_=convert(visible,'b')
        self.assertNotIn('SECRET-REFERENCE',json.dumps(first));self.assertNotEqual(patient,other)
        self.assertFalse({e['request']['url'] for e in first['entry']}&{e['request']['url'] for e in second['entry']})

    def test_original_rows_only_no_authored_documents_or_unit_conversion(self):
        visible=fixture()
        visible['supplementary_context']['triage'][0].update(temperature=37.5,pain='0',acuity=2,dbp=None)
        visible['supplementary_context']['ed_vitals_charttime_only']=[{'chart_hour':-1,'temperature':98.6,'heartrate':0}]
        visible['supplementary_context']['home_medications_charttime_only']=[{'chart_hour':0,'name':'Synthetic home drug'}]
        bundle,ledger,_,_=convert(visible,'a')
        resources=[e['resource'] for e in bundle['entry']]
        self.assertFalse(any(r['resourceType'] in ('DocumentReference','DiagnosticReport','Composition') for r in resources))
        self.assertFalse(any('text' in r or 'content' in r for r in resources))
        self.assertEqual(len(ledger),7)
        triage=next(r for r in resources if r.get('code',{}).get('text')=='ED triage data')
        fields={c['code']['text']:c for c in triage['component']}
        self.assertEqual(fields['chiefcomplaint']['valueString'],'Synthetic symptom')
        self.assertEqual(fields['temperature']['valueQuantity'],{'value':37.5})
        self.assertEqual(fields['pain']['valueString'],'0')
        self.assertIn('dataAbsentReason',fields['dbp'])
        med=next(r for r in resources if r['resourceType']=='MedicationStatement')
        self.assertEqual(med['medicationCodeableConcept']['text'],'Synthetic home drug')
        administration=next(r for r in resources if r['resourceType']=='MedicationAdministration')
        self.assertEqual(administration['note'],[{'text':'Not Given'}])
        visible['strict_24h_evidence']['medication_events'][0]['event_txt']=None
        bundle,_,_,_=convert(visible,'b')
        administration=next(e['resource'] for e in bundle['entry'] if e['resource']['resourceType']=='MedicationAdministration')
        self.assertNotIn('note',administration)


class CohortTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        cases=[]
        for case in ['a','b']:
            bundle,_,_,_=convert(fixture(),case);raw=json.dumps(bundle).encode();(self.root/(case+'.json')).write_bytes(raw)
            cases.append({'id':case,'label':case,'bundle':case+'.json','bundle_sha256':hashlib.sha256(raw).hexdigest()})
        self.catalog=self.root/'cohort.json';self.catalog.write_text(json.dumps({'cases':cases}))
        with patch.object(ModelConfig,'from_env',return_value=ModelConfig()):
            self.workspace=Workspace(cohort=self.catalog,runs=self.root/'runs')

    def test_stale_case_and_active_run_guards(self):
        first=self.workspace.patient;self.workspace.select_case('b');self.assertNotEqual(first,self.workspace.patient)
        for expected in ['a',None]:
            with self.assertRaises(ValueError): self.workspace.start('connection_check',expected_case=expected)
        with self.assertRaises(ValueError): self.workspace.access('a')
        self.workspace.active='active'
        with self.assertRaises(ValueError): self.workspace.select_case('a')

    def test_hash_failure_rolls_back_and_runs_are_case_scoped(self):
        (self.root/'b.json').write_text('{}')
        with self.assertRaises(ValueError): self.workspace.select_case('b')
        self.assertEqual(self.workspace.selected_case,'a')
        self.workspace.runs['foreign']={'case_id':'b','mode':'agent','events':[],'result':None}
        self.assertEqual(self.workspace.status()['runs'],[])
        with self.assertRaises(ValueError): self.workspace.events('foreign',0)

    def test_run_pins_snapshot_before_worker_and_logs_case(self):
        captured={}
        def check(access,log):
            captured['patient']=access.patient_ref
            log.finish(status='passed',mode='connection_check',clinical_score=None)
        with patch('clinical_sim.app.run_connection_check',side_effect=check),patch('clinical_sim.app.threading.Thread') as thread:
            result=self.workspace.start('connection_check',expected_case='a')
            callback=thread.call_args.kwargs['target']
            with self.assertRaises(ValueError): self.workspace.select_case('b')
            callback()
        self.assertEqual(captured['patient'],self.workspace.patient)
        directory=self.root/'runs'/result['run_id']
        self.assertEqual(json.loads((directory/'snapshot.public.json').read_text()),self.workspace.bundle)
        self.workspace.select_case('b')
        with self.assertRaises(ValueError): self.workspace.events(result['run_id'],0)

    def test_cohort_path_escape_rejected(self):
        catalog=json.loads(self.catalog.read_text());catalog['cases'][0]['bundle']='../escape.json'
        self.catalog.write_text(json.dumps(catalog))
        with self.assertRaises(ValueError): Workspace(cohort=self.catalog)
