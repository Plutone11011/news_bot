"""Daily Dose of Data Science: every new email, delivered from ``send_hour`` local time."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from news_bot.core.source import SourceContext
from news_bot.sources.newsletter.base import NewsletterSource
from news_bot.sources.newsletter.prompt import DDS_SYSTEM
from news_bot.sources.newsletter.split import Section, content_sections

if TYPE_CHECKING:
    from typing import Self

    from news_bot.config import Config


class DailyDoseSource(NewsletterSource):
    source_id = "newsletter_dds"
    default_name = "Daily Dose of DS"
    system_prompt = DDS_SYSTEM
    start_hour = 6  # stay out of the night ticks used by newsletter_tldr

    @classmethod
    def from_config(cls, cfg: "Config") -> "Self":
        return cls._from_config(cfg, sender=cfg.dds_sender, send_hour=cfg.dds_send_hour)

    async def discover(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> list[str]:
        ids = await self.gmail(ctx.http).list_ids(f"from:{self.sender} newer_than:2d")
        # First run ever: only the newest email, no backlog.
        return ids[:1] if prev_state is None else ids

    def split(self, html: str) -> tuple[list[Section], list[tuple[Section, str]]]:
        return content_sections(html)
