"""Run a paired MedAgentBench experiment locally. See docs/GB10_MAB2_AU.md."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from clinical_sim import mab2_au
from clinical_sim.mab2_au_export import _get
from scripts import mab2_au_grader


def invoke(module, *args):
    subprocess.run([sys.executable, "-Bu", "-m", module, *map(str, args)], check=True)


def prepare(checkout, run, root, port, full):
    if run.exists():
        raise ValueError(
            f"Capture already exists at {run}. Reuse it with check or choose another --name."
        )
    if not 1 <= port <= 65535 or port == 8088:
        raise ValueError("Use the isolated benchmark FHIR port")
    try:
        metadata = _get(port, "/fhir/metadata", 15)
    except RuntimeError as exc:
        raise ValueError(
            "Start gb10.sh fhir and wait for FHIR ready before prepare"
        ) from exc
    if metadata.get("fhirVersion") != "4.0.1":
        raise ValueError("Expected the benchmark R4 server")
    image = root / ".gb10/stanford.image"
    summary = mab2_au.build(
        mab2_au.inventory(checkout),
        f"http://127.0.0.1:{port}/fhir",
        run,
        30 if full else 1,
        image.read_text().strip() if image.is_file() else "unverified",
    )
    print(summary["status"], run / "review.md")
    if not summary["charts"]:
        raise ValueError(
            "No charts captured. Check the isolated FHIR service and private task ledger."
        )


def fresh(path):
    candidate = path
    number = 1
    while candidate.exists():
        number += 1
        candidate = path.with_name(f"{path.stem}-{number}{path.suffix}")
    return candidate


def require_verified(run):
    receipt = run / "private/verified.json"
    message = "Run mab2-au verify for this capture before inference"
    if not receipt.is_file():
        raise ValueError(message)
    record = json.loads(receipt.read_bytes())
    report = receipt.parent / record["report"]
    if record["capture"] != mab2_au.sha((run / "summary.json").read_bytes()) or record[
        "report_hash"
    ] != mab2_au.sha(report.read_bytes()):
        raise ValueError(message)


def verify(checkout, run, port):
    folder = run / "private"
    receipt = folder / "verified.json"
    # A failed recheck must not leave an earlier success active.
    receipt.unlink(missing_ok=True)
    path = fresh(folder / "native.md")
    counts = mab2_au_grader.check(checkout, run, port, path)
    print(dict(counts), path)
    summary = json.loads((run / "summary.json").read_bytes())
    status = summary["status"]
    if (
        not counts["both_accepted"]
        or counts["both_accepted"]
        != status.get("matched_value", 0) + status.get("matched_sentinel", 0)
        or counts["unresolved"] != status.get("reference_unresolved", 0)
        or set(counts) - {"both_accepted", "unresolved"}
        or status.get("extraction_failed")
        or status.get("reference_changed")
    ):
        raise ValueError(
            "Inspect capture and native grader failures before interpreting results."
        )
    if counts["unresolved"]:
        print("Excluded unresolved questions:", counts["unresolved"])
    mab2_au.write(
        receipt,
        {
            "capture": mab2_au.sha((run / "summary.json").read_bytes()),
            "report": path.name,
            "report_hash": mab2_au.sha(path.read_bytes()),
            "counts": dict(counts),
            "source_port": port,
        },
    )


def validate(run, fetch):
    if not shutil.which("java"):
        raise ValueError(
            "AU profile screening needs a JDK. Other stages can run without Java."
        )
    if fetch:
        invoke("scripts.fetch_validator")
        invoke("scripts.fetch_au_core")
    for arm in ("original", "adapted"):
        out = run / f"check-{arm}"
        if not (out / "summary.json").exists():
            invoke(
                "scripts.validate_au_core",
                "--cohort",
                run / arm / "cohort.json",
                "--out",
                out,
            )
    invoke("scripts.mab2_au_report", "--root", run)


def label(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value):
        raise argparse.ArgumentTypeError("Use a short directory name without slashes")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    stages = parser.add_subparsers(dest="stage", required=True)
    for name in (
        "prepare",
        "verify",
        "check",
        "view",
        "validate",
        "run",
        "grade",
        "review",
    ):
        p = stages.add_parser(name)
        p.add_argument(
            "--full",
            action="store_true",
            help="Use the full capture directory instead of the pilot",
        )
        p.add_argument(
            "--name",
            type=label,
            help="Optional separate experiment directory within pilot or full",
        )
        if name in ("prepare", "verify", "grade"):
            p.add_argument("--fhir-port", type=int, default=8080)
        if name in ("run", "grade", "review"):
            p.add_argument("--trial", type=label, default="medgemma")
        if name == "run":
            p.add_argument("--resume", action="store_true")
            p.add_argument("--model", default="google/medgemma-2-26B-A4B-it")
            p.add_argument("--base", default="http://127.0.0.1:8000/v1")
            p.add_argument("--limit", default="all")
        if name == "review":
            p.add_argument("--port", type=int, default=8092)
            p.add_argument("--summary-only", action="store_true")
        if name == "view":
            p.add_argument("--arm", choices=("original", "adapted"), default="adapted")
            p.add_argument("--port", type=int, default=8091)
        if name == "validate":
            p.add_argument(
                "--fetch",
                action="store_true",
                help="Download public validator dependencies first",
            )
    args = parser.parse_args()
    os.umask(0o077)
    checkout = args.root / "benchmarks/MedAgentBenchV2"
    folder = (
        args.root
        / "runs/mab2-au"
        / ("full" if args.full else "pilot")
        / (args.name or "default")
    )
    run = folder / "capture"
    trial = folder / "trials" / getattr(args, "trial", "medgemma")
    print("Experiment", folder)
    if args.stage == "review":
        invoke(
            "scripts.mab2_pair_review",
            "--trial-dir",
            trial,
            "--port",
            args.port,
            *(["--summary-only"] if args.summary_only else []),
        )
        return
    if args.stage == "prepare":
        prepare(checkout, run, args.root, args.fhir_port, args.full)
    if not (run / "summary.json").is_file():
        parser.error(
            "Missing capture. Run prepare with the same --full and --name settings."
        )
    common = ["--checkout", checkout, "--run", run]
    if args.stage in ("prepare", "verify"):
        verify(checkout, run, args.fhir_port)
    elif args.stage == "validate":
        validate(run, args.fetch)
    elif args.stage == "view":
        invoke(
            "clinical_sim.app",
            "--frozen-mab2",
            "--cohort",
            run / args.arm / "cohort.json",
            "--port",
            args.port,
            "--runs",
            folder / "viewer",
        )
    elif args.stage == "check":
        invoke("clinical_sim.mab2_trial", *common, "--check", "--limit", "all")
        invoke(
            "clinical_sim.mab2_retrieval",
            "--run",
            run,
            "--out",
            fresh(folder / "retrieval"),
        )
    elif args.stage == "run":
        require_verified(run)
        trial.parent.mkdir(parents=True, exist_ok=True)
        invoke(
            "clinical_sim.mab2_trial",
            *common,
            "--out",
            trial,
            "--limit",
            args.limit,
            "--base",
            args.base,
            "--model",
            args.model,
            *(["--resume"] if args.resume else []),
        )
    elif args.stage == "grade":
        report = fresh(trial / "native.md")
        print("Native report", report)
        invoke(
            "clinical_sim.mab2_trial_grade",
            *common,
            "--trial",
            trial,
            "--port",
            args.fhir_port,
            "--report",
            report,
        )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from None
    except (ValueError, RuntimeError, OSError) as exc:
        raise SystemExit(str(exc)) from None
