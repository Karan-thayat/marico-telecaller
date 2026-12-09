"""When may the agent call a retailer?

Order of checks (first failure wins, except that do-not-call can never be overridden):
  1. do-not-call (workbook flag or in-call opt-out)          -> blocked, no override exists
  2. global calling hours in Asia/Kolkata
  3. consented callback: due now -> eligible; agreed for later -> wait
  4. retry limits (per day, minimum gap, rolling 7 days)
  5. cool-down after an order or an explicit decline (one purchase cycle)
  6. preferred calling window
  7. purchase cadence (at least one SKU due)
`demo_override=True` skips the waits in checks 3 to 7 for evaluator convenience. It never skips 1 or 2.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from . import clock, config


@dataclass
class Eligibility:
    retailer_id: str
    eligible: bool
    blocked_by: str | None
    reasons: list[str] = field(default_factory=list)
    due_skus: int = 0
    value_at_stake_paise: int = 0
    callback_due: bool = False
    calling_window: str = ""
    overridden: list[str] = field(default_factory=list)
    overridable: bool = False            # may the evaluator's demo override start this call anyway? Never for do-not-call or hours.
    explanation: str = ""                # plain words for the evaluator: what the rule is and what can be done
    next_allowed_at: str | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def parse_window(window: str) -> tuple[time, time]:
    start, end = window.split("-")
    return _hhmm(start), _hhmm(end)


def is_do_not_call(conn: sqlite3.Connection, retailer_id: str) -> tuple[bool, str]:
    row = conn.execute("SELECT do_not_call FROM preferences WHERE retailer_id = ?", (retailer_id,)).fetchone()
    if row is not None and row["do_not_call"]:
        return True, "Do_Not_Call_Flag = Yes in Retailer_Preferences"
    if conn.execute("SELECT 1 FROM opt_outs WHERE retailer_id = ?", (retailer_id,)).fetchone():
        return True, "retailer opted out during a call"
    return False, ""


def days_since(order_date: str, today: date) -> int:
    return (today - date.fromisoformat(order_date)).days


def due_skus(conn: sqlite3.Connection, retailer_id: str, today: date) -> list[dict]:
    """SKUs whose time since last order has reached the retailer's purchase frequency."""
    pref = conn.execute("SELECT purchase_frequency_days FROM preferences WHERE retailer_id = ?", (retailer_id,)).fetchone()
    if pref is None:
        return []
    freq = pref["purchase_frequency_days"]
    out = []
    for h in conn.execute(
            "SELECT h.*, p.billing_price_paise FROM purchase_history h JOIN products p USING (sku_id) WHERE retailer_id = ?",
            (retailer_id,)):
        d = days_since(h["order_date"], today)
        if d >= config.CADENCE_DUE_RATIO * freq:
            cycle_qty = max(1, round(h["avg_monthly_qty"] * freq / 30))
            out.append({"sku_id": h["sku_id"], "days_since": d, "cycle_qty": cycle_qty,
                        "value_paise": cycle_qty * h["billing_price_paise"]})
    return out


EXPLAIN = {
    "do_not_call": "This retailer is on the do-not-call list or asked not to be called.",
    "outside_global_hours": "Calls are placed only between the global calling hours.",
    "callback_pending": "A callback was agreed for a later time, so the retailer is not called earlier.",
    "retry_limit_day": "The daily limit of call attempts to this retailer has been reached.",
    "retry_limit_week": "The 7-day limit of call attempts to this retailer has been reached.",
    "retry_gap": "This retailer was called a short while ago; a minimum gap between attempts applies.",
    "cooldown": "The last call ended with an order or a refusal, so the next call waits for the retailer's purchase cycle.",
    "outside_window": "The time is outside this retailer's preferred calling window.",
    "not_due": "No product has reached this retailer's purchase cycle yet.",
}
OVERRIDE_NOTE = ("For testing you can tick 'demo override' and start the call: it skips this timing rule for one call, is recorded in the decision trail, "
                 "and never skips do-not-call, opt-out or the global calling hours. You can also move the demo clock forward.")
NO_OVERRIDE_NOTE = "The demo override does not apply to this rule."


def evaluate(conn: sqlite3.Connection, retailer_id: str, now: datetime | None = None, demo_override: bool = False) -> Eligibility:
    now = now or clock.get_now(conn)
    pref = conn.execute("SELECT * FROM preferences WHERE retailer_id = ?", (retailer_id,)).fetchone()
    if pref is None or conn.execute("SELECT 1 FROM retailers WHERE retailer_id = ?", (retailer_id,)).fetchone() is None:
        return Eligibility(retailer_id, False, "unknown_retailer", ["retailer not found in Retailer_Master/Preferences"])
    result = Eligibility(retailer_id, True, None, calling_window=pref["calling_window"])
    due = due_skus(conn, retailer_id, now.date())
    result.due_skus = len(due)
    result.value_at_stake_paise = sum(d["value_paise"] for d in due)

    def block(code: str, reason: str, overridable: bool) -> bool:
        """Returns True when evaluation must stop."""
        if overridable and demo_override:
            result.overridden.append(code)
            result.reasons.append(f"[demo override] {reason}")
            return False
        result.eligible, result.blocked_by, result.overridable = False, code, overridable
        result.reasons.append(reason)
        result.explanation = EXPLAIN.get(code, "") + (" " + OVERRIDE_NOTE if overridable else " " + NO_OVERRIDE_NOTE)
        return True

    # 1. Do-not-call always wins.
    dnc, why = is_do_not_call(conn, retailer_id)
    if dnc:
        block("do_not_call", why, overridable=False)
        return result

    # 2. Global hours.
    if not (_hhmm(config.GLOBAL_CALL_START) <= now.time() < _hhmm(config.GLOBAL_CALL_END)):
        block("outside_global_hours", f"local time {now:%H:%M} is outside {config.GLOBAL_CALL_START}-{config.GLOBAL_CALL_END}", overridable=False)
        return result

    # 3. Consented callbacks (a consented, time-specific callback is not a retry).
    callbacks = conn.execute(
        "SELECT * FROM callbacks WHERE retailer_id = ? AND status = 'scheduled' AND consent = 1 ORDER BY scheduled_at", (retailer_id,)).fetchall()
    for cb in callbacks:
        at = clock.parse_local(cb["scheduled_at"])
        if at <= now <= at + timedelta(minutes=config.CALLBACK_GRACE_MINUTES):
            result.callback_due = True
            result.reasons.append(f"consented callback due (agreed {at:%d %b %H:%M})")
            return result
    future = [clock.parse_local(cb["scheduled_at"]) for cb in callbacks if clock.parse_local(cb["scheduled_at"]) > now]
    if future:
        if block("callback_pending", f"callback agreed for {future[0]:%d %b %H:%M}; do not call earlier", True):
            return result

    # 4. Retry limits.
    attempts = [clock.parse_local(r["attempted_at"]) for r in conn.execute(
        "SELECT attempted_at FROM call_attempts WHERE retailer_id = ? ORDER BY attempted_at", (retailer_id,))]
    today_attempts = [a for a in attempts if a.date() == now.date() and a <= now]
    week_attempts = [a for a in attempts if now - timedelta(days=7) < a <= now]
    if len(today_attempts) >= config.MAX_ATTEMPTS_PER_DAY:
        if block("retry_limit_day", f"{len(today_attempts)} attempts already today (max {config.MAX_ATTEMPTS_PER_DAY})", True):
            return result
    elif len(week_attempts) >= config.MAX_ATTEMPTS_ROLLING_7_DAYS:
        if block("retry_limit_week", f"{len(week_attempts)} attempts in the last 7 days (max {config.MAX_ATTEMPTS_ROLLING_7_DAYS})", True):
            return result
    elif today_attempts and now - today_attempts[-1] < timedelta(hours=config.MIN_GAP_BETWEEN_ATTEMPTS_HOURS):
        if block("retry_gap", f"last attempt at {today_attempts[-1]:%H:%M}; minimum gap is {config.MIN_GAP_BETWEEN_ATTEMPTS_HOURS} h", True):
            allowed = today_attempts[-1] + timedelta(hours=config.MIN_GAP_BETWEEN_ATTEMPTS_HOURS)
            result.next_allowed_at = clock.iso(allowed)
            result.explanation = (f"This retailer was already called at {today_attempts[-1]:%H:%M} (demo clock). To protect retailers from repeated calls, another attempt is "
                                  f"allowed only {config.MIN_GAP_BETWEEN_ATTEMPTS_HOURS} hours later, from {allowed:%H:%M}. " + OVERRIDE_NOTE)
            return result

    # 5. Cool-down after an order or a decline.
    last = conn.execute(
        "SELECT outcome, ended_at FROM call_sessions WHERE retailer_id = ? AND outcome IN ('order_placed', 'declined') "
        "ORDER BY ended_at DESC LIMIT 1", (retailer_id,)).fetchone()
    if last is not None and last["ended_at"]:
        until = clock.parse_local(last["ended_at"]).date() + timedelta(days=pref["purchase_frequency_days"])
        if now.date() < until:
            if block("cooldown", f"last call ended '{last['outcome']}'; next cycle starts {until.isoformat()}", True):
                return result

    # 6. Preferred window.
    start, end = parse_window(pref["calling_window"])
    if not (start <= now.time() < end):
        if block("outside_window", f"local time {now:%H:%M} is outside preferred window {pref['calling_window']}", True):
            return result

    # 7. Cadence.
    if not due:
        if block("not_due", f"no SKU has reached the {pref['purchase_frequency_days']}-day purchase cycle", True):
            return result
    else:
        result.reasons.append(f"{len(due)} SKU(s) due for replenishment; inside window {pref['calling_window']}")
    return result


def call_list(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """All retailers with eligibility, ranked: callbacks first, then replenishment value at stake."""
    now = now or clock.get_now(conn)
    rows = []
    for r in conn.execute("SELECT r.*, p.calling_window, p.purchase_frequency_days FROM retailers r JOIN preferences p USING (retailer_id) ORDER BY retailer_id"):
        e = evaluate(conn, r["retailer_id"], now)
        rows.append({"retailer_id": r["retailer_id"], "name": r["name"], "city": r["city"], "language": r["preferred_language"],
                     "distributor_id": r["distributor_id"], "segment": r["segment"], **{k: v for k, v in e.as_dict().items() if k != "retailer_id"}})
    rows.sort(key=lambda x: (not x["eligible"], not x["callback_due"], -x["value_at_stake_paise"], x["retailer_id"]))
    return rows


def record_attempt(conn: sqlite3.Connection, retailer_id: str, result: str, session_id: str | None, now: datetime | None = None) -> None:
    now = now or clock.get_now(conn)
    conn.execute("INSERT INTO call_attempts(retailer_id, attempted_at, result, session_id) VALUES (?,?,?,?)",
                 (retailer_id, clock.iso(now), result, session_id))
