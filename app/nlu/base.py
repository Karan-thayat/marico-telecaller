"""The typed contract between language understanding and the backend.

Any parser (rules or LLM) must return a `ParsedTurn`. It carries what the retailer SAID, never what should be done:
there is no field for prices, stock, order confirmation or order creation.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

Intent = Literal[
    "go_ahead", "wrong_person", "busy", "callback_request", "opt_out", "human_request", "complaint", "discount_request",
    "competitor_signal", "not_interested", "shelf_low", "shelf_ok", "order_items", "change_quantity", "remove_item",
    "ask_price", "ask_stock", "ask_catalogue", "ask_recommendation", "done", "repeat", "goodbye", "greeting",
    "switch_language", "budget", "cancel_order", "override_request", "ask_why",
]


class ItemMention(BaseModel):
    keywords: list[str] = Field(default_factory=list)     # canonical catalogue words, e.g. ["saffola", "gold"]
    pack: tuple[int, str] | None = None                   # measure as said, normalised: (500, "ml"), (1000, "g")
    quantity: int | None = None                           # only when a count unit was attached ("10 piece")
    numbers: list[int] = Field(default_factory=list)      # bare numbers; the backend decides pack vs quantity
    unit: Literal["unit", "box", "dozen"] | None = None
    relative: Literal["same_as_last", "more_than_last", "vague"] | None = None
    size_word: Literal["small", "large"] | None = None
    increment: bool = False                               # "5 more"
    quantity_issue: Literal["fractional", "conflict", "unclear"] | None = None     # "half a piece", "six pieces a dozen", "<?> dozen": ask, never guess
    # What the retailer is doing with this item in this clause. Only "order" items may change the basket.
    role: Literal["order", "price", "stock", "remove", "need", "complaint"] = "order"
    raw: str = ""


class TimeMention(BaseModel):
    at: datetime | None = None          # resolved local time, if one could be derived
    explicit_clock: bool = False        # the retailer said a clock time ("5 baje", "after 5 pm", "in 2 hours")
    raw: str = ""


class ParsedTurn(BaseModel):
    text: str
    language: Literal["hi", "hinglish", "en", "mr", "unknown"] = "unknown"
    intents: list[Intent] = Field(default_factory=list)
    items: list[ItemMention] = Field(default_factory=list)
    numbers: list[int] = Field(default_factory=list)      # every bare number, in order (for slot answers)
    packs: list[tuple[int, str]] = Field(default_factory=list)
    new_quantity: int | None = None                       # target of a "make it 15" style change
    old_quantity: int | None = None                       # the quantity being replaced ("10 nahi 15" -> 10)
    ordinal: int | None = None                            # "the first one" -> 1, "last one" -> -1 (a basket line reference)
    budget_kind: Literal["strict", "preference"] | None = None
    budget_clear: bool = False
    fallback_reason: str | None = None                    # why a requested provider was not used for this turn
    time: TimeMention | None = None
    yes: Literal["strong", "weak", "negative", "none"] = "none"
    switch_to: Literal["hi", "en", "mr"] | None = None
    amount_paise: int | None = None
    unknown_tokens: int = 0                               # content words no vocabulary recognised (possible mis-hearing)
    parser: str = "rules"

    def has(self, *intents: str) -> bool:
        return any(i in self.intents for i in intents)

    @property
    def orders(self) -> list[ItemMention]:
        return [i for i in self.items if i.role == "order"]

    def with_role(self, *roles: str) -> list[ItemMention]:
        return [i for i in self.items if i.role in roles]


class NLU(Protocol):
    name: str

    def parse(self, text: str, now: datetime, vocabulary: set[str], context: dict | None = None) -> ParsedTurn: ...
