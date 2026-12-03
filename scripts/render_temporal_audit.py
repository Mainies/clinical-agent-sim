"""Render the aggregate audit as a figure and a reproducible numerical appendix."""
import argparse
import json
from pathlib import Path
from xml.sax.saxutils import escape

NAVY, TEAL, RUST, MUTED = '#17324a', '#00796f', '#ae4824', '#50657a'
LABELS = {'labs': 'Hospital labs', 'icu_vitals': 'ICU vital signs',
          'medication_events': 'Medication events', 'microbiology_results': 'Microbiology',
          'ed_phase_labs_available_by_cutoff': 'Pre-admission ED labs'}


def figure(data):
    n = data['admissions']
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="780" viewBox="0 0 1080 780" role="img" aria-labelledby="title desc">',
             '<title id="title">MIMIC chart coverage and the risk of early disclosure</title>',
             '<desc id="desc">The upper panel counts admissions with at least one stored row in the current charts. The lower panel counts raw rows that an event-only filter would reveal prematurely. Numerical tables accompany this figure.</desc>',
             '<rect width="1080" height="780" fill="white"/>']

    def label(x, y, text, size=19, colour=NAVY, weight=400, anchor='start'):
        parts.append(f'<text x="{x}" y="{y}" font-family="Helvetica,Arial,sans-serif" font-size="{size}" fill="{colour}" font-weight="{weight}" text-anchor="{anchor}">{escape(str(text))}</text>')

    def bar(x, y, width, colour):
        parts.append(f'<rect x="{x}" y="{y}" width="{width:.2f}" height="21" rx="2" fill="{colour}"/>')

    label(44, 45, 'MIMIC-IV demo    /    43 admissions    /    Hospital admission is hour zero', 17, MUTED)
    label(44, 94, 'When does the current chart contain evidence?', 31, NAVY, 700)
    label(44, 128, 'Admissions with at least one event and storage time by the cutoff, including linked ED labs.', 20)
    for i, (hour, item) in enumerate(data['frozen_landmarks'].items()):
        y = 165 + 46*i
        count = item['visible']['admissions']
        label(44, y+17, 'Admission' if hour == '0' else '+' + hour + ' hours')
        bar(178, y, 608, '#e7eef1')
        bar(178, y, 608*count/n, TEAL)
        label(870, y+17, f'{count} / {n}', 20, TEAL, 700, 'end')
        label(1032, y+17, f"{item['visible']['rows']:,} rows", 19, MUTED, 400, 'end')
    label(44, 369, 'Coverage counts rows with two clocks. It does not measure whether a question is answerable.', 17, MUTED)
    parts.append('<path d="M44 399 H1034" stroke="#ccd8df"/>')
    label(44, 449, 'What would an event-only filter reveal too early?', 30, NAVY, 700)
    label(44, 482, 'Raw post-admission rows with an event by the cutoff and a later storage time. ED context is excluded.', 19)
    raw = data['raw_landmarks']
    hours = ('6','12','24')
    maximum = max(raw[h]['total']['premature']['rows'] for h in hours)
    for i,h in enumerate(hours):
        item = raw[h]['total']['premature']
        y = 520 + 52*i
        label(44, y+17, '+' + h + ' hours')
        width = 485*item['rows']/maximum
        bar(178, y, width, RUST)
        label(680, y+17, f"{item['rows']:,} rows", 20, RUST, 700)
        label(1032, y+17, f"across {item['admissions']} admissions", 19, MUTED, 400, 'end')
    label(44, 708, 'The published 24-hour charts already exclude those late rows. Earlier cutoffs need a new visibility check.', 18)
    label(44, 741, 'Storage time is a source-specific proxy. Historical screen visibility and interim versions are unknown.', 17, MUTED)
    return '\n'.join(parts + ['</svg>',''])


def appendix(data):
    lines = ['# MIMIC timing audit tables', '', 'Generated from aggregate counts. See the [audit report](MIMIC_TEMPORAL_AUDIT.md) for definitions and interpretation.', '']

    def table(title, columns, records):
        lines.extend(['## '+title, '', '| '+' | '.join(columns)+' |', '| '+' | '.join(['---']+['---:']*(len(columns)-1))+' |'])
        for record in records:
            lines.append('| '+' | '.join(f'{v:,}' if isinstance(v,(float,int)) else str(v) for v in record)+' |')
        lines.append('')

    table('Raw tables linked to the selected admissions', ['Table','Rows','Admissions','Populated clocks'],
          [(name,d['n'],d['admissions'],', '.join(f'{k} {v:,}' for k,v in d.items() if k not in ('n','admissions')) or 'None')
           for name,d in data['inventory'].items()])
    lines.extend(['Hospital and ICU rows require matching patient and admission IDs. ED child tables use the linked ED stay. Patient-only tables are outside this inventory. Clock counts describe populated columns across linked rows before time filters.', ''])
    table('Other first-day timestamps', ['Table','Clock','Rows','Admissions'],
          [(name,d['clock'],d['n'],d['admissions']) for name,d in data['additional_first_day'].items()])
    lines.extend(['The ICU chart events row excludes the selected vital item codes. The medication schedule count can overlap represented medication events. A timestamp alone does not establish availability of every field.', ''])
    table('Current FHIR rows by source section', ['Section','Rows','Admissions'],
          [(k,d['rows'],d['admissions']) for k,d in data['sections'].items()])
    table('Current chart filtered retrospectively', ['Hour','Paired rows stored','Admissions','Premature rows if filtered by event alone','Affected admissions','ED rows with proxy only by cutoff'],
          [(h,d['visible']['rows'],d['visible']['admissions'],d['premature']['rows'],d['premature']['admissions'],d['weak_proxy']['rows']) for h,d in data['frozen_landmarks'].items()])
    for h, groups in data['raw_landmarks'].items():
        table('Raw post-admission rows at hour '+h, ['Source','Stored rows','Admissions','Premature rows','Affected admissions'],
              [(LABELS.get(k,'All four'),*d['visible'].values(),*d['premature'].values()) for k,d in groups.items()])
    lines.extend(['These tables keep the original 43 admissions at every hour, including people who have left hospital by later landmarks. Counts require ordered event and storage times. The main report separately restricts later estimates to ongoing admissions.', ''])
    return '\n'.join(lines)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('aggregate', type=Path)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    data = json.loads(args.aggregate.read_text())
    (args.directory/'diagrams').mkdir(parents=True, exist_ok=True)
    (args.directory/'diagrams/mimic-temporal-audit.svg').write_text(figure(data))
    (args.directory/'MIMIC_TEMPORAL_TABLES.md').write_text(appendix(data))
