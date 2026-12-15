"""Read-only, snapshot-scoped access to the real FHIR server.

The candidate gets JSON and decoded attachments, never local files. The resource
allowlist comes only from the public import bundle. Reads also check that source
fields have not drifted since conversion; server-generated metadata is retained.
"""
import base64
import binascii
import copy
import json
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

from .api_smoke import field_matches
from .snapshot import PUBLIC_FIELDS, read_publication, restricted


# Frozen supported interface, not an inventory of which resources a case has.
SEARCH_PARAMS = {
    'Patient': {'_id', '_count'},
    'Encounter': {'patient', '_id', '_count', 'date', 'status', 'type'},
    'Condition': {'patient', '_id', '_count', 'code', 'code:text', 'category', 'clinical-status', 'encounter'},
    'DocumentReference': {'patient', '_id', '_count', 'date', 'status', 'category', 'type', 'encounter'},
    'Observation': {'patient', '_id', '_count', 'code', 'code:text', 'date', 'status', 'category', 'encounter'},
    'DiagnosticReport': {'patient', '_id', '_count', 'code', 'code:text', 'date', 'status', 'category', 'encounter'},
    'MedicationRequest': {'patient', '_id', '_count', 'status', 'intent', 'authoredon', 'encounter'},
    'MedicationAdministration': {'patient', '_id', '_count', 'status', 'effective-time', 'context'},
    'MedicationStatement': {'patient', '_id', '_count', 'status', 'effective', 'context'},
    'Procedure': {'patient', '_id', '_count', 'code', 'code:text', 'date', 'status', 'encounter'},
    'AllergyIntolerance': {'patient', '_id', '_count', 'code', 'clinical-status'},
    'Immunization': {'patient', '_id', '_count', 'date', 'status'},
    'ImagingStudy': {'patient', '_id', '_count', 'started', 'status', 'encounter'},
    'CarePlan': {'patient', '_id', '_count', 'date', 'status', 'category', 'encounter'},
    'CareTeam': {'patient', '_id', '_count', 'status', 'encounter'},
}


class ToolInputError(ValueError):
    pass


class InfrastructureError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get_json(url, timeout=20):
    request = urllib.request.Request(url, headers={"Accept": "application/fhir+json", "Prefer": "handling=strict"})
    try:
        response = urllib.request.build_opener(NoRedirect).open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        response = error
    except (OSError, urllib.error.URLError) as error:
        raise InfrastructureError("FHIR server is unavailable") from error
    with response:
        status = response.status
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise InfrastructureError("FHIR response exceeds transport size limit; no partial response delivered")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise InfrastructureError("FHIR server returned invalid JSON") from error
    if not isinstance(body, dict):
        raise InfrastructureError("FHIR server returned a non-resource JSON value")
    if status >= 500 or status in (401, 403, 429) or 300 <= status < 400:
        raise InfrastructureError(f"FHIR server returned HTTP {status}")
    return status, body


def decoded_attachments(body):
    """Presentation only: preserve raw FHIR JSON and add UTF-8 attachment text."""
    resources = [e.get("resource", {}) for e in body.get("entry", [])] if body.get("resourceType") == "Bundle" else [body]
    decoded = []
    for resource in resources:
        attachments = [x.get("attachment", {}) for x in resource.get("content", [])]
        attachments += resource.get("presentedForm", [])
        for attachment in attachments:
            if attachment.get("contentType", "").split(";")[0] == "text/plain" and "data" in attachment:
                try:
                    text = base64.b64decode(attachment['data'], validate=True).decode('utf-8')
                except (binascii.Error, UnicodeError, ValueError, TypeError) as error:
                    raise InfrastructureError('Inline text attachment is corrupt or is not UTF-8; no partial chart delivered') from error
                decoded.append({"resource": f"{resource['resourceType']}/{resource['id']}",
                                "text": text})
    return decoded


def safe_outcome(body):
    """Keep machine-readable FHIR issues without unscoped diagnostics or narratives."""
    issues = []
    for issue in body.get('issue', []):
        severity = issue.get('severity')
        code = issue.get('code')
        issues.append({
            'severity': severity if severity in ('fatal', 'error', 'warning', 'information') else 'error',
            'code': code if isinstance(code, str) and re.fullmatch('[a-z-]{1,48}', code) else 'processing',
        })
    return {'resourceType': 'OperationOutcome', 'issue': issues}


class FhirAccess:
    def __init__(self, bundle, base="http://127.0.0.1:8088/fhir", transport=get_json, snapshot_info=None, *, chart_only=False):
        self.chart_only = chart_only or restricted(snapshot_info or {})
        if isinstance(bundle, (str, Path)):
            bundle, _, manifest, inherited = read_publication(bundle)
            self.chart_only |= inherited
            snapshot_info = {**(snapshot_info or {}), **manifest}
        self.public_bundle = copy.deepcopy(bundle)
        self.expected = {}
        for entry in bundle['entry']:
            resource = entry['resource']
            key = f"{resource['resourceType']}/{resource['id']}"
            if key in self.expected:
                raise ValueError('Duplicate resource identity in snapshot')
            self.expected[key] = copy.deepcopy(resource)
        patients = [r for r in self.expected if r.startswith("Patient/")]
        if len(patients) != 1:
            raise ValueError("The pilot requires exactly one patient")
        self.patient_ref = patients[0]
        patient_aliases = {self.patient_ref}
        for entry in bundle['entry']:
            r = entry['resource']
            if r.get('resourceType') == 'Patient' and entry.get('fullUrl'):
                patient_aliases.add(entry['fullUrl'])
        for resource in self.expected.values():
            for field in ('subject', 'patient'):
                if field in resource and resource[field].get('reference') not in patient_aliases:
                    raise ValueError('Snapshot contains an unresolved or foreign patient reference')
        self.snapshot_info = {k:v for k,v in (snapshot_info or {}).items()
                              if k in PUBLIC_FIELDS}
        parts = urllib.parse.urlsplit(base)
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or parts.username:
            raise ValueError("FHIR pilot must use a loopback server")
        self.base = base.rstrip("/")
        self.transport = transport
        self.next_links = set()
        self.page_types = {}
        self.seen = set()
        self.audit = []
        self.view_index = None
        self.review_index = None
        self.observation_index = None

    def _validate_resource(self, resource):
        relative = f"{resource.get('resourceType')}/{resource.get('id')}"
        if relative not in self.expected:
            raise InfrastructureError("Server returned a resource outside the fixed snapshot")
        if set(resource) - set(self.expected[relative]) - {"meta"}:
            raise InfrastructureError("Server resource contains fields outside the fixed snapshot")
        for key, value in self.expected[relative].items():
            if not field_matches(key, value, resource.get(key)):
                raise InfrastructureError("FHIR resource differs from the fixed snapshot")

    def execute(self, name, arguments, timeout=20):
        if not isinstance(arguments, dict):
            raise ToolInputError("Tool arguments must be an object")
        if name == 'observation_search':
            from . import observation_search
            from .view_access import read_sources
            if self.observation_index is None:
                self.observation_index = observation_search.index_for(self.expected.values())
            page, refs = observation_search.select(self.observation_index, arguments)
            return observation_search.page_result(page, read_sources(self, refs, timeout))
        if name == 'chart_review':
            from .review_access import read_page
            return read_page(self, arguments, timeout)
        if name == 'clinical_view':
            from .view_access import read_page
            return read_page(self, arguments, timeout)
        expected_read, search_type = None, None
        if name == "fhir_capabilities":
            if arguments:
                raise ToolInputError("No arguments expected")
            url = self.base + "/metadata"
        elif name == "fhir_read":
            if set(arguments) != {"resource_type", "id"}:
                raise ToolInputError("Expected resource_type and id")
            relative = f"{arguments['resource_type']}/{arguments['id']}"
            if relative not in self.expected:
                raise ToolInputError("Resource is outside this snapshot or does not exist")
            expected_read = relative
            url = self.base + "/" + relative
        elif name == "fhir_search":
            if set(arguments) != {"resource_type", "params"}:
                raise ToolInputError("Expected resource_type and params")
            resource_type, params = arguments["resource_type"], arguments["params"]
            search_type = resource_type
            allowed_types = SEARCH_PARAMS
            if not isinstance(resource_type, str) or resource_type not in allowed_types or not isinstance(params, dict):
                raise ToolInputError("Unsupported resource type or search parameters")
            allowed_params = SEARCH_PARAMS[resource_type]
            if set(params) - allowed_params or not all(isinstance(v, str) for v in params.values()):
                raise ToolInputError("Use supported FHIR search parameters with string values; includes/chained searches are not exposed")
            scope_key = "_id" if resource_type == "Patient" else "patient"
            scopes = {self.patient_ref.split("/")[1]} if resource_type == "Patient" else {self.patient_ref, self.patient_ref.split("/")[1]}
            if params.get(scope_key) not in scopes:
                raise ToolInputError(f"Search must explicitly constrain {scope_key} to this patient")
            for key in ('encounter', 'context'):
                if key in params and params[key] not in {r for r in self.expected if r.startswith('Encounter/')}:
                    raise ToolInputError('Encounter filter must reference an encounter in this snapshot')
            if not re.fullmatch(r"[0-9]+", params.get("_count", "10")) or not 1 <= int(params.get("_count", "10")) <= 10:
                raise ToolInputError("_count must be from 1 to 10")
            query = dict(params)
            query.setdefault("_count", "10")
            url = self.base + "/" + resource_type + "?" + urllib.parse.urlencode(query)
        elif name == "fhir_next_page":
            if set(arguments) != {"url"} or not isinstance(arguments["url"], str) or arguments["url"] not in self.next_links:
                raise ToolInputError("Use a next-page URL returned earlier in this run")
            url = arguments["url"]
            search_type = self.page_types[url]
        else:
            raise ToolInputError("Unknown tool")
        status, body = self.transport(url, timeout=timeout)
        # Never persist an unvalidated body, even on the private MCP failure path.
        receipt = {"method": "GET", "url": url, "status": status}
        self.audit.append(receipt)
        page_ids, next_links = set(), set()
        if not isinstance(body, dict):
            raise InfrastructureError('FHIR server returned a non-resource JSON value')
        if status >= 500 or status in (401, 403, 408, 429):
            raise InfrastructureError(f'FHIR service unavailable or denied access (HTTP {status})')
        if expected_read and status != 200:
            raise InfrastructureError(f'Allowlisted resource read failed with HTTP {status}; snapshot is unavailable')
        if status == 200:
            if name == "fhir_capabilities":
                if body.get("resourceType") != "CapabilityStatement" or body.get("fhirVersion") != "4.0.1":
                    raise InfrastructureError("Expected an R4 CapabilityStatement")
            elif search_type is not None:
                if body.get('resourceType') != 'Bundle' or body.get("type") != "searchset":
                    raise InfrastructureError("Expected a search Bundle")
                for entry in body.get("entry", []):
                    if entry.get("resource", {}).get("resourceType") == "OperationOutcome":
                        if any(i.get('severity') in ('error','fatal') for i in entry['resource'].get('issue',[])):
                            raise InfrastructureError('FHIR search reported an error; results may be incomplete')
                        entry['resource'] = safe_outcome(entry['resource'])
                        continue
                    resource = entry.get('resource', {})
                    if resource.get('resourceType') != search_type:
                        raise InfrastructureError('Search returned the wrong resource type')
                    identity = f"{resource.get('resourceType')}/{resource.get('id')}"
                    if identity in page_ids:
                        raise InfrastructureError('Search returned duplicate resources')
                    page_ids.add(identity)
                    self._validate_resource(resource)
                for link in body.get("link", []):
                    if link.get("relation") == "next":
                        target = urllib.parse.urlsplit(link["url"])
                        origin = urllib.parse.urlsplit(self.base)
                        if (target.scheme, target.netloc, target.path) != (origin.scheme, origin.netloc, origin.path) and not (
                            (target.scheme, target.netloc) == (origin.scheme, origin.netloc) and target.path.startswith(origin.path + "/")):
                            raise InfrastructureError("Server pagination left the authorized FHIR base")
                        next_links.add(link['url'])
            else:
                if f"{body.get('resourceType')}/{body.get('id')}" != expected_read:
                    raise InfrastructureError('Read returned a different resource from the one requested')
                self._validate_resource(body)
        elif body.get("resourceType") != "OperationOutcome":
            raise InfrastructureError("FHIR error response is not an OperationOutcome")
        if status != 200:
            body = safe_outcome(body)
        attachments = decoded_attachments(body)
        self.seen.update(page_ids)
        if expected_read:
            self.seen.add(expected_read)
        self.next_links.update(next_links)
        self.page_types.update(dict.fromkeys(next_links, search_type))
        receipt['body'] = copy.deepcopy(body)
        return {"http_status": status, "fhir": body, "decoded_attachments": attachments}

    def chart(self):
        """Human viewer retrieval is separate from candidate observations."""
        resources = []
        found = set()
        present_types = {r.split('/')[0] for r in self.expected}
        for resource_type in SEARCH_PARAMS:
            if resource_type not in present_types:
                continue
            scope = {'_id': self.patient_ref.split('/')[1]} if resource_type == 'Patient' else {'patient':self.patient_ref}
            result = self.execute("fhir_search", {"resource_type": resource_type, "params": {**scope, "_count": "10"}})
            seen_links = set()
            while True:
                if result["http_status"] != 200:
                    raise InfrastructureError("Chart search failed")
                for entry in result['fhir'].get('entry', []):
                    resource = entry.get('resource', {})
                    if resource.get('resourceType') == 'OperationOutcome':
                        continue
                    identity = f"{resource.get('resourceType')}/{resource.get('id')}"
                    if identity in found:
                        raise InfrastructureError('Chart pagination returned duplicate resources')
                    found.add(identity)
                    resources.append(resource)
                next_url = next((x["url"] for x in result["fhir"].get("link", []) if x["relation"] == "next"), None)
                if not next_url:
                    break
                if next_url in seen_links or len(seen_links) >= len(self.expected) + 1:
                    raise InfrastructureError("Unexpected chart pagination")
                seen_links.add(next_url)
                result = self.execute("fhir_next_page", {"url": next_url})
        # Supporting resources have no patient search parameter; read only exact
        # IDs from this human viewer's snapshot allowlist.
        for relative in sorted(self.expected):
            resource_type, identity = relative.split('/')
            if resource_type not in SEARCH_PARAMS:
                result = self.execute('fhir_read', {'resource_type':resource_type,'id':identity})
                if result['http_status'] != 200:
                    raise InfrastructureError('Supporting resource read failed')
                resources.append(result['fhir'])
                found.add(relative)
        if found != set(self.expected):
            raise InfrastructureError('Chart retrieval is incomplete; expected snapshot resources are missing')
        return {"patient_reference": self.patient_ref, "resources": resources, "snapshot_info":self.snapshot_info,
                "decoded_attachments": decoded_attachments({"resourceType": "Bundle", "entry": [{"resource": r} for r in resources]})}
