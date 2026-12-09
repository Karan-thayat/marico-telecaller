"""Call session state. Persisted as JSON on every change so a draft survives a server restart and can be inspected."""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field

from . import clock


@dataclass
class Session:
    session_id: str
    retailer_id: str
    distributor_id: str
    language: str                       # 'hi' or 'en' (reply language)
    preferred_language: str             # as in Retailer_Master
    channel: str = "text"
    phase: str = "verify"               # lang_permission | verify | permission | discovery | ordering | confirm | closed
    verified: bool = False
    basket: dict[str, int] = field(default_factory=dict)   # sku_id -> quantity (one aggregated line per SKU)
    basket_version: int = 0
    pending: dict | None = None         # the single open clarification, if any
    todo: list[dict] = field(default_factory=list)          # item mentions still to be handled, one at a time
    focus: list[str] = field(default_factory=list)          # catalogue keywords of the product under discussion
    focus_sku: str | None = None
    readback: dict | None = None        # {"version", "hash", "transcript_id"} of the last COMPLETE read-back spoken
    confirmation: dict | None = None    # set only by actions.record_confirmation
    cross_sell_offered: bool = False
    wrapping: bool = False              # retailer said they are done: next step is the read-back
    need_offers: int = 0
    budget_paise: int | None = None
    budget_kind: str | None = None      # 'strict' | 'preference' | 'unclear' (treated as strict until clarified)
    last_reco: dict | None = None       # facts behind the last recommendation, for "why?"
    last_agent_tid: int = 0             # transcript id of the latest agent utterance (turn attribution)
    nlu_last: dict = field(default_factory=dict)            # provider used / fallback reason for the last turn
    parked: dict | None = None          # a recommendation the retailer talked past; asked again once their request is handled
    shelf: dict[str, str] = field(default_factory=dict)     # retailer-stated shelf stock per family: 'low' | 'out' | 'ok'
    retries: int = 0
    complaint_logged: bool = False
    order_id: str | None = None
    outcome: str | None = None
    last_agent_text: str = ""
    turn: int = 0

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("todo", None)
        return d


def new_session_id() -> str:
    return "CALL-" + uuid.uuid4().hex[:12].upper()


def create(conn: sqlite3.Connection, s: Session) -> None:
    conn.execute(
        "INSERT INTO call_sessions(session_id, retailer_id, distributor_id, started_at, language, channel, state_json) VALUES (?,?,?,?,?,?,?)",
        (s.session_id, s.retailer_id, s.distributor_id, clock.iso(clock.get_now(conn)), s.language, s.channel, s.to_json()))


def save(conn: sqlite3.Connection, s: Session) -> None:
    ended = clock.iso(clock.get_now(conn)) if s.phase == "closed" else None
    conn.execute(
        "UPDATE call_sessions SET state_json = ?, language = ?, outcome = ?, ended_at = COALESCE(ended_at, ?) WHERE session_id = ?",
        (s.to_json(), s.language, s.outcome, ended, s.session_id))


def load(conn: sqlite3.Connection, session_id: str) -> Session:
    row = conn.execute("SELECT state_json FROM call_sessions WHERE session_id = ?", (session_id,)).fetchone()
    if row is None:
        raise KeyError(f"unknown session {session_id}")
    return Session(**json.loads(row["state_json"]))


def add_transcript(conn: sqlite3.Connection, session_id: str, speaker: str, text: str, language: str | None = None,
                   meta: dict | None = None) -> int:
    cur = conn.execute("INSERT INTO transcript(session_id, ts, speaker, text, language, meta_json) VALUES (?,?,?,?,?,?)",
                       (session_id, clock.iso(clock.get_now(conn)), speaker, text, language,
                        json.dumps(meta, ensure_ascii=False) if meta else None))
    return int(cur.lastrowid)
