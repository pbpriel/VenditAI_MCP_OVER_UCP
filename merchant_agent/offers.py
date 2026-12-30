"""The merchant agent: answers a shopping agent's task with at most one offer.

Rules it never breaks:
- Price by task, never by person. Offers depend only on the task (product, quantity, keywords,
  deadline, budget) and the date. No buyer data is accepted or used.
- Same task, same day -> same offer.
- Every offer maps to a discount code that already exists on the store's platform, so the store's
  own checkout honours it. The agent never invents a price the checkout would not charge.
- Margin floor: an offer never prices an item below cost x (1 + min_margin_pct), or, when cost is
  unknown, below list price x (1 - max_discount_pct).
- Offers are data. Nothing in an offer tells the shopping agent what to recommend.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from dataclasses import dataclass
from datetime import date

from .models import Product, Variant


@dataclass
class Promotion:
    id: str
    title: str
    code: str
    kind: str  # "percent" or "amount"
    value: int  # percent (1-100) or minor units
    starts: date
    ends: date
    funded_by: str = "merchant"  # e.g. "brand:Emberline" for brand-funded promotions
    product_ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    keywords_any: tuple[str, ...] = ()  # task must mention one of these (case-insensitive)
    min_quantity: int = 1

    @classmethod
    def from_dict(cls, d: dict) -> "Promotion":
        if d["type"] not in ("percent", "amount"):
            raise ValueError(f"Promotion {d['id']}: type must be 'percent' or 'amount'.")
        applies, when = d.get("applies_to", {}), d.get("when", {})
        return cls(
            id=d["id"], title=d["title"], code=d["code"], kind=d["type"], value=int(d["value"]),
            starts=date.fromisoformat(d["starts"]), ends=date.fromisoformat(d["ends"]),
            funded_by=d.get("funded_by", "merchant"),
            product_ids=tuple(str(x) for x in applies.get("product_ids", [])),
            tags=tuple(t.lower() for t in applies.get("tags", [])),
            keywords_any=tuple(k.lower() for k in when.get("keywords_any", [])),
            min_quantity=int(when.get("min_quantity", 1)),
        )

    def active(self, today: date) -> bool:
        return self.starts <= today <= self.ends

    def covers(self, product: Product) -> bool:
        if not self.product_ids and not self.tags:
            return True
        return product.id in self.product_ids or bool(set(self.tags) & {t.lower() for t in product.tags})

    def unit_discount(self, price: int) -> int:
        if self.kind == "percent":
            return price * self.value // 100
        return min(self.value, price)


class OfferEngine:
    def __init__(self, rules: dict, secret: bytes | None = None):
        self.max_discount_pct = int(rules.get("max_discount_pct", 20))
        self.min_margin_pct = int(rules.get("min_margin_pct", 15))
        self.promotions = [Promotion.from_dict(p) for p in rules.get("promotions", [])]
        codes = [p.code.upper() for p in self.promotions]
        if len(codes) != len(set(codes)):
            raise ValueError("Each promotion needs its own discount code.")
        env_secret = os.environ.get("MERCHANT_AGENT_SECRET")
        if secret is None and not env_secret:
            print("warning: MERCHANT_AGENT_SECRET is not set; offer signatures change on every restart.", file=sys.stderr)
        self.secret = secret or (env_secret.encode() if env_secret else secrets.token_bytes(32))

    # ---------------------------------------------------------------- floor
    def floor_price(self, v: Variant) -> int:
        if v.cost is not None:
            return -(-v.cost * (100 + self.min_margin_pct) // 100)  # round up
        return v.price - v.price * self.max_discount_pct // 100

    def _allowed(self, promo: Promotion, v: Variant) -> bool:
        return v.price - promo.unit_discount(v.price) >= self.floor_price(v)

    # ---------------------------------------------------------------- checkout side
    def promotion_for_code(self, code: str, product: Product, v: Variant, quantity: int, today: date) -> Promotion | None:
        """Is this code valid for this item today? Keyword conditions are not re-checked here:
        an offer that was shown must be honoured at checkout."""
        for p in self.promotions:
            if (p.code.upper() == code.strip().upper() and p.active(today) and p.covers(product)
                    and quantity >= p.min_quantity and self._allowed(p, v)):
                return p
        return None

    # ---------------------------------------------------------------- the offer
    def make_offer(self, product: Product, v: Variant, task: dict, currency: str, today: date) -> dict:
        quantity = max(1, int(task.get("quantity") or 1))
        text = " ".join(str(task.get(k) or "") for k in ("task", "query")).lower()
        words = set(re.findall(r"[a-z0-9]+", text))
        budget = task.get("budget")  # minor units

        eligible = [
            p for p in self.promotions
            if p.active(today) and p.covers(product) and quantity >= p.min_quantity and self._allowed(p, v)
            and (not p.keywords_any or any(k in words or k in text for k in p.keywords_any))
        ]
        base = {
            "variant_id": v.id, "product_id": product.id, "title": product.title, "quantity": quantity,
            "unit_price": {"amount": v.price, "currency": currency},
            "available": v.available,
        }
        if not v.available:
            return {**base, "offer": None, "reason": "out_of_stock"}
        if not eligible:
            total = v.price * quantity
            return {**base, "offer": None, "reason": "no_promotion_for_this_task",
                    "total": {"amount": total, "currency": currency},
                    "within_budget": (total <= budget) if budget is not None else None}

        best = max(eligible, key=lambda p: (p.unit_discount(v.price), p.id))
        discount = best.unit_discount(v.price) * quantity
        total = v.price * quantity - discount
        core = {
            "promotion_id": best.id, "title": best.title, "code": best.code, "funded_by": best.funded_by,
            "discount": {"amount": discount, "currency": currency},
            "total": {"amount": total, "currency": currency},
            "valid_through": best.ends.isoformat(),
            "honoured_at": "store checkout, with this code",
            "excludes": "shipping and tax, calculated at the store checkout",
        }
        task_key = json.dumps({"variant": v.id, "quantity": quantity, "task": text, "budget": budget,
                               "deliver_by": task.get("deliver_by"), "day": today.isoformat()}, sort_keys=True)
        offer_id = "of_" + hashlib.sha256(task_key.encode()).hexdigest()[:16]
        signed = json.dumps({"offer_id": offer_id, "variant_id": v.id, **core}, sort_keys=True)
        core["signature"] = hmac.new(self.secret, signed.encode(), "sha256").hexdigest()[:32]
        return {**base, "offer": {"offer_id": offer_id, **core},
                "within_budget": (total <= budget) if budget is not None else None}
