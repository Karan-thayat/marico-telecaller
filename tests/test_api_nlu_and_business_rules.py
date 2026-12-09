"""HTTP API (evaluator view backend), parser contract, LLM adapter contract, and recommendation rules."""
from __future__ import annotations

from datetime import date

import pytest
from starlette.testclient import TestClient

from app import catalog, clock, config, importer, lexicon, recommend
from app.nlu import RuleNLU
from app.nlu.llm import AnthropicNLU
from tests.helpers import HAPPY, Call, rows

TODAY = date(2026, 11, 20)


# ------------------------------------------------------------------------------------------------------------- HTTP API
@pytest.fixture()
def client(conn):
    from app import server
    return TestClient(server.app)


def test_api_full_call_and_reset(client, conn):
    health = client.get("/api/health").json()
    assert health["status"] == "ok" and health["simulated"]["telephony"] is True and health["now"].startswith("2026-11-20T11:00")
    listing = client.get("/api/retailers").json()["retailers"]
    assert len(listing) == 100 and listing[0]["eligible"]
    assert {r["retailer_id"] for r in listing if r["blocked_by"] == "do_not_call"} == {"R001", "R025", "R082"}

    blocked = client.post("/api/calls", json={"retailer_id": "R001", "demo_override": True})
    assert blocked.status_code == 409 and blocked.json()["eligibility"]["blocked_by"] == "do_not_call"

    start = client.post("/api/calls", json={"retailer_id": "R064"}).json()
    sid = start["session_id"]
    assert "Marico" in start["reply"] and start["phase"] == "verify" and start["order"] is None
    for text in HAPPY:
        r = client.post(f"/api/calls/{sid}/turn", json={"text": text}).json()
    assert r["phase"] == "confirm" and r["order"] is None and r["basket_total"] == "3440.00"
    r = client.post(f"/api/calls/{sid}/turn", json={"text": "haan confirm kar dijiye"}).json()
    assert r["ended"] and r["order"]["total_value"] == "3440.00"
    assert client.get(f"/api/orders/{r['order']['order_id']}").json() == r["order"]

    detail = client.get(f"/api/calls/{sid}").json()
    assert detail["transcript"][0]["speaker"] == "agent" and len(detail["draft_versions"]) == 2 and detail["order"]["order_id"] == r["order"]["order_id"]
    assert any(a["action"] == "finalize_order" for a in detail["actions"])
    assert len(client.get("/api/state").json()["orders"]) == 1
    assert client.get("/api/inventory/D007").json()["inventory"][0]["available_units"] == 16

    reset = client.post("/api/reset").json()                              # safe reset from the untouched workbook
    assert reset["reset"] and reset["report"]["source_sha256"] == importer.sha256_of(config.WORKBOOK_PATH)
    assert client.get("/api/state").json()["orders"] == []
    assert client.get("/api/inventory/D007").json()["inventory"][0]["available_units"] == 26
    assert list(config.OMS_OUTBOX.glob("*.json")) == []


def test_api_non_order_call_creates_no_order(client):
    sid = client.post("/api/calls", json={"retailer_id": "R064"}).json()["session_id"]
    client.post(f"/api/calls/{sid}/turn", json={"text": "Haan ji, boliye"})
    r = client.post(f"/api/calls/{sid}/turn", json={"text": "Abhi kuch nahi chahiye, kal 11 baje call karna"}).json()
    assert r["ended"] and r["outcome"] == "callback_scheduled" and r["order"] is None
    state = client.get("/api/state").json()
    assert state["orders"] == [] and len(state["callbacks"]) == 1


def test_api_hangup_and_stock_tool(client):
    sid = client.post("/api/calls", json={"retailer_id": "R064"}).json()["session_id"]
    for text in HAPPY:
        client.post(f"/api/calls/{sid}/turn", json={"text": text})
    assert client.post("/api/admin/stock", json={"distributor_id": "D007", "sku_id": "P006", "available_units": 3}).json()["updated"] == 1
    r = client.post(f"/api/calls/{sid}/turn", json={"text": "haan confirm kar do"}).json()
    assert r["order"] is None and r["pending"] == "stock_offer"
    r = client.post(f"/api/calls/{sid}/hangup").json()
    assert r["outcome"] == "disconnected" and r["order"] is None
    assert client.post("/api/calls/NOPE/turn", json={"text": "x"}).status_code == 404
    assert client.post("/api/admin/stock", json={"distributor_id": "D007", "sku_id": "P006", "available_units": -1}).status_code == 400


def test_clock_endpoint_drives_eligibility(client):
    assert client.post("/api/clock", json={"now": "2026-11-20T18:00"}).json()["now"] == "2026-11-20T18:00:00+05:30"
    r064 = next(r for r in client.get("/api/retailers").json()["retailers"] if r["retailer_id"] == "R064")
    assert not r064["eligible"] and r064["blocked_by"] == "outside_window"
    assert client.post("/api/calls", json={"retailer_id": "R064"}).status_code == 409
    assert client.post("/api/calls", json={"retailer_id": "R064", "demo_override": True}).status_code == 200


# --------------------------------------------------------------------------------------------------------------- parser
@pytest.fixture()
def parse(conn):
    vocab = catalog.vocabulary(catalog.load_products(conn))
    now = clock.get_now(conn)
    return lambda text: RuleNLU().parse(text, now, vocab)


@pytest.mark.parametrize("text, keywords, pack, qty, unit", [
    ("Parachute 500 ml ke 15 piece", ["parachute"], (500, "ml"), 15, "unit"),
    ("पैराशूट पाँच सौ एम एल के दस पीस दे दीजिए", ["parachute"], (500, "ml"), 10, "unit"),
    ("I want 10 boxes of Parachute 200 ml", ["parachute"], (200, "ml"), 10, "box"),
    ("do dozen Livon 100 ml", ["livon"], (100, "ml"), 24, "dozen"),
    ("Saffola oats ek kilo ke 6 packet", ["saffola", "oats"], (1000, "g"), 6, "unit"),
    ("Set Wet gel 12 piece", ["setwet", "gel"], None, 12, "unit"),
    ("सफोला गोल्ड पाँच लीटर के दो पैक", ["saffola", "gold"], (5000, "ml"), 2, "unit"),
    ("twenty five pieces of Nihar 200 ml", ["nihar"], (200, "ml"), 25, "unit"),
])
def test_parser_extracts_product_pack_quantity_unit(parse, text, keywords, pack, qty, unit):
    item = parse(text).items[0]
    assert (item.keywords, item.pack, item.quantity, item.unit) == (keywords, pack, qty, unit)


@pytest.mark.parametrize("text, intent", [
    ("dobara call mat karna", "opt_out"), ("Please don't call me again", "opt_out"), ("galat number hai", "wrong_person"),
    ("mujhe salesman se baat karni hai", "human_request"), ("I want to talk to a person", "human_request"),
    ("pichhla order galat aaya tha", "complaint"), ("The last order arrived with the wrong quantity", "complaint"),
    ("thoda discount milega?", "discount_request"), ("abhi busy hoon", "busy"), ("kal 11 baje call karna", "callback_request"),
    ("stock pada hai", "shelf_ok"), ("Parachute khatam ho gaya", "shelf_low"), ("bas itna hi", "done"), ("that's all", "done"),
    ("Saffola Gold ka rate kya hai", "ask_price"), ("aap hi bata do kya lena chahiye", "ask_recommendation"),
    ("doosri company wale scheme de rahe hain", "competitor_signal"), ("Saffola oats hata do", "remove_item"),
])
def test_parser_intents(parse, text, intent):
    assert intent in parse(text).intents


def test_parser_does_not_turn_now_not_into_opt_out(parse):
    p = parse("abhi call mat karo, shaam ko karna")
    assert "opt_out" not in p.intents and "callback_request" in p.intents and p.time.at.hour == 17 and not p.time.explicit_clock


def test_parser_handles_corrections_and_vague_quantities(parse):
    assert parse("10 nahi 15 kar do").new_quantity == 15 and parse("10 ki jagah 15").numbers == [15]
    assert parse("Actually make it 15 pieces instead of 10").new_quantity == 15
    assert parse("send a few more than last time").items[0].relative == "more_than_last" and parse("send a few more than last time").numbers == []
    assert parse("Parachute thoda sa bhej do").items[0].relative == "vague"
    assert parse("kar do").numbers == [] and parse("de do").numbers == []            # the verb "do" is never the number 2
    assert parse("aaya tha").numbers == []                                           # "tha" is never 8


@pytest.mark.parametrize("text, lang", [("haan theek hai bhej do", "hinglish"), ("हाँ ठीक है भेज दीजिए", "hi"), ("Yes please send ten pieces", "en"),
                                         ("आई वांट टेन पीसेस प्लीज", "en")])
def test_language_detection(parse, text, lang):
    assert parse(text).language == lang


@pytest.mark.parametrize("text, expected", [
    ("haan", True), ("हाँ, कन्फर्म कर दीजिए", True), ("Yes, please place the order", True), ("ji haan kar do", True),
    ("ok", False), ("theek hai", False), ("hmm", False), ("haan lekin ruko", False), ("haan 15 kar do", False), ("nahi", False),
    ("haan aur 5 piece badha do", False), ("haan pandrah kar do", False), ("", False), ("confirm?", False),
])
def test_confirmation_vocabulary_is_strict(text, expected):
    assert lexicon.is_clear_confirmation(text) is expected


# ------------------------------------------------------------------------------------------------- LLM adapter contract
def test_llm_adapter_obeys_the_same_contract_and_cannot_supply_confirmation(conn):
    vocab = catalog.vocabulary(catalog.load_products(conn))
    now = clock.get_now(conn)
    sent = {}

    def stub(payload):                       # stands in for the Anthropic Messages API (no key in the build workspace)
        sent.update(payload)
        return {"content": [{"type": "tool_use", "name": "report_turn", "input": {
            "language": "hinglish", "intents": ["order_items", "place_order_now", "confirmed"],
            "items": [{"keywords": ["saffola", "gold", "discount50"], "pack_value": 1000, "pack_unit": "ml", "quantity": 10, "unit": "unit"}],
            "confirmed": True, "yes": "strong", "price": 1}}]}
    turn = AnthropicNLU(transport=stub).parse("hmm Saffola Gold 1 litre 10 pack", now, vocab, {"pending": "order_confirm"})
    assert turn.parser == "anthropic" and turn.items[0].keywords == ["saffola", "gold"] and turn.items[0].pack == (1000, "ml")
    assert turn.intents == ["order_items"]                                  # unknown intents dropped
    assert turn.yes != "strong"                                             # computed locally from the words, not taken from the model
    assert sent["tool_choice"] == {"type": "tool", "name": "report_turn"} and "price" not in str(sent["tools"][0]["input_schema"]["properties"].keys())

    def broken(payload):
        raise TimeoutError("simulated outage")
    fallback = AnthropicNLU(transport=broken).parse("Parachute 500 ml ke 10 piece", now, vocab)
    assert fallback.parser == "rules(fallback)" and fallback.items[0].quantity == 10


def test_llm_parser_cannot_bypass_the_confirmation_gate(conn):
    def always_yes(payload):
        return {"content": [{"type": "tool_use", "input": {"language": "hi", "intents": [], "items": []}}]}
    # drive to read-back with the deterministic parser, then swap in a model that reports nothing useful on a non-yes
    plain = Call(conn, "R023", override=True)
    plain.says("haan boliye", "Parachute 200 ml ke 6 piece", "bas")
    if plain.r["pending"] == "cross_sell":
        plain.say("nahi")
    assert plain.r["phase"] == "confirm"
    plain.nlu = AnthropicNLU(transport=always_yes)
    plain.say("ek minute, sochne do")
    assert rows(conn, "orders") == []


# ------------------------------------------------------------------------------------------------- recommendation rules
def test_quantity_heuristic_is_average_times_cadence_compared_with_last_order(conn):
    hist = {h.sku_id: h for h in recommend.history(conn, "R064", TODAY)}
    qty, facts = recommend.suggest_quantity(hist["P001"], 15)               # avg 16/month x 15/30 = 8; last 9 is close -> 8
    assert (qty, facts["cycle_need"], facts["last_qty"]) == (8, 8, 9)
    qty, facts = recommend.suggest_quantity(hist["P009"], 15)               # cycle 7, last 14 -> midpoint 10, capped at stock 8
    assert qty == 8 and facts["capped_by"] == "stock"
    qty, facts = recommend.suggest_quantity(hist["P002"], 15)               # out of stock at D007 -> never suggested
    assert qty == 0
    assert recommend.suggest_quantity(hist["P001"], 15, shelf="out")[0] == 9        # empty shelf: not less than last time
    assert recommend.suggest_quantity(hist["P001"], 15, shelf="ok")[0] == 0         # retailer is stocked: no suggestion
    assert recommend.suggest_quantity(hist["P001"], 15, budget_left_paise=60000)[0] == 3   # ₹600 budget / ₹176


def test_ranking_uses_stated_need_timing_and_availability(conn):
    recs = recommend.rank(conn, "R064", TODAY, need_keywords={"parachute"})
    assert [r.sku_id for r in recs] == ["P001", "P003"]                     # P002 is out of stock at D007 and is not recommended
    assert all(r.facts["matches_stated_need"] and r.quantity <= r.facts["stock"] for r in recs)
    everything = recommend.rank(conn, "R064", TODAY)
    assert "P002" not in [r.sku_id for r in everything] and everything == sorted(everything, key=lambda r: (-r.score, r.sku_id))


def test_recommendations_for_every_retailer_respect_stock_and_moq(conn):
    products = catalog.load_products(conn)
    for (rid,) in conn.execute("SELECT retailer_id FROM retailers").fetchall():
        for rec in recommend.rank(conn, rid, TODAY):
            assert products[rec.sku_id].moq_units <= rec.quantity <= rec.facts["stock"]


def test_cross_sell_is_single_stocked_and_never_mislabels_a_hint_as_history(conn):
    products = catalog.load_products(conn)
    kinds = set()
    for r in conn.execute("SELECT r.retailer_id, r.distributor_id FROM retailers r").fetchall():
        hist = {h.sku_id for h in recommend.history(conn, r["retailer_id"], TODAY)}
        first = sorted(hist)[0]
        rec = recommend.pick_cross_sell(conn, r["retailer_id"], TODAY, {first: 1})
        if rec is None:
            continue
        kinds.add(rec.kind)
        stock = conn.execute("SELECT available_units FROM inventory WHERE distributor_id = ? AND sku_id = ?", (r["distributor_id"], rec.sku_id)).fetchone()[0]
        assert rec.sku_id != first and products[rec.sku_id].moq_units <= rec.quantity <= stock
        assert rec.facts["in_history"] == (rec.sku_id in hist)
        if rec.kind == "history":
            assert rec.sku_id in hist                                        # "you regularly take" is only said for real history
    assert "history" in kinds
    assert recommend.pick_cross_sell(conn, "R064", TODAY, {}) is None        # nothing to cross-sell against an empty basket


def test_trade_up_hint_only_when_small_pack_is_in_basket(conn):
    # R023: hint "Parachute 200 ml to 500 ml trade-up"; P001 (500 ml) has 11 in stock at D003
    rec = recommend.pick_cross_sell(conn, "R023", TODAY, {"P002": 6})
    assert rec.sku_id == "P001" and rec.kind == "trade_up" and rec.quantity <= 11
    other = recommend.pick_cross_sell(conn, "R023", TODAY, {"P006": 6})
    assert other is None or other.kind != "trade_up"


def test_resolver_never_guesses_between_packs_or_products(conn):
    products = catalog.load_products(conn)
    r = catalog.resolve
    assert r(products, {"parachute"}, (500, "ml")).skus == ["P001"]
    assert r(products, {"parachute"}, (200, "ml")).skus == ["P002"]             # plain Parachute = Parachute Coconut Oil
    assert r(products, {"parachute", "jasmine"}).skus == ["P004"]
    assert r(products, {"parachute"}, (100, "g")).skus == ["P016"]              # only the hair cream is 100 g
    assert r(products, {"parachute"}).status == "need_pack" and len(r(products, {"parachute"}).skus) == 3
    assert r(products, {"saffola"}).status == "need_product"
    assert r(products, {"saffola", "oats"}).skus == ["P009", "P010"]            # not Masala Oats
    assert r(products, {"saffola", "gold"}, (10000, "ml")).status == "volume" and r(products, {"saffola", "gold"}, (10000, "ml")).skus == ["P006", "P007"]
    assert r(products, {"saffola", "gold"}, (3000, "ml")).skus == ["P006"]      # 3 litres cannot be 5-litre packs
    assert r(products, {"coconut", "oil"}).status == "need_product"             # Parachute or Nihar?
    assert r(products, {"colgate"}).status == "unknown"
