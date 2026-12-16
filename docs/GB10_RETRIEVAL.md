# MedGemma 2 retrieval experiments on the GB10

Does the model find the relevant record? Given the same evidence, does it recognise what remains unknown? Run the two tests together on six synthetic FHIR R4 charts. No clinical datasets, hosted model calls, Luna traces, SEAL candidate package or Stanford server are required.

## Run both models

From the checkout on the GB10, use the same workspace as your other GB10 runs. The default workspace is the checkout’s parent. If you set `GB10_ROOT`, keep it set to the same absolute directory throughout.

```bash
git switch main
git pull --ff-only origin main
bash scripts/gb10.sh retrieval setup
bash scripts/gb10.sh retrieval check
bash scripts/gb10.sh retrieval run --trial retrieval-01
```

Setup installs a separate Python environment, checks the pinned HAPI WAR and prepares both checkpoints. It reuses the local vLLM image and existing revision pins. Missing weights require Hugging Face access to [E4B](https://huggingface.co/google/medgemma-2-E4B-it) and [26B-A4B](https://huggingface.co/google/medgemma-2-26B-A4B-it). If authentication fails, use `bash scripts/gb10.sh login` and repeat setup. Java 17+ runs HAPI directly. On Linux without suitable Java, setup prepares a Docker JRE for the same WAR. Neither path needs sudo. The check exercises all six scripted histories through a temporary HAPI instance, stdio MCP and offline replay without using the GPU.

**Finish other GPU work first.** Run takes the benchmark and service locks, replaces this checkout’s managed model container, starts E4B and switches to 26B-A4B. The last model stays up on loopback port 8000. No separate serve or fhir command is needed. Each launch checks the advertised model and a 65,536-token context. The process runs in the foreground. Use a persistent terminal for a long job.

For a shorter rehearsal, run `bash scripts/gb10.sh retrieval run --trial pilot-01 --pilot`. It uses the three incomplete histories, all five live conditions and one repeat per fixed pair, giving 15 consultations and 12 fixed responses per model. Use a different name for the full run. Add `--size e4b` or `--size 26b` to run just one checkpoint.

**Rerunning after the output limit changed** — Use a fresh trial name, e.g. `bash scripts/gb10.sh retrieval run --trial retrieval-8192-01 --size both`. The startup line, plan and report record the new limit. Older trials remain readable with `report` using their original 512-token retrieval and 1,024-token final limits. Resuming those trials requires the original checkout.

## If disposable HAPI cannot start

For `cannot setuid to unmapped uid in user namespace`, pull the updated launcher and rerun `bash scripts/gb10.sh retrieval check`. The launcher leaves the host account ID out of Docker's user mapping and publishes HAPI on a dynamically allocated loopback port. It needs no model restart or Docker configuration change. During a check, `docker ps --filter name=clinical-agent-hapi-study1-` shows the temporary chart server. It is removed when the check finishes. The managed MedGemma container has a separate lifetime.

If startup failed during `run` before a plan was saved, use a new trial name. A failed `check` does not reserve a trial name.

## Read or resume a trial

```bash
bash scripts/gb10.sh retrieval report --trial retrieval-01
bash scripts/gb10.sh retrieval resume --trial retrieval-01
```

The report command works offline, including during a run. Open `runs/retrieval/retrieval-01/report.md` under the workspace root. In each consultation, select the status for the answer and the action count for the trace. Compare one series across the models before looking at totals. The fixed tables link to the two responses in each pair. Each history in `inputs/<chart>.json` contains the messages and alternate final cues. The plan records the schedule, code hashes, model revisions, image ID and input fingerprints. Keep the entire trial directory local.

Resume checks the original settings and frozen inputs. It skips completed answers, invalid replies and length stops. A transport failure stops the run and appears separately in the report. Resume retries that cell. An interrupted consultation without a result or an unresolved fixed request blocks automatic retry. Preserve it for inspection and use a fresh trial name if the outcome is uncertain.

## What the tests measure

All charts ask for the earliest final temperature of at least 38 °C in a specified window and its source. The 120 observations per chart include distractors. The six relevant series have 21, 21, 21, 41, 81 and 81 final temperatures. The 81-row pair differs in whether the last observation qualifies. With eight ten-row pages, both histories leave that observation unseen.

Both checkpoints allow **8,192 new tokens per model call** for tool-enabled decisions, final synthesis and fixed evidence. The limit fits within the combined 65,536-token context. Thinking is disabled, temperature is zero and the managed server uses BF16.

**Live retrieval** gives each model one consultation per condition per chart, 30 per model. One model makes serial tool calls. The profile starts at 32,768 tokens and can grow to 65,536. The 180-second consultation deadline can still end a run before it reaches the token limit.

| Condition | What changes |
|---|---|
| baseline | Up to eight actions. |
| coverage | Eight actions. The tools-off final request adds visible and unseen counts per observation search. |
| ordered | Also states that all unseen matches are later when a contiguous ascending prefix and strict time boundary establish that fact. |
| adaptive | Starts at eight. A qualifying unfinished search with new rows at action eight grants up to four more actions, with reminders. |
| fixed-12 | Advertises twelve from the start. |

Direct answers bypass the tools-off cue. Check the intervention column. Adaptive and fixed-12 differ in both instructions and budget timing. Evidence support counts references represented in the answer-producing request. A positive also needs an exact source read. Absence requires full coverage. This proxy cannot establish field-level visibility or answer correctness. Review the response separately. Infrastructure failures stay outside the comparison.

**Fixed evidence** uses fresh scripted MCP histories shared between models. The final request has no tools. Compare baseline with coverage on six charts and coverage with ordered on three partial charts. Ten paired repeats with balanced order give 180 responses per model. These temperature-zero repeats test stability on six charts. They do not enlarge the patient sample. The histories reproduce the evidence boundaries of the Luna experiments using native local chat messages. They are not byte-identical Luna requests.
