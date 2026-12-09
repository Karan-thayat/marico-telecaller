"""Test helpers: drive a call through the same DialogueManager the server uses (text adapter)."""
from __future__ import annotations

from app import clock, session as sessions
from app.dialogue import DialogueManager

HAPPY = ["Haan ji, boliye", "Parachute ka stock thoda kam hai", "500 ml ke 10 de dijiye", "bas itna hi",
         "Haan, 10 litre bhej dena", "1 litre wala", "haan"]


class Call:
    def __init__(self, conn, retailer: str = "R064", now: str | None = None, nlu=None, override: bool = False, channel: str = "text"):
        if now:
            clock.set_now(conn, now)
        self.conn, self.nlu = conn, nlu
        self.r = DialogueManager(conn, nlu).start_call(retailer, channel=channel, demo_override=override)
        self.sid = self.r["session_id"]
        self.replies = [self.r["reply"]]

    def say(self, text: str, **meta) -> dict:
        self.r = DialogueManager(self.conn, self.nlu).handle_turn(self.sid, text, meta or None)
        self.replies.append(self.r["reply"])
        return self.r

    def says(self, *texts: str) -> dict:
        for t in texts:
            self.say(t)
        return self.r

    def playback(self, event: str = "completed", utterance_id: int | None = None, plausible: bool = True) -> str:
        """Report what happened to the audio of an agent utterance (default: the latest one)."""
        uid = utterance_id if utterance_id is not None else self.r["last_agent_utterance"]
        self.r = DialogueManager(self.conn, self.nlu).playback_event(self.sid, uid, event, plausible)
        return self.r["playback_status"]

    def heard(self, text: str, **meta) -> dict:
        """A voice turn: audio already transcribed, attributed to the latest agent utterance unless told otherwise."""
        meta.setdefault("source", "voice:test")
        meta.setdefault("in_reply_to", self.r["last_agent_utterance"])
        return self.say(text, **meta)

    def events(self) -> list[str]:
        return [r["kind"] for r in self.conn.execute("SELECT kind FROM events WHERE session_id = ? ORDER BY id", (self.sid,))]

    def hangup(self) -> dict:
        self.r = DialogueManager(self.conn, self.nlu).hangup(self.sid)
        return self.r

    @property
    def basket(self) -> dict[str, int]:
        return {l["sku_id"]: l["quantity"] for l in self.r["basket"]["lines"]}

    @property
    def session(self):
        return sessions.load(self.conn, self.sid)

    @property
    def agent_text(self) -> str:
        return " ".join(self.replies)


def orders_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]


def stock(conn, distributor: str, sku: str) -> int:
    return conn.execute("SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?", (distributor, sku)).fetchone()[0]


def rows(conn, table: str) -> list[dict]:
    return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]
