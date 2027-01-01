"""The contract every news source implements.

A source is anything that turns the outside world (an API, an RSS feed, a
mailbox, a social account) into Telegram-ready :class:`Post` objects. Sources
never talk to Telegram or persist state themselves: they receive the state they
returned last time and hand back the new one. The pipeline persists it only once
all posts were delivered, so a failed send means the next run retries with the
same baseline.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from news_bot.config import Config
    from news_bot.stores.kv_store import KVStore
    from news_bot.toolkits.http_client import HttpClient


@dataclass(frozen=True)
class Post:
    """One Telegram message (``parse_mode=HTML``)."""

    html: str
    dedup_key: str | None = None  # feed-type sources: marked seen once sent


@dataclass
class SourceResult:
    posts: list[Post] = field(default_factory=list)
    new_state: dict[str, Any] | None = None  # None → keep previous state


@dataclass
class SourceContext:
    cfg: "Config"
    http: "HttpClient"
    store: "KVStore"
    now: datetime  # timezone-aware, in cfg.timezone

    @property
    def today(self) -> date:
        return self.now.date()


class Source(ABC):
    """There is no constructor contract: each source takes the dependencies it
    needs (API key, feed URL, …). :mod:`news_bot.sources.registry` wires them."""

    source_id: str
    # Digest-style sources: minimum days between deliveries (1 = once a day,
    # 0 = every run). The cron can tick daily; the pipeline enforces the spacing.
    min_interval_days: int = 0
    # Earliest local hour at which the source runs. The cron also ticks at night for
    # newsletter_tldr, and the other sources must sit those ticks out.
    start_hour: int = 0

    @abstractmethod
    async def run(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> SourceResult:
        raise NotImplementedError

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not isinstance(getattr(cls, "source_id", None), str):
            raise TypeError(f"Source subclass {cls.__name__} must declare a str 'source_id'")


def local_now(tz_name: str) -> datetime:
    """Current time in ``tz_name``. Falls back to CET/CEST approximation if the
    runtime has no tz database (possible on Pyodide)."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(tz_name))
    except Exception:  # noqa: BLE001
        utc = datetime.now(timezone.utc)
        # EU DST: last Sunday of March 01:00 UTC → last Sunday of October 01:00 UTC
        def _last_sunday(year: int, month: int) -> datetime:
            d = datetime(year, month + 1, 1, 1, tzinfo=timezone.utc) - timedelta(days=1)
            return d - timedelta(days=(d.weekday() + 1) % 7)

        start, end = _last_sunday(utc.year, 3), _last_sunday(utc.year, 10)
        offset = 2 if start <= utc < end else 1
        return utc.astimezone(timezone(timedelta(hours=offset)))
