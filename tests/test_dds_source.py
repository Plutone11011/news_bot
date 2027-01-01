import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from news_bot.bot.telegram import TelegramClient
from news_bot.config import Config
from news_bot.core.pipeline import run_sources, state_key
from news_bot.core.source import SourceContext
from news_bot.sources.newsletter import DailyDoseSource
from news_bot.stores.kv_store import KVStore
from news_bot.toolkits.http_client import HttpResponse
from news_bot.toolkits.openrouter import OpenRouterClient

from conftest import FakeHttp

HTML = (Path(__file__).parent / "fixtures" / "dds" / "synthetic.html").read_text(encoding="utf-8")
ROME = timezone(timedelta(hours=1))  # November


def _json(obj, status=200):
    return HttpResponse(status=status, body=json.dumps(obj).encode())


class NewsletterHttp(FakeHttp):
    """Fake Google OAuth, Gmail and OpenRouter on top of the Telegram fake."""

    def __init__(self, ids=("m1",)):
        super().__init__()
        self.ids = list(ids)
        self.llm_calls: list[str] = []
        self.llm_fail_on: set[str] = set()  # section titles whose summary errors

    async def arequest(self, method, url, *, params=None, headers=None, body=None):
        if url.startswith("https://oauth2.googleapis.com/token"):
            return _json({"access_token": "tok"})
        if url.startswith("https://gmail.googleapis.com/"):
            path = url.split("/users/me/", 1)[1]
            if path == "messages":
                return _json({"messages": [{"id": i} for i in self.ids]})
            msg_id = path.removeprefix("messages/")
            data = base64.urlsafe_b64encode(HTML.encode()).decode().rstrip("=")
            return _json({"id": msg_id, "internalDate": "1795817160000", "payload": {
                "mimeType": "multipart/alternative",
                "headers": [{"name": "Subject", "value": f"Issue {msg_id}"}],
                "parts": [{"mimeType": "text/plain", "body": {"data": "eA"}},
                          {"mimeType": "text/html", "body": {"data": data}}],
            }})
        if url.startswith("https://openrouter.ai/"):
            user = json.loads(body)["messages"][1]["content"]
            title = user.split("Section title: ", 1)[1].split("\n", 1)[0]
            self.llm_calls.append(title)
            if title in self.llm_fail_on:
                return _json({"error": {"message": "overloaded"}}, status=503)
            reply = f"TITLE: {title} (summary)\n- point one\n- point two"
            return _json({"model": "x:free", "choices": [{"message": {"content": reply}}]})
        return await super().arequest(method, url, params=params, headers=headers, body=body)


class FastSource(DailyDoseSource):
    def llm(self, http):
        client = super().llm(http)
        client.backoff_s = 0
        return client


@pytest.fixture
def ncfg() -> Config:
    return Config(telegram_bot_token="TOKEN", telegram_chat_id=42, run_secret="s",
                  gmail_client_id="id", gmail_client_secret="sec", gmail_refresh_token="rt",
                  openrouter_api_key="or-key")


def _at(hour, minute=0, day=28):
    return datetime(2026, 11, day, hour, minute, tzinfo=ROME)


async def _tick(cfg, src, store, http, when):
    return await run_sources(cfg, [src], store, TelegramClient(cfg, http), http, now=when)


async def test_phases_advance_one_per_tick_and_deliver_at_nine(ncfg):
    http, store, src = NewsletterHttp(), KVStore.in_memory(), FastSource.from_config(ncfg)

    await _tick(ncfg, src, store, http, _at(7, 0))      # discover + fetch
    job = await store.get_json(src.job_key("m1"))
    assert job["phase"] == "split" and job["date"] == "2026-11-27" and "html" in job

    await _tick(ncfg, src, store, http, _at(7, 10))     # split
    job = await store.get_json(src.job_key("m1"))
    assert job["phase"] == "summarize" and "html" not in job
    assert [s["title"] for s in job["skipped"]] == [
        "2 days left before lifetime access price increases by 50%"]
    assert not http.llm_calls

    s = await _tick(ncfg, src, store, http, _at(7, 20))  # summarize, all 3 concurrently
    assert len(http.llm_calls) == 3 and s.posts_sent == 0
    assert (await store.get_json(src.job_key("m1")))["phase"] == "ready"

    s = await _tick(ncfg, src, store, http, _at(8, 50))  # still before 9:00 → hold
    assert s.posts_sent == 0 and not http.telegram

    s = await _tick(ncfg, src, store, http, _at(9, 0))
    assert s.posts_sent == 3 and not s.errors
    first = http.telegram[0]["text"]
    assert first.startswith("<b>How to test Agents using Agents (summary)</b>\n<i>Hands-on</i>")
    assert "#all/m1" in first
    assert await store.get_json(state_key("newsletter_dds")) == {"active": [], "done": ["m1"]}

    s = await _tick(ncfg, src, store, http, _at(9, 10))  # nothing new
    assert s.posts_sent == 0 and len(http.telegram) == 3


async def test_failed_section_retried_then_reported(ncfg):
    http, store, src = NewsletterHttp(), KVStore.in_memory(), FastSource.from_config(ncfg)
    http.llm_fail_on = {"7 LLM generation parameters"}
    for minute in (0, 10, 20):
        await _tick(ncfg, src, store, http, _at(9, minute))
    job = await store.get_json(src.job_key("m1"))
    assert job["phase"] == "summarize"  # one section still pending after its first failure
    assert http.llm_calls.count("7 LLM generation parameters") == 3  # 3 HTTP attempts

    await _tick(ncfg, src, store, http, _at(9, 30))
    s = await _tick(ncfg, src, store, http, _at(9, 40))
    assert s.posts_sent == 3
    assert http.llm_calls.count("7 LLM generation parameters") == 9
    assert "Summary unavailable" in http.telegram[-1]["text"]
    assert http.llm_calls.count("How to test Agents using Agents") == 1  # done ones aren't redone


async def test_first_run_takes_only_newest_email(ncfg):
    http, store, src = NewsletterHttp(ids=("new", "old")), KVStore.in_memory(), FastSource.from_config(ncfg)
    await _tick(ncfg, src, store, http, _at(7))
    assert (await store.get_json(state_key("newsletter_dds")))["active"] == ["new"]
    assert await store.get_json(src.job_key("old")) is None


async def test_failed_send_keeps_job_and_resends_only_missing(ncfg):
    http, store, src = NewsletterHttp(), KVStore.in_memory(), FastSource.from_config(ncfg)
    for minute in (0, 10, 20):
        await _tick(ncfg, src, store, http, _at(8, minute))
    http.telegram_fail = True
    s = await _tick(ncfg, src, store, http, _at(9))
    assert s.errors and (await store.get_json(state_key("newsletter_dds")))["active"] == ["m1"]

    http.telegram_fail = False
    http.telegram.clear()
    s = await _tick(ncfg, src, store, http, _at(9, 10))
    assert s.posts_sent == 3 and not s.errors


async def test_manual_step_delivers_then_cron_ignores_it(ncfg):
    http, store, src = NewsletterHttp(), KVStore.in_memory(), FastSource.from_config(ncfg)
    ctx = SourceContext(cfg=ncfg, http=http, store=store, now=_at(6))
    tg = TelegramClient(ncfg, http)

    phases = [(await src.step(ctx, "m1", tg))["phase"] for _ in range(3)]
    assert phases == ["split", "summarize", "delivered"]  # no 9:00 gate for manual runs
    assert len(http.telegram) == 3
    status = await src.step(ctx, "m1", tg)
    assert status["phase"] == "delivered" and status["sent"] == 0 and status["done"] == 3

    s = await _tick(ncfg, src, store, http, _at(9))
    assert s.posts_sent == 0 and len(http.telegram) == 3


async def test_openrouter_retries_then_raises():
    from news_bot.toolkits.openrouter import LLMError

    class Flaky:
        def __init__(self):
            self.n = 0

        async def arequest(self, method, url, *, params=None, headers=None, body=None):
            self.n += 1
            if self.n == 1:
                return _json({}, status=429)
            if self.n == 2:
                return _json({"choices": [{"message": {"content": None}}]})
            return _json({"choices": [{"message": {"content": "ok"}}]})

    flaky = Flaky()
    assert await OpenRouterClient(flaky, "k", backoff_s=0).complete([]) == "ok"
    with pytest.raises(LLMError):
        await OpenRouterClient(Flaky(), "k", attempts=2, backoff_s=0).complete([])
