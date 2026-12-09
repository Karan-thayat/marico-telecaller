import io
import json
import urllib.request

from app import clock, config
from app.nlu import make_nlu


def test_openai_responses_api_parses_one_turn(conn, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(config, "NLU_PROVIDER", "openai")
    parser = make_nlu()

    def respond(request, timeout):
        assert request.full_url == "https://api.openai.com/v1/responses"
        assert request.get_header("Authorization") == "Bearer test-key"
        payload = json.loads(request.data)
        assert payload["store"] is False and payload["model"] == config.OPENAI_MODEL
        assert payload["tool_choice"] == {"type": "function", "name": "report_turn"}
        args = {"language": "en", "intents": ["order_items"], "items": [
            {"role": "order", "keywords": ["parachute"], "pack_value": 500, "pack_unit": "ml", "quantity": 6}
        ]}
        call = {"type": "function_call", "name": "report_turn", "arguments": json.dumps(args)}
        return io.BytesIO(json.dumps({"status": "completed", "output": [call]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    turn = parser.parse("6 pieces of Parachute 500 ml", clock.get_now(conn), {"parachute"})
    assert turn.parser == "openai" and turn.items[0].quantity == 6


def test_openai_fallback_on_missing_key_or_incomplete_output(conn):
    from app.nlu.openai import OpenAINLU

    now = clock.get_now(conn)
    turn = OpenAINLU().parse("yes", now, set())
    assert turn.parser == "rules(fallback)" and turn.fallback_reason == "no_api_key"
    parser = OpenAINLU(transport=lambda payload: {"status": "incomplete", "output": []})
    result = parser.parse("Parachute 500 ml ke 6 piece", now, {"parachute"})
    assert result.fallback_reason == "incomplete_model_response" and result.items[0].quantity == 6


def test_exhausted_openai_credit_is_distinct_from_temporary_rate_limit(conn, monkeypatch):
    from urllib.error import HTTPError

    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-key")
    for code, reason in (("credit_balance_exhausted", "openai_insufficient_quota"),
                         ("rate_limit_exceeded", "http_429_rate_limited")):
        def limited(request, timeout):
            body = io.BytesIO(json.dumps({"error": {"code": code}}).encode())
            raise HTTPError(request.full_url, 429, "Too Many Requests", {}, body)

        monkeypatch.setattr(urllib.request, "urlopen", limited)
        result = make_nlu("openai").parse("yes", clock.get_now(conn), set())
        assert result.parser == "rules(fallback)" and result.fallback_reason == reason
