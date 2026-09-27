from __future__ import annotations

import secrets
from typing import Any

BOUNDARY_PREFIX = "----NewsBotBoundary"
CRLF = b"\r\n"


def encode_multipart(
    fields: dict[str, Any],
    files: list[tuple[str, str, bytes | str, str]],
) -> tuple[bytes, str]:
    """Build a ``multipart/form-data`` body.

    ``fields``: form name → stringable value.
    ``files``: list of (form_name, filename, data, mime). ``data`` may be
    ``bytes`` (content) or ``str`` (path on disk — only used in CLI mode).
    Returns ``(body_bytes, content_type_header_value)``.
    """
    boundary = (BOUNDARY_PREFIX + secrets.token_hex(8)).encode("ascii")

    def _part_headers(name: str, filename: str | None, mime: str | None) -> bytes:
        disp = f'Content-Disposition: form-data; name="{_esc(name)}"'
        if filename is not None:
            disp += f'; filename="{_esc(filename)}"'
        lines: list[bytes] = [disp.encode("utf-8")]
        if mime:
            lines.append(f"Content-Type: {mime}".encode("utf-8"))
        return b"--" + boundary + CRLF + CRLF.join(lines) + CRLF + CRLF

    out: bytearray = bytearray()

    for name, value in fields.items():
        if value is None:
            continue
        out += _part_headers(name, None, None)
        out += str(value).encode("utf-8")
        out += CRLF

    for (fname, filename, data, mime) in files:
        out += _part_headers(fname, filename or fname, mime or None)
        if isinstance(data, (bytes, bytearray, memoryview)):
            out += bytes(data)
        elif isinstance(data, str):
            # assume filesystem path (CLI mode only)
            with open(data, "rb") as fh:
                out += fh.read()
        else:
            raise TypeError(f"Unsupported file data type: {type(data).__name__}")
        out += CRLF

    out += b"--" + boundary + b"--" + CRLF
    ctype = f"multipart/form-data; boundary={boundary.decode('ascii')}"
    return bytes(out), ctype


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')
