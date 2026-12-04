"""Bing Webmaster Tools API client. Read-only: only GET methods are ever called.

API: https://ssl.bing.com/webmaster/api.svc/json/{Method}?apikey=...  (key from Bing Webmaster Tools →
Settings → API access → API key). Responses are {"d": ...}; dates come as "/Date(1700000000000-0700)/".
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from . import __version__

BASE = "https://ssl.bing.com/webmaster/api.svc/json"
_DATE = re.compile(r"^/Date\((-?\d+)([+-]\d{4})?\)/$")


try:  # mcp >= 2 only shows the message of a ToolError to the client
    from mcp.server.mcpserver.exceptions import ToolError as _Base
except ImportError:  # mcp 1.x
    try:
        from mcp.server.fastmcp.exceptions import ToolError as _Base
    except ImportError:
        _Base = Exception


class BingError(_Base):
    pass


def parse_dates(obj: Any) -> Any:
    """Turn every "/Date(ms±zzzz)/" string into an ISO date (YYYY-MM-DD, UTC)."""
    if isinstance(obj, str):
        m = _DATE.match(obj)
        if m:
            return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).date().isoformat()
        return obj
    if isinstance(obj, list):
        return [parse_dates(x) for x in obj]
    if isinstance(obj, dict):
        return {k: parse_dates(v) for k, v in obj.items() if k != "__type"}
    return obj


class BingClient:
    def __init__(self, api_key: str | None = None, base: str | None = None, timeout: float = 30):
        self.api_key = api_key or os.environ.get("BING_WEBMASTER_API_KEY", "").strip()
        self.base = (base or os.environ.get("BING_WEBMASTER_BASE") or BASE).rstrip("/")
        self.default_site = os.environ.get("BING_SITE_URL", "").strip() or None
        self._http = httpx.Client(timeout=timeout,
                                  headers={"User-Agent": f"bing-ai-visibility-mcp/{__version__}",
                                           "Accept": "application/json"})

    def site(self, site_url: str | None) -> str:
        s = (site_url or self.default_site or "").strip()
        if not s:
            raise BingError("No site given. Pass site_url (as listed by list_sites) or set BING_SITE_URL.")
        return s

    def get(self, method: str, params: dict | None = None) -> Any:
        if not self.api_key:
            raise BingError("BING_WEBMASTER_API_KEY is not set. Bing Webmaster Tools → Settings → "
                            "API access → API key.")
        if not method.startswith("Get"):
            raise BingError(f"{method}: only read (Get*) methods are allowed.")
        q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        q["apikey"] = self.api_key
        try:
            r = self._http.get(f"{self.base}/{method}", params=q)
        except httpx.HTTPError as e:
            raise BingError(f"{method}: network error: {type(e).__name__}") from None
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code != 200 or not isinstance(body, dict) or "d" not in body:
            msg = (body or {}).get("Message") if isinstance(body, dict) else None
            if msg and "InvalidApiKey" in msg:
                raise BingError("Bing rejected the API key (InvalidApiKey).")
            if msg and "NotAuthorized" in msg:
                raise BingError(f"{method}: this key has no access to that site (NotAuthorized). "
                                "Use the exact site URL from list_sites.")
            raise BingError(f"{method}: HTTP {r.status_code}: {msg or (r.text or '')[:200]}")
        return parse_dates(body["d"])
