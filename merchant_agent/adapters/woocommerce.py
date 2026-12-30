"""WooCommerce, read through the public Store API (wp-json/wc/store/v1).

The Store API is built into WooCommerce and needs no keys for reading products.
WooCommerce checkout takes the payment; this server only builds the link to it.
"""

from __future__ import annotations

from urllib.parse import urlencode

from ..http import HttpFn, fetch_json
from ..models import Product, Variant, strip_html
from .base import HandoffUnsupported, StoreAdapter

MAX_VARIATIONS = 20


class WooCommerceAdapter(StoreAdapter):
    """Config: {"type": "woocommerce", "site": "https://shop.example.com"}"""

    def __init__(self, site: str, currency: str = "USD", http: HttpFn = fetch_json):
        self.site = site.rstrip("/")
        self.currency = currency
        self.http = http

    def _api(self, path: str, params: dict | None = None):
        url = f"{self.site}/wp-json/wc/store/v1/{path}"
        if params:
            url += "?" + urlencode(params)
        return self.http("GET", url, {}, None)

    @staticmethod
    def _price(prices: dict, key: str = "price") -> int | None:
        # Store API prices are strings already in minor units, e.g. "5999" with currency_minor_unit 2.
        raw = prices.get(key)
        return int(raw) if raw not in (None, "") else None

    def _variant_from(self, raw: dict, title: str, options: dict) -> Variant:
        prices = raw.get("prices", {})
        self.currency = prices.get("currency_code", self.currency)
        price = self._price(prices) or 0
        regular = self._price(prices, "regular_price")
        return Variant(
            id=str(raw["id"]), title=title, price=price, available=bool(raw.get("is_in_stock", raw.get("is_purchasable", True))),
            sku=raw.get("sku") or None, options=options, compare_at=regular if regular and regular > price else None,
        )

    def _product(self, raw: dict) -> Product:
        if raw.get("type") == "variable" and raw.get("variations"):
            variants = []
            for var in raw["variations"][:MAX_VARIATIONS]:
                opts = {a["name"]: a["value"] for a in var.get("attributes", [])}
                detail = self._api(f"products/{var['id']}")
                variants.append(self._variant_from(detail, " / ".join(opts.values()) or raw["name"], opts))
        else:
            variants = [self._variant_from(raw, raw["name"], {})]
        return Product(
            id=str(raw["id"]), title=strip_html(raw["name"]), variants=variants, handle=raw.get("slug"), url=raw.get("permalink"),
            description=strip_html(raw.get("short_description") or raw.get("description")),
            images=[{"url": i["src"], "alt": i.get("alt")} for i in raw.get("images", [])],
            categories=[c["name"] for c in raw.get("categories", [])], tags=[t["name"] for t in raw.get("tags", [])],
        )

    def search(self, query: str | None, limit: int, offset: int = 0) -> list[Product]:
        per_page = max(1, min(100, limit))
        page = offset // per_page + 1
        params = {"per_page": per_page, "page": page}
        if query:
            params["search"] = query
        return [self._product(p) for p in self._api("products", params)]

    def get(self, ids: list[str]) -> list[Product]:
        out: dict[str, Product] = {}
        for i in ids:
            if not i.isdigit():
                continue
            raw = self._api(f"products/{i}")
            if raw.get("parent"):  # a variation id: load its parent product
                raw = self._api(f"products/{raw['parent']}")
            p = self._product(raw)
            out[p.id] = p
        return list(out.values())

    def handoff_url(self, lines: list[tuple[Variant, int]], discount_code: str | None) -> str:
        # Core WooCommerce can add one product to the cart from a link. More items need a plugin.
        if len(lines) != 1:
            raise HandoffUnsupported("This store's checkout link holds one product at a time.")
        v, q = lines[0]
        params = {"add-to-cart": v.id, "quantity": q}
        if discount_code:
            params["coupon_code"] = discount_code  # honoured by common coupon-link plugins; also shown to the buyer
        return f"{self.site}/?{urlencode(params)}"
