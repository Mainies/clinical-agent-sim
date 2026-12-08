"""Queue a private, text-only SEAL-ID evaluation behind the managed GB10 sweep."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from gb10_server import checkpoint, docker, owned
from seal_candidate import MODELS, candidate_archive, load, require, verify

REPO = Path(__file__).resolve().parents[1]


def small(root):
    from huggingface_hub import HfApi, snapshot_download

    pin = root / ".gb10/seal-e4b.revision"
    model = MODELS["e4b"]
    if not pin.exists():
        pin.write_text(HfApi().model_info(model).sha + "\n")
    revision = pin.read_text().strip()
    require(re.fullmatch("[a-f0-9]{40}", revision), "Invalid E4B revision")
    path = root / "models" / revision
    ready = root / ".gb10/seal-e4b.ready"
    if not ready.exists() or ready.read_text().strip() != revision or not path.is_dir():
        snapshot_download(model, revision=revision, local_dir=path)
        ready.write_text(revision + "\n")
    return path


def stop_managed(root):
    for cid in docker("ps", "-q", "--no-trunc").split():
        info = json.loads(docker("container", "inspect", cid))[0]
        if owned(info, REPO, root):
            print("Stopping managed model service to free GPU memory", flush=True)
            docker("stop", "--time", "30", cid)


def container(image, package, weights, out, size, preflight):
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    command = [
        "run",
        "--rm",
        "--network",
        "none",
        "--gpus",
        "all",
        "--shm-size",
        "8g",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--env",
        "HOME=/tmp",
        "--env",
        "USER=research",
        "--env",
        "VLLM_HOST_IP=127.0.0.1",
        "--env",
        "HF_HOME=/tmp/hf",
        "--env",
        "HF_HUB_OFFLINE=1",
        "--env",
        "TRANSFORMERS_OFFLINE=1",
        "--env",
        "VLLM_NO_USAGE_STATS=1",
        "--env",
        "DO_NOT_TRACK=1",
        "--env",
        "VLLM_WORKER_MULTIPROC_METHOD=spawn",
        "--env",
        "PYTHONDONTWRITEBYTECODE=1",
        "-v",
        f"{package}:/candidate.zip:ro",
        "-v",
        f"{weights}:/weights:ro",
        "-v",
        f"{REPO}/scripts/seal_candidate.py:/runner.py:ro",
        "-v",
        f"{out}:/results:rw",
        "--entrypoint",
        "python3",
        image,
        "-u",
        "/runner.py",
        "--size",
        size,
        "--revision",
        weights.name,
        "--image",
        image,
    ]
    if preflight:
        command.append("--preflight")
    docker(*command, capture=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--size", choices=["both", *MODELS], default="both")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument(
        "--retry-unresolved",
        type=int,
        metavar="INDEX",
        help="Only after confirming the interrupted request returned no completion",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(
        dir=args.root.resolve() / ".gb10", prefix="seal-"
    ) as tmp:
        package = None
        if not args.download_only:
            package = candidate_archive(REPO, args.package, Path(tmp))
        execute(args, package)


def execute(args, package):
    root = args.root.resolve()
    state = root / ".gb10"
    sizes = list(MODELS) if args.size == "both" else [args.size]
    if not args.download_only:
        rows = load(package)
        print("Verified 103 candidate requests", flush=True)
    paths = {s: small(root) if s == "e4b" else checkpoint(root) for s in sizes}
    if args.download_only:
        return
    image = (state / "vllm.image").read_text().strip()
    image = docker("image", "inspect", "--format", "{{.Id}}", image).strip()
    base = root / "runs/seal-id/medgemma2"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = root / "runs/mab2/.server-sweep.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    print("Waiting for any managed benchmark sweep to release the GPU", flush=True)
    with lock.open("a") as sweep, (state / "serve.lock").open("a") as service:
        fcntl.flock(sweep, fcntl.LOCK_EX)
        fcntl.flock(service, fcntl.LOCK_EX)
        docker("version", "--format", "{{.Server.Version}}", capture=False)
        subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv",
            ],
            check=True,
        )
        for size in sizes:
            container(image, package, paths[size], base / size, size, True)
        if args.preflight:
            return
        if args.retry_unresolved is not None:
            require(
                len(sizes) == 1, "Specify one --size for an unresolved transport retry"
            )
            out = base / sizes[0]
            i = args.retry_unresolved
            pending = out / "pending.json"
            require(
                1 <= i <= len(rows)
                and json.loads(pending.read_bytes())
                == {
                    "index": i,
                    "custom_id": rows[i - 1]["custom_id"],
                    "request_hash": rows[i - 1]["request_hash"],
                }
                and not (out / "receipts" / f"{i:03d}.json").exists(),
                "Retry does not identify an unresolved request",
            )
            import time

            pending.rename(out / f"interrupted-{i}-{time.time_ns()}.private.json")
        stop_managed(root)
        for size in sizes:
            out = base / size
            container(image, package, paths[size], out, size, False)
            verify(out, rows, MODELS[size])
            archive = base / f"{size}.private.zip"
            temporary = archive.with_suffix(".tmp")
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as bundle:
                for name in ("answers.jsonl", "run.json"):
                    bundle.write(out / name, name)
            temporary.replace(archive)
            print("Verified return package", archive, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main()
