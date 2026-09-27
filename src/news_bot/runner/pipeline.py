from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING

from news_bot.bot.formatter import format_caption, format_full_html
from news_bot.bot.telegram import TelegramClient
from news_bot.config import Config
from news_bot.stores.base import SeenStore
from news_bot.sources.base import NewsSource
from news_bot.utils.temp_attach import DownloadFn, temp_attachment, temp_attachments

if TYPE_CHECKING:
    from news_bot.sources.base import NewsItem


@dataclass
class RunSummary:
    new_items: int = 0
    errors: list[str] = field(default_factory=list)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def calc_since(cfg: Config, last_run_date: date | None) -> date | None:
    window = max(1, int(cfg.fetch_since_days))
    from news_bot.utils.dates import today_rome

    today = today_rome()
    floor = today.replace(day=max(1, today.day - window)) if False else today
    # simpler: since = max(last_run_date - 1 day OR window days back)
    from datetime import timedelta

    min_by_window = today - timedelta(days=window)
    if last_run_date is None:
        return min_by_window
    # Overlap prevents misses across Cron boundaries
    return min(last_run_date - timedelta(days=1), min_by_window)


async def run_check(
    cfg: Config,
    sources: list[NewsSource],
    source_downloaders: dict[str, DownloadFn],
    store: SeenStore,
    telegram: TelegramClient,
) -> RunSummary:
    """Fetch → dedupe → send → mark_seen.

    Fully generic over *any* source (browser/API/RSS/LLM); pipeline imports no browser deps."""
    summary = RunSummary()

    for source in sources:
        try:
            since = calc_since(cfg, await store.read_last_run_date())
            raw = await source.fetch_latest(since)
            new_items: list[NewsItem] = [
                it for it in raw if not await store.has_seen(it.id, it.source_id)
            ]

            # FIRST-RUN GUARD
            if cfg.first_run_behavior == "seed_all" and not await store.has_been_initialized():
                await store.mark_seen(raw)
                await telegram.send_message(
                    cfg.telegram_chat_id,
                    (
                        "✅ Bot inizializzato. Store popolato con "
                        f"{len(raw)} avvisi esistenti.\n"
                        "I prossimi NUOVI avvisi saranno recapitati in questa chat."
                    ),
                )
                await store.mark_initialized()
                continue

            download = source_downloaders.get(source.source_id)
            if download is None:
                async def _nop(url: str) -> bytes:
                    raise RuntimeError(f"source {source.source_id} has no downloader")
                download = _nop

            per_source_new = 0
            for it in new_items:
                try:
                    images = [
                        a
                        for a in it.attachments
                        if a.mime.startswith("image/")
                    ][: cfg.max_images_per_item]
                    pdfs = [a for a in it.attachments if a.mime == "application/pdf"]

                    if images:
                        async with temp_attachments(download, images) as temps:
                            named = [
                                (
                                    fh,
                                    img.name or f"{source.source_id}-{it.id[:8]}-{i}.jpg",
                                )
                                for i, (fh, img) in enumerate(zip(temps, images))
                            ]
                            await telegram.send_media_group(
                                cfg.telegram_chat_id,
                                named,
                                caption=format_caption(it),
                            )
                        # TEMP FILES DELETED HERE on context exit (per user spec)

                    await telegram.send_message(
                        cfg.telegram_chat_id, format_full_html(it)
                    )

                    for pdf in pdfs:
                        async with temp_attachment(download, pdf) as tmp:
                            await telegram.send_document(
                                cfg.telegram_chat_id,
                                tmp,  # type: ignore[arg-type]
                                filename=pdf.name or "allegato.pdf",
                            )
                        # PDF DELETED HERE
                    per_source_new += 1
                except Exception as exc:  # noqa: BLE001
                    summary.errors.append(f"item {it.id}: {exc!r}")

            summary.new_items += per_source_new
            await store.mark_seen(new_items)

        except Exception as exc:  # noqa: BLE001
            summary.errors.append(f"source {source.source_id}: {exc!r}")

    await store.set_last_run(now_iso(), summary.new_items, summary.errors)
    return summary
