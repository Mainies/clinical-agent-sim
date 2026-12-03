"""Synthetic HTTP integration fixture; no dataset records or external services.

Run directly with --serve for manual browser regression testing. The printed
fixture-control URL is test-only and never part of the production workspace.
"""
import base64
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from clinical_sim.app import Workspace, make_handler
from clinical_sim.agent import ModelConfig


def rich_bundle():
    patient={'reference':'Patient/fixture-patient'}
    encounter={'reference':'Encounter/fixture-visit'}
    resources=[
        {'resourceType':'Patient','id':'fixture-patient','gender':'unknown'},
        {'resourceType':'Encounter','id':'fixture-visit','status':'finished','subject':patient,
         'period':{'start':'2020-01-01T00:00:00Z','end':'2020-01-01T01:00:00Z'}},
        {'resourceType':'AllergyIntolerance','id':'fixture-allergy','patient':patient,
         'code':{'text':'Synthetic allergy'},'criticality':'high','verificationStatus':{'text':'Confirmed'},
         'reaction':[{'manifestation':[{'text':'Synthetic severe reaction'}],'severity':'severe'}]},
        {'resourceType':'MedicationRequest','id':'fixture-order','subject':patient,'encounter':encounter,
         'status':'active','intent':'order','medicationCodeableConcept':{'text':'Synthetic test medication'},
         'dosageInstruction':[{'doseAndRate':[{'doseQuantity':{'value':500,'unit':'mg'}}],
           'route':{'text':'Oral'},'timing':{'repeat':{'frequency':2,'period':1,'periodUnit':'d'}},'asNeededBoolean':False}]},
        {'resourceType':'MedicationAdministration','id':'fixture-administration','subject':patient,'context':encounter,
         'status':'not-done','statusReason':[{'text':'Synthetic declined dose'}],
         'medicationCodeableConcept':{'text':'Synthetic test medication'},
         'effectivePeriod':{'start':'2020-01-01T00:30:00Z','end':'2020-01-01T00:40:00Z'},
         'dosage':{'dose':{'value':0,'unit':'mg'},'route':{'text':'Intravenous'},'rateQuantity':{'value':10,'unit':'mL/h'}}},
        {'resourceType':'DocumentReference','id':'fixture-note','status':'current','subject':patient,
         'content':[{'attachment':{'contentType':'text/plain','data':base64.b64encode(b'Synthetic note. <script>NOT EXECUTABLE</script>').decode()}}]},
        {'resourceType':'DiagnosticReport','id':'fixture-report','status':'amended','subject':patient,'code':{'text':'Synthetic report'},
         'conclusion':'Updated synthetic conclusion','presentedForm':[{'contentType':'text/plain',
          'data':base64.b64encode(b'Original synthetic attachment').decode()}]},
    ]
    for i in range(13):
        resources.append({'resourceType':'Observation','id':f'fixture-result-{i}','subject':patient,'encounter':encounter,
            'status':['final','preliminary','corrected','entered-in-error'][i%4],
            'code':{'text':f'Synthetic result {i}'},'valueQuantity':{'value':i,'unit':'mg/L'}})
    resources[-1].pop('valueQuantity')
    resources[-1].update(valueString='Synthetic parent value',component=[{
        'code':{'text':'Synthetic component'},'valueCodeableConcept':{'text':'Synthetic component value'}}])
    return {'resourceType':'Bundle','entry':[{'resource':r} for r in resources]}


class Fixture:
    def __init__(self):
        self.temp=tempfile.TemporaryDirectory()
        self.bundle=rich_bundle()
        self.mode='normal'
        self.requests=[]
        fixture=self
        class FhirHandler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def send(self,status,body):
                raw=json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type','application/fhir+json')
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers();self.wfile.write(raw)
            def do_POST(self):
                if self.path!='/fixture-mode':return self.send(404,{})
                data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if data.get('mode') not in ('normal','missing','duplicate','drift','foreign','unavailable'):
                    return self.send(400,{})
                fixture.mode=data['mode'];self.send(200,{'mode':fixture.mode})
            def do_GET(self):
                fixture.requests.append(self.path)
                parsed=urllib.parse.urlsplit(self.path)
                parts=parsed.path.strip('/').split('/')
                if fixture.mode=='unavailable':return self.send(503,{'resourceType':'OperationOutcome'})
                resources=copy.deepcopy([e['resource'] for e in fixture.bundle['entry']])
                if len(parts)==3:
                    result=next((r for r in resources if [r['resourceType'],r['id']]==parts[1:]),None)
                    return self.send(200 if result else 404,result or {'resourceType':'OperationOutcome'})
                typ=parts[-1]
                records=[r for r in resources if r['resourceType']==typ]
                params=urllib.parse.parse_qs(parsed.query)
                if typ=='Observation':
                    if fixture.mode=='missing':records=records[:-1]
                    if fixture.mode=='duplicate':records.insert(10,copy.deepcopy(records[0]))
                    if fixture.mode=='drift':records[0]['valueQuantity']['value']=999
                    if fixture.mode=='foreign':records[0]['id']='not-in-snapshot'
                offset=int(params.get('offset',['0'])[0]);count=int(params.get('_count',['10'])[0])
                result={'resourceType':'Bundle','type':'searchset','entry':[{'resource':r} for r in records[offset:offset+count]]}
                if offset+count<len(records):
                    query={k:v[0] for k,v in params.items()};query['offset']=offset+count
                    result['link']=[{'relation':'next','url':fixture.fhir_base+'/'+typ+'?'+urllib.parse.urlencode(query)}]
                self.send(200,result)
        self.fhir=ThreadingHTTPServer(('127.0.0.1',0),FhirHandler)
        self.fhir_base=f'http://127.0.0.1:{self.fhir.server_port}/fhir'
        path=Path(self.temp.name)/'bundle.json';path.write_text(json.dumps(self.bundle))
        with patch.object(ModelConfig,'from_env',return_value=ModelConfig()):
            workspace=Workspace(path,self.fhir_base,runs=Path(self.temp.name)/'runs')
        self.workspace=workspace
        self.app=ThreadingHTTPServer(('127.0.0.1',0),make_handler(workspace))
        self.url=f'http://127.0.0.1:{self.app.server_port}'
        for server in (self.fhir,self.app):threading.Thread(target=server.serve_forever,daemon=True).start()

    def close(self):
        for server in (self.app,self.fhir):server.shutdown();server.server_close()
        self.temp.cleanup()

    def chart(self):
        try:response=urllib.request.urlopen(self.url+'/api/chart')
        except urllib.error.HTTPError as error:response=error
        with response:return response.status,json.load(response)


class EhrHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.fixture=Fixture()
    @classmethod
    def tearDownClass(cls):cls.fixture.close()

    def test_complete_paginated_chart_and_source_text_preserved(self):
        self.fixture.mode='normal'
        status,chart=self.fixture.chart()
        self.assertEqual(status,200)
        self.assertEqual(len(chart['resources']),20)
        self.assertEqual(len({(r['resourceType'],r['id']) for r in chart['resources']}),20)
        self.assertTrue(any('offset=10' in q for q in self.fixture.requests))
        self.assertIn('<script>NOT EXECUTABLE</script>',chart['decoded_attachments'][0]['text'])

    def test_incomplete_duplicate_changed_foreign_and_unavailable_charts_return_503(self):
        for mode in ('missing','duplicate','drift','foreign','unavailable'):
            with self.subTest(mode=mode):
                self.fixture.mode=mode
                status,body=self.fixture.chart()
                self.assertEqual(status,503)
                self.assertIn('error',body)
                self.assertNotIn('resources',body)
        self.fixture.mode='normal'


if __name__=='__main__':
    if '--serve' in sys.argv:
        fixture=Fixture()
        print(json.dumps({'viewer':fixture.url,'fixture_control':fixture.fhir_base.removesuffix('/fhir')+'/fixture-mode'}),flush=True)
        try:threading.Event().wait()
        except KeyboardInterrupt:pass
        finally:fixture.close()
    else:unittest.main()
