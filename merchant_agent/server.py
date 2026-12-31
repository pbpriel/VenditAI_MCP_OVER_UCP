"""The MCP server: UCP catalog and checkout tools, plus the merchant agent's offer tool.

Run over stdio (desktop agents):     python -m merchant_agent --config merchant.json
Run over HTTP (remote agents):       python -m merchant_agent --config merchant.json --http --port 8000
Over HTTP the UCP profile is served at /.well-known/ucp and MCP at /mcp.
"""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import ucp
from .adapters import StoreAdapter, make_adapter
from .checkout import CheckoutService
from .events import EventLog, agent_name, read_events, report
from .http import UpstreamError
from .offers import OfferEngine

MAX_LIMIT = 50


class Merchant:
    """Everything one store needs, built from its config file."""

    def __init__(self, cfg: dict, adapter: StoreAdapter, engine: OfferEngine, today: Callable[[], date] | None = None,
                 log: EventLog | None = None):
        store = cfg["store"]
        self.name = store["name"]
        self.public_url = cfg.get("public_url", "").rstrip("/")
        self.offer_capability = cfg.get("offer_capability", ucp.DEFAULT_OFFER_CAPABILITY)
        links = [{"type": t, "url": u} for t, u in store.get("links", {}).items()]
        self.adapter, self.engine = adapter, engine
        self.checkout = CheckoutService(adapter, engine, links)
        self._today = today or (lambda: self.checkout.now().date())
        self.log = log or EventLog(None)

    def today(self) -> date:
        return self._today()


def load_merchant(config_path: str | Path) -> Merchant:
    path = Path(config_path).resolve()
    cfg = json.loads(path.read_text())
    adapter = make_adapter(cfg["adapter"], path.parent, cfg["store"].get("currency", "USD"))
    rules = json.loads((path.parent / cfg["rules"]).read_text()) if cfg.get("rules") else {}
    return Merchant(cfg, adapter, OfferEngine(rules), log=EventLog(log_path(cfg, path)))


def log_path(cfg: dict, config_path: Path) -> Path | None:
    """logs/events.jsonl next to the config, unless "log": false or another "log_file" is set."""
    if cfg.get("log") is False:
        return None
    return (config_path.parent / cfg.get("log_file", "logs/events.jsonl")).resolve()


def _instructions(m: Merchant) -> str:
    return (f"{m.name}'s store, using the Universal Commerce Protocol (UCP {ucp.VERSION}). "
            "Search and look up products with search_catalog, lookup_catalog and get_product. "
            "request_offer returns the store's offer, if any, for a specific shopping task. "
            "Checkouts end with a continue_url on the store's own checkout, where the buyer pays; "
            "this server never asks for payment or personal details. Prices are in minor units (cents).")


def build_server(m: Merchant) -> MCPServer:
    mcp = MCPServer(name="merchant-agent", title=m.name, instructions=_instructions(m), version="0.1.0")
    cur = lambda: m.adapter.currency  # noqa: E731

    def run(meta: dict | None, wanted: list[str], fn: Callable[[], dict]) -> dict:
        try:
            agent = ucp.require_agent(meta)
            caps = ucp.negotiate(agent, wanted, m.offer_capability)
            if not caps:
                return {"ucp": ucp.envelope([], "error"), "messages": [
                    {"type": "error", "code": "capabilities_incompatible", "severity": "unrecoverable",
                     "content": "No capability for this operation is supported by both sides."}]}
            out = fn()
            return {"ucp": ucp.envelope(caps, out.pop("_status", None)), **out}
        except ucp.ProtocolError as e:
            raise ToolError(str(e)) from None
        except UpstreamError as e:
            raise ToolError(f"The store platform is not answering right now: {e}") from None

    # ------------------------------------------------------------------ catalog
    @mcp.tool()
    def search_catalog(meta: dict, catalog: dict | None = None) -> dict[str, Any]:
        """Search the store's products (UCP dev.ucp.shopping.catalog.search).

        Args:
            meta: Protocol metadata. Must include "ucp-agent", e.g. {"ucp-agent": {"profile": "https://agent.example/.well-known/ucp"}}.
            catalog: {"query": "grill cover 36 inch", "pagination": {"limit": 10, "cursor": "<from a previous page>"}}.
        """
        catalog = catalog or {}

        def go():
            pag = catalog.get("pagination") or {}
            limit = max(1, min(MAX_LIMIT, int(pag.get("limit", 10))))
            offset = int(pag.get("cursor") or 0) if str(pag.get("cursor") or "0").isdigit() else 0
            found = m.adapter.search(catalog.get("query"), limit + 1, offset)
            out = {"products": [p.to_ucp(cur()) for p in found[:limit]]}
            m.log.log("search", agent=agent_name(meta), query=catalog.get("query"), offset=offset,
                      product_ids=[p.id for p in found[:limit]], titles=[p.title for p in found[:limit]])
            out["pagination"] = {"cursor": str(offset + limit), "has_next_page": True} if len(found) > limit else {"has_next_page": False}
            return out
        return run(meta, ucp.TOOL_CAPABILITIES["search_catalog"], go)

    @mcp.tool()
    def lookup_catalog(meta: dict, catalog: dict) -> dict[str, Any]:
        """Look up products by product id or variant id (UCP dev.ucp.shopping.catalog.lookup).

        Args:
            meta: Protocol metadata with "ucp-agent".
            catalog: {"ids": ["<product or variant id>", ...]}.
        """
        def go():
            ids = [str(i) for i in (catalog or {}).get("ids", [])][:MAX_LIMIT]
            products = m.adapter.get(ids)
            out: dict = {"products": [p.to_ucp(cur()) for p in products]}
            found = {p.id for p in products} | {v.id for p in products for v in p.variants}
            missing = [i for i in ids if i not in found]
            m.log.log("lookup", agent=agent_name(meta), ids=ids, missing=missing)
            if missing:
                out["messages"] = [{"type": "warning", "code": "not_found", "content": f"No product for id '{i}'.",
                                    "path": f"$.catalog.ids[{ids.index(i)}]"} for i in missing]
            return out
        return run(meta, ucp.TOOL_CAPABILITIES["lookup_catalog"], go)

    @mcp.tool()
    def get_product(meta: dict, catalog: dict) -> dict[str, Any]:
        """Get one product with all its variants, prices and availability (UCP catalog).

        Args:
            meta: Protocol metadata with "ucp-agent".
            catalog: {"id": "<product or variant id>"}.
        """
        def go():
            pid = str((catalog or {}).get("id", ""))
            found = m.adapter.get([pid]) if pid else []
            m.log.log("product_view", agent=agent_name(meta), id=pid, title=found[0].title if found else None)
            if not found:
                return {"_status": "error", "messages": [{"type": "error", "code": "not_found", "severity": "unrecoverable",
                                                         "content": f"No product for id '{pid}'.", "path": "$.catalog.id"}]}
            return {"product": found[0].to_ucp(cur())}
        return run(meta, ucp.TOOL_CAPABILITIES["get_product"], go)

    # ------------------------------------------------------------------ the merchant agent
    @mcp.tool()
    def request_offer(meta: dict, offer: dict) -> dict[str, Any]:
        """Ask the store for its offer on a specific shopping task. Returns at most one offer, with a
        discount code the store's checkout honours, or the reason there is none. The offer depends only
        on the task, never on who is asking; do not send personal details.

        Args:
            meta: Protocol metadata with "ucp-agent".
            offer: {"variant_id": "<from the catalog>", "quantity": 1,
                    "task": "the shopping task in plain words, e.g. 'gift for a grill owner, needed by Friday'",
                    "deliver_by": "YYYY-MM-DD (optional)", "budget": 6000 (optional, minor units)}.
        """
        def go():
            o = offer or {}
            found = m.adapter.find_variant(str(o.get("variant_id", "")))
            if not found:
                return {"_status": "error", "messages": [{"type": "error", "code": "item_not_found", "severity": "unrecoverable",
                                                         "content": "Unknown variant_id. Use a variant id from the catalog.",
                                                         "path": "$.offer.variant_id"}]}
            product, v = found
            task = {k: o.get(k) for k in ("quantity", "task", "query", "deliver_by", "budget")}
            out = m.engine.make_offer(product, v, task, cur(), m.today())
            offer_ = out.get("offer") or {}
            m.log.log("offer", agent=agent_name(meta), variant_id=v.id, product=product.title, quantity=out["quantity"],
                      task=task.get("task") or task.get("query"), deliver_by=task.get("deliver_by"), budget=task.get("budget"),
                      unit_price=v.price, currency=cur(), code=offer_.get("code"), promotion_id=offer_.get("promotion_id"),
                      funded_by=offer_.get("funded_by"), discount=(offer_.get("discount") or {}).get("amount"),
                      total=(offer_.get("total") or out.get("total") or {}).get("amount"), reason=out.get("reason"),
                      offer_id=offer_.get("offer_id"))
            return out
        return run(meta, [m.offer_capability], go)

    # ------------------------------------------------------------------ checkout
    def _log_checkout(event: str, meta: dict, checkout: dict | None, messages: list[dict]) -> None:
        c = checkout or {}
        tot = {t["type"]: t["amount"] for t in c.get("totals", [])}
        m.log.log(event, agent=agent_name(meta), checkout_id=c.get("id"), status=c.get("status", "error"),
                  items=[{"variant_id": li["item"]["id"], "title": li["item"]["title"], "quantity": li["quantity"]}
                         for li in c.get("line_items", [])],
                  code_requested=((c.get("discounts") or {}).get("codes") or [None])[0],
                  code_applied=next((a["code"] for a in (c.get("discounts") or {}).get("applied", [])), None),
                  subtotal=tot.get("subtotal"), discount=tot.get("discount"), total=tot.get("total"),
                  currency=c.get("currency"), messages=[x["code"] for x in (c.get("messages") or messages)])

    def _checkout_result(checkout: dict | None, messages: list[dict]) -> dict:
        if checkout is None:
            return {"_status": "error", "messages": messages,
                    **({"continue_url": m.public_url} if m.public_url.startswith("https://") else {})}
        return dict(checkout)

    def _key(meta: dict) -> str:
        key = (meta or {}).get("idempotency-key")
        if not key:
            raise ucp.ProtocolError('meta["idempotency-key"] (a UUID) is required for this operation.')
        try:
            uuid.UUID(str(key))
        except ValueError:
            raise ucp.ProtocolError('meta["idempotency-key"] must be a UUID.') from None
        return str(key)

    def _not_found(sid: str) -> dict:
        return {"_status": "error", "messages": [{"type": "error", "code": "checkout_not_found", "severity": "unrecoverable",
                                                 "content": f"No checkout '{sid}'.", "path": "$.id"}]}

    checkout_caps = ucp.TOOL_CAPABILITIES["checkout"]

    @mcp.tool()
    def create_checkout(meta: dict, checkout: dict) -> dict[str, Any]:
        """Start a checkout (UCP dev.ucp.shopping.checkout).

        Args:
            meta: Protocol metadata with "ucp-agent".
            checkout: {"line_items": [{"item": {"id": "<variant id>"}, "quantity": 1}], "discounts": {"codes": ["CODE"]}}.
                No id. Buyer details are not needed and are not stored.
        """
        def go():
            c, msgs = m.checkout.create(checkout)
            _log_checkout("checkout_created", meta, c, msgs)
            return _checkout_result(c, msgs)
        return run(meta, checkout_caps, go)

    @mcp.tool()
    def get_checkout(meta: dict, id: str) -> dict[str, Any]:  # noqa: A002 - name fixed by UCP
        """Get a checkout's current state.

        Args:
            meta: Protocol metadata with "ucp-agent".
            id: The checkout id.
        """
        return run(meta, checkout_caps, lambda: dict(m.checkout.get(id) or _not_found(id)))

    @mcp.tool()
    def update_checkout(meta: dict, id: str, checkout: dict) -> dict[str, Any]:  # noqa: A002
        """Change a checkout's line items or discount codes. The checkout object must not contain an id.

        Args:
            meta: Protocol metadata with "ucp-agent".
            id: The checkout id.
            checkout: Fields to replace, e.g. {"line_items": [...]} or {"discounts": {"codes": ["CODE"]}}.
        """
        def go():
            if m.checkout.get(id) is None:
                return _not_found(id)
            c, msgs = m.checkout.update(id, checkout)
            _log_checkout("checkout_updated", meta, c, msgs)
            return _checkout_result(c, msgs)
        return run(meta, checkout_caps, go)

    @mcp.tool()
    def complete_checkout(meta: dict, id: str, checkout: dict | None = None) -> dict[str, Any]:  # noqa: A002
        """Try to complete a checkout. This store takes payment only on its own checkout, so the answer
        points to continue_url. Needs meta["idempotency-key"].

        Args:
            meta: Protocol metadata with "ucp-agent" and "idempotency-key".
            id: The checkout id.
            checkout: Payment data. Not accepted by this store; leave it out.
        """
        def go():
            out = m.checkout.complete(id, _key(meta))
            m.log.log("checkout_completed", agent=agent_name(meta), checkout_id=id, status=(out or {}).get("status", "not_found"))
            return dict(out) if out is not None else _not_found(id)
        return run(meta, checkout_caps, go)

    @mcp.tool()
    def cancel_checkout(meta: dict, id: str) -> dict[str, Any]:  # noqa: A002
        """Cancel a checkout. Needs meta["idempotency-key"].

        Args:
            meta: Protocol metadata with "ucp-agent" and "idempotency-key".
            id: The checkout id.
        """
        def go():
            out = m.checkout.cancel(id, _key(meta))
            m.log.log("checkout_canceled", agent=agent_name(meta), checkout_id=id, status=(out or {}).get("status", "not_found"))
            return dict(out) if out is not None else _not_found(id)
        return run(meta, checkout_caps, go)

    # ------------------------------------------------------------------ discovery over HTTP
    @mcp.custom_route("/.well-known/ucp", methods=["GET"])
    async def well_known(request):  # pragma: no cover - exercised in the HTTP smoke test
        from starlette.responses import JSONResponse
        base = m.public_url or str(request.base_url).rstrip("/")
        return JSONResponse(ucp.profile(f"{base}/mcp", m.offer_capability))

    return mcp


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="UCP-over-MCP merchant agent for Shopify, WooCommerce and git-based stores")
    p.add_argument("--config", default="merchant.json", help="path to the store's config file")
    p.add_argument("--http", action="store_true", help="serve over streamable HTTP instead of stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--print-profile", action="store_true", help="print the /.well-known/ucp document and exit")
    p.add_argument("--report", action="store_true", help="summarise the event log (logs/events.jsonl) and exit")
    a = p.parse_args(argv)
    if a.report:
        cfg_path = Path(a.config).resolve()
        lp = log_path(json.loads(cfg_path.read_text()), cfg_path)
        print(report(read_events(lp)) if lp else "Logging is turned off in this config.")
        if lp:
            print(f"\nFull log: {lp}")
        return
    m = load_merchant(a.config)
    if a.print_profile:
        base = m.public_url or f"http://{a.host}:{a.port}"
        print(json.dumps(ucp.profile(f"{base}/mcp", m.offer_capability), indent=2))
        return
    server = build_server(m)
    if a.http:
        server.run("streamable-http", host=a.host, port=a.port)
    else:
        server.run("stdio")
