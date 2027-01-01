"""Split a TLDR email into its sections (pure, regex only, see ``split``).

Every section opens with an ``<h1>`` (``Headlines & Launches``, ``Quick Links``…)
preceded by an emoji line, and every story is its own ``<table eo-block="text">``
whose first line is the headline. The first ``<h1>`` is the issue title
(``TLDR AI 2026-12-31``) and only has adverts under it. Everything from "Want to
advertise in TLDR?" / "Want to work at TLDR?" on is the footer.
"""
from __future__ import annotations

import re

from news_bot.sources.newsletter.split import KICKER, Section, clip, html_to_text

_ITEM = "\ue001"  # private-use char, like KICKER
_RE_H1 = re.compile(r"<h1\b[^>]*>", re.I)
_RE_ITEM = re.compile(r"""<table\b[^>]*\beo-block=["']text["'][^>]*>""", re.I)
_RE_ISSUE = re.compile(r"^TLDR\b.*\d{4}-\d\d-\d\d$", re.I)
_FOOTER = ("want to advertise in tldr", "want to work at tldr")
_RE_AD = re.compile(r"\(sponsor\)\s*$|^tldr is hiring\b|\(tldr curator\b", re.I)


def tldr_sections(html: str) -> tuple[list[Section], list[tuple[Section, str]]]:
    """``(kept, [(skipped, reason)])``: sponsored and hiring items are cut out of
    their section, and a section left without stories is dropped."""
    tagged = _RE_ITEM.sub(f"\n{_ITEM}\n", _RE_H1.sub("\n" + KICKER, html))
    lines = html_to_text(tagged).split("\n")
    end = next((i for i, ln in enumerate(lines) if ln.lower().startswith(_FOOTER)), len(lines))
    lines = lines[:end]

    heads = [i for i, ln in enumerate(lines) if ln.startswith(KICKER)]
    if not heads:  # unknown layout: better one big section than a lost issue
        text = "\n".join(ln for ln in lines if ln != _ITEM)
        return ([Section(kicker="", title="Today's issue", text=clip(text))] if text else []), []

    kept: list[Section] = []
    skipped: list[tuple[Section, str]] = []
    for head, stop in zip(heads, heads[1:] + [len(lines)]):
        title = lines[head].lstrip(KICKER).strip()
        if _RE_ISSUE.match(title):
            continue
        body = lines[head + 1:stop]
        if stop < len(lines) and body and not any(c.isalnum() for c in body[-1]):
            body.pop()  # emoji of the next section
        stories: list[str] = []
        for item in "\n".join(body).split(_ITEM):
            item = item.strip()
            if not item:
                continue
            headline = item.split("\n", 1)[0]
            if _RE_AD.search(headline):
                skipped.append((Section(kicker=title, title=headline, text=""), "advert"))
            else:
                stories.append(f"### {item}")
        if stories:
            kept.append(Section(kicker="", title=title, text=clip("\n\n".join(stories))))
        else:
            skipped.append((Section(kicker="", title=title, text=""), "empty"))
    return kept, skipped
