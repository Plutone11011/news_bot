"""Read-only Gmail API client (OAuth refresh token) on top of :class:`HttpClient`."""
from __future__ import annotations

import asyncio
import base64
import json as _json
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from news_bot.toolkits.http_client import HttpClient, HttpResponse

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class GmailError(RuntimeError):
    pass


@dataclass(frozen=True)
class GmailMessage:
    id: str
    subject: str
    date: str  # YYYY-MM-DD (UTC)
    html: str
    from_name: str = ""  # display name of the From header

    @property
    def url(self) -> str:
        return gmail_url(self.id)


def gmail_url(msg_id: str) -> str:
    return f"https://mail.google.com/mail/u/0/#all/{msg_id}"


class GmailClient:
    def __init__(self, http: HttpClient, client_id: str, client_secret: str,
                 refresh_token: str) -> None:
        self.http = http
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self._token: str | None = None

    async def access_token(self) -> str:
        if self._token is None:
            data = await _token_request(self.http, {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            })
            self._token = str(data["access_token"])
        return self._token

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        headers = {"authorization": f"Bearer {await self.access_token()}"}
        resp = await _request(self.http, "GET", f"{API}/{path}", params=params, headers=headers)
        if not resp.ok:
            raise GmailError(f"Gmail {path}: HTTP {resp.status} {resp.body[:300]!r}")
        return resp.json()

    async def list_ids(self, query: str, max_results: int = 10) -> list[str]:
        """Message ids matching ``query``, newest first."""
        data = await self._get("messages", {"q": query, "maxResults": max_results})
        return [m["id"] for m in data.get("messages") or []]

    async def get_message(self, msg_id: str) -> GmailMessage:
        data = await self._get(f"messages/{msg_id}", {"format": "full"})
        payload = data.get("payload") or {}
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers") or []}
        body = _find_part(payload, "text/html") or _find_part(payload, "text/plain") or ""
        ts = int(data.get("internalDate") or 0) / 1000
        return GmailMessage(
            id=msg_id,
            subject=headers.get("subject", ""),
            date=datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else "",
            html=body,
            from_name=headers.get("from", "").partition("<")[0].strip(' "'),
        )


def _find_part(part: dict[str, Any], mime: str) -> str | None:
    if part.get("mimeType") == mime and (part.get("body") or {}).get("data"):
        return _b64url(part["body"]["data"])
    for sub in part.get("parts") or []:
        found = _find_part(sub, mime)
        if found is not None:
            return found
    return None


def _b64url(data: str) -> str:
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    return raw.decode("utf-8", errors="replace")


# ----------------------------------------------------------------------
# One-time OAuth consent (CLI `gmail-auth`)
# ----------------------------------------------------------------------
def auth_url(client_id: str, redirect_uri: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # always hand back a refresh token
    })


async def exchange_code(http: HttpClient, client_id: str, client_secret: str, code: str,
                        redirect_uri: str) -> dict[str, Any]:
    return await _token_request(http, {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    })


async def _token_request(http: HttpClient, fields: dict[str, str]) -> dict[str, Any]:
    resp = await _request(
        http, "POST", TOKEN_URL,
        headers={"content-type": "application/x-www-form-urlencoded"},
        body=urllib.parse.urlencode(fields).encode(),
    )
    try:
        data = _json.loads(resp.body)
    except ValueError:
        data = {}
    if not resp.ok or "access_token" not in data:
        hint = ""
        if data.get("error") == "invalid_grant":
            hint = (" (refresh token revoked or expired: an OAuth app left in 'Testing' "
                    "mode expires tokens after 7 days; rerun `news-bot gmail-auth`)")
        raise GmailError(f"Google token request failed: HTTP {resp.status} "
                         f"{data.get('error') or resp.body[:200]!r}{hint}")
    return data


async def _request(http: HttpClient, method: str, url: str, *, attempts: int = 3,
                   **kw: Any) -> HttpResponse:
    """Google occasionally answers 500 ``internal_failure`` / 503: retry those."""
    resp: HttpResponse | None = None
    for attempt in range(attempts):
        if attempt:
            await asyncio.sleep(attempt)
        try:
            resp = await http.arequest(method, url, **kw)
        except Exception:  # noqa: BLE001
            if attempt == attempts - 1:
                raise
            continue
        if resp.status != 429 and resp.status < 500:
            break
    assert resp is not None
    return resp
