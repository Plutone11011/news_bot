from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    telegram_chat_id: int
    run_secret: str
    enabled_sources: tuple[str, ...] = ("artificial_analysis",)
    aa_api_key: str | None = None
    aa_top_n: int = 5
    aa_every_days: int = 5
    openrouter_api_key: str | None = None
    openrouter_model: str = "openrouter/free"
    gmail_client_id: str | None = None
    gmail_client_secret: str | None = None
    gmail_refresh_token: str | None = None
    dds_sender: str = "avi@dailydoseofds.com"
    dds_send_hour: int = 9  # local hour (cfg.timezone) from which summaries go out
    tldr_sender: str = "dan@tldrnewsletter.com"
    tldr_send_hour: int = 2  # local hour from which yesterday's issues are processed
    kv_binding: str = "NEWS_BOT_KV"
    kv_local_path: str | None = None
    environment: str = "production"
    timezone: str = "Europe/Rome"

    @property
    def telegram_api_base(self) -> str:
        return f"https://api.telegram.org/bot{self.telegram_bot_token}"


def _env_get(env: object, key: str, default: str | None = None) -> str | None:
    """Accepts either a ``dict`` (os.environ / .env loader) or a Workers
    JS ``env`` binding (attribute access)."""
    if isinstance(env, dict):
        return env.get(key, default)
    val = getattr(env, key, None)
    if val is None:
        return default
    return str(val)


def _as_int(env: object, key: str, default: int) -> int:
    v = _env_get(env, key, None)
    if v is None or v == "":
        return default
    return int(v)


def _as_list(env: object, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    v = _env_get(env, key, None)
    if v is None or v.strip() == "":
        return default
    return tuple(s.strip() for s in v.split(",") if s.strip())


def load_config(env: object | None = None) -> Config:
    """Create a :class:`Config` from an env container.

    ``env`` may be:
    * ``None`` → reads from ``os.environ`` (local dev / CLI)
    * a ``dict`` (e.g. parsed .env)
    * the Cloudflare Workers ``env`` object (attribute-access JS proxy)
    """
    if env is None:
        env = dict(os.environ)

    return Config(
        # Validated lazily by TelegramClient, so dry-runs / probes work without them.
        telegram_bot_token=_env_get(env, "TELEGRAM_BOT_TOKEN", "") or "",
        telegram_chat_id=_as_int(env, "TELEGRAM_CHAT_ID", 0),
        run_secret=_env_get(env, "RUN_SECRET", "") or "",
        enabled_sources=_as_list(env, "ENABLED_SOURCES", ("artificial_analysis",)),
        aa_api_key=_env_get(env, "ARTIFICIAL_ANALYSIS_KEY", None) or None,
        aa_top_n=_as_int(env, "AA_TOP_N", 5),
        aa_every_days=_as_int(env, "AA_EVERY_DAYS", 5),
        openrouter_api_key=_env_get(env, "OPENROUTER_API_KEY", None) or None,
        openrouter_model=_env_get(env, "OPENROUTER_MODEL", "openrouter/free") or "openrouter/free",
        gmail_client_id=_env_get(env, "GMAIL_CLIENT_ID", None) or None,
        gmail_client_secret=_env_get(env, "GMAIL_CLIENT_SECRET", None) or None,
        gmail_refresh_token=_env_get(env, "GMAIL_REFRESH_TOKEN", None) or None,
        dds_sender=_env_get(env, "DDS_SENDER", "avi@dailydoseofds.com") or "avi@dailydoseofds.com",
        dds_send_hour=_as_int(env, "DDS_SEND_HOUR", 9),
        tldr_sender=_env_get(env, "TLDR_SENDER", "dan@tldrnewsletter.com") or "dan@tldrnewsletter.com",
        tldr_send_hour=_as_int(env, "TLDR_SEND_HOUR", 2),
        kv_binding=_env_get(env, "KV_BINDING", "NEWS_BOT_KV") or "NEWS_BOT_KV",
        kv_local_path=_env_get(env, "KV_LOCAL_PATH", None),
        environment=_env_get(env, "ENVIRONMENT", "production") or "production",
        timezone=_env_get(env, "TIMEZONE", "Europe/Rome") or "Europe/Rome",
    )
