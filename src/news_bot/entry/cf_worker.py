"""Cloudflare Workers Python entry point.

Re-exported by ``src/worker.py`` (the ``main`` in ``wrangler.toml``).
Exports ``on_fetch`` (HTTP) and ``on_scheduled`` (cron).
"""
from __future__ import annotations

from typing import Any

from news_bot.bot.telegram import TelegramClient
from news_bot.config import load_config
from news_bot.core.pipeline import RunSummary, run_sources
from news_bot.sources.registry import build_sources
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.http_client import HttpClient


async def _do_run(env: Any, *, force: bool = False) -> RunSummary:
    cfg = load_config(env)
    http = HttpClient.from_workers_fetch(env)
    store = KVStore.from_workers(env, cfg.kv_binding)
    telegram = TelegramClient(cfg, http)
    summary = await run_sources(cfg, build_sources(cfg), store, telegram, http, force=force)
    print(f"run: {summary.posts_sent} posts, skipped={summary.skipped}, errors={summary.errors}")
    return summary


async def _newsletter_step(env: Any, source_id: str, msg_id: str) -> dict[str, Any]:
    from news_bot.core.source import SourceContext, local_now
    from news_bot.sources.newsletter import NEWSLETTERS

    cfg = load_config(env)
    http = HttpClient.from_workers_fetch(env)
    store = KVStore.from_workers(env, cfg.kv_binding)
    ctx = SourceContext(cfg=cfg, http=http, store=store, now=local_now(cfg.timezone))
    return await NEWSLETTERS[source_id].from_config(cfg).step(ctx, msg_id, TelegramClient(cfg, http))


def _respond(body: Any, status: int = 200) -> Any:
    """Build a JS ``Response``. ``body`` is text, or a dict/list sent as JSON.

    The init must be a plain JS object: Pyodide turns a Python dict into a JS
    ``Map``, which ``Response`` rejects ("not of type 'Sequence'") and which
    aborts the whole isolate (error 1101)."""
    import json

    from js import Object, Response  # type: ignore[attr-defined]
    from pyodide.ffi import to_js  # type: ignore[import-not-found]

    if isinstance(body, (dict, list)):
        text, ctype = json.dumps(body), "application/json"
    else:
        text, ctype = str(body), "text/plain; charset=utf-8"
    init = to_js({"status": status, "headers": {"content-type": ctype}},
                 dict_converter=Object.fromEntries)
    return Response.new(text, init)


def _authorized(cfg: Any, url: Any) -> bool:
    secret = url.searchParams.get("secret")
    return bool(cfg.run_secret and secret and secret == cfg.run_secret)


async def on_fetch(request: Any, env: Any, ctx: Any) -> Any:
    from js import URL  # type: ignore[attr-defined]

    cfg = load_config(env)
    url = URL.new(request.url)

    if url.pathname in ("/health", "/healthz"):
        store = KVStore.from_workers(env, cfg.kv_binding)
        return _respond({"ok": True, "service": "news-bot", "environment": cfg.environment,
                         "sources": list(cfg.enabled_sources), **(await store.get_last_run())})

    if url.pathname == "/check":
        if not _authorized(cfg, url):
            return _respond("forbidden", 403)
        force = url.searchParams.get("force") in ("1", "true", "yes")
        summary = await _do_run(env, force=force)  # inline: see on_scheduled
        return _respond(summary.__dict__)

    if url.pathname == "/newsletter":
        # Test one specific email: each call advances it one phase (fetch → split →
        # summarize → deliver) so every request stays inside the CPU budget.
        # Repeat until "phase" is "delivered". &source= picks the newsletter.
        from news_bot.sources.newsletter import NEWSLETTERS

        if not _authorized(cfg, url):
            return _respond("forbidden", 403)
        msg_id = url.searchParams.get("id")
        if not msg_id:
            return _respond("missing ?id=<gmail message id>", 400)
        source_id = str(url.searchParams.get("source") or "newsletter_dds")
        if source_id not in NEWSLETTERS:
            return _respond(f"unknown source {source_id}", 400)
        try:
            return _respond(await _newsletter_step(env, source_id, str(msg_id)))
        except Exception as exc:  # noqa: BLE001
            return _respond({"id": str(msg_id), "error": repr(exc)}, 500)

    if url.pathname == "/":
        return _respond("news-bot worker active. Try /health, /check?secret=… "
                        "or /newsletter?secret=…&id=…")

    return _respond("not found", 404)


async def on_scheduled(event: Any, env: Any, ctx: Any) -> None:
    """Triggered by ``[triggers].crons`` in wrangler.toml.

    Awaited directly: the runtime keeps the invocation alive until the handler
    returns. Don't pass a coroutine to ``ctx.waitUntil``: Pyodide hands JS a
    borrowed proxy that is destroyed when the call returns, so the run never starts.
    """
    await _do_run(env)
