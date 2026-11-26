"""Declarative leaderboard definitions.

A *dataset* is one API payload (``llm``, ``text-to-image``, …). A *board* ranks
one dataset by one metric. Pro-only datasets/boards are skipped automatically
while the key is on the free tier.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

Item = dict[str, Any]

# ----------------------------------------------------------------------
# Datasets → API path (free tier unless ``pro``)
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Dataset:
    id: str
    path: str
    paginated: bool = False
    requires_pro: bool = False


MEDIA_DATASETS: tuple[Dataset, ...] = tuple(
    Dataset(cat.replace("/", "-"), f"media/{cat}/models/free")
    for cat in (
        "text-to-image",
        "image-editing",
        "text-to-video",
        "image-to-video",
        "text-to-video-audio",
        "image-to-video-audio",
        "text-to-speech",
        "speech-to-speech",
        "speech-to-text",
        "music/instrumental",
        "music/with-vocals",
    )
)
LLM_FREE = Dataset("llm", "language/models/free", paginated=True)
LLM_PRO = Dataset("llm", "language/models", paginated=True, requires_pro=True)
PRO_DATASETS: tuple[Dataset, ...] = (
    Dataset("decision", "language/decision", paginated=True, requires_pro=True),
    Dataset("coding-agents", "language/agents/coding", paginated=True, requires_pro=True),
)


# ----------------------------------------------------------------------
# Field accessors / formatters
# ----------------------------------------------------------------------
def _get(item: Item, *path: str) -> Any:
    cur: Any = item
    for p in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def evaluation(key: str) -> Callable[[Item], float | None]:
    return lambda it: _num(_get(it, "evaluations", key))


def field(*path: str) -> Callable[[Item], float | None]:
    return lambda it: _num(_get(it, *path))


def fmt_score(v: float) -> str:
    return f"{v:.1f}"


def fmt_int(v: float) -> str:
    return f"{v:.0f}"


def fmt_pct(v: float) -> str:
    return f"{v * 100:.0f}%" if v <= 1 else f"{v:.0f}%"


def fmt_wer(v: float) -> str:
    return f"{v * 100:.1f}% WER" if v <= 1 else f"{v:.1f} WER"


def _money(v: float | None) -> str | None:
    if v is None:
        return None
    return f"${v:g}"


def llm_details(it: Item) -> str:
    bits: list[str] = []
    pin, pout = _num(_get(it, "pricing", "price_1m_input_tokens")), _num(
        _get(it, "pricing", "price_1m_output_tokens")
    )
    if pin is not None or pout is not None:
        bits.append(f"{_money(pin) or '?'} / {_money(pout) or '?'} per 1M")
    tps = _num(_get(it, "performance_v3", "mean_output_tokens_per_second"))
    if tps:
        bits.append(f"{tps:.0f} tok/s")
    return " · ".join(bits)


def elo_details(it: Item) -> str:
    ci = _num(it.get("ci_95"))
    return f"±{ci:.0f}" if ci is not None else ""


def s2s_details(it: Item) -> str:
    bits = []
    for key, label in (("fdb_score", "FDB"), ("tau_voice_score", "τ-voice")):
        v = _num(it.get(key))
        if v is not None:
            bits.append(f"{label} {fmt_pct(v)}")
    return " · ".join(bits)


def param_billions(it: Item) -> float | None:
    """``parameters.total`` (Pro). Accepts billions or a raw count."""
    raw = _get(it, "parameters", "total")
    if isinstance(raw, dict):
        raw = raw.get("value")
    v = _num(raw)
    if v is None:
        return None
    return v / 1e9 if v > 1e5 else v


def is_open_weights(it: Item) -> bool:
    return bool(_get(it, "licensing", "is_open_weights"))


def size_filter(lo: float, hi: float) -> Callable[[Item], bool]:
    def _f(it: Item) -> bool:
        b = param_billions(it)
        return is_open_weights(it) and b is not None and lo <= b < hi

    return _f


# ----------------------------------------------------------------------
# Boards
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class Board:
    id: str
    title: str
    group: str
    dataset: str
    metric: Callable[[Item], float | None]
    fmt: Callable[[float], str] = fmt_score
    higher_is_better: bool = True
    details: Callable[[Item], str] | None = None
    filter: Callable[[Item], bool] | None = None
    style: str = "list"  # "list" = top-N with arrows, "leader" = one-line #1
    requires_pro: bool = False
    # Keep only the best-scoring variant of each model, e.g. one of
    # "GPT-6 Astra (Max)" / "GPT-6 Astra (Xhigh)".
    best_variant_only: bool = False


@dataclass(frozen=True)
class Group:
    id: str
    title: str


GROUPS: tuple[Group, ...] = (
    Group("llm", "🧠 Language models"),
    Group("agents", "🤖 Agents & decisions"),
    Group("open", "🔓 Open-weights models by size"),
    Group("image", "🎨 Image"),
    Group("video", "🎬 Video"),
    Group("speech", "🗣️ Speech"),
    Group("music", "🎵 Music"),
)

_DOMAINS = (
    ("finance_and_accounting", "Finance"),
    ("legal", "Legal"),
    ("healthcare_and_medical", "Healthcare"),
    ("engineering", "Engineering"),
    ("economics", "Economics"),
    ("strategy_and_ops", "Strategy & Ops"),
)

_SIZES = (
    ("tiny", "Tiny (<4B)", 0.0, 4.0),
    ("small", "Small (4–40B)", 4.0, 40.0),
    ("medium", "Medium (40–150B)", 40.0, 150.0),
    ("large", "Large (>150B)", 150.0, float("inf")),
)


def _elo(bid: str, title: str, group: str) -> Board:
    return Board(bid, title, group, bid, field("elo"), fmt_int, details=elo_details)


BOARDS: tuple[Board, ...] = (
    # --- LLMs ---------------------------------------------------------
    Board("llm-intelligence", "Intelligence Index", "llm", "llm",
          evaluation("artificial_analysis_intelligence_index"), details=llm_details,
          best_variant_only=True),
    *(
        Board(f"llm-{key}", label, "llm", "llm",
              evaluation(f"artificial_analysis_{key}_index"), style="leader")
        for key, label in _DOMAINS
    ),
    # --- Pro: agents & decisions --------------------------------------
    Board("decision", "Decision Index", "agents", "decision",
          field("decision_index"), requires_pro=True),
    Board("coding-agents", "Coding Agents Index", "agents", "coding-agents",
          field("coding_agent_index"), requires_pro=True),
    # --- Pro: open weights by size ------------------------------------
    *(
        Board(f"open-{key}", label, "open", "llm",
              evaluation("artificial_analysis_intelligence_index"),
              filter=size_filter(lo, hi), details=llm_details, requires_pro=True,
              best_variant_only=True)
        for key, label, lo, hi in _SIZES
    ),
    # --- Media --------------------------------------------------------
    _elo("text-to-image", "Text to Image", "image"),
    _elo("image-editing", "Image Editing", "image"),
    _elo("text-to-video", "Text to Video", "video"),
    _elo("image-to-video", "Image to Video", "video"),
    _elo("text-to-video-audio", "Text to Video + Audio", "video"),
    _elo("image-to-video-audio", "Image to Video + Audio", "video"),
    _elo("text-to-speech", "Text to Speech", "speech"),
    Board("speech-to-text", "Speech to Text (AA-WER, lower is better)", "speech",
          "speech-to-text", field("aa_wer_index"), fmt_wer, higher_is_better=False),
    Board("speech-to-speech", "Speech to Speech (Big Bench Audio)", "speech",
          "speech-to-speech", field("bba_score"), fmt_pct, details=s2s_details),
    _elo("music-instrumental", "Music · Instrumental", "music"),
    _elo("music-with-vocals", "Music · With vocals", "music"),
)
