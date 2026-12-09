"""Evaluator decision trail: timestamped, human-readable events with the basket version they refer to.

Events state source facts and rule outcomes ("stock checked: 26 available", "read-back interrupted"). They never
contain model reasoning, and they are separate from the spoken transcript.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import clock


def log(conn: sqlite3.Connection, session, kind: str, summary: str, **detail) -> None:
    session_id = session if isinstance(session, str) else session.session_id
    version = None if isinstance(session, str) else session.basket_version
    # `ts` is the demo clock (it drives calling rules and may be frozen); `at_utc` is the real time the event happened.
    conn.execute("INSERT INTO events(session_id, ts, kind, basket_version, summary, detail_json, at_utc) VALUES (?,?,?,?,?,?,?)",
                 (session_id, clock.iso(clock.get_now(conn)), kind, version, summary,
                  json.dumps(detail, ensure_ascii=False, default=str) if detail else None,
                  datetime.now(timezone.utc).isoformat(timespec="milliseconds")))


def for_session(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    rows = conn.execute("SELECT id, ts, at_utc, kind, basket_version, summary, detail_json FROM events WHERE session_id = ? ORDER BY id", (session_id,)).fetchall()
    start = datetime.fromisoformat(rows[0]["at_utc"]) if rows and rows[0]["at_utc"] else None
    out = []
    for r in rows:
        elapsed = round((datetime.fromisoformat(r["at_utc"]) - start).total_seconds(), 1) if start and r["at_utc"] else None
        out.append({**dict(r), "elapsed_s": elapsed, "detail": json.loads(r["detail_json"]) if r["detail_json"] else None})
    return out
