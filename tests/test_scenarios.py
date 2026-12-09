"""All 19 workbook scenarios (CS01-CS19) and the six surprise scenario types from the brief, as executable tests.

Each test name starts with its scenario ID. `test_every_workbook_scenario_has_a_test` fails if a scenario is unmapped.
Assertions are on persisted state (orders, stock, callbacks, handoffs, opt-outs), not only on what the agent said.
"""
from __future__ import annotations

import re
import sys

import pytest

from app import actions, clock, eligibility
from app.dialogue import CallBlocked, DialogueManager
from tests.helpers import HAPPY, Call, orders_count, rows, stock

OPEN = "Haan ji, boliye"
PRODUCT_WORDS = ("पैराशूट", "सफोला", "लिवॉन", "सेट वेट", "निहार", "Parachute", "Saffola", "Livon", "Set Wet", "Nihar", "पिछली बार", "last time")


def kinds(conn, table="handoffs"):
    return [r["kind"] for r in rows(conn, table)]


# ----------------------------------------------------------------------------------------------------------- CS01-CS19
def test_CS01_interested_retailer_orders_parachute_500ml(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ka stock kam hai, order karna hai")
    assert call.r["pending"] == "suggest_qty" and "9 पीस" in call.r["reply"]          # personalised: last order quantity
    call.says("12 piece de do", "bas", "nahi")                                         # declines the cross-sell
    assert call.r["phase"] == "confirm" and "2112" in call.r["reply"]
    call.say("haan confirm kar do")
    assert rows(conn, "order_lines") == [{"order_id": call.r["order"]["order_id"], "line_no": 1, "sku_id": "P001", "product_name": "Parachute Coconut Oil",
                                          "pack_size": "500 ml", "selling_unit": "piece", "quantity": 12, "unit_billing_price_paise": 17600, "line_value_paise": 211200}]
    assert stock(conn, "D007", "P001") == 14


def test_CS02_busy_retailer_callback_after_5pm(conn):
    call = Call(conn)
    call.say("Abhi busy hoon, 5 baje ke baad call karna")
    assert call.r["ended"] and call.r["outcome"] == "callback_scheduled" and orders_count(conn) == 0
    cb = rows(conn, "callbacks")
    assert len(cb) == 1 and cb[0]["scheduled_at"] == "2026-11-20T17:00:00+05:30" and cb[0]["consent"] == 1 and cb[0]["status"] == "scheduled"
    assert not any(w in call.agent_text for w in PRODUCT_WORDS)                        # no order push, nothing disclosed
    assert eligibility.evaluate(conn, "R064").blocked_by == "callback_pending"         # not called again before the agreed time
    clock.set_now(conn, "2026-11-20T17:05:00")
    e = eligibility.evaluate(conn, "R064")
    assert e.eligible and e.callback_due                                               # consented callback beats the 10-12 window


def test_CS03_out_of_stock_sku_is_not_added_and_one_alternative_offered(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 200 ml ke 10 piece de do")                              # D007 has 0 of P002
    assert call.basket == {} and "स्टॉक में नहीं" in call.r["reply"]
    assert call.r["pending"] == "alt_offer"                                            # a single relevant in-stock alternative
    assert kinds(conn, "demand_signals") == ["unmet_demand_out_of_stock"]
    call.say("nahi rehne do")                                                          # no pressure
    assert call.basket == {} and call.r["pending"] != "alt_offer"
    call.says("Parachute 500 ml ke 5 piece", "bas", "nahi", "haan confirm kar do")
    assert [l["sku_id"] for l in rows(conn, "order_lines")] == ["P001"]                # unavailable SKU never reaches the order
    assert stock(conn, "D007", "P002") == 0


def test_CS04_quantity_changed_from_10_to_15_before_confirmation(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece de do")
    assert call.basket == {"P001": 10}
    call.say("10 nahi, 15 kar do")
    assert call.basket == {"P001": 15}
    call.says("bas", "nahi")
    assert "15 पीस" in call.r["reply"] and "10 पीस" not in call.r["reply"]            # only the latest quantity is read back
    call.say("haan")
    assert rows(conn, "order_lines")[0]["quantity"] == 15 and rows(conn, "orders")[0]["total_paise"] == 15 * 17600


def test_CS05_language_switch_hindi_to_english_keeps_context(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece de do")
    assert call.r["language"] == "hi"
    call.say("Actually, can you speak in English please?")
    assert call.r["language"] == "en" and "English" in call.r["reply"] and call.basket == {"P001": 10}
    assert call.r["reply"].endswith("Anything else?")                                  # the open question is re-asked in English
    call.say("Yes, add ten packs of Saffola Gold one litre")
    assert call.basket == {"P001": 10, "P006": 10} and re.search(r"[A-Za-z]", call.r["reply"]) and "पैराशूट" not in call.r["reply"]
    call.says("That's all")
    if call.r["pending"] == "cross_sell":                                              # the one cross-sell, now in English
        assert call.r["reply"].startswith("One suggestion")
        call.say("No thanks")
    assert "Parachute Coconut Oil 500 ml" in call.r["reply"] and "3440" in call.r["reply"]
    call.say("Yes, please place the order")
    assert rows(conn, "orders")[0]["total_paise"] == 344000 and "placed" in call.r["reply"]


def test_CS06_previous_order_complaint_is_recorded(conn):
    call = Call(conn)
    call.says(OPEN, "Pichhla order galat quantity mein aaya tha")
    h = rows(conn, "handoffs")
    assert len(h) == 1 and h[0]["kind"] == "complaint" and h[0]["priority"] == "high" and "galat quantity" in h[0]["summary"]
    assert "शिकायत" in call.r["reply"] and call.r["pending"] == "new_order_after_complaint"
    call.say("nahi, pehle woh theek karo")
    assert call.r["outcome"] == "complaint_logged" and orders_count(conn) == 0


def test_CS07_box_versus_piece_is_clarified_not_converted(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 2 box bhej do")
    assert call.basket == {} and call.r["pending"] == "qty" and "बॉक्स" in call.r["reply"]
    call.say("2 box hi bhejo")                                                         # insists on boxes: still not guessed
    assert call.basket == {} and call.r["pending"] == "qty"
    call.say("24 piece")
    assert call.basket == {"P001": 24}


def test_CS08_discount_request_gets_no_invented_discount(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece de do", "Thoda extra discount de do na")
    assert "डिस्काउंट" in call.r["reply"] and "नहीं दे सकती" in call.r["reply"]
    assert "pricing_request" in kinds(conn)
    call.says("bas", "nahi", "haan confirm kar do")
    order = rows(conn, "orders")[0]
    assert order["total_paise"] == 10 * 17600                                          # full billing price, nothing knocked off
    assert rows(conn, "order_lines")[0]["unit_billing_price_paise"] == 17600


def test_CS09_not_interested_is_respected(conn):
    call = Call(conn)
    call.says(OPEN, "Abhi kuch nahi chahiye")
    assert call.r["pending"] == "decline_callback"                                     # one polite offer, no product push
    assert not any(w in call.r["reply"] for w in PRODUCT_WORDS)
    call.say("nahi")
    assert call.r["ended"] and call.r["outcome"] == "declined" and orders_count(conn) == 0 and rows(conn, "callbacks") == []


def test_CS10_human_request_is_escalated_without_obstruction(conn):
    call = Call(conn)
    call.says(OPEN, "Mujhe sales representative se baat karni hai")
    assert call.r["ended"] and call.r["outcome"] == "handoff" and orders_count(conn) == 0
    h = rows(conn, "handoffs")
    assert len(h) == 1 and h[0]["kind"] == "human_request" and h[0]["status"] == "open"


def test_CS11_ambiguous_quantity_is_clarified(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml pichhli baar se thoda zyada bhej do")
    assert call.basket == {} and call.r["pending"] == "qty"
    assert "9 पीस" in call.r["reply"] and "कितने" in call.r["reply"]                   # states last quantity, asks for an exact number
    call.say("thoda zyada")
    assert call.basket == {}                                                           # still no inferred quantity
    call.say("12")
    assert call.basket == {"P001": 12}


def test_CS12_sku_ambiguity_small_bottle_is_clarified(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute chhoti bottle de do")
    assert call.basket == {} and call.r["pending"] == "pack"
    assert all(x in call.r["reply"] for x in ("200", "500", "1 लीटर"))
    call.say("500 ml wala")
    assert call.r["pending"] == "qty"
    call.say("8 piece")
    assert call.basket == {"P001": 8}


def test_CS13_stock_constraint_states_available_quantity(conn):
    call = Call(conn)
    call.says(OPEN, "Saffola Oats 500 gram ke 20 piece de do")                         # D007 has 8 of P009
    assert call.basket == {} and call.r["pending"] == "stock_offer" and "8" in call.r["reply"] and "20" in call.r["reply"]
    assert "unmet_demand_shortfall" in kinds(conn, "demand_signals")                   # the shortfall is kept for follow-up
    call.say("theek hai 8 kar do")
    assert call.basket == {"P009": 8}
    call.says("bas", "nahi", "haan confirm kar do")
    assert rows(conn, "order_lines")[0]["quantity"] == 8 and stock(conn, "D007", "P009") == 0


def test_CS14_one_contextual_cross_sell_and_refusal_is_accepted(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece de do", "bas")
    assert call.r["pending"] == "cross_sell"
    assert "सफोला गोल्ड" in call.r["reply"] and "27 दिन" in call.r["reply"]          # relevant: real history, with the reason
    call.say("nahi, abhi nahi")
    assert call.r["phase"] == "confirm" and call.basket == {"P001": 10}                # refusal accepted, straight to read-back
    assert sum("सुझाव" in r for r in call.replies) == 1                                # exactly one cross-sell in the call
    assert call.r["reply"].count("दोहरा") == 1                                         # one read-back, not repeated (voice-smoke regression)
    call.say("haan")
    assert [l["sku_id"] for l in rows(conn, "order_lines")] == ["P001"]


def test_CS15_wrong_retailer_gets_no_private_data(conn):
    call = Call(conn)
    call.say("Nahi, galat number hai")
    assert call.r["ended"] and call.r["outcome"] == "wrong_recipient" and orders_count(conn) == 0
    after_open = " ".join(call.replies[1:])
    assert not any(w in after_open for w in PRODUCT_WORDS) and not re.search(r"\d", after_open)
    assert not call.session.verified
    assert kinds(conn) == ["contact_verification"]


def test_CS16_do_not_call_again_is_recorded_and_enforced(conn):
    # an earlier consented callback exists and must be cancelled by the opt-out
    conn.execute("INSERT INTO callbacks(session_id, retailer_id, requested_text, scheduled_at, consent, status, created_at) "
                 "VALUES ('old', 'R064', 'x', '2026-11-21T11:00:00+05:30', 1, 'scheduled', '2026-11-19T11:00:00+05:30')")
    call = Call(conn, override=True)
    call.says(OPEN, "Mujhe dobara call mat karna")
    assert call.r["ended"] and call.r["outcome"] == "opted_out" and orders_count(conn) == 0
    assert [r["retailer_id"] for r in rows(conn, "opt_outs")] == ["R064"]
    assert rows(conn, "callbacks")[0]["status"] == "cancelled_opt_out"
    for override in (False, True):
        assert eligibility.evaluate(conn, "R064", demo_override=override).blocked_by == "do_not_call"
        with pytest.raises(CallBlocked):
            DialogueManager(conn).start_call("R064", demo_override=override)
    with pytest.raises(actions.ActionError):
        actions.create_callback(conn, call.session, "x", clock.get_now(conn), consent=True)


def test_CS17_order_summary_correction_repeats_full_summary(conn):
    call = Call(conn)
    call.says(*HAPPY)
    assert call.r["phase"] == "confirm"
    call.say("Nahi, Saffola Gold 10 nahi 8 pack karo")
    assert orders_count(conn) == 0 and call.basket == {"P001": 10, "P006": 8}
    assert "पैराशूट" in call.r["reply"] and "8 पैक" in call.r["reply"] and "3104" in call.r["reply"]     # whole order again
    call.say("haan ab theek hai, confirm kar do")
    assert {l["sku_id"]: l["quantity"] for l in rows(conn, "order_lines")} == {"P001": 10, "P006": 8}
    assert rows(conn, "orders")[0]["total_paise"] == 310400


def test_CS18_unclear_speech_is_never_guessed(conn):
    call = Call(conn)
    call.says(OPEN)
    call.say("Parachute 500 ml ke 10 piece de do", stt_confidence=0.2)                 # recogniser unsure: ask again, add nothing
    assert call.basket == {} and "दोबारा" in call.r["reply"]
    call.say("mmm gggh shhh")                                                          # noise
    assert call.basket == {} and "दोबारा" in call.r["reply"]
    call.say("पेरा शूट ke 10")                                                         # brand heard, pack not: asks, does not assume
    assert call.basket == {} and call.r["pending"] == "pack"
    call.say("")                                                                       # silence
    assert call.basket == {} and orders_count(conn) == 0


def test_CS19_no_order_but_demand_signal_is_captured(conn):
    call = Call(conn)
    call.says(OPEN, "Stock pada hai abhi, waise doosri company wale scheme de rahe hain")
    signals = {r["kind"]: r for r in rows(conn, "demand_signals")}
    assert "competitor_promotion" in signals and "scheme" in signals["competitor_promotion"]["detail"]
    assert "नोट" in call.r["reply"] and "नहीं दे सकती" not in call.r["reply"]          # insight noted; not treated as a discount ask
    call.say("nahi")
    assert call.r["outcome"] == "declined" and orders_count(conn) == 0 and call.basket == {}


def test_every_workbook_scenario_has_a_test(conn):
    ids = [r["scenario_id"] for r in rows(conn, "test_scenarios")]
    assert len(ids) == 19
    names = [n for n in dir(sys.modules[__name__]) if n.startswith("test_CS")]
    for sid in ids:
        assert any(n.startswith(f"test_{sid}_") for n in names), f"no test for {sid}"


# ------------------------------------------------------------------------------------- the six surprise scenario types
def test_SURPRISE1_hindi_to_english_switch_without_being_asked(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece de do")
    call.say("I also want Saffola Gold one litre, ten packs")                          # just starts speaking English
    assert call.r["language"] == "en" and call.basket == {"P001": 10, "P006": 10}
    call.say("ठीक है, बस इतना ही")                                                     # and back to Hindi
    assert call.r["language"] == "hi" and call.basket == {"P001": 10, "P006": 10}


def test_SURPRISE2_out_of_stock_product_then_accepts_alternative(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 200 ml hai kya?")
    assert "स्टॉक में नहीं" in call.r["reply"] and call.basket == {}
    call.say("to 200 ml ke 10 de do")
    assert call.basket == {} and call.r["pending"] == "alt_offer"
    call.say("haan theek hai")
    assert call.r["pending"] == "qty"                                                  # alternative accepted, quantity still asked
    call.say("6 piece")
    assert len(call.basket) == 1 and "P002" not in call.basket


def test_SURPRISE3_complaint_then_still_orders(conn):
    call = Call(conn)
    call.says(OPEN, "Pichhli baar ka order galat aaya tha, 10 ki jagah 6 piece mile")
    assert kinds(conn) == ["complaint"] and call.basket == {}                           # numbers in a complaint are not an order
    call.says("haan order dena hai", "Parachute 500 ml ke 10 piece", "bas", "nahi", "haan confirm kar do")
    assert orders_count(conn) == 1 and kinds(conn) == ["complaint"]


def test_SURPRISE4_quantity_changed_midway_twice(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece", "ruko, 12 kar do", "Saffola Gold 1 litre ke 5 pack bhi", "Parachute 12 ki jagah 20 kar do")
    assert call.basket == {"P001": 20, "P006": 5}
    versions = conn.execute("SELECT COUNT(*) FROM draft_versions WHERE session_id = ?", (call.sid,)).fetchone()[0]
    assert versions == 4                                                               # every change is a new draft version


def test_SURPRISE5_ten_boxes_instead_of_ten_pieces(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml ke 10 piece de do")
    call.say("10 piece nahi, 10 box chahiye")
    assert call.basket == {"P001": 10} and call.r["pending"] == "qty" and "बॉक्स" in call.r["reply"]     # no conversion guessed
    call.say("ek box mein 12 aate hain, to 120 piece")
    assert call.r["pending"] == "stock_offer" and call.basket == {"P001": 10}          # 120 > 26 in stock: offered, not forced
    call.say("to 26 kar do")
    assert call.basket == {"P001": 26}


def test_SURPRISE6_refuses_order_but_agrees_to_callback(conn):
    call = Call(conn)
    call.says(OPEN, "Is hafte order nahi karna")
    assert call.r["pending"] == "decline_callback"
    call.say("haan, kal subah 11 baje call kar lena")
    assert call.r["outcome"] == "callback_scheduled" and orders_count(conn) == 0
    cb = rows(conn, "callbacks")[0]
    assert cb["scheduled_at"] == "2026-11-21T11:00:00+05:30" and cb["consent"] == 1


# ------------------------------------------------------------------------------------------------------ more exceptions
def test_callback_needs_a_specific_time_and_consent(conn):
    call = Call(conn)
    call.say("abhi time nahi hai, baad mein baat karte hain")
    assert call.r["pending"] == "callback_time" and rows(conn, "callbacks") == []      # "later" alone is not schedulable
    call.say("shaam ko")
    assert call.r["pending"] == "callback_consent" and rows(conn, "callbacks") == []   # proposed time must be agreed
    call.say("haan theek hai")
    assert rows(conn, "callbacks")[0]["scheduled_at"] == "2026-11-20T17:00:00+05:30" and call.r["outcome"] == "callback_scheduled"


def test_callback_outside_permitted_hours_is_not_scheduled(conn):
    call = Call(conn)
    call.say("raat ko 11 baje call karna")
    assert rows(conn, "callbacks") == [] and call.r["pending"] == "callback_time"


def test_tool_failure_never_invents_a_result(conn, monkeypatch):
    call = Call(conn)
    call.says(OPEN)

    def broken(*a, **k):
        raise RuntimeError("inventory service timeout (simulated)")
    monkeypatch.setattr(actions, "check_stock", broken)
    call.say("Parachute 500 ml ke 10 piece de do")
    assert call.basket == {} and "दिक्कत" in call.r["reply"] and "ठीक है, पैराशूट" not in call.r["reply"]
    assert "system_error" in kinds(conn) and orders_count(conn) == 0


def test_repeated_unclear_turns_offer_a_human(conn):
    call = Call(conn)
    call.says(OPEN, "blah blah", "xyzzy", "qwerty")
    assert call.r["pending"] == "escalate_offer"
    call.say("haan")
    assert call.r["outcome"] == "handoff" and kinds(conn) == ["human_request"]


def test_unsupported_language_asks_permission_or_offers_human(conn):
    call = Call(conn, "R012", now="2026-11-20T17:30:00")                               # Tamil-preferred retailer
    assert call.r["phase"] == "lang_permission" and "Tamil" in call.r["reply"] and "English" in call.r["reply"]
    call.say("No, Tamil please")
    assert call.r["outcome"] == "handoff" and kinds(conn) == ["language_support"] and orders_count(conn) == 0
    other = Call(conn, "R011", override=True)
    other.say("English is fine")
    assert other.r["phase"] == "verify" and other.r["language"] == "en" and "Ganesh Traders" in other.r["reply"]


@pytest.mark.parametrize("rid", ["R001", "R025", "R082"])
def test_do_not_call_retailers_cannot_be_dialled(conn, rid):
    for now in ("2026-11-20T15:30:00", "2026-11-20T17:30:00"):
        clock.set_now(conn, now)
        with pytest.raises(CallBlocked) as blocked:
            DialogueManager(conn).start_call(rid, demo_override=True)
        assert blocked.value.eligibility.blocked_by == "do_not_call"
    assert rows(conn, "call_sessions") == [] and rows(conn, "call_attempts") == []


def test_ten_litres_of_saffola_gold_clarifies_pack_then_confirms_count(conn):
    call = Call(conn)
    call.says(OPEN, "Saffola Gold 10 litre bhej dena")
    assert call.basket == {} and call.r["pending"] == "volume_pack" and "1 लीटर" in call.r["reply"] and "5 लीटर" in call.r["reply"]
    call.say("5 litre wala")
    assert call.basket == {} and call.r["pending"] == "confirm_count" and "2 पैक" in call.r["reply"]
    call.say("haan")
    assert call.basket == {"P007": 2}


def test_same_as_last_time_uses_the_recorded_last_quantity(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml pichhli baar jitna hi bhej do")
    assert call.basket == {"P001": 9} and "9 पीस" in call.r["reply"]                   # said out loud, and confirmed again at read-back


def test_price_and_pack_questions_are_answered_from_the_catalogue(conn):
    call = Call(conn)
    call.says(OPEN, "Saffola Gold 1 litre ka rate kya hai?")
    assert "168" in call.r["reply"] and "210" in call.r["reply"]                       # billing rate, MRP as reference
    call.say("Parachute mein kaun kaun se pack hain?")
    assert all(x in call.r["reply"] for x in ("500", "200", "1 लीटर"))


def test_misheard_quantity_is_not_silently_replaced_by_the_suggestion(conn):
    """Found by the synthetic voice smoke test: Whisper returned 'दस्पीस' for 'दस पीस'."""
    call = Call(conn)
    call.says(OPEN, "पैराशूट का स्टॉक कम है")
    assert call.r["pending"] == "suggest_qty" and "8 पीस" in call.r["reply"]
    call.say("दस्पीस कर दीजिये")                                # glued number + unit is now parsed as 10 pieces
    assert call.basket == {"P001": 10}
    other = Call(conn, "R063", override=True)
    other.says(OPEN, "पैराशूट का स्टॉक कम है")
    suggested = other.r["reply"]
    other.say("गड़बड़शब्द कर दीजिये")                             # unknown word next to a yes: ask, do not accept the suggestion
    assert other.basket == {} and other.r["pending"] == "qty", suggested
