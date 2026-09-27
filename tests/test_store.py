from datetime import date

import pytest

from news_bot.sources.base import NewsItem
from news_bot.stores.kv_store import KVStore


@pytest.fixture
def store():
    return KVStore.in_memory()


def _mk(source_id: str, item_id_suffix: str) -> NewsItem:
    detail = f"https://example.com/{item_id_suffix}"
    return NewsItem(
        id=NewsItem.make_id(source_id, detail),
        source_id=source_id,
        category="cat",
        title=f"title {item_id_suffix}",
        product="p",
        published_date=date(2026, 1, 1),
        detail_url=detail,
    )


@pytest.mark.asyncio
async def test_has_seen_misses_then_hits(store: KVStore):
    it = _mk("s", "i1")
    assert await store.has_seen(it.id, it.source_id) is False
    await store.mark_seen([it], ttl_days=1)
    assert await store.has_seen(it.id, it.source_id) is True


@pytest.mark.asyncio
async def test_not_initialized_by_default(store: KVStore):
    assert await store.has_been_initialized() is False
    await store.mark_initialized()
    assert await store.has_been_initialized() is True


@pytest.mark.asyncio
async def test_last_run_roundtrip(store: KVStore):
    assert await store.read_last_run_date() is None
    await store.set_last_run("2026-09-11T10:00:00+00:00", 5, ["e"])
    lr = await store.get_last_run()
    assert lr["new_items"] == 5
    assert lr["errors"] == ["e"]
    assert await store.read_last_run_date() == date(2026, 9, 11)


@pytest.mark.asyncio
async def test_mark_seen_does_not_leak_ids_between_sources(store: KVStore):
    a = _mk("src-a", "x")
    b = _mk("src-b", "x")  # same detail URL suffix — different source_id
    await store.mark_seen([a])
    assert await store.has_seen(a.id, a.source_id) is True
    assert await store.has_seen(b.id, b.source_id) is False  # different key
