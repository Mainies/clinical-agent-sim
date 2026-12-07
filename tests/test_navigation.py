"""Exercise chart discovery, transport contracts and provider isolation with synthetic data."""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

from clinical_sim.agent import ModelConfig, RunLog, normalize_response
from clinical_sim.capabilities import Preset
from clinical_sim.fhir_access import FhirAccess, ToolInputError
from clinical_sim.harness import Profile
from clinical_sim.mcp_client import chart_session
from clinical_sim.navigation import OBSERVATION_CATEGORY, search_index, section_for


class NavigationTests(unittest.TestCase):
    def test_navigation_exposes_only_bounded_query_vocabulary(self):
        category = {'system': OBSERVATION_CATEGORY, 'code': 'survey'}
        observation = {'resourceType': 'Observation', 'category': [{'coding': [category, category]}],
                       'code': {'coding': [{'code': 'imaging'}, {'code': 'imaging'}, {'code': 'private-code'}]},
                       'valueString': 'private-result'}
        records = [observation, {'resourceType': 'Condition', 'code': {'text': 'private-diagnosis'}},
                   {'resourceType': 'DocumentReference'}, {'resourceType': 'MedicationAdministration'}]
        self.assertEqual(search_index(records), search_index(reversed(records)))
        index = search_index(records)
        self.assertEqual(index['Observation filters'], {'category': {'survey': 1}, 'code': {'imaging': 1}})
        self.assertEqual(index['sections']['findings'], {'Observation': 1})
        self.assertNotIn('private', json.dumps(index))
        self.assertEqual(section_for(dict(observation, category=[])), 'results')
        self.assertEqual(section_for({'resourceType': 'DocumentReference', 'description': 'Demographics'}), 'patient')

    def test_restricted_profile_guide_matches_tools(self):
        access = SimpleNamespace(patient_ref='Patient/p', snapshot_info={}, expected={})
        profile = Profile(renderer='compact', chart_index=True, tools=('fhir_read',))
        opening = profile.messages(access, 'Question')[1]['content']
        self.assertIn('fhir_read', opening)
        for hidden in ('Snapshot resource counts', 'fhir_search', 'fhir_next_page', 'Supported parameters'):
            self.assertNotIn(hidden, opening)

    def test_mcp_discovery_matches_registry_and_preset_bindings(self):
        profile = Profile(tools=('fhir_search',), presets=(
            Preset('labs', '1', 'Read observations', 'fhir_search', {'resource_type': 'Observation'}),))
        registry = profile.registry()
        access = FhirAccess({'entry': [{'resource': {'resourceType': 'Patient', 'id': 'p'}}]})

        async def exercise(log):
            async with chart_session(access, log, 3, 30, 'inprocess', registry) as chart:
                schemas = {t['function']['name']: t['function']['parameters'] for t in chart.tools}
                self.assertEqual(schemas, {k: e['input_schema'] for k, e in registry.entries.items()})
                for name, args in [('fhir_search', {'resource_type': 'Binary', 'params': {'patient': 'p'}}),
                                   ('labs', {'params': {'patient': 'p'}, 'resource_type': 'Patient'}),
                                   ('labs', {'params': {'patient': 'p', 'intent': 'order'}}),
                                   ('labs', {'params': {'patient': 'p', '_count': '11'}})]:
                    self.assertFalse(Draft202012Validator(schemas[name]).is_valid(args))
                    with self.assertRaises(ToolInputError):
                        await chart.execute(name, args, 5)
                self.assertEqual(access.audit, [])

        with TemporaryDirectory() as tmp:
            asyncio.run(exercise(RunLog(Path(tmp))))


class ProviderTests(unittest.TestCase):
    def test_environment_key_is_scoped_to_its_provider(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'example'}, clear=True):
            self.assertEqual(ModelConfig.from_env().api_key, 'example')
            os.environ['CLINICAL_MODEL_BASE_URL'] = 'https://api.openai.com.example/v1'
            self.assertFalse(ModelConfig.from_env().api_key)
            os.environ['CLINICAL_MODEL_API_KEY'] = 'explicit'
            self.assertEqual(ModelConfig.from_env().api_key, 'explicit')

    def test_responses_adapter_never_promotes_incomplete_output(self):
        item = dict(type='message', role='assistant', content=[dict(type='output_text', text='fragment')])
        result = dict(model='fixture', status='completed', output=[item])
        self.assertEqual(normalize_response(result)['choices'][0]['finish_reason'], 'stop')
        call = dict(type='function_call', call_id='a', name='fhir_read', arguments='{}')
        self.assertEqual(normalize_response(dict(result, output=[call]))['choices'][0]['finish_reason'], 'tool_calls')
        for response, reason in [
            (dict(result, status='incomplete', incomplete_details={'reason': 'content_filter'}), 'content_filter'),
            (dict(result, output=[item, dict(item, content=[{'type': 'refusal'}])]), 'refusal'),
            (dict(result, output=[item, {'type': 'unknown'}]), 'invalid_response'),
        ]:
            choice = normalize_response(response)['choices'][0]
            self.assertEqual(choice['finish_reason'], reason)
            self.assertFalse(choice['message']['content'])
            self.assertFalse(choice['message']['tool_calls'])
