"""The HTTP edge (SPEC §8, W14 서비스 계약): how big a request may be, and the headers every answer carries.

* :class:`BodyLimit` -- a request body over ``max_bytes`` (64 KiB; every API body is a few hundred bytes) gets 413
  ``PAYLOAD_TOO_LARGE`` before anything parses it: at once when its ``Content-Length`` says so, else as soon as the
  streamed body passes the limit (the body is read here, never more than ``max_bytes + 1`` bytes, and handed on).
* :class:`SecurityHeaders` -- every answer gets ``Cache-Control`` (``no-store`` for ``/api/*``, ``no-cache`` for the
  static UI), ``X-Content-Type-Options: nosniff``, ``Referrer-Policy: no-referrer`` and ``X-Frame-Options: DENY``,
  and every answer except the Swagger UI pages (``/api/docs*``) and ``/api/openapi.json`` the Content-Security-Policy
  of :func:`content_security_policy`: scripts only from the app itself plus the inline script(s) of
  ``web/index.html``, each admitted by its sha256, computed when the app starts (:func:`inline_script_hashes`) -- so
  the policy follows the page without a hand-copied hash, and any other inline script, ``eval`` or inline event
  handler is refused by the browser.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

__all__ = ["MAX_BODY_BYTES", "BodyLimit", "SecurityHeaders", "content_security_policy", "inline_script_hashes"]

MAX_BODY_BYTES = 64 * 1024
_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script\s*>", re.S | re.I)
_DOCS = ("/api/docs", "/api/openapi.json")


def inline_script_hashes(index_html: Path) -> list[str]:
    """``sha256-<base64>`` of every inline ``<script>`` (one without ``src``) of ``index_html``, in page order (the
    text between the tags, as the browser hashes it); none when the file is missing."""
    try:
        text = index_html.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    return ["sha256-" + base64.b64encode(hashlib.sha256(match.group(1).encode("utf-8")).digest()).decode("ascii")
            for match in _INLINE_SCRIPT.finditer(text)]


def content_security_policy(script_hashes: list[str]) -> str:
    """The app's Content-Security-Policy, admitting exactly ``script_hashes`` as inline scripts."""
    scripts = " ".join(["'self'", *(f"'{digest}'" for digest in script_hashes)])
    return (f"default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'")


def _declared_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers") or []:
        if name.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _too_large(scope: Scope, receive: Receive, send: Send, limit: int) -> None:
    response = JSONResponse({"detail": {"code": "PAYLOAD_TOO_LARGE", "message": f"request body over {limit} bytes"}},
                            status_code=413)
    await response(scope, receive, send)


class BodyLimit:
    """Pure ASGI middleware: 413 ``PAYLOAD_TOO_LARGE`` for a request body over ``max_bytes``."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = _declared_length(scope)
        if declared is not None and declared > self.max_bytes:
            await _too_large(scope, receive, send, self.max_bytes)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":  # the client went away before the body was complete
                return
            body.extend(message.get("body", b""))
            if len(body) > self.max_bytes:
                await _too_large(scope, receive, send, self.max_bytes)
                return
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


class SecurityHeaders:
    """Pure ASGI middleware: cache and security headers on every answer (CSP except the Swagger UI pages)."""

    def __init__(self, app: ASGIApp, csp: str) -> None:
        self.app = app
        self.csp = csp.encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope["path"])
        headers = [(b"cache-control", b"no-store" if path.startswith("/api/") else b"no-cache"),
                   (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
                   (b"x-frame-options", b"DENY")]
        if not path.startswith(_DOCS):
            headers.append((b"content-security-policy", self.csp))
        names = {name for name, _ in headers}

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                kept = [(k, v) for k, v in message.get("headers", []) if k.lower() not in names]
                message = {**message, "headers": [*kept, *headers]}
            await send(message)

        await self.app(scope, receive, send_with_headers)
