from __future__ import annotations

import asyncio
from typing import Any, Self

from news_bot.config import Config

UA_CHROME_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class PlaywrightBrowserClient:
    """Session-style Playwright/Chromium wrapper.

    Two launch factories, one behaviour:
    * :meth:`from_local` — host CPython + Playwright distribution
      (dev/tests, ``playwright.chromium.launch(headless=True)``).
    * :meth:`from_workers` — Cloudflare Workers Browser Run binding
      (production, ``await env.BROWSER.launch()``).

    In both cases the caller receives the same page-aware session object
    exposing :class:`BrowserClient`.
    """

    def __init__(self, pw: Any, browser: Any, ctx: Any, page: Any) -> None:
        self.pw = pw
        self.browser = browser
        self.ctx = ctx
        self.page = page

    # ------------------------------------------------------------------
    # Factories
    # ------------------------------------------------------------------
    @classmethod
    async def from_local(cls, *, headless: bool = True) -> Self:
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=headless)
        ctx = await browser.new_context(
            locale="it-IT",
            user_agent=UA_CHROME_DESKTOP,
            viewport={"width": 1440, "height": 900},
        )
        await ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        page = await ctx.new_page()
        return cls(pw=pw, browser=browser, ctx=ctx, page=page)

    @classmethod
    async def from_workers(cls, env: object, cfg: Config) -> Self:
        browser = await getattr(env, cfg.browser_binding).launch()
        ctx = await browser.new_context(
            locale="it-IT",
            user_agent=UA_CHROME_DESKTOP,
            viewport={"width": 1440, "height": 900},
        )
        try:
            await ctx.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )
        except Exception:
            pass
        page = await ctx.new_page()
        return cls(pw=None, browser=browser, ctx=ctx, page=page)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _kw(kw: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in kw.items():
            if k == "timeout_ms" and isinstance(v, int):
                out["timeout"] = float(v)
            elif k == "wait_selector" and v is not None:
                out["wait_for_selector"] = v
            elif k == "wait_until" and isinstance(v, str):
                out[k] = v
            elif v is not None and k not in ("wait_selector", "timeout_ms"):
                out[k] = v
        return out

    # ------------------------------------------------------------------
    # BrowserClient protocol
    # ------------------------------------------------------------------
    async def goto(
        self,
        url: str,
        *,
        wait_until: str = "networkidle",
        wait_selector: str | None = None,
        timeout_ms: int = 30_000,
    ) -> None:
        opts = self._kw({"wait_until": wait_until, "timeout_ms": timeout_ms})
        await self.page.goto(url, **opts)
        if wait_selector is not None:
            try:
                await self.page.wait_for_selector(wait_selector, timeout=float(timeout_ms // 2))
            except Exception:
                await asyncio.sleep(1.0)

    async def click(self, selector: str, *, timeout_ms: int = 10_000) -> None:
        await self.page.click(selector, timeout=float(timeout_ms))

    async def select_option(
        self, selector: str, value: str, *, timeout_ms: int = 5_000
    ) -> None:
        await self.page.select_option(selector, value, timeout=float(timeout_ms))

    async def content_html(self) -> str:
        return await self.page.content()

    async def query_all_html(self, selector: str) -> list[str]:
        items = await self.page.query_selector_all(selector)
        out: list[str] = []
        for it in items:
            try:
                html = await it.evaluate("el => el.outerHTML")
            except Exception:
                html = ""
            out.append(html)
        return out

    async def get_attribute(self, selector: str, attr: str) -> str | None:
        el = await self.page.query_selector(selector)
        if el is None:
            return None
        return await el.get_attribute(attr)

    async def inner_text(self, selector: str) -> str | None:
        el = await self.page.query_selector(selector)
        if el is None:
            return None
        try:
            return await el.inner_text()
        except Exception:
            return None

    async def download_bytes(self, url: str, *, timeout_ms: int = 60_000) -> bytes:
        referer: str = ""
        try:
            referer = self.page.url
        except Exception:
            referer = ""
        headers = {"referer": referer} if referer else None
        req = self.ctx.request
        resp = await req.get(url, timeout=float(timeout_ms), headers=headers or None)
        if not resp.ok:
            raise RuntimeError(
                f"download_bytes HTTP {resp.status} for {url}"
            )
        return await resp.body()

    async def close(self) -> None:
        errors: list[Exception] = []
        for fn in (
            lambda: self.page.close() if getattr(self, "page", None) is not None else None,
            lambda: self.ctx.close() if getattr(self, "ctx", None) is not None else None,
            lambda: self.browser.close() if getattr(self, "browser", None) is not None else None,
        ):
            try:
                coro = fn()
                if hasattr(coro, "__await__"):
                    await coro
            except Exception as exc:
                errors.append(exc)
        if self.pw is not None:
            try:
                await self.pw.stop()
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise errors[0]
