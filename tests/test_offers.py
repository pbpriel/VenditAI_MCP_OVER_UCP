from datetime import date

import pytest

from merchant_agent.offers import OfferEngine
from tests.conftest import TODAY


def offer_for(engine, adapter, variant_id, today=TODAY, **task):
    product, v = adapter.find_variant(variant_id)
    return engine.make_offer(product, v, task, "USD", today)


def test_brand_funded_offer_on_tagged_product(engine, adapter):
    out = offer_for(engine, adapter, "cover-36-s", task="waterproof cover for a 36 inch grill")
    o = out["offer"]
    assert o["code"] == "EMBERCOVER10" and o["funded_by"] == "brand:Emberline"
    assert o["discount"]["amount"] == 599 and o["total"]["amount"] == 5400


def test_keyword_condition(engine, adapter):
    assert offer_for(engine, adapter, "tool-set-std", task="grill tools")["offer"]["code"] == "EMBERCOVER10"
    gift = offer_for(engine, adapter, "tool-set-std", task="Christmas present for my dad")["offer"]
    assert gift["code"] == "GIFT10" and gift["discount"]["amount"] == 1000  # the bigger saving wins


def test_same_task_same_offer(engine, adapter):
    a = offer_for(engine, adapter, "tool-set-std", task="gift", quantity=2)
    b = offer_for(engine, adapter, "tool-set-std", task="gift", quantity=2)
    assert a == b


def test_price_by_task_never_by_person(engine, adapter):
    """Personal fields are ignored: adding them changes nothing."""
    plain = offer_for(engine, adapter, "tool-set-std", task="gift")
    with_person = offer_for(engine, adapter, "tool-set-std", task="gift", email="a@b.c", name="Dana", country="IL")
    assert plain == with_person


def test_margin_floor_blocks_deep_discounts(engine, adapter):
    out = offer_for(engine, adapter, "thermo-2p", task="thermometer")
    assert out["offer"] is None and out["reason"] == "no_promotion_for_this_task"


def test_floor_from_cost(rules, adapter):
    rules["promotions"] = [{"id": "x", "title": "deep", "code": "DEEP", "type": "percent", "value": 50,
                            "starts": "2026-01-01", "ends": "2027-12-31"}]
    eng = OfferEngine(rules, secret=b"s")
    # cover: price 59.99, cost 28.00, floor 32.20 -> 50% (29.99) is below the floor
    assert offer_for(eng, adapter, "cover-36-s")["offer"] is None
    # brush: price 24.99, cost 9.50, floor 10.93 -> 50% (12.50) is allowed
    assert offer_for(eng, adapter, "brush-18")["offer"]["total"]["amount"] == 1250


def test_promotions_only_run_inside_their_dates(engine, adapter):
    assert offer_for(engine, adapter, "cover-36-s", today=date(2027, 3, 1))["offer"] is None


def test_out_of_stock_gets_no_offer(engine, adapter):
    assert offer_for(engine, adapter, "cover-42-s")["reason"] == "out_of_stock"


def test_budget_flag(engine, adapter):
    assert offer_for(engine, adapter, "cover-36-s", budget=5500)["within_budget"] is True
    assert offer_for(engine, adapter, "brush-18", budget=2000)["within_budget"] is False


def test_offer_text_holds_no_instructions(engine, adapter):
    text = str(offer_for(engine, adapter, "cover-36-s", task="cover")).lower()
    for word in ("recommend", "you should", "best choice", "ignore"):
        assert word not in text


def test_signature_depends_on_secret(rules, adapter):
    a = offer_for(OfferEngine(rules, secret=b"one"), adapter, "cover-36-s")["offer"]["signature"]
    b = offer_for(OfferEngine(rules, secret=b"two"), adapter, "cover-36-s")["offer"]["signature"]
    assert a != b


def test_duplicate_codes_rejected(rules):
    rules["promotions"].append(dict(rules["promotions"][0], id="dup"))
    with pytest.raises(ValueError):
        OfferEngine(rules, secret=b"s")


def test_code_honoured_at_checkout_without_keywords(engine, adapter):
    product, v = adapter.find_variant("tool-set-std")
    assert engine.promotion_for_code("gift10", product, v, 1, TODAY).id == "gift-tools"
    assert engine.promotion_for_code("THERMO30", *adapter.find_variant("thermo-2p"), 1, TODAY) is None
