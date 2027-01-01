"""Email newsletter sources (one class per newsletter, shared state machine in ``base``)."""
from __future__ import annotations

from news_bot.sources.newsletter.base import MAX_SECTION_ATTEMPTS, NewsletterSource, new_job
from news_bot.sources.newsletter.dds import DailyDoseSource
from news_bot.sources.newsletter.tldr import TldrSource

NEWSLETTERS: dict[str, type[NewsletterSource]] = {
    cls.source_id: cls for cls in (DailyDoseSource, TldrSource)
}

__all__ = ["MAX_SECTION_ATTEMPTS", "NEWSLETTERS", "DailyDoseSource", "NewsletterSource",
           "TldrSource", "new_job"]
