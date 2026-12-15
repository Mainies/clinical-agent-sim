"""Build a portable Bash installer from a narrow source allowlist."""
import base64
import hashlib
import io
from pathlib import Path
import tarfile
import textwrap

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    'docs/GB10_RETRIEVAL.md', 'config/clinical-search.json', 'scripts/fetch_hapi_server.py',
    'scripts/gb10_retrieval.py', 'scripts/gb10_retrieval_trial.py', 'scripts/gb10_retrieval_fixed.py',
    'scripts/gb10_retrieval_report.py', 'scripts/study1_fhir_probe.py', 'scripts/study1_retrieval.py',
    'scripts/retrieval_conditions.py', 'clinical_sim/static/series.js',
    'requirements.lock.txt', 'config/compact.json', 'config/context-pilot.json', 'config/shared-views.json', 'scripts/gb10.sh',
    'scripts/gb10_fhir.py', 'scripts/gb10_server.py', 'scripts/serve_medgemma.sh', 'docs/GB10.md', 'docs/BENCHMARKS.md',
    'scripts/gb10_seal.py', 'scripts/seal_candidate.py', 'tests/test_seal_candidate.py', 'docs/SEAL_CANDIDATES.md',
    'docs/GB10_MAB2_AU.md', 'docs/MAB2_AU.md', 'docs/MAB2_AU_TASKS.md', 'docs/MAB2_RETRIEVAL.md',
    'scripts/mab2_evidence.py', 'tests/test_mab2_evidence.py',
    'scripts/mab2_pair_review.py', 'tests/test_mab2_pair_review.py', 'scripts/gb10_mab2_au.py', 'scripts/mab2_au_grader.py', 'scripts/mab2_au_report.py',
    'scripts/validate_au_core.py', 'scripts/ValidateAuCore.java', 'scripts/au_core_report.py',
    'scripts/fetch_validator.py', 'scripts/fetch_au_core.py', 'config/au-core-packages.json',
    'config/mab2-au-tasks.json', 'config/chart-review.json', 'config/task-skills.json',
    'clinical_sim/static/app.js', 'clinical_sim/static/index.html', 'clinical_sim/static/style.css',
    'clinical_sim/static/voice.js', 'tests/test_gb10_mab2_au.py', 'tests/test_mab2_au.py',
    'tests/test_mab2_au_export.py', 'tests/test_mab2_au_tasks.py', 'tests/test_mab2_au_report.py',
    'tests/test_mab2_retrieval.py', 'tests/test_mab2_trial.py', 'tests/test_mab2_trial_grade.py',
    'docs/GB10_MAB2.md', 'docs/MEDAGENTBENCH_V2_REVIEW.md',
    'clinical_sim/static/benchmark_reader.html', 'clinical_sim/static/mab2_reader.js',
    'clinical_sim/static/review_notes.js', 'clinical_sim/static/markdown-it.min.js',
    'clinical_sim/static/markdown-it.LICENSE', 'tests/test_mab2_reader.py', 'tests/test_mab2_sweep.py',
    'tests/test_gb10_fhir.py', 'tests/test_benchmarks.py', 'tests/test_mab2.py', 'tests/test_mab2_upstream.py',
] + ['clinical_sim/' + module + '.py' for module in (
    'app consolidate followup mab2_au mab2_au_export mab2_au_mapping mab2_au_tasks mab2_chart mab2_retrieval '
    'mab2_trial mab2_trial_grade speech synthea task_skills view_compare view_eval view_expansion view_results '
    '__init__ agent api_smoke convert benchmarks capabilities consult events evidence fhir_access gemma_output graph_runner '
    'harness mab2 mab2_compare mab2_mcp mab2_report mab2_budget mab2_sweep mab2_patient_audit mab2_reader offline_reader mab2_trace mab2_upstream mcp_client mcp_server medgemma navigation navigation_script provenance rendering snapshot trace_review observation_search working_memory clinical_time clinical_views view_access review_access chart_operations'
).split()]

HEADER = r"""#!/usr/bin/env bash
# Portable GB10 benchmark setup. Usage: bash setup-gb10.sh [checkout-directory]
set -euo pipefail
umask 077
target=${1:-clinical-agent-sim}
python3 - "$target" "$0" <<'PYTHON'
import base64, hashlib, io, pathlib, sys, tarfile
root = pathlib.Path(sys.argv[1]).resolve()
data = base64.b64decode(pathlib.Path(sys.argv[2]).read_bytes().rsplit(b'\n__PAYLOAD__\n', 1)[1])
if hashlib.sha256(data).hexdigest() != 'DIGEST':
    raise SystemExit('Incomplete or corrupted installer')
pending = []
with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
    for member in archive:
        path = root / member.name
        if not member.isfile() or path.resolve() != path or root not in path.parents or path.is_symlink():
            raise SystemExit('Unexpected destination: ' + str(path))
        content = archive.extractfile(member).read()
        if path.exists():
            if not path.is_file() or path.read_bytes() != content:
                raise SystemExit('Preserved differing file. Choose a fresh destination: ' + str(path))
        else:
            pending.append((path, content))
for path, content in pending:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as output:
        output.write(content)
print('Installed', len(pending), 'source files in', root)
PYTHON
if [[ ${UNPACK_ONLY:-0} != 1 ]]; then
    bash "$target/scripts/gb10.sh" setup
fi
exit 0
__PAYLOAD__
"""


def build():
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode='w:gz') as archive:
        for name in FILES:
            path = ROOT / name
            if not path.is_file() or path.is_symlink():
                raise ValueError(name)
            archive.add(path, arcname=name, recursive=False)
    payload = data.getvalue()
    out = ROOT / 'outputs/setup-gb10.sh'
    out.parent.mkdir(exist_ok=True)
    out.write_text(HEADER.replace('DIGEST', hashlib.sha256(payload).hexdigest())
                   + '\n'.join(textwrap.wrap(base64.b64encode(payload).decode(), 76)) + '\n')
    print(out)


if __name__ == '__main__':
    build()
