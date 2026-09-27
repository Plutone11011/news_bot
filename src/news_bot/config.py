from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, get_type_hints

FirstRunBehavior = Literal["seed_all", "send_digest"]


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    telegram_chat_id: int
    run_secret: str
    first_run_behavior: FirstRunBehavior
    fetch_since_days: int
    max_images_per_item: int
    kv_binding: str
    browser_binding: str
    kv_local_path: str | None = None
    environment: str = "production"

    @property
    def telegram_api_base(self) -> str:
        return f"https://api.telegram.org/bot{self.telegram_bot_token}"


def _env_get(env: object, key: str, default: str | None = None) -> str | None:
    """Accepts either a ``dict`` (os.environ / .dev.vars loader) or a Workers
    JS ``env`` binding (attribute access)."""
    if isinstance(env, dict):
        return env.get(key, default)
    val = getattr(env, key, None)
    if val is None and default is not None:
        return default
    return str(val) if val is not None else default


def _required(env: object, key: str) -> str:
    v = _env_get(env, key)
    if v is None or v == "":
        raise RuntimeError(f"Missing required env var / secret: {key}")
    return v


def _as_int(env: object, key: str, default: int) -> int:
    v = _env_get(env, key, None)
    if v is None or v == "":
        return default
    return int(v)


def load_config(env: object | None = None) -> Config:
    """Create a :class:`Config` from an env container.

    ``env`` may be:
    * ``None`` → reads from ``os.environ`` (local dev / CLI)
    * a ``dict`` (e.g. parsed .dev.vars)
    * the Cloudflare Workers ``env`` object (attribute-access JS proxy)
    """
    if env is None:
        env = os.environ

    behavior_str = _env_get(env, "FIRST_RUN_BEHAVIOR", "seed_all") or "seed_all"
    hints = get_type_hints(Config)
    allowed_values = hints["first_run_behavior"].__args__
    if behavior_str not in allowed_values:
        raise RuntimeError(
            f"FIRST_RUN_BEHAVIOR={behavior_str!r} not in {allowed_values}"
        )

    return Config(
        telegram_bot_token=_required(env, "TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=int(_required(env, "TELEGRAM_CHAT_ID")),
        run_secret=_required(env, "RUN_SECRET"),
        first_run_behavior=behavior_str,  # type: ignore[arg-type]
        fetch_since_days=_as_int(env, "FETCH_SINCE_DAYS", 1),
        max_images_per_item=_as_int(env, "MAX_IMAGES_PER_ITEM", 3),
        kv_binding=_env_get(env, "KV_BINDING", "NEWS_BOT_KV") or "NEWS_BOT_KV",
        browser_binding=_env_get(env, "BROWSER_BINDING", "BROWSER") or "BROWSER",
        kv_local_path=_env_get(env, "KV_LOCAL_PATH", None),
        environment=_env_get(env, "ENVIRONMENT", "production") or "production",
    )
