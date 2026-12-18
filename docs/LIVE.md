# Live extraction run (part two, not run yet)

What it measures: field-level exact match of the LLM extraction on the thirty requests of
evals/requests.yaml, through the Claude Code CLI with `claude-sonnet-5-5`. One extraction call per
request; an answer that does not parse or does not fit the schema gets one schema-repair call while
repairs are left (at most ten in the batch, counted from the `repair` lines of the counter file). Every call, retries included, is counted in a counter
file under a file lock, with a hard cap of forty. Nothing in the bot, the checks or the signing step
is part of this run: it measures the model's extraction only.

## Commands (from a fresh clone of the reviewed commit, see the integrator's run_live.sh)
```bash
pip install -e .
python -m docs_agent live --requests evals/requests.yaml --model claude-sonnet-5-5 \
  --out "$R" --calls "$R/calls.jsonl" --budget 40 --max-repairs 10
python -m docs_agent live-report --out "$R" --calls "$R/calls.jsonl"
```
`$R` is one fixed results directory outside the clone. A rerun with the same `--out` and `--calls`
resumes: requests whose last row is an answer are skipped; requests whose last row is an error row are
tried again (new counted starts under the same cap of forty; rows are append-only), and the counter keeps
counting. Never point a rerun at a new counter file: a new counter file means a new cap.

When the batch stops (exit 1, rows kept):
- the second request in a row that ends without a usable reply (no readable result envelope after the
  one counted retry) stops the batch, so one systematic CLI problem cannot use up the cap;
- a non-zero exit code of the CLI with nothing on stdout stops it at once, as do an error envelope, a
  binary that cannot start, and the cap.

The CLI command line of each call (claude CLI flags confirmed in wave 0):
`claude -p --output-format json --tools "" --strict-mcp-config --mcp-config '{"mcpServers":{}}'
--restricted --safe-mode --disable-slash-commands --no-session-persistence --model claude-sonnet-5-5
--system-prompt <extraction instructions>`, the request on stdin as one JSON string, cwd a fresh
`mktemp -d`. The child environment never holds a name starting with ANTHROPIC_, AWS_,
CLAUDE_CODE_USE_, GOOGLE_, VERTEX_ or CLOUD_ML_. The subscription token CLAUDE_CODE_OAUTH_TOKEN,
which the integrator's launcher sets, is passed on: without it the CLI falls back to its own stored
login (the first live start failed that way, with an error envelope "Failed to authenticate", one
counted call; an error envelope now names its reason in the stop line). `live` refuses to start when
ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, ANTHROPIC_BASE_URL, CLAUDE_CODE_USE_BEDROCK or
CLAUDE_CODE_USE_VERTEX is set.

## What is stored (all through one scrub at write time)
- `calls.jsonl`: one line per counted call (`n`, `kind` extract / repair / retry, `model`, `item`, `ts`).
- `extractions.jsonl`: one row per attempt of a request (append-only; an error row holds the error text,
  the cost of the replies received before the error, and whether a repair call was made): validity, repaired or not, the parse problems, the extracted
  fields, the per-field verdict against the gold record (computed in memory before writing), cost
  (`total_cost_usd` of its calls) and duration.
- `envelopes.jsonl`: every CLI result envelope, also those received before a later call of the same
  request failed.
- Every e-mail address in any stored value or key is replaced by `<email>`; `session_id` and `uuid`
  are replaced by fixed placeholders. The per-field verdicts are booleans, so masking the contact
  address does not change the score.

## How the numbers are computed (`live-report`, from the stored rows only)
The last row of each request counts. A request whose last row is an error row (the CLI gave no usable
reply) is its own line, `requests_with_error`, and stays out of the field accuracy: "the CLI did not
answer" and "the model was wrong" are two numbers.
- fields correct / fields total: sum of the per-field verdicts over the answered requests / thirteen per
  answered request.
- requests fully correct: answered requests whose thirteen verdicts are all true.
- repair rate: requests with a repair call / requests; repair calls: `repair` lines of `calls.jsonl`.
- cost per document: sum of `cost_usd` of all rows (error rows and earlier attempts included: those calls
  were made) / answered requests. This is the API-equivalent figure the CLI
  reports (`total_cost_usd`), not money paid; the CLI adds its own system prompt, so a bare API call
  would cost less.
- counted calls: lines of `calls.jsonl`.
