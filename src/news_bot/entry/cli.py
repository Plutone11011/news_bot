from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from news_bot.bot.telegram import TelegramClient
from news_bot.config import Config, load_config
from news_bot.core.pipeline import now_iso, run_sources
from news_bot.sources.registry import build_sources
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.http_client import HttpClient


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="news-bot", description="Personal AI-news Telegram bot.")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug logging.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("send-test", help="Send a test message to the configured Telegram chat.")

    p_run = sub.add_parser("run", help="Run enabled sources and deliver to Telegram.")
    p_run.add_argument("--dry-run", action="store_true",
                       help="Print posts to stdout; no Telegram sends, no store writes.")
    p_run.add_argument("--force", action="store_true",
                       help="Ignore the once-per-day guard.")
    p_run.add_argument("--source", default=None, help="Run only this source id.")

    p_probe = sub.add_parser("aa-probe", help="Call every Artificial Analysis endpoint once "
                                              "and dump raw JSON to data/aa_raw/.")
    p_probe.add_argument("--pro", action="store_true", help="Also try Pro-only endpoints.")
    return p


def load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal ``.env`` loader (KEY=VALUE lines). Real env vars take precedence."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        os.environ.setdefault(key, val.strip().strip('"').strip("'"))


def _local_store(cfg: Config) -> KVStore:
    return KVStore.from_local_path(cfg.kv_local_path or Path.cwd() / "data" / "kv.json")


async def _cmd_send_test(cfg: Config) -> int:
    http = await HttpClient.from_local_env()
    try:
        resp = await TelegramClient(cfg, http).send_message(
            cfg.telegram_chat_id,
            f"🧪 <b>news-bot send-test</b>\n🕒 {now_iso()}\n🛠️ Environment: {cfg.environment}",
        )
    finally:
        await http.close()
    if resp.ok:
        print("Test message sent.")
        return 0
    print(f"Test message failed: {resp.description}", file=sys.stderr)
    return 1


async def _cmd_run(cfg: Config, *, dry_run: bool, force: bool, source: str | None) -> int:
    http = await HttpClient.from_local_env()
    try:
        store = KVStore.in_memory() if dry_run else _local_store(cfg)
        summary = await run_sources(
            cfg, build_sources(cfg, only=source), store, TelegramClient(cfg, http), http,
            force=force, dry_run=dry_run,
        )
    finally:
        await http.close()
    print(f"run complete: {summary.posts_sent} posts sent, {len(summary.errors)} errors")
    for s in summary.skipped:
        print("  skipped:", s)
    for e in summary.errors:
        print("  error:", e, file=sys.stderr)
    return 0 if not summary.errors else 2


async def _cmd_aa_probe(cfg: Config, *, pro: bool) -> int:
    from news_bot.sources.artificial_analysis.client import AAClient
    from news_bot.sources.artificial_analysis.probe import probe

    if not cfg.aa_api_key:
        print("ARTIFICIAL_ANALYSIS_KEY is not set", file=sys.stderr)
        return 1
    http = await HttpClient.from_local_env()
    try:
        for line in await probe(AAClient(http, cfg.aa_api_key), Path("data/aa_raw"), pro):
            print(line)
    finally:
        await http.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # emoji-safe on Windows consoles
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    args = _build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    load_dotenv()
    cfg = load_config()

    if args.cmd == "send-test":
        return asyncio.run(_cmd_send_test(cfg))
    if args.cmd == "run":
        return asyncio.run(_cmd_run(cfg, dry_run=args.dry_run, force=args.force,
                                    source=args.source))
    if args.cmd == "aa-probe":
        return asyncio.run(_cmd_aa_probe(cfg, pro=args.pro))
    print(f"Unknown command: {args.cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
