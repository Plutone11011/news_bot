"""Split a Daily Dose of DS email into its topic sections (pure, regex only).

Each topic sits in its own bordered box between ``TODAY'S ISSUE`` and
``THAT'S A WRAP``, and opens with an uppercase kicker (``HANDS-ON``,
``DEEP LEARNING``, ``LLMs``…) followed by the title. In the Kit (ConvertKit)
markup that is an ``<h3>`` directly followed by an ``<h2>``; in-section
subheadings are ``<h4>`` or a lone ``<h3>``. We tag those pairs, flatten the
HTML to lines and cut there. Emails without such pairs fall back to an
uppercase-line heuristic. Regex and str ops only: Workers give us ~10ms of
CPU, and ``html.parser`` on a 100KB+ email would not fit.
"""
from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass

MAX_SECTION_CHARS = 12_000

# Matched against kicker + title, lower-cased.
PROMO_MARKERS = (
    "no-fluff resources", "that's a wrap", "sale", "lifetime access", "discount",
    "price increase", "pricing increase", "black friday", "cyber monday",
    "thanksgiving", "% off", "sponsor",
)

_FLAGS = re.I | re.S
_RE_DROP = re.compile(r"<!--.*?-->|<head\b.*?</head>|<style\b.*?</style>|<script\b.*?</script>", _FLAGS)
_RE_UPPER = re.compile(r"<(\w+)\b[^>]*text-transform\s*:\s*uppercase[^>]*>(.*?)</\1>", _FLAGS)
# <h3>kicker</h3> directly followed by <h2>title</h2>: the kicker line gets tagged.
_RE_H3_KICKER = re.compile(r"<h3\b[^>]*>(?=(?:(?!</h3>).){0,400}</h3>\s*<h2\b)", _FLAGS)
KICKER = ""  # private-use char: survives flattening, never in real text
_RE_IMG = re.compile(r"<img\b[^>]*>", re.I)
_RE_ALT = re.compile(r"""\balt\s*=\s*(["'])(.*?)\1""", _FLAGS)
_RE_LI = re.compile(r"<li\b[^>]*>", re.I)
_RE_BLOCK = re.compile(
    r"</?(?:p|div|br|hr|tr|td|th|table|tbody|thead|h[1-6]|ul|ol|li|blockquote|pre|section)\b[^>]*>",
    re.I,
)
_RE_TAG = re.compile(r"<[^>]+>")
_RE_SPACES = re.compile(r"[ \t\r\f\v]+")
# Preheader padding and invisible chars that newsletters love.
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u034f\u00ad"), None)
_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u00a0": " "})

_START = "today's issue"
_END = "that's a wrap"


@dataclass(frozen=True)
class Section:
    kicker: str
    title: str
    text: str


def html_to_text(html: str) -> str:
    """Flatten email HTML into trimmed, non-empty lines."""
    s = _RE_DROP.sub(" ", html)
    s = _RE_UPPER.sub(lambda m: m.group(0).replace(m.group(2), m.group(2).upper()), s)
    s = _RE_H3_KICKER.sub("\n" + KICKER, s)
    s = _RE_IMG.sub(_img_alt, s)
    s = _RE_LI.sub("\n- ", s)
    s = _RE_BLOCK.sub("\n", s)
    s = _RE_TAG.sub("", s)
    s = _html.unescape(s).translate(_INVISIBLE).translate(_QUOTES)
    lines = (_RE_SPACES.sub(" ", ln).strip() for ln in s.split("\n"))
    out: list[str] = []
    for ln in lines:
        if not ln or ln == "-":
            continue
        if out and out[-1] == KICKER:  # the tag ended up alone on its line
            out[-1] += ln
            continue
        out.append(ln)
    return "\n".join(out)


def _img_alt(m: re.Match[str]) -> str:
    alt = _RE_ALT.search(m.group(0))
    text = alt.group(2).strip() if alt else ""
    return f"\n[image: {text}]\n" if len(text) > 3 else " "


def is_kicker(line: str) -> bool:
    """``HANDS-ON``, ``DEEP LEARNING``, ``LLMs``, ``IN CASE YOU MISSED IT``…"""
    if not 2 <= len(line) <= 40 or len(line.split()) > 6:
        return False
    if line.startswith(("-", "[")) or line.endswith((".", ":", ",", ";", "?", "!")):
        return False
    letters = [c for c in line if c.isalpha()]
    if len(letters) < 2:
        return False
    return sum(c.isupper() for c in letters) / len(letters) >= 0.7


def _is_title(line: str) -> bool:
    return 6 <= len(line) <= 160 and any(c.isalpha() for c in line) and not is_kicker(line)


def split_sections(html: str) -> list[Section]:
    """Every boxed section between TODAY'S ISSUE and THAT'S A WRAP."""
    lines = html_to_text(html).split("\n")
    low = [ln.lstrip(KICKER).lower() for ln in lines]
    start = next((i + 1 for i, ln in enumerate(low) if ln == _START), 0)
    end = next((i for i in range(start, len(low)) if low[i] == _END), len(lines))
    body = lines[start:end]

    heads = [i for i in range(len(body) - 1) if body[i].startswith(KICKER)]
    if heads:
        body = [ln.lstrip(KICKER) for ln in body]
    else:
        heads = [i for i in range(len(body) - 1) if is_kicker(body[i]) and _is_title(body[i + 1])]
    if not heads:
        if not body:
            return []
        return [Section(kicker="", title=body[0], text=_clip("\n".join(body[1:])))]

    out: list[Section] = []
    for n, i in enumerate(heads):
        stop = heads[n + 1] if n + 1 < len(heads) else len(body)
        out.append(Section(kicker=body[i], title=body[i + 1],
                           text=_clip("\n".join(body[i + 2:stop]))))
    return out


def promo_reason(section: Section) -> str | None:
    hay = f"{section.kicker} {section.title}".lower()
    return next((m for m in PROMO_MARKERS if m in hay), None)


def content_sections(html: str) -> tuple[list[Section], list[tuple[Section, str]]]:
    """``(kept, [(skipped, reason)])``."""
    kept: list[Section] = []
    skipped: list[tuple[Section, str]] = []
    for sec in split_sections(html):
        reason = promo_reason(sec)
        if reason:
            skipped.append((sec, reason))
        elif sec.text.strip():
            kept.append(sec)
        else:
            skipped.append((sec, "empty"))
    return kept, skipped


def _clip(text: str) -> str:
    return text if len(text) <= MAX_SECTION_CHARS else text[:MAX_SECTION_CHARS] + "\n[…]"
