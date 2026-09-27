from __future__ import annotations

import asyncio
import io
import os
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable

from news_bot.sources.base import Attachment

DownloadFn = Callable[[str], Awaitable[bytes]]


def running_on_workers() -> bool:
    """Best-effort detection of Cloudflare Workers Pyodide runtime.

    Also returns True if ``CF_WORKERS_RUNTIME=1`` env var is set (convenient for tests)."""
    if os.environ.get("CF_WORKERS_RUNTIME"):
        return True
    if "pyodide" in sys.modules:
        return True
    try:
        from js import fetch as _f  # type: ignore  # noqa: F401
        return True
    except Exception:
        return False


@asynccontextmanager
async def temp_attachment(download: DownloadFn, att: Attachment) -> AsyncIterator[io.BytesIO] | AsyncIterator[tempfile._TemporaryFileWrapper]:  # type: ignore[valid-type]
    """Per-user-spec lifecycle: download attachment bytes → hand to caller (to send to Telegram)
    → IMMEDIATELY discard on context exit.

    On Workers (Pyodide):   everything lives in a single ``io.BytesIO`` buffer which is
                            ``close()``d + dereferenced before the context manager returns.
    On CPython (CLI/tests): a ``NamedTemporaryFile(delete=True)`` is used; file is guaranteed
                            deleted the instant the ``with`` block exits.
    """
    data = await download(att.url)
    if running_on_workers():
        buf = io.BytesIO(data)
        try:
            buf.seek(0)
            yield buf
        finally:
            try:
                buf.close()
            except Exception:
                pass
            del buf
    else:
        suffix = Path(att.url).suffix or Path(att.name).suffix or ".bin"
        tmp = tempfile.NamedTemporaryFile(delete=True, suffix=suffix)
        try:
            tmp.write(data)
            tmp.flush()
            tmp.seek(0)
            yield tmp
        finally:
            try:
                tmp.close()
            except Exception:
                pass


@asynccontextmanager
async def temp_attachments(
    download: DownloadFn,
    atts: list[Attachment],
    *,
    max_parallel: int = 3,
) -> AsyncIterator[list[object]]:
    """Like :func:`temp_attachment` but for multiple attachments in parallel.

    All yielded file-objects are closed/deleted on context exit — even if the caller
    raises mid-iteration."""
    if not atts:
        yield []
        return

    datas: list[bytes | None] = [None] * len(atts)
    sem = asyncio.Semaphore(max_parallel)

    async def _dl(idx: int, a: Attachment) -> None:
        async with sem:
            datas[idx] = await download(a.url)

    await asyncio.gather(*[_dl(i, a) for i, a in enumerate(atts)])

    files: list[object] = []
    try:
        for data, att in zip(datas, atts):
            assert data is not None
            if running_on_workers():
                buf = io.BytesIO(data)
                buf.seek(0)
                files.append(buf)
            else:
                suffix = Path(att.url).suffix or Path(att.name).suffix or ".bin"
                tmp = tempfile.NamedTemporaryFile(delete=True, suffix=suffix)
                tmp.write(data)
                tmp.flush()
                tmp.seek(0)
                files.append(tmp)
        yield files
    finally:
        for f in files:
            try:
                close = getattr(f, "close", None)
                if callable(close):
                    close()
            except Exception:
                pass
