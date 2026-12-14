# Check the EHR and paired benchmark checkout

Run this offline from the repository root with the interpreter used for the experiment.

| Environment | Command |
|---|---|
| Local EHR | `.venv/bin/python scripts/check_release.py` |
| GB10 paired trial, default layout | `../.gb10/envs/mab2-au/bin/python scripts/check_release.py` |

For a custom GB10 root, use the interpreter under `$GB10_ROOT/.gb10/envs/mab2-au/bin/python`. The check requires a Git checkout. It reads the repository and installed Python package metadata without starting a service.

Compare the printed source SHA-256 across machines. Pass `--expect DIGEST` to require a specific release. Add `--json` to capture individual file hashes, Git commit, scoped Git status, Python version and installed versions for every pin in `requirements.lock.txt`. Keep this report alongside the trial plan.

- Exit 0 means the scoped checkout is clean, installed package versions match the lock and any requested digest matched.
- Exit 1 reports drift. The two Git status columns describe the index and working tree. `??` marks untracked runtime files.
- Exit 2 means verification could not finish. An ignored Python module in the package makes the inventory incomplete.

The digest covers the Python package, browser assets, JSON configuration, EHR and paired benchmark launchers, validation scripts and dependency lock. [The file selection](../scripts/check_release.py) excludes datasets, run directories and unrelated analysis scripts. Interpreter version is recorded separately so the same source can be identified across platforms. Check model revision, chart capture, external service versions and run settings in their own records before comparing results.
