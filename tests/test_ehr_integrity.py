"""Fault-injection tests: a connected server must not imply a complete chart."""
import base64
import copy
import unittest
from urllib.parse import urlsplit

from clinical_sim.fhir_access import FhirAccess, InfrastructureError, decoded_attachments


def fixture():
    return {'resourceType':'Bundle', 'entry':[{'resource':r} for r in [
        {'resourceType':'Patient','id':'p'},
        {'resourceType':'Observation','id':'o1','status':'final',
         'subject':{'reference':'Patient/p'},'valueQuantity':{'value':0,'unit':'mg/L'}},
        {'resourceType':'Observation','id':'o2','status':'corrected',
         'subject':{'reference':'Patient/p'},'valueCodeableConcept':{'text':'Not detected'}},
    ]]}


def search(resources, next_url=None):
    result={'resourceType':'Bundle','type':'searchset','entry':[{'resource':r} for r in resources]}
    if next_url:
        result['link']=[{'relation':'next','url':next_url}]
    return result


class EhrIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.bundle=fixture()
        self.resources=[e['resource'] for e in self.bundle['entry']]

    def chart_transport(self, observations):
        def transport(url,timeout):
            return 200,search(self.resources[:1] if urlsplit(url).path.endswith('/Patient') else observations)
        return transport

    def test_missing_search_match_is_not_a_complete_chart(self):
        access=FhirAccess(self.bundle,transport=self.chart_transport(self.resources[1:2]))
        with self.assertRaises(InfrastructureError):
            access.chart()

    def test_duplicate_results_are_not_a_complete_chart(self):
        access=FhirAccess(self.bundle,transport=self.chart_transport(self.resources[1:]+self.resources[1:2]))
        with self.assertRaises(InfrastructureError):
            access.chart()

    def test_read_of_one_resource_cannot_return_another_allowed_resource(self):
        access=FhirAccess(self.bundle,transport=lambda url,timeout:(200,self.resources[1]))
        with self.assertRaises(InfrastructureError):
            access.execute('fhir_read',{'resource_type':'Patient','id':'p'})

    def test_search_cannot_return_a_different_resource_type(self):
        access=FhirAccess(self.bundle,transport=lambda url,timeout:(200,search(self.resources[:1])))
        with self.assertRaises(InfrastructureError):
            access.execute('fhir_search',{'resource_type':'Observation','params':{'patient':'Patient/p'}})

    def test_search_must_return_a_search_bundle(self):
        access=FhirAccess(self.bundle,transport=lambda url,timeout:(200,self.resources[1]))
        with self.assertRaises(InfrastructureError):
            access.execute('fhir_search',{'resource_type':'Observation','params':{'patient':'Patient/p'}})

    def test_missing_allowlisted_resource_is_an_infrastructure_failure(self):
        access=FhirAccess(self.bundle,transport=lambda url,timeout:(404,{'resourceType':'OperationOutcome','issue':[]}))
        with self.assertRaises(InfrastructureError):
            access.execute('fhir_read',{'resource_type':'Patient','id':'p'})

    def test_error_outcome_in_successful_search_is_not_an_empty_result(self):
        outcome={'resourceType':'OperationOutcome','issue':[{'severity':'error','code':'incomplete'}]}
        access=FhirAccess(self.bundle,transport=lambda url,timeout:(200,search([outcome])))
        with self.assertRaises(InfrastructureError):
            access.execute('fhir_search',{'resource_type':'Observation','params':{'patient':'Patient/p'}})

    def test_rejected_page_cannot_escape_in_audit_or_authorise_pagination(self):
        other = {'resourceType': 'Observation', 'id': 'foreign-marker',
                 'subject': {'reference': 'Patient/another'}}
        link = 'http://127.0.0.1:8088/fhir?_getpages=fixture'
        access = FhirAccess(self.bundle, transport=lambda url, timeout: (200, search([other], link)))
        with self.assertRaises(InfrastructureError):
            access.execute('fhir_search', {'resource_type': 'Observation', 'params': {'patient': 'Patient/p'}})
        self.assertEqual(len(access.audit), 1)
        self.assertNotIn('foreign-marker', repr(access.audit))
        self.assertNotIn(link, access.next_links)

    def test_duplicate_snapshot_identity_rejected(self):
        self.bundle['entry'].append(copy.deepcopy(self.bundle['entry'][1]))
        with self.assertRaises(ValueError):
            FhirAccess(self.bundle)

    def test_one_patient_bundle_cannot_contain_another_patients_result(self):
        self.bundle['entry'][1]['resource']['subject']['reference']='Patient/another-patient'
        with self.assertRaises(ValueError):
            FhirAccess(self.bundle)

    def test_filtered_search_can_be_empty_without_claiming_chart_completeness(self):
        access=FhirAccess(self.bundle,transport=lambda url,timeout:(200,search([])))
        result=access.execute('fhir_search',{'resource_type':'Observation','params':{'patient':'Patient/p','code':'no-match'}})
        self.assertEqual(result['fhir']['entry'],[])

    def test_snapshot_does_not_mutate_when_caller_changes_input(self):
        access=FhirAccess(self.bundle)
        self.bundle['entry'][1]['resource']['valueQuantity']['value']=999
        self.assertEqual(access.expected['Observation/o1']['valueQuantity']['value'],0)

    def test_corrupt_inline_attachment_is_infrastructure_failure(self):
        for data in ['not valid base64!',base64.b64encode(b'\xff\xfe').decode()]:
            with self.subTest(data=data), self.assertRaises(InfrastructureError):
                decoded_attachments({'resourceType':'DocumentReference','id':'d','content':[
                    {'attachment':{'contentType':'text/plain','data':data}}]})

    def test_successful_pagination_includes_every_record_once(self):
        next_url='http://127.0.0.1:8088/fhir?_getpages=fixture'
        def transport(url,timeout):
            if url==next_url:
                return 200,search(self.resources[2:])
            if urlsplit(url).path.endswith('/Patient'):
                return 200,search(self.resources[:1])
            return 200,search(self.resources[1:2],next_url)
        access=FhirAccess(self.bundle,transport=transport)
        chart=access.chart()
        self.assertEqual(len(chart['resources']),3)
        self.assertEqual(len(access.audit),3)


if __name__=='__main__':
    unittest.main()
