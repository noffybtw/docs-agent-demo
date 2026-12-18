"""SQLite store: contracts, webhook events (idempotency by event id) and every state change.

One connection per operation, so the bot (asyncio) and the webhook app (its own thread) can share
one file. A webhook event is applied in one transaction: the event id is inserted first (primary
key), so a second delivery of the same event finds it and changes nothing.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS contracts (
  contract_id TEXT PRIMARY KEY,
  chat_id INTEGER NOT NULL,
  status TEXT NOT NULL,
  fields TEXT NOT NULL,
  envelope_id TEXT UNIQUE,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  envelope_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transitions (
  n INTEGER PRIMARY KEY AUTOINCREMENT,
  contract_id TEXT NOT NULL,
  from_status TEXT,
  to_status TEXT NOT NULL,
  cause TEXT NOT NULL,
  at TEXT NOT NULL
);
"""

DRAFTED, SENT, SIGNED, DECLINED = "drafted", "sent_for_signature", "signed", "declined"
EVENT_TARGET = {"envelope.signed": SIGNED, "envelope.declined": DECLINED}
# drafted -> drafted: a re-draft of a reference that was never sent (store.redraft only)
ALLOWED = {(DRAFTED, DRAFTED), (DRAFTED, SENT), (SENT, SIGNED), (SENT, DECLINED)}


class ContractExists(ValueError):
    pass


@dataclass(frozen=True)
class Contract:
    contract_id: str
    chat_id: int
    status: str
    fields: dict[str, Any]
    envelope_id: str | None


@dataclass(frozen=True)
class Applied:
    # applied | duplicate | event_id_conflict | unknown_envelope | not_allowed | unknown_kind
    result: str
    contract: Contract | None = None


class Store:
    def __init__(self, path: Path, now: Callable[[], str]):
        self.path = Path(path)
        self.now = now
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _contract(row: sqlite3.Row | None) -> Contract | None:
        if row is None:
            return None
        return Contract(
            row["contract_id"],
            row["chat_id"],
            row["status"],
            json.loads(row["fields"]),
            row["envelope_id"],
        )

    def _transition(self, db, contract_id: str, old: str | None, new: str, cause: str) -> None:
        db.execute(
            "INSERT INTO transitions (contract_id, from_status, to_status, cause, at) "
            "VALUES (?, ?, ?, ?, ?)",
            (contract_id, old, new, cause, self.now()),
        )

    def create(self, contract_id: str, chat_id: int, fields: dict[str, Any]) -> Contract:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO contracts VALUES (?, ?, ?, ?, NULL, ?, ?)",
                    (
                        contract_id,
                        chat_id,
                        DRAFTED,
                        json.dumps(fields, sort_keys=True),
                        self.now(),
                        self.now(),
                    ),
                )
            except sqlite3.IntegrityError:
                db.execute("ROLLBACK")
                raise ContractExists(f"contract {contract_id} already exists") from None
            self._transition(db, contract_id, None, DRAFTED, "drafted from chat")
            db.execute("COMMIT")
        return self.get(contract_id)

    def redraft(self, contract_id: str, chat_id: int, fields: dict[str, Any]) -> Contract:
        """New fields for a reference that is still drafted (never sent) and belongs to chat_id;
        ContractExists otherwise."""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status, chat_id FROM contracts WHERE contract_id = ?", (contract_id,)
            ).fetchone()
            if row is None or row["chat_id"] != chat_id or (row["status"], DRAFTED) not in ALLOWED:
                db.execute("ROLLBACK")
                raise ContractExists(f"contract {contract_id} already exists")
            db.execute(
                "UPDATE contracts SET fields = ?, updated_at = ? WHERE contract_id = ?",
                (json.dumps(fields, sort_keys=True), self.now(), contract_id),
            )
            self._transition(db, contract_id, DRAFTED, DRAFTED, "re-drafted from chat")
            db.execute("COMMIT")
        return self.get(contract_id)

    def mark_sent(self, contract_id: str, envelope_id: str) -> Contract:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status FROM contracts WHERE contract_id = ?", (contract_id,)
            ).fetchone()
            if row is None or (row["status"], SENT) not in ALLOWED:
                db.execute("ROLLBACK")
                raise ValueError(f"contract {contract_id} cannot be sent for signature")
            db.execute(
                "UPDATE contracts SET status = ?, envelope_id = ?, updated_at = ? "
                "WHERE contract_id = ?",
                (SENT, envelope_id, self.now(), contract_id),
            )
            self._transition(db, contract_id, row["status"], SENT, f"envelope {envelope_id}")
            db.execute("COMMIT")
        return self.get(contract_id)

    def apply_event(self, event_id: str, envelope_id: str, kind: str) -> Applied:
        """Apply one webhook event once. Nothing changes unless the result is `applied`."""
        target = EVENT_TARGET.get(kind)
        if target is None:
            return Applied("unknown_kind")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            seen = db.execute(
                "SELECT envelope_id, kind FROM events WHERE event_id = ?", (event_id,)
            ).fetchone()
            if seen:
                db.execute("ROLLBACK")
                if (seen["envelope_id"], seen["kind"]) != (envelope_id, kind):
                    return Applied("event_id_conflict")
                return Applied("duplicate", self.by_envelope(envelope_id))
            row = db.execute(
                "SELECT * FROM contracts WHERE envelope_id = ?", (envelope_id,)
            ).fetchone()
            if row is None:
                db.execute("ROLLBACK")
                return Applied("unknown_envelope")
            if (row["status"], target) not in ALLOWED:
                db.execute("ROLLBACK")
                return Applied("not_allowed", self._contract(row))
            db.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?)", (event_id, envelope_id, kind, self.now())
            )
            db.execute(
                "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ?",
                (target, self.now(), row["contract_id"]),
            )
            self._transition(db, row["contract_id"], row["status"], target, f"event {event_id}")
            db.execute("COMMIT")
        return Applied("applied", self.get(row["contract_id"]))

    def get(self, contract_id: str) -> Contract | None:
        with closing(self._connect()) as db:
            return self._contract(
                db.execute(
                    "SELECT * FROM contracts WHERE contract_id = ?", (contract_id,)
                ).fetchone()
            )

    def by_envelope(self, envelope_id: str) -> Contract | None:
        with closing(self._connect()) as db:
            return self._contract(
                db.execute(
                    "SELECT * FROM contracts WHERE envelope_id = ?", (envelope_id,)
                ).fetchone()
            )

    def transitions(self, contract_id: str | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            sql = "SELECT * FROM transitions"
            args: tuple = ()
            if contract_id is not None:
                sql, args = sql + " WHERE contract_id = ?", (contract_id,)
            return [dict(r) for r in db.execute(sql + " ORDER BY n", args)]

    def events(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            return [
                dict(r) for r in db.execute("SELECT * FROM events ORDER BY received_at, event_id")
            ]

    def dump(self) -> str:
        """Every row of every table as text (tests scan it for things that must never be stored)."""
        with closing(self._connect()) as db:
            return "\n".join(db.iterdump())
