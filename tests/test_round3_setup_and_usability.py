"""Round 3: setup and usability problems found by human testing.

3. "Local voice unavailable" with no reason and a silent drop to text mode.
4. "retry_gap" with no explanation; reset deleting records without an export.
"""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from app import config, eligibility
from app.voice import diagnostics
from tests.helpers import orders_count


@pytest.fixture()
def client(conn):
    from app import server
    return TestClient(server.app)


def order_call(client, retailer="R064", **extra):
    r = client.post("/api/calls", json={"retailer_id": retailer, "channel": "text", **extra})
    assert r.status_code == 200, r.json()
    sid = r.json()["session_id"]
    for text in ("Haan ji, boliye", "Parachute 500 ml ke 10 de dijiye", "bas itna hi", "nahi", "haan"):
        out = client.post(f"/api/calls/{sid}/turn", json={"text": text}).json()
        if out["ended"]:
            break
    assert out["outcome"] == "order_placed"
    return sid


# ------------------------------------------------------------------------------------------------ 3. voice unavailable
def test_missing_models_are_reported_with_the_file_and_the_command(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "nothing_here")
    report = diagnostics.diagnose()
    assert report["available"] is False
    failed = {c["name"]: c for c in report["checks"] if not c["ok"] and c["required"]}
    assert {"Models folder", "Speech recognition model (encoder)", "Assistant voice (hi)"} <= set(failed)
    assert str(tmp_path) in failed["Models folder"]["detail"] and "scripts/download_models.py" in failed["Models folder"]["fix"]
    assert all(c["fix"] for c in failed.values())
    assert any("scripts/download_models.py" in step for step in report["fix_steps"])
    # nothing downloaded: the message names the folder the download creates (turbo), not only the fallback name
    assert "sherpa-onnx-whisper-turbo" in failed["Speech recognition model (encoder)"]["detail"]
    if not any(name.startswith("Package ") for name in failed):          # with the voice packages installed, this is the first reason shown
        assert "Models folder" in report["summary"] and str(tmp_path) in report["summary"] and "scripts/download_models.py" in report["fix"]


def test_voice_switched_off_in_settings_is_named_as_the_reason(monkeypatch):
    monkeypatch.setattr(config, "VOICE_PROVIDER", "none")
    report = diagnostics.diagnose()
    assert not report["available"] and report["summary"] == "Voice setting: VOICE_PROVIDER=none" and "VOICE_PROVIDER=auto" in report["fix"]


def test_missing_or_old_package_is_named_with_the_interpreter_to_install_into(monkeypatch):
    import importlib
    real = importlib.import_module

    def fake(name, *a, **k):
        if name == "sherpa_onnx":
            raise ModuleNotFoundError("No module named 'sherpa_onnx'")
        return real(name, *a, **k)
    monkeypatch.setattr(diagnostics.importlib, "import_module", fake)
    report = diagnostics.diagnose()
    bad = next(c for c in report["checks"] if c["name"] == "Package sherpa-onnx")
    assert not report["available"] and not bad["ok"] and "No module named 'sherpa_onnx'" in bad["detail"]
    assert "pip install -r requirements-voice.txt" in bad["fix"] and report["python"] in bad["fix"]


def test_truncated_model_file_is_caught_before_any_call(monkeypatch, tmp_path):
    from app.voice.local import STT_DIR
    folder = tmp_path / STT_DIR.format(size="turbo")
    folder.mkdir(parents=True)
    for name in ("turbo-encoder.int8.onnx", "turbo-decoder.int8.onnx", "turbo-tokens.txt"):
        (folder / name).write_bytes(b"x" * 1000)                       # an interrupted download
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(config, "LOCAL_STT_MODEL", "turbo")
    report = diagnostics.diagnose()
    enc = next(c for c in report["checks"] if c["name"] == "Speech recognition model (encoder)")
    assert not report["available"] and "too small" in enc["detail"] and "delete the folder" in enc["fix"]


def test_health_and_diagnostics_endpoints_always_carry_reason_and_fix(client, monkeypatch, tmp_path):
    from app import voice as voice_module
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "none")
    monkeypatch.setattr(voice_module, "_provider", None)           # a server started without models never had a provider
    voice = client.get("/api/health").json()["voice"]
    assert voice["available"] is False and voice["reason"] and voice["fix"] and voice["python"] and voice["models_dir"]
    report = client.get("/api/voice/diagnostics").json()
    assert report["available"] is False and report["fix_steps"] and report["checks"]
    assert client.post("/api/voice/transcribe", content=b"RIFF").status_code == 503


def test_model_that_fails_while_running_is_reported_and_does_not_touch_the_call(client, conn, monkeypatch):
    from app import server, voice

    class Broken:
        name = "local-whisper-piper"

        def transcribe(self, wav, lang):
            raise RuntimeError("Load model from turbo-decoder.int8.onnx failed:Protobuf parsing failed.")

        def synthesize(self, text, lang):
            raise RuntimeError("voice file unreadable")
    monkeypatch.setattr(voice, "get_provider", lambda: Broken())
    monkeypatch.setattr(diagnostics, "last_runtime_error", None)
    sid = client.post("/api/calls", json={"retailer_id": "R064", "channel": "local"}).json()["session_id"]
    before = client.get(f"/api/calls/{sid}").json()
    r = client.post(f"/api/calls/{sid}/audio", content=b"RIFFxxxx")
    assert r.status_code == 503 and r.json()["voice_failed"] and "Protobuf parsing failed" in r.json()["error"] and "voice_doctor" in r.json()["fix"]
    assert client.get(f"/api/calls/{sid}/utterances/{before['transcript'][0]['id']}/audio").status_code == 503
    after = client.get(f"/api/calls/{sid}").json()
    assert len(after["transcript"]) == len(before["transcript"]) and after["session"]["phase"] == before["session"]["phase"]      # the call is untouched
    assert diagnostics.last_runtime_error["stage"] == "speech output"
    assert any(c["name"] == "Last error during a call" for c in diagnostics.diagnose()["checks"])


# ------------------------------------------------------------------------------------------------ 4. retry gap, override, reset
def test_retry_gap_is_explained_and_offers_the_override(client, conn):
    order_call(client)
    blocked = client.post("/api/calls", json={"retailer_id": "R064", "channel": "text"})
    e = blocked.json()["eligibility"]
    assert blocked.status_code == 409 and e["blocked_by"] in ("retry_gap", "cooldown") and e["overridable"] is True
    assert "demo override" in e["explanation"] and "never skips do-not-call" in e["explanation"]
    gap = eligibility.evaluate(conn, "R064")
    if gap.blocked_by == "retry_gap":
        assert gap.next_allowed_at and "2 hours" in gap.explanation and "already called at 11:00" in gap.explanation
    again = client.post("/api/calls", json={"retailer_id": "R064", "channel": "text", "demo_override": True})
    assert again.status_code == 200
    kinds = [x["kind"] for x in client.get(f"/api/calls/{again.json()['session_id']}").json()["events"]]
    assert "call_started" in kinds


def test_retry_gap_itself_stays_on_and_is_explained(conn):
    from app.dialogue import DialogueManager
    from tests.helpers import Call
    call = Call(conn)                                    # an attempt at 11:00 that ends without an order
    call.says("Haan ji, boliye")
    call.hangup()
    e = eligibility.evaluate(conn, "R064")
    assert e.blocked_by == "retry_gap" and e.overridable and e.next_allowed_at.startswith("2026-11-20T13:00")
    assert "already called at 11:00" in e.explanation and "2 hours" in e.explanation and "from 13:00" in e.explanation
    from app import clock
    clock.set_now(conn, "2026-11-20T13:01:00")           # production-style protection: the wait really is required ...
    assert eligibility.evaluate(conn, "R064").blocked_by != "retry_gap"
    clock.set_now(conn, "2026-11-20T11:30:00")
    assert DialogueManager(conn).start_call("R064", demo_override=True)["session_id"]     # ... unless the evaluator overrides it


@pytest.mark.parametrize("retailer", ["R001", "R025", "R082"])
def test_override_never_bypasses_do_not_call(client, conn, retailer):
    for override in (False, True):
        r = client.post("/api/calls", json={"retailer_id": retailer, "channel": "text", "demo_override": override})
        e = r.json()["eligibility"]
        assert r.status_code == 409 and e["blocked_by"] == "do_not_call" and e["overridable"] is False
        assert "does not apply" in e["explanation"]
    assert conn.execute("SELECT COUNT(*) FROM call_sessions").fetchone()[0] == 0


def test_override_never_bypasses_an_in_call_opt_out(client, conn):
    sid = client.post("/api/calls", json={"retailer_id": "R064", "channel": "text"}).json()["session_id"]
    out = client.post(f"/api/calls/{sid}/turn", json={"text": "dobara call mat karna"}).json()
    assert out["outcome"] == "opted_out"
    for override in (False, True):
        r = client.post("/api/calls", json={"retailer_id": "R064", "channel": "text", "demo_override": override})
        assert r.status_code == 409 and r.json()["eligibility"]["blocked_by"] == "do_not_call" and r.json()["eligibility"]["overridable"] is False


def test_export_contains_every_call_with_transcript_trail_orders_and_stock(client, conn):
    sid = order_call(client)
    r = client.get("/api/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and ".json" in r.headers["content-disposition"]
    bundle = r.json()
    assert bundle["counts"] == {"calls": 1, "orders": 1, "callbacks": 0, "handoffs": 0, "opt_outs": 0}
    call = bundle["calls"][0]
    assert call["session"]["session_id"] == sid and call["order"]["total_value"] == "1760.00"
    assert [t["text"] for t in call["transcript"] if t["speaker"] == "retailer"][-1] == "haan"
    assert "order_saved" in [e["kind"] for e in call["events"]]
    assert bundle["stock_now_for_ordered_items"] == [{"distributor_id": "D007", "sku_id": "P001", "available_units": 16}]
    assert "never stores microphone audio" in bundle["privacy"]


def test_reset_archives_the_records_before_deleting_them(client, conn):
    sid = order_call(client)
    r = client.post("/api/reset").json()
    assert r["reset"] is True and r["archived"]["calls"] == 1 and r["archived"]["orders"] == 1
    saved = json.loads(open(r["archived"]["file"], encoding="utf-8").read())
    assert saved["calls"][0]["session"]["session_id"] == sid and saved["orders"][0]["total_value"] == "1760.00"
    assert orders_count(conn) == 0 and client.get(f"/api/calls/{sid}").status_code == 404
    assert client.post("/api/reset").json()["archived"] is None            # nothing recorded, nothing to archive
