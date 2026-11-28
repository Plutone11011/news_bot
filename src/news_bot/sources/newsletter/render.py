"""Telegram HTML for one summarized newsletter section (pure)."""
from __future__ import annotations

import re

from news_bot.bot.html import esc

NEWSLETTER_NAME = "Daily Dose of DS"

_RE_BOLD = re.compile(r"\*\*(.+?)\*\*")
_RE_CODE = re.compile(r"`([^`]+)`")


def inline_md(text: str) -> str:
    """Escape model text, then turn ``**x**`` / `` `x` `` into Telegram tags."""
    s = esc(text)
    s = _RE_CODE.sub(r"<code>\1</code>", s)
    return _RE_BOLD.sub(r"<b>\1</b>", s)


def _footer(date: str, url: str | None) -> str:
    name = f'<a href="{esc(url)}">{NEWSLETTER_NAME}</a>' if url else NEWSLETTER_NAME
    return f"📬 {name}" + (f" · {esc(date)}" if date else "")


def _head(title: str, kicker: str) -> list[str]:
    lines = [f"<b>{inline_md(title)}</b>"]
    if kicker:
        # "DEEP LEARNING" → "Deep learning"; acronyms ("RL", "RAG") and "LLMs" stay as-is.
        pretty = kicker.capitalize() if kicker.isupper() and len(kicker) > 3 else kicker
        lines.append(f"<i>{esc(pretty)}</i>")
    return lines


def render_section(title: str, bullets: list[str], *, kicker: str = "", date: str = "",
                   url: str | None = None) -> str:
    lines = _head(title, kicker) + [""]
    lines += [f"• {inline_md(b)}" for b in bullets]
    lines += ["", _footer(date, url)]
    return "\n".join(lines)


def render_failed(title: str, *, kicker: str = "", date: str = "", url: str | None = None) -> str:
    lines = _head(title, kicker)
    lines += ["", "⚠️ Summary unavailable: the free model failed on this section.",
              "", _footer(date, url)]
    return "\n".join(lines)
