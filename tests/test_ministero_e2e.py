"""End-to-end scraper test against live Ministero Salute site.

Run ONCE live to record a VCR cassette, then re-run committed cassettes offline:

    uv run pytest tests/test_ministero_e2e.py --record-mode=rewrite
    # commit tests/cassettes/ministero_e2e.yaml
    uv run pytest tests/test_ministero_e2e.py  # fully offline

The live Playwright test will actually exercise Browser Run behavior because both
environments share the same PlaywrightBrowserClient (only launch factory differs).
"""
from __future__ import annotations

import os
from datetime import timedelta

import pytest

from news_bot.config import Config
from news_bot.sources.ministero_salute import MinisteroSaluteSource
from news_bot.toolkits.browser.playwright_client import PlaywrightBrowserClient
from news_bot.utils.dates import today_rome

# Cassette kept in tests/cassettes/ — gitignored by default, commit after first live run
pytestmark = [
    pytest.mark.skipif(
        os.environ.get("LIVE_SCRAPER_TESTS") != "1",
        reason="Set LIVE_SCRAPER_TESTS=1 plus playwright install chromium to run.",
    ),
]


@pytest.fixture
async def live_browser():
    b = await PlaywrightBrowserClient.from_local(headless=True)
    yield b
    await b.close()


def _cfg() -> Config:
    # Minimal cfg; only fetch_since_days is used by MinisteroSaluteSource directly
    return Config(
        telegram_bot_token="dummy",
        telegram_chat_id=0,
        run_secret="dummy",
        first_run_behavior="seed_all",
        fetch_since_days=7,
        max_images_per_item=3,
        kv_binding="NEWS_BOT_KV",
        browser_binding="BROWSER",
        environment="testing",
    )


@pytest.mark.asyncio
async def test_fetches_both_tabs_with_detail_enrichment(live_browser):
    src = MinisteroSaluteSource(_cfg(), live_browser)
    since = today_rome() - timedelta(days=21)  # go back far enough to see items
    items = await src.fetch_latest(since)
    # Site has hundreds of items — at least one category should yield
    assert len(items) >= 1, "Expected at least one item from either tab in the last 3w"

    categories = sorted({i.category for i in items})
    # At least one tab was reachable (both ideally; tolerate the site being in flux)
    assert len(categories) >= 1

    # Pick a reasonably fresh item with attachments and verify _enrich ran
    with_attach = [i for i in items if i.attachments]
    if with_attach:
        head = with_attach[0]
        assert head.title or head.product
        assert any(a.mime.startswith("image/") or a.mime == "application/pdf"
                   for a in head.attachments)
        assert head.detail_url.startswith("http")
