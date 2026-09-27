"""Cloudflare Workers Python entry point.

This module exports the required Worker entry points ``on_fetch`` and ``on_scheduled``.
It's referenced as ``main = "src/news_bot/entry/cf_worker.py"`` in ``wrangler.toml``.

The same browser (`PlaywrightBrowserClient.from_workers`) runs Playwright/Chromium *inside
the same Worker* via Cloudflare Browser Run — no external scraping services required,
per user specification.
"""
from __future__ import annotations

from typing import Any

from news_bot.bot.telegram import TelegramClient
from news_bot.config import load_config
from news_bot.runner.pipeline import run_check
from news_bot.sources.ministero_salute import MinisteroSaluteSource
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.browser.playwright_client import PlaywrightBrowserClient
from news_bot.toolkits.http_client import HttpClient


async def _do_run(env: Any) -> None:
    cfg = load_config(env)
    browser = await PlaywrightBrowserClient.from_workers(env, cfg)
    http = HttpClient.from_workers_fetch(env)
    try:
        store = KVStore.from_workers(env, cfg.kv_binding)
        telegram = TelegramClient(cfg)
        try:
            sources = [
                MinisteroSaluteSource(cfg, browser),
            ]
            source_downloaders = {
                MinisteroSaluteSource.source_id: browser.download_bytes,
            }
            await run_check(cfg, sources, source_downloaders, store, telegram)
        finally:
            await telegram.close()
    finally:
        try:
            await browser.close()
        finally:
            await http.close()


async def on_fetch(request: Any, env: Any, ctx: Any) -> Any:
    from js import Response, URL  # type: ignore[attr-defined]

    cfg = load_config(env)
    url = URL.new(request.url)

    if url.pathname in ("/health", "/healthz"):
        store = KVStore.from_workers(env, cfg.kv_binding)
        last_run = await store.get_last_run()
        body = {
            "ok": True,
            "service": "news-bot",
            "environment": cfg.environment,
            **last_run,
        }
        return Response.json(body)

    if url.pathname == "/check":
        secret = url.searchParams.get("secret")
        if not secret or secret != cfg.run_secret:
            return Response.new("forbidden", status=403)
        ctx.waitUntil(_do_run(env))
        return Response.new("accepted — check running", status=202)

    if url.pathname == "/":
        return Response.new(
            "news-bot worker active. Try /health or /check?secret=…",
            status=200,
            headers={"content-type": "text/plain; charset=utf-8"},
        )

    return Response.new("not found", status=404)


async def on_scheduled(event: Any, env: Any, ctx: Any) -> None:
    """Triggered by ``[triggers].crons`` in wrangler.toml."""
    ctx.waitUntil(_do_run(env))
