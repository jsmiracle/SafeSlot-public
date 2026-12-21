"""HMAC-SHA256 signed tokens: ``base64url(JSON payload) + "." + base64url(mac)``.

Two token kinds travel in MCP ``_meta`` from the Host to the Server, each with its own key:

* SessionToken ``{user_id, team, run_id, exp}`` (``Keys.session``): the only source of identity.
* ApprovalToken (``Keys.approval``): proof that the user approved exactly this content (C3), once
  (C4), recently (exp). The Host mints payload v2 (SPEC section 4.4, lecture W4 p.14):
  ``{approval_id, run_id, user_id, team, server, tool_name, tool_version, operation_id, args_digest,
  exp, nonce}``, and the server accepts only v2 with every claim present. The foundation's v1 payload
  ``{approval_id, user_id, action, content_hash, exp, nonce}`` binds no tool, run, team, server or
  operation: the server refuses it (APPROVAL_MISMATCH), and :func:`issue_approval` remains only so that
  tests can show that refusal.

``exp`` is integer epoch seconds and is always checked against an explicit ``now`` supplied by the
caller (the simulated clock), never against the wall clock.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Literal

from safeslot.config import LIMITS, SERVER_ID

__all__ = [
    "TokenError",
    "TokenExpired",
    "decode_unverified",
    "issue_approval",
    "issue_approval_v2",
    "issue_session",
    "sign",
    "verify",
]

TokenErrorReason = Literal["malformed", "bad_signature", "expired"]


class TokenError(Exception):
    """A token that must not be trusted. ``reason`` is malformed | bad_signature | expired."""

    def __init__(self, reason: TokenErrorReason, message: str) -> None:
        super().__init__(message)
        self.reason: TokenErrorReason = reason


class TokenExpired(TokenError):
    """Signature is valid but ``exp`` has passed."""

    def __init__(self, message: str) -> None:
        super().__init__("expired", message)


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise TokenError("malformed", "token segment is not base64url") from exc


def _mac(segment: str, key: bytes) -> bytes:
    return hmac.new(key, segment.encode("ascii"), hashlib.sha256).digest()


def sign(payload: Mapping[str, Any], key: bytes) -> str:
    """Serialise ``payload`` as compact sorted JSON and append its HMAC-SHA256."""
    body = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    segment = _b64encode(body)
    return f"{segment}.{_b64encode(_mac(segment, key))}"


def _split(token: str) -> tuple[str, str, dict[str, Any]]:
    if not isinstance(token, str) or token.count(".") != 1:
        raise TokenError("malformed", "token must have exactly two segments")
    segment, mac_text = token.split(".")
    if not segment or not mac_text:
        raise TokenError("malformed", "empty token segment")
    try:
        payload = json.loads(_b64decode(segment).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TokenError("malformed", "token payload is not JSON") from exc
    if not isinstance(payload, dict):
        raise TokenError("malformed", "token payload must be a JSON object")
    return segment, mac_text, payload


def verify(token: str, key: bytes, now: datetime) -> dict[str, Any]:
    """Return the payload of a genuine, unexpired token.

    Raises:
        TokenError: malformed token or wrong signature (constant-time comparison).
        TokenExpired: valid signature but ``now >= exp``.
    """
    segment, mac_text, payload = _split(token)
    if not hmac.compare_digest(_b64decode(mac_text), _mac(segment, key)):
        raise TokenError("bad_signature", "token signature does not match")
    exp = payload.get("exp")
    if not isinstance(exp, int) or isinstance(exp, bool):
        raise TokenError("malformed", "token has no integer exp")
    if now.timestamp() >= exp:
        raise TokenExpired(f"token expired at {exp}")
    return payload


def decode_unverified(token: str) -> dict[str, Any]:
    """Return the payload WITHOUT checking signature or expiry.

    Only the deliberately vulnerable configuration (control C2 ``server_auth`` OFF) uses this;
    it shows what happens when a server trusts claims it cannot verify.
    """
    return _split(token)[2]


def _exp(now: datetime, minutes: int) -> int:
    return int((now + timedelta(minutes=minutes)).timestamp())


def issue_session(
    key: bytes,
    *,
    user_id: str,
    team: str | None,
    run_id: str,
    now: datetime,
    ttl_minutes: int = LIMITS.session_ttl_minutes,
) -> str:
    """Sign a SessionToken (Host side, after login)."""
    return sign({"user_id": user_id, "team": team, "run_id": run_id, "exp": _exp(now, ttl_minutes)}, key)


def issue_approval(
    key: bytes,
    *,
    approval_id: str,
    user_id: str,
    action: Literal["create", "cancel"],
    content_hash: str,
    now: datetime,
    ttl_minutes: int = LIMITS.approval_ttl_minutes,
    nonce: str | None = None,
    operation_id: str | None = None,
    run_id: str | None = None,
    team: str | None = None,
) -> str:
    """Sign a legacy ApprovalToken v1 -- refused by the server (it accepts only :func:`issue_approval_v2`).

    v1 binds the user, the action and the content hash; ``operation_id``, ``run_id`` and ``team`` were
    optional claims. Nothing in the Host mints it; it exists so that tests can show the refusal.
    """
    payload: dict[str, Any] = {
        "approval_id": approval_id,
        "user_id": user_id,
        "action": action,
        "content_hash": content_hash,
        "exp": _exp(now, ttl_minutes),
        "nonce": nonce or secrets.token_hex(16),
    }
    optional = {"operation_id": operation_id, "run_id": run_id, "team": team}
    payload.update({name: value for name, value in optional.items() if value is not None})
    return sign(payload, key)


def issue_approval_v2(
    key: bytes,
    *,
    approval_id: str,
    run_id: str,
    user_id: str,
    team: str | None,
    tool_name: str,
    tool_version: str,
    operation_id: str,
    args_digest: str,
    now: datetime,
    ttl_minutes: int = LIMITS.approval_ttl_minutes,
    nonce: str | None = None,
) -> str:
    """Sign a content-bound ApprovalToken v2 (Host approval service, after the user approved).

    Every claim of lecture W4 p.14 is bound: the run and principal, the audience server, the exact
    tool and version, the operation id (the Logical Call's idempotency key) and the digest of the
    approved content, plus an expiry and a single-use nonce.
    """
    return sign({
        "approval_id": approval_id,
        "run_id": run_id,
        "user_id": user_id,
        "team": team,
        "server": SERVER_ID,
        "tool_name": tool_name,
        "tool_version": tool_version,
        "operation_id": operation_id,
        "args_digest": args_digest,
        "exp": _exp(now, ttl_minutes),
        "nonce": nonce or secrets.token_hex(16),
    }, key)
