import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from merchant_agent.adapters.git_store import GitStoreAdapter
from merchant_agent.offers import OfferEngine

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "git-store"
TODAY = date(2026, 12, 20)


@pytest.fixture
def store_dir(tmp_path):
    for f in ("catalog.json", "rules.json", "merchant.json"):
        shutil.copy(EXAMPLE / f, tmp_path / f)
    return tmp_path


@pytest.fixture
def adapter(store_dir):
    return GitStoreAdapter(store_dir / "catalog.json", "https://emberline.example/cart?items={items}&discount={code}")


@pytest.fixture
def rules():
    return json.loads((EXAMPLE / "rules.json").read_text())


@pytest.fixture
def engine(rules):
    return OfferEngine(rules, secret=b"test-secret")


@pytest.fixture
def clock():
    """A settable clock for checkout expiry tests."""
    class Clock:
        t = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

        def __call__(self):
            return self.t
    return Clock()
