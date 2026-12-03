"""Actual MCP sessions and LangGraph execution against synthetic records only."""
import asyncio
import hashlib
import uuid
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from clinical_sim.agent import ModelConfig, RunLog, run_agent
from clinical_sim.fhir_access import FhirAccess, ToolInputError
from clinical_sim.mcp_client import chart_session
import test_agent as agent_fixtures
from test_agent import FakeModel, answer, call
from test_ehr_http import Fixture


class GraphRegressionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = agent_fixtures.AgentTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_serial_and_graph_deliver_same_evidence_and_answer(self):
        f = self.fixture
        # Frozen before removing the duplicate serial runner. Both runners
        # delivered identical transcripts. The second digest includes MCP schemas.
        from clinical_sim.convert import make_bundle, project_patient
        from test_conversion import fixture
        with patch('clinical_sim.convert.uuid.uuid4', side_effect=[uuid.UUID(int=i) for i in range(1, 100)]):
            f.bundle, _, f.patient = make_bundle(project_patient(fixture()))
        request = {'resource_type': 'Observation', 'params': {'patient': f.patient}}
        model = FakeModel([call('fhir_search', request), call('finish_retrieval', {}), answer()])
        result = run_agent(f.access(), f.config, 'Question', RunLog(f.temp.name), model=model, tool_transport='inprocess')
        self.assertEqual((result['status'], result['actions'], result['model_calls']), ('completed', 1, 3))
        def digest(value):
            return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        self.assertEqual(digest([p['messages'] for p in model.requests]),
                         '80f42ff9a5d7feb2809600dd38f38ad3b5c6b729a7869973999b57643fe026c8')
        self.assertEqual(digest(model.requests),
                         '38defcd6906072a927e51d0c37c5c0cce25d5246378a6bde14fe3c0ac6688ad7')

    def test_multiple_calls_are_rejected_before_any_chart_request(self):
        f = self.fixture
        response = call('fhir_read', {'resource_type': 'Patient', 'id': f.patient.split('/')[1]})
        response['choices'][0]['message']['tool_calls'] *= 2
        access = f.access()
        result = run_agent(access, f.config, 'Question', RunLog(f.temp.name),
                           model=FakeModel([response]), tool_transport='inprocess')
        self.assertEqual(result['status'], 'invalid_model_response')
        self.assertFalse(access.audit)

    def test_langsmith_environment_cannot_enable_chart_upload(self):
        f = self.fixture
        with patch.dict(os.environ, {'LANGSMITH_TRACING': 'true', 'LANGCHAIN_TRACING_V2': 'true',
                                     'LANGSMITH_API_KEY': 'SYNTHETIC_NEVER_SEND'}), \
                patch('langsmith.client.Client.create_run', side_effect=AssertionError('External tracing')) as upload:
            result = run_agent(f.access(), f.config, 'Question', RunLog(f.temp.name),
                               model=FakeModel([answer()]), tool_transport='inprocess')
        self.assertEqual(result['status'], 'completed')
        upload.assert_not_called()


class McpStdioTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.addCleanup(self.fixture.close)

    def access(self):
        return FhirAccess(self.fixture.bundle, self.fixture.fhir_base)

    def test_stdio_graph_search_pagination_finalization_and_private_audit(self):
        class PagedModel:
            def __init__(self): self.requests = []
            def complete(self, payload, timeout):
                self.requests.append(copy.deepcopy(payload))
                if len(self.requests) == 1:
                    return call('fhir_search', {'resource_type': 'Observation',
                                               'params': {'patient': 'fixture-patient', '_count': '10'}})
                if len(self.requests) == 2:
                    observation = json.loads(payload['messages'][-1]['content'])
                    return call('fhir_next_page', {'url': observation['fhir']['link'][0]['url']})
                if len(self.requests) == 3: return call('finish_retrieval', {})
                return answer()
        model = PagedModel()
        log = RunLog(Path(self.fixture.temp.name) / 'runs')
        result = run_agent(self.access(), ModelConfig(api_key='DO_NOT_FORWARD_KEY'), 'Synthetic question', log, model=model)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual((result['actions'], result['model_calls']), (2, 4))
        self.assertNotIn('tools', model.requests[-1])
        self.assertEqual(model.requests[-1]['max_completion_tokens'], 1024)
        observations = [json.loads(m['content']) for m in model.requests[-1]['messages']
                        if m['role'] == 'tool' and m['content'].startswith('{')]
        self.assertEqual([len(x['fhir']['entry']) for x in observations], [10, 3])
        self.assertNotIn('http', observations[0])
        self.assertEqual(len((log.directory / 'mcp-http.jsonl').read_text().splitlines()), 2)
        for path in log.directory.iterdir():
            self.assertNotIn('DO_NOT_FORWARD_KEY', path.read_text())

    def test_scope_and_pagination_authority_do_not_cross_sessions(self):
        async def check():
            log = RunLog(Path(self.fixture.temp.name) / 'runs')
            async with chart_session(self.access(), log, 8, 30) as tools:
                for name, args in [
                    ('fhir_read', {'resource_type': 'Patient', 'id': 'foreign'}),
                    ('fhir_search', {'resource_type': 'Observation', 'params': {'patient': 'foreign'}}),
                    ('fhir_next_page', {'url': 'http://127.0.0.1:1/fhir?forged=1'}),
                    ('fhir_search', {'resource_type': 'Observation', 'params': {'patient': 'fixture-patient', '_include': '*'}}),
                    ('fhir_read', {'resource_type': 'Patient', 'id': 'fixture-patient', 'extra': 'reject'}),
                ]:
                    with self.assertRaises(ToolInputError): await tools.execute(name, args, 5)
                self.assertFalse(self.fixture.requests)
                result = await tools.execute('fhir_search', {'resource_type': 'Observation',
                                    'params': {'patient': 'fixture-patient'}}, 5)
                next_url = result['fhir']['link'][0]['url']
            async with chart_session(self.access(), RunLog(Path(self.fixture.temp.name) / 'runs'), 8, 30) as tools:
                with self.assertRaises(ToolInputError):
                    await tools.execute('fhir_next_page', {'url': next_url}, 5)
            self.assertEqual(len(self.fixture.requests), 1)
        asyncio.run(check())

    def test_server_budget_and_failed_fhir_are_not_clinical_results(self):
        async def check():
            async with chart_session(self.access(), RunLog(Path(self.fixture.temp.name) / 'runs'), 1, 30) as tools:
                args = {'resource_type': 'Patient', 'id': 'fixture-patient'}
                await tools.execute('fhir_read', args, 5)
                with self.assertRaises(OverflowError): await tools.execute('fhir_read', args, 5)
            self.assertEqual(len(self.fixture.requests), 1)
        asyncio.run(check())
        self.fixture.mode = 'unavailable'
        model = FakeModel([call('fhir_read', {'resource_type': 'Patient', 'id': 'fixture-patient'})])
        result = run_agent(self.access(), ModelConfig(api_key='synthetic'), 'Question',
                           RunLog(Path(self.fixture.temp.name) / 'runs'), model=model)
        self.assertEqual(result['status'], 'infrastructure_failure', result)
        self.assertIsNone(result['clinical_score'])
