"""Language understanding providers behind one typed contract (see base.ParsedTurn)."""
from __future__ import annotations

from .. import config
from .base import NLU, ItemMention, ParsedTurn, TimeMention
from .rules import RuleNLU


def make_nlu(provider: str | None = None) -> NLU:
    provider = provider or config.NLU_PROVIDER
    if provider == "anthropic":
        from .llm import AnthropicNLU
        return AnthropicNLU()
    if provider == "openai":
        from .openai import OpenAINLU
        return OpenAINLU()
    if provider == "gemini":
        from .gemini import GeminiNLU
        return GeminiNLU()
    return RuleNLU()


__all__ = ["NLU", "ItemMention", "ParsedTurn", "TimeMention", "RuleNLU", "make_nlu"]
