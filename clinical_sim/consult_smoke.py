"""Read one search page per explicitly selected chart through real MCP and HAPI.

The scripted provider never sends chart data externally. Only aggregate counts
and sizes are printed. Temporary local traces are removed when the check ends.
"""
import argparse
import json
from pathlib import Path
import tempfile

from .agent import ModelConfig, RunLog
from .app import Workspace
from .rendering import ObservationRenderer
from .trace_review import review_directory


class ScriptedSearch:
    def __init__(self, patient):
        self.patient = patient
        self.observation = None

    def complete(self, payload, timeout):
        if payload['messages'][-1]['role'] == 'user':
            args = {'resource_type': 'Observation', 'params': {'patient': self.patient, '_count': '3'}}
            message = {'content': None, 'tool_calls': [{'type': 'function', 'id': 'check',
                        'function': {'name': 'fhir_search', 'arguments': json.dumps(args)}}]}
        else:
            self.observation = payload['messages'][-1]['content']
            message = {'content': 'Scripted transport check only.'}
        return {'choices': [{'message': message}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cohort', required=True, type=Path)
    parser.add_argument('--fhir-base', default='http://127.0.0.1:8088/fhir')
    parser.add_argument('charts', nargs='+')
    args = parser.parse_args()
    workspace = Workspace(cohort=args.cohort, fhir_base=args.fhir_base)
    with tempfile.TemporaryDirectory() as root:
        for identity in args.charts:
            workspace.select_case(identity)
            access = workspace.access(identity)
            model = ScriptedSearch(access.patient_ref)
            events = []
            log = RunLog(root, events.append)
            result = workspace.engine.run(access, ModelConfig(model='scripted'), 'Connection check',
                                          log, model=model)
            if result['status'] != 'completed':
                raise RuntimeError(result['status'])
            page = next(e['result'] for e in events if e['kind'] == 'tool_result')
            resources = [e['resource'] for e in page['fhir']['entry'] if e.get('resource', {}).get('resourceType') == 'Observation']
            if not resources or any('[Observation/' + r['id'] + ']' not in model.observation for r in resources):
                raise RuntimeError('Expected observation citations missing')
            audit = review_directory(log.directory)
            action = audit['actions'][0]
            if (action['retrieved_resources'] != len(resources) or not action['evidence_in_request']
                    or action['response_calls'] != [2]):
                raise RuntimeError('Trace does not account for the scripted exchange')
            raw = ObservationRenderer('raw_fhir').render('fhir_search', page)
            print(identity, len(resources), 'records', len(raw.encode()), 'raw bytes',
                  len(model.observation.encode()), 'compact bytes')


if __name__ == '__main__':
    main()
