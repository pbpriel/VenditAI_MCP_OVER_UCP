from datetime import timedelta

import pytest

from merchant_agent.checkout import CheckoutService

LINKS = [{"type": "privacy_policy", "url": "https://emberline.example/policies/privacy"}]


@pytest.fixture
def svc(adapter, engine, clock):
    return CheckoutService(adapter, engine, LINKS, now=clock)


def line(item_id, qty=1):
    return {"item": {"id": item_id}, "quantity": qty}


def total(c, kind="total"):
    return next(t["amount"] for t in c["totals"] if t["type"] == kind)


def test_valid_checkout_hands_off_to_store_with_code(svc):
    c, msgs = svc.create({"line_items": [line("cover-36-s", 2)], "discounts": {"codes": ["EMBERCOVER10"]}})
    assert c["status"] == "requires_escalation"
    assert c["continue_url"] == "https://emberline.example/cart?items=cover-36-s:2&discount=EMBERCOVER10"
    assert total(c, "subtotal") == 11998 and total(c, "discount") == 1198 and total(c) == 10800
    assert c["discounts"]["applied"][0]["code"] == "EMBERCOVER10"
    assert c["links"] == LINKS and c["currency"] == "USD"
    assert c["expires_at"] == "2026-12-20T18:00:00Z"
    assert any(m["severity"] == "requires_buyer_input" for m in msgs)


def test_invalid_code_is_a_recoverable_warning_and_not_in_the_link(svc):
    c, _ = svc.create({"line_items": [line("brush-18")], "discounts": {"codes": ["NOPE"]}})
    assert c["status"] == "requires_escalation" and total(c, "discount") == 0
    assert "discount=&" not in c["continue_url"] and c["continue_url"].endswith("discount=")
    assert any(m["code"] == "discount_code_invalid" and m["severity"] == "recoverable" for m in c["messages"])


def test_bad_lines_make_the_checkout_incomplete(svc):
    c, _ = svc.create({"line_items": [line("brush-18"), line("cover-42-s"), line("ghost"), line("brush-18", 0)]})
    assert c["status"] == "incomplete"
    codes = {m["code"] for m in c["messages"]}
    assert {"item_unavailable", "item_not_found", "invalid_quantity"} <= codes
    assert len(c["line_items"]) == 1


def test_no_valid_items_means_no_checkout(svc):
    c, msgs = svc.create({"line_items": [line("ghost")]})
    assert c is None and msgs[0]["severity"] == "unrecoverable"
    assert svc.create({"line_items": []})[0] is None


def test_create_with_id_is_rejected(svc):
    c, msgs = svc.create({"id": "chk_x", "line_items": [line("brush-18")]})
    assert c is None and msgs[0]["code"] == "invalid_request"


def test_update_adds_a_code_and_keeps_items(svc):
    c, _ = svc.create({"line_items": [line("tool-set-std")]})
    c2, _ = svc.update(c["id"], {"discounts": {"codes": ["GIFT10"]}})
    assert c2["id"] == c["id"] and total(c2) == 6900 and c2["line_items"][0]["quantity"] == 1


def test_complete_never_takes_payment_and_is_idempotent(svc):
    c, _ = svc.create({"line_items": [line("brush-18")]})
    a = svc.complete(c["id"], "k1")
    assert a["status"] == "requires_escalation" and "order" not in a
    assert any(m["code"] == "payment_handler_unsupported" for m in a["messages"])
    assert svc.complete(c["id"], "k1") is a


def test_cancel_and_expiry(svc, clock):
    c, _ = svc.create({"line_items": [line("brush-18")]})
    out = svc.cancel(c["id"], "k2")
    assert out["status"] == "canceled" and "continue_url" not in out
    assert svc.get(c["id"])["status"] == "canceled"

    d, _ = svc.create({"line_items": [line("brush-18")]})
    clock.t += timedelta(hours=7)
    assert svc.get(d["id"])["status"] == "canceled"
    assert svc.update(d["id"], {"line_items": [line("brush-18", 3)]})[0]["status"] == "canceled"


def test_buyer_details_are_not_stored(svc):
    c, _ = svc.create({"line_items": [line("brush-18")], "buyer": {"email": "a@b.c", "first_name": "Dana"}})
    assert "buyer" not in c and "a@b.c" not in str(svc.sessions)
