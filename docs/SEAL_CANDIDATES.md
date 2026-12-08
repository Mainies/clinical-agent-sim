# SEAL-ID candidate inference on the GB10

This is a separate, text-only experiment. No FHIR, agent harness, tools, retrieval, examples or grader enter candidate inference. The machine running the study owns its private input and outputs.

## Transfer and launch

Privately copy the extracted folder to `clinical-agent-sim/seal-id-candidate/` on the GB10, or place the original `seal-id-candidate.zip` in the checkout. Keep both out of Git. For a folder, the launcher temporarily packages only `requests.jsonl`, `README.md`, `run.example.json` and `run.py`. If both inputs exist, select one with `--package`. The loader verifies the frozen requests file, all 103 identifiers and the canonical request hashes. The runner never executes code in the ZIP.

From the checkout on the GB10 run

```sh
git switch main
git pull --ff-only
bash scripts/gb10.sh seal
```

The launcher prints a private log command. Follow it to confirm startup. It uses the existing Hugging Face login to fetch the gated E4B weights if needed. The larger checkpoint is the already pinned 26B A4B installation. If E4B access is unavailable, obtain access to google/medgemma-2-E4B-it or use `--size 26b` separately. Use `--package /absolute/path/candidate.zip` for another input location. This flag also accepts a directory.

The worker waits on the same GPU lock as the current managed budget sweep. Check the log if a different job owns the GPU. Only the managed sweep participates in this lock. Both tokenisation checks run before generation. Once those pass the launcher stops the project-managed model service to free GPU memory. FHIR remains untouched. After completion, restore serving if needed with `MEDGEMMA_CONTEXT=131072 bash scripts/gb10.sh serve`.

Optional launch flags include `--download-only`, `--preflight` and `--size e4b`. Preflight checks hardware, tokenizer, template, input lengths and requested sampling arguments. It writes pinned metadata without generating answers. The default runs both checkpoints sequentially.

## Protocol

The existing pinned GPU image runs vLLM offline inside a network-disabled container. Only the candidate ZIP, one checkpoint, the runner and its private output directory are mounted. The model receives token IDs rendered by the checkpoint's native template. The runner checks both prompt texts, distinct roles, disabled thinking and native tokenisation. Every prompt must fit 32,768 total tokens including 8,192 reserved for generation. Any unsupported representation stops the run.

One greedy completion per case uses the supplied seed. Temperature zero makes top-p inactive. The runner supplies 0.95 and records the runtime value, which vLLM may normalise for greedy decoding. Model-specific termination tokens are retained. The API extension flag in answers.jsonl is false because thinking is disabled directly during native rendering. The result text is the complete vLLM completion, unchanged. No clinical or format judgement influences retries.

The first real case is the smoke test. It is checked for matching tokens, identity and exportable completion metadata, then retained. Per-case receipts include generated token IDs. Timing covers the generation call, excluding model loading. audit.json records the hardware, runtime settings, tokenizer and input hashes. Keep the entire run directory private.

## Recovery and return

Rerun the same command to resume. Existing receipts are reused, including empty, malformed and length-limited answers. A pending request without a receipt is ambiguous. Stop and investigate locally. Only if you establish that no completion was returned after an infrastructure failure, rerun with the relevant size and one-based index, for example `bash scripts/gb10.sh seal --size e4b --retry-unresolved 7`. Never use this to replace a recorded answer. If an unsupported template or decoding setting requires adaptation, agree on a separate protocol first.

By default results live beside the repository under `runs/seal-id/medgemma2/` in GB10_ROOT. Each model directory has answers.jsonl, run.json and local audit files. Only after verifying all 103 unique mappings does the launcher produce `e4b.private.zip` or `26b.private.zip`, each with just answers.jsonl and run.json. Transfer those two ZIPs privately to the study team for independent scoring. No benchmark accuracy is calculated here.
