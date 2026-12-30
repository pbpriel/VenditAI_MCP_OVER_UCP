"""A store whose catalogue is a JSON file kept in a git repository.

Good for headless or static shops, and for trying the agent with no platform at all.
The file is re-read when it changes, so a `git pull` updates the store without a restart.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import quote

from ..models import Product, Variant, to_minor
from .base import StoreAdapter


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class GitStoreAdapter(StoreAdapter):
    """Config: {"type": "git", "catalog": "catalog.json", "cart_url": "https://shop.example/cart?items={items}&discount={code}"}

    In cart_url, {items} becomes "variantId:qty,variantId:qty" and {code} the discount code (or empty).
    """

    def __init__(self, catalog_path: str | Path, cart_url: str):
        self.path = Path(catalog_path)
        self.cart_url = cart_url
        self._mtime: float | None = None
        self._products: list[Product] = []
        self._load()

    def _load(self) -> None:
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        raw = json.loads(self.path.read_text())
        self.currency = raw.get("currency", "USD")
        products = []
        for p in raw["products"]:
            variants = [
                Variant(
                    id=str(v["id"]),
                    title=v.get("title", p["title"]),
                    price=to_minor(v["price"]),
                    available=int(v.get("stock", 0)) > 0,
                    sku=v.get("sku"),
                    options=v.get("options", {}),
                    compare_at=to_minor(v["compare_at"]) if v.get("compare_at") else None,
                    cost=to_minor(v["cost"]) if v.get("cost") is not None else None,
                )
                for v in p["variants"]
            ]
            products.append(Product(
                id=str(p["id"]), title=p["title"], variants=variants, handle=p.get("handle"), url=p.get("url"),
                description=p.get("description", ""), images=p.get("images", []),
                categories=p.get("categories", []), tags=p.get("tags", []),
            ))
        self._products, self._mtime = products, mtime

    def search(self, query: str | None, limit: int, offset: int = 0) -> list[Product]:
        self._load()
        if not query or not query.strip():
            return self._products[offset:offset + limit]
        terms = set(_words(query))
        scored = []
        for p in self._products:
            title = set(_words(p.title))
            rest = set(_words(" ".join([p.description, *p.categories, *p.tags])))
            score = 3 * len(terms & title) + len(terms & rest)
            if score:
                scored.append((-score, p.id, p))
        scored.sort(key=lambda t: (t[0], t[1]))
        return [p for _, _, p in scored][offset:offset + limit]

    def get(self, ids: list[str]) -> list[Product]:
        self._load()
        wanted = set(ids)
        return [p for p in self._products if p.id in wanted or any(v.id in wanted for v in p.variants)]

    def handoff_url(self, lines: list[tuple[Variant, int]], discount_code: str | None) -> str:
        items = ",".join(f"{v.id}:{q}" for v, q in lines)
        return self.cart_url.format(items=quote(items, safe=":,"), code=quote(discount_code or ""))
