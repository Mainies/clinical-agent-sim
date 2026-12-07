"""Shared routing for the chart and its bounded, search-only model index."""
from collections import Counter, defaultdict
from collections.abc import Iterable

from .fhir_access import SEARCH_PARAMS

OBSERVATION_CATEGORY = 'http://terminology.hl7.org/CodeSystem/observation-category'
FINDINGS = frozenset({'survey', 'exam', 'social-history'})
# Only navigation vocabulary is eligible. Never inventory tests, diagnoses,
# patient values or user-supplied display text in the model's opening index.
CATEGORIES = FINDINGS | {'laboratory', 'vital-signs', 'imaging', 'procedure', 'therapy', 'activity'}
PANELS = frozenset({'chief_complaint', 'history', 'exam', 'labs', 'imaging', 'other_data',
                    'triage', 'ed_vitals_charttime_only'})
SECTIONS = {
    'Patient': 'patient', 'Encounter': 'encounters',
    'Condition': 'problems', 'AllergyIntolerance': 'problems',
    'MedicationRequest': 'medications', 'MedicationAdministration': 'medications',
    'Medication': 'medications', 'MedicationStatement': 'medications',
    'DiagnosticReport': 'imaging', 'DocumentReference': 'notes',
}


def observation_categories(resource: dict) -> set[str]:
    return {coding['code'] for category in resource.get('category', [])
            for coding in category.get('coding', [])
            if coding.get('system') == OBSERVATION_CATEGORY and coding.get('code')}


def section_for(resource: dict) -> str:
    """Return one stable workspace section key per original FHIR resource."""
    kind = resource['resourceType']
    if kind == 'Observation':
        return 'findings' if observation_categories(resource) & FINDINGS else 'results'
    if kind == 'DocumentReference':
        if resource.get('description') == 'Demographics':
            return 'patient'
        if resource.get('description') == 'Chart scope and provenance':
            return 'other'
    return SECTIONS.get(kind, 'other')


def search_index(resources: Iterable[dict]) -> dict:
    """Count searchable resources and exact Observation filter tokens.

    The vocabulary is finite regardless of chart size. A record can have several
    codes, so each token count is distinct per resource and totals can overlap.
    """
    sections = defaultdict(Counter)
    categories, codes = Counter(), Counter()
    for resource in resources:
        kind = resource['resourceType']
        if kind not in SEARCH_PARAMS:
            continue
        sections[section_for(resource)][kind] += 1
        if kind == 'Observation':
            categories.update(observation_categories(resource) & CATEGORIES)
            codes.update({c.get('code') for c in resource.get('code', {}).get('coding', [])} & PANELS)
    index = {'sections': dict(sections)}
    if categories or codes:
        index['Observation filters'] = {key: counts for key, counts in
                                        [('category', categories), ('code', codes)] if counts}
    return index
