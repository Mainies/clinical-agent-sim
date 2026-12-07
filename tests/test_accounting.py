"""Synthetic request accounting. No provider connection or chart server needed."""
import json
import unittest
from unittest.mock import Mock

from clinical_sim.harness import BudgetController, Limits, Profile, UsageBudgetController
import test_agent as fixtures


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.log = Mock()
        self.messages = [{'role': 'user', 'content': 'a' * 6000}]
        self.limits = Limits(context_initial=9000, context_max=11000)
        self.budget = UsageBudgetController(self.limits)

    def admit(self, messages, *, controller=None, **wire):
        budget = controller or self.budget
        logical = budget.reserve(messages, [], self.log)
        payload = wire or dict(model='fixture', messages=messages)
        return budget.reserve_wire(payload, logical, self.log)

    def test_profile_modes_are_explicit(self):
        self.assertEqual((Profile().accounting, Profile().memory), ('bytes', 'off'))
        self.assertFalse(Profile(context_strategy='legacy', memory='coverage').legacy_transcript)
        for bad in [dict(accounting='tokens'), dict(memory='always')]:
            with self.assertRaises(ValueError):
                Profile(**bad)
        fixture = fixtures.AgentTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for memory in ['coverage', 'mask']:
            profile = Profile(accounting='usage', memory=memory, renderer='clinical_list')
            instructions = profile.messages(fixture.access(), 'Question')[0]['content']
            self.assertIn('fhir_read', instructions)
            self.assertIn('repeat an exact request', instructions)
            self.assertEqual('Masked content' in instructions, memory == 'mask')

    def test_rebase_on_latest_input_not_completion_or_cumulative_usage(self):
        self.assertEqual(self.admit(self.messages),
                         self.admit(self.messages, controller=BudgetController(self.limits)))
        self.budget.record_usage({'prompt_tokens': 1500, 'completion_tokens': 850})
        extended = self.messages + [{'role': 'tool', 'content': 'Δ' * 2500}]
        with self.assertRaises(OverflowError):
            self.admit(extended, controller=BudgetController(self.limits))
        estimate, _ = self.admit(extended)
        self.assertEqual(self.budget.basis, 'provider_usage')
        self.assertGreaterEqual(estimate, 1500 + 5000 + 1024 + self.limits.final_output)
        self.budget.record_usage({'prompt_tokens': 2900})
        rebased, _ = self.admit(extended)
        self.assertEqual(rebased, 2900 + 1024 + self.limits.final_output)

    def test_responses_wrapper_changes_are_charged_even_at_equal_wire_length(self):
        # Keep the logical transcript fixed. Only the prepared provider wrapper changes.
        wire = dict(model='fixture', input=self.messages, instructions='x' * 2000)
        self.admit(self.messages, **wire)
        self.budget.record_usage({'input_tokens': 1800, 'output_tokens': 500})
        wire['instructions'] = 'y' * 2000
        estimate, size = self.admit(self.messages, **wire)
        self.assertEqual(size, len(json.dumps(wire).encode()))
        self.assertGreaterEqual(estimate, 1800 + 2000 + 1024 + self.limits.final_output)
        self.budget.record_usage({'input_tokens': 2200})
        wire['instructions'] = 'z' * 8000
        with self.assertRaises(OverflowError):
            self.admit(self.messages, **wire)

    def test_missing_or_invalid_usage_discards_previous_anchor(self):
        baseline = self.admit(self.messages)
        for missing in [None, {}, {'prompt_tokens': True}, {'input_tokens': -3}, {'total_tokens': 10}]:
            self.budget.record_usage({'prompt_tokens': 1500})
            self.assertLess(self.admit(self.messages)[0], baseline[0])
            self.budget.record_usage(missing)
            self.assertEqual(self.admit(self.messages), baseline)
            self.assertEqual(self.budget.basis, 'bytes')

    def test_append_does_not_discount_reported_input_above_wire_size(self):
        self.admit(self.messages)
        self.budget.record_usage({'input_tokens': 8950})
        with self.assertRaises(OverflowError):
            self.admit(self.messages + [{'role': 'tool', 'content': 'next'}])

    def test_large_replacement_can_use_full_byte_bound_after_masking(self):
        self.admit(self.messages)
        self.budget.record_usage({'input_tokens': 3000})
        masked = [{'role': 'user', 'content': 'Earlier result masked'}]
        self.assertEqual(self.admit(masked), self.admit(masked, controller=BudgetController(self.limits)))
        self.assertEqual(self.budget.basis, 'bytes')
