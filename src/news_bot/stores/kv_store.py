from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from news_bot.sources.base import NewsItem
from news_bot.utils.dates import parse_italian_date

KEY_SEEN_PREFIX = "seen"
KEY_STATE_INIT = "state:initialized"
KEY_STATE_LAST_RUN = "state:last_run"
SEEN_TTL_SECONDS = 365 * 24 * 60 * 60  # 1 year


# ----------------------------------------------------------------------
# Workers KV backend (production + wrangler dev)
# ----------------------------------------------------------------------
class KVStore:
    """Workers KV backend, with Local JSON fallback for CLI mode.

    Usage (Workers):  ``KVStore(getattr(env, cfg.kv_binding))``
    Usage (CLI/tests): ``KVStore.from_local_path("./data/kv.json")``
    """

    def __init__(self, binding: Any, *, local_path: str | Path | None = None) -> None:
        self._binding = binding
        self._local: Path | None = Path(local_path) if local_path else None
        self._mem: dict[str, str] | None = None
        self._lock = asyncio.Lock()
        if local_path is not None:
            self._load_local()

    # ------------------------------------------------------------------
    # Factories
    # ------------------------------------------------------------------
    @classmethod
    def from_workers(cls, env: object, binding_name: str) -> "KVStore":
        return cls(getattr(env, binding_name))

    @classmethod
    def from_local_path(cls, path: str | Path) -> "KVStore":
        return cls(binding=None, local_path=path)

    @classmethod
    def in_memory(cls) -> "KVStore":
        """Used by FakeKVSeenStore tests."""
        store = cls(binding=None, local_path=None)
        store._mem = {}
        return store

    # ------------------------------------------------------------------
    # Low-level primitives
    # ------------------------------------------------------------------
    def _load_local(self) -> None:
        assert self._local is not None
        self._local.parent.mkdir(parents=True, exist_ok=True)
        if self._local.exists():
            self._mem = json.loads(self._local.read_text(encoding="utf-8"))
        else:
            self._mem = {}

    async def _flush_local(self) -> None:
        if self._local is None:
            return
        async with self._lock:
            p = Path(self._local)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self._mem or {}), encoding="utf-8")

    async def _get(self, key: str) -> str | None:
        if self._mem is not None:
            async with self._lock:
                # TTL in local mode: drop expired entries on read
                entry = self._mem.get(key)
                if isinstance(entry, dict):
                    exp = entry.get("expires_at")
                    if exp is None:
                        return entry.get("value")
                    if datetime.now().timestamp() >= float(exp):
                        self._mem.pop(key, None)
                        return None
                    return entry.get("value")
                return entry
        # Workers KV
        try:
            return await self._binding.get(key)
        except Exception:
            return None

    async def _put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        if self._mem is not None:
            async with self._lock:
                if ttl_seconds is None:
                    self._mem[key] = value
                else:
                    exp = datetime.now().timestamp() + ttl_seconds
                    self._mem[key] = {"value": value, "expires_at": exp}
            await self._flush_local()
            return
        try:
            kwargs: dict[str, Any] = {}
            if ttl_seconds is not None:
                # Cloudflare Workers KV expirationTtl
                kwargs["expirationTtl"] = int(ttl_seconds)
            await self._binding.put(key, value, kwargs)
        except TypeError:
            await self._binding.put(key, value)

    # ------------------------------------------------------------------
    # SeenStore protocol
    # ------------------------------------------------------------------
    @staticmethod
    def _seen_key_id(source_id: str, item_id: str) -> str:
        return f"{KEY_SEEN_PREFIX}:{source_id}:{item_id}"

    async def has_seen(self, item_id: str, source_id: str | None = None) -> bool:
        src = source_id or "unknown"
        return (await self._get(self._seen_key_id(src, item_id))) is not None

    async def mark_seen(self, items: list[NewsItem], ttl_days: int = 365) -> None:
        ttl = max(60, ttl_days * 24 * 60 * 60)
        for it in items:
            await self._put(self._seen_key_id(it.source_id, it.id), "1", ttl)

    async def read_last_run_date(self) -> date | None:
        raw = await self._get(KEY_STATE_LAST_RUN)
        if raw is None:
            return None
        try:
            obj = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return None
        iso = obj.get("last_run_at") if isinstance(obj, Mapping) else None
        if not isinstance(iso, str):
            return None
        # Try ISO first
        d = parse_italian_date(iso)
        if d is not None:
            return d
        try:
            return datetime.fromisoformat(iso.replace("Z", "+00:00")).date()
        except Exception:
            return None

    async def set_last_run(self, iso_ts: str, new_items: int, errors: list[str]) -> None:
        payload = {
            "last_run_at": iso_ts,
            "new_items": new_items,
            "errors": errors,
        }
        await self._put(KEY_STATE_LAST_RUN, json.dumps(payload), None)

    async def get_last_run(self) -> dict[str, object]:
        raw = await self._get(KEY_STATE_LAST_RUN)
        if raw is None:
            return {"initialized": await self.has_been_initialized(), "last_run_at": None,
                    "new_items": 0, "errors": []}
        try:
            obj = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            obj = {"last_run_at": raw}
        obj.setdefault("initialized", await self.has_been_initialized())
        return obj

    async def has_been_initialized(self) -> bool:
        return (await self._get(KEY_STATE_INIT)) is not None

    async def mark_initialized(self) -> None:
        await self._put(KEY_STATE_INIT, "1", None)
