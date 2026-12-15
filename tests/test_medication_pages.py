"""Synthetic regressions for bounded medication navigation and replay."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from clinical_sim.agent import ModelConfig, RunLog
from clinical_sim.chart_operations import build_operations
from clinical_sim.fhir_access import FhirAccess, InfrastructureError, ToolInputError
from clinical_sim.graph_runner import ConsultationEngine
from clinical_sim.harness import Profile
from clinical_sim.review_access import index_for, select
from clinical_sim.trace_review import TraceError, check_review, check_view, review_directory
from test_agent import FakeModel, answer, call


ROOT = Path(__file__).resolve().parents[1]
ORDER = 'MedicationRequest/a'
EVENT = 'MedicationAdministration/'
OVERVIEW = dict(view='medication_review')
DETAIL = dict(view='medication_events', order_ref=ORDER)


def order(identity='a'):
    return dict(resourceType='MedicationRequest', id=identity, status='active', intent='order',
                subject={'reference': 'Patient/p'}, medicationCodeableConcept={'text': 'Example'})


def event(identity, title='Example', request=ORDER, status='completed'):
    row = dict(resourceType='MedicationAdministration', id=identity, status=status,
               subject={'reference': 'Patient/p'}, medicationCodeableConcept={'text': title})
    if request:
        row['request'] = {'reference': request}
    return row


def linked(row, reference='Medication/m', **fields):
    row.pop('medicationCodeableConcept')
    row['medicationReference'] = dict(reference=reference, **fields)
    return row


def medicine(identity='m', label='StudyAlpha'):
    return dict(resourceType='Medication', id=identity,
                code=dict(coding=[dict(system='urn:example', code=identity, display=label)]))


def fixture(records):
    records = [dict(resourceType='Patient', id='p'), *records]
    server = {r['resourceType'] + '/' + r['id']: deepcopy(r) for r in records}
    reads = []

    def read(url, timeout):
        ref = url.removeprefix(access.base + '/')
        reads.append(ref)
        return 200, dict(server[ref], meta={'versionId': '9'})

    bundle = dict(resourceType='Bundle', entry=[dict(resource=r) for r in records])
    access = FhirAccess(bundle, transport=read)
    return access, server, reads


class MedicationPages(unittest.TestCase):
    def test_reference_resolution_preserves_membership_and_nonadministrations(self):
        for third in [event('c', 'StudyAlpha'), linked(event('c')), linked(event('c'), display='StudyAlpha')]:
            records = [medicine(), order(), event('a', 'StudyAlpha'), event('b', 'StudyAlpha'), third,
                       event('d', 'StudyAlpha', status='not-done'), event('e', 'StudyBeta')]
            access, _, _ = fixture(records)
            rows = access.execute('chart_review', dict(DETAIL, query='studyalpha'))['view']['rows']
            self.assertEqual([r['status'] for r in rows], ['completed'] * 3 + ['not-done'])
            browser = build_operations([dict(r, meta={'versionId': '9'}) for r in records])
            self.assertEqual(rows, browser['medication_events'][:4])

    def test_order_preview_reads_each_independent_definition_once(self):
        records = [medicine(), medicine('b', 'StudyBeta'), linked(order(), 'Medication/b'),
                   linked(event('a')), linked(event('b'))]
        access, server, reads = fixture(records)
        page = access.execute('chart_review', dict(OVERVIEW, query='StudyAlpha'))
        row, = page['view']['rows']
        self.assertEqual((row['title'], row['preview']['title']), ('StudyBeta', 'StudyAlpha'))
        self.assertEqual(row['preview']['medication_source'], dict(ref='Medication/m', version='9'))
        self.assertCountEqual(reads, [ORDER, EVENT+'a', 'Medication/m', 'Medication/b'])
        self.assertCountEqual([s['reference'] for s in page['support_receipts']], ['Medication/m', 'Medication/b'])
        for tool, args in [('chart_review', DETAIL), ('clinical_view', dict(view='medication_administration'))]:
            reads.clear()
            page = access.execute(tool, args)
            self.assertEqual(reads.count('Medication/m'), 1)
            self.assertNotIn('Medication/b', reads)
            self.assertEqual([s['reference'] for s in page['sources']], [EVENT+'a', EVENT+'b'])
        server['Medication/m']['code']['text'] = 'Changed after cutoff'
        for tool, args in [('chart_review', OVERVIEW), ('clinical_view', dict(view='medication_administration'))]:
            with self.assertRaises(InfrastructureError):
                access.execute(tool, args)
        self.assertNotIn('Changed after cutoff', str(access.audit))

    def test_unsupported_links_stay_unresolved_and_disagreement_remains_visible(self):
        refs = ['Medication/m/_history/1', 'https://outside.invalid/Medication/m', 'Medication/absent', '#m']
        records = [medicine(), linked(event('a', request=None), display='Recorded name'),
                   *(linked(event(str(i), request=None), ref) for i, ref in enumerate(refs))]
        access, _, reads = fixture(records)
        rows = access.execute('chart_review', dict(view='medication_events'))['view']['rows']
        matched, = [r for r in rows if 'medication_source' in r]
        self.assertEqual(matched['title'], 'StudyAlpha')
        self.assertIn(dict(label='Differing reference display', value='Recorded name'), matched['fields'])
        self.assertEqual(sum('unresolved' in r['title'] for r in rows), len(refs))
        self.assertEqual(set(reads) - {r['ref'] for r in rows}, {'Medication/m'})

    def test_only_comparable_disagreeing_business_identifiers_warn(self):
        target = medicine()
        target['identifier'] = [dict(system='urn:one', value='id-on-target')]
        for system, value, warning in [('urn:one', 'id-on-event', True), ('urn:two', 'id-on-event', False),
                                       ('urn:one', 'id-on-target', False)]:
            record = linked(event('a', request=None), identifier=dict(system=system, value=value))
            access, _, _ = fixture([target, record])
            row, = access.execute('chart_review', dict(view='medication_events'))['view']['rows']
            self.assertEqual('Medication identifier differs' in str(row), warning)
            self.assertNotIn('id-on-', str(row))

    def test_mcp_support_replay_and_source_credit(self):
        profile = Profile.load(ROOT / 'config/chart-review.json')
        for tool, args in [('chart_review', dict(DETAIL, query='StudyAlpha')),
                           ('clinical_view', dict(view='medication_administration'))]:
            access, _, _ = fixture([medicine(), order(), linked(event('a'))])
            model = FakeModel([call(tool, args), answer(f'[{EVENT}a] [Medication/m]')])
            with TemporaryDirectory() as folder:
                events = []
                log = RunLog(folder, events.append)
                result = ConsultationEngine(profile, transport='inprocess').run(
                    access, ModelConfig(api_key='fixture'), 'Which medicine?', log, model=model)
                self.assertEqual(result['citations'], {EVENT+'a': 'view_only', 'Medication/m': 'chart_only'})
                self.assertIn('StudyAlpha', str(model.requests[-1]))
                self.assertNotIn('support_receipts', str(model.requests[-1]))
                review_directory(log.directory)
                opening = next(e for e in events if e['kind'] == 'started')
                exchange = next(e for e in events if e['kind'] == 'tool_result')
                check = check_view if tool == 'clinical_view' else check_review
                check(exchange, opening)
                exchange['http'] = [r for r in exchange['http'] if r['body']['resourceType'] != 'Medication']
                with self.assertRaises(TraceError):
                    check(exchange, opening)

    def test_record_local_clinical_v2_and_review_v4_replay(self):
        from clinical_sim.evidence import resources
        from clinical_sim.provenance import record_ids

        record = linked(event('a', request=None))
        ref = EVENT+'a'
        row = dict(ref=ref, title='Medication/m', status='completed', fields=[])
        receipt = record_ids(resources({'fhir': record}))
        profile = Profile.load(ROOT / 'config/chart-review.json')
        for tool, view, version in [('clinical_view', 'medication_administration', '2'),
                                    ('chart_review', 'medication_events', '4')]:
            entry = deepcopy(profile.registry().entries[tool])
            entry['output_schema']['properties']['view']['properties']['version']['const'] = version
            page = dict(name=view, version=version, offset=0, total=1, next_offset=None, rows=[row])
            result = dict(http_status=200, view=page, sources=receipt)
            index = {view: [ref]}
            if tool == 'chart_review':
                prior = dict(row, order_ref=None, fields=[dict(label='Order link',
                                                              value='No resolved request in this snapshot')])
                page.update(query='', rows=[prior])
                index = {'chart_review': {view: [dict(row=prior, dependencies=[])]}}
                result['support_receipts'] = []
            opening = dict(capabilities={tool: entry}, view_index=index, view_base='local')
            exchange = dict(name=tool, arguments=dict(view=view), result=result,
                            http=[dict(method='GET', status=200, url='local/'+ref, body=record)])
            (check_review if tool == 'chart_review' else check_view)(exchange, opening)

    def test_fanout_is_bounded_and_drift_is_checked_when_page_opens(self):
        for count in (1, 1000):
            access, server, reads = fixture([order(), *(event(f'e{i:04}') for i in reversed(range(count)))])
            result = access.execute('chart_review', OVERVIEW)
            row, = result['view']['rows']
            self.assertEqual(row['linked_count'], count)
            self.assertEqual(row['preview']['version'], '9')
            self.assertEqual(reads, [ORDER, EVENT + 'e0000'])
            self.assertEqual([s['reference'] for s in result['sources']], reads)
            reads.clear()
            page = access.execute('chart_review', DETAIL)['view']
            self.assertEqual(page['total'], count)
            self.assertEqual(page['next_offset'], 10 if count > 10 else None)
            self.assertEqual(len(reads), min(count, 10) + 1)
            server[EVENT + f'e{count-1:04}']['status'] = 'not-done'
            with self.assertRaises(InfrastructureError):
                access.execute('chart_review', dict(DETAIL, offset=count - 1))

    def test_unlinked_title_diversity_only_changes_directory_order(self):
        records = [event('b', 'A', request=None), event('a', 'A', request='MedicationRequest/missing'),
                   event('d', 'a', request=None), event('c', 'Distinct medicine', request=None)]
        access, _, _ = fixture(records)
        overview = access.execute('chart_review', OVERVIEW)['view']['rows']
        events = access.execute('chart_review', dict(view='medication_events'))['view']['rows']
        self.assertEqual([r['ref'] for r in overview], [EVENT + i for i in 'acdb'])
        self.assertEqual([r['ref'] for r in events], [EVENT + i for i in 'abcd'])
        self.assertTrue(all(r['order_ref'] is None for r in overview))
        self.assertEqual(overview, build_operations([dict(r, meta={'versionId': '9'})
                                                     for r in reversed(records)])['medication_review'])
        page = access.execute('chart_review', dict(OVERVIEW, query='distinct medicine', limit=1))['view']
        self.assertEqual([r['ref'] for r in page['rows']], [EVENT + 'c'])

    def test_filter_separates_same_name_orders_and_hidden_status(self):
        records = [order(), order('b'), event('a'), event('b', status='not-done'),
                   event('c', request='MedicationRequest/b')]
        access, _, reads = fixture(records)
        overview = access.execute('chart_review', dict(OVERVIEW, query='not-done'))['view']
        self.assertEqual(overview['total'], 0)
        self.assertEqual(reads, [])
        page = access.execute('chart_review', dict(DETAIL, query='not-done'))
        self.assertEqual(page['view']['order_ref'], ORDER)
        self.assertEqual([s['reference'] for s in page['sources']], [EVENT + 'b'])
        self.assertEqual([s['reference'] for s in page['support_receipts']], [ORDER])
        for args in [dict(OVERVIEW, order_ref=ORDER), dict(DETAIL, order_ref='MedicationRequest/missing')]:
            with self.assertRaises(ToolInputError):
                access.execute('chart_review', args)
        index = index_for(records)
        index['medication_review'][0]['row']['linked_count'] = 99
        with self.assertRaises(InfrastructureError):
            select(index, OVERVIEW)

    def test_preview_credit_and_filtered_paging_survive_mcp_replay(self):
        access, _, _ = fixture([order(), event('a'), event('b'), event('c')])
        profile = Profile.load(ROOT / 'config/focused.json')
        model = FakeModel([
            call('chart_review', OVERVIEW),
            call('chart_review', dict(DETAIL, limit=1, offset=1)),
            answer(' '.join(f'[{EVENT}{i}]' for i in 'abc')),
        ])
        with TemporaryDirectory() as folder:
            log = RunLog(folder, lambda event: None)
            result = ConsultationEngine(profile, transport='inprocess').run(
                access, ModelConfig(api_key='fixture'), 'What is recorded?', log, model=model)
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['citations'], {
                EVENT + 'a': 'view_only', EVENT + 'b': 'view_only', EVENT + 'c': 'chart_only',
            })
            self.assertEqual(result['audit']['views']['medication_review'], dict(delivered=1, total=1))
            self.assertEqual(result['audit']['issues']['partial_views'], 1)
            self.assertIn('1 of 1 rows', str(model.requests[1]))
            review_directory(log.directory)

    def test_old_interleaved_order_page_replays_with_its_recorded_dependencies(self):
        # Independently spell out the old wire page. Both events were read to
        # support its count, but neither was displayed on the one-row page.
        from clinical_sim.evidence import resources
        from clinical_sim.provenance import record_ids

        profile = Profile.load(ROOT / 'config/focused.json')
        records = [order(), event('a'), event('b', status='not-done')]
        refs = [ORDER, EVENT + 'a', EVENT + 'b']
        row = dict(ref=ORDER, title='Example', status='active', fields=[
            dict(label='Intent', value='order'), dict(label='Linked events', value='1 completed, 1 not-done')])
        index = {'medication_review': [dict(row=row, dependencies=refs[1:])]}
        receipts = [record_ids(resources({'fhir': r}))[0] for r in records]
        for version in ('2', '3'):
            entry = deepcopy(profile.registry().entries['chart_review'])
            entry['output_schema']['properties']['view']['properties']['version']['const'] = version
            opening = dict(capabilities={'chart_review': entry}, view_index={'chart_review': index}, view_base='local')
            page = dict(name='medication_review', version=version, query='', offset=0,
                        total=1, next_offset=None, rows=[row])
            result = dict(http_status=200, view=page, sources=receipts[:1], support_receipts=receipts[1:])
            exchange = dict(name='chart_review', arguments=OVERVIEW, result=result,
                            http=[dict(method='GET', status=200, url='local/' + ref, body=r)
                                  for ref, r in zip(refs, records, strict=True)])
            check_review(exchange, opening)
            exchange['http'].pop()
            with self.assertRaises(TraceError):
                check_review(exchange, opening)
