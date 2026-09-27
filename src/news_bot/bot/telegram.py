from __future__ import annotations

import asyncio
import json as _json
import os
from dataclasses import dataclass
from typing import IO, Any

from news_bot.config import Config
from news_bot.utils.multipart import encode_multipart


@dataclass
class TelegramResponse:
    ok: bool
    result: Any = None
    description: str | None = None


class TelegramClient:
    """Minimal, hand-coded Telegram Bot HTTP client. No websocket polling.

    * Workers mode:   ``from js import fetch`` (autodetected).
    * CPython mode:   ``aiohttp.ClientSession`` (dev extra).
    """

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.base = cfg.telegram_api_base
        self._backend = _detect_backend()
        self._session: Any = None
        self._init_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Internal HTTP
    # ------------------------------------------------------------------
    async def _ensure_session(self) -> None:
        async with self._init_lock:
            if self._session is not None:
                return
            if self._backend == "workers":
                return None
            import aiohttp  # local/dev only

            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=60),
                headers={"user-agent": "news-bot/0.1 (aiohttp-telegram)"},
            )
            return None

    async def _post_json(self, method: str, payload: dict[str, Any]) -> TelegramResponse:
        await self._ensure_session()
        url = f"{self.base}/{method}"
        body = _json.dumps(payload).encode("utf-8")
        headers = {"content-type": "application/json; charset=utf-8"}
        raw = await self._do_post(url, body, headers)
        data = _json.loads(raw)
        return TelegramResponse(ok=bool(data.get("ok", False)),
                                result=data.get("result"),
                                description=data.get("description"))

    async def _post_multipart(
        self,
        method: str,
        fields: dict[str, Any],
        files: list[tuple[str, str, bytes | str, str]],
    ) -> TelegramResponse:
        await self._ensure_session()
        url = f"{self.base}/{method}"
        body, content_type = encode_multipart(fields, files)
        raw = await self._do_post(url, body, {"content-type": content_type})
        data = _json.loads(raw)
        return TelegramResponse(ok=bool(data.get("ok", False)),
                                result=data.get("result"),
                                description=data.get("description"))

    async def _do_post(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        # 3-attempt retry with jitter for transient 429/5xx
        last: Exception | None = None
        for attempt in range(3):
            try:
                if self._backend == "workers":
                    return await self._workers_fetch(url, body, headers)
                return await self._aiohttp_post(url, body, headers)
            except Exception as exc:  # noqa: BLE001
                last = exc
                await asyncio.sleep(0.4 * (attempt + 1) + 0.1)
        assert last is not None
        raise last

    async def _workers_fetch(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        from js import fetch, Headers  # type: ignore[attr-defined]

        hdrs = Headers.new()
        for k, v in headers.items():
            hdrs.append(k, v)
        resp = await fetch(url, {"method": "POST", "headers": hdrs, "body": body})
        if not resp.ok:
            raise RuntimeError(f"Telegram {resp.status} {url}")
        buf = await resp.arrayBuffer()
        return bytes(buf.to_py())

    async def _aiohttp_post(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        assert self._session is not None
        async with self._session.post(url, data=body, headers=headers) as r:
            return await r.read()

    async def close(self) -> None:
        if self._session is not None:
            try:
                await self._session.close()
            except Exception:
                pass
            self._session = None

    # ------------------------------------------------------------------
    # Public Telegram Bot API
    # ------------------------------------------------------------------
    async def send_message(self, chat_id: int | str, text: str, parse_mode: str = "HTML") -> TelegramResponse:
        from news_bot.bot.formatter import split_for_telegram

        last = TelegramResponse(ok=False)
        for chunk in split_for_telegram(text):
            last = await self._post_json(
                "sendMessage",
                {"chat_id": chat_id, "text": chunk, "parse_mode": parse_mode,
                 "disable_web_page_preview": True},
            )
            await asyncio.sleep(0.05)
        return last

    async def send_photo(
        self,
        chat_id: int | str,
        photo: IO[bytes] | bytes | str,
        filename: str,
        caption: str | None = None,
        parse_mode: str = "HTML",
    ) -> TelegramResponse:
        return (await self._send_files(
            "sendPhoto", chat_id, [("photo", filename, photo, "image/jpeg")],
            caption=caption, parse_mode=parse_mode,
        ))[0]

    async def send_media_group(
        self,
        chat_id: int | str,
        photos: list[tuple[IO[bytes] | bytes | str, str]],
        caption: str | None = None,
        parse_mode: str = "HTML",
    ) -> list[TelegramResponse]:
        files: list[tuple[str, str, bytes | str, str]] = []
        media: list[dict[str, Any]] = []
        for idx, (data, filename) in enumerate(photos):
            attach_key = f"photo{idx}"
            mime = _guess_mime(filename)
            files.append((attach_key, filename, data, mime))
            item: dict[str, Any] = {"type": "photo", "media": f"attach://{attach_key}"}
            if caption is not None and idx == 0:
                item["caption"] = caption
                item["parse_mode"] = parse_mode
            media.append(item)
        return await self._send_files("sendMediaGroup", chat_id, files,
                                       extra_fields={"media": _json.dumps(media)})

    async def send_document(
        self,
        chat_id: int | str,
        document: IO[bytes] | bytes | str,
        filename: str,
        caption: str | None = None,
        parse_mode: str = "HTML",
    ) -> TelegramResponse:
        return (await self._send_files(
            "sendDocument", chat_id,
            [("document", filename, document, _guess_mime(filename))],
            caption=caption, parse_mode=parse_mode,
        ))[0]

    # ------------------------------------------------------------------
    async def _send_files(
        self,
        method: str,
        chat_id: int | str,
        files: list[tuple[str, str, IO[bytes] | bytes | str, str]],
        *,
        caption: str | None = None,
        parse_mode: str = "HTML",
        extra_fields: dict[str, Any] | None = None,
    ) -> list[TelegramResponse]:
        fields: dict[str, Any] = {"chat_id": chat_id}
        if caption is not None:
            fields["caption"] = caption
            fields["parse_mode"] = parse_mode
        if extra_fields:
            fields.update(extra_fields)

        normalized: list[tuple[str, str, bytes | str, str]] = []
        for (field, filename, src, mime) in files:
            if isinstance(src, (bytes, bytearray, memoryview, str)):
                normalized.append((field, filename, bytes(src) if not isinstance(src, str) else src, mime))
            else:
                # file-like: read it (CLI NamedTemporaryFile already seeks to 0)
                try:
                    normalized.append((field, filename, src.read(), mime))
                except Exception as exc:
                    raise TypeError(f"Unsupported file object for {field}: {exc!r}") from exc

        resp = await self._post_multipart(method, fields, normalized)
        # sendMediaGroup returns a list; wrap others into a list too for consistent API
        if isinstance(resp.result, list):
            return [TelegramResponse(ok=resp.ok, result=r) for r in resp.result]
        return [resp]


def _detect_backend() -> str:
    # Best-effort detection: Workers runtime has 'js' importable via Pyodide
    if os.environ.get("PYODIDE") or os.environ.get("CF_WORKERS_RUNTIME"):
        return "workers"
    try:
        from js import fetch as _f  # noqa: F401
        return "workers"
    except Exception:
        return "cpython"


def _guess_mime(filename: str) -> str:
    low = filename.lower()
    if low.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if low.endswith(".png"):
        return "image/png"
    if low.endswith(".webp"):
        return "image/webp"
    if low.endswith(".gif"):
        return "image/gif"
    if low.endswith(".pdf"):
        return "application/pdf"
    return "application/octet-stream"
