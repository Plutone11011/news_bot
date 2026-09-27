from __future__ import annotations

import argparse
import asyncio
import json as _json
import sys
from datetime import timedelta
from pathlib import Path

from news_bot.bot.telegram import TelegramClient
from news_bot.config import Config, load_config
from news_bot.runner.pipeline import now_iso, run_check
from news_bot.sources.ministero_salute import MinisteroSaluteSource
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.browser.playwright_client import PlaywrightBrowserClient
from news_bot.toolkits.http_client import HttpClient
from news_bot.utils.dates import today_rome


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="news-bot",
        description="Personal Telegram Ministero Salute alerts bot (Cloudflare Workers + Browser Run).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("send-test", help="Send a single test message to configured Telegram chat.")

    p_check = sub.add_parser("check", help="Run a full check locally and send any new alerts.")
    p_check.add_argument("--since-days", type=int, default=None,
                         help="Override config FETCH_SINCE_DAYS for this run.")
    p_check.add_argument("--dry-run", action="store_true",
                         help="Parse and print to stdout, no Telegram sends, no KV writes.")

    p_init = sub.add_parser("init-store", help="Fetch everything available, mark as seen (no sends).")
    p_init.add_argument("--yes", action="store_true", help="Skip confirmation prompt.")

    p_list = sub.add_parser("list-today", help="List last N days items to stdout (no Telegram).")
    p_list.add_argument("--days", type=int, default=7)

    return p


async def _cmd_send_test(cfg: Config) -> int:
    bot = TelegramClient(cfg)
    try:
        resp = await bot.send_message(
            cfg.telegram_chat_id,
            (
                "🧪 *news-bot send-test*\n"
                f"🕒 {now_iso()}\n"
                f"🛠️ Environment: {cfg.environment}\n"
                "Bot tokens & chat ID configured correctly."
            ),
            parse_mode="HTML",
        )
    finally:
        await bot.close()
    if resp.ok:
        print("✅ Test message sent.")
        return 0
    print(f"❌ Test message failed: {resp.description}", file=sys.stderr)
    return 1


async def _cmd_check(cfg: Config, *, since_days: int | None, dry_run: bool) -> int:
    if since_days is not None:
        cfg = _patch_cfg(cfg, fetch_since_days=since_days)

    browser = await PlaywrightBrowserClient.from_local(headless=True)
    http = await HttpClient.from_local_env()
    try:
        store_path = cfg.kv_local_path or (
            Path.cwd() / "data" / "kv.json" if not dry_run else None
        )
        if dry_run:
            store = KVStore.in_memory()
        else:
            store = KVStore.from_local_path(str(store_path))

        telegram = TelegramClient(cfg)

        sources = [
            MinisteroSaluteSource(cfg, browser),
        ]
        source_downloaders = {
            MinisteroSaluteSource.source_id: browser.download_bytes,
        }

        if dry_run:
            from news_bot.runner.pipeline import calc_since

            since = calc_since(cfg, None)
            print(f"[dry-run] fetching items since: {since}")
            for src in sources:
                items = await src.fetch_latest(since)
                print(f"\n=== {src.source_id} — {len(items)} items ===")
                for it in items:
                    print(
                        f"  · [{it.published_date}] ({it.category}) "
                        f"{it.title[:100] or it.product[:100]}"
                        f"{' — ' + (it.brand or '') if it.brand else ''}"
                    )
                    for att in it.attachments[:3]:
                        print(f"      📎 {att.mime.split('/')[-1]}: {att.name[:60]} → {att.url[:90]}")
                    if len(it.attachments) > 3:
                        print(f"      … (+{len(it.attachments) - 3} more)")
            return 0

        try:
            summary = await run_check(cfg, sources, source_downloaders, store, telegram)
        finally:
            await telegram.close()

        print(
            f"✅ check complete: {summary.new_items} new, "
            f"{len(summary.errors)} errors"
        )
        if summary.errors:
            for e in summary.errors:
                print("  ·", e, file=sys.stderr)
        return 0 if not summary.errors else 2
    finally:
        try:
            await browser.close()
        finally:
            await http.close()


async def _cmd_init_store(cfg: Config, *, yes: bool) -> int:
    if not yes:
        ans = input(
            "This will fetch ALL currently-published items and mark them as SEEN "
            "(no Telegram sends). Continue? [y/N]: "
        ).strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted.")
            return 3

    browser = await PlaywrightBrowserClient.from_local(headless=True)
    try:
        store_path = cfg.kv_local_path or (Path.cwd() / "data" / "kv.json")
        store = KVStore.from_local_path(str(store_path))
        telegram = TelegramClient(cfg)

        sources = [MinisteroSaluteSource(cfg, browser)]
        source_downloaders = {
            MinisteroSaluteSource.source_id: browser.download_bytes,
        }
        seed_cfg = _patch_cfg(cfg, first_run_behavior="seed_all")
        try:
            summary = await run_check(seed_cfg, sources, source_downloaders, store, telegram)
        finally:
            await telegram.close()

        print(
            f"✅ init-store complete: {summary.new_items} new "
            f"(should be 0 due to seed_all), {len(summary.errors)} errors"
        )
        return 0 if not summary.errors else 2
    finally:
        await browser.close()


async def _cmd_list_today(cfg: Config, days: int) -> int:
    cfg = _patch_cfg(cfg, fetch_since_days=days)
    browser = await PlaywrightBrowserClient.from_local(headless=True)
    try:
        sources = [MinisteroSaluteSource(cfg, browser)]
        for src in sources:
            since = today_rome() - timedelta(days=max(0, days - 1))
            items = await src.fetch_latest(since)
            print(f"\n=== {src.source_id} — {len(items)} items (since {since}) ===")
            for it in items:
                d = it.published_date.isoformat() if it.published_date else "?"
                print(f"  · [{d}] ({it.category}) {it.title or it.product}")
                print(f"      🔗 {it.detail_url}")
                if it.attachments:
                    print(f"      📎 {len(it.attachments)} attachments")
    finally:
        await browser.close()
    return 0


def _patch_cfg(cfg: Config, **overrides: object) -> Config:
    from dataclasses import replace
    return replace(cfg, **overrides)


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    cfg = load_config()

    if args.cmd == "send-test":
        return asyncio.run(_cmd_send_test(cfg))
    if args.cmd == "check":
        return asyncio.run(_cmd_check(cfg, since_days=args.since_days, dry_run=args.dry_run))
    if args.cmd == "init-store":
        return asyncio.run(_cmd_init_store(cfg, yes=args.yes))
    if args.cmd == "list-today":
        return asyncio.run(_cmd_list_today(cfg, days=args.days))

    print(f"Unknown command: {args.cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
