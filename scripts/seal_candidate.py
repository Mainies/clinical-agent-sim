"""Offline SEAL-ID candidate inference. No chart access, answer keys or grading."""

import argparse
import importlib.metadata
import json
import os
import re
import time
import zipfile
from hashlib import sha256
from pathlib import Path

MODELS = {"e4b": "google/medgemma-2-E4B-it", "26b": "google/medgemma-2-26B-A4B-it"}
CONTEXT = 32768
OUTPUT = 8192
COUNT = 103
REQUESTS_SHA = "c2527937e95b447b9ca1a2066766c1666e9184e422e1c0c42b6f03ca71dbef06"
RUN_FIELDS = {
    "model",
    "weights",
    "revision",
    "runtime",
    "template",
    "thinking",
    "precision_or_quantization",
    "context_limit",
    "deviations",
}
ANSWER_FIELDS = {
    "custom_id",
    "request_hash",
    "model",
    "thinking_switch",
    "text",
    "finish_reason",
    "input_tokens",
    "output_tokens",
    "duration_seconds",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(obj):
    return sha256(encode(obj).encode()).hexdigest()


PACKAGE_FILES = ("README.md", "requests.jsonl", "run.example.json", "run.py")


def candidate_archive(repo, supplied, scratch):
    """Expose only the four study files to the existing ZIP-based worker."""
    if supplied is None:
        names = (
            "seal-id-candidate",
            "seal-id-candidate.zip",
            "candidate",
            "candidate.zip",
        )
        matches = [repo / name for name in names if (repo / name).exists()]
        require(
            matches, "Place seal-id-candidate/ or seal-id-candidate.zip in the checkout"
        )
        require(
            len(matches) == 1,
            "Multiple candidate inputs found. Select one with --package",
        )
        supplied = matches[0]
    source = supplied.resolve()
    if source.is_file():
        return source
    if source.is_dir() and not (source / "requests.jsonl").exists():
        nested = list(source.glob("*/requests.jsonl"))
        if len(nested) == 1:
            source = nested[0].parent
    target = scratch / "candidate.zip"
    with zipfile.ZipFile(target, "x") as archive:
        for name in PACKAGE_FILES:
            item = source / name
            require(item.is_file() and not item.is_symlink(), f"Expected file {item}")
            archive.write(item, name)
    return target


def load(path):
    with zipfile.ZipFile(path) as archive:
        require(
            sorted(archive.namelist()) == list(PACKAGE_FILES),
            "Unexpected package contents",
        )
        require(
            set(json.loads(archive.read("run.example.json"))) == RUN_FIELDS,
            "Run schema changed",
        )
        raw = archive.read("requests.jsonl")
    require(
        sha256(raw).hexdigest() == REQUESTS_SHA,
        "Expected the frozen SEAL-ID candidate package",
    )
    rows = [json.loads(line) for line in raw.splitlines()]
    require(
        len(rows) == COUNT and len({r["custom_id"] for r in rows}) == COUNT,
        "Expected 103 distinct requests",
    )
    for r in rows:
        b = r["body"]
        require(
            digest({"custom_id": r["custom_id"], "body": b}) == r["request_hash"],
            "Request hash mismatch",
        )
        require(
            set(b) == {"temperature", "top_p", "seed", "max_tokens", "messages"}
            and (b["temperature"], b["top_p"], b["max_tokens"]) == (0, 0.95, OUTPUT)
            and type(b["seed"]) is int,
            "Unexpected decoding settings",
        )
        require(
            [m["role"] for m in b["messages"]] == ["system", "user"]
            and all(
                isinstance(m["content"], str) and m["content"] for m in b["messages"]
            ),
            "Expected text messages",
        )
    return rows


def atomic(path, text):
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def pin(path, obj):
    if path.exists():
        require(
            json.loads(path.read_bytes()) == obj,
            f"{path.name} changed. Do not mix runs.",
        )
    else:
        atomic(path, encode(obj) + "\n")


def render(tokenizer, template, row):
    messages = row["body"]["messages"]
    options = {
        "chat_template": template,
        "add_generation_prompt": True,
        "enable_thinking": False,
    }
    text = tokenizer.apply_chat_template(messages, tokenize=False, **options)
    # Verify the rendered role boundaries and exact content before sending token IDs.
    parts = text.split("<|turn>")
    require(
        len(parts) == 4
        and parts[0] in ("", tokenizer.bos_token)
        and parts[3].startswith("model\n")
        and "<|think|>" not in text,
        "Cannot verify native Gemma system/user/model turns or thinking-off mode. Stop for review.",
    )
    for part, message in zip(parts[1:3], messages, strict=True):
        role, sep, content = part.partition("\n")
        value, end, suffix = content.partition("<turn|>")
        require(
            role == message["role"]
            and sep
            and end
            and not suffix.strip()
            and value.strip() == message["content"],
            "Native template changed a role or prompt. Stop for review.",
        )
    ids = tokenizer.encode(text, add_special_tokens=False, truncation=False)
    native = tokenizer.apply_chat_template(
        messages, tokenize=True, return_dict=True, truncation=False, **options
    )
    require(list(native["input_ids"]) == ids, "Native template token mismatch")
    require(
        0 < len(ids) <= CONTEXT - OUTPUT,
        "Insufficient room for full prompt plus 8192 tokens",
    )
    return ids


def validate(answer, row, model, count):
    require(
        set(answer) == ANSWER_FIELDS
        and answer["model"] == model
        and answer["thinking_switch"] is False
        and all(answer[k] == row[k] for k in ("custom_id", "request_hash")),
        "Wrong response identity or schema",
    )
    require(
        answer["text"] is None or isinstance(answer["text"], str),
        "Invalid response type",
    )
    require(
        answer["finish_reason"] in ("stop", "length")
        and type(answer["input_tokens"]) is int
        and answer["input_tokens"] == count
        and type(answer["output_tokens"]) is int
        and 0 <= answer["output_tokens"] <= OUTPUT
        and isinstance(answer["duration_seconds"], (int, float))
        and answer["duration_seconds"] >= 0,
        "Completion metadata needs manual review. Keep the saved response.",
    )


def run_rows(out, rows, inputs, model, generate, initialize=lambda: None):
    """The per-case receipt is authoritative. Rebuild the exact JSONL after any interruption."""
    receipts = out / "receipts"
    receipts.mkdir(exist_ok=True)
    answers = []
    exported = out / "answers.jsonl"
    prior = (
        [json.loads(line) for line in exported.read_bytes().splitlines()]
        if exported.exists()
        else []
    )
    require(len(prior) <= len(rows), "Unexpected existing answers")
    ready = False
    pending = out / "pending.json"
    for index, (row, ids) in enumerate(zip(rows, inputs, strict=True), 1):
        path = receipts / f"{index:03d}.json"
        if not path.exists():
            require(
                index > len(prior),
                "An exported answer lacks its receipt. Do not regenerate.",
            )
            require(
                not pending.exists(),
                "Unresolved in-flight request. Inspect pending.json before retrying.",
            )
            if not ready:
                initialize()
                ready = True
            pin(
                pending,
                {
                    "index": index,
                    "custom_id": row["custom_id"],
                    "request_hash": row["request_hash"],
                },
            )
            start = time.monotonic()
            result = generate(ids, row["body"]["seed"])
            duration = time.monotonic() - start
            receipt = {
                "answer": {
                    "custom_id": row["custom_id"],
                    "request_hash": row["request_hash"],
                    "model": model,
                    "thinking_switch": False,
                    "text": result["text"],
                    "finish_reason": result["finish"],
                    "input_tokens": len(result["input_ids"]),
                    "output_tokens": len(result["output_ids"]),
                    "duration_seconds": duration,
                },
                "input_sha256": digest(result["input_ids"]),
                "output_ids": result["output_ids"],
                "seed": row["body"]["seed"],
                "native_stop": result["stop"],
            }
            pin(path, receipt)
        receipt = json.loads(path.read_bytes())
        if pending.exists() and json.loads(pending.read_bytes())["index"] == index:
            pending.unlink()
        answer = receipt["answer"]
        validate(answer, row, model, len(ids))
        require(
            receipt["input_sha256"] == digest(ids)
            and receipt["seed"] == row["body"]["seed"]
            and len(receipt["output_ids"]) == answer["output_tokens"],
            "Recorded tokens or seed differ",
        )
        answers.append(answer)
        if index <= len(prior):
            require(prior[index - 1] == answer, "Existing export differs from receipt")
        else:
            atomic(exported, "".join(encode(a) + "\n" for a in answers))
        label = "Smoke response retained" if index == 1 else "Recorded"
        print(
            label,
            index,
            "/",
            len(rows),
            answer["finish_reason"],
            answer["input_tokens"],
            answer["output_tokens"],
            flush=True,
        )
    verify(out, rows, model)


def verify(out, rows, model):
    run = json.loads((out / "run.json").read_bytes())
    audit = json.loads((out / "audit.json").read_bytes())
    require(
        set(run) == RUN_FIELDS
        and run["model"] == model
        and run["deviations"] == []
        and digest(run) == audit["run_sha256"],
        "Run metadata mismatch",
    )
    answers = [
        json.loads(line) for line in (out / "answers.jsonl").read_bytes().splitlines()
    ]
    require(
        len(answers) == len(rows) == len({a["custom_id"] for a in answers}),
        "Missing or duplicate responses",
    )
    for i, (a, r, p) in enumerate(zip(answers, rows, audit["inputs"], strict=True), 1):
        validate(a, r, model, p["tokens"])
        receipt = json.loads((out / "receipts" / f"{i:03d}.json").read_bytes())
        require(
            a == receipt["answer"]
            and p["sha256"] == receipt["input_sha256"]
            and receipt["seed"] == r["body"]["seed"]
            and len(receipt["output_ids"]) == a["output_tokens"],
            "Receipt mismatch",
        )
    require(not (out / "pending.json").exists(), "Unresolved request")
    summary = {
        "verified": len(answers),
        "length": sum(a["finish_reason"] == "length" for a in answers),
        "empty": sum(a["text"] in ("", None) for a in answers),
        "input_tokens": sum(a["input_tokens"] for a in answers),
        "output_tokens": sum(a["output_tokens"] for a in answers),
        "generation_seconds": sum(a["duration_seconds"] for a in answers),
        "answers_sha256": sha256((out / "answers.jsonl").read_bytes()).hexdigest(),
    }
    atomic(out / "summary.json", encode(summary) + "\n")
    print(model, summary, flush=True)


def prepare(args, rows):
    import torch
    from transformers import AutoTokenizer
    from vllm import SamplingParams

    weights = Path("/weights")
    cfg = json.loads((weights / "config.json").read_bytes())
    text_cfg = cfg.get("text_config", cfg)
    require(
        "gemma4" in cfg.get("model_type", "").lower(),
        "Unexpected checkpoint architecture",
    )
    require(
        bool(text_cfg.get("enable_moe_block", text_cfg.get("num_experts", 0)))
        == (args.size == "26b"),
        "Checkpoint expert configuration does not match the requested size",
    )
    require(
        not cfg.get("quantization_config") and not text_cfg.get("quantization_config"),
        "Quantised checkpoint needs review",
    )
    require(
        text_cfg.get("max_position_embeddings", 0) >= CONTEXT,
        "Checkpoint context is insufficient",
    )
    require(
        torch.cuda.is_available() and torch.cuda.is_bf16_supported(),
        "Need CUDA BF16 support",
    )
    tokenizer = AutoTokenizer.from_pretrained(
        str(weights), local_files_only=True, trust_remote_code=False
    )
    template = (weights / "chat_template.jinja").read_text()
    require("enable_thinking" in template, "No verified native thinking switch")
    inputs = [render(tokenizer, template, r) for r in rows]
    stop = tokenizer.convert_tokens_to_ids("<turn|>")
    require(
        stop is not None and tokenizer.convert_ids_to_tokens(stop) == "<turn|>",
        "Missing native end-of-turn token",
    )
    generation = json.loads((weights / "generation_config.json").read_bytes())
    eos = generation.get("eos_token_id", tokenizer.eos_token_id)
    stops = sorted(
        set([stop, tokenizer.eos_token_id] + (eos if isinstance(eos, list) else [eos]))
    )

    def params(seed):
        return SamplingParams(
            n=1,
            temperature=0,
            top_p=0.95,
            seed=seed,
            max_tokens=OUTPUT,
            stop_token_ids=stops,
            skip_special_tokens=True,
        )

    for r in rows:
        b = r["body"]
        p = params(b["seed"])
        require(
            p.seed == b["seed"]
            and p.temperature == 0
            and p.max_tokens == OUTPUT
            and p.n == 1,
            "Runtime changed requested decoding settings",
        )
    model = MODELS[args.size]
    version = importlib.metadata.version("vllm")
    template_hash = sha256(template.encode()).hexdigest()
    run = {
        "model": model,
        "weights": model + "@" + args.revision,
        "revision": args.revision,
        "runtime": "vLLM " + version + " offline",
        "template": "Native chat_template.jinja SHA256 "
        + template_hash
        + ", system and user roles, add_generation_prompt=true, enable_thinking=false",
        "thinking": "off",
        "precision_or_quantization": "BF16, unquantised",
        "context_limit": CONTEXT,
        "deviations": [],
    }
    gpu = torch.cuda.get_device_properties(0)
    audit = {
        "run_sha256": digest(run),
        "requests_sha256": REQUESTS_SHA,
        "image": args.image,
        "gpu": gpu.name,
        "gpu_bytes": gpu.total_memory,
        "torch": str(torch.__version__),
        "transformers": importlib.metadata.version("transformers"),
        "tokenizer": type(tokenizer).__name__,
        "tokenizer_sha256": sha256(
            (weights / "tokenizer.json").read_bytes()
        ).hexdigest(),
        "config_sha256": sha256((weights / "config.json").read_bytes()).hexdigest(),
        "architecture": cfg.get("architectures"),
        "checkpoint_context": text_cfg["max_position_embeddings"],
        "decoding": {
            "base_seed": 17,
            "per_case_seed": "requests.jsonl",
            "temperature": 0,
            "requested_top_p": 0.95,
            "runtime_top_p": p.top_p,
            "sampling": "greedy, top_p inactive",
            "max_tokens": OUTPUT,
            "stop_token_ids": stops,
            "n": 1,
            "frequency_penalty": 0,
            "presence_penalty": 0,
            "repetition_penalty": 1,
            "thinking_switch": "Native template only. No API extension.",
            "finish_reason": "Native vLLM stop or length, unchanged",
        },
        "inputs": [{"tokens": len(ids), "sha256": digest(ids)} for ids in inputs],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    pin(args.out / "run.json", run)
    pin(args.out / "audit.json", audit)
    pin_template = args.out / "chat_template.jinja"
    if not pin_template.exists():
        atomic(pin_template, template)
    require(pin_template.read_text() == template, "Saved template mismatch")
    print(
        model,
        gpu.name,
        "inputs",
        len(inputs),
        "longest",
        max(map(len, inputs)),
        "output reserve",
        OUTPUT,
        flush=True,
    )
    if args.preflight:
        return
    from vllm import LLM

    engine = None

    def initialize():
        nonlocal engine
        engine = LLM(
            model=str(weights),
            dtype="bfloat16",
            max_model_len=CONTEXT,
            max_num_seqs=1,
            enforce_eager=True,
            gpu_memory_utilization=0.80,
            enable_prefix_caching=False,
            generation_config="vllm",
            trust_remote_code=False,
        )

    def generate(ids, seed):
        (result,) = engine.generate(
            [{"prompt_token_ids": ids}], params(seed), use_tqdm=False
        )
        (answer,) = result.outputs
        return {
            "text": answer.text,
            "finish": answer.finish_reason,
            "input_ids": list(result.prompt_token_ids),
            "output_ids": list(answer.token_ids),
            "stop": answer.stop_reason,
        }

    run_rows(args.out, rows, inputs, model, generate, initialize)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", choices=MODELS, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("/results"))
    args = parser.parse_args()
    require(re.fullmatch("[a-f0-9]{40}", args.revision), "Missing model revision")
    prepare(args, load(Path("/candidate.zip")))
