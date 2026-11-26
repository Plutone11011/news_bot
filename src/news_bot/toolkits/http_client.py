from __future__ import annotations

import json as _json
import urllib.parse
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)  # lower-cased keys
    body: bytes = b""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        return _json.loads(self.body)

    def header(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name.lower(), default)


class HttpError(RuntimeError):
    def __init__(self, method: str, url: str, resp: HttpResponse) -> None:
        super().__init__(f"HTTP {resp.status} for {method} {url}")
        self.response = resp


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
            headers={"user-agent": "news-bot/0.2 (aiohttp)"},
        )
        return cls(backend=_AiohttpBackend(session))

    @classmethod
    def from_workers_fetch(cls, env: object | None = None) -> "HttpClient":  # noqa: ARG003
        return cls(backend=_WorkersFetchBackend())

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def arequest(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> HttpResponse:
        """Perform a request and return status/headers/body. Never raises on HTTP status."""
        u = self._with_query(url, params)
        return await self._backend.request(method.upper(), u, body, headers or {})

    async def aget_bytes(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> bytes:
        resp = await self.arequest("GET", url, params=params, headers=headers)
        if not resp.ok:
            raise HttpError("GET", url, resp)
        return resp.body

    async def aget_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return _json.loads(await self.aget_bytes(url, params=params, headers=headers))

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
        resp = await self.arequest("POST", url, headers=h, body=body)
        if not resp.ok:
            raise HttpError("POST", url, resp)
        return resp.json()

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

    async def request(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> HttpResponse:
        async with self.s.request(method, url, data=body, headers=headers) as r:
            data = await r.read()
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            return HttpResponse(status=r.status, headers=hdrs, body=data)

    async def close(self) -> None:
        try:
            await self.s.close()
        except Exception:
            pass


class _WorkersFetchBackend:
    async def request(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> HttpResponse:
        from js import Headers, Object, fetch  # type: ignore[attr-defined]
        from pyodide.ffi import to_js  # type: ignore[import-not-found]

        hdrs = Headers.new()
        for k, v in headers.items():
            hdrs.append(k, v)
        init: dict[str, Any] = {"method": method, "headers": hdrs}
        if body is not None:
            init["body"] = to_js(body)
        resp = await fetch(url, to_js(init, dict_converter=Object.fromEntries))
        buf = await resp.arrayBuffer()
        out_headers: dict[str, str] = {}
        for pair in resp.headers.entries():
            k, v = pair[0], pair[1]
            out_headers[str(k).lower()] = str(v)
        return HttpResponse(
            status=int(resp.status), headers=out_headers, body=bytes(buf.to_py())
        )

    async def close(self) -> None:
        return None
