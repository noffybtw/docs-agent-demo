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
"deposit" or preceded, in the same sentence, by "deposit" or "security" as the nearest role word.

## Rounds
A round is one question from the bot. After two questions the next message that still leaves something open
ends the chat with one message saying what is open and that nothing was drafted; the next message starts a
new request. The draft lives in the aiogram FSM data (memory storage), not in the database, until it is
complete.

## Round trip and ligatures
The round-trip check reads both files back (python-docx paragraphs and table cells, PyMuPDF `get_text`) and
looks for `label value` of every field after whitespace normalisation. On the first offline run it blocked
three agreements: the PDF layout writes typographic ligatures, so "floodlight" and "scaffold" came back with
one ligature character. The check now applies Unicode NFKC to both sides (ligatures become letters); nothing
else is normalised. A failed check leaves the contract drafted and sends nothing.

## Webhook
The signature is HMAC-SHA256 over `<timestamp>.<raw body>`, header `X-Esign-Signature: v1=<hex>`, timestamp
in `X-Esign-Timestamp`; the tolerance is five minutes either way. The receiver reads the secret from
`DOCS_AGENT_WEBHOOK_SECRET` at request time, so tests set and remove it per test. Order: secret configured,
signature headers present, timestamp in the window, signature (constant-time compare), body shape, envelope
belongs to the named contract, then the store applies the event in one transaction keyed by the event id.
Answers: applied or duplicate `200`, forged or stale `401`, a state change that is not allowed `409` (a
second outcome for a finished envelope), a bad body `422`, no secret `500`. The duplicate answer is `200`
so a provider stops redelivering.

## In-process HTTP
Both FastAPI apps run in-process through FastAPI's TestClient (an httpx client with an ASGI transport). That
keeps tests and `simulate` free of ports and sockets. uvicorn is not a dependency: nothing here serves on a
port; a deployment would serve both apps with an ASGI server.

## Test environment
`--allow-unix-socket` next to `--disable-socket` in pytest addopts: asyncio event loops (aiogram, and
anyio's portal behind the TestClient) create a local socket pair for their wake-up pipe; pytest-socket blocks
that unless Unix sockets are allowed. Network sockets stay blocked.

## Dependencies
- aiogram: the bot framework of the card; its own `BaseSession` is subclassed for the fake session.
- pydantic: already a dependency of aiogram and fastapi; strict models for answers, records and events.
- python-docx: DOCX template generation and filling; no binary template is committed (`build_template`).
- pymupdf: HTML to PDF via `Story` and `DocumentWriter`, text read-back, the SVG of the sample page. Its
  version 2.2 also installs onnxruntime, numpy, networkx and its layout package; they are not used here.
- fastapi, httpx: the webhook, the mock signing service and its client.
- pyyaml: the eval file.
- hypothesis (dev): the round-trip property over generated records.
