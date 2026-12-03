"""Private, two-pass development review of public MIMIC demo / NEJM overlap.

Not a candidate evaluation, diagnostic gold, or a FHIR import. No full MIMIC data.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from clinical_sim.agent import ChatModel, ModelConfig

VERSION = "mimic-nejm-exploration/0.1"


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    path.chmod(0o600)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(workbench, output):
    workbench, output = workbench.resolve(), output.resolve()
    if output.exists():
        raise ValueError("Use a fresh output directory")
    # Explicit public-demo roots; never use MIMIC_DATA_DIR or a full-data loader.
    sys.path.insert(0, str(workbench / "src"))
    import duckdb
    from mimic_local.assessment import prepare_assessment, assessment_input, reviewer_reference, summary
    from mimic_local.enrichment import attach_ed_demo, prepare_enrichment, enrichment_context
    base = workbench / "data/mimic-iv-demo-2.2"
    build = json.loads((base / "build.json").read_text())
    if (build.get("slug"), build.get("version")) != ("mimic-iv-demo", "2.2"):
        raise ValueError("Expected the public demo v2.2")
    output.mkdir(parents=True, mode=0o700)
    con = duckdb.connect(config={"memory_limit": "2GB", "threads": 2,
        "temp_directory": str(output / "scratch"), "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false"})
    try:
        for module in ("hosp", "icu"):
            con.execute(f"CREATE SCHEMA {module}")
        for name, info in build["tables"].items():
            module, table = name.split(".")
            if module not in ("hosp", "icu") or not table.replace('_','').isalnum():
                raise ValueError("Unexpected table name")
            parquet = (base / info["parquet"]).resolve()
            if base.resolve() not in parquet.parents or sha(parquet) != info["parquet_sha256"]:
                raise ValueError("Public demo build hash/path mismatch")
            con.execute(f'CREATE VIEW {module}."{table}" AS SELECT * FROM read_parquet(\'{str(parquet).replace(chr(39), chr(39)*2)}\')')
        prepare_assessment(con)
        attach_ed_demo(con, workbench / "data/mimic-iv-ed-demo-2.2/raw")
        prepare_enrichment(con)
        rows = con.execute("SELECT case_id, first_chapter1, any_chapter1 FROM assessment_screen ORDER BY hadm_id").fetchall()
        groups = {"first_listed_infectious_chapter": [], "secondary_only_infectious_chapter": [], "no_infectious_chapter": []}
        for case_id, first, any_code in rows:
            label = "first_listed_infectious_chapter" if first else "secondary_only_infectious_chapter" if any_code else "no_infectious_chapter"
            groups[label].append(case_id)
        rng = random.Random(20261203)
        selection = [(label, identity) for label, ids in groups.items() for identity in rng.sample(ids, min(4, len(ids)))]
        catalog, source_hashes = [], {}
        for index, path in enumerate(sorted((ROOT / "datasets/eval/nejm_eval").glob("*.json")), 1):
            raw = json.loads(path.read_bytes())
            catalog.append({"nejm_id": f"N{index:03d}", "diagnosis": raw["final_diagnosis"]["diagnosis"]})
            source_hashes[path.name] = sha(path)
        write(output / "nejm-catalog.private.json", catalog)
        cases = []
        for index, (stratum, case_id) in enumerate(selection, 1):
            name = f"M{index:03d}"
            path = output / name
            path.mkdir(mode=0o700)
            strict = assessment_input(con, case_id)
            strict["case"]["case_id"] = name
            reference = reviewer_reference(con, case_id)
            visible = {"strict_24h_evidence": strict, "supplementary_context": enrichment_context(con, case_id)}
            write(path / "visible.json", visible)
            write(path / "reference.private.json", reference)
            cases.append({"id": name, "stratum": stratum, "source_case_id": case_id,
                          "visible_sha256": sha(path / "visible.json"),
                          "visible_compact_bytes": len(json.dumps(visible, separators=(',', ':'), ensure_ascii=False).encode())})
        manifest = {"version": VERSION, "status": "prepared", "public_demo_only": True,
                    "source_workbench": str(workbench), "build_sha256": sha(base / "build.json"),
                    "nejm_source_hashes": source_hashes, "nejm_catalog_sha256": sha(output / "nejm-catalog.private.json"),
                    "source_code_hashes": {name: sha(workbench / "src/mimic_local" / name) for name in ("assessment.py", "enrichment.py")},
                    "seed": 20261203, "sampling": "Four admissions per retrospective code stratum; not representative. Same-patient admissions may repeat.",
                    "stratum_sizes": {k: len(v) for k, v in groups.items()}, "source_summary": summary(con),
                    "cases": cases, "max_model_calls": 24, "max_output_tokens_per_call": 1536,
                    "max_input_bytes_per_call": 180000, "clinical_validation": False,
                    "purpose": "Exploratory reviewer annotations only; not agent evaluation, training, or gold"}
        write(output / "manifest.json", manifest)
        print(json.dumps({"prepared": len(cases), "output": str(output), "stratum_sizes": manifest["stratum_sizes"],
                          "input_bytes": {c['id']: c['visible_compact_bytes'] for c in cases}}))
    finally:
        con.close()


BLIND = """You are reviewing the feasibility of public-demo clinical research cases.
This is exploratory annotation, not patient care, diagnostic gold, or model evaluation.
Use only supplied evidence. Strict admission+24h evidence and supplementary context
must remain distinct. ED triage times are proxies; ED temperatures may have recording
unit errors. Missing findings are unknown. No external retrieval. Do not invent
history, examination, preliminary results, or medication administrations.
Return JSON only with: syndromes (list of strings), differential (up to 3 objects
with diagnosis, supporting_evidence, conflicting_or_missing_evidence), task_suitability
(summary, differential, management, infection_prevention: each an object with level
'supported'/'limited'/'insufficient' and reason), strict_only_limitations,
supplementary_evidence_used, missing_critical_context. Evidence citations must be
JSON pointers into the input; uncertainty is expected. Keep output concise."""

CROSSWALK = """You are a private exploratory crosswalk reviewer. You see a prior blinded
evidence review, retrospective discharge codes, and a NEJM diagnosis catalogue.
Discharge codes do not establish an active condition or what was diagnosable at 24h.
The catalogue supplies comparison labels, not evidence about the MIMIC patient.
Return JSON only: matches (up to 3 objects with nejm_id, relation 'same_diagnosis' or
'related_diagnosis' or 'shared_syndrome', basis 'visible_evidence' or 'retrospective_code'
or 'both', rationale, visible_support 'supported'/'limited'/'not_established'),
no_clear_match (boolean), review_priority 'high'/'medium'/'low', caveats (list).
Use valid catalogue IDs only; return no matches if none are defensible. This is
candidate overlap, not confirmed diagnostic concordance. Do not create gold labels."""


def read_key(path):
    key = os.getenv("OPENAI_API_KEY", "")
    if not key and path.exists():
        for line in path.read_text().splitlines():
            if line.strip().startswith("OPENAI_API_KEY="):
                key = line.strip().split("=", 1)[1].strip().strip('\"\'')
    if not key:
        raise ValueError("Set OPENAI_API_KEY in the local .env file; do not put it in chat")
    return key


def run(output, env_file):
    manifest = json.loads((output / "manifest.json").read_text())
    if manifest["status"] != "prepared":
        raise ValueError("Already attempted; use a new version for another model run")
    model = ChatModel(ModelConfig(api_key=read_key(env_file)))
    catalog = json.loads((output / "nejm-catalog.private.json").read_text())
    if sha(output / "nejm-catalog.private.json") != manifest['nejm_catalog_sha256']:
        raise ValueError("Catalogue changed after preparation")
    manifest.update(status="running", model=model.config.public(), started_at=time.time(), calls_attempted=0)
    write(output / "manifest.json", manifest)
    usage, outcomes = Counter(), []

    def call(case_path, stage, system, data):
        if manifest["calls_attempted"] >= manifest["max_model_calls"]:
            raise ValueError("Call budget exhausted")
        content = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
        if len(content.encode()) > manifest['max_input_bytes_per_call']:
            raise ValueError("Input exceeds pilot byte cap; no clinical text truncated")
        payload = model.prepare({"model": model.config.model, "max_completion_tokens": manifest['max_output_tokens_per_call'],
            "reasoning_effort": "none", "messages": [{"role":"system","content":system},{"role":"user","content":content}]})
        write(case_path / f"{stage}.request.json", payload)
        manifest['calls_attempted'] += 1
        write(output / 'manifest.json', manifest)
        start = time.monotonic()
        result = model.complete(payload, timeout=120)
        write(case_path / f"{stage}.response.json", result)
        for k,v in (result.get('usage') or {}).items():
            if isinstance(v, int): usage[k] += v
        if result['choices'][0].get('finish_reason') == 'length':
            raise ValueError("Output truncated; not accepted as completed review")
        parsed = json.loads(result['choices'][0]['message']['content'])
        if not isinstance(parsed, dict): raise ValueError("Expected JSON object")
        write(case_path / f"{stage}.json", parsed)
        return parsed, round(time.monotonic()-start, 2)

    try:
        for case in manifest['cases']:
            path = output / case['id']
            try:
                if sha(path / 'visible.json') != case['visible_sha256']: raise ValueError('Evidence changed')
                blind, elapsed = call(path, 'blind', BLIND, json.loads((path/'visible.json').read_text()))
                if not all(k in blind for k in ('syndromes','differential','task_suitability')): raise ValueError('Invalid blind review schema')
                ref = json.loads((path/'reference.private.json').read_text())
                match, elapsed2 = call(path, 'crosswalk', CROSSWALK, {'blinded_review':blind,
                    'retrospective_discharge_codes':ref['discharge_codes'], 'nejm_catalog':catalog})
                if not isinstance(match.get('matches'),list) or not isinstance(match.get('no_clear_match'), bool): raise ValueError('Invalid crosswalk schema')
                ids = {c['nejm_id'] for c in catalog}
                if any(m.get('nejm_id') not in ids for m in match['matches']): raise ValueError('Unknown NEJM identifier')
                outcomes.append({'id':case['id'],'status':'reviewed','stratum':case['stratum'], 'blind':blind,
                    'crosswalk':match,'elapsed_seconds':elapsed+elapsed2})
                print(case['id'] + ': reviewed', flush=True)
            except Exception as error:
                # Do not print record content or provider echoes; preserve completed artifacts.
                outcomes.append({'id':case['id'],'status':'failed','error_type':type(error).__name__})
                print(case['id'] + ': failed (' + type(error).__name__ + ')', flush=True)
                if type(error).__name__ == 'InfrastructureError': break
            finally:
                write(output/'results.private.json', {'outcomes':outcomes,'provider_usage':dict(usage)})
    finally:
        manifest.update(status='finished', finished_at=time.time(), reviewed=sum(x['status']=='reviewed' for x in outcomes),
                        failed=sum(x['status']=='failed' for x in outcomes), unattempted=len(manifest['cases'])-len(outcomes),
                        provider_usage=dict(usage))
        write(output/'manifest.json',manifest)
    print(json.dumps({k:manifest[k] for k in ('status','reviewed','failed','unattempted','calls_attempted','provider_usage')}))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare'); p.add_argument('workbench',type=Path); p.add_argument('output',type=Path)
    r=sub.add_parser('run'); r.add_argument('output',type=Path); r.add_argument('--env-file',type=Path,default=ROOT/'.env')
    args=parser.parse_args()
    if args.command=='prepare': prepare(args.workbench,args.output)
    else: run(args.output,args.env_file)
