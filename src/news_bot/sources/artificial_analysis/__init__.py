"""Artificial Analysis (https://artificialanalysis.ai) periodic leaderboard digest."""
from __future__ import annotations

import logging
from typing import Any

from news_bot.core.source import Post, Source, SourceContext, SourceResult
from news_bot.sources.artificial_analysis.boards import (
    BOARDS,
    LLM_FREE,
    LLM_PRO,
    MEDIA_DATASETS,
    PRO_DATASETS,
    Dataset,
    Item,
)
from news_bot.sources.artificial_analysis.client import AAAuthError, AAClient, AAError
from news_bot.sources.artificial_analysis.digest import build_digest, snapshot
from news_bot.sources.artificial_analysis.render import render

log = logging.getLogger(__name__)


class ArtificialAnalysisSource(Source):
    source_id = "artificial_analysis"
    start_hour = 6  # no digest from the night ticks used by newsletter_tldr

    def __init__(self, api_key: str, top_n: int = 5, every_days: int = 5) -> None:
        self.api_key = api_key
        self.top_n = top_n
        self.min_interval_days = max(1, every_days)

    async def run(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> SourceResult:
        client = AAClient(ctx.http, self.api_key)
        datasets = await fetch_datasets(client)
        if all(v is None for v in datasets.values()):
            raise AAError("no Artificial Analysis dataset could be fetched")

        tier = client.tier or "free"
        boards = [b for b in BOARDS if client.is_pro or not b.requires_pro]
        digest = build_digest(datasets, boards, prev_state,
                              date=ctx.today.isoformat(), tier=tier)
        log.info("AA: %d requests, tier=%s, remaining=%s",
                 client.requests_made, tier, client.rate_limit_remaining)
        posts = [Post(html=h) for h in render(digest, self.top_n)]
        return SourceResult(posts=posts, new_state=snapshot(digest, datasets, prev_state))


async def fetch_datasets(client: AAClient) -> dict[str, list[Item] | None]:
    """Fetch every dataset once. Media first: the first response tells us the
    tier, which decides between the free and Pro LLM endpoint. A failing dataset
    becomes ``None`` (its boards are skipped) instead of failing the digest."""
    out: dict[str, list[Item] | None] = {}

    async def _load(ds: Dataset) -> None:
        try:
            if ds.paginated:
                out[ds.id] = await client.paginated(ds.path)
            else:
                data = await client.get(ds.path)
                out[ds.id] = None if data is None else list(data.get("data") or [])
        except AAAuthError:
            raise
        except Exception as exc:  # noqa: BLE001 — one dataset must not sink the digest
            log.warning("AA dataset %s failed: %s", ds.id, exc)
            out[ds.id] = None

    for ds in MEDIA_DATASETS:
        await _load(ds)
    await _load(LLM_PRO if client.is_pro else LLM_FREE)
    if client.is_pro:
        for ds in PRO_DATASETS:
            await _load(ds)
    return out
