from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from news_bot.config import Config
from news_bot.toolkits.http_client import HttpResponse

FIXTURES = Path(__file__).parent / "fixtures" / "aa"
AA_BASE = "https://artificialanalysis.ai/api/v2/"


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeHttp:
    """Serves AA fixtures by URL; records Telegram posts."""

    def __init__(self, *, tier: str = "free", overrides: dict[str, list[HttpResponse]] | None = None):
        self.tier = tier
        self.overrides = overrides or {}
        self.calls: list[str] = []
        self.telegram: list[dict[str, Any]] = []
        self.telegram_fail = False

    async def arequest(self, method: str, url: str, *, params=None, headers=None, body=None) -> HttpResponse:
        if params:
            url = url + "?" + "&".join(f"{k}={v}" for k, v in params.items())
        self.calls.append(url)
        if url.startswith("https://api.telegram.org/"):
            self.telegram.append(json.loads(body))
            if self.telegram_fail:
                return _json(400, {"ok": False, "description": "Bad Request: boom"})
            return _json(200, {"ok": True, "result": {"message_id": len(self.telegram)}})

        path = url.removeprefix(AA_BASE)
        if path in self.overrides and self.overrides[path]:
            return self.overrides[path].pop(0)
        hdrs = {"x-aa-tier": self.tier, "x-ratelimit-remaining": "80"}
        if path == "language/models/free":
            return _json(200, load_fixture("language-models-p1"), hdrs)
        if path == "language/models/free?page=2":
            return _json(200, load_fixture("language-models-p2"), hdrs)
        if path.startswith("media/") and path.endswith("/models/free"):
            name = path.removeprefix("media/").removesuffix("/models/free").replace("/", "-")
            return _json(200, load_fixture(name), hdrs)
        return _json(403, {"error": "forbidden"}, hdrs)


def _json(status: int, obj: Any, headers: dict[str, str] | None = None) -> HttpResponse:
    return HttpResponse(status=status, headers=headers or {}, body=json.dumps(obj).encode())


@pytest.fixture
def cfg() -> Config:
    return Config(telegram_bot_token="TOKEN", telegram_chat_id=42, run_secret="s",
                  aa_api_key="test-key", aa_top_n=5)


@pytest.fixture
def http() -> FakeHttp:
    return FakeHttp()
