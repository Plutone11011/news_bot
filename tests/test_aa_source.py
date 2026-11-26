from datetime import datetime, timezone

import pytest

from news_bot.core.source import SourceContext
from news_bot.sources.artificial_analysis import ArtificialAnalysisSource, fetch_datasets
from news_bot.sources.artificial_analysis.client import AAAuthError, AAClient
from news_bot.sources.artificial_analysis.render import FOOTER
from news_bot.stores.kv_store import KVStore

from conftest import FakeHttp, _json


def _ctx(cfg, http):
    return SourceContext(cfg=cfg, http=http, store=KVStore.in_memory(),
                         now=datetime(2026, 11, 26, 8, tzinfo=timezone.utc))


async def test_fetch_all_free_datasets_with_pagination(http):
    client = AAClient(http, "k")
    data = await fetch_datasets(client)
    assert client.tier == "free" and not client.is_pro
    assert len(data["llm"]) == 10  # 6 + 4 across two pages
    assert "https://artificialanalysis.ai/api/v2/language/models/free?page=2" in http.calls
    assert len(data) == 12  # 11 media + llm, no Pro datasets on free tier
    assert all(v for v in data.values())
    assert client.requests_made == 13


async def test_403_dataset_is_skipped_not_fatal():
    http = FakeHttp(overrides={"media/text-to-image/models/free": [_json(403, {})]})
    data = await fetch_datasets(AAClient(http, "k"))
    assert data["text-to-image"] is None
    assert data["image-editing"]


async def test_429_retries_once(monkeypatch):
    import asyncio

    async def _no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    http = FakeHttp(overrides={"media/text-to-image/models/free": [
        _json(429, {}, {"retry-after": "1"})]})
    client = AAClient(http, "k")
    data = await fetch_datasets(client)
    assert data["text-to-image"]  # second attempt served the fixture


async def test_401_is_fatal():
    http = FakeHttp(overrides={"media/text-to-image/models/free": [_json(401, {})]})
    with pytest.raises(AAAuthError):
        await fetch_datasets(AAClient(http, "bad"))


async def test_source_run_renders_free_tier_posts(cfg, http):
    res = await ArtificialAnalysisSource("k", top_n=5).run(_ctx(cfg, http), None)
    htmls = [p.html for p in res.posts]
    # header + llm, image, video, speech, music
    assert len(htmls) == 6
    assert all(h.endswith(FOOTER) for h in htmls)
    assert all(len(h) <= 4096 for h in htmls)
    assert "First snapshot" in htmls[0]
    assert "Intelligence Index" in htmls[1] and "Domain leaders" in htmls[1]
    assert not any("Decision Index</u>" in h or "Open-weights models" in h for h in htmls)
    assert "Speech to Text" in htmls[4] and "% WER" in htmls[4]
    assert res.new_state and res.new_state["tier"] == "free"
    assert len(res.new_state["known_ids"]["llm"]) == 10


async def test_second_run_reports_new_models_and_arrows(cfg, http):
    src = ArtificialAnalysisSource("k")
    first = await src.run(_ctx(cfg, http), None)
    state = first.new_state
    # pretend yesterday one image model didn't exist and ranks were reversed
    state["known_ids"]["text-to-image"] = state["known_ids"]["text-to-image"][1:]
    state["boards"]["text-to-image"] = list(reversed(state["boards"]["text-to-image"]))
    second = await src.run(_ctx(cfg, http), state)
    header, image = second.posts[0].html, second.posts[2].html
    assert "New models tracked" in header and "text-to-image" in header
    assert "New #1" in header
    assert "▲" in image or "🆕" in image


async def test_names_are_html_escaped(cfg):
    http = FakeHttp()
    from conftest import load_fixture

    fx = load_fixture("music-instrumental")
    fx["data"][0]["name"] = "<script>&"
    http.overrides["media/music/instrumental/models/free"] = [_json(200, fx)]
    res = await ArtificialAnalysisSource("k").run(_ctx(cfg, http), None)
    music = res.posts[-1].html
    assert "&lt;script&gt;&amp;" in music and "<script>" not in music
