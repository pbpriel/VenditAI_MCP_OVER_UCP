import asyncio
import json

import pytest

from merchant_agent.events import EventLog, read_events, report
from merchant_agent.server import build_server, load_merchant, main
from tests.conftest import TODAY

META = {"ucp-agent": {"profile": "https://agent.example/.well-known/ucp"}}


@pytest.fixture
def merchant(store_dir, monkeypatch):
    monkeypatch.setenv("MERCHANT_AGENT_SECRET", "test")
    m = load_merchant(store_dir / "merchant.json")
    m._today = lambda: TODAY
    return m


def call(server, name, args):
    asyncio.run(server.call_tool(name, args))


def shop(m):
    s = build_server(m)
    call(s, "search_catalog", {"meta": META, "catalog": {"query": "grill tools"}})
    call(s, "request_offer", {"meta": META, "offer": {"variant_id": "tool-set-std", "task": "birthday gift for dad"}})
    call(s, "request_offer", {"meta": META, "offer": {"variant_id": "thermo-2p", "task": "thermometer"}})
    call(s, "create_checkout", {"meta": META, "checkout": {
        "line_items": [{"item": {"id": "tool-set-std"}, "quantity": 1}], "discounts": {"codes": ["GIFT10"]},
        "buyer": {"email": "dana@example.com", "first_name": "Dana"}}})


def test_every_step_is_logged(merchant, store_dir):
    shop(merchant)
    events = read_events(store_dir / "logs" / "events.jsonl")
    assert [e["event"] for e in events] == ["search", "offer", "offer", "checkout_created"]
    search, offer, no_offer, checkout = events
    assert search["query"] == "grill tools" and "Stainless Steel Grill Tool Set, 5 pieces" in search["titles"]
    assert search["agent"] == "https://agent.example/.well-known/ucp"
    assert offer["task"] == "birthday gift for dad" and offer["code"] == "GIFT10" and offer["discount"] == 1000
    assert no_offer["code"] is None and no_offer["reason"] == "no_promotion_for_this_task"
    assert checkout["status"] == "requires_escalation" and checkout["code_applied"] == "GIFT10" and checkout["total"] == 6900


def test_buyer_details_never_logged(merchant, store_dir):
    shop(merchant)
    text = (store_dir / "logs" / "events.jsonl").read_text()
    assert "dana@example.com" not in text and "Dana" not in text


def test_report_summarises(merchant, store_dir):
    shop(merchant)
    out = report(read_events(store_dir / "logs" / "events.jsonl"))
    assert "Searches: 1" in out and "offer made: 1, none: 1" in out
    assert "GIFT10: offered 1 x, funded by merchant" in out
    assert "Sent to store checkout: 1, worth 69.00 USD after 10.00 USD of discounts" in out


def test_logging_can_be_turned_off(store_dir, monkeypatch):
    cfg = json.loads((store_dir / "merchant.json").read_text())
    cfg["log"] = False
    (store_dir / "merchant.json").write_text(json.dumps(cfg))
    monkeypatch.setenv("MERCHANT_AGENT_SECRET", "test")
    shop(load_merchant(store_dir / "merchant.json"))
    assert not (store_dir / "logs").exists()


def test_report_command(merchant, store_dir, capsys):
    shop(merchant)
    main(["--config", str(store_dir / "merchant.json"), "--report"])
    assert "Offer requests: 2" in capsys.readouterr().out


def test_empty_log():
    assert report([]) == "No events logged yet."
    EventLog(None).log("search", query="x")  # no file, no error
