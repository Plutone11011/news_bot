from __future__ import annotations

import asyncio
import html as _html
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from news_bot.sources.base import NewsItem

from news_bot.config import Config

CATEGORY_LABELS: dict[str, str] = {
    "avvisi-del-ministero": "Avviso del Ministero",
    "richiami-degli-operatori": "Richiamo degli operatori",
}

_CATEGORY_EMOJI: dict[str, str] = {
    "avvisi-del-ministero": "🔴",
    "richiami-degli-operatori": "🟠",
}


def _fmt_date(d: date | None) -> str:
    if d is None:
        return "data sconosciuta"
    return d.strftime("%d/%m/%Y")


def _e(s: Any) -> str:
    return _html.escape("" if s is None else str(s))


def format_full_html(item: "NewsItem") -> str:
    """Full formatted text for ``sendMessage`` (HTML parse_mode). Splitting is done by caller."""
    cat_label = CATEGORY_LABELS.get(item.category, item.category.replace("-", " ").title())
    emoji = _CATEGORY_EMOJI.get(item.category, "ℹ️")

    lines: list[str] = [
        f"{emoji} <b>{_e(cat_label)}</b> — {_fmt_date(item.published_date)}",
    ]
    title = (item.title or item.product).strip()
    lines.append(f"🛍️ <b>{_e(title)}</b>")

    if item.brand:
        lines.append(f"🏷️ Marca: {_e(item.brand)}")
    if item.country:
        lines.append(f"🌍 Paese: {_e(item.country)}")
    if item.substance_risk:
        lines.append(f"⚠️ Rischio: {_e(item.substance_risk)}")
    if item.lot_number:
        lines.append(f"🔢 Lotto: <code>{_e(item.lot_number)}</code>")
    if item.news_url:
        lines.append(f"📰 <a href=\"{_e(item.news_url)}\">News correlata</a>")
    if item.detail_url:
        lines.append(f"🔗 <a href=\"{_e(item.detail_url)}\">Scheda Ministero</a>")

    if item.attachments:
        img_count = sum(1 for a in item.attachments if a.mime.startswith("image/"))
        pdf_count = sum(1 for a in item.attachments if a.mime == "application/pdf")
        bits = []
        if img_count:
            bits.append(f"📷 Foto: {img_count}")
        if pdf_count:
            bits.append(f"📄 PDF: {pdf_count}")
        if bits:
            lines.append("Allegati: " + ", ".join(bits))

    return "\n".join(lines)


def format_caption(item: "NewsItem", limit: int = 900) -> str:
    """Short caption for sendPhoto/sendMediaGroup (hard limit 1024 incl. HTML entities)."""
    cat_label = CATEGORY_LABELS.get(item.category, item.category.replace("-", " ").title())
    parts = [
        f"[{_fmt_date(item.published_date)}] {_e(cat_label)}",
        _e((item.title or item.product).strip()),
    ]
    if item.lot_number:
        parts.append(f"🔢 Lotto: {_e(item.lot_number)}")
    if item.detail_url:
        parts.append(f"🔗 {_e(item.detail_url)}")
    cap = "\n".join(parts)
    if len(cap) > limit:
        cap = cap[: limit - 1] + "…"
    return cap


@dataclass
class _Chunk:
    text: str
    page: int
    total: int

    def prefixed(self) -> str:
        if self.total == 1:
            return self.text
        header = f"({self.page}/{self.total})\n"
        return header + self.text


def split_for_telegram(text: str, max_chars: int = 4000) -> list[str]:
    """Split a long Telegram message preserving HTML-ish lines. HTML validity on a per-chunk
    basis is *best-effort* (format_full_html never opens unclosed tags across line breaks)."""
    if len(text) <= max_chars:
        return [text]

    out: list[str] = []
    lines = text.split("\n")
    buf: list[str] = []
    cur = 0
    for ln in lines:
        ln_cost = len(ln) + 1
        if cur + ln_cost > max_chars and buf:
            out.append("\n".join(buf))
            buf = []
            cur = 0
        buf.append(ln)
        cur += ln_cost
    if buf:
        out.append("\n".join(buf))

    total = len(out)
    return [_Chunk(t, i + 1, total).prefixed() for i, t in enumerate(out)]
