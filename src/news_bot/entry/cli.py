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

    sub.add_parser("gmail-auth", help="One-time Google consent; prints GMAIL_REFRESH_TOKEN.")

    p_nl = sub.add_parser("newsletter", help="Summarize one newsletter email now "
                                             "(all phases at once, no time gate).")
    p_nl.add_argument("--source", choices=("newsletter_dds", "newsletter_tldr"),
                      default="newsletter_dds", help="Which newsletter (default: newsletter_dds).")
    which = p_nl.add_mutually_exclusive_group(required=True)
    which.add_argument("--id", help="Gmail message id (from the mail URL or --list).")
    which.add_argument("--latest", action="store_true", help="Newest email from the sender.")
    which.add_argument("--file", type=Path, help="Local .html dump (see --dump); no Gmail needed.")
    which.add_argument("--list", action="store_true",
                       help="List recent email ids from the sender and exit.")
    p_nl.add_argument("--dump", action="store_true",
                      help="Save the raw HTML to data/newsletter_raw/ (TLDR: data/tldr_raw/) and exit.")
    p_nl.add_argument("--no-llm", action="store_true",
                      help="Only print the split sections (free, offline with --file).")
    p_nl.add_argument("--dry-run", action="store_true",
                      help="Print the Telegram posts; no sends, no store writes.")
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


async def _cmd_gmail_auth(cfg: Config) -> int:
    import webbrowser
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse

    from news_bot.toolkits.gmail import auth_url, exchange_code

    if not (cfg.gmail_client_id and cfg.gmail_client_secret):
        print("Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET in .env first "
              "(Google Cloud → OAuth client of type 'Desktop app').", file=sys.stderr)
        return 1

    got: dict[str, str] = {}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            qs = parse_qs(urlparse(self.path).query)
            got.update({k: v[0] for k, v in qs.items()})
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("news-bot: done, you can close this tab.".encode())

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    url = auth_url(cfg.gmail_client_id, redirect)
    print(f"Opening the Google consent page (or open it yourself):\n{url}\n")
    webbrowser.open(url)
    while "code" not in got and "error" not in got:
        await asyncio.to_thread(server.handle_request)
    server.server_close()
    if "error" in got:
        print(f"Consent failed: {got['error']}", file=sys.stderr)
        return 1

    http = await HttpClient.from_local_env()
    try:
        tokens = await exchange_code(http, cfg.gmail_client_id, cfg.gmail_client_secret,
                                     got["code"], redirect)
    finally:
        await http.close()
    if "refresh_token" not in tokens:
        print("Google returned no refresh token; revoke the app at "
              "https://myaccount.google.com/permissions and retry.", file=sys.stderr)
        return 1
    print("Add this to .env and run `wrangler secret put GMAIL_REFRESH_TOKEN`:\n")
    print(f"GMAIL_REFRESH_TOKEN={tokens['refresh_token']}")
    return 0


async def _cmd_newsletter(cfg: Config, args: argparse.Namespace) -> int:
    from news_bot.core.pipeline import send_posts
    from news_bot.core.source import SourceContext, local_now
    from news_bot.sources.newsletter import MAX_SECTION_ATTEMPTS, NEWSLETTERS, new_job

    src = NEWSLETTERS[args.source].from_config(cfg)
    # Reasoning models on the free router can take a while per section.
    http = await HttpClient.from_local_env(timeout_s=300)
    try:
        if args.list:
            gmail = src.gmail(http)
            for msg_id in await gmail.list_ids(f"from:{src.sender}", max_results=10):
                msg = await gmail.get_message(msg_id)
                print(f"{msg_id}  {msg.date}  {msg.from_name}  {msg.subject}")
            return 0

        if args.file:
            job = new_job(args.file.stem, deliver_now=True,
                          html=args.file.read_text(encoding="utf-8"), subject=args.file.name)
        else:
            msg_id = args.id
            if args.latest:
                ids = await src.gmail(http).list_ids(f"from:{src.sender}", max_results=1)
                if not ids:
                    print(f"No email from {src.sender}", file=sys.stderr)
                    return 1
                msg_id = ids[0]
            job = new_job(msg_id, deliver_now=True)

        offline = args.dry_run or args.no_llm or args.dump
        store = KVStore.in_memory() if offline else _local_store(cfg)
        ctx = SourceContext(cfg=cfg, http=http, store=store, now=local_now(cfg.timezone))

        if job["phase"] == "fetch":
            await src.advance(ctx, job)
            print(f"{job['id']}  {job['date']}  {job['subject']}")
        if args.dump:
            folder = "tldr_raw" if src.source_id == "newsletter_tldr" else "newsletter_raw"
            out = Path("data") / folder / f"{job['id']}.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(job["html"], encoding="utf-8")
            print(f"saved {out}")
            return 0

        await src.advance(ctx, job)  # split
        for s in job["skipped"]:
            print(f"  dropped: {s['kicker']} | {s['title']}  ({s['reason']})")
        if args.no_llm:
            for i, s in enumerate(job["sections"]):
                print(f"\n===== [{i}] {s['kicker']} | {s['title']}  ({len(s['text'])} chars)")
                print(s["text"][:600] + ("\n…" if len(s["text"]) > 600 else ""))
            return 0

        for _ in range(MAX_SECTION_ATTEMPTS):
            if job["phase"] == "ready":
                break
            await src.advance(ctx, job)
        posts = src.posts_for(job)
        if args.dry_run:
            for i, post in enumerate(posts, start=1):
                print(f"\n----- post {i}/{len(posts)} -----\n{post.html}")
            return 0

        sent, error = await send_posts(cfg, src.source_id, posts, store,
                                       TelegramClient(cfg, http))
    finally:
        await http.close()
    print(f"newsletter: {sent} of {len(posts)} posts sent"
          + (" (rest already delivered earlier)" if not error and sent < len(posts) else ""))
    if error:
        print(f"  telegram error: {error}", file=sys.stderr)
        return 2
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
    if args.cmd == "gmail-auth":
        return asyncio.run(_cmd_gmail_auth(cfg))
    if args.cmd == "newsletter":
        return asyncio.run(_cmd_newsletter(cfg, args))
    print(f"Unknown command: {args.cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
