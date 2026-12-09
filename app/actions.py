"""Typed, validated backend actions. These are the ONLY way the conversation can read facts or change state.

Design rules enforced here, not in prompts:
  * the distributor is always derived from Retailer_Master;
  * purchase history is released only for a verified session;
  * missing stock means 'unverified', never available;
  * every basket change bumps the draft version and invalidates any earlier read-back and confirmation;
  * a confirmation is accepted only when the retailer's persisted words are a clear yes spoken after the complete
    read-back of the current basket version.
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from . import catalog, clock, eligibility, lexicon, recommend, trail
from .session import Session


class ActionError(Exception):
    """A rule refused the action. The message is safe to log; the dialogue decides what to say."""


class StockInfo(BaseModel):
    sku_id: str
    distributor_id: str
    status: Literal["available", "low", "out_of_stock", "unverified"]
    available_units: int | None


class QuantityCheck(BaseModel):
    ok: bool
    sku_id: str
    requested: int
    problem: Literal["not_positive_integer", "below_moq", "out_of_stock", "exceeds_stock", "stock_unverified"] | None = None
    available_units: int | None = None
    moq_units: int = 1


class PricedLine(BaseModel):
    line_no: int
    sku_id: str
    product_name: str
    pack_size: str
    selling_unit: str
    quantity: int = Field(gt=0)
    unit_billing_price_paise: int = Field(gt=0)
    line_value_paise: int = Field(gt=0)


class BasketView(BaseModel):
    version: int
    lines: list[PricedLine]
    total_paise: int


def _log(conn: sqlite3.Connection, session_id: str | None, action: str, args: dict, result: object) -> None:
    payload = result.model_dump() if isinstance(result, BaseModel) else result
    conn.execute("INSERT INTO action_log(session_id, ts, action, args_json, result_json) VALUES (?,?,?,?,?)",
                 (session_id, clock.iso(clock.get_now(conn)), action, json.dumps(args, ensure_ascii=False, default=str),
                  json.dumps(payload, ensure_ascii=False, default=str)))


def distributor_for(conn: sqlite3.Connection, retailer_id: str) -> str:
    row = conn.execute("SELECT distributor_id FROM retailers WHERE retailer_id = ?", (retailer_id,)).fetchone()
    if row is None:
        raise ActionError(f"unknown retailer {retailer_id}")
    return row["distributor_id"]


# --- Read actions ----------------------------------------------------------------------------------------------------
def check_stock(conn: sqlite3.Connection, retailer_id: str, sku_id: str) -> StockInfo:
    dist = distributor_for(conn, retailer_id)
    row = conn.execute("SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?", (dist, sku_id)).fetchone()
    if row is None:
        info = StockInfo(sku_id=sku_id, distributor_id=dist, status="unverified", available_units=None)
    else:
        units = row["available_units"]
        status = "out_of_stock" if units == 0 else ("low" if units <= 15 else "available")
        info = StockInfo(sku_id=sku_id, distributor_id=dist, status=status, available_units=units)
    _log(conn, None, "check_stock", {"retailer_id": retailer_id, "sku_id": sku_id}, info)
    return info


def validate_quantity(conn: sqlite3.Connection, retailer_id: str, sku_id: str, quantity: object) -> QuantityCheck:
    """Positive whole number, at least MOQ, and not more than the mapped distributor's stock."""
    product = catalog.load_products(conn).get(sku_id)
    if product is None:
        raise ActionError(f"unknown SKU {sku_id}")
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
        return QuantityCheck(ok=False, sku_id=sku_id, requested=0, problem="not_positive_integer", moq_units=product.moq_units)
    stock = check_stock(conn, retailer_id, sku_id)
    base = dict(sku_id=sku_id, requested=quantity, available_units=stock.available_units, moq_units=product.moq_units)
    if stock.status == "unverified":
        return QuantityCheck(ok=False, problem="stock_unverified", **base)
    if stock.available_units == 0:
        return QuantityCheck(ok=False, problem="out_of_stock", **base)
    if quantity < product.moq_units:
        return QuantityCheck(ok=False, problem="below_moq", **base)
    if quantity > stock.available_units:
        return QuantityCheck(ok=False, problem="exceeds_stock", **base)
    return QuantityCheck(ok=True, **base)


def purchase_history(conn: sqlite3.Connection, s: Session) -> list[recommend.HistoryItem]:
    if not s.verified:
        raise ActionError("purchase history may not be read before the retailer is verified")
    return recommend.history(conn, s.retailer_id, clock.get_now(conn).date())


def recommendations(conn: sqlite3.Connection, s: Session, need_keywords: set[str] | None = None) -> list[recommend.Recommendation]:
    if not s.verified:
        raise ActionError("recommendations may not be produced before the retailer is verified")
    left = None if s.budget_paise is None else max(0, s.budget_paise - price_basket(conn, s).total_paise)
    recs = recommend.rank(conn, s.retailer_id, clock.get_now(conn).date(), need_keywords, set(s.basket), s.shelf, left)
    _log(conn, s.session_id, "recommendations", {"need": sorted(need_keywords or [])}, [r.__dict__ for r in recs[:5]])
    return recs


def cross_sell(conn: sqlite3.Connection, s: Session) -> recommend.Recommendation | None:
    if not s.verified or s.cross_sell_offered:
        return None
    rec = recommend.pick_cross_sell(conn, s.retailer_id, clock.get_now(conn).date(), s.basket)
    _log(conn, s.session_id, "cross_sell", {}, rec.__dict__ if rec else None)
    return rec


# --- Basket (versioned draft) ----------------------------------------------------------------------------------------
def price_basket(conn: sqlite3.Connection, s: Session) -> BasketView:
    products = catalog.load_products(conn)
    lines, total = [], 0
    for n, (sku, qty) in enumerate(s.basket.items(), start=1):
        p = products[sku]
        value = qty * p.billing_price_paise          # exact integer paise; MRP is never used for value
        lines.append(PricedLine(line_no=n, sku_id=sku, product_name=p.product_name, pack_size=p.pack_size, selling_unit=p.selling_unit,
                                quantity=qty, unit_billing_price_paise=p.billing_price_paise, line_value_paise=value))
        total += value
    return BasketView(version=s.basket_version, lines=lines, total_paise=total)


def _bump(conn: sqlite3.Connection, s: Session, reason: str) -> None:
    s.basket_version += 1
    s.readback = None           # any edit invalidates the read-back ...
    s.confirmation = None       # ... and any confirmation given for it
    conn.execute("INSERT INTO draft_versions(session_id, version, lines_json, reason, created_at) VALUES (?,?,?,?,?)",
                 (s.session_id, s.basket_version, json.dumps(s.basket), reason, clock.iso(clock.get_now(conn))))


def basket_set(conn: sqlite3.Connection, s: Session, sku_id: str, quantity: int, reason: str = "set") -> QuantityCheck:
    """Set the TOTAL quantity for a SKU (one aggregated line per SKU). Nothing changes if validation fails."""
    if s.phase == "closed":
        raise ActionError("call is closed")
    check = validate_quantity(conn, s.retailer_id, sku_id, quantity)
    previous = s.basket.get(sku_id)
    trail.log(conn, s, "stock_checked", f"Stock checked for {sku_id} at {s.distributor_id}: {check.available_units if check.available_units is not None else 'no record'} available, {quantity} requested"
              + ("" if check.ok else f" -> refused ({check.problem})"), sku_id=sku_id, requested=quantity, available=check.available_units, moq=check.moq_units, ok=check.ok)
    if check.ok:
        s.basket[sku_id] = quantity
        _bump(conn, s, f"{reason} {sku_id}={quantity}")
        trail.log(conn, s, "quantity_corrected" if previous is not None else "item_added",
                  f"{sku_id}: {previous} -> {quantity}" if previous is not None else f"{sku_id} x {quantity} added to draft", sku_id=sku_id, quantity=quantity, previous=previous)
    _log(conn, s.session_id, "basket_set", {"sku_id": sku_id, "quantity": quantity, "reason": reason}, check)
    return check


def basket_remove(conn: sqlite3.Connection, s: Session, sku_id: str) -> bool:
    if sku_id not in s.basket:
        return False
    del s.basket[sku_id]
    _bump(conn, s, f"remove {sku_id}")
    trail.log(conn, s, "item_removed", f"{sku_id} removed from draft", sku_id=sku_id)
    _log(conn, s.session_id, "basket_remove", {"sku_id": sku_id}, True)
    return True


def invalidate_readback(conn: sqlite3.Connection, s: Session, why: str) -> None:
    if s.readback is not None:
        trail.log(conn, s, "readback_invalidated", f"Earlier read-back can no longer be confirmed: {why}")
    s.readback, s.confirmation = None, None
    _log(conn, s.session_id, "invalidate_readback", {"why": why}, True)


def mark_readback(conn: sqlite3.Connection, s: Session, transcript_id: int, readback_hash: str) -> None:
    """Called when the complete current basket and total have been GENERATED as one agent utterance.

    Generation is not delivery. On the text channel the utterance is displayed at once, so it counts as delivered.
    On a voice channel it becomes confirmable only when `record_playback` reports that this exact utterance finished
    playing while the basket version was still the same.
    """
    on_text = s.channel == "text"
    s.readback = {"version": s.basket_version, "hash": readback_hash, "transcript_id": transcript_id,
                  "delivered": on_text, "delivery": "displayed" if on_text else "pending", "issued_at": time.time()}
    s.confirmation = None
    trail.log(conn, s, "readback_issued", f"Complete read-back generated (utterance {transcript_id})", utterance_id=transcript_id, channel=s.channel)
    if on_text:
        trail.log(conn, s, "awaiting_confirmation", "Read-back displayed on the text channel; awaiting an explicit yes")
    _log(conn, s.session_id, "mark_readback", s.readback, True)


def record_playback(conn: sqlite3.Connection, s: Session, utterance_id: int, event: str, plausible: bool = True,
                    played_ms: int | None = None, duration_ms: int | None = None) -> str:
    """Record what happened to an agent utterance's audio. Returns a status word.

    Only the current read-back matters for ordering. A playback event can at most make that read-back confirmable;
    it can never confirm or create an order. Events for any other utterance, an older basket version or an older
    read-back are ignored as stale.
    """
    rb = s.readback
    detail = {"utterance_id": utterance_id, "event": event, "played_ms": played_ms, "duration_ms": duration_ms}
    if rb is None or utterance_id != rb["transcript_id"] or rb["version"] != s.basket_version:
        status = "noted" if rb is None or utterance_id > rb["transcript_id"] else "ignored_stale"
        if status == "ignored_stale":
            trail.log(conn, s, "stale_playback_ignored", f"Playback event '{event}' for utterance {utterance_id} ignored: not the current read-back", **detail)
        _log(conn, s.session_id, "record_playback", detail, status)
        return status
    if event == "completed":
        if rb.get("delivery") in ("interrupted", "failed"):
            status = "ignored_stale"                     # a late "completed" cannot undo an interruption
            trail.log(conn, s, "stale_playback_ignored", "Late 'completed' ignored: this read-back was already interrupted or failed", **detail)
        elif not plausible:
            status = "rejected_too_early"
            trail.log(conn, s, "playback_rejected", "Playback 'completed' arrived sooner than the audio could have played; read-back not confirmable", **detail)
        else:
            rb["delivered"], rb["delivery"] = True, "completed"
            status = "delivered"
            trail.log(conn, s, "readback_delivered", f"Read-back audio played to the end (utterance {utterance_id})", **detail)
            trail.log(conn, s, "awaiting_confirmation", "Awaiting an explicit yes to the delivered read-back")
    elif event in ("interrupted", "failed"):
        rb["delivered"], rb["delivery"] = False, event
        s.confirmation = None
        status = event
        trail.log(conn, s, "readback_interrupted" if event == "interrupted" else "readback_playback_failed",
                  "Read-back was not heard in full; it cannot be confirmed and will be repeated", **detail)
    else:
        status = "noted"
    _log(conn, s.session_id, "record_playback", detail, status)
    return status


def record_confirmation(conn: sqlite3.Connection, s: Session, transcript_id: int) -> bool:
    """Accept a confirmation only from the retailer's own persisted words, after the latest full read-back."""
    ok, why = False, ""
    row = conn.execute("SELECT speaker, text FROM transcript WHERE id = ? AND session_id = ?", (transcript_id, s.session_id)).fetchone()
    if s.readback is None or s.readback["version"] != s.basket_version:
        why = "no read-back of the current basket version"
    elif not s.readback.get("delivered"):
        why = f"read-back not delivered in full (playback {s.readback.get('delivery')})"
    elif row is None or row["speaker"] != "retailer":
        why = "confirmation must be a retailer utterance"
    elif transcript_id <= s.readback["transcript_id"]:
        why = "utterance precedes the read-back"
    elif not lexicon.is_clear_confirmation(row["text"], s.language):
        why = "utterance is not a clear, unhedged yes"
    else:
        ok = True
        s.confirmation = {"version": s.basket_version, "hash": s.readback["hash"], "transcript_id": transcript_id, "utterance": row["text"]}
    _log(conn, s.session_id, "record_confirmation", {"transcript_id": transcript_id}, {"accepted": ok, "why": why})
    if not ok:
        trail.log(conn, s, "confirmation_rejected", f"Confirmation not accepted: {why}", transcript_id=transcript_id)
    else:
        trail.log(conn, s, "confirmation_accepted", f"Explicit yes accepted for the delivered read-back of draft version {s.basket_version}: {row['text']!r}",
                  transcript_id=transcript_id, readback_utterance=s.readback["transcript_id"])
    return ok


# --- Budget (all arithmetic in the backend) ---------------------------------------------------------------------------
class BudgetCheck(BaseModel):
    has_budget: bool
    within: bool = True
    budget_paise: int | None = None
    total_after_paise: int = 0
    over_by_paise: int = 0
    fit_quantity: int = 0           # largest quantity of this SKU that keeps the draft inside the budget and stock


def check_budget(conn: sqlite3.Connection, s: Session, sku_id: str, quantity: int) -> BudgetCheck:
    """Would setting this SKU to `quantity` keep the draft total inside the retailer's stated budget?"""
    products = catalog.load_products(conn)
    price = products[sku_id].billing_price_paise
    others = sum(q * products[k].billing_price_paise for k, q in s.basket.items() if k != sku_id)
    total_after = others + quantity * price
    if s.budget_paise is None:
        return BudgetCheck(has_budget=False, total_after_paise=total_after)
    stock = check_stock(conn, s.retailer_id, sku_id).available_units or 0
    fit = max(0, min((s.budget_paise - others) // price, stock, quantity))
    if fit < products[sku_id].moq_units:
        fit = 0
    return BudgetCheck(has_budget=True, within=total_after <= s.budget_paise, budget_paise=s.budget_paise, total_after_paise=total_after,
                       over_by_paise=max(0, total_after - s.budget_paise), fit_quantity=int(fit))


def budget_state(conn: sqlite3.Connection, s: Session) -> dict | None:
    if s.budget_paise is None:
        return None
    total = price_basket(conn, s).total_paise
    return {"amount_paise": s.budget_paise, "kind": s.budget_kind, "total_paise": total, "remaining_paise": s.budget_paise - total}


# --- Service tasks (separate from orders) ----------------------------------------------------------------------------
def create_callback(conn: sqlite3.Connection, s: Session, requested_text: str, scheduled_at: datetime, consent: bool) -> int:
    if not consent:
        raise ActionError("a callback needs the retailer's consent")
    dnc, why = eligibility.is_do_not_call(conn, s.retailer_id)
    if dnc:
        raise ActionError(f"callbacks are blocked: {why}")
    cur = conn.execute("INSERT INTO callbacks(session_id, retailer_id, requested_text, scheduled_at, consent, status, created_at) VALUES (?,?,?,?,1,'scheduled',?)",
                       (s.session_id, s.retailer_id, requested_text, clock.iso(scheduled_at), clock.iso(clock.get_now(conn))))
    trail.log(conn, s, "callback_scheduled", f"Consented callback recorded for {scheduled_at:%d %b %H:%M}", scheduled_at=clock.iso(scheduled_at), retailer_words=requested_text)
    _log(conn, s.session_id, "create_callback", {"requested_text": requested_text, "scheduled_at": clock.iso(scheduled_at)}, {"id": cur.lastrowid})
    return int(cur.lastrowid)


def handoff_details(conn: sqlite3.Connection, s: Session, kind: str, summary: str, callback_preference: str | None = None) -> dict:
    """Factual hand-off record. A draft is always labelled as an unconfirmed draft, never as an order."""
    basket = price_basket(conn, s)
    cb = conn.execute("SELECT scheduled_at FROM callbacks WHERE session_id = ? AND status = 'scheduled' ORDER BY id DESC LIMIT 1", (s.session_id,)).fetchone()
    if s.order_id:
        confirmation = f"order {s.order_id} confirmed and saved"
    elif not s.basket:
        confirmation = "no draft and no order"
    elif s.readback and s.readback.get("version") == s.basket_version and s.readback.get("delivered"):
        confirmation = "draft read back in full; retailer has NOT confirmed; no order saved"
    else:
        confirmation = "draft not read back; retailer has NOT confirmed; no order saved"
    return {
        "reason": kind, "summary": summary, "retailer_id": s.retailer_id, "distributor_id": s.distributor_id,
        "conversation_language": s.language, "preferred_language": s.preferred_language, "retailer_verified": s.verified,
        "callback_preference": callback_preference or (cb["scheduled_at"] if cb else "not stated"),
        "unresolved_question": (s.pending or {}).get("type"),
        "draft": None if not s.basket else {"label": "UNCONFIRMED DRAFT - not an order", "version": basket.version, "total_paise": basket.total_paise,
                                            "lines": [{"sku_id": l.sku_id, "product": f"{l.product_name} {l.pack_size}", "quantity": l.quantity, "value_paise": l.line_value_paise} for l in basket.lines]},
        "confirmation_status": confirmation,
        "assignment": "open - recorded for follow-up; not yet picked up by a person",
    }


def create_handoff(conn: sqlite3.Connection, s: Session, kind: str, summary: str, priority: str = "normal", callback_preference: str | None = None) -> int:
    details = handoff_details(conn, s, kind, summary, callback_preference)
    cur = conn.execute("INSERT INTO handoffs(session_id, retailer_id, kind, summary, priority, status, created_at, details_json) VALUES (?,?,?,?,?,'open',?,?)",
                       (s.session_id, s.retailer_id, kind, summary, priority, clock.iso(clock.get_now(conn)), json.dumps(details, ensure_ascii=False)))
    trail.log(conn, s, "human_followup_recorded", f"Human follow-up recorded ({kind}, {priority} priority); not yet picked up", handoff_kind=kind, confirmation_status=details["confirmation_status"])
    _log(conn, s.session_id, "create_handoff", {"kind": kind, "priority": priority}, {"id": cur.lastrowid})
    return int(cur.lastrowid)


def record_opt_out(conn: sqlite3.Connection, s: Session, source_text: str) -> None:
    """Block all future calls and cancel every scheduled callback for this retailer."""
    conn.execute("INSERT OR REPLACE INTO opt_outs(retailer_id, session_id, source_text, created_at) VALUES (?,?,?,?)",
                 (s.retailer_id, s.session_id, source_text, clock.iso(clock.get_now(conn))))
    conn.execute("UPDATE callbacks SET status = 'cancelled_opt_out' WHERE retailer_id = ? AND status = 'scheduled'", (s.retailer_id,))
    trail.log(conn, s, "opt_out_recorded", "Retailer asked not to be called again; future calls and callbacks are blocked", retailer_words=source_text)
    _log(conn, s.session_id, "record_opt_out", {"source_text": source_text}, True)


def record_demand_signal(conn: sqlite3.Connection, s: Session, kind: str, detail: str, sku_id: str | None = None,
                         requested_qty: int | None = None, available_units: int | None = None, outcome: str | None = None) -> int:
    """Market and unmet-demand signals, kept apart from orders.

    For a SKU, repeated mentions or corrections within the same call update ONE row (latest quantity, mention count)
    so the same request is never counted twice.
    """
    now = clock.iso(clock.get_now(conn))
    price = None
    if sku_id:
        row = conn.execute("SELECT billing_price_paise FROM products WHERE sku_id = ?", (sku_id,)).fetchone()
        price = row["billing_price_paise"] if row else None
        existing = conn.execute("SELECT id, requested_qty FROM demand_signals WHERE session_id = ? AND sku_id = ? AND kind LIKE 'unmet_demand%'", (s.session_id, sku_id)).fetchone()
        if existing is not None and kind.startswith("unmet_demand"):
            conn.execute("UPDATE demand_signals SET kind = ?, detail = ?, requested_qty = COALESCE(?, requested_qty), available_units = COALESCE(?, available_units), "
                         "outcome = COALESCE(?, outcome), mentions = mentions + 1, updated_at = ? WHERE id = ?",
                         (kind, detail, requested_qty, available_units, outcome, now, existing["id"]))
            _log(conn, s.session_id, "record_demand_signal", {"kind": kind, "sku_id": sku_id, "updated": True}, {"id": existing["id"]})
            return int(existing["id"])
    cur = conn.execute("INSERT INTO demand_signals(session_id, retailer_id, kind, sku_id, detail, created_at, distributor_id, requested_qty, available_units, unit_price_paise, outcome, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (s.session_id, s.retailer_id, kind, sku_id, detail, now, s.distributor_id, requested_qty, available_units, price, outcome, now))
    trail.log(conn, s, "unmet_demand_recorded" if kind.startswith("unmet_demand") else "market_signal_recorded", detail, signal_kind=kind, sku_id=sku_id)
    _log(conn, s.session_id, "record_demand_signal", {"kind": kind, "sku_id": sku_id}, {"id": cur.lastrowid})
    return int(cur.lastrowid)


def set_demand_outcome(conn: sqlite3.Connection, s: Session, sku_id: str, outcome: str) -> None:
    conn.execute("UPDATE demand_signals SET outcome = ?, updated_at = ? WHERE session_id = ? AND sku_id = ? AND kind LIKE 'unmet_demand%'",
                 (outcome, clock.iso(clock.get_now(conn)), s.session_id, sku_id))


def unmet_demand_summary(conn: sqlite3.Connection) -> list[dict]:
    """One row per (call, SKU) the distributor could not fully supply. Never mixed with confirmed orders."""
    out = []
    for r in conn.execute("SELECT d.*, p.product_name, p.pack_size FROM demand_signals d JOIN products p USING (sku_id) WHERE d.kind LIKE 'unmet_demand%' ORDER BY d.id DESC"):
        row = {k: r[k] for k in ("id", "session_id", "retailer_id", "distributor_id", "sku_id", "product_name", "pack_size", "kind", "requested_qty",
                                 "available_units", "outcome", "mentions", "created_at", "updated_at")}
        short = None
        if r["requested_qty"] is not None and r["available_units"] is not None:
            short = max(0, r["requested_qty"] - r["available_units"])
        row["unsupplied_units"] = short
        row["estimated_value_at_billing_price_paise"] = short * r["unit_price_paise"] if short is not None and r["unit_price_paise"] else None
        row["estimate_note"] = ("estimate = unsupplied units x billing price; not lost revenue" if row["estimated_value_at_billing_price_paise"] is not None
                                else "no estimate: requested quantity not stated")
        out.append(row)
    return out
