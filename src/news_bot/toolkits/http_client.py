from __future__ import annotations

import json as _json
import urllib.parse
from typing import Any


class HttpClient:
    """Small async HTTP toolkit for API/RSS sources.

    Two factories:
    * :meth:`from_local_env`  — CPython host via ``aiohttp.ClientSession``.
    * :meth:`from_workers_fetch` — Cloudflare Workers via ``from js import fetch``.
    """

    def __init__(self, backend: Any) -> None:
        self._backend = backend

    # ------------------------------------------------------------------
    # Factories
    # ------------------------------------------------------------------
    @classmethod
    async def from_local_env(cls, timeout_s: float = 30.0) -> "HttpClient":
        import aiohttp  # local only (dev extra)

        session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout_s),
            headers={"user-agent": "news-bot/0.1 (aiohttp)"},
        )
        return cls(backend=(_AiohttpBackend(session)))

    @classmethod
    def from_workers_fetch(cls, env: object) -> "HttpClient":  # noqa: ARG002
        return cls(backend=_WorkersFetchBackend())

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def aget_bytes(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> bytes:
        u = self._with_query(url, params)
        return await self._backend.get_bytes(u, headers or {})

    async def aget_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        raw = await self.aget_bytes(url, params=params, headers=headers)
        return _json.loads(raw)

    async def apost_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> Any:
        h = {"content-type": "application/json; charset=utf-8"}
        if headers:
            h.update(headers)
        body = _json.dumps(payload).encode("utf-8")
        raw = await self._backend.post_bytes(url, body, h)
        return _json.loads(raw)

    async def apost_multipart(
        self,
        url: str,
        fields: dict[str, Any],
        files: list[tuple[str, str, bytes | str, str]],
        *,
        headers: dict[str, str] | None = None,
    ) -> Any:
        from news_bot.utils.multipart import encode_multipart

        body, content_type = encode_multipart(fields, files)
        h = {"content-type": content_type}
        if headers:
            h.update(headers)
        raw = await self._backend.post_bytes(url, body, h)
        return _json.loads(raw)

    async def close(self) -> None:
        try:
            await self._backend.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    @staticmethod
    def _with_query(url: str, params: dict[str, Any] | None) -> str:
        if not params:
            return url
        sep = "&" if "?" in url else "?"
        return url + sep + urllib.parse.urlencode(params)


# ======================================================================
# Backends
# ======================================================================
class _AiohttpBackend:
    def __init__(self, session: Any) -> None:
        self.s = session

    async def get_bytes(self, url: str, headers: dict[str, str]) -> bytes:
        async with self.s.get(url, headers=headers) as r:
            r.raise_for_status()
            return await r.read()

    async def post_bytes(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        async with self.s.post(url, data=body, headers=headers) as r:
            r.raise_for_status()
            return await r.read()

    async def close(self) -> None:
        try:
            await self.s.close()
        except Exception:
            pass


class _WorkersFetchBackend:
    async def get_bytes(self, url: str, headers: dict[str, str]) -> bytes:
        return await self._fetch("GET", url, None, headers)

    async def post_bytes(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        return await self._fetch("POST", url, body, headers)

    async def _fetch(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> bytes:
        from js import fetch, Headers  # type: ignore[attr-defined]

        hdrs = Headers.new()
        for k, v in headers.items():
            hdrs.append(k, v)
        init: dict[str, Any] = {"method": method, "headers": hdrs}
        if body is not None:
            init["body"] = body
        resp = await fetch(url, init)
        if not resp.ok:
            raise RuntimeError(f"Workers fetch HTTP {resp.status} for {method} {url}")
        buf = await resp.arrayBuffer()
        return bytes(buf.to_py())

    async def close(self) -> None:
        return None
