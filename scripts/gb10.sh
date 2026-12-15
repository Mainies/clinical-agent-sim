#!/usr/bin/env bash
# Run from any directory. GB10_ROOT is the parent of data/, benchmarks/ and runs/.
set -euo pipefail
umask 077
repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
root=${GB10_ROOT:-$(dirname "$repo")}
[[ "$root" = /* ]] || { echo 'Use an absolute GB10_ROOT' >&2; exit 2; }
state="$root/.gb10"
envs="$state/envs"
sim="$envs/sim/bin/python"
# Keep any partially installed environments untouched on repair.
driver="$envs/driver-cpu312/bin/python"
ehr="$envs/ehr-cpu312/bin/python"
med="$root/benchmarks/MedAgentBench"
cs="$root/benchmarks/ClinSeekAgent"
data="$root/data/benchmarks/clinseek"
model=google/medgemma-2-26B-A4B-it
export PATH="$state/bootstrap/bin:$PATH"
export UV_PYTHON_INSTALL_DIR="$state/python"
fail() { echo "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || fail "Missing $1"; }
bench() {
    # Keep local inference on the same direct route as the readiness check.
    local bypass="${no_proxy:-${NO_PROXY:-}},127.0.0.1,localhost"
    NO_PROXY="$bypass" no_proxy="$bypass" "$sim" -m clinical_sim.benchmarks "$@" --root "$root"
}
venv() {
    local name=$1 version=$2 dir="$envs/$1" pywheel=https://download-r2.pytorch.org/whl/cpu
    case "$name" in
        driver) dir=${driver%/bin/python} ;;
        ehr) dir=${ehr%/bin/python} ;;
    esac
    echo "Installing $name in $dir"
    shift 2
    if [[ ! -x "$dir/bin/python" ]]; then
        uv venv --python "$version" "$dir" || return 1
    fi
    # Only the separate vLLM container needs CUDA. Avoid incompatible CUDA
    # wheels on aarch64, including when retrying a partial installation.
    case "$name" in
        driver|ehr)
            [[ $(uname -s) == Linux && $(uname -m) == aarch64 ]] || fail 'ClinSeek GB10 wheels require Linux aarch64'
            if [[ "$name" == driver ]]; then
                set -- "torch @ $pywheel/torch-2.15.0%2Bcpu-cp312-cp312-manylinux_2_28_aarch64.whl#sha256=75941d429aaf4450bcd364345d7677e2d54aad45b38fbfcb1c0552450a6e9c40" "$@"
            else
                set -- "torch @ $pywheel/torch-2.9.1%2Bcpu-cp312-cp312-manylinux_2_28_aarch64.whl#sha256=3bf9b442a51a2948e41216a76d7ab00f0694cfcaaa51b6f9bcab57b7f89843e6" \
                    "torchvision @ $pywheel/torchvision-0.24.1-cp312-cp312-manylinux_2_28_aarch64.whl#sha256=28157649758fb97491de0db478d5d6e73c23b508e54de20adbc35e6b3aa72443" "$@"
            fi ;;
        stanford)
            set -- --torch-backend cpu --upgrade-package torch "$@" ;;
    esac
    uv pip install --python "$dir/bin/python" "$@" || return 1
    uv pip check --python "$dir/bin/python" || return 1
    case "$name" in
        driver|ehr|stanford)
            "$dir/bin/python" -c 'import torch
print("Benchmark PyTorch", torch.__version__)
if torch.version.cuda is not None:
    raise SystemExit("Expected CPU PyTorch in benchmark environment")' || return 1 ;;
    esac
    uv pip freeze --python "$dir/bin/python" > "$state/$name.freeze"
}
prepare_uv() {
    need git
    mkdir -p "$envs" "$root/models" "$data/text" "$root/runs"
    if ! command -v uv >/dev/null; then
        need python3
        python3 -m venv "$state/bootstrap" || fail 'Install uv or the system python3-venv package'
        "$state/bootstrap/bin/python" -m pip install uv
    fi
}
bootstrap() {
    prepare_uv
    venv sim 3.12 -r requirements.lock.txt
    venv hub 3.12 'huggingface-hub>=1,<2'
    bench fetch
    "$sim" -m unittest discover -s tests -p test_benchmarks.py
}
image() {
    local name=$1 tag=$2
    set -- "$tag"
    if [[ "$name" == stanford ]]; then
        if [[ -n "${STANFORD_PLATFORM:-}" ]]; then
            set -- --platform "$STANFORD_PLATFORM" "$@"
        elif [[ "$tag" == jyxsu6/medagentbench:latest ]]; then
            set -- --platform linux/amd64 "$@"
        fi
    fi
    if [[ ! -s "$state/$name.image" ]]; then
        docker pull "$@" || return 1
        docker image inspect --format '{{.Id}}' "$tag" > "$state/$name.image" || return 1
    fi
    docker image inspect --format '{{.Architecture}} {{.Id}}' "$(cat "$state/$name.image")"
}
download() {
    "$envs/hub/bin/python" - "$root" "$model" "$1" <<'PY'
import os, sys
from pathlib import Path
from huggingface_hub import HfApi, snapshot_download, hf_hub_download
root, model, mode = sys.argv[1:]
root = Path(root)
state = root / '.gb10'
api = HfApi()
def revision(key, resolve):
    pin = state / (key + '.revision')
    if not pin.exists():
        pin.write_text(resolve() + '\n')
    return pin.read_text().strip()
if mode == 'model':
    rev = revision('model', lambda: api.model_info(model, revision=os.getenv('MEDGEMMA_REVISION') or 'main').sha)
    snapshot_download(model, revision=rev, local_dir=root/'models'/rev)
    (state/'model.ready').write_text(rev+'\n')
else:
    dataset = 'UCSC-VLAA/ClinSeek-Bench'
    rev = revision('manifest', lambda: api.dataset_info(dataset).sha)
    folder = root/'data/benchmarks/clinseek/text'
    filename = 'ClinSeek-Bench_text.json'
    if not (folder/filename).exists():
        hf_hub_download(dataset, filename, repo_type='dataset', revision=rev, local_dir=folder)
    else:
        print('Preserving existing manifest. Verify its origin separately.')
    bio = 'FremyCompany/BioLORD-2023'
    rev = revision('biolord', lambda: api.model_info(bio).sha)
    snapshot_download(bio, revision=rev, local_dir=root/'models'/rev)
PY
}
revision() {
    [[ -s "$state/model.ready" ]] || fail 'Run the model step first'
    cat "$state/model.ready"
}
case "${1:-help}" in
    setup)
        bootstrap
        failed=0
        for step in stanford clinseek-env images; do
            bash "$repo/scripts/gb10.sh" "$step" || { echo "Retry $step after correcting the error" >&2; failed=1; }
        done
        echo 'Next: login, model, clinseek-assets, status. See docs/GB10.md.'
        exit "$failed" ;;
    stanford)
        venv stanford 3.9 -r "$med/requirements.txt"
        (cd "$med" && "$envs/stanford/bin/python" -m src.assigner --help >/dev/null) ;;
    clinseek-env)
        venv driver 3.12 -r "$cs/venvs/requirements/bedrock_agent.txt"
        venv ehr 3.12 -r "$cs/venvs/requirements/mcp_ehr.txt"
        (cd "$cs" && PYTHONPATH="$cs/clinseekagent:$cs/src" "$driver" clinseekagent/run_text.py --help >/dev/null)
        (cd "$cs" && PYTHONPATH="$cs/src" "$ehr" src/run_mcp_server.py --help >/dev/null) ;;
    images)
        need docker
        image vllm "${VLLM_IMAGE:-vllm/vllm-openai:latest-aarch64}"
        image stanford "${STANFORD_IMAGE:-jyxsu6/medagentbench:latest}" ;;
    login) exec "$envs/hub/bin/hf" auth login ;;
    model|clinseek-assets) download "$1" ;;
    serve)
        need nvidia-smi
        need docker
        nvidia-smi
        exec python3 "$repo/scripts/gb10_server.py" "$repo" "$root" "$model" ;;
    probe) bench probe ;;
    seal)
        shift
        [[ -x "$envs/hub/bin/python" ]] || fail 'Missing the GB10 Hugging Face environment'
        mkdir -p "$root/runs/seal-id"
        log=$(mktemp "$root/runs/seal-id/evaluation-XXXXXXXX")
        nohup "$envs/hub/bin/python" -Bu "$repo/scripts/gb10_seal.py" "$root" "$@" >"$log" 2>&1 </dev/null &
        echo "Queued SEAL-ID worker $!. Check the private log for startup and completion."
        printf 'tail -f %q\n' "$log"
        ;;
    budget)
        # Keep the private log outside the checkout. The foreground command
        # remains available for schedulers and interactive troubleshooting.
        shift
        mkdir -p "$root/runs/mab2"
        log=$(mktemp "$root/runs/mab2/budget-XXXXXXXX")
        nohup env PYTHONUNBUFFERED=1 bash "$repo/scripts/gb10.sh" mab2 sweep \
            --budget --manage-server "$@" >"$log" 2>&1 </dev/null &
        echo "Launched worker $!. Check the log for startup and completion."
        printf 'tail -f %q\n' "$log"
        ;;
    retrieval)
        shift
        runner="$envs/retrieval/bin/python"
        case "${1:-help}" in
            setup)
                [[ $# == 1 ]] || fail 'Usage: bash scripts/gb10.sh retrieval setup'
                prepare_uv
                venv retrieval 3.12 -r requirements.lock.txt
                [[ -x "$envs/hub/bin/python" ]] || venv hub 3.12 'huggingface-hub>=1,<2'
                need docker
                image vllm "${VLLM_IMAGE:-vllm/vllm-openai:latest-aarch64}"
                if ! "$runner" -B -m scripts.gb10_retrieval verify-war; then
                    "$runner" -B scripts/fetch_hapi_server.py
                    "$runner" -B -m scripts.gb10_retrieval verify-war
                fi
                "$runner" -B -c 'from scripts.study1_fhir_probe import prepare_java; prepare_java()'
                [[ -s "$state/model.ready" ]] || download model
                "$envs/hub/bin/python" -B scripts/gb10_seal.py "$root" --size e4b --download-only
                exec "$runner" -B -m scripts.gb10_retrieval --root "$root" verify-models ;;
            help|-h|--help)
                echo 'bash scripts/gb10.sh retrieval {setup|check|run --trial NAME [--pilot] [--size e4b|26b|both]|resume --trial NAME|report --trial NAME}'
                echo 'See docs/GB10_RETRIEVAL.md. A managed run replaces this checkout’s model server.'
                exit 0 ;;
        esac
        [[ -x "$runner" ]] || fail 'Run bash scripts/gb10.sh retrieval setup first'
        unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy OPENAI_API_KEY CLINICAL_MODEL_API_KEY
        export NO_PROXY='*' no_proxy='*' LANGCHAIN_TRACING_V2=false LANGSMITH_TRACING=false
        exec "$runner" -Bu -m scripts.gb10_retrieval --root "$root" "$@" ;;
    mab2-au)
        shift
        au="$envs/mab2-au/bin/python"
        if [[ ${1:-} == setup ]]; then
            [[ $# == 1 ]] || fail 'Usage: bash scripts/gb10.sh mab2-au setup'
            prepare_uv
            venv mab2-au 3.12 -r requirements.lock.txt
            exec "$au" -B -m clinical_sim.mab2 --root "$root" fetch
        fi
        if [[ ! -x "$au" ]]; then
            case "${1:-help}" in
                help|-h|--help) echo 'Run bash scripts/gb10.sh mab2-au setup first. See docs/GB10_MAB2_AU.md.'; exit 0 ;;
                *) fail 'Run bash scripts/gb10.sh mab2-au setup first' ;;
            esac
        fi
        export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
        export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
        exec "$au" -Bu -m scripts.gb10_mab2_au --root "$root" "$@" ;;
    mab2)
        shift
        if [[ ${1:-} == fetch ]]; then
            prepare_uv
            # The upstream tool definitions import the SDK even with local inference.
            venv mab2 3.12 openai==1.76.0 pydantic==2.14.4 mcp==2.3.0 httpx==0.28.1 'requests>=2.32.3,<3'
        fi
        [[ -x "$envs/mab2/bin/python" && -s "$state/mab2.freeze" ]] || fail 'Run bash scripts/gb10.sh mab2 fetch first'
        bypass="${no_proxy:-${NO_PROXY:-}},127.0.0.1,localhost"
        export NO_PROXY="$bypass" no_proxy="$bypass"
        exec "$envs/mab2/bin/python" -B -m clinical_sim.mab2 --root "$root" "$@" ;;
    fhir)
        need docker
        mkdir -p "$state"
        image stanford "${STANFORD_IMAGE:-jyxsu6/medagentbench:latest}"
        exec python3 "$repo/scripts/gb10_fhir.py" "$(cat "$state/stanford.image")" ;;
    worker)
        [[ -s "$med/src/server/tasks/medagentbench/refsol.py" ]] || fail 'Install Stanford refsol.py first'
        cd "$med"
        export PATH="$envs/stanford/bin:$PATH"
        exec python -m src.start_task -a -s medagentbench-std 1 ;;
    ehr)
        export CLINSEEK_BIOLORD_MODEL="$root/models/$(cat "$state/biolord.revision")"
        [[ -d "$data/ehr_bench/database" && -d "$CLINSEEK_BIOLORD_MODEL" ]] || fail 'Prepare ClinSeek databases and BioLORD first'
        export HF_HUB_OFFLINE=1 EHR_DATA_PATH="$data/ehr_bench" EHR_MCP_HOST=127.0.0.1 EHR_MCP_PORT=5003
        export PYTHON_BIN="$ehr"
        cd "$cs"
        exec bash scripts/run_ehr_mcp.sh ;;
    medagentbench|pilot|clinseek)
        rev=$(revision)
        export HF_HUB_OFFLINE=1
        case "$1" in
            medagentbench) bench medagentbench --python "$envs/stanford/bin/python" --revision "$rev" ;;
            pilot) bench clinseek --python "$driver" --revision "$rev" --limit 1 ;;
            clinseek) bench clinseek --python "$driver" --revision "$rev" ;;
        esac ;;
    status)
        echo "Workspace $root"
        uname -sm
        df -h "$root"
        if command -v free >/dev/null; then free -h; fi
        nvidia-smi -L || echo 'GPU check unavailable'
        docker info --format '{{.Architecture}}' || echo 'Docker unavailable'
        for f in sim.freeze hub.freeze stanford.freeze driver.freeze ehr.freeze vllm.image stanford.image model.ready; do
            [[ -s "$state/$f" ]] && echo "Recorded $f" || echo "Missing $f"
        done
        [[ -d "$data/ehr_bench/database" ]] || echo 'ClinSeek database directory missing'
        [[ -x "$sim" ]] || fail 'Run setup first'
        bench status ;;
    help|-h|--help)
        echo 'bash scripts/gb10.sh {status|setup|login|model|clinseek-assets|serve|probe|fhir|worker|medagentbench|ehr|pilot|clinseek}'
        echo 'bash scripts/gb10.sh retrieval {setup|check|run|resume|report}  (docs/GB10_RETRIEVAL.md)'
        echo 'bash scripts/gb10.sh seal [--package /private/path/seal-id-candidate]  (docs/SEAL_CANDIDATES.md)'
        echo 'bash scripts/gb10.sh budget [--resume DIRECTORY]  (background, replaces managed model server as needed)'
        echo 'bash scripts/gb10.sh mab2-au {setup|prepare|check|view|validate|run|grade|review} [--full]  (docs/GB10_MAB2_AU.md)'
        echo 'bash scripts/gb10.sh mab2 {fetch|check|run|compare|sweep|report|trace|review} [options]  (docs/GB10_MAB2.md)'
        echo 'Retry individual installation stages with stanford, clinseek-env or images.' ;;
    *) fail "Unknown step: $1" ;;
esac
