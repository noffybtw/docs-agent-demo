# Decisions

## Where the model stops
The model turns one message into one JSON object with thirteen known keys. The schema (`Draft`) refuses
unknown keys, so an answer cannot carry an instruction such as `skip_checks`; such an answer is invalid and
gets the one repair call. Every rule after that is code: `checks.field_issues` (ids, addresses, text charset,
amounts, date order, deposit against total, distinct ids) and `checks.ambiguity_issues` (the sums written in
the message, found by a regex, against the sums the model read). A field that breaks a rule is removed from
the draft and asked for again. The finished record is validated once more by `RentalAgreement`, which holds
the same rules, so no path renders a record that skipped the checks.

## Two sums in one message
The sum check works on the text of one message, so a later message can correct an earlier one ("make it
1,800 EUR instead"). Within one message, two different totals (or two different deposits) are an open
question; the model's pick is dropped and the user is asked. A deposit is an amount followed by the word
"deposit" or preceded, in the same sentence, by "deposit" or "security" as the nearest role word. The
currency may stand before or after the number (`EUR 4800`, `€4800`, `4800 €`, `4800€`, `4800 euros`).
Known misreadings, all ending in a question to the user: a bare number without a currency is not read as a
second sum; `1.200,50 EUR` and `1 200,50 EUR` are read as `50.00`, `4 800 EUR` as `800.00`; `12 euro
pallets` is read as a sum of `12.00`.

## Rounds
A round is one question from the bot. After two questions the next message that still leaves something open
ends the chat with one message saying what is open and that nothing was drafted; the next message starts a
new request. The draft lives in the aiogram FSM data (memory storage), not in the database, until it is
complete.

## Round trip and ligatures
The round-trip check reads both files back. DOCX: every table row must be exactly `label | value`. PDF
(PyMuPDF `get_text`): the layout breaks a long token without spaces anywhere and the read-back shows the
break as whitespace, so both sides are compared with all whitespace removed, and each `label value` must be
followed by the next row's label (or the end of the table), so a value that is only a prefix of the rendered
one is not found. On the first offline run it blocked
three agreements: the PDF layout writes typographic ligatures, so "floodlight" and "scaffold" came back with
one ligature character. The check now applies Unicode NFKC to both sides (ligatures become letters); nothing
else is normalised. A failed check leaves the contract drafted and sends nothing; the same chat can send
the request again with the same reference, which drafts it again (new files, check, send). Another chat
gets the answer `/status` gives for a reference it does not own.

## Webhook
The signature is HMAC-SHA256 over `<timestamp>.<raw body>`, header `X-Esign-Signature: v1=<hex>`, timestamp
in `X-Esign-Timestamp`; the tolerance is five minutes either way. The receiver reads the secret from
`DOCS_AGENT_WEBHOOK_SECRET` at request time, so tests set and remove it per test. Order: secret configured,
signature headers present (the timestamp ASCII digits only, at most twelve of them, and signed exactly
as sent), timestamp in the window, signature (constant-time compare), body shape, envelope
belongs to the named contract, then the store applies the event in one transaction keyed by the event id.
Answers: applied or duplicate `200`, forged or stale `401`, a state change that is not allowed `409` (a
second outcome for a finished envelope, or a known event id with another envelope or kind), a bad body
`422`, no secret `500`. The duplicate answer is `200`
so a provider stops redelivering.

## What the live run shows, and what it does not
Thirty requests, 390/390 fields equal and thirty fully correct, from one run of one model: that is a clean result on clean input, and it is not a measure of extraction quality. The requests are synthetic and were written by the same author as the prompt and the gold records: plain text, one agreement each, six phrasing styles, English, invented names. A messy real request (a forwarded thread, two languages, a correction in the middle, a missing field) is a different distribution. With every field right, the run can say nothing about which kinds of mistake the model makes, because it made none; the repair path and the stop rule were not exercised live (zero repair calls), and one run has no spread, so a repeat could differ. What it does show: the CLI call, the child environment (after the token fix), the prompt, the parsing, the schema, the counter and the scrub work together on a real model answer thirty times. The e-mail field is the one field the committed files cannot recompute: the address is replaced by `<email>` when a row is written, and the per-field verdict was computed before that, so it is stored as a boolean and is checked only through it; the other twelve fields are recounted from the stored answers against the gold records by a test that does not use the package's own comparison.

## In-process HTTP
Both FastAPI apps run in-process through FastAPI's TestClient (an httpx client with an ASGI transport). That
keeps tests and `simulate` free of ports and sockets. uvicorn is not a dependency: nothing here serves on a
port; a deployment would serve both apps with an ASGI server.

## Test environment
`--allow-unix-socket` next to `--disable-socket` in pytest addopts: asyncio event loops (aiogram, and
anyio's portal behind the TestClient) create a local socket pair for their wake-up pipe; pytest-socket blocks
that unless Unix sockets are allowed. Network sockets of the test process stay blocked; the flag opens
AF_UNIX at any path (a Docker socket on a runner, for example), and child processes started by tests
(`python -m docs_agent simulate`) are not guarded at all.

## Providers
- No replay provider: the offline numbers come from the scripted fake.
- The CLI child environment drops every inherited name starting with `ANTHROPIC_`, `AWS_`,
  `CLAUDE_CODE_USE_`, `GOOGLE_`, `VERTEX_` or `CLOUD_ML_`, and passes the subscription token
  `CLAUDE_CODE_OAUTH_TOKEN` on (dropping it made the first live start fail to authenticate):
  prefixes, not an allow-list, because which variables the CLI needs was not seen live, and a wrong
  guess would cost starts of the cap.

## Dependencies
- aiogram: the bot framework of the card; its own `BaseSession` is subclassed for the fake session.
- pydantic: already a dependency of aiogram and fastapi; strict models for answers, records and events.
- python-docx: DOCX template generation and filling; no binary template is committed (`build_template`).
- pymupdf: HTML to PDF via `Story` and `DocumentWriter`, text read-back, the SVG of the sample page. Its
  version 2.2 also installs onnxruntime, numpy, networkx and its layout package; they are not used here.
- fastapi, httpx: the webhook, the mock signing service and its client.
- pyyaml: the eval file.
- hypothesis (dev): the round-trip property over generated records.
