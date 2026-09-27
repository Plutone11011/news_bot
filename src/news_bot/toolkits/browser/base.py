from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class BrowserClient(Protocol):
    """Session-style page-aware browser toolkit. Holds one active page so scrapers
    can click tabs/comboboxes without re-fetching the whole DOM between list-pages.

    Used *only* by browser-based sources (Ministero Salute, etc.). Purely optional;
    API/RSS/LLM sources never see this interface.
    """

    async def goto(
        self,
        url: str,
        *,
        wait_until: str = "networkidle",
        wait_selector: str | None = None,
        timeout_ms: int = 30_000,
    ) -> None: ...

    async def click(self, selector: str, *, timeout_ms: int = 10_000) -> None: ...

    async def select_option(
        self, selector: str, value: str, *, timeout_ms: int = 5_000
    ) -> None: ...

    async def content_html(self) -> str: ...

    async def query_all_html(self, selector: str) -> list[str]: ...

    async def get_attribute(self, selector: str, attr: str) -> str | None: ...

    async def inner_text(self, selector: str) -> str | None: ...

    async def download_bytes(
        self, url: str, *, timeout_ms: int = 60_000
    ) -> bytes: ...

    async def close(self) -> None: ...
