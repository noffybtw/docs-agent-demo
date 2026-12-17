# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, no claude CLI call (fake provider only), deps from requirements.lock

## Live-call budget
Cap for this repo: 40 calls (30 extraction calls + up to 10 schema-repair calls). Used: 0 (run ids: none; live numbers: part 2, not run yet). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.
