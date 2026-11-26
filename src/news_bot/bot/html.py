"""Helpers for Telegram ``parse_mode=HTML`` messages."""
from __future__ import annotations

import html as _html
from typing import Any

TELEGRAM_MAX_CHARS = 4096


def esc(s: Any) -> str:
    """Escape any value for Telegram HTML (``<``, ``>``, ``&``, quotes)."""
    return _html.escape("" if s is None else str(s))


def split_for_telegram(text: str, max_chars: int = 4000) -> list[str]:
    """Split a long message on line boundaries. Callers must not open HTML tags
    that span multiple lines, so every chunk stays valid on its own."""
    if len(text) <= max_chars:
        return [text]

    out: list[str] = []
    buf: list[str] = []
    cur = 0
    for ln in text.split("\n"):
        ln_cost = len(ln) + 1
        if cur + ln_cost > max_chars and buf:
            out.append("\n".join(buf))
            buf, cur = [], 0
        buf.append(ln)
        cur += ln_cost
    if buf:
        out.append("\n".join(buf))

    total = len(out)
    return [f"({i}/{total})\n{t}" for i, t in enumerate(out, start=1)]
