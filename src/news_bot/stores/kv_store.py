from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any

KEY_SEEN_PREFIX = "seen"
KEY_STATE_LAST_RUN = "state:last_run"
SEEN_TTL_DAYS = 365


class KVStore:
    """Key/value store: Workers KV in production, JSON file or memory locally.

    Usage (Workers):  ``KVStore.from_workers(env, cfg.kv_binding)``
    Usage (CLI):      ``KVStore.from_local_path("./data/kv.json")``
    Usage (tests):    ``KVStore.in_memory()``
    """

    def __init__(self, binding: Any, *, local_path: str | Path | None = None) -> None:
        self._binding = binding
        self._local: Path | None = Path(local_path) if local_path else None
        self._mem: dict[str, Any] | None = None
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
        self._local.parent.mkdir(parents=True, exist_ok=True)
        self._local.write_text(json.dumps(self._mem or {}, indent=1), encoding="utf-8")

    async def get(self, key: str) -> str | None:
        if self._mem is not None:
            async with self._lock:
                entry = self._mem.get(key)
                if isinstance(entry, dict):
                    exp = entry.get("expires_at")
                    if exp is not None and datetime.now().timestamp() >= float(exp):
                        self._mem.pop(key, None)
                        return None
                    return entry.get("value")
                return entry
        val = await self._binding.get(key)
        return None if val is None else str(val)

    async def put(self, key: str, value: str, ttl_seconds: int | None = None) -> None:
        if self._mem is not None:
            async with self._lock:
                if ttl_seconds is None:
                    self._mem[key] = value
                else:
                    exp = datetime.now().timestamp() + ttl_seconds
                    self._mem[key] = {"value": value, "expires_at": exp}
                await self._flush_local()
            return
        if ttl_seconds is None:
            await self._binding.put(key, value)
        else:
            from js import Object  # type: ignore[attr-defined]
            from pyodide.ffi import to_js  # type: ignore[import-not-found]

            opts = to_js({"expirationTtl": max(60, int(ttl_seconds))},
                         dict_converter=Object.fromEntries)
            await self._binding.put(key, value, opts)

    async def get_json(self, key: str) -> Any:
        raw = await self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    async def put_json(self, key: str, obj: Any, ttl_seconds: int | None = None) -> None:
        await self.put(key, json.dumps(obj, ensure_ascii=False), ttl_seconds)

    # ------------------------------------------------------------------
    # Dedup for feed-type sources
    # ------------------------------------------------------------------
    @staticmethod
    def _seen_key(source_id: str, key: str) -> str:
        return f"{KEY_SEEN_PREFIX}:{source_id}:{key}"

    async def has_seen(self, source_id: str, key: str) -> bool:
        return (await self.get(self._seen_key(source_id, key))) is not None

    async def mark_seen(self, source_id: str, keys: list[str], ttl_days: int = SEEN_TTL_DAYS) -> None:
        ttl = max(60, ttl_days * 24 * 60 * 60)
        for k in keys:
            await self.put(self._seen_key(source_id, k), "1", ttl)

    # ------------------------------------------------------------------
    # Run bookkeeping (exposed on /health)
    # ------------------------------------------------------------------
    async def set_last_run(self, iso_ts: str, posts_sent: int, errors: list[str]) -> None:
        await self.put_json(
            KEY_STATE_LAST_RUN,
            {"last_run_at": iso_ts, "posts_sent": posts_sent, "errors": errors},
        )

    async def get_last_run(self) -> dict[str, Any]:
        obj = await self.get_json(KEY_STATE_LAST_RUN)
        if not isinstance(obj, dict):
            return {"last_run_at": None, "posts_sent": 0, "errors": []}
        return obj
