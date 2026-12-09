"""Recommendation rules: what to suggest, how much, and the single cross-sell.

Everything here is a transparent heuristic over the workbook, not a forecast. Each recommendation carries the facts
used to explain it. Stock is always the retailer's mapped distributor's stock.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from . import catalog, config
from .eligibility import days_since


@dataclass
class HistoryItem:
    sku_id: str
    family: str
    brand: str
    category: str
    last_qty: int
    prev_qty: int
    avg_monthly_qty: int
    days_since: int
    order_date: str
    stock: int | None            # None = no stock row = unverified
    price_paise: int
    moq: int
    due_ratio: float


@dataclass
class Recommendation:
    sku_id: str
    quantity: int
    kind: str                    # replenish | history | trade_up | hint
    score: float
    facts: dict = field(default_factory=dict)


def retailer_profile(conn: sqlite3.Connection, retailer_id: str) -> dict:
    row = conn.execute("SELECT r.*, p.calling_window, p.preferred_brands, p.purchase_frequency_days, p.typical_order_value_inr, "
                       "p.cross_sell_opportunity FROM retailers r JOIN preferences p USING (retailer_id) WHERE r.retailer_id = ?",
                       (retailer_id,)).fetchone()
    if row is None:
        raise KeyError(retailer_id)
    return dict(row)


def history(conn: sqlite3.Connection, retailer_id: str, today: date) -> list[HistoryItem]:
    """Purchase history joined to catalogue and to the retailer's own distributor's stock."""
    prof = retailer_profile(conn, retailer_id)
    freq = prof["purchase_frequency_days"]
    rows = conn.execute(
        "SELECT h.*, p.product_name, p.brand, p.category, p.billing_price_paise, p.moq_units, i.available_units "
        "FROM purchase_history h JOIN products p USING (sku_id) "
        "LEFT JOIN inventory i ON i.sku_id = h.sku_id AND i.distributor_id = ? WHERE h.retailer_id = ? ORDER BY h.sku_id",
        (prof["distributor_id"], retailer_id)).fetchall()
    out = []
    for r in rows:
        d = days_since(r["order_date"], today)
        out.append(HistoryItem(r["sku_id"], r["product_name"], r["brand"], r["category"], r["last_qty"], r["prev_qty"],
                               r["avg_monthly_qty"], d, r["order_date"], r["available_units"], r["billing_price_paise"],
                               r["moq_units"], round(d / freq, 2)))
    return out


def suggest_quantity(item: HistoryItem, freq_days: int, shelf: str | None = None, budget_left_paise: int | None = None) -> tuple[int, dict]:
    """Starting quantity = monthly average x purchase cadence / 30, compared with the last order, then adjusted.

    Returns (quantity, facts). Quantity 0 means "do not suggest" (no stock, below MOQ, or retailer is stocked).
    """
    cycle = max(1, round(item.avg_monthly_qty * freq_days / 30))
    facts = {"cycle_need": cycle, "last_qty": item.last_qty, "avg_monthly_qty": item.avg_monthly_qty, "freq_days": freq_days}
    qty = cycle
    if abs(item.last_qty - cycle) > 0.5 * cycle:          # last order disagrees strongly with the average: meet halfway
        qty = max(1, round((cycle + item.last_qty) / 2))
        facts["adjusted_for"] = "last_order"
    if shelf == "out":                                    # retailer says the shelf is empty: do not suggest less than last time
        qty = max(qty, item.last_qty)
        facts["adjusted_for"] = "shelf_empty"
    elif shelf == "ok":
        return 0, {**facts, "skipped": "retailer_stocked"}
    if budget_left_paise is not None:
        affordable = budget_left_paise // item.price_paise
        if affordable < qty:
            qty, facts["capped_by"] = int(affordable), "budget"
    if item.stock is None:
        return 0, {**facts, "skipped": "stock_unverified"}
    if qty > item.stock:
        qty, facts["capped_by"] = item.stock, "stock"
    if qty < item.moq:
        return 0, {**facts, "skipped": "below_moq_or_no_stock"}
    return qty, facts


def rank(conn: sqlite3.Connection, retailer_id: str, today: date, need_keywords: set[str] | None = None,
         exclude: set[str] | None = None, shelf: dict[str, str] | None = None, budget_left_paise: int | None = None) -> list[Recommendation]:
    """Rank prior purchases by stated need, replenishment timing and mapped-distributor availability."""
    prof = retailer_profile(conn, retailer_id)
    products = catalog.load_products(conn)
    need_keywords, exclude, shelf = need_keywords or set(), exclude or set(), shelf or {}
    out = []
    for item in history(conn, retailer_id, today):
        if item.sku_id in exclude:
            continue
        p = products[item.sku_id]
        need = bool(need_keywords) and need_keywords <= p.all_tokens
        if need_keywords and not need:
            continue
        qty, facts = suggest_quantity(item, prof["purchase_frequency_days"], shelf.get(item.family), budget_left_paise)
        if qty <= 0:
            continue
        score = (2.0 if need else 0.0) + min(item.due_ratio, 2.0) + (0.3 if (item.stock or 0) >= qty else 0.0)
        facts.update({"days_since": item.days_since, "due_ratio": item.due_ratio, "stock": item.stock, "matches_stated_need": need})
        out.append(Recommendation(item.sku_id, qty, "replenish", round(score, 2), facts))
    out.sort(key=lambda r: (-r.score, r.sku_id))
    return out


def _hint_candidates(hint: str, products: dict[str, catalog.Product], basket: set[str]) -> tuple[str, list[str]]:
    """Translate the free-text Cross_Sell_Opportunity hint into candidate SKUs. Returns (kind, skus)."""
    text = hint.lower()
    if "no clear" in text:
        return "none", []
    m = re.search(r"(\w+)\s+(\d+\s*\w+)\s+to\s+(\d+\s*\w+)\s+trade-up", text)
    if m:
        brand = m.group(1)
        try:
            src, dst = catalog.parse_pack(m.group(2)), catalog.parse_pack(m.group(3))
        except ValueError:
            return "none", []
        default = catalog.BRAND_DEFAULT_FAMILY.get(brand)
        fam = [p for p in products.values() if brand in p.brand_tokens and (default is None or p.family == default)]
        has_src = any(p.sku_id in basket and p.measure == src for p in fam)
        return ("trade_up", [p.sku_id for p in fam if p.measure == dst]) if has_src else ("none", [])
    families = sorted({p.family for p in products.values()}, key=len, reverse=True)
    named = [f for f in families if f.lower() in text]
    if named:
        return "hint", [p.sku_id for p in products.values() if p.family in named]
    brands = [p for p in products.values() if p.brand.lower() in text]
    if "personal care" in text:
        brands = [p for p in brands if p.category.lower() == "personal care"]
    return ("hint", [p.sku_id for p in brands]) if brands else ("none", [])


def pick_cross_sell(conn: sqlite3.Connection, retailer_id: str, today: date, basket: dict[str, int]) -> Recommendation | None:
    """At most one contextual cross-sell or pack upgrade, stock-checked, never something already in the basket."""
    if not basket:
        return None
    prof = retailer_profile(conn, retailer_id)
    products = catalog.load_products(conn)
    hist = {h.sku_id: h for h in history(conn, retailer_id, today)}
    in_basket = set(basket)
    basket_families = {products[s].family for s in in_basket}
    freq = prof["purchase_frequency_days"]

    def stock_of(sku: str) -> int | None:
        row = conn.execute("SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?", (prof["distributor_id"], sku)).fetchone()
        return None if row is None else row["available_units"]

    kind, skus = _hint_candidates(prof["cross_sell_opportunity"], products, in_basket)
    candidates: list[Recommendation] = []
    for sku in skus:
        if sku in in_basket or (kind != "trade_up" and products[sku].family in basket_families):
            continue
        stock = stock_of(sku)
        if not stock or stock < products[sku].moq_units:
            continue
        h = hist.get(sku)
        if h is not None:
            qty, facts = suggest_quantity(h, freq)
            if qty <= 0:
                continue
            rec_kind = "trade_up" if kind == "trade_up" else "history"
            facts.update({"days_since": h.days_since, "due_ratio": h.due_ratio, "stock": stock, "hint": prof["cross_sell_opportunity"], "in_history": True})
            candidates.append(Recommendation(sku, qty, rec_kind, 2.0 + min(h.due_ratio, 2.0), facts))
        else:
            # Not in purchase history: may be offered only as a suggestion, never described as something they buy.
            qty = max(products[sku].moq_units, 1)
            if kind == "trade_up":
                src_qty = max((basket[s] for s in in_basket if products[s].family == products[sku].family), default=0)
                qty = max(1, min(stock, round(src_qty * 0.4)))
            candidates.append(Recommendation(sku, qty, "trade_up" if kind == "trade_up" else "hint", 1.0,
                                             {"stock": stock, "hint": prof["cross_sell_opportunity"], "in_history": False}))
    if not candidates:
        # Fallback: the most overdue regular purchase from a family not yet in the basket.
        for h in hist.values():
            if h.sku_id in in_basket or h.family in basket_families or h.due_ratio < config.CROSS_SELL_MIN_DUE_RATIO:
                continue
            qty, facts = suggest_quantity(h, freq)
            if qty <= 0:
                continue
            facts.update({"days_since": h.days_since, "due_ratio": h.due_ratio, "stock": h.stock, "in_history": True})
            candidates.append(Recommendation(h.sku_id, qty, "history", min(h.due_ratio, 2.0), facts))
    if not candidates:
        return None
    candidates.sort(key=lambda r: (-r.score, r.sku_id))
    return candidates[0]
