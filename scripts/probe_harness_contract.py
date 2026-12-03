"""Characterise consultation behaviour using only synthetic fixtures.

These are observations, not assertions that current behaviour is desirable.
No network, provider key or clinical dataset is required.
"""
import copy
import json
from pathlib import Path
import sys
import time
from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/'tests')]
from clinical_sim.agent import RunLog
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Limits, Profile
from clinical_sim.rendering import ObservationRenderer
from clinical_sim.trace_review import review, review_directory, TraceError
from test_agent import AgentTests, FakeModel, answer, call


def accepted(events):
    try:
        review(events)
        return True
    except TraceError:
        return False


def probe(f):
    read = call('fhir_search',{'resource_type':'Observation','params':{'patient':f.patient}})

    def run(model, *, access=None, profile=None, **kwargs):
        events = []
        log = RunLog(f.temp.name,events.append)
        engine = ConsultationEngine(profile,transport='inprocess',**kwargs)
        result = engine.run(access or f.access(), f.config,'Answer with chart citations.',log,model=model)
        audit = review_directory(log.directory)
        return result,audit,events

    result,_,_ = run(FakeModel([answer('Unsupported assertion [Observation/absent]')]))
    yield 'unretrieved_citation',dict(status=result['status'],actions=result['actions'])
    result,_,_ = run(FakeModel([answer('Partial text',finish='content_filter')]))
    yield 'filtered_provider_text',result['status']
    result,_,_ = run(FakeModel([answer('Partial text',finish='length')]))
    yield 'length_control',result['status']
    duplicate = copy.deepcopy(read)
    duplicate['choices'][0]['message']['tool_calls'] *= 2
    result,_,_ = run(FakeModel([duplicate]))
    yield 'multiple_calls_control',dict(status=result['status'],actions=result['actions'])

    result,audit,events = run(FakeModel([read,answer()]))
    yield 'normal_control',dict(status=result['status'],evidence=audit['actions'][0]['evidence_in_request'])
    request = next(e['payload'] for e in events if e['kind']=='model_request')
    search = next(t['function'] for t in request['tools'] if t['function']['name']=='fhir_search')
    enforced = next(e['capabilities']['fhir_search']['input_schema'] for e in events if e['kind']=='started')
    sample = {'resource_type':'UnsupportedExample','params':{}}
    yield 'unsupported_type_allowed_by_schema',dict(
        advertised=Draft202012Validator(search['parameters']).is_valid(sample),
        enforced=Draft202012Validator(enforced).is_valid(sample))
    changed = copy.deepcopy(events)
    for event in changed:
        if event['kind']=='policy_decision':
            event['decision'] = {'content':'A different decision'}
    yield 'review_accepts_unrelated_decisions',accepted(changed)
    changed = copy.deepcopy(events)
    next(e for e in changed if e['kind']=='model_request')['payload']['model']='changed'
    yield 'review_accepts_changed_payload_control',accepted(changed)
    changed = copy.deepcopy(events)
    next(e for e in changed if e['kind']=='tool_result')['outcome']='input_error'
    yield 'review_accepts_wrong_outcome',accepted(changed)

    class EmptyProjection(ObservationRenderer):
        def render(self,operation,result):
            return 'Records omitted by fixture renderer.'
    _,audit,_ = run(FakeModel([read,answer()]),renderer=EmptyProjection)
    yield 'empty_projection_credited_as_evidence',audit['actions'][0]['evidence_in_request']

    for status in (400,503):
        access = f.access()
        access.transport = lambda url,timeout: (status,{'resourceType':'OperationOutcome','issue':[{'severity':'error','code':'processing'}]})
        result,audit,_ = run(FakeModel([read,answer()]),access=access)
        yield 'http_'+str(status),dict(status=result['status'],outcome=audit['actions'][0]['outcome'])

    # Deliberately inflate the provider adapter output after internal estimation.
    class Expanded(FakeModel):
        def prepare(self,payload):
            return dict(payload,provider_padding='x'*80000)
    model = Expanded([answer()])
    result,_,events = run(model)
    request = next(e for e in events if e['kind']=='model_request')
    yield 'expanded_provider_fixture',dict(status=result['status'],estimate=request['estimated_context'],
                                           wire_bytes=len(json.dumps(request['payload']).encode()))

    class Slow:
        def complete(self,payload,timeout):
            time.sleep(timeout+.25)
            return answer()
    start = time.monotonic()
    result,_,_ = run(Slow(),profile=Profile(limits=Limits(wall_seconds=.3)))
    yield 'noncooperative_provider',dict(status=result['status'],limit_seconds=.3,
                                        returned_after_seconds=round(time.monotonic()-start,3))

    # Model gateway fixture with no results. Distinguish valid empty pages from outages.
    access = f.access()
    access.transport = lambda url,timeout: (200,{'resourceType':'Bundle','type':'searchset','entry':[]})
    result,audit,_ = run(FakeModel([read,answer()]),access=access)
    yield 'empty_page_control',dict(status=result['status'],**audit['actions'][0])


if __name__ == '__main__':
    fixture = AgentTests()
    fixture.setUp()
    try:
        print(json.dumps(dict(probe(fixture)),indent=2))
    finally:
        fixture.doCleanups()
