# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|
| R1 | tests passed on a fresh clone (1 skipped: the raw-file pin, whose files come with the results commit) | 126 | tests | `pytest -p no:cacheprovider` | 2026-12-17 | E1 | c820f82 | results/20261217-tests/pytest.txt |
| R2 | eval requests driven to signed offline (scripted fake model, mock e-sign, webhook) | 30/30 | requests | `python -m docs_agent simulate` | 2026-12-17 | E1 | c820f82 | results/20261217-offline/simulate/summary.json |
| R3 | fields equal to the gold record, offline (scripted fake model) | 390/390 | fields | `python -m docs_agent simulate` | 2026-12-17 | E1 | c820f82 | results/20261217-offline/simulate/summary.json |
| R4 | requests that used the repair call, offline (both scripted on purpose) | 2 | requests | `python -m docs_agent simulate` | 2026-12-17 | E1 | c820f82 | results/20261217-offline/simulate/summary.json |
| R5 | bad samples passed | 4/4 | samples | `python -m docs_agent bad-samples` | 2026-12-17 | E1 | c820f82 | results/20261217-offline/bad-samples/bad-samples.jsonl |
| R6 | tests passed on a fresh clone of the fix commit (1 skipped: the raw-file pin, whose files come with the results commit) | 171 | tests | `pytest -p no:cacheprovider` | 2026-12-18 | E1 | 0f5c414 | results/20261218-fix-tests/pytest.txt |
| R7 | eval requests driven to signed offline (scripted fake model, mock e-sign, webhook) | 30/30 | requests | `python -m docs_agent simulate` | 2026-12-18 | E1 | 0f5c414 | results/20261218-fix-offline/simulate/summary.json |
| R8 | fields equal to the gold record, offline (scripted fake model) | 390/390 | fields | `python -m docs_agent simulate` | 2026-12-18 | E1 | 0f5c414 | results/20261218-fix-offline/simulate/summary.json |
| R9 | requests that used the repair call, offline (both scripted on purpose) | 2 | requests | `python -m docs_agent simulate` | 2026-12-18 | E1 | 0f5c414 | results/20261218-fix-offline/simulate/summary.json |
| R10 | bad samples passed | 4/4 | samples | `python -m docs_agent bad-samples` | 2026-12-18 | E1 | 0f5c414 | results/20261218-fix-offline/bad-samples/bad-samples.jsonl |
| R11 | tests passed on a fresh clone of the commit that pins the raw-timestamp MAC and the date shape in their tests | 172 | tests | `pytest -p no:cacheprovider` | 2026-12-18 | E1 | 0a90957 | results/20261218-pin-tests/pytest.txt |
| R12 | tests passed on a fresh clone of the commit that passes the subscription token on to the CLI child | 173 | tests | `pytest -p no:cacheprovider` | 2026-12-18 | E1 | fcd6350 | results/20261218-token-tests/pytest.txt |

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, no claude CLI call (fake provider only), deps from requirements.lock

## Live-call budget
Cap for this repo: 40 calls (30 extraction calls + up to 10 schema-repair calls). Used: 0 (run ids: none; live numbers: part two, not run yet). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.
