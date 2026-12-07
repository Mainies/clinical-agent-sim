"""Batch feasibility probe must never mistake partial HTTP success for a matching page."""
import unittest

from scripts.probe_view_batch import batch_payload, unpack


class BatchProbeTests(unittest.TestCase):
    def test_request_is_get_only_with_no_supplied_urls_or_query_strings(self):
        refs = ['Observation/a', 'Observation/b']
        self.assertEqual([e['request'] for e in batch_payload(refs)['entry']],
                         [dict(method='GET', url=ref) for ref in refs])
        for invalid in ('Observation/..', 'Observation/b?x=1', 'https://example.org/x', refs[0]):
            with self.assertRaises(ValueError):
                batch_payload([refs[0], invalid])

    def test_outer_success_cannot_hide_missing_failed_or_reordered_entries(self):
        refs = ['Observation/a', 'Observation/b']
        a, b = [dict(response={'status': '200 OK'}, resource={'resourceType': 'Observation', 'id': i})
                for i in ('a', 'b')]
        def response(entries):
            return dict(resourceType='Bundle', type='batch-response', entry=entries)
        self.assertEqual(unpack(response([a, b]), refs), [a['resource'], b['resource']])
        for entries in ([a], [b, a], [a, a], [a, dict(b, response={'status': '404 Not Found'})]):
            with self.assertRaises(ValueError):
                unpack(response(entries), refs)
