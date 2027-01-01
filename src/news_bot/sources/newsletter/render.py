"""Telegram HTML for one summarized newsletter section (pure)."""
from __future__ import annotations

import re

from news_bot.bot.html import esc

_RE_BOLD = re.compile(r"\*\*(.+?)\*\*")
_RE_CODE = re.compile(r"`([^`]+)`")


def inline_md(text: str) -> str:
    """Escape model text, then turn ``**x**`` / `` `x` `` into Telegram tags."""
    s = esc(text)
    s = _RE_CODE.sub(r"<code>\1</code>", s)
    return _RE_BOLD.sub(r"<b>\1</b>", s)


def _footer(name: str, date: str, url: str | None) -> str:
    label = f'<a href="{esc(url)}">{esc(name)}</a>' if url else esc(name)
    return f"📬 {label}" + (f" · {esc(date)}" if date else "")


def _head(title: str, kicker: str) -> list[str]:
    lines = [f"<b>{inline_md(title)}</b>"]
    if kicker:
        # "DEEP LEARNING" → "Deep learning"; acronyms ("RL", "RAG") and "LLMs" stay as-is.
        pretty = kicker.capitalize() if kicker.isupper() and len(kicker) > 3 else kicker
        lines.append(f"<i>{esc(pretty)}</i>")
    return lines


def render_section(title: str, bullets: list[str], *, name: str, kicker: str = "", date: str = "",
                   url: str | None = None) -> str:
    lines = _head(title, kicker) + [""]
    lines += [f"• {inline_md(b)}" for b in bullets]
    lines += ["", _footer(name, date, url)]
    return "\n".join(lines)


def render_failed(title: str, *, name: str, kicker: str = "", date: str = "",
                  url: str | None = None) -> str:
    lines = _head(title, kicker)
    lines += ["", "⚠️ Summary unavailable: the free model failed on this section.",
              "", _footer(name, date, url)]
    return "\n".join(lines)
