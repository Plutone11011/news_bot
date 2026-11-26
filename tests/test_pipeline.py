from news_bot.bot.telegram import TelegramClient
from news_bot.core.pipeline import last_sent_key, run_sources, state_key
from news_bot.core.source import Post, Source, SourceResult
from news_bot.stores.kv_store import KVStore

from conftest import FakeHttp


class Digesty(Source):
    source_id = "digesty"
    min_interval_days = 1

    def __init__(self):
        self.prev_seen = []

    async def run(self, ctx, prev_state):
        self.prev_seen.append(prev_state)
        n = (prev_state or {}).get("n", 0) + 1
        return SourceResult(posts=[Post(f"hello {n}"), Post("bye")], new_state={"n": n})


class Feedy(Source):
    source_id = "feedy"

    async def run(self, ctx, prev_state):
        return SourceResult(posts=[Post("a", dedup_key="a"), Post("b", dedup_key="b")])


class Broken(Source):
    source_id = "broken"

    async def run(self, ctx, prev_state):
        raise RuntimeError("kaboom")


async def _run(cfg, sources, store, http, **kw):
    return await run_sources(cfg, sources, store, TelegramClient(cfg, http), http, **kw)


async def test_state_committed_and_once_per_day(cfg):
    http, store, src = FakeHttp(), KVStore.in_memory(), Digesty()
    s1 = await _run(cfg, [src], store, http)
    assert s1.posts_sent == 2 and not s1.errors
    assert await store.get_json(state_key("digesty")) == {"n": 1}
    assert await store.get(last_sent_key("digesty"))

    s2 = await _run(cfg, [src], store, http)
    assert s2.posts_sent == 0 and s2.skipped

    s3 = await _run(cfg, [src], store, http, force=True)
    assert s3.posts_sent == 2
    assert src.prev_seen[-1] == {"n": 1}
    assert await store.get_json(state_key("digesty")) == {"n": 2}


async def test_min_interval_days_spacing(cfg):
    from datetime import datetime, timedelta, timezone

    http, store, src = FakeHttp(), KVStore.in_memory(), Digesty()
    src.min_interval_days = 5
    day0 = datetime(2026, 11, 26, 7, tzinfo=timezone.utc)
    sent = []
    for d in range(11):
        s = await _run(cfg, [src], store, http, now=day0 + timedelta(days=d))
        if s.posts_sent:
            sent.append(d)
    assert sent == [0, 5, 10]


async def test_failed_delivery_retries_next_tick(cfg):
    from datetime import datetime, timedelta, timezone

    http, store, src = FakeHttp(), KVStore.in_memory(), Digesty()
    src.min_interval_days = 5
    day0 = datetime(2026, 11, 26, 7, tzinfo=timezone.utc)
    http.telegram_fail = True
    assert (await _run(cfg, [src], store, http, now=day0)).errors
    http.telegram_fail = False
    s = await _run(cfg, [src], store, http, now=day0 + timedelta(days=1))
    assert s.posts_sent == 2


async def test_state_not_committed_when_send_fails(cfg):
    http, store = FakeHttp(), KVStore.in_memory()
    http.telegram_fail = True
    s = await _run(cfg, [Digesty()], store, http)
    assert s.errors and s.posts_sent == 0
    assert await store.get_json(state_key("digesty")) is None
    assert await store.get(last_sent_key("digesty")) is None


async def test_errors_are_isolated_per_source(cfg):
    http, store = FakeHttp(), KVStore.in_memory()
    s = await _run(cfg, [Broken(), Digesty()], store, http)
    assert s.posts_sent == 2
    assert len(s.errors) == 1 and "kaboom" in s.errors[0]
    assert (await store.get_last_run())["errors"] == s.errors


async def test_dedup_keys_skip_already_sent(cfg):
    http, store = FakeHttp(), KVStore.in_memory()
    await _run(cfg, [Feedy()], store, http)
    s = await _run(cfg, [Feedy()], store, http)
    assert s.posts_sent == 0
    assert len(http.telegram) == 2


async def test_dry_run_touches_nothing(cfg):
    http, store, out = FakeHttp(), KVStore.in_memory(), []
    s = await _run(cfg, [Digesty()], store, http, dry_run=True, printer=out.append)
    assert s.posts_sent == 0 and not http.telegram
    assert len(out) == 2
    assert await store.get_json(state_key("digesty")) is None
    assert await store.get_json("state:last_run") is None
