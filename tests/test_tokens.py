"""HMAC tokens, key loading and control flags."""

from __future__ import annotations

import base64
import json
import os
import stat
from datetime import timedelta

import pytest

from safeslot.config import FIXED_NOW, Keys, load_keys
from safeslot.security.controls import CONTROL_INFO, Controls
from safeslot.security.tokens import (
    TokenError,
    TokenExpired,
    decode_unverified,
    issue_approval,
    issue_session,
    sign,
    verify,
)

KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))
EXP = int((FIXED_NOW + timedelta(minutes=10)).timestamp())


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_sign_verify_roundtrip_with_unicode() -> None:
    payload = {"user_id": "user_A", "team": "VISION", "note": "한글", "exp": EXP}
    token = sign(payload, KEY)
    assert token.count(".") == 1
    assert verify(token, KEY, FIXED_NOW) == payload
    assert sign(payload, KEY) == sign(dict(reversed(list(payload.items()))), KEY)  # canonical JSON


def test_tampered_payload_or_wrong_key_is_a_bad_signature() -> None:
    token = sign({"user_id": "user_A", "exp": EXP}, KEY)
    _, mac = token.split(".")
    forged = _b64(json.dumps({"user_id": "user_B", "exp": EXP}).encode()) + "." + mac
    for candidate, key in ((forged, KEY), (token, OTHER_KEY)):
        with pytest.raises(TokenError) as err:
            verify(candidate, key, FIXED_NOW)
        assert err.value.reason == "bad_signature"


@pytest.mark.parametrize("token", [
    "", "no-dot", "a.b.c", ".abc", "abc.", "!!!.abc",
    _b64(b"not json") + "." + _b64(b"x"),
    _b64(b"[1, 2]") + "." + _b64(b"x"),
])
def test_malformed_tokens(token: str) -> None:
    with pytest.raises(TokenError) as err:
        verify(token, KEY, FIXED_NOW)
    assert err.value.reason in {"malformed", "bad_signature"}
    assert not isinstance(err.value, TokenExpired)


def test_exp_is_checked_against_the_explicit_now() -> None:
    token = sign({"user_id": "user_A", "exp": EXP}, KEY)
    assert verify(token, KEY, FIXED_NOW + timedelta(minutes=9, seconds=59))["user_id"] == "user_A"
    with pytest.raises(TokenExpired) as err:
        verify(token, KEY, FIXED_NOW + timedelta(minutes=10))
    assert err.value.reason == "expired"
    for bad_exp in (None, "soon", True, 1.5):
        payload = {"user_id": "user_A"} if bad_exp is None else {"user_id": "user_A", "exp": bad_exp}
        with pytest.raises(TokenError) as missing:
            verify(sign(payload, KEY), KEY, FIXED_NOW)
        assert missing.value.reason == "malformed"


def test_expired_forgery_reports_bad_signature_not_expiry() -> None:
    token = sign({"user_id": "user_A", "exp": 1}, OTHER_KEY)
    with pytest.raises(TokenError) as err:
        verify(token, KEY, FIXED_NOW)
    assert err.value.reason == "bad_signature"


def test_decode_unverified_reads_any_payload() -> None:
    forged = sign({"user_id": "user_B", "team": "ROBOTICS", "exp": 1}, OTHER_KEY)
    assert decode_unverified(forged)["user_id"] == "user_B"
    with pytest.raises(TokenError):
        decode_unverified("garbage")


def test_issued_tokens_carry_the_spec_fields() -> None:
    session = verify(issue_session(KEY, user_id="user_A", team="VISION", run_id="RUN-1", now=FIXED_NOW), KEY, FIXED_NOW)
    assert set(session) == {"user_id", "team", "run_id", "exp"}
    assert session["exp"] == int((FIXED_NOW + timedelta(minutes=60)).timestamp())
    first = verify(issue_approval(KEY, approval_id="AP-1", user_id="user_A", action="create", content_hash="h" * 64,
                                  now=FIXED_NOW), KEY, FIXED_NOW)
    second = verify(issue_approval(KEY, approval_id="AP-1", user_id="user_A", action="create", content_hash="h" * 64,
                                   now=FIXED_NOW), KEY, FIXED_NOW)
    assert set(first) == {"approval_id", "user_id", "action", "content_hash", "exp", "nonce"}
    assert first["exp"] == EXP and first["nonce"] != second["nonce"] and len(first["nonce"]) == 32


def test_load_keys_creates_once_with_private_mode_and_fills_gaps(tmp_path) -> None:  # noqa: ANN001
    path = tmp_path / "var" / "keys.json"
    keys = load_keys(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert load_keys(path) == keys
    assert all(len(k) == 32 for k in (keys.session, keys.approval, keys.cookie))
    assert len({keys.session, keys.approval, keys.cookie}) == 3
    data = json.loads(path.read_text())
    del data["cookie"]
    path.write_text(json.dumps(data))
    refilled = load_keys(path)
    assert (refilled.session, refilled.approval) == (keys.session, keys.approval) and len(refilled.cookie) == 32
    assert Keys.from_mapping(refilled.to_mapping()) == refilled
    with pytest.raises(ValueError):
        Keys.from_mapping({"session": "00", "approval": "00", "cookie": "00"})


def test_controls_parse_by_id_or_key() -> None:
    assert Controls().to_dict() == {info.key: True for info in CONTROL_INFO}
    weak = Controls.from_dict({"C2": False, "idempotency": False})
    assert not weak.server_auth and not weak.idempotency and weak.disabled() == ["C2", "C5"]
    assert Controls.from_json('{"c3": false}') == Controls().without("approval_binding")
    assert Controls.from_json("") == Controls() == Controls.from_dict(None)
    assert Controls.from_dict(weak.to_dict()) == weak
    with pytest.raises(ValueError):
        Controls.from_dict({"C12": False})
    with pytest.raises(ValueError):
        Controls.from_dict({"server_auth": "no"})


def test_control_info_is_complete() -> None:
    assert [info.id for info in CONTROL_INFO] == [f"C{i}" for i in range(1, 12)]  # SPEC section 5
    assert [info.key for info in CONTROL_INFO] == list(Controls().to_dict())
    for info in CONTROL_INFO:
        row = info.as_dict()
        assert set(row) >= {"id", "key", "name_ko", "name_ru", "layer", "protects", "lecture_basis"}
        assert all(isinstance(v, str) and v for v in row.values())
