"""Wire enabled sources with their dependencies. Add new sources here."""
from __future__ import annotations

from news_bot.config import Config
from news_bot.core.source import Source


def build_sources(cfg: Config, only: str | None = None) -> list[Source]:
    enabled = [only] if only else list(cfg.enabled_sources)
    sources: list[Source] = []
    for sid in enabled:
        if sid == "artificial_analysis":
            from news_bot.sources.artificial_analysis import ArtificialAnalysisSource

            if not cfg.aa_api_key:
                raise RuntimeError("artificial_analysis enabled but ARTIFICIAL_ANALYSIS_KEY is missing")
            sources.append(ArtificialAnalysisSource(cfg.aa_api_key, cfg.aa_top_n, cfg.aa_every_days))
        elif sid == "newsletter_dds":
            from news_bot.sources.newsletter import DailyDoseSource

            missing = [name for name, val in (
                ("GMAIL_CLIENT_ID", cfg.gmail_client_id),
                ("GMAIL_CLIENT_SECRET", cfg.gmail_client_secret),
                ("GMAIL_REFRESH_TOKEN", cfg.gmail_refresh_token),
                ("OPENROUTER_API_KEY", cfg.openrouter_api_key),
            ) if not val]
            if missing:
                raise RuntimeError(f"newsletter_dds enabled but {', '.join(missing)} missing")
            sources.append(DailyDoseSource.from_config(cfg))
        else:
            raise RuntimeError(f"Unknown source in ENABLED_SOURCES: {sid!r}")
    return sources
