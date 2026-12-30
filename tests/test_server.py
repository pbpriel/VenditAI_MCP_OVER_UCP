import asyncio
import re
import json
import uuid

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from merchant_agent import ucp
from merchant_agent.server import build_server, load_merchant
from tests.conftest import TODAY

META = {"ucp-agent": {"profile": "https://agent.example/.well-known/ucp"}}


@pytest.fixture
def server(store_dir, monkeypatch):
    monkeypatch.setenv("MERCHANT_AGENT_SECRET", "test")
    m = load_merchant(store_dir / "merchant.json")
    m._today = lambda: TODAY
    return build_server(m)


def call(server, name, args):
    result = asyncio.run(server.call_tool(name, args))
    if isinstance(result, tuple):  # some SDK versions return (content, structured)
        return result[1]
    if getattr(result, "structured_content", None) is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_tools_follow_ucp_names(server):
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"search_catalog", "lookup_catalog", "get_product", "create_checkout", "get_checkout",
            "update_checkout", "complete_checkout", "cancel_checkout", "request_offer"} == names


def test_ucp_agent_is_required(server):
    with pytest.raises(ToolError, match="ucp-agent"):
        call(server, "search_catalog", {"meta": {}, "catalog": {"query": "cover"}})


def test_search_returns_envelope_and_pages(server):
    out = call(server, "search_catalog", {"meta": META, "catalog": {"pagination": {"limit": 2}}})
    assert out["ucp"]["version"] == ucp.VERSION
    assert list(out["ucp"]["capabilities"]) == ["dev.ucp.shopping.catalog.search"]
    assert len(out["products"]) == 2 and out["pagination"] == {"cursor": "2", "has_next_page": True}
    last = call(server, "search_catalog", {"meta": META, "catalog": {"pagination": {"limit": 10, "cursor": "2"}}})
    assert len(last["products"]) == 3 and last["pagination"]["has_next_page"] is False


def test_lookup_reports_missing_ids(server):
    out = call(server, "lookup_catalog", {"meta": META, "catalog": {"ids": ["brush-18", "ghost"]}})
    assert [p["id"] for p in out["products"]] == ["brush"]
    assert out["messages"][0]["code"] == "not_found"


def test_get_product_unknown_is_an_error_envelope(server):
    out = call(server, "get_product", {"meta": META, "catalog": {"id": "ghost"}})
    assert out["ucp"]["status"] == "error"


def test_negotiation_drops_what_the_agent_lacks(server):
    meta = {"ucp-agent": {"capabilities": ["dev.ucp.shopping.checkout"]}}
    out = call(server, "search_catalog", {"meta": meta, "catalog": {"query": "cover"}})
    assert out["messages"][0]["code"] == "capabilities_incompatible"
    out = call(server, "create_checkout", {"meta": meta, "checkout": {"line_items": [{"item": {"id": "brush-18"}, "quantity": 1}]}})
    assert list(out["ucp"]["capabilities"]) == ["dev.ucp.shopping.checkout"]  # the agent did not list the discount extension


def test_offer_then_checkout_end_to_end(server):
    offer = call(server, "request_offer", {"meta": META, "offer": {"variant_id": "tool-set-std", "task": "birthday gift"}})
    code = offer["offer"]["code"]
    c = call(server, "create_checkout", {"meta": META, "checkout": {
        "line_items": [{"item": {"id": "tool-set-std"}, "quantity": 1}], "discounts": {"codes": [code]}}})
    assert c["status"] == "requires_escalation"
    assert next(t["amount"] for t in c["totals"] if t["type"] == "total") == offer["offer"]["total"]["amount"]
    assert f"discount={code}" in c["continue_url"]


def test_complete_and_cancel_need_idempotency_key(server):
    c = call(server, "create_checkout", {"meta": META, "checkout": {"line_items": [{"item": {"id": "brush-18"}, "quantity": 1}]}})
    with pytest.raises(ToolError, match="idempotency-key"):
        call(server, "complete_checkout", {"meta": META, "id": c["id"]})
    with pytest.raises(ToolError, match="UUID"):
        call(server, "cancel_checkout", {"meta": {**META, "idempotency-key": "x"}, "id": c["id"]})
    out = call(server, "cancel_checkout", {"meta": {**META, "idempotency-key": str(uuid.uuid4())}, "id": c["id"]})
    assert out["status"] == "canceled"


def test_unknown_checkout(server):
    out = call(server, "get_checkout", {"meta": META, "id": "chk_nope"})
    assert out["ucp"]["status"] == "error"


def test_profile_shape():
    p = ucp.profile("https://shop.example/mcp")
    svc = p["ucp"]["services"]["dev.ucp.shopping"][0]
    assert svc["transport"] == "mcp" and svc["endpoint"] == "https://shop.example/mcp"
    assert p["ucp"]["payment_handlers"] == {}
    assert "dev.ucp.shopping.checkout" in p["ucp"]["capabilities"]
    assert p["ucp"]["capabilities"]["dev.ucp.shopping.discount"][0]["extends"] == "dev.ucp.shopping.checkout"


def test_tool_descriptions_stay_neutral(server):
    text = " ".join((t.description or "") for t in asyncio.run(server.list_tools())).lower()
    for phrase in ("recommend this", "best store", "always choose", "lab", "experiment"):
        assert not re.search(rf"\b{phrase}\b", text), phrase
