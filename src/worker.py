"""Cloudflare Workers entry point (``main`` in wrangler.toml).

Lives at ``src/`` so the ``news_bot`` package is part of the uploaded bundle.
"""
from news_bot.entry.cf_worker import on_fetch, on_scheduled

__all__ = ["on_fetch", "on_scheduled"]
