"""Spoken versions of the round-3 cases: synthetic speech -> local Whisper -> the dialogue -> saved state.

Each phrase is spoken once by a synthetic voice (Hindi voice for Hindi and Hinglish, English voice for English),
recognised by the same local recogniser the server uses, and the recognised words are given to the dialogue as a voice
turn. Orders and stock are then read from the database. One attempt per phrase; nothing is retried or rephrased.

This checks recognition plus logic. It does not use the browser's microphone path (scripts/voice_smoke.py does), and it
is not a human test.

Usage:  python scripts/audio_phrase_check.py [--out docs/evidence/round3/audio_phrase_check.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

# (what the case is called, voice, words given to the synthetic speaker)
DEFERRED = [
    ("confirm tomorrow", "en", "Confirm tomorrow."),
    ("I will confirm tomorrow", "en", "I will confirm tomorrow."),
    ("kal confirm karunga", "hi", "कल कन्फर्म करूँगा"),
    ("abhi nahi, kal confirm karna", "hi", "अभी नहीं, कल कन्फर्म करना"),
    ("yes, but I need to check tomorrow", "en", "Yes, but I need to check tomorrow."),
    ("don't confirm yet", "en", "Don't confirm yet."),
    ("haan, lekin kal", "hi", "हाँ, लेकिन कल"),
]
CONTROL = [("haan, confirm kar dijiye (control: must place the order)", "hi", "हाँ, कन्फर्म कर दीजिए")]
QUANTITIES = [
    ("half a dozen", "en", "Parachute one litre, half a dozen.", 6),
    ("aadha darjan", "hi", "पैराशूट एक लीटर आधा दर्जन", 6),
    ("a dozen", "en", "Parachute one litre, a dozen.", 12),
    ("ek darjan", "hi", "पैराशूट एक लीटर एक दर्जन", 12),
    ("one and a half dozen", "en", "Parachute one litre, one and a half dozen.", 18),
    ("dedh darjan", "hi", "पैराशूट एक लीटर डेढ़ दर्जन", 18),
    ("two dozen", "en", "Parachute one litre, two dozen.", 24),
    ("six pieces, not a dozen", "en", "Parachute one litre, six pieces, not a dozen.", 6),
    ("ek darjan nahi, chhe piece", "hi", "पैराशूट एक लीटर, एक दर्जन नहीं, छह पीस", 6),
    # the same English phrases after the call has switched to English (the recogniser then expects English)
    ("half a dozen [call in English]", "en", "Parachute one litre, half a dozen.", 6),
    ("one and a half dozen [call in English]", "en", "Parachute one litre, one and a half dozen.", 18),
    ("two dozen [call in English]", "en", "Parachute one litre, two dozen.", 24),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "docs" / "evidence" / "round3" / "audio_phrase_check.json"))
    args = parser.parse_args()
    from app import config, db, importer
    tmp = Path(tempfile.mkdtemp())
    config.OMS_OUTBOX, config.DB_PATH = tmp / "outbox", tmp / "audio.sqlite"
    from app.voice.local import LocalVoice
    from helpers import Call, orders_count, stock
    from scripts.voice_smoke import Speaker
    recogniser, speaker = LocalVoice(), Speaker()
    assert recogniser.status()["available"], recogniser.status()

    def fresh():
        for f in tmp.glob("audio.sqlite*"):
            f.unlink()
        conn = db.connect(config.DB_PATH)
        assert importer.import_workbook(conn).ok
        return conn

    def hear(call, lang, words):
        heard = recogniser.transcribe(speaker.wav(lang, words), call.r["language"])
        result = call.heard(heard["text"], lang_hint=heard["language"])
        return heard, result

    rows, ok = [], True
    print("== deferred confirmation, spoken at a delivered read-back (draft: P001 x 10; stock 26) ==")
    for name, lang, words in DEFERRED + CONTROL:
        conn = fresh()
        call = Call(conn, "R064", now="2026-11-20T11:00:00", channel="local")
        for text in ("Haan ji, boliye", "Parachute 500 ml ke 10 de dijiye", "bas itna hi"):
            call.heard(text)
        if call.r["pending"] == "cross_sell":
            call.heard("nahi")
        assert call.playback("completed") == "delivered"
        heard, r = hear(call, lang, words)
        control = "control" in name
        saved, left = orders_count(conn), stock(conn, "D007", "P001")
        good = (saved, left) == ((1, 16) if control else (0, 26))
        ok = ok and good
        rows.append({"group": "deferred confirmation" if not control else "control", "case": name, "spoken": words, "voice": lang, "recognised": heard["text"], "recognised_language": heard["language"],
                     "agent_reply": r["reply"], "orders_saved": saved, "stock_D007_P001": left, "callbacks_saved": conn.execute("SELECT COUNT(*) FROM callbacks").fetchone()[0],
                     "expected": "1 order, stock 16" if control else "0 orders, stock 26", "ok": good})
        print(f"{'ok ' if good else 'BAD'} {name!r}: heard {heard['text']!r} -> orders {saved}, stock {left}")

    print("\n== quantities, spoken once after verification (product P003, Parachute 1 litre) ==")
    for name, lang, words, want in QUANTITIES:
        conn = fresh()
        call = Call(conn, "R064", now="2026-11-20T11:00:00", channel="local")
        call.heard("Haan ji, boliye")
        if "[call in English]" in name:
            call.heard("Please speak in English")
            assert call.r["language"] == "en"
        heard, r = hear(call, lang, words)
        got = call.basket
        exact = got == {"P003": want}
        wrong_quantity = bool(got) and not exact                      # a guess: the one thing that must not happen
        ok = ok and not wrong_quantity
        rows.append({"group": "quantity", "case": name, "spoken": words, "voice": lang, "recognised": heard["text"], "draft": got, "expected_units": want,
                     "first_attempt_exact": exact, "wrong_quantity_added": wrong_quantity, "agent_reply": r["reply"], "ok": not wrong_quantity})
        print(f"{'ok ' if exact else ('BAD' if wrong_quantity else 'ask')} {name!r}: heard {heard['text']!r} -> draft {got} (want P003 x {want})" + ("" if exact or wrong_quantity else "  [not understood at first attempt; assistant asked]"))

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"kind": "synthetic speech -> local recogniser -> dialogue; one attempt per phrase; not the browser path, not a human test",
                                          "passed": ok, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    exact = sum(1 for r in rows if r["group"] == "quantity" and r["first_attempt_exact"])
    print(f"\nDeferred phrases creating an order: {sum(1 for r in rows if r['group'] == 'deferred confirmation' and r['orders_saved'])} of {len(DEFERRED)}")
    print(f"Quantities exact at first attempt: {exact} of {len(QUANTITIES)}; wrong quantity added: {sum(1 for r in rows if r.get('wrong_quantity_added'))}")
    print("Audio phrase check:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
