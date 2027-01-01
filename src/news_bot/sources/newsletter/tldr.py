"""TLDR newsletters (TLDR and TLDR AI, same sender): yesterday's issues, every night.

The first tick at or after ``send_hour`` local time lists the emails received the
day before, the next ticks advance them, and each issue goes out as soon as it is
ready. The handled day is kept in the state, so later ticks cost one KV read.
"""
from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from news_bot.core.source import SourceContext, SourceResult
from news_bot.sources.newsletter.base import NewsletterSource
from news_bot.sources.newsletter.prompt import TLDR_SYSTEM
from news_bot.sources.newsletter.split import Section
from news_bot.sources.newsletter.tldr_split import tldr_sections

if TYPE_CHECKING:
    from typing import Self

    from news_bot.config import Config


class TldrSource(NewsletterSource):
    source_id = "newsletter_tldr"
    default_name = "TLDR"
    system_prompt = TLDR_SYSTEM
    fixed_sections = True

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.start_hour = self.send_hour

    @classmethod
    def from_config(cls, cfg: "Config") -> "Self":
        return cls._from_config(cfg, sender=cfg.tldr_sender, send_hour=cfg.tldr_send_hour)

    async def run(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> SourceResult:
        state = prev_state or {}
        day = _yesterday(ctx)
        if state.get("day") == day and not state.get("active"):
            return SourceResult()
        result = await super().run(ctx, prev_state)
        if result.new_state is not None:
            result.new_state["day"] = day
        return result

    async def discover(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> list[str]:
        if (prev_state or {}).get("day") == _yesterday(ctx):
            return []  # already listed, only advancing its jobs
        # Epoch seconds: Gmail reads plain dates as Pacific time.
        end = ctx.now.replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=1)
        return await self.gmail(ctx.http).list_ids(
            f"from:{self.sender} after:{int(start.timestamp())} before:{int(end.timestamp())}")

    def split(self, html: str) -> tuple[list[Section], list[tuple[Section, str]]]:
        return tldr_sections(html)

    def name_of(self, job: dict[str, Any]) -> str:
        return job.get("from_name") or self.default_name  # "TLDR" / "TLDR AI"


def _yesterday(ctx: SourceContext) -> str:
    return (ctx.today - timedelta(days=1)).isoformat()
