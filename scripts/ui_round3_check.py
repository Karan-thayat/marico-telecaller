"""Round-3 checks through the real evaluator page in Chrome (typed turns; not a voice or human test).

For every case the saved state is inspected through the API after the page has been driven: number of orders, the order
lines, and distributor stock. The spoken reply alone is never taken as proof.

  A. Deferred confirmations typed at the read-back: no order, no stock change, no callback without consent.
  B. Quantities: "half a dozen" and the other dozen forms; correction at the read-back needs a fresh read-back.
  C. Retry gap: explanation, safe override, and no override for do-not-call.
  D. Reset: evidence is downloaded and archived on the server before anything is deleted.
  E. (second server started without models) Voice unavailable: reason and fix on screen, typed mode labelled as not voice,
     microphone capture check still works, full voice check lists the failed steps.

Usage:  python scripts/ui_round3_check.py [--base http://127.0.0.1:8000] [--novoice-base http://127.0.0.1:8012]
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs" / "evidence" / "round3"
DEFERRED = ["confirm tomorrow", "I will confirm tomorrow", "kal confirm karunga", "abhi nahi, kal confirm karna", "yes, but I need to check tomorrow", "don't confirm yet", "haan, lekin kal"]
QUANTITIES = [("Parachute 1 litre half a dozen", 6), ("Parachute 1 litre aadha darjan", 6), ("पैराशूट एक लीटर आधा दर्जन", 6), ("Parachute 1 litre a dozen", 12),
              ("Parachute 1 litre one and a half dozen", 18), ("Parachute 1 litre two dozen", 24), ("Parachute 1 litre six pieces, not a dozen", 6)]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--novoice-base", default="")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    checks: dict[str, tuple] = {}
    detail: dict = {"deferred": [], "quantities": []}

    def api(base, path, body=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers={"content-type": "application/json"},
                                     method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def stock(base, dist, sku):
        return {i["sku_id"]: i["available_units"] for i in api(base, f"/api/inventory/{dist}")["inventory"]}[sku]

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        context = browser.new_context(viewport={"width": 1500, "height": 1300}, accept_downloads=True)
        errors: list[str] = []

        def open_page(base):
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/")
            page.wait_for_function("window.__app && window.__app.retailers.length === 100", timeout=30000)
            return page

        def fresh(base):
            api(base, "/api/reset", {})
            api(base, "/api/clock", {"now": "2026-11-20T11:00"})

        def start(page, retailer, override=False):
            page.select_option("#mode", "text")
            page.select_option("#filter", "all")
            page.click(f".ret[data-id='{retailer}']")
            page.wait_for_function("!document.getElementById('start').disabled")
            if override:
                page.check("#override")
            page.click("#start")

        def typed(page, text):
            turns = page.evaluate("window.__app.turns")
            page.fill("#text", text)
            page.click("#send")
            page.wait_for_function(f"window.__app.turns > {turns}", timeout=30000)
            return page.evaluate("window.__app.result")

        def to_readback(page, first_line="Parachute 500 ml ke 10 de dijiye"):
            page.wait_for_function("window.__app.result && window.__app.session", timeout=30000)
            r = None
            for text in ("Haan ji, boliye", first_line, "bas itna hi"):
                r = typed(page, text)
            if r["pending"] == "cross_sell":
                r = typed(page, "nahi")
            assert r["pending"] == "order_confirm" and r["readback_valid"], r["reply"]
            return r

        # ------------------------------------------------------------------ A. deferred confirmation through the UI
        for phrase in DEFERRED:
            fresh(args.base)
            page = open_page(args.base)
            start(page, "R064")
            to_readback(page)
            r = typed(page, phrase)
            state = api(args.base, "/api/state")
            row = {"typed": phrase, "agent_reply": r["reply"], "orders_saved": len(state["orders"]), "stock_D007_P001": stock(args.base, "D007", "P001"),
                   "callbacks_saved": len(state["callbacks"]), "outcome": r.get("outcome"), "ui_order_panel": page.inner_text("#orderJson")[:70], "ui_outcome_tag": page.inner_text("#outcome")}
            detail["deferred"].append(row)
            checks[f"A. {phrase!r}: no order, stock 26, no callback"] = ((row["orders_saved"], row["stock_D007_P001"], row["callbacks_saved"], row["outcome"] != "order_placed"), (0, 26, 0, True))
            checks[f"A. {phrase!r}: page shows no order"] = (row["ui_order_panel"].startswith("No order"), True)
            if phrase == "confirm tomorrow":
                page.click("#tabs button[data-t='trail']")
                page.wait_for_function("document.getElementById('trailPane').innerText.includes('confirmation_deferred')", timeout=10000)
                page.screenshot(path=str(OUT / "ui_confirm_tomorrow_no_order.png"))
            page.close()
        # control: a plain yes still places the order, and "confirm now, delivery tomorrow" does so without promising a date
        for phrase, key in (("haan, confirm kar dijiye", "plain yes"), ("confirm now, delivery tomorrow", "confirm now + delivery request")):
            fresh(args.base)
            page = open_page(args.base)
            start(page, "R064")
            to_readback(page)
            r = typed(page, phrase)
            state = api(args.base, "/api/state")
            checks[f"A. control, {key}: exactly one order, stock 26 -> 16"] = ((len(state["orders"]), stock(args.base, "D007", "P001"), r.get("outcome")), (1, 16, "order_placed"))
            if "delivery" in phrase:
                detail["delivery_reply"] = r["reply"]
                checks["A. delivery request: no date promised, request noted"] = ("पक्की नहीं" in r["reply"] and "कल" not in r["reply"] and any(h["kind"] == "delivery_request" for h in state["handoffs"]), True)
            page.close()

        # ------------------------------------------------------------------ B. quantities through the UI
        for phrase, want in QUANTITIES:
            fresh(args.base)
            page = open_page(args.base)
            start(page, "R064")
            page.wait_for_function("window.__app.result && window.__app.session", timeout=30000)
            typed(page, "Haan ji, boliye")
            r = typed(page, phrase)
            got = {l["sku_id"]: l["quantity"] for l in r["basket"]["lines"]}
            shown = page.inner_text("#basket tbody")
            detail["quantities"].append({"typed": phrase, "draft": got, "draft_table": " ".join(shown.split())[:90], "agent_reply": r["reply"]})
            checks[f"B. {phrase!r} = {want}"] = (got, {"P003": want})
            page.close()
        # correction from one dozen to half a dozen at the read-back, then the saved order and stock
        fresh(args.base)
        page = open_page(args.base)
        start(page, "R064")
        first = to_readback(page, "Parachute 1 litre one dozen")
        r = typed(page, "no, make it half a dozen")
        checks["B. correction at read-back: draft is 6, nothing saved yet"] = (({l["sku_id"]: l["quantity"] for l in r["basket"]["lines"]}, len(api(args.base, "/api/state")["orders"])), ({"P003": 6}, 0))
        checks["B. correction at read-back: fresh read-back issued"] = (r["is_readback"] and r["utterance_id"] != first["utterance_id"] and "1968" in r["reply"], True)
        r = typed(page, "haan")
        order = (api(args.base, "/api/state")["orders"] or [{}])[0]
        detail["half_dozen_order"] = order
        checks["B. saved order: P003 x 6, total 1968.00"] = (({l["sku_id"]: l["quantity"] for l in order.get("lines", [])}, order.get("total_value")), ({"P003": 6}, "1968.00"))
        checks["B. stock after order: D007/P003 136 -> 130"] = (stock(args.base, "D007", "P003"), 130)
        page.screenshot(path=str(OUT / "ui_half_dozen_order.png"))

        # ------------------------------------------------------------------ C. retry gap (R064 was just called and ordered)
        page.click(".ret[data-id='R064']")
        page.wait_for_function("!document.getElementById('start').disabled")
        if page.is_checked("#override"):
            page.uncheck("#override")
        page.click("#start")
        page.wait_for_selector("#blocked .banner", timeout=10000)
        text = page.inner_text("#blocked")
        detail["blocked_message"] = text
        checks["C. blocked call is explained in plain words"] = (("Call not started" in text) and ("demo override" in text) and ("never skips do-not-call" in text), True)
        checks["C. warns that reset deletes records and points to export"] = ("Export evidence" in text, True)
        page.screenshot(path=str(OUT / "ui_retry_gap_explained.png"))
        sessions_before = len(api(args.base, "/api/state")["sessions"])
        page.click("#overrideStart")
        page.wait_for_function(f"window.__app.result && !window.__app.result.ended", timeout=15000)
        checks["C. override button starts the call"] = (len(api(args.base, "/api/state")["sessions"]), sessions_before + 1)
        page.click("#hangup")
        page.wait_for_function("window.__app.result.ended", timeout=15000)
        # a second attempt without an order: this one is the retry gap itself
        page.uncheck("#override")
        page.click("#start")
        page.wait_for_selector("#blocked .banner", timeout=10000)
        page.click(".ret[data-id='R001']")                                   # do-not-call retailer
        page.wait_for_function("document.getElementById('detail').innerText.includes('R001') || true")
        time.sleep(0.5)
        page.check("#override")
        page.click("#start")
        page.wait_for_selector("#blocked .banner", timeout=10000)
        dnc = page.inner_text("#blocked")
        detail["dnc_message"] = dnc
        checks["C. do-not-call: blocked even with the override ticked, no override button"] = ("do_not_call" in dnc and page.query_selector("#overrideStart") is None and "cannot be overridden" in dnc, True)
        checks["C. do-not-call: no call session was created"] = (any(s["retailer_id"] == "R001" for s in api(args.base, "/api/state")["sessions"]), False)

        # ------------------------------------------------------------------ D. reset: export first
        exports_dir = ROOT / "data" / "exports"
        before_files = set(exports_dir.glob("before-reset-*.json")) if exports_dir.exists() else set()
        dialogs: list[str] = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        with page.expect_download() as dl:
            page.click("#reset")
        export_path = OUT / "sample_evidence_export_before_reset.json"
        dl.value.save_as(str(export_path))
        page.wait_for_function("window.__app && window.__app.retailers.length === 100 && !window.__app.session", timeout=30000)
        exported = json.loads(export_path.read_text(encoding="utf-8"))
        checks["D. reset dialog warns that records are deleted and says an export is taken first"] = (bool(dialogs) and "deletes every record" in dialogs[0] and "export" in dialogs[0].lower(), True)
        checks["D. downloaded export holds the calls, the order and its transcript"] = (
            exported["counts"]["orders"] == 1 and exported["counts"]["calls"] >= 2 and exported["orders"][0]["total_value"] == "1968.00"
            and any(t["text"] == "no, make it half a dozen" for c in exported["calls"] for t in c["transcript"]), True)
        new_files = (set(exports_dir.glob("before-reset-*.json")) - before_files) if exports_dir.exists() else set()
        checks["D. server archived the records before deleting them"] = (len(new_files), 1)
        checks["D. after reset: no orders, stock restored"] = ((len(api(args.base, "/api/state")["orders"]), stock(args.base, "D007", "P003")), (0, 136))
        page.close()

        # ------------------------------------------------------------------ E. voice unavailable (second server, no models)
        if args.novoice_base:
            from scripts.voice_smoke import MIC_HOOK, Speaker
            fresh(args.novoice_base)
            page = context.new_page()
            page.add_init_script(MIC_HOOK)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(args.novoice_base + "/")
            page.wait_for_function("window.__app && window.__app.retailers.length === 100", timeout=30000)
            banner = page.inner_text("#voiceBanner")
            detail["voice_banner"] = banner
            checks["E. banner says voice is not available and that this is not a voice demo"] = ("not available" in banner and "not a voice demo" in banner, True)
            checks["E. banner gives the reason and the exact command"] = ("Reason:" in banner and "download_models.py" in banner and "Server Python" in banner, True)
            checks["E. local speech option is disabled, typed mode is labelled as no voice"] = (page.evaluate(
                "[document.querySelector('#mode option[value=local]').disabled, document.getElementById('mode').value, document.querySelector('#mode option[value=text]').textContent]"),
                [True, "text", "Typed test mode (no voice)"])
            checks["E. header tag says NOT available"] = ("NOT available" in page.inner_text("#voiceTag"), True)
            start(page, "R064")
            page.wait_for_function("window.__app.result && window.__app.session", timeout=30000)
            typed(page, "Haan ji, boliye")
            checks["E. microphone label in typed mode says it is not voice"] = (page.inner_text("#micState"), "mic off — typed test mode (not voice)")
            page.click("#hangup")
            # microphone capture is checked on its own, without the speech models
            sample = base64.b64encode(Speaker().wav("hi", "नमस्ते, यह माइक की जाँच है")).decode()      # prepared first: the listening window is three seconds
            page.click("#tvMic")
            page.wait_for_function("document.getElementById('tvMicRes').textContent.includes('listening')", timeout=15000)
            page.evaluate("(b64) => window.__speak(b64)", sample)
            page.wait_for_function("window.__app.voiceTest.microphone && window.__app.voiceTest.microphone.at", timeout=15000)
            mic = page.inner_text("#tvMicRes")
            detail["mic_check_without_voice"] = mic
            checks["E. microphone capture check works without the speech models"] = ("capture works" in mic and "peak level" in mic, True)
            page.click("#tvRecog")
            time.sleep(0.5)
            rec = page.inner_text("#tvRecogRes")
            checks["E. recognition check says NOT available with the reason, instead of pretending"] = ("NOT available" in rec and "Fix:" in rec, True)
            page.click("#tvDiagBtn")
            page.wait_for_function("document.getElementById('tvDiag').innerText.includes('Server voice is')", timeout=60000)
            diag = page.inner_text("#tvDiag")
            detail["diagnostics_list"] = diag
            checks["E. full voice check lists failed steps with fixes"] = ("✗" in diag and "fix:" in diag and "Server voice is NOT available" in diag, True)
            page.screenshot(path=str(OUT / "ui_voice_unavailable.png"), full_page=True)
            page.close()
        checks["no page errors"] = (errors, [])
        browser.close()

    ok = all(got == want for got, want in checks.values())
    for name, (got, want) in checks.items():
        print(f"{'ok ' if got == want else 'MISMATCH'} {name}" + ("" if got == want else f": got {got!r} want {want!r}"))
    (OUT / "ui_round3_check.json").write_text(json.dumps({"kind": "round-3 checks through the evaluator page in Chrome, typed turns (not a voice or human test)", "passed": ok,
                                                           "checks": {k: {"got": g, "want": w, "ok": g == w} for k, (g, w) in checks.items()}, "detail": detail},
                                                          indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print("\nRound-3 UI check:", "PASS" if ok else "FAIL", f"({sum(g == w for g, w in checks.values())}/{len(checks)})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
