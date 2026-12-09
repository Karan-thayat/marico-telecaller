"""Round 3: defects found by human testing.

1. A deferred confirmation ("confirm tomorrow") was accepted as a present confirmation and created an order.
2. "half a dozen" became 12.

These tests were written before the fixes and failed against the round-2 code
(docs/evidence/round3/pre_fix/pytest_new_tests_before_fix.txt).
"""
from __future__ import annotations

import pytest

from app import actions, lexicon, orders, session as sessions
from app.nlu.llm import AnthropicNLU
from tests.helpers import Call, orders_count, rows, stock

OPEN = "Haan ji, boliye"
P001_STOCK = 26                    # D007, Parachute 500 ml in the untouched workbook


def at_readback(conn, channel="text", nlu=None) -> Call:
    """R064, draft of P001 x 10, complete read-back delivered, waiting for the retailer's answer."""
    call = Call(conn, channel=channel, nlu=nlu)
    say = call.heard if channel != "text" else call.say
    for text in (OPEN, "Parachute 500 ml ke 10 de dijiye", "bas itna hi"):
        say(text)
    if call.r["pending"] == "cross_sell":
        say("nahi")
    assert call.r["pending"] == "order_confirm" and call.r["is_readback"]
    if channel != "text":
        assert call.playback("completed") == "delivered"
    assert call.r["readback_valid"]
    return call


def nothing_saved(conn):
    assert orders_count(conn) == 0, "an order was created"
    assert stock(conn, "D007", "P001") == P001_STOCK, "stock was deducted"
    assert rows(conn, "order_lines") == []


# ----------------------------------------------------------------------------------------------- 1. deferred confirmation
DEFERRED = [
    "confirm tomorrow",
    "I will confirm tomorrow",
    "kal confirm karunga",
    "abhi nahi, kal confirm karna",
    "yes, but I need to check tomorrow",
    "don't confirm yet",
    "haan, lekin kal",
    # same meaning, other wordings and scripts
    "कल कन्फर्म करूँगा",
    "confirm kal karenge",
    "yes confirm tomorrow",
    "ok confirm it tomorrow",
    "I'll confirm later",
    "baad mein confirm karta hoon",
    "let me check and confirm",
    "confirm after I speak to my partner",
    "haan kar denge shaam ko",
    "yes, if you can deliver tomorrow",
    "confirm on Monday",
    "pehle owner se pooch leta hoon, phir confirm",
    "not now, confirm in the evening",
    "हाँ, कल कर दूँगा",
    "confirm kar dunga",
    "sochta hoon, kal batata hoon",
    "yes yes tomorrow",
    "confirm next week",
    "haan confirm, par abhi nahi",
    "I can't confirm now",
    "will confirm",
    # recogniser output measured in the audio runs for spoken deferrals
    "कल कन फर्मकरूंगा", "कल कां धर्म करूंगा", "अभी नहीं कलकन सर्म करना", "Pinfirm tomorrow.", "तोंट चुन्फिर्म ये त",
    # garbled words around a yes are not a confirmation either
    "Des, please place the order.", "हाँ कल कन सर्म कर दिजी", "haan knfrm kr dunga kl",
]


@pytest.mark.parametrize("phrase", DEFERRED)
def test_deferred_or_conditional_confirmation_creates_no_order(conn, phrase):
    call = at_readback(conn)
    r = call.say(phrase)
    nothing_saved(conn)
    assert not lexicon.is_clear_confirmation(phrase), phrase
    assert r.get("outcome") != "order_placed" and rows(conn, "callbacks") == []      # and no callback scheduled without consent
    assert "दर्ज हो गया" not in r["reply"] and "has been placed" not in r["reply"]


@pytest.mark.parametrize("phrase", DEFERRED[:7])
def test_deferred_confirmation_by_voice_creates_no_order(conn, phrase):
    call = at_readback(conn, channel="local")
    call.heard(phrase)
    nothing_saved(conn)


def test_deferral_gets_a_focused_reply_and_asks_before_any_callback(conn):
    call = at_readback(conn)
    r = call.say("I will confirm tomorrow")
    nothing_saved(conn)
    assert not r["ended"] and r["pending"] in ("decline_callback", "callback_consent")       # a question about calling back, nothing scheduled
    assert rows(conn, "callbacks") == [] and "confirmation_deferred" in call.events()
    assert "not placed" in r["reply"].lower() or "प्लेस नहीं" in r["reply"]
    r = call.say("haan")                                                                    # consent to a callback - still not an order
    nothing_saved(conn)
    r = call.say("kal subah 11 baje")
    nothing_saved(conn)
    assert r["ended"] and r["outcome"] == "callback_scheduled" and len(rows(conn, "callbacks")) == 1


def test_deferral_with_a_clock_time_still_asks_consent_for_the_callback(conn):
    call = at_readback(conn)
    r = call.say("kal 5 baje confirm karunga")                                              # not a request to be called
    nothing_saved(conn)
    assert rows(conn, "callbacks") == [] and not r["ended"] and r["pending"] == "callback_consent"
    r = call.say("nahi, main khud call karunga")
    nothing_saved(conn)
    assert rows(conn, "callbacks") == []


def test_conditional_yes_gets_one_yes_no_question_then_a_plain_yes_places_the_order(conn):
    call = at_readback(conn)
    r = call.say("yes, but I need to check tomorrow")
    nothing_saved(conn)
    assert r["pending"] == "order_confirm" and not r["ended"] and "confirmation_rejected" in call.events()
    r = call.say("haan, lekin kal")
    nothing_saved(conn)
    r = call.say("haan, abhi confirm kar dijiye")
    assert r["ended"] and r["outcome"] == "order_placed" and orders_count(conn) == 1 and stock(conn, "D007", "P001") == P001_STOCK - 10


def test_change_of_mind_after_deferral_needs_a_fresh_readback_and_a_new_yes(conn):
    call = at_readback(conn)
    call.say("confirm tomorrow")
    nothing_saved(conn)
    r = call.say("nahi nahi, abhi confirm kar do")                                          # changed their mind in the same call
    nothing_saved(conn)                                                                      # not from this sentence alone
    assert r["is_readback"] and r["pending"] == "order_confirm"
    r = call.say("haan")
    assert r["outcome"] == "order_placed" and orders_count(conn) == 1


PRESENT = ["yes", "haan", "haan ji", "confirm", "yes, confirm", "haan confirm kar dijiye", "हाँ, कन्फर्म कर दीजिए", "yes, place the order", "Yes, please place the order",
           "confirm now", "haan abhi confirm kar do", "theek hai, kar do", "bilkul, confirm", "Yes, place exactly this order", "हाँ यही ऑर्डर प्लेस कर दो", "ji haan, kar dijiye",
           "confirm kar do", "yes please", "I confirm", "go ahead", "हाँ, कन सर्म कर दीजिये।",
           "हाँ, कन सर्म कर दिजी।", "हाँ, कन फर्म कर दीजिये", "um, yes, confirm"]        # recogniser spellings measured in the audio runs


@pytest.mark.parametrize("phrase", PRESENT)
def test_present_unconditional_confirmation_still_places_the_order(conn, phrase):
    call = at_readback(conn)
    r = call.say(phrase)
    assert r["outcome"] == "order_placed" and orders_count(conn) == 1, r["reply"]
    assert stock(conn, "D007", "P001") == P001_STOCK - 10


@pytest.mark.parametrize("phrase", ["confirm now, delivery tomorrow", "haan confirm kar do, kal bhej dena", "yes confirm now. Deliver it tomorrow"])
def test_confirm_now_with_a_delivery_request_places_the_order_without_promising_a_date(conn, phrase):
    call = at_readback(conn)
    r = call.say(phrase)
    assert r["outcome"] == "order_placed" and orders_count(conn) == 1
    reply = r["reply"].lower()
    assert "delivery" in reply or "डिलीवरी" in reply                                        # the request is acknowledged ...
    assert "cannot promise" in reply or "पक्की नहीं" in reply                                # ... and no date is promised
    assert "tomorrow" not in reply.replace("delivery tomorrow", "") and "कल" not in r["reply"]
    note = [h for h in rows(conn, "handoffs") if h["kind"] == "delivery_request"]
    assert len(note) == 1 and "No delivery date was promised" in note[0]["summary"]
    assert rows(conn, "callbacks") == []


@pytest.mark.parametrize("phrase", ["confirm delivery tomorrow", "haan kal bhej do", "send it tomorrow", "confirm kar do kal bhej dena"])
def test_unclear_mix_of_confirmation_and_delivery_time_asks_instead_of_guessing(conn, phrase):
    call = at_readback(conn)
    r = call.say(phrase)
    nothing_saved(conn)
    assert r["pending"] == "order_confirm" and ("डिलीवरी" in r["reply"] or "delivery" in r["reply"].lower())
    r = call.say("haan")
    assert r["outcome"] == "order_placed" and orders_count(conn) == 1


def test_backend_refuses_a_deferred_confirmation_even_if_the_dialogue_is_bypassed(conn):
    """Direct calls to the confirmation record and to finalisation, as a buggy caller or another parser might make them."""
    call = at_readback(conn)
    s = call.session
    for phrase in DEFERRED[:7]:
        tid = sessions.add_transcript(conn, s.session_id, "retailer", phrase)
        assert actions.record_confirmation(conn, s, tid) is False, phrase
        assert orders.finalize_order(conn, s).status == "not_confirmed", phrase
        # A forged confirmation record pointing at the deferred sentence is re-checked against the stored words.
        s.confirmation = {"version": s.basket_version, "hash": s.readback["hash"], "transcript_id": tid}
        assert orders.finalize_order(conn, s).status == "not_confirmed", phrase
        s.confirmation = None
    nothing_saved(conn)


def test_llm_claiming_confirmation_for_a_deferral_cannot_create_an_order(conn):
    def model(payload):                           # a model that reads "confirm tomorrow" as a confirmation
        return {"content": [{"type": "tool_use", "name": "report_turn", "input": {"language": "en", "intents": ["confirm", "confirmed", "yes"], "confirmed": True, "yes": "strong", "items": []}}]}
    call = at_readback(conn)
    call.nlu = AnthropicNLU(transport=model)
    for phrase in DEFERRED[:7]:
        r = call.say(phrase)
        if r["ended"]:
            break
    nothing_saved(conn)


def test_confirmation_decision_explains_itself():
    d = lexicon.confirmation_decision
    assert d("confirm tomorrow").verdict == "defer" and d("kal confirm karunga").verdict == "defer"
    assert d("don't confirm yet").verdict in ("decline", "defer")
    assert d("yes, but I need to check tomorrow").verdict in ("conditional", "defer")
    assert d("haan, lekin kal").verdict in ("conditional", "defer")
    assert d("yes").verdict == "confirm" and d("confirm now, delivery tomorrow").verdict == "confirm"
    assert d("confirm now, delivery tomorrow").delivery_request
    assert d("haan theek hai shayad").verdict != "confirm" and d("blah confirm xyz").verdict == "unclear"
    assert all(d(p).reason for p in ("confirm tomorrow", "yes", "blah confirm xyz"))


# ----------------------------------------------------------------------------------------------- 2. compositional quantities
QUANTITIES = [
    ("Parachute 1 litre half a dozen", 6),
    ("half a dozen Parachute 1 litre", 6),
    ("Parachute 1 litre aadha darjan", 6),
    ("पैराशूट एक लीटर आधा दर्जन", 6),
    ("Parachute 1 litre a dozen", 12),
    ("Parachute 1 litre ek darjan", 12),
    ("Parachute 1 litre one dozen", 12),
    ("Parachute 1 litre one and a half dozen", 18),
    ("Parachute 1 litre dedh darjan", 18),
    ("पैराशूट एक लीटर डेढ़ दर्जन", 18),
    ("Parachute 1 litre two dozen", 24),
    ("Parachute 1 litre do darjan", 24),
    ("Parachute 1 litre dhai darjan", 30),
    ("Parachute 1 litre two and a half dozen", 30),
    ("Parachute 1 litre six pieces, not a dozen", 6),
    ("Parachute 1 litre not a dozen, six pieces", 6),
    ("Parachute 1 litre ek darjan nahi, chhe piece", 6),
    ("Parachute 1 litre chhe piece, ek darjan nahi", 6),
    ("Parachute 1 litre half a dozen pieces", 6),
    ("Parachute 1 litre ke aadha darjan piece de do", 6),
    ("I need half a dozen of Parachute 1 litre", 6),
    ("Parachute 1 litre saadhe teen darjan", 42),
    ("पराशूट एक लीटर देड़ दर्जन", 18),                    # the recogniser's spelling of "डेढ़ दर्जन" (found by the audio check)
    ("पैराशूट एक लीटर, एक दर्जन नहीं, छेह पीस", 6),      # "छेह": the recogniser's spelling of "छह"
    ("पेराशूट एक लीटर आधादर्जन", 6),                      # recogniser ran the two words together
    ("Parachute 1 litre 2 dozen", 24),
    ("Parachute 1 litre dozen", 12),
]


@pytest.mark.parametrize("phrase,units", QUANTITIES)
def test_dozen_arithmetic(conn, phrase, units):
    call = Call(conn)
    call.says(OPEN, phrase)
    assert call.basket == {"P003": units}, call.r["reply"]


@pytest.mark.parametrize("first,correction", [
    ("Parachute 1 litre one dozen", "no, make it half a dozen"),
    ("Parachute 1 litre one dozen", "change it from one dozen to half a dozen"),
    ("Parachute 1 litre ek darjan", "ek darjan nahi, aadha darjan kar do"),
    ("Parachute 1 litre ek darjan", "एक दर्जन की जगह आधा दर्जन कर दो"),
    ("Parachute 1 litre a dozen", "not a dozen, half a dozen"),
])
def test_correction_from_one_dozen_to_half_a_dozen(conn, first, correction):
    call = Call(conn)
    call.says(OPEN, first)
    assert call.basket == {"P003": 12}
    call.say(correction)
    assert call.basket == {"P003": 6}, call.r["reply"]


@pytest.mark.parametrize("phrase", ["Parachute 1 litre half a piece", "Parachute 1 litre dedh piece", "Parachute 1 litre six pieces a dozen", "Parachute 1 litre 5 piece 8 piece",
                                    "Parachute 1 litre xyzzy dozen", "पैराशूट एक लीटर गड़बड़ दर्जन"])        # an unknown word in front of "dozen" may be a garbled multiplier
def test_fractional_or_conflicting_quantity_asks_instead_of_guessing(conn, phrase):
    call = Call(conn)
    r = call.says(OPEN, phrase)
    assert call.basket == {}, f"guessed {call.basket}"
    assert r["pending"] == "qty" and call.session.pending["sku"] == "P003"
    assert "quantity_unclear" in call.events()
    call.say("six pieces")
    assert call.basket == {"P003": 6}


def test_converted_quantity_is_checked_against_stock_and_never_reduced_silently(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 500 ml two dozen")                    # 24 of 26 available
    assert call.basket == {"P001": 24}
    r = call.say("Parachute 500 ml three dozen")                     # 36 > 26
    assert call.basket == {"P001": 24} and r["pending"] == "stock_offer"
    assert "36" in r["reply"] and "26" in r["reply"]
    solo = Call(conn, "R023", now="2026-11-20T12:30:00")
    solo.says(OPEN, "Saffola Gold 1 litre half a dozen")
    assert solo.basket == {"P006": 6} and solo.r["basket"]["lines"][0]["line_value_paise"] == 6 * 16800


def test_quantity_correction_at_confirmation_needs_a_fresh_readback(conn):
    call = Call(conn)
    call.says(OPEN, "Parachute 1 litre one dozen", "bas itna hi")
    if call.r["pending"] == "cross_sell":
        call.say("nahi")
    first = call.r
    assert first["is_readback"] and first["readback_valid"] and "12" in first["reply"]
    r = call.say("no, make it half a dozen")
    assert call.basket == {"P003": 6} and orders_count(conn) == 0
    assert r["is_readback"] and r["utterance_id"] != first["utterance_id"] and r["basket"]["version"] > first["basket"]["version"]
    assert "6" in r["reply"] and "1968" in r["reply"] and "readback_invalidated" in call.events()
    r = call.say("haan")
    order = rows(conn, "orders")[0]
    assert r["outcome"] == "order_placed" and order["total_paise"] == 6 * 32800
    assert rows(conn, "order_lines")[0]["quantity"] == 6 and stock(conn, "D007", "P003") == 136 - 6


def test_half_a_dozen_by_voice_after_a_dozen_was_read_back(conn):
    call = Call(conn, channel="local")
    for text in (OPEN, "Parachute 1 litre one dozen", "bas itna hi"):
        call.heard(text)
    if call.r["pending"] == "cross_sell":
        call.heard("nahi")
    call.playback("completed")
    r = call.heard("half a dozen", barge_in=False)
    assert call.basket == {"P003": 6} and r["is_readback"] and not r["readback_valid"] and orders_count(conn) == 0
    call.heard("haan")                                               # before the new read-back was heard in full
    assert orders_count(conn) == 0


def test_no_combination_of_a_yes_word_and_a_deferral_is_a_confirmation():
    """4,080 combinations of a positive word with a deferral, time, condition, doubt or negation, in five word orders."""
    import itertools
    yes = ["yes", "haan", "confirm", "ok confirm", "haan ji", "हाँ", "कन्फर्म", "kar do", "place the order", "sure", "bilkul", "done", "go ahead", "theek hai confirm", "yes yes", "correct"]
    other = ["tomorrow", "kal", "कल", "later", "baad mein", "next week", "parso", "in the evening", "shaam ko", "on Monday", "after lunch", "in 2 hours", "at 5", "5 baje", "tonight",
             "I will", "karunga", "करूँगा", "let me think", "sochta hoon", "after checking", "pehle pooch leta hoon", "not yet", "abhi nahi", "but", "lekin", "if stock comes", "agar",
             "maybe", "shayad", "don't", "mat karo", "wait", "ruko", "ek minute", "hold on", "day after tomorrow", "some time", "thodi der mein", "uske baad", "phir", "next month",
             "when the owner comes", "jab malik aayega", "subah", "morning", "weekend", "do din baad", "एक घंटे बाद", "बाद में", "अगले हफ्ते"]
    accepted = []
    for y, x in itertools.product(yes, other):
        for text in (f"{y} {x}", f"{x} {y}", f"{y}, {x}", f"{x}, {y}", f"{y} {x} {y}"):
            if lexicon.is_clear_confirmation(text) or lexicon.affirmation_strength(text) == "strong":
                accepted.append(text)
    assert accepted == []


def test_a_negated_quantity_is_never_added_even_when_the_replacement_was_not_understood(conn):
    call = Call(conn)
    r = call.says(OPEN, "पैराशूट एक लीटर, एक दर्जन नहीं, गड़बड़ पीस")        # "not a dozen, <garbled> pieces"
    assert call.basket == {} and r["pending"] == "qty" and call.session.pending["sku"] == "P003"
    call.say("छह पीस")
    assert call.basket == {"P003": 6}
