"""Round 2, milestone 1: read-back DELIVERY (not just generation), interruption, stale and duplicate turns, reconnect.

Voice-channel calls are driven here with already-transcribed text plus the same metadata the browser sends
(`in_reply_to`, `barge_in`, playback events). That tests the server's turn-safety logic; the real audio path is
exercised separately by scripts/voice_smoke.py.
"""
from __future__ import annotations

import threading

import pytest

from app import db, lexicon, orders
from app.dialogue import DialogueManager
from tests.helpers import HAPPY, Call, orders_count, rows, stock


def to_readback(conn, **kw) -> Call:
    call = Call(conn, channel="local", **kw)
    for text in HAPPY:
        call.heard(text)
    assert call.r["phase"] == "confirm" and call.r["is_readback"]
    return call


def test_generated_readback_is_not_confirmable_until_its_audio_has_played(conn):
    call = to_readback(conn)
    first = call.r["utterance_id"]
    assert call.r["readback"] == {"utterance_id": first, "version": 2, "delivered": False, "delivery": "pending", "current": True}
    assert not call.r["readback_valid"]
    call.heard("haan confirm kar dijiye")                       # the retailer answers before the read-back finished playing
    assert orders_count(conn) == 0 and not call.r["ended"]
    assert call.r["is_readback"] and call.r["utterance_id"] != first and "3440" in call.r["reply"]     # a fresh, complete read-back
    assert orders.finalize_order(conn, call.session).status == "not_confirmed"
    assert call.playback("completed") == "delivered" and call.r["readback_valid"]
    assert orders_count(conn) == 0                              # playback alone never creates an order
    call.heard("haan confirm kar dijiye")
    assert orders_count(conn) == 1 and rows(conn, "orders")[0]["total_paise"] == 344000
    kinds = call.events()
    assert kinds.index("readback_delivered") < kinds.index("order_saved") and "confirmation_rejected" in kinds


def test_playback_complete_event_alone_never_orders_and_cannot_be_forged_for_other_utterances(conn):
    call = to_readback(conn)
    rb = call.r["utterance_id"]
    for _ in range(3):
        call.playback("completed")
    assert orders_count(conn) == 0 and stock(conn, "D007", "P001") == 26
    assert call.playback("completed", utterance_id=rb - 2) == "ignored_stale"       # an older utterance
    assert call.playback("completed", utterance_id=rb + 50) == "noted"              # an utterance that is not the read-back
    assert orders_count(conn) == 0


def test_implausibly_early_playback_complete_is_rejected(conn):
    call = to_readback(conn)
    assert call.playback("completed", plausible=False) == "rejected_too_early"
    assert not call.r["readback_valid"]
    call.heard("haan confirm kar dijiye")
    assert orders_count(conn) == 0


def test_barge_in_correction_during_readback_needs_a_fresh_delivered_readback(conn):
    call = to_readback(conn)
    old = call.r["utterance_id"]
    call.heard("No, make the Parachute 15", barge_in=True, interrupted_utterance=old, played_ms=2100)
    assert call.basket == {"P001": 15, "P006": 10} and orders_count(conn) == 0     # the basket survived the interruption
    new = call.r["utterance_id"]
    assert call.r["is_readback"] and new != old and "4320" in call.r["reply"] and "15" in call.r["reply"]
    assert call.playback("completed", utterance_id=old) == "ignored_stale"         # a late event for the interrupted read-back
    call.heard("yes")
    assert orders_count(conn) == 0                                                  # the new read-back has not been delivered yet
    call.playback("completed")
    call.heard("Yes, please place the order")
    order = rows(conn, "orders")[0]
    assert order["total_paise"] == 15 * 17600 + 10 * 16800
    kinds = call.events()
    assert "agent_interrupted" in kinds and "readback_interrupted" in kinds and "quantity_corrected" in kinds


def test_interruption_halfway_through_the_total_makes_the_readback_unconfirmable(conn):
    call = to_readback(conn)
    assert call.playback("interrupted") == "interrupted"
    assert call.r["readback"]["delivery"] == "interrupted" and not call.r["readback_valid"]
    assert call.playback("completed") == "ignored_stale"                            # cannot be "completed" after the fact
    call.heard("haan theek hai confirm kar do")
    assert orders_count(conn) == 0 and call.r["is_readback"]                        # read again in full
    call.playback("completed")
    call.heard("haan confirm kar do")
    assert orders_count(conn) == 1


def test_bare_yes_spoken_over_the_readback_does_not_confirm(conn):
    call = to_readback(conn)
    call.heard("haan haan theek hai", barge_in=True, played_ms=900)
    assert orders_count(conn) == 0 and call.r["is_readback"] and not call.r["readback_valid"]


def test_playback_failure_and_microphone_loss_never_confirm(conn):
    call = to_readback(conn)
    assert call.playback("failed") == "failed"
    call.heard("")                                                                   # microphone dropped: empty audio
    assert orders_count(conn) == 0 and not call.r["ended"]
    call.heard("haan confirm kar do")
    assert orders_count(conn) == 0 and call.r["is_readback"]
    call.hangup()
    assert call.r["outcome"] == "disconnected" and orders_count(conn) == 0 and stock(conn, "D007", "P006") == 19


def test_delayed_yes_from_an_earlier_turn_is_discarded(conn):
    call = Call(conn, channel="local")
    for text in HAPPY[:-1]:
        call.heard(text)
    asked_count = call.r["last_agent_utterance"]                 # "So 10 packs of 1 litre - right?"
    call.heard("haan")                                           # answers it; the agent now reads the order back
    call.playback("completed")
    before = call.session
    call.say("haan", source="voice:test", in_reply_to=asked_count)      # a second, delayed "haan" still tagged with the earlier question
    assert call.r.get("stale") and call.r["reply"] == "" and orders_count(conn) == 0
    after = call.session
    assert (after.basket, after.basket_version, after.readback, after.turn) == (before.basket, before.basket_version, before.readback, before.turn)
    assert "stale_turn_rejected" in call.events()
    call.heard("haan confirm kar do")                            # a current, valid confirmation still works
    assert orders_count(conn) == 1


def test_agent_audio_leaking_into_the_microphone_is_not_treated_as_the_retailer(conn):
    call = to_readback(conn, retailer="R064")
    call.heard("Actually can you speak in English please", barge_in=True)
    assert call.r["language"] == "en" and call.r["is_readback"]
    spoken = call.r["reply"]                                     # "... Shall I place exactly this order?"
    call.playback("completed")
    for leak in (spoken, "Shall I place exactly this order?", "The total is 3440 rupees. Shall I place exactly this order"):
        call.heard(leak)
        assert call.r.get("echo") and call.r["reply"] == "" and orders_count(conn) == 0
    call.heard("place exactly this order", barge_in=True)        # a short fragment of the agent's own words while it is speaking
    assert call.r.get("echo") and orders_count(conn) == 0
    assert call.events().count("echo_discarded") == 4
    call.heard("Yes, please go ahead")
    assert orders_count(conn) == 1


def test_duplicate_submission_is_processed_once(conn):
    call = Call(conn)
    call.says("Haan ji, boliye")
    first = call.say("Parachute 500 ml ke 10 piece aur badha do", client_turn_id="t-1")
    again = call.say("Parachute 500 ml ke 10 piece aur badha do", client_turn_id="t-1")
    assert again.get("duplicate") and again["reply"] == first["reply"]
    assert call.session.basket == {"P001": 10} and call.session.basket_version == 1          # not 20
    call.says("bas", "nahi")
    done = call.say("haan confirm kar do", client_turn_id="t-9")
    dup = call.say("haan confirm kar do", client_turn_id="t-9")
    assert dup.get("duplicate") and dup["order"]["order_id"] == done["order"]["order_id"]
    assert orders_count(conn) == 1 and stock(conn, "D007", "P001") == 16


def test_simultaneous_confirmations_create_one_order(tmp_path, monkeypatch):
    from app import config, importer
    monkeypatch.setattr(config, "OMS_OUTBOX", tmp_path / "out")
    path = tmp_path / "race.sqlite"
    main = db.connect(path)
    assert importer.import_workbook(main).ok
    call = Call(main)
    call.says(*HAPPY)
    results = []

    def confirm(i: int):
        conn = db.connect(path)                                   # each "request" has its own connection, as in the server
        results.append(DialogueManager(conn).handle_turn(call.sid, "haan confirm kar dijiye", {"client_turn_id": f"c-{i}"}))
        conn.close()
    threads = [threading.Thread(target=confirm, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert orders_count(main) == 1 and stock(main, "D007", "P001") == 16 and stock(main, "D007", "P006") == 9
    assert len({r["order"]["order_id"] for r in results if r["order"]}) == 1


def test_two_retailers_competing_for_the_last_stock(tmp_path, monkeypatch):
    """Concurrent commits against the same distributor stock: the second one is refused, not oversold."""
    from app import config, importer
    monkeypatch.setattr(config, "OMS_OUTBOX", tmp_path / "out")
    path = tmp_path / "stock.sqlite"
    main = db.connect(path)
    assert importer.import_workbook(main).ok
    main.execute("UPDATE inventory SET available_units = 12 WHERE distributor_id = 'D007' AND sku_id = 'P001'")
    calls = []
    for rid in ("R064", "R063"):                                  # both mapped to D007
        c = Call(main, rid, override=True)
        c.says("Haan ji, boliye", "Parachute 500 ml ke 10 piece de do", "bas")
        if c.r["pending"] == "cross_sell":
            c.say("nahi")
        assert c.r["phase"] == "confirm"
        calls.append(c)
    out = []

    def confirm(c):
        conn = db.connect(path)
        out.append(DialogueManager(conn).handle_turn(c.sid, "haan confirm kar dijiye"))
        conn.close()
    threads = [threading.Thread(target=confirm, args=(c,)) for c in calls]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert orders_count(main) == 1 and stock(main, "D007", "P001") == 2
    loser = next(r for r in out if r["order"] is None)
    assert loser["pending"] == "stock_offer" and not loser["ended"]


def test_reconnect_during_readback_repeats_the_whole_order(conn):
    call = to_readback(conn)
    old = call.r["utterance_id"]
    resumed = DialogueManager(conn).resume(call.sid)              # browser refreshed mid read-back
    assert resumed["is_readback"] and resumed["utterance_id"] != old and "3440" in resumed["reply"] and resumed["basket_total"] == "3440.00"
    call.r = resumed
    assert call.playback("completed", utterance_id=old) == "ignored_stale"
    call.say("haan", source="voice:test", in_reply_to=old)        # a yes captured before the refresh
    assert call.r.get("stale") and orders_count(conn) == 0
    call.playback("completed")
    call.heard("haan confirm kar do")
    assert orders_count(conn) == 1
    mid = Call(conn, "R063", override=True, channel="local")
    mid.heard("Haan ji, boliye")
    again = DialogueManager(conn).resume(mid.sid)                 # reconnect outside the read-back just re-asks the open question
    assert again["reply"] == mid.r["reply"] and again["verified"]


def test_text_channel_is_unchanged_readback_is_delivered_on_display(conn):
    call = Call(conn)
    call.says(*HAPPY)
    assert call.r["readback"]["delivered"] and call.r["readback"]["delivery"] == "displayed" and call.r["readback_valid"]
    call.say("haan confirm kar dijiye")
    assert orders_count(conn) == 1


def test_decision_trail_tells_the_story_without_model_reasoning(conn):
    call = Call(conn)
    call.says(*HAPPY, "haan confirm kar dijiye")
    events = [dict(r) for r in conn.execute("SELECT kind, basket_version, summary, ts FROM events WHERE session_id = ? ORDER BY id", (call.sid,))]
    kinds = [e["kind"] for e in events]
    for expected in ("call_started", "retailer_verified", "recommendation_made", "stock_checked", "item_added", "cross_sell_offered", "readback_issued",
                     "awaiting_confirmation", "order_saved", "call_ended"):
        assert expected in kinds, expected
    assert kinds.index("retailer_verified") < kinds.index("recommendation_made") < kinds.index("item_added") < kinds.index("order_saved")
    saved = next(e for e in events if e["kind"] == "order_saved")
    assert saved["basket_version"] == 2 and "3440.00" in saved["summary"] and saved["ts"].endswith("+05:30")
    reco = next(e for e in events if e["kind"] == "recommendation_made")
    assert "avg 16/month" in reco["summary"] and "distributor stock 26" in reco["summary"] and "running low" in reco["summary"]


@pytest.mark.parametrize("event", ["completed", "interrupted", "failed"])
def test_playback_events_after_the_call_ended_do_nothing(conn, event):
    call = Call(conn, channel="local")
    call.heard("Nahi, galat number hai")
    assert call.r["ended"]
    assert call.playback(event) == "call_closed" and orders_count(conn) == 0


RB_HI = "आपका ऑर्डर दोहरा देती हूँ: पैराशूट कोकोनट ऑयल 500 एम एल — 10 पीस; सफोला गोल्ड 1 लीटर — 10 पैक। कुल 3440 रुपये। क्या मैं यही ऑर्डर प्लेस कर दूँ?"
RB_MR = "तुमची ऑर्डर पुन्हा सांगते: सफोला गोल्ड 1 लिटर — 5 पॅक. एकूण 840 रुपये. हीच ऑर्डर प्लेस करू का?"
RECO_HI = "पिछली बार आपने पैराशूट कोकोनट ऑयल 500 एम एल के 8 पीस लिए थे, 19 दिन पहले। इस बार 10 पीस भेज दूँ, या आप मात्रा बताइए?"
RB_EN = "Let me read back your order: Parachute Coconut Oil 200 ml — 10 pieces. The total is 840 rupees. Shall I place exactly this order?"


@pytest.mark.parametrize("heard,agent,playing,lang,is_echo", [
    # What the recogniser actually produced when the assistant's own speech was fed back to it (measured, see the verification log).
    ("आपका order 12 देती हूँ, पेराशूट को कोनिट ओयल 500 ml, 10 पीस सफोला गोल्ड, 1 लीटर, 10 पै, कुल 3440 रुपए, क्या मैं यही order प्लिस कर दूँ?", RB_HI, True, "hi", True),
    ("आपका order 12 देती हूँ, parachute coconut oil 500 ml, 10 पीस सफोला गुटू", RB_HI, True, "hi", True),
    ("पिछली बार आपने पेराशूट को कोनट ओयल 500 M LK 8 पीस दी।", RECO_HI, True, "hi", True),
    ("तुमची ओर्डर पुन्हा संगते सफोला गोल्ड एक लिटर पाच पै एक कुण 840 रुपै हीच ओर्डर प्लेस करू का", RB_MR, True, "mr", True),
    ("Let me read back your order. Parachute coconut oil 200 ml. 10 pieces.", RB_EN, True, "en", True),
    ("यही ऑर्डर प्लेस कर दूँ", RB_HI, True, "hi", True),
    # Genuine interruptions and answers must never be thrown away as echo.
    ("नहीं नहीं, पैराशूट कोकोनट ऑयल पाँच सौ एम एल के पंद्रह पीस कर दीजिए", RB_HI, True, "hi", False),
    ("नहीं, पंद्रह कर दीजिए", RB_HI, True, "hi", False),
    ("सफोला गोल्ड पाँच", RB_HI, True, "hi", False),
    ("सफोला गोल्ड बीस पैक कर दो", RB_HI, True, "hi", False),
    ("सफोला गोल्ड हटा दो", RB_HI, True, "hi", False),
    ("पैराशूट की जगह निहार भेज दो", RB_HI, True, "hi", False),
    ("हाँ", RB_HI, True, "hi", False),
    ("No, make that 15", RB_EN, True, "en", False),
    ("नको, सफोला गोल्ड दहा करा", RB_MR, True, "mr", False),
    # After playback has ended, a confirmation that reuses the assistant's wording is still a confirmation.
    ("हाँ यही ऑर्डर प्लेस कर दो", RB_HI, False, "hi", False),
    ("Yes, place exactly this order", RB_EN, False, "en", False),
    ("ऑर्डर प्लेस कर दो", RB_HI, False, "hi", False),
    ("आपका ऑर्डर दोहरा देती हूँ पैराशूट कोकोनट ऑयल 500 एम एल 10 पीस सफोला गोल्ड", RB_HI, False, "hi", True),
])
def test_echo_guard_on_measured_recogniser_output(heard, agent, playing, lang, is_echo):
    assert lexicon.echo_like(heard, agent, playing, lang) is is_echo


def test_garbled_echo_of_the_readback_is_discarded_and_changes_nothing(conn):
    call = to_readback(conn)
    before = dict(call.basket)
    said = call.r["reply"]
    assert "आपका ऑर्डर दोहरा देती हूँ" in said
    r = call.heard("आपका order 12 देती हूँ, पेराशूट को कोनिट ओयल 500 ml, 10 पीस सफोला गोल्ड", barge_in=True, interrupted_utterance=call.r["utterance_id"])
    assert r.get("echo") and r["reply"] == "" and call.basket == before and orders_count(conn) == 0
    assert (r["readback"] or {}).get("delivery") == "pending"          # an echo is not an interruption by the retailer
    assert "echo_discarded" in call.events()


def test_trail_orders_readback_delivery_confirmation_and_save_with_real_timestamps(conn):
    from app import trail
    call = to_readback(conn)
    call.playback("completed")
    call.heard("haan confirm kar dijiye")
    events = trail.for_session(conn, call.sid)
    kinds = [e["kind"] for e in events]
    order = [kinds.index(k) for k in ("call_started", "retailer_verified", "stock_checked", "readback_issued", "readback_delivered", "confirmation_accepted", "order_saved", "call_ended")]
    assert order == sorted(order)
    assert all(e["at_utc"] and e["elapsed_s"] is not None and e["basket_version"] is not None for e in events)
    accepted = events[kinds.index("confirmation_accepted")]
    assert accepted["basket_version"] == 2 and "haan confirm kar dijiye" in accepted["summary"]
