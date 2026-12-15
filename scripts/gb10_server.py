"""Replace only this checkout's GB10 model container and verify its local API."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


MODELS = {'e4b': 'google/medgemma-2-E4B-it', '26b': 'google/medgemma-2-26B-A4B-it'}
# Reuse the revisions installed by gb10.sh model and gb10_seal.py --download-only.
_PINS = {MODELS['e4b']: 'seal-e4b', MODELS['26b']: 'model'}


def docker(*args, capture=True):
    return subprocess.run(['docker', *args], check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def checkpoint(root, model=MODELS['26b']):
    if model not in _PINS:
        raise ValueError(f'Unknown managed model: {model}')
    state = root / '.gb10'
    pin = _PINS[model]
    ready = state / f'{pin}.ready'
    revision = state / f'{pin}.revision'
    if not ready.is_file():
        raise ValueError(f'Missing {ready.name}. Download {model} before launching.')
    rev = ready.read_text().strip()
    if not re.fullmatch(r'[0-9a-f]{40}', rev):
        raise ValueError(f'Invalid checkpoint revision in {ready.name}')
    if revision.exists() and revision.read_text().strip() != rev:
        raise ValueError(f'{ready.name} does not match {revision.name}')
    weights = root / 'models' / rev
    cfg = json.loads((weights / 'config.json').read_text())
    index = weights / 'model.safetensors.index.json'
    shards = (set(json.loads(index.read_text())['weight_map'].values()) if index.exists()
              else {'model.safetensors'})
    if not shards or any(Path(s).name != s or not (weights/s).is_file() or
                         not (weights/s).stat().st_size for s in shards):
        raise ValueError('Checkpoint weight files are missing or empty')
    print(f'Checkpoint {weights} ({cfg.get("model_type", "unspecified")}, {len(shards)} weight files)', flush=True)
    return weights


def preflight(root, models=tuple(MODELS.values())):
    """Validate every requested local snapshot before touching a running service."""
    paths = {}
    for model in models:
        weights = checkpoint(root, model)
        revision = root / '.gb10' / f'{_PINS[model]}.revision'
        if not revision.is_file():
            raise ValueError(f'Missing revision pin for {model}: {revision.name}')
        if weights in paths.values():
            raise ValueError('Expected a distinct checkpoint for each requested model')
        paths[model] = weights
    if not paths:
        raise ValueError('No managed models requested')
    return paths


def owned(info, repo, root):
    """Recognise our labelled service and the exact previous, unnamed launch."""
    cfg = info['Config']
    mounts = {m['Destination']: m for m in info['Mounts'] if m.get('Type') == 'bind' and not m.get('RW', True)}
    script = mounts.get('/serve.sh', {}).get('Source')
    weights = Path(mounts.get('/weights', {}).get('Source', '/'))
    label = (cfg.get('Labels') or {}).get('clinical-agent-sim.gb10.checkout')
    network = info['HostConfig'].get('NetworkMode')
    managed_network = network == 'host' or (network == 'bridge' and label == str(repo))
    return (label in (None, str(repo)) and script == str(repo/'scripts/serve_medgemma.sh')
            and weights.parent == root/'models' and re.fullmatch(r'[0-9a-f]{40}', weights.name) is not None
            and cfg.get('Entrypoint') == ['bash'] and cfg.get('Cmd') == ['/serve.sh', '/weights']
            and managed_network)


def ready_inside(cid):
    """Distinguish a slow model load from an unreachable published port."""
    check = ("from urllib.request import build_opener, ProxyHandler; "
             "build_opener(ProxyHandler({})).open('http://127.0.0.1:8000/v1/models', timeout=2).close()")
    result = subprocess.run(['docker', 'exec', cid, 'python3', '-c', check],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode == 0


@contextmanager
def _exclusive(path):
    with path.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f'Another managed model job holds {path.name}') from None
        yield lock


@contextmanager
def managed_service(root):
    """Reserve the same GPU and port as the benchmark and SEAL workers for a whole study."""
    sweep = root / 'runs/mab2/.server-sweep.lock'
    sweep.parent.mkdir(parents=True, exist_ok=True)
    with _exclusive(sweep), _exclusive(root / '.gb10/serve.lock') as lock:
        def launch(repo, model, *, context=65536):
            if lock.closed:
                raise ValueError('Model service reservation has expired')
            weights = preflight(root, [model])[model]
            _launch(repo, root, model, weights, context, require_context=True)
        yield launch


def serve(repo, root, model, *, context=None):
    """Standalone launcher, also called by sweeps that already hold their GPU lock."""
    if context is None:
        context = int(os.environ.get('MEDGEMMA_CONTEXT', '16384'))
    with _exclusive(root / '.gb10/serve.lock'):
        _launch(repo, root, model, checkpoint(root, model), context)


def _launch(repo, root, model, weights, ctx, *, require_context=False):
    if type(ctx) is not int or ctx < 1:
        raise ValueError('Invalid MEDGEMMA_CONTEXT')
    image = (root / '.gb10/vllm.image').read_text().strip()
    docker('image', 'inspect', '--format', '{{.Id}}', image)
    if not (repo/'scripts/serve_medgemma.sh').is_file():
        raise ValueError('Missing container launch script')
    name = 'clinical-agent-medgemma-' + hashlib.sha256(str(repo).encode()).hexdigest()[:12]
    # Inspect metadata only. Do not stop anything by port, image, or name alone.
    ids = docker('ps', '-aq', '--no-trunc').split()
    targets = []
    for cid in ids:
        info = json.loads(docker('container', 'inspect', cid))[0]
        if owned(info, repo, root):
            targets.append(info)
        elif info['Name'].lstrip('/') == name:
            raise ValueError('Reserved container name belongs to a different launch; left it running')
    for info in targets:
        cid = info['Id']
        print('Replacing prior model container ' + info['Name'].lstrip('/'), flush=True)
        if info['State']['Running']:
            docker('stop', '--time', '30', cid)
        if not info['HostConfig'].get('AutoRemove'):
            docker('rm', cid)
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(('127.0.0.1', 8000))
        except OSError as e:
            raise ValueError('Port 8000 is unavailable. No unrelated process will be stopped.') from e
    # Retain a failed container so its logs survive early startup errors.
    cid = docker('run', '-d', '--name', name, '--label', f'clinical-agent-sim.gb10.checkout={repo}',
                 '--gpus', 'all', '--network', 'bridge', '--publish', '127.0.0.1:8000:8000',
                 '-e', 'MEDGEMMA_BIND=0.0.0.0', '--shm-size', '8g',
                 '-e', 'HF_HUB_DISABLE_TELEMETRY=1', '-e', 'VLLM_NO_USAGE_STATS=1',
                 '-e', f'MEDGEMMA_SERVED_MODEL={model}', '-e', f'MEDGEMMA_CONTEXT={ctx}',
                 '-v', f'{weights}:/weights:ro',
                 '-v', f'{repo}/scripts/serve_medgemma.sh:/serve.sh:ro',
                 '--entrypoint', 'bash', image, '/serve.sh', '/weights').strip()
    print(f'Starting {name}. Logs: docker logs -f {name}', flush=True)
    _wait_ready(cid, name, model, ctx, require_context=require_context)


def _wait_ready(cid, name, model, ctx, *, require_context=False):
    local = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 900
    next_check = time.monotonic() + 15
    internal_success = False
    while time.monotonic() < deadline:
        if docker('inspect', '--format', '{{.State.Running}}', cid).strip() != 'true':
            docker('logs', '--tail', '30', cid, capture=False)
            raise ValueError('Model container exited during startup')
        try:
            with local.open('http://127.0.0.1:8000/v1/models', timeout=3) as res:
                models = {m['id']: m.get('max_model_len') for m in json.load(res)['data']}
        except (URLError, TimeoutError, ConnectionError):
            if time.monotonic() >= next_check:
                if ready_inside(cid):
                    if internal_success:
                        raise ValueError('Model ready inside Docker but unreachable from this shell. '
                                         'Check whether Docker uses a remote host or VM. '
                                         'The container is still running. No model reload is needed.')
                    internal_success = True
                else:
                    internal_success = False
                next_check = time.monotonic() + 15
            time.sleep(2)
            continue
        if model not in models:
            raise ValueError(f'API advertised {list(models)!r}; expected {model}')
        if (require_context or models[model] is not None) and models[model] != ctx:
            raise ValueError(f'API advertised max_model_len={models[model]!r}; expected {ctx}')
        print(f'Ready: {model} at http://127.0.0.1:8000/v1. Server is running in the background.')
        return
    raise ValueError(f'Startup timed out; inspect docker logs {name}')


if __name__ == '__main__':
    try:
        serve(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3])
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
