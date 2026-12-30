"""Pick the adapter for a store's platform from its config."""

from __future__ import annotations

import os
from pathlib import Path

from .base import HandoffUnsupported, StoreAdapter
from .git_store import GitStoreAdapter
from .shopify import ShopifyAdapter
from .woocommerce import WooCommerceAdapter

__all__ = ["StoreAdapter", "HandoffUnsupported", "make_adapter"]


def make_adapter(cfg: dict, base_dir: Path, currency: str = "USD") -> StoreAdapter:
    kind = cfg.get("type")
    if kind == "git":
        return GitStoreAdapter(base_dir / cfg["catalog"], cfg["cart_url"])
    if kind == "shopify":
        env = cfg.get("storefront_token_env", "SHOPIFY_STOREFRONT_TOKEN")
        token = os.environ.get(env)
        if not token:
            raise SystemExit(f"Set the {env} environment variable to your Shopify Storefront API token.")
        return ShopifyAdapter(cfg["shop"], token, cfg.get("api_version", "2026-10"), cfg.get("public_domain"), currency)
    if kind == "woocommerce":
        return WooCommerceAdapter(cfg["site"], currency)
    raise SystemExit(f"Unknown store type '{kind}'. Use git, shopify or woocommerce.")
