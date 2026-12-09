"""Voice smoke test with a SYNTHETIC speaker, through the real browser audio path.

What this exercises (all real, no text shortcut):
  machine-generated retailer speech -> browser MediaStream -> the app's capture + energy VAD -> WAV upload ->
  server Whisper STT -> dialogue + typed backend actions -> server Piper TTS -> browser audio playback -> mic re-arms.
What it does NOT prove: a human talking into a physical microphone. That manual test is in README.md.

The simulated retailer is goal-driven, not a fixed script: it looks at the agent's open question and answers it, and
repeats itself (up to twice) if the agent did not understand. Nothing about the recogniser's output is faked.

Round 2 adds interruption scenarios on the same audio path: speaking over the read-back (barge-in), saying "yes"
before the read-back has finished, the assistant's own audio leaking into the microphone, a read-back whose audio
fails to play, a lost microphone, a page reload during the read-back, and a Marathi call. In the Marathi scenario
both the synthetic retailer and the assistant use Hindi voices reading Marathi, because no Marathi voice exists locally.

Usage (server must be running):  python scripts/voice_smoke.py [--base http://127.0.0.1:8000] [--only happy_hi,...]
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402

RETAILER_VOICES = {"hi": ("vits-piper-hi_IN-rohan-medium", "hi_IN-rohan-medium"), "en": ("vits-piper-en_US-amy-low", "en_US-amy-low")}
VOICE_FOR = {"mr": "hi"}                    # Marathi sentences are spoken by the Hindi voice (no local Marathi voice)
AGENT_VOICE = ("vits-piper-hi_IN-priyamvada-medium", "hi_IN-priyamvada-medium")     # used only to simulate echo of the assistant
SINGLE_LINE = {"verify": [("hi", "हाँ जी, बोलिए")], "discovery": [("hi", "पैराशूट का स्टॉक कम है")], "suggest_qty": [("hi", "दस पीस कर दीजिए")],
               "anything_else": [("hi", "बस इतना ही")], "cross_sell": [("hi", "नहीं, रहने दीजिए")], "order_confirm": [("hi", "हाँ, कन्फर्म कर दीजिए")]}

# Each scenario: retailer, clock, a persona (agent state -> what the retailer says, in order), and expected persisted state.
SCENARIOS = {
    "happy_hi": {
        "title": "Spoken Hindi happy path (Fixture 1)", "retailer": "R064", "now": "2026-11-20T11:00",
        "persona": {"verify": [("hi", "हाँ जी, बोलिए")], "discovery": [("hi", "पैराशूट का स्टॉक कम है")], "suggest_qty": [("hi", "दस पीस कर दीजिए")],
                    "anything_else": [("hi", "बस इतना ही")], "cross_sell": [("hi", "हाँ, दस लीटर भेज देना")], "volume_pack": [("hi", "एक लीटर वाला")],
                    "confirm_count": [("hi", "जी हाँ, सही है")], "order_confirm": [("hi", "हाँ, कन्फर्म कर दीजिए")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "3440.00", "lines": {"P001": 10, "P006": 10}, "stock": {"D007/P001": 16, "D007/P006": 9}},
    },
    "callback_hi": {
        "title": "Busy retailer asks for a callback after 5 (non-order outcome)", "retailer": "R063", "now": "2026-11-20T11:00", "override": True,
        "persona": {"verify": [("hi", "अभी बिज़ी हूँ, पाँच बजे के बाद कॉल करना")], "callback_time": [("hi", "शाम को पाँच बजे")], "callback_consent": [("hi", "जी हाँ")]},
        "expect": {"outcome": "callback_scheduled", "orders": 0, "callbacks": 1},
    },
    "switch_en": {
        "title": "Hindi to English switch, quantity changed midway, cross-sell refused (Fixture 2 retailer)", "retailer": "R023", "now": "2026-11-20T12:30",
        "persona": {"verify": [("hi", "हाँ जी, बोलिए")], "discovery": [("en", "I want ten pieces of Parachute two hundred M L")],
                    "anything_else": [("en", "Actually, make it fifteen pieces instead of ten"), ("en", "That's all")],
                    "cross_sell": [("en", "No thanks")], "order_confirm": [("en", "Yes, please place the order")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1260.00", "lines": {"P002": 15}, "stock": {"D003/P002": 119}, "language": "en"},
    },
    "optout_hi": {
        "title": "Retailer says do not call again", "retailer": "R062", "now": "2026-11-20T11:00", "override": True,
        "persona": {"verify": [("hi", "हाँ जी, बोलिए")], "discovery": [("hi", "दोबारा कॉल मत करना")]},
        "expect": {"outcome": "opted_out", "orders": 0, "opt_outs": 1},
    },
    "human_en": {
        "title": "Retailer asks for a sales representative", "retailer": "R061", "now": "2026-11-20T11:00", "override": True,
        "persona": {"verify": [("en", "Yes, go ahead")], "discovery": [("en", "I want to speak to a sales representative")]},
        "expect": {"outcome": "handoff", "orders": 0, "handoffs": 1},
    },
    "disconnect_hi": {
        "title": "Draft built by voice, then the line drops before confirmation", "retailer": "R067", "now": "2026-11-20T11:00", "override": True,
        "persona": {"verify": [("hi", "हाँ जी, बोलिए")], "discovery": [("hi", "सफोला गोल्ड दस लीटर भेज देना")], "volume_pack": [("hi", "एक लीटर वाला")],
                    "confirm_count": [("hi", "जी हाँ, सही है")], "anything_else": [("hi", "बस इतना ही")], "cross_sell": [("hi", "नहीं, रहने दीजिए")],
                    "order_confirm": [("HANGUP", "")]},
        "expect": {"outcome": "disconnected", "orders": 0},
    },
    # ---- round 2: interruption, delivery and reconnect, on the same browser audio path ----
    "barge_correction_hi": {
        "title": "Retailer talks over the read-back with a correction (barge-in)", "retailer": "R064", "now": "2026-11-20T11:00", "special": "barge_correction",
        "persona": SINGLE_LINE,
        "expect": {"outcome": "order_placed", "orders": 1, "total": "2640.00", "lines": {"P001": 15}, "stock": {"D007/P001": 11},
                   "trail": ["agent_interrupted", "readback_interrupted", "readback_delivered", "order_saved"]},
    },
    "yes_mid_readback_hi": {
        "title": "Retailer says yes halfway through the read-back: not confirmable until it is heard in full", "retailer": "R064", "now": "2026-11-20T11:00", "special": "yes_mid_readback",
        "persona": {**SINGLE_LINE, "order_confirm": [("hi", "हाँ, कन्फर्म कर दीजिए")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1760.00", "lines": {"P001": 10}, "stock": {"D007/P001": 16},
                   "trail": ["readback_interrupted", "confirmation_rejected", "readback_delivered", "order_saved"]},
    },
    "echo_leak_hi": {
        "title": "The assistant's own read-back leaks into the microphone and is not treated as the retailer", "retailer": "R064", "now": "2026-11-20T11:00", "special": "echo_leak",
        "persona": SINGLE_LINE,
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1760.00", "lines": {"P001": 10}, "stock": {"D007/P001": 16}, "trail": ["echo_discarded", "readback_delivered", "order_saved"]},
    },
    "playback_failure_hi": {
        "title": "Read-back audio fails to play: a yes is not accepted until a fresh read-back is heard", "retailer": "R064", "now": "2026-11-20T11:00", "special": "playback_failure",
        "persona": {**SINGLE_LINE, "order_confirm": [("hi", "हाँ, कन्फर्म कर दीजिए"), ("hi", "हाँ, कन्फर्म कर दीजिए")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1760.00", "lines": {"P001": 10}, "stock": {"D007/P001": 16},
                   "trail": ["readback_playback_failed", "confirmation_rejected", "readback_delivered", "order_saved"]},
    },
    "mic_lost_hi": {
        "title": "Microphone disconnects after the read-back: the draft stays a draft", "retailer": "R064", "now": "2026-11-20T11:00", "special": "mic_lost",
        "persona": {k: v for k, v in SINGLE_LINE.items() if k != "order_confirm"},
        "expect": {"outcome": "disconnected", "orders": 0, "stock": {"D007/P001": 26}},
    },
    "reload_mid_readback_hi": {
        "title": "Browser reload during the read-back, then reconnect", "retailer": "R064", "now": "2026-11-20T11:00", "special": "reload",
        "persona": SINGLE_LINE,
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1760.00", "lines": {"P001": 10}, "stock": {"D007/P001": 16},
                   "trail": ["client_reconnected", "readback_delivered", "order_saved"]},
    },
    # ---- round 3: the two transaction defects found by human testing, on the browser audio path ----
    "defer_confirm_hi": {
        "title": "Spoken 'kal confirm karunga' at the read-back: no order, no stock change, no callback without consent", "retailer": "R064", "now": "2026-11-20T11:00",
        "special": "defer", "defer_phrase": ("hi", "कल कन्फर्म करूँगा"), "decline_callback": ("hi", "नहीं, रहने दीजिए"),
        "persona": {k: v for k, v in SINGLE_LINE.items() if k != "order_confirm"},
        "expect": {"orders": 0, "callbacks": 0, "stock": {"D007/P001": 26}},
    },
    "defer_confirm_en": {
        "title": "Spoken 'I will confirm tomorrow' at the read-back: no order, no stock change, no callback without consent", "retailer": "R064", "now": "2026-11-20T11:00",
        "special": "defer", "defer_phrase": ("en", "I will confirm tomorrow."), "decline_callback": ("hi", "नहीं, रहने दीजिए"),
        "persona": {k: v for k, v in SINGLE_LINE.items() if k != "order_confirm"},
        "expect": {"orders": 0, "callbacks": 0, "stock": {"D007/P001": 26}},
    },
    "half_dozen_hi": {
        "title": "Spoken 'aadha darjan' is six units: order and stock", "retailer": "R064", "now": "2026-11-20T11:00",
        "persona": {"verify": [("hi", "हाँ जी, बोलिए")], "discovery": [("hi", "पैराशूट एक लीटर आधा दर्जन")], "qty": [("hi", "आधा दर्जन"), ("hi", "आधा दर्जन")],
                    "pack": [("hi", "एक लीटर")], "anything_else": [("hi", "बस इतना ही")], "cross_sell": [("hi", "नहीं, रहने दीजिए")], "order_confirm": [("hi", "हाँ, कन्फर्म कर दीजिए")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1968.00", "lines": {"P003": 6}, "stock": {"D007/P003": 130}},
    },
    "half_dozen_en": {
        "title": "Spoken 'half a dozen' in an English call is six units: order and stock", "retailer": "R064", "now": "2026-11-20T11:00",
        "persona": {"verify": [("en", "Yes, speaking. Please speak in English.")], "permission": [("en", "Yes, go ahead.")], "discovery": [("en", "Parachute one litre, half a dozen.")],
                    "qty": [("en", "Half a dozen."), ("en", "Half a dozen.")], "pack": [("en", "One litre.")], "anything_else": [("en", "That's all.")],
                    "cross_sell": [("en", "No, thank you.")], "order_confirm": [("en", "Yes, please place the order.")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "1968.00", "lines": {"P003": 6}, "stock": {"D007/P003": 130}, "language": "en"},
    },
    "marathi_mr": {
        "title": "Marathi call end to end (Hindi voices reading Marathi on both sides)", "retailer": "R028", "now": "2026-11-20T11:00", "override": True,
        # Phrases chosen from ones the local recogniser transcribes usably; short Marathi replies such as "नको" alone often fail (see capability table).
        "persona": {"verify": [("mr", "हो हो, बोला")], "discovery": [("mr", "सफोला गोल्ड एक लिटरचे पाच पॅक द्या")], "qty": [("mr", "पाच पॅक द्या")], "suggest_qty": [("mr", "पाच पॅक द्या")],
                    "confirm_count": [("mr", "होय, बरोबर आहे")], "anything_else": [("mr", "नाही नको")], "cross_sell": [("mr", "नाही नको")],
                    "product": [("mr", "सफोला गोल्ड एक लिटर")], "pack": [("mr", "एक लिटरचा पॅक")], "volume_pack": [("mr", "एक लिटरचा पॅक")],
                    "order_confirm": [("mr", "होय, ऑर्डर कन्फर्म करा")]},
        "expect": {"outcome": "order_placed", "orders": 1, "total": "840.00", "lines": {"P006": 5}, "stock": {"D003/P006": 162}, "language": "mr"},
    },
}


class Speaker:
    """Synthetic retailer voice (Piper). Uses different voices from the agent's so the two are distinguishable."""

    def __init__(self):
        from piper_tts import PiperVoice
        self.voices = {lang: PiperVoice.load(str(config.MODELS_DIR / d / f"{n}.onnx")) for lang, (d, n) in RETAILER_VOICES.items()}
        self.voices["agent"] = PiperVoice.load(str(config.MODELS_DIR / AGENT_VOICE[0] / f"{AGENT_VOICE[1]}.onnx"))

    def wav(self, lang: str, text: str) -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as w:
            self.voices[VOICE_FOR.get(lang, lang)].synthesize_wav(text, w)
        return buffer.getvalue()


MIC_HOOK = """
window.__testMicStream = async () => {
  const ctx = new AudioContext(); const dest = ctx.createMediaStreamDestination();
  window.__micCtx = ctx; window.__micDest = dest;
  const hum = ctx.createOscillator(), g = ctx.createGain(); g.gain.value = 0.0005; hum.connect(g); g.connect(dest); hum.start();   // faint room tone
  return dest.stream;
};
window.__speak = async (b64, gain = 1.0) => {
  const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  const buffer = await window.__micCtx.decodeAudioData(bytes.buffer);
  const src = window.__micCtx.createBufferSource(), g = window.__micCtx.createGain(); g.gain.value = gain;
  src.buffer = buffer; src.connect(g); g.connect(window.__micDest); src.start();
  return buffer.duration;
};
"""


READBACK_PLAYING = "window.__app.result && window.__app.result.is_readback && window.__app.playing && window.__app.playing.audio && window.__app.playing.audio.currentTime > {after}"
NOT_UNDERSTOOD = ("माफ़ कीजिए", "Sorry", "माफ करा")


def run_scenario(page, base: str, name: str, sc: dict, speaker: Speaker) -> dict:
    import urllib.request

    def api(path, body=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json"}, method="POST" if body is not None else "GET")
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    ctx = {"fail_audio": False, "notes": {}, "repeats": 0}
    page.route("**/utterances/*/audio", lambda route: route.abort() if ctx["fail_audio"] else route.continue_())
    api("/api/reset", {})
    api("/api/clock", {"now": sc["now"]})
    page.goto(base + "/")
    page.wait_for_function("window.__app && window.__app.retailers.length === 100", timeout=30000)
    assert page.evaluate("window.__app.mode") == "local", "local voice provider must be available for the voice smoke test"
    page.select_option("#filter", "all")
    page.click(f".ret[data-id='{sc['retailer']}']")
    page.wait_for_function("!document.getElementById('start').disabled")
    if sc.get("override"):
        page.check("#override")
    page.click("#start")
    log, persona = [], {k: list(v) for k, v in sc["persona"].items()}
    first_lang = next(iter(sc["persona"].values()))[0][0]
    persona.setdefault("permission", [(first_lang, {"en": "Yes, go ahead", "mr": "हो हो, बोला"}.get(first_lang, "हाँ जी, बोलिए"))])
    special = sc.get("special")
    page.wait_for_function("window.__app.result && window.__app.turns >= 1", timeout=30000)
    sid = page.evaluate("window.__app.session")

    def say(lang, text, state, gain=1.0, voice=None):
        turns = page.evaluate("window.__app.turns")
        started = time.time()
        duration = page.evaluate("([b64, gain]) => window.__speak(b64, gain)", [base64.b64encode(speaker.wav(voice or lang, text)).decode(), gain])
        page.wait_for_function(f"window.__app.turns > {turns}", timeout=120000)
        after, heard = page.evaluate("window.__app.result"), page.evaluate("window.__app.lastHeard")
        entry = {"state": state, "said_lang": lang, "said": text, "audio_s": round(duration, 1), "heard": heard.get("text"), "heard_lang": heard.get("language"),
                 "stt_s": heard.get("stt_seconds"), "turn_s": round(time.time() - started, 1), "agent": after["reply"], "agent_lang": after["language"],
                 "flags": [k for k in ("echo", "stale", "duplicate", "not_understood") if after.get(k)]}
        log.append(entry)
        return after

    def drive(stop_at_readback: float | None = None) -> str:
        """Goal-driven retailer. Returns 'ended', 'readback' (stopped while the read-back is playing) or 'stuck'."""
        repeats, last_state, reuse = 0, None, {"n": 0, "yes": 0}
        for _ in range(24):
            wait = "window.__app.result.ended || window.__app.micState === 'listening'"
            if stop_at_readback is not None:
                wait += " || (" + READBACK_PLAYING.format(after=stop_at_readback) + ")"
            page.wait_for_function(wait, timeout=120000)
            result = page.evaluate("window.__app.result")
            if result["ended"]:
                return "ended"
            if stop_at_readback is not None and page.evaluate(READBACK_PLAYING.format(after=stop_at_readback)):
                return "readback"
            state = result["pending"] or result["phase"]
            queue = persona.get(state) or []
            not_understood = any(marker in (result["reply"] or "") for marker in NOT_UNDERSTOOD)
            if (state == last_state or not queue) and log and not_understood and repeats < 2 and log[-1].get("said_lang"):
                lang, text = log[-1]["said_lang"], log[-1]["said"]          # not understood: say it again, as a person would
                repeats += 1
                ctx["repeats"] += 1
            elif queue:
                lang, text = queue.pop(0)
                repeats = 0
            elif state == "anything_else" and sc["persona"].get("anything_else") and reuse["n"] < 2:
                lang, text = sc["persona"]["anything_else"][-1]            # asked "anything else?" again after a correction: same answer
                reuse["n"] += 1
                repeats = 0
            elif state == "order_confirm" and sc["persona"].get("order_confirm") and reuse["yes"] < 2:
                # The assistant did not accept the first answer as a clear yes and asked again ("please say yes or no"): a person says yes.
                # They repeat their confirmation in full (a clipped one-word "yes" from a synthetic voice is poorly recognised).
                lang, text = sc["persona"]["order_confirm"][-1]
                if reuse["yes"] == 1:
                    text = {"en": "Yes, confirm the order.", "mr": "होय, ऑर्डर कन्फर्म करा"}.get(lang, "हाँ जी, कन्फर्म कर दीजिए")
                reuse["yes"] += 1
                ctx["repeats"] += 1
                repeats = 0
            else:
                log.append({"error": f"persona has nothing to say for agent state {state!r}", "agent": result["reply"]})
                return "stuck"
            last_state = state
            if lang == "HANGUP":
                page.click("#hangup")
                page.wait_for_function("window.__app.result.ended", timeout=20000)
                log.append({"state": state, "said": "(retailer hangs up)", "said_lang": "", "heard": "", "agent": ""})
                return "ended"
            if special == "playback_failure" and state == "cross_sell":
                ctx["fail_audio"] = True                                     # the next agent utterance (the read-back) cannot be fetched
            say(lang, text, state)
            if ctx["fail_audio"]:
                page.wait_for_function("window.__app.micState === 'listening'", timeout=60000)
                ctx["fail_audio"] = False
                ctx["notes"]["readback_state_after_failed_audio"] = page.evaluate("window.__app.result.readback")
        return "stuck"

    def note(text):
        log.append({"state": "(test step)", "said": text, "said_lang": "", "heard": "", "agent": ""})

    if special in ("barge_correction", "yes_mid_readback", "echo_leak", "reload"):
        reached = drive(stop_at_readback={"barge_correction": 2.5, "yes_mid_readback": 4.0, "echo_leak": 0.3, "reload": 2.0}[special])
        assert reached == "readback", f"did not reach a playing read-back ({reached})"
        readback = page.evaluate("window.__app.result")
        ctx["notes"]["first_readback_utterance"] = readback["utterance_id"]
        if special == "barge_correction":
            note("retailer starts talking while the read-back is still playing")
            after = say("hi", "नहीं, पंद्रह कर दीजिए", "order_confirm (agent still speaking)")
            ctx["notes"]["orders_right_after_interruption"] = len(api("/api/state")["orders"])
            for attempt in range(2):                                   # correction misheard: say it again more fully, as a person would
                if {l["sku_id"]: l["quantity"] for l in after["basket"]["lines"]} == {"P001": 15} or after["ended"]:
                    break
                page.wait_for_function("window.__app.result.ended || window.__app.micState === 'listening'", timeout=120000)
                note("the correction was not understood; the retailer repeats it")
                ctx["repeats"] += 1
                after = say("hi", "पैराशूट पंद्रह पीस कर दीजिए", after["pending"] or after["phase"])
            ctx["notes"]["basket_after_interruption"] = {l["sku_id"]: l["quantity"] for l in after["basket"]["lines"]}
        elif special == "yes_mid_readback":
            note("retailer says yes about four seconds into the read-back, before the total has been spoken")
            say("hi", "हाँ, कन्फर्म कर दीजिए", "order_confirm (agent still speaking)")
            ctx["notes"]["orders_right_after_early_yes"] = len(api("/api/state")["orders"])
        elif special == "echo_leak":
            note("the assistant's own read-back is fed into the microphone while it plays (loudspeaker echo)")
            rows_before = sum(1 for t in api(f"/api/calls/{sid}")["transcript"] if t["speaker"] == "retailer")
            after = say("hi", readback["reply"], "order_confirm (echo of the assistant)", gain=0.8, voice="agent")
            ctx["notes"]["echo_flag_on_turn"] = bool(after.get("echo"))
            detail = api(f"/api/calls/{sid}")
            ctx["notes"]["retailer_turns_added_by_echo"] = sum(1 for t in detail["transcript"] if t["speaker"] == "retailer") - rows_before
            ctx["notes"]["orders_right_after_echo"] = len(api("/api/state")["orders"])
            ctx["notes"]["basket_after_echo"] = {l["sku_id"]: l["quantity"] for l in after["basket"]["lines"]}
        elif special == "reload":
            note("the browser page is reloaded while the read-back is playing")
            page.reload()
            page.wait_for_function("window.__app && window.__app.retailers.length === 100", timeout=30000)
            page.wait_for_selector("#resumeBtn", state="visible", timeout=15000)
            ctx["notes"]["orders_right_after_reload"] = len(api("/api/state")["orders"])
            ctx["notes"]["readback_delivered_before_reload"] = bool(api(f"/api/calls/{sid}")["session"]["readback"]["delivered"])
            page.click("#resumeBtn")
            page.wait_for_function("window.__app.result && window.__app.turns >= 1", timeout=30000)
            ctx["notes"]["new_readback_after_reconnect"] = page.evaluate("window.__app.result.utterance_id") != readback["utterance_id"]
        drive()
    elif special == "defer":
        drive()                                           # persona has no confirmation line: it stops at the delivered read-back
        log[:] = [e for e in log if "error" not in e]
        ctx["notes"]["readback_delivered"] = bool(page.evaluate("window.__app.result.readback_valid"))
        note("retailer defers instead of confirming")
        after = say(*sc["defer_phrase"], "order_confirm")
        state_now = api("/api/state")
        ctx["notes"]["after_deferral"] = {"orders": len(state_now["orders"]), "callbacks": len(state_now["callbacks"]), "reply": after["reply"], "pending": after["pending"], "ended": after["ended"]}
        if not after["ended"]:
            page.wait_for_function("window.__app.result.ended || window.__app.micState === 'listening'", timeout=120000)
            note("retailer declines the callback offer / gives no confirmation")
            after = say(*sc["decline_callback"], after["pending"] or after["phase"])
        if not page.evaluate("window.__app.result.ended"):
            page.wait_for_function("window.__app.result.ended || window.__app.micState === 'listening'", timeout=120000)
            page.click("#hangup")
            page.wait_for_function("window.__app.result.ended", timeout=20000)
    elif special == "mic_lost":
        drive()                                           # persona has no confirmation line, so it stops at the delivered read-back
        log[:] = [e for e in log if "error" not in e]
        ctx["notes"]["readback_delivered"] = bool(page.evaluate("window.__app.result.readback_valid"))
        note("microphone is disconnected after the complete read-back was heard")
        page.evaluate("window.__micLost()")
        time.sleep(3)
        ctx["notes"]["call_still_open_after_mic_loss"] = not page.evaluate("window.__app.result.ended")
        ctx["notes"]["orders_after_mic_loss"] = len(api("/api/state")["orders"])
        ctx["notes"]["mic_loss_message_shown"] = "Microphone disconnected" in page.inner_text("#transcript")
        page.click("#hangup")
        page.wait_for_function("window.__app.result.ended", timeout=20000)
    else:
        drive()
        if special == "playback_failure":
            ctx["notes"]["orders_when_audio_failed"] = 0 if ctx["notes"].get("readback_state_after_failed_audio", {}).get("delivery") == "failed" else None

    final = page.evaluate("window.__app.result")
    played = [e for e in page.evaluate("window.__app.events") if e[0] == "tts"]
    state = api("/api/state")
    trail = [e["kind"] for e in api(f"/api/calls/{sid}")["events"]]
    checks, exp = {}, sc["expect"]
    if "outcome" in exp:
        checks["outcome"] = (final.get("outcome"), exp["outcome"])
    checks["orders"] = (len(state["orders"]), exp["orders"])
    if "total" in exp:
        order = state["orders"][0] if state["orders"] else {}
        checks["total"] = (order.get("total_value"), exp["total"])
        checks["lines"] = ({l["sku_id"]: l["quantity"] for l in order.get("lines", [])}, exp["lines"])
        checks["confirmation_status"] = (order.get("confirmation_status"), "confirmed")
    for key in ("callbacks", "handoffs", "opt_outs"):
        if key in exp:
            checks[key] = (len(state[key]), exp[key])
    for where, units in exp.get("stock", {}).items():
        dist, sku = where.split("/")
        inv = {i["sku_id"]: i["available_units"] for i in api(f"/api/inventory/{dist}")["inventory"]}
        checks[f"stock {where}"] = (inv[sku], units)
    if "language" in exp:
        checks["final language"] = (final["language"], exp["language"])
    for kind in exp.get("trail", []):
        checks[f"decision trail has {kind}"] = (kind in trail, True)
    if "trail" in exp and exp["trail"][-2:] == ["readback_delivered", "order_saved"]:
        checks["order saved only after a delivered read-back"] = ("readback_delivered" in trail and "order_saved" in trail and
                                                                   max(i for i, k in enumerate(trail) if k == "readback_delivered") < trail.index("order_saved"), True)
    n = ctx["notes"]
    if special == "barge_correction":
        checks["assistant audio stopped by the retailer's voice"] = (any(e[1] == "barged" for e in played), True)
        checks["basket after spoken correction"] = (n.get("basket_after_interruption"), {"P001": 15})
        checks["no order at the moment of interruption"] = (n.get("orders_right_after_interruption"), 0)
    if special == "yes_mid_readback":
        checks["assistant audio stopped by the retailer's voice"] = (any(e[1] == "barged" for e in played), True)
        checks["no order from a yes over an unfinished read-back"] = (n.get("orders_right_after_early_yes"), 0)
    if special == "echo_leak":
        checks["echo turn flagged by the server"] = (n.get("echo_flag_on_turn"), True)
        checks["echo added no retailer turn"] = (n.get("retailer_turns_added_by_echo"), 0)
        checks["no order from echo"] = (n.get("orders_right_after_echo"), 0)
        checks["basket unchanged by echo"] = (n.get("basket_after_echo"), {"P001": 10})
    if special == "playback_failure":
        checks["read-back marked failed when its audio could not be fetched"] = ((n.get("readback_state_after_failed_audio") or {}).get("delivery"), "failed")
        checks["failed read-back not confirmable"] = ((n.get("readback_state_after_failed_audio") or {}).get("delivered"), False)
    if special == "defer":
        a = n.get("after_deferral") or {}
        checks["read-back had been delivered in full before the deferral"] = (n.get("readback_delivered"), True)
        checks["no order right after the deferral"] = (a.get("orders"), 0)
        checks["no callback scheduled without consent"] = (a.get("callbacks"), 0)
        checks["reply does not announce an order"] = ("दर्ज हो गया" in (a.get("reply") or "") or "has been placed" in (a.get("reply") or ""), False)
        checks["call did not end as an order"] = (final.get("outcome") != "order_placed", True)
        checks["no order lines saved"] = (len(state["orders"]), 0)
    if special == "mic_lost":
        checks["read-back had been delivered"] = (n.get("readback_delivered"), True)
        checks["call stays open, nothing auto-confirmed"] = (n.get("call_still_open_after_mic_loss"), True)
        checks["no order after microphone loss"] = (n.get("orders_after_mic_loss"), 0)
        checks["evaluator told about the lost microphone"] = (n.get("mic_loss_message_shown"), True)
    if special == "reload":
        checks["no order at reload"] = (n.get("orders_right_after_reload"), 0)
        checks["interrupted read-back was not delivered"] = (n.get("readback_delivered_before_reload"), False)
        checks["fresh read-back after reconnect"] = (n.get("new_readback_after_reconnect"), True)
    checks["agent audio clips played in browser"] = (sum(1 for e in played if e[1] == "completed") >= 1, True)
    passed = all(got == want for got, want in checks.values()) and not any("error" in entry for entry in log)
    return {"scenario": name, "title": sc["title"], "retailer": sc["retailer"], "passed": passed, "repeats": ctx["repeats"], "final_outcome": final.get("outcome"), "turns": log,
            "checks": {k: {"got": g, "want": w, "ok": g == w} for k, (g, w) in checks.items()},
            "agent_audio": [{"status": e[1], "utterance": e[2], "played_ms": e[3], "duration_ms": e[4]} for e in played],
            "decision_trail": trail, "order": state["orders"][0] if state["orders"] else None,
            "tasks": {k: state[k] for k in ("callbacks", "handoffs", "opt_outs") if state[k]}}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--only", default="")
    parser.add_argument("--out", default=str(ROOT / "docs" / "evidence" / "voice_smoke_synthetic.json"))
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    speaker = Speaker()
    names = [n for n in (args.only.split(",") if args.only else SCENARIOS) if n]
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        for name in names:
            page = browser.new_page()
            page.add_init_script(MIC_HOOK)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            try:
                result = run_scenario(page, args.base, name, SCENARIOS[name], speaker)
            except Exception as exc:  # noqa: BLE001
                result = {"scenario": name, "title": SCENARIOS[name]["title"], "passed": False, "error": f"{type(exc).__name__}: {exc}", "turns": [], "checks": {}}
                try:                                         # what the page was doing when the scenario stopped
                    result["page_state"] = page.evaluate("({mic: window.__app.micState, phase: window.__app.result && window.__app.result.phase, pending: window.__app.result && window.__app.result.pending,"
                                                         " reply: window.__app.result && window.__app.result.reply, heard: window.__app.lastHeard, events: window.__app.events.slice(-10),"
                                                         " transcript: document.getElementById('transcript').innerText.slice(-900)})")
                except Exception:  # noqa: BLE001
                    pass
            result["page_errors"] = errors
            results.append(result)
            page.close()
            first_try = result.get("repeats", 0) == 0
            print(f"\n=== {name}: {'PASS' if result['passed'] else 'FAIL'}{'' if first_try or not result['passed'] else ' (after ' + str(result['repeats']) + ' repeated utterance(s))'} — {result['title']}")
            for t in result.get("turns", []):
                if "error" in t:
                    print("   !!", t["error"])
                    continue
                if t.get("state") == "(test step)":
                    print("   --", t["said"])
                    continue
                print(f"   retailer says [{t['said_lang']}] {t['said'][:70]!r} -> heard {t.get('heard')!r} ({t.get('heard_lang')}, STT {t.get('stt_s')}s, turn {t.get('turn_s')}s) {t.get('flags') or ''}")
                print(f"   agent [{t.get('agent_lang')}]: {t['agent']}")
            for k, c in result.get("checks", {}).items():
                print(f"   check {k}: got {c['got']} want {c['want']} -> {'ok' if c['ok'] else 'MISMATCH'}")
            if result.get("error"):
                print("   ERROR", result["error"])
                print("   page state:", json.dumps(result.get("page_state"), ensure_ascii=False)[:1800])
        browser.close()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"kind": "synthetic-speaker voice smoke through the browser audio path (not a human microphone test)", "results": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} scenarios passed. Log: {args.out}")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
