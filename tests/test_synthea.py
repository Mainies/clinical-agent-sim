import copy
import json
import hashlib
from pathlib import Path
import tempfile
import unittest

from clinical_sim.synthea import prepare, references, verify_source
from clinical_sim.fhir_access import FhirAccess, ToolInputError


def fixture():
    resources = [
        {'resourceType':'Patient','id':'p'},
        {'resourceType':'Encounter','id':'e','subject':{'reference':'urn:uuid:p'},
         'period':{'start':'2020-01-01T00:00:00Z','end':'2020-01-01T01:00:00Z'}},
        {'resourceType':'Condition','id':'c','subject':{'reference':'urn:uuid:p'},
         'encounter':{'reference':'urn:uuid:e'},'code':{'text':'Synthetic fixture'},
         'clinicalStatus':{'coding':[{'code':'resolved'}]},'abatementDateTime':'2020-01-10T00:00:00Z'},
        {'resourceType':'DocumentReference','id':'d','subject':{'reference':'urn:uuid:p'},
         'context':{'encounter':[{'reference':'urn:uuid:e'}]},
         'author':[{'reference':'Practitioner?identifier=urn:fixture|123'}]},
        {'resourceType':'Observation','id':'future','subject':{'reference':'urn:uuid:p'},
         'encounter':{'reference':'urn:uuid:other'}},
        {'resourceType':'Encounter','id':'other','subject':{'reference':'urn:uuid:p'}},
    ]
    return {'resourceType':'Bundle','type':'transaction','entry':[
        {'fullUrl':'urn:uuid:'+r['id'],'resource':r,'request':{'method':'POST','url':r['resourceType']}}
        for r in resources]}


class SyntheaTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'source.json'
        self.bundle=fixture()
        self.source.write_text(json.dumps(self.bundle))
        self.support=self.root/'support.json'
        self.support.write_text(json.dumps({'resourceType':'Bundle','entry':[{'resource':{
            'resourceType':'Practitioner','id':'doc','identifier':[{'system':'urn:fixture','value':'123'}]}}]}))

    def test_slice_resolves_references_preserves_state_and_excludes_other_encounters(self):
        original=self.source.read_bytes()
        out=self.root/'out'
        manifest=prepare(self.source,'urn:uuid:e',out,[self.support])
        resources=[e['resource'] for e in json.loads((out/'bundle.json').read_text())['entry']]
        self.assertEqual({r['id'] for r in resources},{'p','e','c','d','doc'})
        self.assertEqual(set(references(resources)),{'Patient/p','Encounter/e','Practitioner/doc'})
        condition=next(r for r in resources if r['id']=='c')
        self.assertEqual(condition['abatementDateTime'],'2020-01-10T00:00:00Z')
        self.assertIn('no as-of cutoff',manifest['temporal_policy'])
        self.assertEqual(original,self.source.read_bytes())
        with self.assertRaises(ValueError):
            prepare(self.source,'urn:uuid:e',out,[self.support])

    def test_source_audit_rejects_added_note_even_with_updated_hash(self):
        out = self.root/'out'
        prepare(self.source,'urn:uuid:e',out,[self.support])
        self.assertTrue(verify_source(out)['clinical_content_unchanged'])
        bundle = json.loads((out/'bundle.json').read_text())
        bundle['entry'][0]['resource']['note'] = [{'text':'Invented clinical narrative'}]
        (out/'bundle.json').write_text(json.dumps(bundle))
        manifest = json.loads((out/'manifest.json').read_text())
        manifest['bundle_sha256'] = hashlib.sha256((out/'bundle.json').read_bytes()).hexdigest()
        (out/'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):
            verify_source(out)

    def test_unresolved_or_cross_encounter_clinical_reference_fails_closed(self):
        for ref in ['urn:uuid:missing','urn:uuid:future']:
            b=copy.deepcopy(self.bundle)
            b['entry'][2]['resource']['evidence']=[{'detail':[{'reference':ref}]}]
            self.source.write_text(json.dumps(b))
            with self.assertRaises(ValueError):
                prepare(self.source,'urn:uuid:e',self.root/'out',[self.support])
            self.assertFalse((self.root/'out').exists())

    def test_encounter_filter_and_condition_status_parameter(self):
        calls=[]
        def transport(url,timeout):
            calls.append(url)
            return 200,{'resourceType':'Bundle','type':'searchset'}
        access=FhirAccess(self.bundle,transport=transport)
        access.execute('fhir_search',{'resource_type':'Condition','params':{
            'patient':'Patient/p','encounter':'Encounter/e','clinical-status':'resolved'}})
        self.assertEqual(len(calls),1)
        for params in [{'patient':'Patient/p','encounter':'Encounter/foreign'},
                       {'patient':'Patient/p','status':'resolved'}]:
            with self.assertRaises(ToolInputError):
                access.execute('fhir_search',{'resource_type':'Condition','params':params})
        self.assertEqual(len(calls),1)


if __name__=='__main__':
    unittest.main()
