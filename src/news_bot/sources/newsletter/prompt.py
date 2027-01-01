"""Per-section summary prompts and a lenient parser for free-model output."""
from __future__ import annotations

import re
from dataclasses import dataclass

DDS_SYSTEM = """You summarize one section of the "Daily Dose of Data Science" newsletter \
for a busy ML engineer who reads it on Telegram.

Reply with exactly SKIP only if the whole section is an advertisement with no \
technical content (a sale, discount, membership offer, sponsor slot or testimonials). \
Technical sections often also plug the authors' courses, link to "go deeper" material \
or list course chapters: never SKIP those. Summarize the technical content and ignore \
the plugs.

Otherwise reply in exactly this format and nothing else:
TITLE: <concise title, at most 10 words>
- <key point>
- <key point>

Rules for the key points:
- 3 to 7 bullets, each one or two sentences.
- Each bullet teaches something concrete: the idea, how it works, trade-offs, numbers, \
named tools, APIs or parameters.
- Do not mention the newsletter, its authors, images or links. No intro, no conclusion.
- Use `backticks` for code identifiers and **bold** sparingly for key terms."""

TLDR_SYSTEM = """You summarize one section of the "TLDR" tech newsletter for a busy ML \
engineer who reads it on Telegram. A section is a list of news stories; each story starts \
with a "### " line holding its headline.

Reply with exactly one bullet per story, in the original order, and nothing else:
- **<short story name>**: <what happened and why it matters>

Rules:
- One or two sentences per bullet, keeping the concrete facts: names, numbers, results.
- Use only what the text says. Never merge stories, and leave none out except adverts.
- Drop "(N minute read)" labels. No title, no intro, no conclusion, no links.
- Use `backticks` for code identifiers."""

_RE_THINK = re.compile(r"<think>.*?</think>", re.I | re.S)
_RE_TITLE = re.compile(r"^[*#\s]*title\s*[:\-]\s*(.+?)[*\s]*$", re.I)
_RE_BULLET = re.compile(r"^\s*(?:[-*•‣–]|\d+[.)])\s+(.+)$")


@dataclass(frozen=True)
class Summary:
    title: str
    bullets: list[str]


def build_messages(system: str, kicker: str, title: str, text: str) -> list[dict[str, str]]:
    user = f"Section label: {kicker or '-'}\nSection title: {title}\n\nSection text:\n{text}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_summary(raw: str, fallback_title: str = "") -> Summary | None:
    """``None`` means the model answered SKIP. Raises ``ValueError`` when the
    reply has no bullets, so the caller can retry."""
    text = _RE_THINK.sub("", raw or "").replace("```", "").strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if lines and lines[0].strip("*. ").upper() == "SKIP":
        return None

    title = ""
    bullets: list[str] = []
    for ln in lines:
        if not title and (m := _RE_TITLE.match(ln)):
            title = m.group(1).strip("* ")
        elif m := _RE_BULLET.match(ln):
            bullets.append(m.group(1).strip())
    if not bullets:
        raise ValueError(f"no bullets in model reply: {text[:200]!r}")
    return Summary(title=title or fallback_title, bullets=bullets)
