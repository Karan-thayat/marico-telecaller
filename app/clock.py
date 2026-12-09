"""Configurable demo clock in Asia/Kolkata. All 'now' reads go through here so calling rules are testable."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config

IST = ZoneInfo(config.TIMEZONE)


def parse_local(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


def get_now(conn: sqlite3.Connection) -> datetime:
    row = conn.execute("SELECT value FROM settings WHERE key = 'demo_now'").fetchone()
    if row is None or row["value"] == "real":
        return datetime.now(IST).replace(microsecond=0)
    return parse_local(row["value"])


def set_now(conn: sqlite3.Connection, value: str) -> datetime:
    """`value` is an ISO local time (Asia/Kolkata) or the word 'real' to follow the wall clock."""
    if value != "real":
        value = parse_local(value).replace(tzinfo=None).isoformat(timespec="seconds")
    conn.execute("INSERT INTO settings(key, value) VALUES('demo_now', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (value,))
    return get_now(conn)


def iso(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat(timespec="seconds")
