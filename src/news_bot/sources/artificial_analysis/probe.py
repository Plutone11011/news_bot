"""``news-bot aa-probe``: hit every endpoint once and dump raw JSON for inspection."""
from __future__ import annotations

import json
from pathlib import Path

from news_bot.sources.artificial_analysis.client import AAClient

FREE_PATHS: dict[str, str] = {
    "language-models": "language/models/free",
    "text-to-image": "media/text-to-image/models/free",
    "image-editing": "media/image-editing/models/free",
    "text-to-video": "media/text-to-video/models/free",
    "image-to-video": "media/image-to-video/models/free",
    "text-to-video-audio": "media/text-to-video-audio/models/free",
    "image-to-video-audio": "media/image-to-video-audio/models/free",
    "text-to-speech": "media/text-to-speech/models/free",
    "speech-to-speech": "media/speech-to-speech/models/free",
    "speech-to-text": "media/speech-to-text/models/free",
    "music-instrumental": "media/music/instrumental/models/free",
    "music-with-vocals": "media/music/with-vocals/models/free",
}

PRO_PATHS: dict[str, str] = {
    "decision": "language/decision",
    "coding-agents": "language/agents/coding",
}


async def probe(client: AAClient, out_dir: Path, include_pro: bool = False) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    paths = dict(FREE_PATHS)
    if include_pro:
        paths.update(PRO_PATHS)
    for name, path in paths.items():
        try:
            data = await client.get(path)
        except Exception as exc:  # noqa: BLE001
            lines.append(f"✗ {name:<22} {path}: {exc}")
            continue
        if data is None:
            lines.append(f"– {name:<22} {path}: not available on this tier")
            continue
        (out_dir / f"{name}.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        items = data.get("data") or []
        keys = sorted(items[0].keys()) if items else []
        lines.append(f"✓ {name:<22} {len(items):>3} items  keys={keys}")
    lines.append(
        f"tier={client.tier} requests={client.requests_made} "
        f"rate_limit_remaining={client.rate_limit_remaining}"
    )
    return lines
