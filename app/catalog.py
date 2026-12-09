"""Product catalogue access and SKU resolution.

Resolution is data-driven from Product_Master: a mention is a set of canonical keywords (brand and variant words) plus
an optional pack measure. The resolver never guesses between packs or products; it returns the candidates so the
dialogue can ask one clarifying question.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

# Name tokens that never distinguish one product family from another on their own.
OPTIONAL_TOKENS = {"oil", "hair", "naturals", "advansed", "vera"}
# When only the brand is said, this family is meant (it is the brand's plain, unqualified product).
BRAND_DEFAULT_FAMILY = {"parachute": "Parachute Coconut Oil"}


@dataclass(frozen=True)
class Product:
    sku_id: str
    brand: str
    product_name: str
    pack_size: str
    category: str
    mrp_paise: int
    billing_price_paise: int
    selling_unit: str
    moq_units: int

    @property
    def family(self) -> str:
        return self.product_name

    @property
    def measure(self) -> tuple[int, str]:
        return parse_pack(self.pack_size)

    @property
    def brand_tokens(self) -> frozenset[str]:
        return frozenset({self.brand.lower().replace(" ", "")})

    @property
    def variant_tokens(self) -> frozenset[str]:
        brand_words = set(self.brand.lower().split())
        words = [w for w in self.product_name.lower().split() if w not in brand_words]
        return frozenset(w for w in words if w not in OPTIONAL_TOKENS)

    @property
    def all_tokens(self) -> frozenset[str]:
        brand_words = set(self.brand.lower().split())
        words = {w for w in self.product_name.lower().split() if w not in brand_words}
        return frozenset(words | self.brand_tokens)

    def as_dict(self) -> dict:
        return {"sku_id": self.sku_id, "brand": self.brand, "product_name": self.product_name, "pack_size": self.pack_size,
                "category": self.category, "mrp_paise": self.mrp_paise, "billing_price_paise": self.billing_price_paise,
                "selling_unit": self.selling_unit, "moq_units": self.moq_units}


def parse_pack(text: str) -> tuple[int, str]:
    """'500 ml' -> (500, 'ml'); '1 litre' -> (1000, 'ml'); '1 kg' -> (1000, 'g')."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)\s*$", text)
    if not m:
        raise ValueError(f"unparseable pack size {text!r}")
    value, unit = float(m.group(1)), m.group(2).lower()
    if unit in ("ml",):
        return int(value), "ml"
    if unit in ("l", "litre", "liter", "litres", "liters", "ltr"):
        return int(value * 1000), "ml"
    if unit in ("g", "gm", "gram", "grams"):
        return int(value), "g"
    if unit in ("kg", "kilo"):
        return int(value * 1000), "g"
    raise ValueError(f"unknown pack unit in {text!r}")


def load_products(conn: sqlite3.Connection) -> dict[str, Product]:
    return {r["sku_id"]: Product(**dict(r)) for r in conn.execute("SELECT * FROM products ORDER BY sku_id")}


def vocabulary(products: dict[str, Product]) -> set[str]:
    """Every canonical keyword the catalogue understands (used by the parsers)."""
    vocab: set[str] = set()
    for p in products.values():
        vocab |= p.all_tokens
    return vocab


@dataclass
class Resolution:
    status: str                      # resolved | need_pack | need_product | volume | unknown
    skus: list[str]                  # candidates, in catalogue order
    families: list[str]
    pack_mismatch: bool = False      # a measure was said that matches no pack of the candidates


def resolve(products: dict[str, Product], keywords: set[str], pack: tuple[int, str] | None = None,
            within: list[str] | None = None) -> Resolution:
    """Map (keywords, pack) to SKUs. `within` restricts to earlier candidates when answering a clarification."""
    pool = [products[s] for s in within] if within else list(products.values())
    known = {k for k in keywords if any(k in p.all_tokens for p in products.values())}
    if not known and not within:
        return Resolution("unknown", [], [])
    matches = [p for p in pool if known <= p.all_tokens]
    if not matches:
        return Resolution("unknown", [], [])

    variant_said = {k for k in known if any(k in p.variant_tokens for p in matches)}
    # Prefer families whose distinguishing words were all said ("saffola oats" is not "masala oats").
    exact = [p for p in matches if p.variant_tokens and p.variant_tokens <= known]
    if exact:
        matches = exact
    elif not variant_said:
        brands = {next(iter(p.brand_tokens)) for p in matches}
        if len(brands) == 1:
            default = BRAND_DEFAULT_FAMILY.get(next(iter(brands)))
            in_default = [p for p in matches if p.family == default]
            in_pack = [p for p in matches if pack and p.measure == pack]
            # A pack that exists only outside the default family (e.g. "Parachute 100 g") still resolves by pack.
            if in_default and not (pack and in_pack and not any(p.family == default for p in in_pack)):
                matches = in_default

    pack_mismatch = False
    if pack:
        by_pack = [p for p in matches if p.measure == pack]
        if by_pack:
            matches = by_pack
        else:
            pack_mismatch = True

    families = list(dict.fromkeys(p.family for p in matches))
    skus = [p.sku_id for p in matches]
    if len(families) > 1:
        return Resolution("need_product", skus, families, pack_mismatch)
    if pack_mismatch:
        same_dimension = [p for p in matches if p.measure[1] == pack[1]]
        divisible = [p for p in same_dimension if pack[0] % p.measure[0] == 0 and pack[0] // p.measure[0] >= 1]
        if divisible:
            return Resolution("volume", [p.sku_id for p in divisible], families, True)
        return Resolution("need_pack", skus, families, True)
    if len(skus) == 1:
        return Resolution("resolved", skus, families)
    return Resolution("need_pack", skus, families)
