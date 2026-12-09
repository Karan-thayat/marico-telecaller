import io
import json

from starlette.testclient import TestClient

from app import config, server
from app.nlu import gemini


def test_gemini_order_and_provider_evidence(conn, monkeypatch):
    monkeypatch.setattr(config, "NLU_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "test-key")

    def respond(request, timeout):
        assert request.full_url.endswith(f"/models/{config.GEMINI_MODEL}:generateContent")
        assert request.get_header("X-goog-api-key") == "test-key"
        payload = json.loads(request.data)
        assert payload["toolConfig"]["functionCallingConfig"]["allowedFunctionNames"] == ["report_turn"]
        opening = "Retailer said: Haan ji" in payload["contents"][0]["parts"][0]["text"]
        args = {"language": "hinglish", "intents": ["go_ahead"] if opening else ["order_items"],
                "items": [] if opening else [{"keywords": ["parachute"], "pack_value": 500, "pack_unit": "ml",
                                             "quantity": 6, "unit": "unit", "role": "order"}]}
        call = {"functionCall": {"name": "report_turn", "args": args}}
        return io.BytesIO(json.dumps({"candidates": [{"finishReason": "STOP", "content": {"parts": [call]}}]}).encode())

    monkeypatch.setattr(gemini.urllib.request, "urlopen", respond)
    client = TestClient(server.app)
    assert not client.get("/api/health").json()["nlu_info"]["llm_live_verified"]
    start = client.post("/api/calls", json={"retailer_id": "R064"}).json()
    path = f"/api/calls/{start['session_id']}/turn"
    client.post(path, json={"text": "Haan ji, boliye"})
    turn = client.post(path, json={"text": "Parachute 500 ml ke 6 piece"}).json()
    assert turn["nlu"] == {"requested": "gemini", "used": "gemini", "fallback_reason": None}
    assert turn["basket_total"] == "1056.00" and turn["basket"]["lines"][0]["quantity"] == 6
    assert client.get("/api/state").json()["orders"] == []
    assert client.get("/api/health").json()["nlu_info"]["llm_live_verified"]
    monkeypatch.setattr(config, "GEMINI_MODEL", "another-model")
    assert not client.get("/api/health").json()["nlu_info"]["llm_live_verified"]


def test_gemini_missing_key_and_untrusted_output_use_rules(conn, monkeypatch):
    from tests.helpers import Call

    monkeypatch.setattr(config, "NLU_PROVIDER", "gemini")
    call = Call(conn)
    call.say("Haan ji, boliye")
    assert call.r["nlu"]["fallback_reason"] == "no_api_key"
    args = {"language": "en", "intents": ["order_items"], "items": [{"keywords": ["parachute"], "quantity": 99}]}
    result = {"finishReason": "STOP", "content": {"parts": [{"functionCall": {"name": "report_turn", "args": args}}]}}
    call.nlu = gemini.GeminiNLU(transport=lambda _: {"candidates": [result]})
    call.say("Parachute 500 ml ke 6 piece")
    assert call.basket == {"P001": 6}
    assert call.r["nlu"]["fallback_reason"] == "model_quantity_not_in_utterance"
    result["finishReason"] = "MAX_TOKENS"
    call.say("bas")
    assert call.r["nlu"]["fallback_reason"] == "incomplete_model_response"
