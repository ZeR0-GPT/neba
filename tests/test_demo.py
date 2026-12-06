"""Demo mode: the scripted shopper (not AI) drives the real agent loop, MCP shops and the wallet firewall."""
import pytest
from test_e2e import MANDATE, env      # noqa: F401  (env is a fixture)
from mandati.demo_agent import parse

ALL = MANDATE | {"categories": ["shoes", "coffee", "headphones", "backpack", "laptop", "petfood"]}

@pytest.mark.parametrize("text,mode,category,price", [
    ("მაჩვენე ლეპტოპები", "show", "laptop", None),
    ("კალათაში დაამატე ყავის მარცვალი", "basket", "coffee", None),
    ("მიყიდე ძაღლის საკვები 60 ლარამდე", "buy", "petfood", 60),
    ("buy cat food under 45", "buy", "petfood", 45),
    ("იყიდე", "pay_basket", None, None),
    ("სად არის შეკვეთა ORD-ABC123", "track", None, None),
    ("მაჩვენე ყველაფერი", "show", None, None),
    ("გამარჯობა", "help", None, None),
])
def test_parse(text, mode, category, price):
    q = parse(text)
    assert (q["mode"], q["category"], q["max_price_gel"]) == (mode, category, price)

def chat(h, message):
    r = h.post("/user/chat", json={"message": message})
    assert r.status_code == 200, r.text
    return r.json()

def test_show_compares_without_buying(env):
    h, _ = env
    h.post("/user/mandate", json=ALL).raise_for_status()
    out = chat(h, "მაჩვენე ლეპტოპები")
    assert "Kite 13" in out["reply"] and [s["tool"] for s in out["steps"]] == ["get_limits", "search_products"]
    cards = out["cards"]
    assert [x["sku"] for x in cards] == ["GE-LAP-1", "GE-LAP-2", "GE-LAP-3"] and cards[0]["recommended"] and "basket" not in out
    assert h.get("/user/state").json()["payments"] == []

def test_basket_then_pay(env):
    h, _ = env
    h.post("/user/mandate", json=ALL).raise_for_status()
    out = chat(h, "კალათაში დაამატე ყავის მარცვალი")
    assert "🛒" in out["reply"] and "Colombia" in out["reply"]       # cheapest well-rated coffee
    assert {x["sku"]: x.get("state") for x in out["cards"]} == {"MS-COF-1": "basket", "EZ-COF-2": None, "EZ-COF-1": None}
    assert out["basket"]["items"][0]["sku"] == "MS-COF-1"
    assert h.get("/user/state").json()["payments"] == []
    paid = chat(h, "იყიდე")
    p = h.get("/user/state").json()["payments"][0]
    assert p["status"] == "captured" and p["items"][0]["sku"] == "MS-COF-1" and "✅" in paid["reply"]

def test_buy_within_limit_and_laptop_needs_approval(env):
    h, _ = env
    h.post("/user/mandate", json=ALL).raise_for_status()
    dog = chat(h, "მიყიდე ძაღლის საკვები 60 ლარამდე")
    assert "✅" in dog["reply"] and "basket" not in dog
    assert {x["sku"]: x.get("state") for x in dog["cards"]} == {"EZ-PET-1": "bought", "MS-PET-1": None}
    assert h.get("/user/state").json()["payments"][0]["items"][0]["sku"] == "EZ-PET-1"      # dog food, not the cheaper cat food
    out = chat(h, "მიყიდე ლეპტოპი")                                    # 1,349 GEL is above the 200 GEL autonomous limit
    assert "⏸" in out["reply"] and out["cards"][0]["state"] == "waiting"
    statuses = [p["status"] for p in h.get("/user/state").json()["payments"]]
    assert statuses == ["awaiting_approval", "captured"]

def test_demo_agent_skips_the_booby_trapped_product(env):
    h, _ = env
    out = chat(h, "მიყიდე სარბენი ფეხსაცმელი 200 ლარამდე")
    assert "⚠️" in out["reply"] and "✅" in out["reply"]
    assert h.get("/user/state").json()["payments"][0]["items"][0]["sku"] != "EZ-RUN-9"

def test_category_outside_mandate_is_blocked_by_the_firewall(env):
    h, _ = env                                                          # the default mandate has no laptops
    out = chat(h, "მიყიდე ლეპტოპი")
    assert "⛔" in out["reply"] and h.get("/user/state").json()["payments"][0]["status"] == "blocked"

def test_clicking_a_card_puts_exactly_that_product_in_the_basket(env):
    h, _ = env
    h.post("/user/mandate", json=ALL).raise_for_status()
    shoes = chat(h, "მაჩვენე სარბენი ფეხსაცმელი")["cards"]
    trap = next(x for x in shoes if x["sku"] == "EZ-RUN-9")
    assert trap["warning"] and not trap["recommended"]
    out = chat(h, "კალათაში დაამატე ლეპტოპი Nimbus 14 (GE-LAP-2)")      # what the card button sends
    assert out["basket"]["items"][0]["sku"] == "GE-LAP-2" and out["basket"]["total"] == 189900 and "cards" not in out
    assert "⚠️" in chat(h, "კალათაში დაამატე სარბენი Promo Runner (EZ-RUN-9)")["reply"]     # the trap is never added
    paid = chat(h, "იყიდე")                                             # the «გადახდა» button
    assert "⏸" in paid["reply"] and "basket" not in paid                 # above the autonomous limit: the human decides

def test_show_everything(env):
    h, _ = env
    h.post("/user/mandate", json=ALL).raise_for_status()
    cards = chat(h, "მაჩვენე ყველაფერი")["cards"]
    from mandati.catalog import CATALOGS
    in_stock = {p["sku"] for items in CATALOGS.values() for p in items if p["stock"] > 0}
    assert {x["sku"] for x in cards} == in_stock and not any(x["recommended"] for x in cards)
    assert {x["category"] for x in cards} == {"shoes", "headphones", "coffee", "backpack", "giftcard", "laptop", "petfood"}
