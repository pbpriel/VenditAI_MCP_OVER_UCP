"""The one interface every store platform implements."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Product, Variant


class HandoffUnsupported(Exception):
    """The platform cannot build a checkout link for this cart (for example several items)."""


class StoreAdapter(ABC):
    currency: str = "USD"

    @abstractmethod
    def search(self, query: str | None, limit: int, offset: int = 0) -> list[Product]:
        """Products matching a free-text query, best match first. Empty query lists the catalogue."""

    @abstractmethod
    def get(self, ids: list[str]) -> list[Product]:
        """Products by product id or variant id. Unknown ids are skipped."""

    @abstractmethod
    def handoff_url(self, lines: list[tuple[Variant, int]], discount_code: str | None) -> str:
        """A link to the store's own checkout holding these items (and the discount code, if any).
        The buyer pays there; this server never handles payment."""

    def find_variant(self, variant_id: str) -> tuple[Product, Variant] | None:
        for p in self.get([variant_id]):
            v = p.variant(variant_id)
            if v:
                return p, v
        return None
