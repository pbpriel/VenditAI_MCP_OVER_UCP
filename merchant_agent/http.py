"""A tiny JSON-over-HTTP helper with no extra dependencies.

Adapters take an `http` function so tests can pass a fake one and never touch the network.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

HttpFn = Callable[[str, str, dict, Any], Any]  # (method, url, headers, json_body) -> parsed JSON


class UpstreamError(Exception):
    """The store platform answered with an error, or could not be reached."""


def fetch_json(method: str, url: str, headers: dict | None = None, body: Any = None, timeout: float = 15.0) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "venditai-merchant-agent/0.1")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "null")
    except urllib.error.HTTPError as e:
        raise UpstreamError(f"{method} {url} returned HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise UpstreamError(f"{method} {url} failed: {e}") from None
