import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from news_bot.bot.telegram import TelegramClient
from news_bot.config import Config, load_config
from news_bot.core.pipeline import run_sources, state_key
from news_bot.sources.newsletter import TldrSource
from news_bot.sources.newsletter.tldr_split import tldr_sections
from news_bot.sources.registry import build_sources
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.http_client import HttpResponse

from conftest import FakeHttp

ROME = timezone(timedelta(hours=1))


def _story(title, body):
    return (f'<table role="presentation" eo-block="text"><tr><td><a href="x"><strong>{title}</strong></a>'
            f"<br><br><span>{body}</span></td></tr></table>")


def _head(emoji, title):
    return f"<div>{emoji}</div><div><h1><strong>{title}</strong></h1></div>"


def _issue(name):
    return (
        f"<p>Sign Up</p><h1>{name} 2026-12-30</h1>"
        + _story("Buy our thing (Sponsor)", "Top advert.")
        + _head("🚀", "Headlines &amp; Launches")
        + _story("Model X (1 minute read)", "Model X is out.")
        + _story("Great database (Sponsor)", "Middle advert.")
        + _story("Chip Y (2 minute read)", "Chip Y is fast.")
        + _head("🎁", "Miscellaneous")
        + _story("TLDR is hiring curators! (TLDR Curator, 2-5 hrs/week)", "Hiring advert.")
        + _head("⚡", "Quick Links")
        + _story("Tool Z (GitHub Repo)", "Tool Z draws things.")
        + "<p>Want to advertise in TLDR? 📰</p><div>Advertise with us.</div>"
        "<p>Want to work at TLDR? 💼</p><div>Apply here.</div><p>Manage your subscriptions</p>")


def test_split_keeps_sections_and_drops_adverts_and_footer():
    kept, skipped = tldr_sections(_issue("TLDR AI"))
    assert [(s.kicker, s.title, s.text) for s in kept] == [
        ("", "Headlines & Launches", "### Model X (1 minute read)\nModel X is out.\n\n"
                                     "### Chip Y (2 minute read)\nChip Y is fast."),
        ("", "Quick Links", "### Tool Z (GitHub Repo)\nTool Z draws things."),
    ]
    assert [r for _, r in skipped] == ["advert", "advert", "empty"]


def test_split_unknown_layout_falls_back_to_one_section():
    kept, _ = tldr_sections("<p>Some news</p><p>Want to work at TLDR? 💼</p><p>Apply</p>")
    assert [s.text for s in kept] == ["Some news"]


@pytest.mark.parametrize("path", sorted(Path("data/tldr_raw").glob("*.html")), ids=lambda p: p.stem)
def test_real_dumps_split_sanely(path):
    """Local-only (dumps are gitignored)."""
    kept, _ = tldr_sections(path.read_text(encoding="utf-8"))
    assert 4 <= len(kept) <= 6
    text = "\n".join(f"{s.title}\n{s.text}" for s in kept).lower()
    for gone in ("(sponsor)", "want to advertise", "want to work at", "tldr is hiring"):
        assert gone not in text


class TldrHttp(FakeHttp):
    """Gmail holding messages ``{id: (from, received)}``; honours after:/before:."""

    def __init__(self, mails):
        super().__init__()
        self.mails = mails
        self.list_calls = 0
        self.llm_reply = "- **Story**: something happened"

    async def arequest(self, method, url, *, params=None, headers=None, body=None):
        def ok(obj):
            return HttpResponse(status=200, body=json.dumps(obj).encode())

        if url.startswith("https://oauth2.googleapis.com/token"):
            return ok({"access_token": "tok"})
        if url.startswith("https://gmail.googleapis.com/"):
            path = url.split("/users/me/", 1)[1]
            if path == "messages":
                self.list_calls += 1
                q = dict(t.split(":", 1) for t in params["q"].split())
                assert q["from"] == "dan@tldrnewsletter.com"
                hits = [(at, i) for i, (_, at) in self.mails.items()
                        if int(q["after"]) <= at.timestamp() < int(q["before"])]
                return ok({"messages": [{"id": i} for _, i in sorted(hits, reverse=True)]})
            msg_id = path.removeprefix("messages/")
            name, at = self.mails[msg_id]
            return ok({"internalDate": str(int(at.timestamp() * 1000)), "payload": {
                "mimeType": "text/html",
                "headers": [{"name": "From", "value": f"{name} <dan@tldrnewsletter.com>"}],
                "body": {"data": base64.urlsafe_b64encode(_issue(name).encode()).decode()}}})
        if url.startswith("https://openrouter.ai/"):
            return ok({"choices": [{"message": {"content": self.llm_reply}}]})
        return await super().arequest(method, url, params=params, headers=headers, body=body)


def _at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=ROME)


@pytest.fixture
def ncfg():
    return Config(telegram_bot_token="TOKEN", telegram_chat_id=42, run_secret="s",
                  gmail_client_id="id", gmail_client_secret="sec", gmail_refresh_token="rt",
                  openrouter_api_key="or-key")


@pytest.fixture
def mails():
    return {"old": ("TLDR", _at(29, 12)), "a": ("TLDR", _at(30, 12)), "b": ("TLDR AI", _at(30, 15)),
            "today": ("TLDR", _at(31, 0, 30))}


async def _tick(cfg, store, http, when):
    return await run_sources(cfg, [TldrSource.from_config(cfg)], store,
                             TelegramClient(cfg, http), http, now=when)


async def test_nightly_run_sends_both_issues_of_the_day_before(ncfg, mails):
    http, store = TldrHttp(mails), KVStore.in_memory()
    s = await _tick(ncfg, store, http, _at(31, 1, 50))
    assert s.skipped and not http.calls and http.list_calls == 0  # before 2:00

    for minute in (0, 10):
        assert (await _tick(ncfg, store, http, _at(31, 2, minute))).posts_sent == 0
    # Only one email is split per tick (CPU budget), so the second one is a tick behind.
    for minute in (20, 30):
        s = await _tick(ncfg, store, http, _at(31, 2, minute))
        assert s.posts_sent == 2 and not s.errors
    texts = [m["text"] for m in http.telegram]
    assert [t.split("\n")[0] for t in texts] == [
        "<b>Headlines &amp; Launches</b>", "<b>Quick Links</b>"] * 2
    assert ["TLDR AI</a>" in t for t in texts] == [False, False, True, True]
    assert all(t.endswith("· 2026-12-30") for t in texts)
    assert await store.get_json(state_key("newsletter_tldr")) == {
        "active": [], "done": ["a", "b"], "day": "2026-12-30"}

    assert (await _tick(ncfg, store, http, _at(31, 2, 40))).posts_sent == 0
    assert http.list_calls == 1  # the day is listed only once


async def test_skip_reply_is_reported_not_dropped(ncfg, mails):
    http, store = TldrHttp(mails), KVStore.in_memory()
    http.llm_reply = "SKIP"
    for minute in range(0, 60, 10):
        await _tick(ncfg, store, http, _at(31, 2, minute))
    assert len(http.telegram) == 4
    assert all("Summary unavailable" in m["text"] for m in http.telegram)


async def test_daytime_sources_sit_out_night_ticks(ncfg):
    cfg = load_config({"ENABLED_SOURCES": "artificial_analysis,newsletter_dds,newsletter_tldr",
                       "ARTIFICIAL_ANALYSIS_KEY": "k", "GMAIL_CLIENT_ID": "i",
                       "GMAIL_CLIENT_SECRET": "s", "GMAIL_REFRESH_TOKEN": "r",
                       "OPENROUTER_API_KEY": "o"})
    assert {s.source_id: s.start_hour for s in build_sources(cfg)} == {
        "artificial_analysis": 6, "newsletter_dds": 6, "newsletter_tldr": 2}
