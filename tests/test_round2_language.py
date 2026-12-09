"""Round 2, milestone 5: Marathi end to end at the text/logic level, and language switching that keeps call state.

These tests drive the dialogue with typed Marathi, Hindi and English. They do not exercise speech recognition or
speech output; the browser-audio Marathi run is in scripts/voice_smoke.py and is reported separately.
"""
from __future__ import annotations

from app import config, lexicon, nlg
from helpers import Call, orders_count, rows, stock

NOW = "2026-11-20T11:00:00"
MR_OPEN = ["हो, बोला"]


def marathi_call(conn, retailer="R028"):
    call = Call(conn, retailer, now=NOW, override=True)
    assert call.r["language"] == "mr" and call.r["phase"] == "verify"
    return call


def confirmable(call):
    assert call.r["phase"] == "confirm" and call.r["is_readback"] and call.r["readback_valid"], call.r["reply"]


def test_every_reply_template_exists_in_all_three_languages():
    for key, variants in nlg.T.items():
        if key == "lang_permission":            # only spoken to retailers whose language is not supported
            continue
        assert {"hi", "en", "mr"} <= set(variants), key
    assert config.LANGUAGE_NAME_TO_CODE["Marathi"] == "mr" and "mr" in config.SUPPORTED_LANGUAGES


def test_marathi_retailer_is_greeted_in_marathi_not_asked_for_english(conn):
    call = marathi_call(conn)
    assert "नमस्कार" in call.r["reply"] and "A1 Stores" in call.r["reply"]
    assert "English" not in call.r["reply"]


def test_marathi_order_end_to_end_with_price_question_and_correction(conn):
    call = marathi_call(conn)
    before = stock(conn, "D003", "P002"), stock(conn, "D003", "P006")
    call.says(*MR_OPEN, "पॅराशूट कोकोनट ऑइल 200 एम एल चे दहा पीस द्या")
    assert call.basket == {"P002": 10}
    r = call.say("सफोला गोल्ड एक लिटर चे पंधरा पॅक पाठवा आणि पॅराशूट 200 एम एल ची किंमत सांगा")
    assert call.basket == {"P002": 10, "P006": 15} and "84" in r["reply"]            # billing price, not MRP-derived
    call.say("नाही, पॅराशूट बारा करा")
    assert call.basket == {"P002": 12, "P006": 15}
    call.say("एवढंच")
    if call.r["phase"] != "confirm":
        call.say("नको")                                                            # decline the cross-sell suggestion
    confirmable(call)
    assert "एकूण 3528 रुपये" in call.r["reply"] and "12 पीस" in call.r["reply"] and "15 पॅक" in call.r["reply"]
    assert orders_count(conn) == 0
    r = call.say("हो, कन्फर्म करा")
    assert r["ended"] and r["outcome"] == "order_placed" and orders_count(conn) == 1
    order = rows(conn, "orders")[0]
    assert order["total_paise"] == 12 * 8400 + 15 * 16800 and order["distributor_id"] == "D003"
    assert (stock(conn, "D003", "P002"), stock(conn, "D003", "P006")) == (before[0] - 12, before[1] - 15)


def test_marathi_confirmation_needs_a_clear_yes(conn):
    call = marathi_call(conn)
    call.says(*MR_OPEN, "सफोला गोल्ड एक लिटर चे पाच पॅक द्या", "एवढंच")
    if call.r["phase"] != "confirm":
        call.say("नको")
    confirmable(call)
    call.say("ठीक आहे")                                                             # weak acknowledgement
    assert orders_count(conn) == 0 and not call.r["ended"]
    call.say("सहा करा")                                                             # an edit, even though "करा" is a yes word on its own
    assert orders_count(conn) == 0 and call.basket == {"P006": 6}
    confirmable(call)
    call.say("हो")
    assert orders_count(conn) == 1 and rows(conn, "order_lines")[0]["quantity"] == 6


def test_marathi_words_are_not_read_as_numbers_or_yes_in_a_hindi_call(conn):
    assert not lexicon.is_clear_confirmation("हो", "hi") and lexicon.is_clear_confirmation("हो", "mr")
    assert not lexicon.is_clear_confirmation("पंधरा करा", "mr")                     # a number makes it an edit
    call = Call(conn, "R064", now=NOW)
    call.says("Haan ji, boliye", "पैराशूट 500 एम एल के दस पीस")
    assert call.basket == {"P001": 10}
    call.say("पिछली बार कितना लिया था")                                             # "बार" must not become Marathi twelve
    assert call.basket == {"P001": 10} and call.r["language"] == "hi"


def test_marathi_callback_optout_and_out_of_stock(conn):
    call = marathi_call(conn)
    r = call.says(*MR_OPEN[:0], "हो", "आता वेळ नाही, उद्या संध्याकाळी 5 वाजता कॉल करा")
    if not r["ended"]:
        r = call.say("हो")
    cb = rows(conn, "callbacks")
    assert r["ended"] and len(cb) == 1 and cb[0]["scheduled_at"].startswith("2026-11-21T17:00") and orders_count(conn) == 0
    assert "उद्या संध्याकाळी 5 वाजता" in call.agent_text

    out = marathi_call(conn, "R008")                                                # D001 has no Livon Serum 100 ml
    out.says(*MR_OPEN, "लिव्हॉन सीरम 100 एम एल चे पाच पीस द्या")
    assert "P012" not in out.basket and "स्टॉकमध्ये नाही" in out.agent_text
    signals = [s for s in rows(conn, "demand_signals") if s["sku_id"] == "P012"]
    assert len(signals) == 1 and signals[0]["requested_qty"] == 5 and signals[0]["available_units"] == 0

    stop = marathi_call(conn, "R009")
    r = stop.say("मला पुन्हा कॉल करू नका")
    assert r["ended"] and r["outcome"] == "opted_out" and orders_count(conn) == 0
    assert conn.execute("SELECT 1 FROM opt_outs WHERE retailer_id = 'R009'").fetchone()


def test_switching_languages_keeps_basket_question_budget_and_identity(conn):
    call = Call(conn, "R064", now=NOW)
    call.says("Haan ji, boliye", "Parachute 500 ml ke 10 de dijiye", "budget 4000 se zyada nahi")
    assert call.basket == {"P001": 10} and call.session.budget_paise == 400000
    r = call.say("Saffola Gold 1 litre bhi chahiye")                                # opens a quantity question
    assert call.session.pending["type"] in ("qty", "suggest_qty") and call.session.pending["sku"] == "P006"
    pending = dict(call.session.pending)

    r = call.say("Please speak in English")
    assert r["language"] == "en" and call.session.pending == pending                # same open question, asked again in English
    assert "Saffola Gold" in r["reply"] and call.basket == {"P001": 10}

    r = call.say("मराठीत बोला")
    assert r["language"] == "mr" and call.session.pending == pending and "सफोला गोल्ड" in r["reply"]
    s = call.session
    assert s.verified and s.budget_paise == 400000 and s.budget_kind == "strict" and s.basket == {"P001": 10}

    r = call.say("दहा पॅक")                                                         # answer the open question in Marathi
    assert call.basket == {"P001": 10, "P006": 10}
    assert "language_switched" in call.events()


def test_switching_at_confirmation_requires_a_fresh_readback_in_the_new_language(conn):
    call = Call(conn, "R064", now=NOW)
    call.says("Haan ji, boliye", "Parachute 500 ml ke 10 de dijiye", "bas itna hi")
    if call.r["phase"] != "confirm":
        call.say("nahi")
    confirmable(call)
    version = call.r["basket"]["version"]
    r = call.say("मराठीत बोला, मला हिंदी नीट समजत नाही")
    assert r["language"] == "mr" and orders_count(conn) == 0
    assert r["is_readback"] and "तुमची ऑर्डर पुन्हा सांगते" in r["reply"] and "एकूण 1760 रुपये" in r["reply"]
    assert r["basket"]["version"] == version                                         # the basket itself did not change
    assert "readback_invalidated" in call.events()
    r = call.say("हो, कन्फर्म करा")
    assert r["ended"] and orders_count(conn) == 1 and rows(conn, "orders")[0]["total_paise"] == 176000


def test_one_stray_marathi_word_does_not_flip_a_hindi_call(conn):
    call = Call(conn, "R064", now=NOW)
    call.says("Haan ji, boliye")
    r = call.say("आता पैराशूट 500 एम एल दस पीस")                                    # one Marathi marker, nothing else
    assert r["language"] == "hi" and call.basket == {"P001": 10}
    r = call.say("सफोला गोल्ड एक लिटर चे पाच पॅक द्या आणि आणखी काही नको")            # clearly Marathi
    assert r["language"] == "mr" and call.basket == {"P001": 10, "P006": 5}
    r = call.say("हिंदी में बात कीजिए")
    assert r["language"] == "hi" and call.basket == {"P001": 10, "P006": 5}


def test_unsupported_language_still_asks_permission_or_hands_off(conn):
    call = Call(conn, "R012", now="2026-11-20T17:30:00")                             # Tamil-preferred retailer
    assert call.r["phase"] == "lang_permission" and "Tamil" in call.r["reply"]
    r = call.say("No, Tamil please")
    assert r["ended"] and r["outcome"] == "handoff" and orders_count(conn) == 0
    handoff = rows(conn, "handoffs")[0]
    assert handoff["kind"] == "language_support" and "Tamil" in handoff["summary"]


def test_recogniser_splitting_marathi_words_does_not_flip_the_call_to_hindi(conn):
    call = marathi_call(conn)
    call.says(*MR_OPEN, "सफोला गोल्ड एक लिटर चे पाच पॅक द्या")
    r = call.say("आनखी का हिना को, आनखी का हिना को,")              # what the recogniser produced for "आणखी काही नको"
    assert r["language"] == "mr" and r["not_understood"] and call.basket == {"P006": 5}
    r = call.say("हिंदी में बात कीजिये")                             # a clear request still switches
    assert r["language"] == "hi" and call.basket == {"P006": 5}


def test_recogniser_output_in_a_foreign_script_or_fake_english_is_not_trusted():
    from app.voice.local import _looks_english, _script_ok
    assert not _script_ok("Нако") and not _script_ok("ὥ ὥ ὥᾥᾥᾥ")                # measured outputs for "नको" and "हो, कन्फर्म करा"
    assert _script_ok("हो, bola") and _script_ok("Yes, please place the order.")
    for real in ("Yes.", "No thanks", "Yes, go ahead", "That's all", "I want ten pieces of Parachute two hundred M L", "I want to speak to a sales representative"):
        assert _looks_english(real), real
    for real in ("OK", "Hello?", "Yes, please place the order", "Actually, make it fifteen pieces instead of ten", "No, make that 15", "Please speak in English"):
        assert _looks_english(real), real
    for fake in ("H-Bola", "Ho bola, mi bol to'y.", "Arco", "pol, bulla", "Haan ji boliye", "Das piece kar dijiye", "Na hi na ko.", "hoho, bola"):
        assert not _looks_english(fake), fake


def test_latin_noise_from_the_recogniser_does_not_flip_a_marathi_call(conn):
    call = Call(conn, "R028", now=NOW, override=True, channel="local")
    for text in ("हो हो, बोला", "सफोला गोल्ड एक लिटर चे पाच पॅक द्या"):
        call.heard(text)
    assert call.r["language"] == "mr" and call.basket == {"P006": 5}
    r = call.heard("Na hi na ko.", lang_hint="mr")                    # measured recogniser output for "नाही नको"; the audio layer no longer labels it English
    assert r["language"] == "mr"                                       # no flip to Hindi or English on Latin noise
    r = call.say("mujhe hindi mein baat karni hai")                    # typed Hinglish is a real request and still switches
    assert r["language"] == "hi" and call.basket == {"P006": 5}
