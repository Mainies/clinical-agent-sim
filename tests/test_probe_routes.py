"""Synthetic checks for the measurement tools, independent of a running EHR."""
import json
from pathlib import Path
import unittest

from scripts.probe_chart_routes import ROUTES, Route, rendered_refs


class ProbeTests(unittest.TestCase):
    def test_references_exclude_incidental_mentions(self):
        compact = 'Search page {"link":[]}\n[Observation/a]\nsubject {"reference":"Patient/b"}'
        raw = json.dumps({'fhir':{'entry':[{'resource':{'resourceType':'Observation','id':'a',
                           'subject':{'reference':'Patient/b'}}}]}})
        for text in (compact, raw):
            self.assertEqual(rendered_refs(text), {'Observation/a'})
        self.assertEqual(rendered_refs('Response withheld'), set())

    def test_pagination_uses_returned_next_link_before_next_search(self):
        model = Route('Patient/test',[('Observation',None),('Patient',None)])
        def choose(messages):
            response = model.complete(dict(messages=messages,tools=[]),timeout=1)
            call = response['choices'][0]['message']['tool_calls'][0]['function']
            return call['name'],json.loads(call['arguments'])
        self.assertEqual(choose([])[0],'fhir_search')
        messages = [dict(role='tool',content='Search page {"link":[{"relation":"next","url":"fixture"}]}')]
        self.assertEqual(choose(messages), ('fhir_next_page',{'url':'fixture'}))
        messages.append(dict(role='tool',content='Search page {"link":[]}'))
        self.assertEqual(choose(messages)[1]['params']['_id'],'test')
        self.assertEqual(choose(messages), ('finish_retrieval',{}))

    def test_development_questions_have_no_reference_payload(self):
        path = Path(__file__).resolve().parents[1]/'config/harness_cases_v1.json'
        pack = json.loads(path.read_text())
        self.assertEqual(pack['purpose'],'development')
        tasks = pack['tasks']
        self.assertEqual(len({t['id'] for t in tasks}),len(tasks))
        self.assertEqual({t['chart'] for t in tasks},{'chart-'+r[:3] for r in ROUTES})
        for task in tasks:
            self.assertEqual(set(task),{'id','chart','question'})
            self.assertTrue(task['question'].strip())
