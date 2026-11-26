"""Pure ranking / diffing logic. No I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from news_bot.sources.artificial_analysis.boards import Board, Item

SNAPSHOT_TOP = 20  # ranks remembered per board (for arrows)


@dataclass(frozen=True)
class Entry:
    rank: int
    id: str
    name: str
    creator: str | None
    value: float
    item: Item
    movement: str = ""  # "▲2", "▼1", "🆕", "↑" (entered top from below), "" (same / unknown)


@dataclass
class BoardResult:
    board: Board
    entries: list[Entry]  # full ranking (callers slice to top-N)
    prev_leader: tuple[str, str] | None = None  # (id, name) of yesterday's #1

    @property
    def leader_changed(self) -> bool:
        return bool(self.entries) and self.prev_leader is not None and (
            self.prev_leader[0] != self.entries[0].id
        )


@dataclass
class Digest:
    date: str
    tier: str
    boards: list[BoardResult]
    new_models: dict[str, list[Item]] = field(default_factory=dict)  # dataset → items
    has_baseline: bool = False


# ----------------------------------------------------------------------
def item_id(it: Item) -> str:
    return str(it.get("id") or it.get("slug") or item_label(it))


def item_label(it: Item) -> str:
    if it.get("name"):
        return str(it["name"])
    # Coding agents (Pro): agent + model label
    agent = _name_of(it.get("agent"))
    model = _name_of(it.get("model_label")) or _name_of(it.get("model"))
    if agent and model:
        return f"{agent} + {model}"
    return agent or model or str(it.get("slug") or it.get("id") or "?")


def item_creator(it: Item) -> str | None:
    for key in ("model_creator", "agent_creator"):
        n = _name_of(it.get(key))
        if n:
            return n
    creators = it.get("model_creators")
    if isinstance(creators, list) and creators:
        names = [n for n in (_name_of(c) for c in creators) if n]
        return ", ".join(names) or None
    return None


_VARIANT_SUFFIX = re.compile(r"\s*\([^()]*\)\s*$")


def variant_key(it: Item) -> tuple[str, str]:
    """(creator, base name) with the trailing "(Max, …)" variant tag removed.
    Slugs are unique per variant in the API, so they can't be used for this."""
    base = _VARIANT_SUFFIX.sub("", item_label(it)).strip().lower()
    return ((item_creator(it) or "").lower(), base)


def _name_of(v: Any) -> str | None:
    if isinstance(v, dict):
        v = v.get("name")
    return str(v) if v else None


# ----------------------------------------------------------------------
def rank(items: list[Item], board: Board) -> list[Entry]:
    """Rank ``items`` by ``board.metric``; items without a value are dropped.
    Ties keep API order (stable sort)."""
    scored: list[tuple[float, Item]] = []
    for it in items:
        if board.filter is not None and not board.filter(it):
            continue
        v = board.metric(it)
        if v is None:
            continue
        scored.append((v, it))
    scored.sort(key=lambda p: p[0], reverse=board.higher_is_better)
    if board.best_variant_only:
        seen: set[tuple[str, str]] = set()
        best: list[tuple[float, Item]] = []
        for v, it in scored:
            key = variant_key(it)
            if key not in seen:
                seen.add(key)
                best.append((v, it))
        scored = best
    return [
        Entry(rank=i, id=item_id(it), name=item_label(it), creator=item_creator(it),
              value=v, item=it)
        for i, (v, it) in enumerate(scored, start=1)
    ]


def movement(entry_rank: int, eid: str, prev_ranks: dict[str, int] | None,
             known_ids: set[str] | None) -> str:
    if prev_ranks is None:
        return ""
    if eid in prev_ranks:
        delta = prev_ranks[eid] - entry_rank
        if delta > 0:
            return f"▲{delta}"
        if delta < 0:
            return f"▼{-delta}"
        return ""
    if known_ids is not None and eid not in known_ids:
        return "🆕"
    return "↑"


def build_digest(
    datasets: dict[str, list[Item] | None],
    boards: list[Board],
    prev: dict[str, Any] | None,
    *,
    date: str,
    tier: str,
) -> Digest:
    """Rank every board whose dataset was fetched and annotate rank movements
    against ``prev`` (the snapshot from the last delivered run)."""
    prev_boards: dict[str, list[list[str]]] = (prev or {}).get("boards") or {}
    prev_known: dict[str, list[str]] = (prev or {}).get("known_ids") or {}

    results: list[BoardResult] = []
    for b in boards:
        items = datasets.get(b.dataset)
        if items is None:
            continue
        ranked = rank(items, b)
        prev_list = prev_boards.get(b.id)
        prev_ranks = (
            {pid: i for i, (pid, _name) in enumerate(prev_list, start=1)}
            if prev_list is not None else None
        )
        known = set(prev_known[b.dataset]) if b.dataset in prev_known else None
        annotated = [
            Entry(e.rank, e.id, e.name, e.creator, e.value, e.item,
                  movement(e.rank, e.id, prev_ranks, known))
            for e in ranked
        ]
        prev_leader = (prev_list[0][0], prev_list[0][1]) if prev_list else None
        results.append(BoardResult(b, annotated, prev_leader))

    new_models: dict[str, list[Item]] = {}
    for ds, items in datasets.items():
        if items is None or ds not in prev_known:
            continue
        known = set(prev_known[ds])
        fresh = [it for it in items if item_id(it) not in known]
        if fresh:
            new_models[ds] = fresh

    return Digest(date=date, tier=tier, boards=results, new_models=new_models,
                  has_baseline=bool(prev_known))


def snapshot(digest: Digest, datasets: dict[str, list[Item] | None],
             prev: dict[str, Any] | None) -> dict[str, Any]:
    """State persisted for tomorrow's diff. Datasets that failed to load keep
    their previous ids, so a transient outage doesn't flag everything as new."""
    prev_boards = dict((prev or {}).get("boards") or {})
    prev_known = dict((prev or {}).get("known_ids") or {})

    boards = dict(prev_boards)
    for br in digest.boards:
        boards[br.board.id] = [[e.id, e.name] for e in br.entries[:SNAPSHOT_TOP]]

    known = dict(prev_known)
    for ds, items in datasets.items():
        if items is not None:
            known[ds] = sorted({item_id(it) for it in items})

    return {"date": digest.date, "tier": digest.tier, "boards": boards, "known_ids": known}
