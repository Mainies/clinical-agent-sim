"""Run one consultation using the same public snapshot and engine as the viewer."""
import argparse
import json
from pathlib import Path

from .agent import ModelConfig, RunLog
from .graph_runner import ConsultationEngine
from .harness import Profile
from .snapshot import load_snapshot


def main(argv=None, *, engine_factory=ConsultationEngine):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', required=True, type=Path)
    parser.add_argument('--question', required=True)
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--runs', type=Path, default=Path('runs/consult'))
    parser.add_argument('--fhir-base', default='http://127.0.0.1:8088/fhir')
    parser.add_argument('--medgemma', action='store_true', help='Use local MedGemma 2 on port 8000')
    args = parser.parse_args(argv)
    if not args.question.strip():
        parser.error('A question is required')
    access, digest = load_snapshot(args.bundle, args.fhir_base)
    if access.chart_only:
        parser.error('This chart is for chart review only')
    profile = Profile.load(args.profile or Path(__file__).resolve().parents[1] / 'config/compact.json')
    if args.medgemma:
        from . import medgemma
        if profile.model and profile.model != medgemma.MODEL:
            parser.error('Profile model conflicts with --medgemma')
        medgemma.check_identity()
        config = medgemma.config()
    else:
        config = profile.configure(ModelConfig.from_env())
    config.validate()
    log = RunLog(args.runs)
    (log.directory / 'snapshot.public.json').write_text(json.dumps(access.public_bundle))
    log.emit('workspace_context', patient=access.patient_ref, bundle_sha256=digest,
             snapshot_info=access.snapshot_info, fhir_base=access.base, clinical_score=None)
    result = engine_factory(profile).run(access, config, args.question.strip(), log)
    print(json.dumps({'status': result['status'], 'directory': str(log.directory)}))
    return int(result['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())
