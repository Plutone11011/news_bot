from __future__ import annotations

import asyncio
import json as _json
from dataclasses import dataclass
from typing import Any

from news_bot.bot.html import split_for_telegram
from news_bot.config import Config
from news_bot.toolkits.http_client import HttpClient, HttpResponse
from news_bot.utils.multipart import encode_multipart


@dataclass
class TelegramResponse:
    ok: bool
    result: Any = None
    description: str | None = None


class TelegramClient:
    """Minimal Telegram Bot API client on top of :class:`HttpClient`
    (aiohttp locally, ``js.fetch`` on Workers)."""

    def __init__(self, cfg: Config, http: HttpClient) -> None:
        self.cfg = cfg
        self.base = cfg.telegram_api_base
        self.http = http

    # ------------------------------------------------------------------
    # Public Telegram Bot API
    # ------------------------------------------------------------------
    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        parse_mode: str = "HTML",
        disable_preview: bool = True,
    ) -> TelegramResponse:
        last = TelegramResponse(ok=False)
        for chunk in split_for_telegram(text):
            last = await self._post_json(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": parse_mode,
                    "link_preview_options": {"is_disabled": disable_preview},
                },
            )
            if not last.ok:
                return last
            await asyncio.sleep(0.05)
        return last

    async def send_document(
        self,
        chat_id: int | str,
        document: bytes,
        filename: str,
        mime: str = "application/octet-stream",
        caption: str | None = None,
        parse_mode: str = "HTML",
    ) -> TelegramResponse:
        fields: dict[str, Any] = {"chat_id": chat_id}
        if caption is not None:
            fields["caption"] = caption
            fields["parse_mode"] = parse_mode
        body, ctype = encode_multipart(fields, [("document", filename, document, mime)])
        return await self._post("sendDocument", body, {"content-type": ctype})

    # ------------------------------------------------------------------
    # Internal HTTP
    # ------------------------------------------------------------------
    async def _post_json(self, method: str, payload: dict[str, Any]) -> TelegramResponse:
        body = _json.dumps(payload).encode("utf-8")
        return await self._post(
            method, body, {"content-type": "application/json; charset=utf-8"}
        )

    async def _post(self, method: str, body: bytes, headers: dict[str, str]) -> TelegramResponse:
        """POST with up to 3 attempts on network errors, 429 and 5xx."""
        if not self.cfg.telegram_bot_token or not self.cfg.telegram_chat_id:
            raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are not configured")
        url = f"{self.base}/{method}"
        last_exc: Exception | None = None
        resp: HttpResponse | None = None
        for attempt in range(3):
            try:
                resp = await self.http.arequest("POST", url, headers=headers, body=body)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            if resp.status == 429 or resp.status >= 500:
                await asyncio.sleep(_retry_after(resp, default=0.5 * (attempt + 1)))
                continue
            break
        if resp is None:
            assert last_exc is not None
            raise last_exc
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            return TelegramResponse(ok=False, description=f"HTTP {resp.status}")
        return TelegramResponse(
            ok=bool(data.get("ok", False)),
            result=data.get("result"),
            description=data.get("description"),
        )

    async def close(self) -> None:
        """The underlying HttpClient is owned (and closed) by the caller."""
        return None


def _retry_after(resp: HttpResponse, default: float) -> float:
    try:
        data = resp.json()
        ra = data.get("parameters", {}).get("retry_after")
        if ra is not None:
            return min(float(ra), 30.0)
    except Exception:  # noqa: BLE001
        pass
    return default
