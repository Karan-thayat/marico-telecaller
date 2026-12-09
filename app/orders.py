"""Order finalisation and the mock distributor OMS.

`finalize_order` takes NO "confirmed" argument. It re-derives everything from persisted backend state:
  1. a complete read-back of the current basket version exists;
  2. a confirmation for exactly that version and hash exists and is re-verified against the stored transcript;
  3. prices still match the read-back; stock is rechecked;
  4. stock is decremented and the order is written once, in one transaction, under an idempotency key.
Success is reported only after COMMIT.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from typing import Callable

from . import actions, clock, config, lexicon, trail
from .session import Session

# Test seam: a callable invoked inside the transaction just before COMMIT (used to simulate persistence failure).
fault_injector: Callable[[], None] | None = None


@dataclass
class FinalizeResult:
    status: str        # committed | duplicate | not_confirmed | empty | price_changed | stock_changed | persistence_error
    order: dict | None = None
    problems: list[dict] = field(default_factory=list)
    detail: str = ""


def rupees(paise: int) -> str:
    return f"{paise // 100}.{paise % 100:02d}"


def readback_hash(retailer_id: str, distributor_id: str, basket: actions.BasketView) -> str:
    canonical = json.dumps({"retailer_id": retailer_id, "distributor_id": distributor_id,
                            "lines": [[l.sku_id, l.quantity, l.unit_billing_price_paise] for l in basket.lines],
                            "total_paise": basket.total_paise}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def idempotency_key(s: Session, rb_hash: str) -> str:
    return f"{s.session_id}:v{s.basket_version}:{rb_hash[:16]}"


def _stock_label(units: int) -> str:
    return "Out of stock" if units == 0 else ("Low stock" if units <= 15 else "Available")


def build_payload(conn: sqlite3.Connection, s: Session, order_id: str, key: str, basket: actions.BasketView, confirmed_at: str,
                  reservations: list[dict]) -> dict:
    r = conn.execute("SELECT name, city, state FROM retailers WHERE retailer_id = ?", (s.retailer_id,)).fetchone()
    return {
        "schema_version": "1.0",
        "order_id": order_id,
        "session_id": s.session_id,
        "idempotency_key": key,
        "retailer_id": s.retailer_id,
        "retailer": {"name": r["name"], "city": r["city"], "state": r["state"]},
        "distributor_id": s.distributor_id,
        "confirmation_status": "confirmed",
        "confirmed_at": confirmed_at,
        "confirmation": {"method": "explicit_voice_yes_after_full_readback", "basket_version": s.basket_version,
                         "readback_hash": s.readback["hash"], "retailer_utterance": s.confirmation["utterance"]},
        "currency": config.CURRENCY,
        "total_value": rupees(basket.total_paise),
        "total_value_paise": basket.total_paise,
        "price_basis": "Distributor_Billing_Price_INR",
        "lines": [{"line_no": l.line_no, "sku_id": l.sku_id, "product_name": l.product_name, "pack_size": l.pack_size,
                   "selling_unit": l.selling_unit, "quantity": l.quantity, "unit_billing_price": rupees(l.unit_billing_price_paise),
                   "line_value": rupees(l.line_value_paise)} for l in basket.lines],
        "stock_reservation": reservations,
        "source": {"channel": "ai_telecalling_prototype", "simulated_call": True, "synthetic_data": True},
    }


def existing_order(conn: sqlite3.Connection, session_id: str) -> dict | None:
    row = conn.execute("SELECT payload_json FROM orders WHERE session_id = ?", (session_id,)).fetchone()
    return json.loads(row["payload_json"]) if row else None


def finalize_order(conn: sqlite3.Connection, s: Session) -> FinalizeResult:
    # Idempotent retry: this session already has its order.
    already = existing_order(conn, s.session_id)
    if already is not None:
        return FinalizeResult("duplicate", already, detail="order already persisted for this session")
    if not s.basket:
        return FinalizeResult("empty", detail="basket is empty")

    # Gate 1 and 2: backend state, re-verified against the stored transcript. Nothing here comes from a model.
    rb, cf = s.readback, s.confirmation
    if rb is None or rb.get("version") != s.basket_version:
        return FinalizeResult("not_confirmed", detail="no complete read-back of the current basket version")
    if not rb.get("delivered"):
        return FinalizeResult("not_confirmed", detail="the read-back was not delivered in full")
    if cf is None or cf.get("version") != s.basket_version or cf.get("hash") != rb.get("hash"):
        return FinalizeResult("not_confirmed", detail="no confirmation for the latest read-back")
    said = conn.execute("SELECT speaker, text FROM transcript WHERE id = ? AND session_id = ?", (cf["transcript_id"], s.session_id)).fetchone()
    if said is None or said["speaker"] != "retailer" or cf["transcript_id"] <= rb["transcript_id"] or not lexicon.is_clear_confirmation(said["text"], s.language):
        return FinalizeResult("not_confirmed", detail="stored retailer utterance is not a clear yes after the read-back")

    order_id = f"ORD-{clock.get_now(conn):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
    confirmed_at = clock.iso(clock.get_now(conn))
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        return FinalizeResult("persistence_error", detail=f"could not open transaction: {exc}")
    try:
        basket = actions.price_basket(conn, s)                       # current prices, inside the transaction
        if readback_hash(s.retailer_id, s.distributor_id, basket) != rb["hash"]:
            conn.execute("ROLLBACK")
            return FinalizeResult("price_changed", detail="price or basket differs from what was read back")
        problems, reservations = [], []
        for line in basket.lines:
            row = conn.execute("SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?",
                               (s.distributor_id, line.sku_id)).fetchone()
            available = None if row is None else row["available_units"]
            if available is None or available < line.quantity:
                problems.append({"sku_id": line.sku_id, "requested": line.quantity, "available_units": available})
            else:
                reservations.append({"sku_id": line.sku_id, "stock_before": available, "stock_after": available - line.quantity})
        if problems:
            conn.execute("ROLLBACK")
            return FinalizeResult("stock_changed", problems=problems, detail="stock fell below the confirmed quantity")

        key = idempotency_key(s, rb["hash"])
        payload = build_payload(conn, s, order_id, key, basket, confirmed_at, reservations)
        for res in reservations:
            conn.execute("UPDATE inventory SET available_units = ?, stock_status = ? WHERE distributor_id = ? AND sku_id = ? AND available_units = ?",
                         (res["stock_after"], _stock_label(res["stock_after"]), s.distributor_id, res["sku_id"], res["stock_before"]))
        conn.execute("INSERT INTO orders(order_id, session_id, idempotency_key, retailer_id, distributor_id, confirmation_status, confirmed_at, "
                     "currency, total_paise, basket_version, readback_hash, oms_status, payload_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (order_id, s.session_id, key, s.retailer_id, s.distributor_id, "confirmed", confirmed_at, config.CURRENCY,
                      basket.total_paise, s.basket_version, rb["hash"], "accepted_by_mock_oms", json.dumps(payload, ensure_ascii=False)))
        conn.executemany("INSERT INTO order_lines VALUES (?,?,?,?,?,?,?,?,?)", [
            (order_id, l.line_no, l.sku_id, l.product_name, l.pack_size, l.selling_unit, l.quantity, l.unit_billing_price_paise, l.line_value_paise)
            for l in basket.lines])
        if fault_injector is not None:
            fault_injector()
        conn.execute("COMMIT")
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK")
        already = existing_order(conn, s.session_id)        # lost a race with an identical retry
        if already is not None:
            return FinalizeResult("duplicate", already, detail="concurrent retry; existing order returned")
        return FinalizeResult("persistence_error", detail="integrity error while writing the order")
    except Exception as exc:  # noqa: BLE001 - any failure must roll back and must not be reported as success
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return FinalizeResult("persistence_error", detail=f"{type(exc).__name__}: {exc}")

    s.order_id = order_id
    trail.log(conn, s, "order_saved", f"Order {order_id} saved: {len(basket.lines)} line(s), total {rupees(basket.total_paise)}; stock decremented in the same transaction",
              order_id=order_id, total_paise=basket.total_paise, reservations=reservations)
    _write_outbox(payload)
    return FinalizeResult("committed", payload)


def _write_outbox(payload: dict) -> None:
    """Mock OMS hand-off: one JSON file per order. The database row is the source of truth if this write fails."""
    try:
        config.OMS_OUTBOX.mkdir(parents=True, exist_ok=True)
        (config.OMS_OUTBOX / f"{payload['order_id']}.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
