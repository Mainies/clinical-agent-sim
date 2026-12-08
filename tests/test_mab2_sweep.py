"""Synthetic patient tracking, prompt isolation and server-limit checks."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from clinical_sim.mab2 import ContextLimitError, Model
from clinical_sim.mab2_patient_audit import annotate
from clinical_sim.mab2_sweep import ensure_context


class SweepTests(unittest.TestCase):
    def test_patient_tracking_only_uses_earlier_visible_results(self):
        def call(name, args):
            return dict(name=name, arguments=args, returned=False)
        search = dict(name='patient_search', arguments='{}', returned=True,
                      output=str(dict(resourceType='Bundle', total=1, entry=[
                          dict(resource=dict(resourceType='Patient',id='abc'))])))
        right = call('search','{"search_params":{"patient":"Patient/abc"}}')
        wrong = call('create','{"subject":{"reference":"Patient/other"}}')
        history = [dict(calls=[c]) for c in (search,right,wrong)]
        flags = annotate(history)
        self.assertEqual(right['patient'][0]['label'], 'Matches an earlier returned ID')
        self.assertIn('Outside earlier returned IDs', flags)
        self.assertIn('Proposed patient changed', flags)
        self.assertEqual(annotate([dict(calls=[right])]), [])
        self.assertEqual(right['patient'][0]['label'], 'No earlier returned ID to compare')

    def test_ambiguous_and_empty_results_are_distinct(self):
        history = [dict(calls=[dict(name='patient_search', returned=True,
                                    output=str(dict(resourceType='Bundle',total=n)))]) for n in (0,2)]
        self.assertEqual(set(annotate(history)), {'Repeated patient lookup','Empty lookup',
                                                'Multiple matches or more pages'})

    def test_context_must_be_verified_after_reload(self):
        args = SimpleNamespace(port=8000, model='google/medgemma-2-26B-A4B-it',
                               root='/fixture',manage_server=True)
        model = Mock()
        model.context_limit.return_value = 16384
        with patch('clinical_sim.mab2_sweep.subprocess.run') as launch:
            with self.assertRaisesRegex(RuntimeError, '65536'):
                ensure_context(args,model,65536)
            self.assertEqual(launch.call_args.kwargs['env']['MEDGEMMA_CONTEXT'],'65536')
            launch.reset_mock()
            self.assertEqual(ensure_context(args,model,16384),16384)
            launch.assert_not_called()

    def test_context_rejection_is_distinct_from_length_stop(self):
        model = Model(8000,'fixture')
        model.http.request = Mock(return_value=SimpleNamespace(
            status_code=400, text="maximum context length exceeded"))
        with self.assertRaises(ContextLimitError):
            model.chat([], [])

    def test_output_cap_and_no_thinking(self):
        model = Model(8000,'fixture')
        model.request = Mock()
        for cap in (1024,4096):
            model.max_tokens = cap
            model.chat([],[])
            payload = model.request.call_args.args[1]
            self.assertEqual(payload['max_tokens'],cap)
            self.assertFalse(payload['parallel_tool_calls'])
            self.assertFalse(payload['chat_template_kwargs']['enable_thinking'])
