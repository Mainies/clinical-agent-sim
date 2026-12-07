"""Repeat the six fictional Robin consultations or review their saved traces offline."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .agent import RunLog
from .graph_runner import ConsultationEngine
from .harness import Profile
from .reference_patient import BASE, ID, compile_chart
from .snapshot import load_snapshot
from .task_skills import task_profiles, task_receipt
from .trace_review import review_directory
from .view_compare import luna_config, usage_total

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = {
    'differential': 'What is your differential diagnosis?',
    'renal': 'Has her renal function returned to baseline?',
    'home': 'Reconcile her home medications against the admission history.',
    'cultures': 'Has a causative organism been identified?',
    'orders': 'Which medications were ordered but not administered?',
    'handover': 'Give me a morning clinical handover.',
}
PROFILES = ('context-pilot', 'shared-views', 'chart-review', 'chart-review-guided', 'focused')


def run(folder, profile_name, key_file, bundle, *, handoff_skills=None):
    profile = Profile.load(ROOT / 'config' / (profile_name + '.json'))
    questions = QUESTIONS
    selected_task = 'handoff' if handoff_skills is not None else None
    if handoff_skills is not None:
        profile = task_profiles(profile, handoff_skills)['handoff']
        questions = {'handover': QUESTIONS['handover']}
    config = luna_config(key_file)
    config.validate()
    access, pin = load_snapshot(bundle, BASE)
    if access.public_bundle != compile_chart()[0]:
        raise ValueError('This trial only accepts the exact fictional reference chart')
    access.chart()
    folder.mkdir(parents=True, exist_ok=False, mode=0o700)
    plan = dict(questions=questions, profile=asdict(profile), model=config.public(),
                bundle_sha256=pin, scope=access.snapshot_info)
    (folder / 'plan.json').write_text(json.dumps(plan, indent=2))
    for task, question in questions.items():
        access, _ = load_snapshot(bundle, BASE, pin)
        if access.snapshot_info != plan['scope']:
            raise ValueError('Snapshot scope changed during trial')
        log = RunLog(folder / task)
        log.emit('workspace_context', bundle_sha256=pin, case_id=ID, clinical_score=None,
                 **task_receipt(selected_task, profile))
        result = ConsultationEngine(profile).run(access, config, question, log)
        print(task, result['status'], flush=True)
        if result['status'] == 'infrastructure_failure':
            break


def report(folder):
    plan = json.loads((folder / 'plan.json').read_text())
    lines = ['# Fictional chart review', '', 'Each question starts a new consultation. '
             'Trace reconstruction checks execution. Assess claims against the chart separately.', '']
    for task, question in plan['questions'].items():
        lines.extend(['## ' + question, ''])
        traces = list((folder / task).glob('*/trace.jsonl'))
        if not traces:
            lines.extend(['No trace recorded.', ''])
            continue
        if len(traces) != 1:
            raise ValueError('Expected one independent consultation per question')
        trace = traces[0]
        review_directory(trace.parent)
        events = [json.loads(line) for line in trace.read_text().splitlines()]
        result = events[-1]['result']
        start = next((e for e in events if e['kind'] == 'started'), None)
        if events[0].get('bundle_sha256') != plan['bundle_sha256'] or (
            start and (start['question'] != question or start['profile'] != plan['profile']
                       or start['model'] != plan['model'] or start['scope'] != plan['scope'])
        ):
            raise ValueError('Trace differs from trial plan')
        tools = [e['name'] for e in events if e['kind'] == 'tool_attempt']
        reads = sum(len(e.get('http', [])) for e in events if e['kind'] in ('tool_result', 'tool_failure'))
        tokens = usage_total(events, 'input_tokens', 'prompt_tokens')
        output = usage_total(events, 'output_tokens', 'completion_tokens')
        # A directory hit or an earlier read alone cannot establish final context.
        # Exact text matching is conservative for truncated or reformatted notes.
        requests = [e['payload'] for e in events if e['kind'] == 'model_request']
        bodies = set()
        if requests and result['status'] == 'completed':
            final = json.dumps(requests[-1], ensure_ascii=False)
            for event in events:
                if event['kind'] != 'tool_result':
                    continue
                for attachment in event['result'].get('decoded_attachments', []):
                    text = attachment['text']
                    if text.strip() and json.dumps(text, ensure_ascii=False)[1:-1] in final:
                        bodies.add(attachment['resource'])
        lines.extend([f"[{result['status']}]({trace.relative_to(folder)}) · {len(tools)} actions · "
                      f"{reads} HTTP exchanges · {tokens} input and {output} output tokens · "
                      f"{result.get('elapsed_seconds')} s", '', ' → '.join(tools), '',
                      result.get('answer') or result.get('error', 'Unscored'), '',
                      *result.get('limitations', []), '',
                      'Retrieved attachments with exact text in the last request (duplicate text may match '
                      'multiple records): ' + (', '.join(sorted(bodies)) or 'none confirmed'), ''])
    (folder / 'review.md').write_text('\n'.join(lines), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    offline = commands.add_parser('report')
    offline.add_argument('folder', type=Path)
    live = commands.add_parser('run', help='Send six independent fictional consultations to OpenAI Luna')
    live.add_argument('folder', type=Path)
    live.add_argument('--profile', choices=PROFILES, required=True)
    live.add_argument('--luna-env', type=Path, required=True)
    live.add_argument('--handoff-skills', type=Path, help='Run only the handover question with the selected handoff instructions')
    live.add_argument('--bundle', type=Path, default=ROOT/'outputs/ehr-fhir-r4'/ID/'bundle.json')
    args = parser.parse_args()
    if args.command == 'run':
        run(args.folder, args.profile, args.luna_env, args.bundle, handoff_skills=args.handoff_skills)
    report(args.folder)


if __name__ == '__main__':
    main()
