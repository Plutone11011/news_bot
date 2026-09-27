from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class Attachment:
    """A single attachment listed on a news-item detail page."""

    name: str
    url: str
    mime: str  # image/jpeg, image/png, application/pdf ...


@dataclass(frozen=True)
class NewsItem:
    """A fully-scraped news item ready to be sent to Telegram.

    ``id`` is a deterministic stable hash derived from ``source_id`` + ``detail_url``
    so the same alert can never be sent twice even if published on two lists at once.
    """

    id: str
    source_id: str
    category: str
    title: str
    product: str
    brand: str | None = None
    country: str | None = None
    substance_risk: str | None = None
    lot_number: str | None = None
    published_date: date | None = None
    detail_url: str = ""
    news_url: str | None = None
    attachments: list[Attachment] = field(default_factory=list)

    @staticmethod
    def make_id(source_id: str, detail_url: str) -> str:
        raw = f"{source_id}|{detail_url.strip()}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class NewsSource(ABC):
    """Interface every news source implements — *only* this, nothing more.

    There is no constructor contract. Each subclass freely chooses its own
    dependencies (browser, http client, llm client, raw feedparser, etc.):

    * browser-based (Ministero Salute): ``__init__(cfg, browser)``
    * API-based (OpenFDA):          ``__init__(cfg, http)``
    * LLM-summarized:               ``__init__(cfg, http, llm)``

    The caller (entry points / CLI / Worker) instantiates each source with the
    right deps and passes the resulting list to :func:`run_check`.
    """

    source_id: str

    @abstractmethod
    async def fetch_latest(self, since: date | None = None) -> list[NewsItem]:
        """Return all items published *on or after* ``since``.

        ``since`` may be ``None`` to mean "everthing available this run"
        (first-run / init-store / manual listing flows)."""
        raise NotImplementedError

    def __init_subclass__(cls, **_: Any) -> None:
        if not hasattr(cls, "source_id") or isinstance(cls.source_id, str) is False:
            raise TypeError(
                f"NewsSource subclass {cls.__name__} must declare a str 'source_id' class attribute"
            )
        super().__init_subclass__()
