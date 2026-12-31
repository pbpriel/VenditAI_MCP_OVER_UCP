"""The merchant agent's own log: one JSON line per event in logs/events.jsonl.

Records what shopping agents asked and what the store answered: searches, offers,
checkouts. Never records buyer details (the server does not accept them anyway).
Note that `task` is the shopping task in the agent's own words, so it can contain
whatever the agent chose to write there.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


class EventLog:
    def __init__(self, path: Path | None):
        self.path = path
        self._lock = threading.Lock()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **fields) -> None:
        if not self.path:
            return
        line = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), "event": event, **fields}
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")


def agent_name(meta: dict | None) -> str | None:
    """Which agent platform called (its UCP profile URL), not who the shopper is."""
    agent = (meta or {}).get("ucp-agent") if isinstance(meta, dict) else None
    if isinstance(agent, dict) and isinstance(agent.get("profile"), str):
        return agent["profile"][:200]
    return None


def read_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _money(minor: int, currency: str) -> str:
    return f"{minor / 100:,.2f} {currency}"


def report(events: list[dict]) -> str:
    """A plain-language summary of the log."""
    if not events:
        return "No events logged yet."
    by = Counter(e["event"] for e in events)
    lines = [f"Events from {events[0]['ts']} to {events[-1]['ts']}", ""]

    searches = [e for e in events if e["event"] == "search"]
    lines.append(f"Searches: {len(searches)}")
    for q, n in Counter((e.get("query") or "(browse all)") for e in searches).most_common(10):
        lines.append(f"  {n} x {q}")
    shown = Counter(t for e in searches for t in e.get("titles", []))
    if shown:
        lines.append("  Most shown: " + ", ".join(f"{t} ({n})" for t, n in shown.most_common(5)))

    offers = [e for e in events if e["event"] == "offer"]
    made = [e for e in offers if e.get("code")]
    lines += ["", f"Offer requests: {len(offers)}  (offer made: {len(made)}, none: {len(offers) - len(made)})"]
    for code, n in Counter(e["code"] for e in made).most_common():
        funders = {e.get("funded_by") for e in made if e["code"] == code}
        lines.append(f"  {code}: offered {n} x, funded by {', '.join(sorted(f for f in funders if f))}")
    for reason, n in Counter(e.get("reason") for e in offers if not e.get("code")).most_common():
        lines.append(f"  no offer ({reason}): {n}")
    for e in offers[-5:]:
        lines.append(f"  - \"{(e.get('task') or '')[:80]}\" -> {e.get('product')}: {e.get('code') or e.get('reason')}")

    checkouts = [e for e in events if e["event"] in ("checkout_created", "checkout_updated")]
    lines += ["", f"Checkouts created: {by['checkout_created']}  (updated {by['checkout_updated']} x, "
                  f"completion attempts {by['checkout_completed']}, canceled {by['checkout_canceled']})"]
    ready = {}
    for e in checkouts:  # last state per checkout
        if e.get("checkout_id"):
            ready[e["checkout_id"]] = e
    handed = [e for e in ready.values() if e.get("status") == "requires_escalation"]
    if handed:
        cur = handed[0].get("currency", "")
        lines.append(f"  Sent to store checkout: {len(handed)}, worth {_money(sum(e.get('total', 0) for e in handed), cur)}"
                     f" after {_money(sum(e.get('discount', 0) for e in handed), cur)} of discounts")
        codes = Counter(e.get("code_applied") for e in handed if e.get("code_applied"))
        if codes:
            lines.append("  Codes applied: " + ", ".join(f"{c} ({n})" for c, n in codes.most_common()))
    failed = Counter(e.get("status") for e in ready.values() if e.get("status") not in ("requires_escalation",))
    for status, n in failed.items():
        lines.append(f"  {status}: {n}")

    agents = Counter(e.get("agent") or "(not given)" for e in events)
    lines += ["", "Agents: " + ", ".join(f"{a} ({n})" for a, n in agents.most_common(5))]
    lines += ["", "Note: these are checkouts handed to the store. Completed orders are in Shopify/WooCommerce."]
    return "\n".join(lines)
