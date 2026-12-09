"""Round 2: the HTTP surface for turn safety, reconnects, the decision trail and the business views.

Voice sessions are driven here with typed text marked as voice turns; no audio is involved in this file.
"""
from __future__ import annotations

import time

import pytest
from starlette.testclient import TestClient

from tests.helpers import orders_count


@pytest.fixture()
def client(conn):
    from app import server
    with server._SERVED_LOCK:
        server._SERVED_AUDIO.clear()
    return TestClient(server.app)


def start(client, retailer="R064", channel="local"):
    r = client.post("/api/calls", json={"retailer_id": retailer, "channel": channel}).json()
    return r["session_id"], r


def say(client, sid, text, last, **extra):
    body = {"text": text, "source": "voice:test", "in_reply_to": last["last_agent_utterance"], **extra}
    return client.post(f"/api/calls/{sid}/turn", json=body).json()


def to_readback(client, sid, r):
    for text in ("Haan ji, boliye", "Parachute 500 ml ke 10 de dijiye", "bas itna hi"):
        r = say(client, sid, text, r)
    if r["phase"] != "confirm":
        r = say(client, sid, "nahi", r)
    assert r["is_readback"] and not r["readback_valid"]
    return r


def test_health_reports_nlu_and_language_capability_without_claiming_live_llm(client):
    h = client.get("/api/health").json()
    assert h["nlu_info"]["active"] == "rules" and h["nlu_info"]["llm_live_verified"] is False and h["nlu_info"]["llm_key_configured"] is False
    assert [l["code"] for l in h["languages"]] == ["hi", "en", "mr"] and not any(l["human_tested"] for l in h["languages"])


def test_playback_endpoint_gates_confirmation_and_never_creates_an_order(client, conn, monkeypatch):
    from app import server
    sid, r = start(client)
    r = to_readback(client, sid, r)
    uid = r["utterance_id"]

    # "completed" for audio that was served a moment ago and is 9 s long cannot be true yet.
    with server._SERVED_LOCK:
        server._SERVED_AUDIO[(sid, uid)] = (9000, time.monotonic())
    early = client.post(f"/api/calls/{sid}/playback", json={"utterance_id": uid, "event": "completed"}).json()
    assert early["playback_status"] == "rejected_too_early" and not early["readback_valid"] and orders_count(conn) == 0

    r = say(client, sid, "haan", r)                                  # yes to a read-back that was never heard in full
    assert orders_count(conn) == 0 and r["is_readback"]
    uid = r["utterance_id"]
    with server._SERVED_LOCK:
        server._SERVED_AUDIO[(sid, uid)] = (9000, time.monotonic() - 9.5)
    done = client.post(f"/api/calls/{sid}/playback", json={"utterance_id": uid, "event": "completed", "played_ms": 9000}).json()
    assert done["playback_status"] == "delivered" and done["readback_valid"]
    assert orders_count(conn) == 0 and not done["ended"]              # playback alone never places the order
    r = say(client, sid, "haan", r)
    assert r["ended"] and r["outcome"] == "order_placed" and orders_count(conn) == 1


def test_playback_endpoint_validates_input_and_ignores_stale_or_unknown(client, conn):
    sid, r = start(client)
    r = to_readback(client, sid, r)
    assert client.post(f"/api/calls/{sid}/playback", json={"utterance_id": r["utterance_id"], "event": "confirmed"}).status_code == 400
    assert client.post(f"/api/calls/{sid}/playback", json={"event": "completed"}).status_code == 400
    assert client.post("/api/calls/CALL-NOPE/playback", json={"utterance_id": 1, "event": "completed"}).status_code == 404
    stale = client.post(f"/api/calls/{sid}/playback", json={"utterance_id": r["utterance_id"] - 2, "event": "completed"}).json()
    assert stale["playback_status"] == "ignored_stale" and not stale["readback_valid"]


def test_stale_and_duplicate_turns_over_http(client, conn):
    sid, r = start(client)
    r1 = say(client, sid, "Haan ji, boliye", r)
    late = client.post(f"/api/calls/{sid}/turn", json={"text": "haan", "source": "voice:test", "in_reply_to": r["last_agent_utterance"]}).json()
    assert late.get("stale") and late["reply"] == ""
    a = say(client, sid, "Parachute 500 ml ke 10 de dijiye", r1, client_turn_id="t-1")
    b = say(client, sid, "Parachute 500 ml ke 10 de dijiye", r1, client_turn_id="t-1")
    assert b.get("duplicate") and b["reply"] == a["reply"]
    assert {l["sku_id"]: l["quantity"] for l in b["basket"]["lines"]} == {"P001": 10}


def test_reconnect_during_readback_repeats_it_and_needs_fresh_delivery(client, conn):
    sid, r = start(client)
    r = to_readback(client, sid, r)
    client.post(f"/api/calls/{sid}/playback", json={"utterance_id": r["utterance_id"], "event": "completed", "presented": "text"})
    back = client.post(f"/api/calls/{sid}/resume").json()
    assert back["is_readback"] and not back["readback_valid"] and back["utterance_id"] != r["utterance_id"]
    late_yes = client.post(f"/api/calls/{sid}/turn", json={"text": "haan", "source": "voice:test", "in_reply_to": r["utterance_id"]}).json()
    assert late_yes.get("stale") and orders_count(conn) == 0
    detail = client.get(f"/api/calls/{sid}").json()
    kinds = [e["kind"] for e in detail["events"]]
    assert "client_reconnected" in kinds and "stale_turn_rejected" in kinds
    assert all({"ts", "kind", "basket_version", "summary"} <= set(e) for e in detail["events"])
    assert client.post("/api/calls/CALL-NOPE/resume").status_code == 404


def test_state_exposes_unmet_demand_and_structured_handoffs_separately_from_orders(client, conn):
    sid, r = start(client, channel="text")
    for text in ("Haan ji, boliye", "Parachute 500 ml ke 10 de dijiye", "Parachute 200 ml ke 10 piece chahiye", "mujhe salesman se baat karni hai"):
        r = client.post(f"/api/calls/{sid}/turn", json={"text": text}).json()
    state = client.get("/api/state").json()
    assert state["orders"] == []
    unmet = state["unmet_demand"]
    assert len(unmet) == 1 and unmet[0]["sku_id"] == "P002" and unmet[0]["requested_qty"] == 10 and unmet[0]["available_units"] == 0
    assert unmet[0]["estimated_value_at_billing_price_paise"] == 10 * 8400 and "not lost revenue" in unmet[0]["estimate_note"]
    handoff = state["handoffs"][0]
    details = handoff["details"]
    assert details["draft"]["label"] == "UNCONFIRMED DRAFT - not an order" and details["draft"]["lines"][0]["sku_id"] == "P001"
    assert "NOT confirmed" in details["confirmation_status"] and "no order saved" in details["confirmation_status"]
    assert details["retailer_verified"] is True and details["conversation_language"] == "hi" and details["assignment"].startswith("open")


def test_utterance_audio_is_bound_to_the_session_transcript(client, conn):
    from app import voice
    sid, r = start(client)
    missing = client.get(f"/api/calls/{sid}/utterances/999999/audio")
    if voice.get_provider() is None:
        assert missing.status_code == 503
        pytest.skip("local voice models not installed; audio endpoint content not exercised")
    assert missing.status_code == 404
    assert client.get(f"/api/calls/CALL-NOPE/utterances/{r['utterance_id']}/audio").status_code == 404
    audio = client.get(f"/api/calls/{sid}/utterances/{r['utterance_id']}/audio")
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF" and int(audio.headers["x-audio-duration-ms"]) > 1000
