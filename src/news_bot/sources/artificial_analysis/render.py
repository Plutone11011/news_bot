"""Digest → Telegram HTML posts. Pure functions, English copy."""
from __future__ import annotations

from datetime import date as _date

from news_bot.bot.html import TELEGRAM_MAX_CHARS, esc
from news_bot.sources.artificial_analysis.boards import GROUPS
from news_bot.sources.artificial_analysis.digest import BoardResult, Digest, Entry, item_label

FOOTER = 'Data: <a href="https://artificialanalysis.ai">Artificial Analysis</a>'
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
MAX_NEW_LISTED = 8

DATASET_LABELS: dict[str, str] = {
    "llm": "LLM",
    "decision": "decision model",
    "coding-agents": "coding agent",
    "text-to-image": "text-to-image",
    "image-editing": "image-editing",
    "text-to-video": "text-to-video",
    "image-to-video": "image-to-video",
    "text-to-video-audio": "text-to-video+audio",
    "image-to-video-audio": "image-to-video+audio",
    "text-to-speech": "TTS",
    "speech-to-speech": "speech-to-speech",
    "speech-to-text": "STT",
    "music-instrumental": "music (instrumental)",
    "music-with-vocals": "music (vocals)",
}


def render(digest: Digest, top_n: int = 5) -> list[str]:
    """One header post + one post per non-empty group."""
    posts = [render_header(digest)]
    for group in GROUPS:
        boards = [b for b in digest.boards if b.board.group == group.id and b.entries]
        if not boards:
            continue
        posts.append(_fit(render_group(group.title, boards, top_n)))
    return posts


# ----------------------------------------------------------------------
def render_header(d: Digest) -> str:
    day = _date.fromisoformat(d.date).strftime("%a %d %b %Y")
    lines = [f"📊 <b>AI leaderboards</b> — {esc(day)}"]

    if not d.has_baseline:
        lines.append("First snapshot: rank changes start appearing from the next digest.")
    else:
        if d.new_models:
            lines.append("")
            lines.append("🆕 <b>New models tracked</b>")
            for ds, items in d.new_models.items():
                label = DATASET_LABELS.get(ds, ds)
                names = ", ".join(esc(item_label(it)) for it in items[:MAX_NEW_LISTED])
                more = f" +{len(items) - MAX_NEW_LISTED} more" if len(items) > MAX_NEW_LISTED else ""
                lines.append(f"• {len(items)} {esc(label)}: {names}{more}")

        changed = [b for b in d.boards if b.leader_changed and b.board.style == "list"]
        if changed:
            lines.append("")
            lines.append("👑 <b>New #1</b>")
            for b in changed:
                prev_name = b.prev_leader[1] if b.prev_leader else "?"
                lines.append(
                    f"• {esc(b.board.title)}: <b>{esc(b.entries[0].name)}</b> "
                    f"(was {esc(prev_name)})"
                )
        if not d.new_models and not changed:
            lines.append("No new models or leadership changes since the last digest.")

    if d.tier.lower() == "free":
        lines.append("")
        lines.append("<i>Free API tier: Decision, Coding Agents and Open-weights boards need Pro.</i>")
    lines.append("")
    lines.append(FOOTER)
    return _fit("\n".join(lines))


def render_group(title: str, boards: list[BoardResult], top_n: int) -> str:
    lines = [f"<b>{esc(title)}</b>"]
    leaders = [b for b in boards if b.board.style == "leader"]
    for b in boards:
        if b.board.style != "list":
            continue
        lines.append("")
        lines.append(f"<u>{esc(b.board.title)}</u>")
        lines.extend(_entry_lines(b, e) for e in b.entries[:top_n])
    if leaders:
        lines.append("")
        lines.append("<u>Domain leaders</u>")
        for b in leaders:
            e = b.entries[0]
            lines.append(f"• {esc(b.board.title)}: <b>{esc(e.name)}</b> {esc(b.board.fmt(e.value))}")
    lines.append("")
    lines.append(FOOTER)
    return "\n".join(lines)


def _entry_lines(b: BoardResult, e: Entry) -> str:
    badge = MEDALS.get(e.rank, f"{e.rank}.")
    move = f" {e.movement}" if e.movement else ""
    head = f"{badge} <b>{esc(e.name)}</b> — {esc(b.board.fmt(e.value))}{move}"
    sub_bits: list[str] = []
    if e.creator and e.creator.lower() not in e.name.lower():
        sub_bits.append(e.creator)
    if b.board.details is not None:
        extra = b.board.details(e.item)
        if extra:
            sub_bits.append(extra)
    if not sub_bits:
        return head
    return f"{head}\n    <i>{esc(' · '.join(sub_bits))}</i>"


def _fit(text: str) -> str:
    """Hard cap; render_group output is line-based so the Telegram client's own
    splitter can also cope, but keep each digest post a single message."""
    if len(text) <= TELEGRAM_MAX_CHARS:
        return text
    body, _, _ = text[: TELEGRAM_MAX_CHARS - len(FOOTER) - 10].rpartition("\n")
    return f"{body}\n…\n{FOOTER}"
