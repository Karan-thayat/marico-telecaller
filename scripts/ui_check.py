"""Automated check of the evaluator page's round-2 controls (not a human test).

Covers: Test-voice panel (microphone check, speaker check, one-sentence recognition check, readiness list), decision
trail tab, budget line, "Stop speaking / Correct order", the downloadable text-only test record, and - against a
second server started with NLU_PROVIDER=anthropic and no key - the "LLM not used" warning.

The microphone is a synthetic MediaStream, so the device checks prove the page logic, not a physical microphone.

Usage:  python scripts/ui_check.py [--base http://127.0.0.1:8000] [--llm-base http://127.0.0.1:8011]
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.voice_smoke import MIC_HOOK, Speaker  # noqa: E402

OUT = ROOT / "docs" / "evidence" / "latest_ui_check"   # not round2: a re-run must not overwrite delivered evidence
HAPPY = ["Haan ji, boliye", "Parachute ka stock thoda kam hai", "500 ml ke 10 de dijiye", "budget 2000 se zyada nahi", "bas itna hi", "nahi", "haan"]


def type_turn(page, text):
    turns = page.evaluate("window.__app.turns")
    page.fill("#text", text)
    page.click("#send")
    page.wait_for_function(f"window.__app.turns > {turns}", timeout=30000)
    return page.evaluate("window.__app.result")


def start_call(page, retailer, mode):
    page.select_option("#mode", mode)
    page.select_option("#filter", "all")
    page.click(f".ret[data-id='{retailer}']")
    page.wait_for_function("!document.getElementById('start').disabled")
    page.click("#start")
    page.wait_for_function("window.__app.result && window.__app.session", timeout=30000)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--llm-base", default="")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    import urllib.request
    OUT.mkdir(parents=True, exist_ok=True)
    checks: dict[str, tuple] = {}
    notes: dict = {}

    def post(base, path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"content-type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    speaker = Speaker()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        context = browser.new_context(viewport={"width": 1500, "height": 1250}, accept_downloads=True)
        page = context.new_page()
        page.add_init_script(MIC_HOOK)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        post(args.base, "/api/reset", {})
        post(args.base, "/api/clock", {"now": "2026-11-20T11:00"})
        page.goto(args.base + "/")
        page.wait_for_function("window.__app && window.__app.retailers.length === 100", timeout=30000)

        # ---- Test voice: device checks ----
        mic_sample = base64.b64encode(speaker.wav("hi", "नमस्ते, यह माइक की जाँच है")).decode()   # prepared first: the listening window is three seconds
        page.click("#tvMic")
        page.wait_for_function("document.getElementById('tvMicRes').textContent.includes('listening')", timeout=15000)   # round 3 wording: "listening — speak now… level"
        page.evaluate("(b64) => window.__speak(b64)", mic_sample)
        page.wait_for_function("window.__app.voiceTest.microphone && window.__app.voiceTest.microphone.at", timeout=15000)
        mic = page.evaluate("window.__app.voiceTest.microphone")
        checks["microphone check records permission, device and level"] = (bool(mic["ok"] and mic["peak_level"] > 0.02 and "summary" in mic), True)
        page.click("#tvSpeaker")
        page.wait_for_selector("#tvHeardYes", timeout=30000)
        page.click("#tvHeardYes")
        checks["speaker check is answered by the tester, not assumed"] = (page.evaluate("window.__app.voiceTest.speaker.reported_by"), "tester")
        page.click("#tvRecog")
        page.wait_for_function("document.getElementById('tvRecogRes').textContent.includes('say one sentence now')", timeout=15000)
        time.sleep(0.5)
        page.evaluate("(b64) => window.__speak(b64)", base64.b64encode(speaker.wav("hi", "पैराशूट पाँच सौ एम एल के दस पीस")).decode())
        page.wait_for_function("window.__app.voiceTest.recognition && window.__app.voiceTest.recognition.at", timeout=60000)
        rec = page.evaluate("window.__app.voiceTest.recognition")
        notes["recognition_check"] = rec
        checks["one-sentence recognition check shows the recognised words"] = (bool(rec.get("heard_text")), True)
        ready = page.inner_text("#tvReady")
        notes["readiness"] = ready
        checks["readiness list identifies the offline parser"] = ("Understanding: rule parser" in ready, True)
        checks["readiness list states raw audio is not stored"] = ("Raw microphone audio: not stored" in ready, True)
        checks["readiness list shows human-tested: not yet for every language"] = (ready.count("human-tested: not yet"), 3)

        # ---- a typed call, to inspect trail, budget line, record ----
        start_call(page, "R064", "text")
        result = None
        for text in HAPPY[:5]:
            result = type_turn(page, text)
        checks["budget line shown beside the draft"] = ("Budget" in page.inner_text("#draftMeta") and "left" in page.inner_text("#draftMeta"), True)
        page.click("#stopSpeak")
        checks["stop/correct control gives a prompt"] = ("say or type your correction" in page.inner_text("#transcript"), True)
        while not result["ended"] and len(HAPPY) > 5:
            result = type_turn(page, "nahi" if result["pending"] == "cross_sell" else "haan")
            if result["phase"] == "closed":
                break
        checks["typed call reached an order"] = (result.get("outcome"), "order_placed")
        page.click("#tabs button[data-t='trail']")
        page.wait_for_function("document.querySelectorAll('#trailPane tr').length > 5", timeout=10000)
        trail_text = page.inner_text("#trailPane")
        notes["trail_rows"] = page.evaluate("document.querySelectorAll('#trailPane tr').length - 1")
        for kind in ("call_started", "stock_checked", "readback_issued", "confirmation_accepted", "order_saved"):
            checks[f"decision trail shows {kind}"] = (kind in trail_text, True)
        page.select_option("#tvVerdict", "worked as expected")
        page.fill("#tvScenario", "automated UI check (typed)")
        page.fill("#tvNotes", "Filled by scripts/ui_check.py, not by a person.")
        page.screenshot(path=str(OUT / "ui_round2_full.png"), full_page=True)
        with page.expect_download() as dl:
            page.click("#tvDownload")
        record_path = OUT / "sample_test_record_automated.json"
        dl.value.save_as(str(record_path))
        record = json.loads(record_path.read_text(encoding="utf-8"))
        text = json.dumps(record)
        call = record["calls"][-1]
        checks["record: text only, says so"] = ("No microphone audio" in record["privacy"], True)
        checks["record: no audio payloads"] = (any(marker in text for marker in ("data:audio", "UklGR", ".wav")), False)
        checks["record: device checks included"] = (set(record["device_checks"]) >= {"microphone", "speaker", "recognition"}, True)
        checks["record: tester verdict and note kept"] = ((call["tester_verdict"], call["scenario"]), ("worked as expected", "automated UI check (typed)"))
        checks["record: order and order count"] = ((call["order_count_for_this_call"], call["order"]["total_value"]), (1, "1760.00"))
        checks["record: recognised/typed words for each retailer turn"] = (sum(1 for t in call["turns"] if t["speaker"] == "retailer") >= 6, True)
        checks["record: decision trail included"] = (any(e["event"] == "order_saved" for e in call["decision_trail"]), True)
        checks["no page errors"] = (errors, [])
        page.close()

        # ---- LLM requested but unavailable: the evaluator must see that the fallback answered ----
        if args.llm_base:
            page = context.new_page()
            post(args.llm_base, "/api/reset", {})
            page.goto(args.llm_base + "/")
            page.wait_for_function("window.__app && window.__app.retailers.length === 100", timeout=30000)
            start_call(page, "R064", "text")
            r = type_turn(page, "Haan ji, boliye")
            warn = page.evaluate("({hidden: document.getElementById('llmWarn').hidden, text: document.getElementById('llmWarn').textContent})")
            notes["llm_warning"] = warn
            notes["llm_turn_nlu"] = r.get("nlu")
            checks["LLM-fallback warning visible with the reason"] = (not warn["hidden"] and "no_api_key" in warn["text"], True)
            checks["turn records requested vs used parser"] = ((r["nlu"]["requested"], r["nlu"]["used"], r["nlu"]["fallback_reason"]), ("anthropic", "rules(fallback)", "no_api_key"))
            checks["call continues on the fallback"] = (bool(r["reply"]) and not r["ended"], True)
            page.screenshot(path=str(OUT / "ui_llm_fallback_warning.png"))
            page.close()
        browser.close()

    ok = all(got == want for got, want in checks.values())
    for name, (got, want) in checks.items():
        print(f"{'ok ' if got == want else 'MISMATCH'} {name}: got {got!r}" + ("" if got == want else f" want {want!r}"))
    (OUT / "ui_check.json").write_text(json.dumps({"kind": "automated UI check with a synthetic microphone (not a human test)", "passed": ok,
                                                   "checks": {k: {"got": g, "want": w, "ok": g == w} for k, (g, w) in checks.items()}, "notes": notes}, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nUI check:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
