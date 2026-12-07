"""Reproduce two interoperability findings with synthetic data, without a network or model."""
import asyncio
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]

from mcp import Client
from clinical_sim.fhir_access import FhirAccess
from clinical_sim.mcp_server import build_server
from clinical_sim.trace_review import TraceError, review
from test_ehr_integrity import fixture
from test_working_memory import MemoryTests


def altered_search_accepted():
    events = MemoryTests().exercise(recall=False, responses_api=False)
    review(events)
    search = next(e for e in events if e['kind'] == 'tool_result' and e['name'] == 'fhir_search')
    search['http'][0]['url'] = 'http://127.0.0.1:8088/fhir/Observation?patient=another'
    try:
        review(events)
    except TraceError:
        return False
    return True


async def rejection():
    dispatches = []

    def unexpected(url, timeout):
        dispatches.append(url)
        raise AssertionError('A rejected request reached the transport')

    access = FhirAccess(fixture(), transport=unexpected)
    async with Client(build_server(access)) as client:
        result = await client.session.call_tool('fhir_search', {
            'resource_type': 'Observation', 'params': {'patient': 'Patient/another'}})
    if dispatches:
        raise AssertionError('Unexpected transport access')
    return dict(http_dispatches=0, is_error=result.is_error,
                structured_error=(result.structured_content or {}).get('error', {}).get('kind'))


if __name__ == '__main__':
    print(json.dumps(dict(altered_search_accepted=altered_search_accepted(),
                          cross_patient_rejection=asyncio.run(rejection())), indent=2))
