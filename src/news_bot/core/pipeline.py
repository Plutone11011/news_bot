from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING, Callable

from news_bot.core.source import Post, Source, SourceContext, local_now

if TYPE_CHECKING:
    from news_bot.bot.telegram import TelegramClient
    from news_bot.config import Config
    from news_bot.stores.kv_store import KVStore
    from news_bot.toolkits.http_client import HttpClient

log = logging.getLogger(__name__)


@dataclass
class RunSummary:
    posts_sent: int = 0
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def state_key(source_id: str) -> str:
    return f"src:{source_id}:state"


def last_sent_key(source_id: str) -> str:
    return f"src:{source_id}:last_sent_date"


async def send_posts(
    cfg: "Config",
    source_id: str,
    posts: list[Post],
    store: "KVStore",
    telegram: "TelegramClient",
) -> tuple[int, str | None]:
    """Send posts in order, skipping dedup keys already delivered. Stops at the
    first failure and returns ``(sent, error description or None)``."""
    sent = 0
    for post in posts:
        if post.dedup_key and await store.has_seen(source_id, post.dedup_key):
            continue
        resp = await telegram.send_message(cfg.telegram_chat_id, post.html)
        if not resp.ok:
            return sent, resp.description or "unknown error"
        sent += 1
        if post.dedup_key:
            await store.mark_seen(source_id, [post.dedup_key])
    return sent, None


async def run_sources(
    cfg: "Config",
    sources: list[Source],
    store: "KVStore",
    telegram: "TelegramClient",
    http: "HttpClient",
    *,
    force: bool = False,
    dry_run: bool = False,
    printer: Callable[[str], None] = print,
    now: datetime | None = None,
) -> RunSummary:
    """For each source: run → send posts → commit state.

    * Errors are isolated per source.
    * State is committed only if *every* post was delivered.
    * Sources with ``min_interval_days`` are skipped until that many days have
      passed since their last successful delivery (unless ``force``). A failed
      delivery doesn't count, so the next cron tick retries.
    * Sources are skipped before their ``start_hour`` (unless ``force``).
    * ``dry_run`` prints posts and touches neither Telegram nor the store.
    """
    summary = RunSummary()
    ctx = SourceContext(cfg=cfg, http=http, store=store, now=now or local_now(cfg.timezone))
    today = ctx.today.isoformat()

    for source in sources:
        sid = source.source_id
        try:
            if ctx.now.hour < source.start_hour and not force and not dry_run:
                summary.skipped.append(f"{sid}: starts at {source.start_hour:02d}:00 local time")
                continue

            if source.min_interval_days > 0 and not force and not dry_run:
                last = await store.get(last_sent_key(sid))
                if last:
                    elapsed = (ctx.today - date.fromisoformat(last)).days
                    if elapsed < source.min_interval_days:
                        summary.skipped.append(
                            f"{sid}: last delivered {last}, next in "
                            f"{source.min_interval_days - elapsed} day(s)"
                        )
                        continue

            prev = await store.get_json(state_key(sid))
            result = await source.run(ctx, prev if isinstance(prev, dict) else None)

            if dry_run:
                for i, post in enumerate(result.posts, start=1):
                    printer(f"----- {sid} post {i}/{len(result.posts)} -----\n{post.html}\n")
                continue

            sent, error = await send_posts(cfg, sid, result.posts, store, telegram)
            summary.posts_sent += sent
            if error:
                summary.errors.append(f"{sid}: telegram error: {error}")
            else:
                if result.new_state is not None:
                    await store.put_json(state_key(sid), result.new_state)
                if source.min_interval_days > 0:
                    await store.put(last_sent_key(sid), today)
        except Exception as exc:  # noqa: BLE001
            log.exception("source %s failed", sid)
            summary.errors.append(f"{sid}: {exc!r}")

    if not dry_run:
        await store.set_last_run(now_iso(), summary.posts_sent, summary.errors)
    return summary
