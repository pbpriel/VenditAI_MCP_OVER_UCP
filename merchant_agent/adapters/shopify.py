"""Shopify, read through the public Storefront API.

Needs only a Storefront API access token (read-only, made in the Headless or a custom app).
No admin access: this server reads products and builds a cart link; Shopify's own checkout
takes the payment.
"""

from __future__ import annotations

from urllib.parse import quote

from ..http import HttpFn, UpstreamError, fetch_json
from ..models import Product, Variant, strip_html, to_minor
from .base import StoreAdapter

_PRODUCT_FIELDS = """
  id handle title description onlineStoreUrl productType tags
  images(first: 5) { nodes { url altText } }
  variants(first: 50) { nodes {
    id sku title availableForSale
    price { amount currencyCode }
    compareAtPrice { amount }
    selectedOptions { name value }
  } }
"""

SEARCH_QUERY = "query Search($q: String, $n: Int!) { products(first: $n, query: $q) { nodes {" + _PRODUCT_FIELDS + "} } }"
NODES_QUERY = ("query Nodes($ids: [ID!]!) { nodes(ids: $ids) { __typename "
               "... on Product {" + _PRODUCT_FIELDS + "} "
               "... on ProductVariant { product {" + _PRODUCT_FIELDS + "} } } }")


def _numeric_id(gid: str) -> str:
    """gid://shopify/ProductVariant/123 -> 123"""
    return gid.rsplit("/", 1)[-1]


class ShopifyAdapter(StoreAdapter):
    """Config: {"type": "shopify", "shop": "my-store.myshopify.com", "storefront_token_env": "SHOPIFY_STOREFRONT_TOKEN",
    "api_version": "2026-10", "public_domain": "shop.example.com" (optional)}"""

    def __init__(self, shop: str, token: str, api_version: str = "2026-10", public_domain: str | None = None,
                 currency: str = "USD", http: HttpFn = fetch_json):
        self.shop, self.token, self.api_version = shop, token, api_version
        self.public_domain = public_domain or shop
        self.currency = currency
        self.http = http

    def _gql(self, query: str, variables: dict) -> dict:
        url = f"https://{self.shop}/api/{self.api_version}/graphql.json"
        out = self.http("POST", url, {"X-Shopify-Storefront-Access-Token": self.token},
                        {"query": query, "variables": variables})
        if not isinstance(out, dict) or out.get("errors"):
            raise UpstreamError(f"Shopify Storefront API error: {out.get('errors') if isinstance(out, dict) else out}")
        return out["data"]

    def _product(self, n: dict) -> Product:
        variants = []
        for v in n["variants"]["nodes"]:
            self.currency = v["price"]["currencyCode"]
            variants.append(Variant(
                id=v["id"], title=v["title"], price=to_minor(v["price"]["amount"]), available=v["availableForSale"],
                sku=v.get("sku") or None, options={o["name"]: o["value"] for o in v.get("selectedOptions", [])
                                                   if not (o["name"] == "Title" and o["value"] == "Default Title")},
                compare_at=to_minor(v["compareAtPrice"]["amount"]) if v.get("compareAtPrice") else None,
            ))
        return Product(
            id=n["id"], title=n["title"], variants=variants, handle=n.get("handle"),
            url=n.get("onlineStoreUrl") or f"https://{self.public_domain}/products/{n.get('handle')}",
            description=strip_html(n.get("description")), images=[{"url": i["url"], "alt": i.get("altText")} for i in n["images"]["nodes"]],
            categories=[n["productType"]] if n.get("productType") else [], tags=n.get("tags", []),
        )

    def search(self, query: str | None, limit: int, offset: int = 0) -> list[Product]:
        # Storefront search paginates by cursor; for the small pages agents ask for, fetching
        # offset + limit and slicing keeps this adapter simple.
        n = min(250, offset + limit)
        data = self._gql(SEARCH_QUERY, {"q": query or None, "n": n})
        return [self._product(p) for p in data["products"]["nodes"]][offset:offset + limit]

    def get(self, ids: list[str]) -> list[Product]:
        ids = [i for i in ids if i.startswith("gid://shopify/")]
        if not ids:
            return []
        data = self._gql(NODES_QUERY, {"ids": ids})
        out: dict[str, Product] = {}
        for node in data["nodes"]:
            if not node:
                continue
            p = self._product(node["product"] if node.get("__typename") == "ProductVariant" else node)
            out[p.id] = p
        return list(out.values())

    def handoff_url(self, lines: list[tuple[Variant, int]], discount_code: str | None) -> str:
        # Shopify cart permalink: /cart/<variant>:<qty>,...  ?discount=CODE applies an existing code.
        items = ",".join(f"{_numeric_id(v.id)}:{q}" for v, q in lines)
        url = f"https://{self.public_domain}/cart/{items}"
        return url + (f"?discount={quote(discount_code)}" if discount_code else "")
