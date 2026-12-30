"""UCP plumbing: the business profile, capability negotiation and the response envelope.

Follows UCP version 2026-08-25 (https://ucp.dev/2026-08-25/specification/overview/).
"""

from __future__ import annotations

VERSION = "2026-08-25"
SPEC = f"https://ucp.dev/{VERSION}/specification"
SCHEMAS = f"https://ucp.dev/{VERSION}/schemas/shopping"

# The offer capability is our own extension. UCP names extensions by a reverse domain you own;
# change OFFER_CAPABILITY in your config if you publish under another domain.
DEFAULT_OFFER_CAPABILITY = "ai.venditai.shopping.offer"

BASE_CAPABILITIES = {
    "dev.ucp.shopping.catalog.search": {"spec": f"{SPEC}/shopping/catalog"},
    "dev.ucp.shopping.catalog.lookup": {"spec": f"{SPEC}/shopping/catalog"},
    "dev.ucp.shopping.checkout": {"spec": f"{SPEC}/shopping/checkout", "schema": f"{SCHEMAS}/checkout.json"},
    "dev.ucp.shopping.discount": {"spec": f"{SPEC}/shopping/discount", "extends": "dev.ucp.shopping.checkout"},
}

# Which capabilities each tool's answer relates to.
TOOL_CAPABILITIES = {
    "search_catalog": ["dev.ucp.shopping.catalog.search"],
    "lookup_catalog": ["dev.ucp.shopping.catalog.lookup"],
    "get_product": ["dev.ucp.shopping.catalog.lookup"],
    "checkout": ["dev.ucp.shopping.checkout", "dev.ucp.shopping.discount"],
}


class ProtocolError(Exception):
    """A request the protocol rejects (for example a missing ucp-agent). Becomes an MCP tool error."""


def capabilities(offer_capability: str) -> dict:
    caps = dict(BASE_CAPABILITIES)
    caps[offer_capability] = {"spec": "https://github.com/pbpriel/venditai-merchant-agent#the-offer-capability"}
    return caps


def profile(endpoint: str, offer_capability: str = DEFAULT_OFFER_CAPABILITY) -> dict:
    """The document served at /.well-known/ucp."""
    return {
        "ucp": {
            "version": VERSION,
            "services": {
                "dev.ucp.shopping": [{
                    "version": VERSION,
                    "spec": f"{SPEC}/overview/",
                    "transport": "mcp",
                    "endpoint": endpoint,
                    "schema": f"https://ucp.dev/{VERSION}/services/shopping/mcp.openrpc.json",
                }]
            },
            "capabilities": {name: [{"version": VERSION, **info}] for name, info in capabilities(offer_capability).items()},
            # No payment handlers: buyers always pay on the store's own checkout (continue_url).
            "payment_handlers": {},
        },
        "keys": [],
    }


def require_agent(meta: dict | None) -> dict:
    if not isinstance(meta, dict) or not isinstance(meta.get("ucp-agent"), dict):
        raise ProtocolError('meta["ucp-agent"] is required on every request, e.g. {"ucp-agent": {"profile": "https://agent.example/.well-known/ucp"}}.')
    return meta["ucp-agent"]


def negotiate(agent: dict, wanted: list[str], offer_capability: str) -> list[str]:
    """Keep the capabilities both sides support.

    An agent may list its capability names inline in meta["ucp-agent"]["capabilities"]. If it only
    gives a profile URL, we do not fetch it (fetching arbitrary URLs from requests is a security risk)
    and assume it supports what it is calling.
    """
    ours = capabilities(offer_capability)
    theirs = agent.get("capabilities")
    if isinstance(theirs, dict):
        theirs = list(theirs)
    kept = [c for c in wanted if c in ours and (theirs is None or c in theirs)]
    # drop extensions whose parent did not survive
    return [c for c in kept if "extends" not in ours[c] or ours[c]["extends"] in kept]


def envelope(caps: list[str], status: str | None = None) -> dict:
    env = {"version": VERSION, "capabilities": {c: [{"version": VERSION}] for c in caps}}
    if status:
        env["status"] = status
    return env
