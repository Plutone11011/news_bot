"""Cloudflare Workers Python entry point.

Re-exported by ``src/worker.py`` (the ``main`` in ``wrangler.toml``).
Exports ``on_fetch`` (HTTP) and ``on_scheduled`` (cron).
"""
from __future__ import annotations

from typing import Any

from news_bot.bot.telegram import TelegramClient
from news_bot.config import load_config
from news_bot.core.pipeline import run_sources
from news_bot.sources.registry import build_sources
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.http_client import HttpClient


async def _do_run(env: Any, *, force: bool = False) -> None:
    cfg = load_config(env)
    http = HttpClient.from_workers_fetch(env)
    store = KVStore.from_workers(env, cfg.kv_binding)
    telegram = TelegramClient(cfg, http)
    await run_sources(cfg, build_sources(cfg), store, telegram, http, force=force)


async def _newsletter_step(env: Any, msg_id: str) -> dict[str, Any]:
    from news_bot.core.source import SourceContext, local_now
    from news_bot.sources.newsletter import DailyDoseSource

    cfg = load_config(env)
    http = HttpClient.from_workers_fetch(env)
    store = KVStore.from_workers(env, cfg.kv_binding)
    ctx = SourceContext(cfg=cfg, http=http, store=store, now=local_now(cfg.timezone))
    return await DailyDoseSource.from_config(cfg).step(ctx, msg_id, TelegramClient(cfg, http))


async def on_fetch(request: Any, env: Any, ctx: Any) -> Any:
    from js import URL, Response  # type: ignore[attr-defined]

    cfg = load_config(env)
    url = URL.new(request.url)

    if url.pathname in ("/health", "/healthz"):
        store = KVStore.from_workers(env, cfg.kv_binding)
        body = {"ok": True, "service": "news-bot", "environment": cfg.environment,
                "sources": list(cfg.enabled_sources), **(await store.get_last_run())}
        import json

        return Response.new(json.dumps(body),
                            headers={"content-type": "application/json"})

    if url.pathname == "/check":
        secret = url.searchParams.get("secret")
        if not cfg.run_secret or not secret or secret != cfg.run_secret:
            return Response.new("forbidden", status=403)
        force = url.searchParams.get("force") in ("1", "true", "yes")
        ctx.waitUntil(_do_run(env, force=force))
        return Response.new("accepted — run started", status=202)

    if url.pathname == "/newsletter":
        # Test one specific email: each call advances it one phase (fetch → split →
        # summarize → deliver) so every request stays inside the CPU budget.
        # Repeat until "phase" is "delivered".
        secret = url.searchParams.get("secret")
        if not cfg.run_secret or not secret or secret != cfg.run_secret:
            return Response.new("forbidden", status=403)
        msg_id = url.searchParams.get("id")
        if not msg_id:
            return Response.new("missing ?id=<gmail message id>", status=400)
        import json

        try:
            body, status = await _newsletter_step(env, str(msg_id)), 200
        except Exception as exc:  # noqa: BLE001
            body, status = {"id": str(msg_id), "error": repr(exc)}, 500
        return Response.new(json.dumps(body), status=status,
                            headers={"content-type": "application/json"})

    if url.pathname == "/":
        return Response.new(
            "news-bot worker active. Try /health, /check?secret=… or /newsletter?secret=…&id=…",
            headers={"content-type": "text/plain; charset=utf-8"},
        )

    return Response.new("not found", status=404)


async def on_scheduled(event: Any, env: Any, ctx: Any) -> None:
    """Triggered by ``[triggers].crons`` in wrangler.toml."""
    ctx.waitUntil(_do_run(env))
