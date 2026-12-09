"""Interpret retailer turns with the Gemini generateContent API."""
from __future__ import annotations

import json
import urllib.request
from urllib.parse import quote

from .. import config
from .llm import LLMUnavailable, StructuredNLU, TOOL


class GeminiNLU(StructuredNLU):
    name = "gemini"

    def __init__(self, transport=None, model: str | None = None):
        super().__init__(transport or self._generate, model or config.GEMINI_MODEL)

    def _generate(self, payload: dict) -> dict:
        if not config.GEMINI_API_KEY:
            raise LLMUnavailable("no_api_key")
        model = quote(self.model.removeprefix("models/"), safe="")
        request = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": config.GEMINI_API_KEY},
        )
        with urllib.request.urlopen(request, timeout=config.LLM_TIMEOUT_SECONDS) as response:
            return json.load(response)

    def _report_turn(self, system: str, user: str) -> dict:
        declaration = {"name": TOOL["name"], "description": TOOL["description"],
                       "parametersJsonSchema": TOOL["input_schema"]}
        data = self.transport({
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "tools": [{"functionDeclarations": [declaration]}],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": [TOOL["name"]]}},
        })
        candidate = data["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            raise LLMUnavailable("incomplete_model_response")
        calls = [part["functionCall"] for part in candidate["content"]["parts"] if "functionCall" in part]
        if len(calls) != 1 or calls[0].get("name") != TOOL["name"]:
            raise ValueError("expected one report_turn function call")
        return calls[0]["args"]
