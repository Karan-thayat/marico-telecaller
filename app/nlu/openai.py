"""Parse a retailer turn with the OpenAI Responses API."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .. import config
from .llm import LLMUnavailable, StructuredNLU, TOOL


class OpenAINLU(StructuredNLU):
    name = "openai"

    def __init__(self, transport=None, model: str | None = None):
        super().__init__(transport or self._generate, model or config.OPENAI_MODEL)

    def _generate(self, payload: dict) -> dict:
        if not config.OPENAI_API_KEY:
            raise LLMUnavailable("no_api_key")
        request = urllib.request.Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {config.OPENAI_API_KEY}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=config.LLM_TIMEOUT_SECONDS) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                try:
                    error = json.load(exc)["error"]
                except (ValueError, KeyError, TypeError):
                    error = {}
                if isinstance(error, dict) and (error.get("type") == "insufficient_quota" or
                                                error.get("code") in ("insufficient_quota", "credit_balance_exhausted")):
                    raise LLMUnavailable("openai_insufficient_quota") from exc
            raise

    def _report_turn(self, system: str, user: str) -> dict:
        tool = {"type": "function", "name": TOOL["name"], "description": TOOL["description"],
                "parameters": TOOL["input_schema"], "strict": False}
        response = self.transport({
            "model": self.model, "instructions": system, "input": user, "store": False,
            "tools": [tool], "tool_choice": {"type": "function", "name": TOOL["name"]},
            "parallel_tool_calls": False,
        })
        if response.get("status") != "completed":
            raise LLMUnavailable("incomplete_model_response")
        calls = [item for item in response["output"] if item.get("type") == "function_call"]
        if len(calls) != 1 or calls[0].get("name") != TOOL["name"]:
            raise ValueError("expected one report_turn function call")
        return json.loads(calls[0]["arguments"])
