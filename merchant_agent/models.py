"""Store-neutral product model, and its UCP catalog form.

Every adapter (git, Shopify, WooCommerce) turns its platform's data into these
classes, so the rest of the code never needs to know which platform a store runs on.
All money is in minor units (cents), as UCP requires.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP


def to_minor(value: str | float | int | Decimal, minor_unit: int = 2) -> int:
    """'59.99' -> 5999. Rounds half up so the same price always gives the same cents."""
    d = Decimal(str(value)) * (Decimal(10) ** minor_unit)
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class Variant:
    id: str
    title: str
    price: int  # minor units
    available: bool
    sku: str | None = None
    options: dict[str, str] = field(default_factory=dict)
    compare_at: int | None = None  # a real earlier price, if the platform has one
    cost: int | None = None  # merchant's own cost, if known; never shown to agents


@dataclass
class Product:
    id: str
    title: str
    variants: list[Variant]
    handle: str | None = None
    url: str | None = None
    description: str = ""
    images: list[dict] = field(default_factory=list)  # [{"url": ..., "alt": ...}]
    categories: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    def variant(self, variant_id: str) -> Variant | None:
        return next((v for v in self.variants if v.id == variant_id), None)

    def to_ucp(self, currency: str) -> dict:
        """The product as a UCP catalog product. Cost is deliberately left out."""
        prices = [v.price for v in self.variants] or [0]
        option_names: dict[str, list[str]] = {}
        for v in self.variants:
            for name, label in v.options.items():
                option_names.setdefault(name, [])
                if label not in option_names[name]:
                    option_names[name].append(label)
        out = {
            "id": self.id,
            "handle": self.handle,
            "title": self.title,
            "url": self.url,
            "description": {"plain": self.description},
            "price_range": {
                "min": {"amount": min(prices), "currency": currency},
                "max": {"amount": max(prices), "currency": currency},
            },
            "variants": [
                {
                    "id": v.id,
                    "sku": v.sku,
                    "title": v.title,
                    "price": {"amount": v.price, "currency": currency},
                    **({"list_price": {"amount": v.compare_at, "currency": currency}} if v.compare_at else {}),
                    "availability": {"available": v.available},
                    "options": [{"name": n, "label": l} for n, l in v.options.items()],
                }
                for v in self.variants
            ],
            "options": [{"name": n, "values": [{"label": l} for l in ls]} for n, ls in option_names.items()],
            "media": [{"type": "image", "url": i["url"], "alt_text": i.get("alt") or self.title} for i in self.images],
            "metadata": {"categories": self.categories, "tags": self.tags},
        }
        return {k: v for k, v in out.items() if v is not None}
