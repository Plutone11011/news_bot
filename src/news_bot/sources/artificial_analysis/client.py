"""Thin client for the Artificial Analysis Data API v2.

Docs: https://artificialanalysis.ai/data-api/docs — auth via ``x-api-key``.
Free tier: 100 requests / 24h, only the ``…/free`` endpoints.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from news_bot.toolkits.http_client import HttpClient, HttpResponse

log = logging.getLogger(__name__)

BASE_URL = "https://artificialanalysis.ai/api/v2"
MAX_PAGES = 10  # safety net against runaway pagination eating the daily quota


class AAError(RuntimeError):
    pass


class AAAuthError(AAError):
    """401 — missing or invalid API key."""


class AAClient:
    def __init__(self, http: HttpClient, api_key: str, base_url: str = BASE_URL) -> None:
        if not api_key:
            raise AAAuthError("ARTIFICIAL_ANALYSIS_KEY is not configured")
        self.http = http
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.tier: str | None = None
        self.rate_limit_remaining: int | None = None
        self.requests_made = 0

    @property
    def is_pro(self) -> bool:
        return self.tier is not None and self.tier.lower() != "free"

    # ------------------------------------------------------------------
    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """GET ``path`` → parsed JSON. Returns ``None`` on 403/404 (endpoint not
        available on this tier) so callers can simply skip that board."""
        url = f"{self.base_url}/{path.lstrip('/')}"
        resp = await self._request(url, params)
        if resp.status == 401:
            raise AAAuthError("Artificial Analysis rejected the API key (401)")
        if resp.status in (403, 404):
            log.info("AA %s → %s (not available on this tier)", path, resp.status)
            return None
        if not resp.ok:
            raise AAError(f"Artificial Analysis HTTP {resp.status} for {path}")
        data = resp.json()
        if isinstance(data, dict) and data.get("tier") and self.tier is None:
            self.tier = str(data["tier"])
        return data

    async def _request(self, url: str, params: dict[str, Any] | None) -> HttpResponse:
        headers = {"x-api-key": self.api_key, "accept": "application/json"}
        resp = await self.http.arequest("GET", url, params=params, headers=headers)
        self.requests_made += 1
        if resp.status == 429:
            wait = _float(resp.header("retry-after"), 5.0)
            if wait > 60:
                raise AAError(f"Artificial Analysis rate limit hit; retry after {int(wait)}s")
            await asyncio.sleep(wait)
            resp = await self.http.arequest("GET", url, params=params, headers=headers)
            self.requests_made += 1
            if resp.status == 429:
                raise AAError("Artificial Analysis rate limit hit (429 twice)")
        self._track(resp)
        return resp

    def _track(self, resp: HttpResponse) -> None:
        tier = resp.header("x-aa-tier")
        if tier:
            self.tier = tier
        remaining = resp.header("x-ratelimit-remaining")
        if remaining is not None:
            try:
                self.rate_limit_remaining = int(remaining)
            except ValueError:
                pass

    # ------------------------------------------------------------------
    async def paginated(self, path: str) -> list[dict[str, Any]] | None:
        """Collect ``data`` across all pages (``pagination.has_more``)."""
        items: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            data = await self.get(path, {"page": page} if page > 1 else None)
            if data is None:
                return None if page == 1 else items
            items.extend(data.get("data") or [])
            pag = data.get("pagination") or {}
            if not pag.get("has_more"):
                break
        return items

    async def language_models(self, pro: bool = False) -> list[dict[str, Any]] | None:
        return await self.paginated("language/models" if pro else "language/models/free")

    async def media(self, category: str) -> list[dict[str, Any]] | None:
        data = await self.get(f"media/{category}/models/free")
        return None if data is None else list(data.get("data") or [])


def _float(v: str | None, default: float) -> float:
    try:
        return float(v) if v is not None else default
    except ValueError:
        return default
