import pytest

from news_bot.stores.kv_store import KVStore


@pytest.fixture
def store():
    return KVStore.in_memory()


async def test_seen_is_namespaced_per_source(store: KVStore):
    assert await store.has_seen("src-a", "x") is False
    await store.mark_seen("src-a", ["x"], ttl_days=1)
    assert await store.has_seen("src-a", "x") is True
    assert await store.has_seen("src-b", "x") is False


async def test_json_roundtrip(store: KVStore):
    assert await store.get_json("k") is None
    await store.put_json("k", {"a": [1, "è"]})
    assert await store.get_json("k") == {"a": [1, "è"]}


async def test_ttl_expiry(store: KVStore, monkeypatch):
    await store.put("k", "v", ttl_seconds=10)
    assert await store.get("k") == "v"
    store._mem["k"]["expires_at"] = 0  # force expiry
    assert await store.get("k") is None


async def test_last_run_roundtrip(store: KVStore):
    assert (await store.get_last_run())["last_run_at"] is None
    await store.set_last_run("2026-11-26T06:00:00+00:00", 6, ["e"])
    lr = await store.get_last_run()
    assert lr["posts_sent"] == 6 and lr["errors"] == ["e"]


async def test_local_file_persistence(tmp_path):
    p = tmp_path / "kv.json"
    s1 = KVStore.from_local_path(p)
    await s1.put_json("k", {"v": 1})
    s2 = KVStore.from_local_path(p)
    assert await s2.get_json("k") == {"v": 1}
