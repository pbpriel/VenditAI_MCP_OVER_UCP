"""UCP checkout sessions (dev.ucp.shopping.checkout, with the discount extension).

This server never takes payment and never stores buyer details. A valid checkout ends in
status "requires_escalation" with a continue_url: a link to the store's own checkout holding
the same items and discount code, where the buyer pays.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from .adapters import HandoffUnsupported, StoreAdapter
from .offers import OfferEngine

TTL = timedelta(hours=6)


def _msg(type_: str, code: str, content: str, severity: str | None = None, path: str | None = None) -> dict:
    m = {"type": type_, "code": code, "content": content}
    if severity:
        m["severity"] = severity
    if path:
        m["path"] = path
    return m


@dataclass
class Session:
    id: str
    created: datetime
    data: dict = field(default_factory=dict)  # the UCP checkout object we return
    canceled: bool = False


class CheckoutService:
    def __init__(self, adapter: StoreAdapter, engine: OfferEngine, links: list[dict],
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.adapter, self.engine, self.links, self.now = adapter, engine, links, now
        self.sessions: dict[str, Session] = {}
        self._done: dict[tuple[str, str], dict] = {}  # (operation, idempotency key) -> response
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ building
    def _build(self, sid: str, created: datetime, checkout_in: dict) -> tuple[dict | None, list[dict]]:
        """Return (checkout object or None, messages). None means no checkout can exist."""
        cur = self.adapter.currency
        messages: list[dict] = []
        lines, resolved = [], []
        items_in = checkout_in.get("line_items") or []
        if not items_in:
            return None, [_msg("error", "line_items_required", "Add at least one line item.", "unrecoverable", "$.line_items")]

        codes = [c for c in (checkout_in.get("discounts") or {}).get("codes", []) if isinstance(c, str) and c.strip()]
        code = codes[0] if codes else None
        if len(codes) > 1:
            messages.append(_msg("warning", "discount_code_combination_disallowed",
                                 "Only one discount code can be used; the first was kept.", "recoverable", "$.discounts.codes"))

        applied_promo = None
        for i, li in enumerate(items_in):
            path = f"$.line_items[{i}]"
            item_id = str((li.get("item") or {}).get("id", ""))
            try:
                qty = int(li.get("quantity", 1))
            except (TypeError, ValueError):
                qty = 0
            if qty < 1:
                messages.append(_msg("error", "invalid_quantity", "Quantity must be 1 or more.", "recoverable", f"{path}.quantity"))
                continue
            found = self.adapter.find_variant(item_id) if item_id else None
            if not found:
                messages.append(_msg("error", "item_not_found", f"No product variant with id '{item_id}'. Use a variant id from the catalog.",
                                     "recoverable", f"{path}.item.id"))
                continue
            product, v = found
            if not v.available:
                messages.append(_msg("error", "item_unavailable", f"{product.title} ({v.title}) is out of stock.", "recoverable", path))
                continue
            discount = 0
            if code:
                promo = self.engine.promotion_for_code(code, product, v, qty, self.now().date())
                if promo:
                    discount = promo.unit_discount(v.price) * qty
                    applied_promo = promo
            subtotal = v.price * qty
            lines.append({
                "id": f"li_{len(lines) + 1}",
                "item": {"id": v.id, "title": f"{product.title}" + (f" - {v.title}" if v.title and v.title != product.title else ""),
                         "price": v.price},
                "quantity": qty,
                "totals": [{"type": "subtotal", "amount": subtotal}, {"type": "discount", "amount": discount},
                           {"type": "total", "amount": subtotal - discount}],
            })
            resolved.append((v, qty))

        if code and not applied_promo:
            messages.append(_msg("warning", "discount_code_invalid", f"Code '{code}' does not apply to these items today.",
                                 "recoverable", "$.discounts.codes[0]"))

        if not lines:
            if all(m.get("severity") == "recoverable" and m["type"] == "error" for m in messages) and messages:
                # every item failed: nothing to act on
                for m in messages:
                    m["severity"] = "unrecoverable"
            return None, messages

        subtotal = sum(l["totals"][0]["amount"] for l in lines)
        discount = sum(l["totals"][1]["amount"] for l in lines)
        checkout = {
            "id": sid,
            "line_items": lines,
            "currency": cur,
            "totals": [{"type": "subtotal", "amount": subtotal}, {"type": "discount", "amount": discount},
                       {"type": "total", "amount": subtotal - discount}],
            "links": self.links,
            "expires_at": (created + TTL).isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
        if code:
            checkout["discounts"] = {"codes": [code], "applied": (
                [{"code": applied_promo.code, "title": applied_promo.title, "amount": discount}] if applied_promo else [])}

        has_errors = any(m["type"] == "error" for m in messages)
        try:
            checkout["continue_url"] = self.adapter.handoff_url(resolved, applied_promo.code if applied_promo else None)
        except HandoffUnsupported as e:
            messages.append(_msg("error", "too_many_items", str(e), "recoverable", "$.line_items"))
            has_errors = True

        if has_errors:
            checkout["status"] = "incomplete"
        else:
            checkout["status"] = "requires_escalation"
            messages.append(_msg("error", "payment_on_store_checkout",
                                 "Payment, shipping and tax are completed on the store's own checkout at continue_url.",
                                 "requires_buyer_input"))
        checkout["messages"] = messages
        return checkout, messages

    def _get(self, sid: str) -> Session | None:
        s = self.sessions.get(sid)
        if s and not s.canceled and self.now() > s.created + TTL:
            s.canceled = True
        return s

    @staticmethod
    def _canceled(s: Session) -> dict:
        out = {k: v for k, v in s.data.items() if k != "continue_url"}
        out["status"] = "canceled"
        out["messages"] = [_msg("error", "checkout_canceled", "This checkout was canceled or has expired. Start a new one.", "unrecoverable")]
        return out

    # ------------------------------------------------------------------ operations
    def create(self, checkout_in: dict) -> tuple[dict | None, list[dict]]:
        if "id" in (checkout_in or {}):
            return None, [_msg("error", "invalid_request", "create_checkout must not include an id.", "unrecoverable", "$.checkout.id")]
        sid = "chk_" + uuid.uuid4().hex[:20]
        created = self.now()
        checkout, messages = self._build(sid, created, checkout_in or {})
        if checkout:
            with self._lock:
                self.sessions[sid] = Session(sid, created, checkout)
        return checkout, messages

    def get(self, sid: str) -> dict | None:
        s = self._get(sid)
        if not s:
            return None
        return self._canceled(s) if s.canceled else s.data

    def update(self, sid: str, checkout_in: dict) -> tuple[dict | None, list[dict]]:
        s = self._get(sid)
        if not s:
            return None, [_msg("error", "checkout_not_found", f"No checkout '{sid}'.", "unrecoverable", "$.id")]
        if s.canceled:
            return self._canceled(s), []
        if "id" in (checkout_in or {}):
            return s.data, [_msg("error", "invalid_request", "The checkout object must not contain an id.", "recoverable", "$.checkout.id")]
        merged = {"line_items": s.data["line_items"], "discounts": s.data.get("discounts", {}), **(checkout_in or {})}
        merged["line_items"] = [{"item": {"id": li["item"]["id"]}, "quantity": li["quantity"]} for li in merged["line_items"]]
        checkout, messages = self._build(sid, s.created, merged)
        if checkout:
            s.data = checkout
            return checkout, messages
        return s.data, messages

    def complete(self, sid: str, key: str) -> dict | None:
        with self._lock:
            if ("complete", key) in self._done:
                return self._done[("complete", key)]
        s = self._get(sid)
        if not s:
            return None
        if s.canceled:
            out = self._canceled(s)
        else:
            out = dict(s.data)
            out["messages"] = [m for m in out.get("messages", []) if m["code"] != "payment_on_store_checkout"] + [
                _msg("error", "payment_handler_unsupported",
                     "This store takes payment only on its own checkout. Send the buyer to continue_url to pay.",
                     "requires_buyer_input")]
        with self._lock:
            self._done[("complete", key)] = out
        return out

    def cancel(self, sid: str, key: str) -> dict | None:
        with self._lock:
            if ("cancel", key) in self._done:
                return self._done[("cancel", key)]
        s = self._get(sid)
        if not s:
            return None
        s.canceled = True
        out = self._canceled(s)
        out["messages"] = []
        with self._lock:
            self._done[("cancel", key)] = out
        return out

    def today(self) -> date:
        return self.now().date()
