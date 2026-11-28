"""OpenRouter chat completions (free router by default) on top of :class:`HttpClient`."""
from __future__ import annotations

import asyncio
import json as _json
import logging
from typing import Any

from news_bot.toolkits.http_client import HttpClient

URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/free"

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class OpenRouterClient:
    def __init__(self, http: HttpClient, api_key: str, model: str = DEFAULT_MODEL, *,
                 reasoning: bool = True, attempts: int = 3, backoff_s: float = 2.0) -> None:
        self.http = http
        self.api_key = api_key
        self.model = model
        self.reasoning = reasoning
        self.attempts = attempts
        self.backoff_s = backoff_s

    async def complete(self, messages: list[dict[str, str]]) -> str:
        """Return the assistant text. Retries network errors, 429, 5xx and empty
        replies (free models drop out often); raises :class:`LLMError` after that."""
        payload: dict[str, Any] = {"model": self.model, "messages": messages}
        if self.reasoning:
            payload["reasoning"] = {"enabled": True}
        body = _json.dumps(payload).encode("utf-8")
        headers = {
            "authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
            "x-title": "news-bot",
        }
        problem = "no attempt made"
        for attempt in range(self.attempts):
            if attempt:
                await asyncio.sleep(self.backoff_s * attempt)
            try:
                resp = await self.http.arequest("POST", URL, headers=headers, body=body)
            except Exception as exc:  # noqa: BLE001
                problem = f"network error: {exc!r}"
                continue
            if resp.status == 429 or resp.status >= 500:
                problem = f"HTTP {resp.status}"
                continue
            try:
                data = resp.json()
            except ValueError:
                problem = f"HTTP {resp.status}: non-JSON body"
                continue
            if not resp.ok:
                raise LLMError(f"OpenRouter HTTP {resp.status}: {data.get('error')}")
            content = _content(data)
            if content:
                log.info("openrouter: model=%s", data.get("model"))
                return content
            problem = f"empty reply ({data.get('error') or 'no content'})"
        raise LLMError(f"OpenRouter failed after {self.attempts} attempts: {problem}")


def _content(data: dict[str, Any]) -> str:
    try:
        return (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
