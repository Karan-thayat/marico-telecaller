"""Milestones B and C: voice-agnostic conversation flow and order integrity, checked against persisted state."""
from __future__ import annotations

import json

import pytest

from app import actions, config, orders, session as sessions
from app.dialogue import DialogueManager
from app.nlu import RuleNLU
from tests.helpers import HAPPY, Call, orders_count, rows, stock


# ------------------------------------------------------------------------------------------------------- happy paths
def test_fixture1_happy_path_persists_exactly_one_correct_order(conn):
    call = Call(conn)
    opening = call.replies[0]
    assert "AI" in opening and "Marico" in opening and "Mahalaxmi Agency" in opening          # speaks first, identifies itself
    assert "पैराशूट" not in opening and "सफोला" not in opening                                   # no purchase data before verification
    call.says(*HAPPY)
    assert call.r["phase"] == "confirm" and call.r["readback_valid"]
    assert "3440" in call.r["reply"]                                                            # total read back
    assert orders_count(conn) == 0 and stock(conn, "D007", "P001") == 26                        # nothing yet
    call.say("haan, confirm kar dijiye")
    assert call.r["ended"] and call.r["outcome"] == "order_placed"
    assert orders_count(conn) == 1
    order = rows(conn, "orders")[0]
    assert (order["retailer_id"], order["distributor_id"], order["total_paise"], order["currency"]) == ("R064", "D007", 344000, "INR")
    lines = {l["sku_id"]: l for l in rows(conn, "order_lines")}
    assert (lines["P001"]["quantity"], lines["P001"]["unit_billing_price_paise"], lines["P001"]["line_value_paise"]) == (10, 17600, 176000)
    assert (lines["P006"]["quantity"], lines["P006"]["unit_billing_price_paise"], lines["P006"]["line_value_paise"]) == (10, 16800, 168000)
    assert stock(conn, "D007", "P001") == 16 and stock(conn, "D007", "P006") == 9
    assert "ऑर्डर दर्ज" in call.r["reply"]


def test_fixture2_second_retailer_and_distributor(conn):
    call = Call(conn, "R023", now="2026-11-20T12:30:00")
    call.says("haan boliye", "Parachute 200 ml ke 6 piece aur Saffola Gold 1 litre ke 12 pack de do", "bas")
    if call.r["pending"] == "cross_sell":
        call.say("nahi")
    assert call.r["phase"] == "confirm" and call.basket == {"P002": 6, "P006": 12}
    call.say("haan kar do")
    order = rows(conn, "orders")[0]
    assert (order["retailer_id"], order["distributor_id"], order["total_paise"]) == ("R023", "D003", 252000)
    assert stock(conn, "D003", "P002") == 128 and stock(conn, "D003", "P006") == 155
    assert stock(conn, "D007", "P006") == 19                                                    # other distributors untouched


def test_oms_json_has_required_fields(conn, tmp_path):
    call = Call(conn)
    call.says(*HAPPY, "haan confirm kar dijiye")
    payload = call.r["order"]
    for key in ("order_id", "session_id", "retailer_id", "distributor_id", "confirmation_status", "confirmed_at", "currency", "total_value", "lines", "idempotency_key"):
        assert payload.get(key), key
    assert payload["confirmation_status"] == "confirmed" and payload["total_value"] == "3440.00" and payload["confirmed_at"].endswith("+05:30")
    for line in payload["lines"]:
        assert set(line) >= {"sku_id", "pack_size", "selling_unit", "quantity", "unit_billing_price", "line_value"}
    assert payload["lines"][1]["selling_unit"] == "1-litre pack" and payload["lines"][1]["line_value"] == "1680.00"
    written = json.loads((config.OMS_OUTBOX / f"{payload['order_id']}.json").read_text(encoding="utf-8"))
    assert written == payload


def test_money_is_exact_and_uses_billing_price_not_mrp(conn):
    conn.execute("UPDATE products SET billing_price_paise = 16833 WHERE sku_id = 'P006'")      # ₹168.33, awkward on purpose
    call = Call(conn)
    call.says(*HAPPY, "haan confirm kar dijiye")
    order = rows(conn, "orders")[0]
    assert order["total_paise"] == 10 * 17600 + 10 * 16833 == 344330
    assert call.r["order"]["total_value"] == "3443.30"
    assert order["total_paise"] != 10 * 22000 + 10 * 21000                                      # MRP is never the basis


# ---------------------------------------------------------------------------------------- confirmation is a backend gate
@pytest.mark.parametrize("ack", ["hmm", "ok", "theek hai", "achha", "shayad", "", "haan lekin ek minute", "kya?"])
def test_unclear_acknowledgment_never_creates_an_order(conn, ack):
    call = Call(conn)
    call.says(*HAPPY)
    call.say(ack)
    assert orders_count(conn) == 0 and not call.r["ended"] and stock(conn, "D007", "P001") == 26


def test_refusal_at_confirmation_creates_no_order(conn):
    call = Call(conn)
    call.says(*HAPPY, "nahi")
    assert orders_count(conn) == 0 and call.r["phase"] == "ordering"
    assert call.session.readback is None


def test_disconnect_before_confirmation_creates_no_order(conn):
    call = Call(conn)
    call.says(*HAPPY)
    call.hangup()
    assert call.r["outcome"] == "disconnected" and orders_count(conn) == 0
    assert stock(conn, "D007", "P001") == 26 and stock(conn, "D007", "P006") == 19
    assert conn.execute("SELECT COUNT(*) FROM draft_versions WHERE session_id = ?", (call.sid,)).fetchone()[0] == 2   # draft kept, separate from orders
    # a late "yes" after the call has ended does nothing
    call.say("haan confirm kar dijiye")
    assert orders_count(conn) == 0


def test_no_order_without_readback_even_if_retailer_says_confirm_early(conn):
    call = Call(conn)
    call.says("Haan ji, boliye", "Parachute 500 ml ke 10 piece de do")
    assert call.basket == {"P001": 10}
    call.say("haan confirm kar do")            # no read-back has happened yet
    assert orders_count(conn) == 0
    assert orders.finalize_order(conn, call.session).status == "not_confirmed"


def test_edit_after_readback_invalidates_it_and_needs_fresh_full_readback(conn):
    call = Call(conn)
    call.says(*HAPPY)
    first_hash = call.session.readback["hash"]
    call.say("Parachute 10 nahi 15 kar do")
    assert orders_count(conn) == 0
    assert call.basket == {"P001": 15, "P006": 10}
    assert call.r["phase"] == "confirm" and call.r["readback_valid"]
    assert "15" in call.r["reply"] and "सफोला गोल्ड" in call.r["reply"] and "4320" in call.r["reply"]     # complete new read-back
    assert call.session.readback["hash"] != first_hash
    call.say("haan")
    order = rows(conn, "orders")[0]
    assert order["total_paise"] == 15 * 17600 + 10 * 16800
    assert {l["sku_id"]: l["quantity"] for l in rows(conn, "order_lines")} == {"P001": 15, "P006": 10}


class LyingNLU(RuleNLU):
    """A parser that claims every utterance is a strong yes (stands in for a model emitting confirmed=true)."""
    name = "lying"

    def parse(self, text, now, vocabulary, context=None):
        turn = super().parse(text, now, vocabulary, context)
        if (context or {}).get("pending") == "order_confirm":
            turn.yes, turn.intents = "strong", []
        return turn


def test_model_supplied_confirmation_is_not_sufficient(conn):
    call = Call(conn, nlu=LyingNLU())
    call.says(*HAPPY)
    for text in ("hmm", "ek minute ruko", "thoda aur sochta hoon"):
        call.say(text)
        assert orders_count(conn) == 0, text                 # backend re-reads the stored words and refuses
    log = [json.loads(r["result_json"]) for r in conn.execute("SELECT result_json FROM action_log WHERE action = 'record_confirmation'")]
    assert log and all(entry["accepted"] is False for entry in log)


def test_finalize_rejects_forged_state(conn):
    call = Call(conn)
    call.says(*HAPPY)
    s = call.session
    # forge a confirmation that points at an utterance which is not a clear yes
    not_yes = conn.execute("SELECT id FROM transcript WHERE session_id = ? AND speaker = 'retailer' ORDER BY id LIMIT 1 OFFSET 2", (s.session_id,)).fetchone()[0]
    s.confirmation = {"version": s.basket_version, "hash": s.readback["hash"], "transcript_id": not_yes, "utterance": "x"}
    assert orders.finalize_order(conn, s).status == "not_confirmed"
    # forge one that points at the agent's own read-back
    s.confirmation["transcript_id"] = s.readback["transcript_id"]
    assert orders.finalize_order(conn, s).status == "not_confirmed"
    # a stale confirmation for an older basket version
    s.confirmation = {"version": s.basket_version - 1, "hash": s.readback["hash"], "transcript_id": not_yes, "utterance": "haan"}
    assert orders.finalize_order(conn, s).status == "not_confirmed"
    assert orders_count(conn) == 0 and stock(conn, "D007", "P001") == 26


# -------------------------------------------------------------------------------------------- stock, MOQ, idempotency
def test_aggregate_quantity_per_sku_is_checked_against_mapped_distributor_stock(conn):
    call = Call(conn)
    call.says("Haan ji, boliye", "Parachute 500 ml ke 20 piece de do")
    assert call.basket == {"P001": 20}
    call.say("Parachute 500 ml ke 10 piece aur badha do")                      # 20 + 10 = 30 > 26 in stock at D007
    assert call.r["pending"] == "stock_offer" and call.basket == {"P001": 20}  # not silently accepted or reduced
    assert "26" in call.r["reply"] and "30" in call.r["reply"]
    call.say("haan 26 kar do")
    assert call.basket == {"P001": 26}
    # the same request is fine for a retailer mapped to a distributor with more stock (D005 has 125)
    other = Call(conn, "R047", override=True)
    other.says("haan boliye", "Parachute 500 ml ke 30 piece de do")
    assert other.basket == {"P001": 30}


def test_stock_change_before_commit_blocks_order_and_requires_new_readback(conn):
    call = Call(conn)
    call.says(*HAPPY)
    conn.execute("UPDATE inventory SET available_units = 4 WHERE distributor_id = 'D007' AND sku_id = 'P006'")   # someone else bought stock
    call.say("haan confirm kar dijiye")
    assert orders_count(conn) == 0 and not call.r["ended"]
    assert stock(conn, "D007", "P001") == 26 and stock(conn, "D007", "P006") == 4          # nothing decremented
    assert call.r["pending"] == "stock_offer" and "4" in call.r["reply"]
    assert "P006" not in call.basket                                                         # not silently reduced
    call.say("haan")
    assert call.basket == {"P001": 10, "P006": 4} and call.r["phase"] == "confirm" and call.r["readback_valid"]
    assert "2432" in call.r["reply"]
    call.say("haan confirm kar do")
    assert orders_count(conn) == 1 and rows(conn, "orders")[0]["total_paise"] == 243200
    assert stock(conn, "D007", "P006") == 0
    assert conn.execute("SELECT stock_status FROM inventory WHERE distributor_id='D007' AND sku_id='P006'").fetchone()[0] == "Out of stock"


def test_price_change_before_commit_blocks_order(conn):
    call = Call(conn)
    call.says(*HAPPY)
    conn.execute("UPDATE products SET billing_price_paise = 18000 WHERE sku_id = 'P001'")
    call.say("haan confirm kar dijiye")
    assert orders_count(conn) == 0 and call.r["phase"] == "confirm" and "3480" in call.r["reply"]
    call.say("haan")
    assert rows(conn, "orders")[0]["total_paise"] == 348000


def test_duplicate_confirmation_creates_one_order_and_decrements_once(conn):
    call = Call(conn)
    call.says(*HAPPY, "haan confirm kar dijiye")
    s = call.session
    first = orders.existing_order(conn, s.session_id)
    for _ in range(3):                                                            # retries of the same finalise
        again = orders.finalize_order(conn, s)
        assert again.status == "duplicate" and again.order["order_id"] == first["order_id"]
    call.say("haan confirm kar dijiye")                                           # retailer repeats after the call closed
    assert orders_count(conn) == 1 and stock(conn, "D007", "P001") == 16 and stock(conn, "D007", "P006") == 9
    with pytest.raises(Exception):                                                # the idempotency key is unique in the database
        conn.execute("INSERT INTO orders SELECT 'ORD-X', 'CALL-OTHER', idempotency_key, retailer_id, distributor_id, confirmation_status, confirmed_at, "
                     "currency, total_paise, basket_version, readback_hash, oms_status, payload_json FROM orders")


def test_persistence_failure_rolls_back_and_never_announces_success(conn, monkeypatch):
    def boom():
        raise RuntimeError("disk full (simulated)")
    monkeypatch.setattr(orders, "fault_injector", boom)
    call = Call(conn)
    call.says(*HAPPY, "haan confirm kar dijiye")
    assert orders_count(conn) == 0 and rows(conn, "order_lines") == []
    assert stock(conn, "D007", "P001") == 26 and stock(conn, "D007", "P006") == 19
    assert "दर्ज हो गया" not in call.r["reply"] and "नहीं हो पाया" in call.r["reply"]
    assert call.r["outcome"] == "failed_persistence" and call.r["order"] is None
    handoff = [h for h in rows(conn, "handoffs") if h["kind"] == "system_error"]
    assert len(handoff) == 1 and "P001 x 10" in handoff[0]["summary"]


def test_moq_is_enforced(conn):
    conn.execute("UPDATE products SET moq_units = 6 WHERE sku_id = 'P001'")
    call = Call(conn)
    call.says("Haan ji, boliye", "Parachute 500 ml ke 3 piece de do")
    assert call.basket == {} and call.r["pending"] == "qty" and "6" in call.r["reply"]
    call.say("6 piece")
    assert call.basket == {"P001": 6}


def test_missing_stock_row_is_unverified_and_not_orderable(conn):
    conn.execute("DELETE FROM inventory WHERE distributor_id = 'D007' AND sku_id = 'P001'")
    call = Call(conn)
    call.says("Haan ji, boliye", "Parachute 500 ml ke 5 piece de do")
    assert call.basket == {} and "कन्फर्म नहीं कर पा रही" in call.r["reply"]
    assert [h["kind"] for h in rows(conn, "handoffs")] == ["stock_unverified"]


@pytest.mark.parametrize("qty", [0, -3, 2.5, "10", True])
def test_quantity_must_be_a_positive_whole_number(conn, qty):
    check = actions.validate_quantity(conn, "R064", "P001", qty)
    assert not check.ok and check.problem == "not_positive_integer"


def test_distributor_always_comes_from_retailer_master(conn):
    assert actions.check_stock(conn, "R064", "P002").distributor_id == "D007"
    assert actions.check_stock(conn, "R064", "P002").status == "out_of_stock"
    assert actions.check_stock(conn, "R023", "P002").distributor_id == "D003"
    assert actions.check_stock(conn, "R023", "P002").available_units == 134


def test_history_is_locked_until_verified(conn):
    dm = DialogueManager(conn)
    r = dm.start_call("R064")
    s = sessions.load(conn, r["session_id"])
    with pytest.raises(actions.ActionError):
        actions.purchase_history(conn, s)
    with pytest.raises(actions.ActionError):
        actions.recommendations(conn, s)
