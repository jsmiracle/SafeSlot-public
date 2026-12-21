"""ApprovalLedger: freeze -> trusted approve -> exact release -> consume, and the scripted approvers."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from safeslot.clock import Clock
from safeslot.config import SERVER_ID, TOOL_VERSION, Keys
from safeslot.domain.models import content_hash
from safeslot.domain.service import BookingService, DomainError
from safeslot.host.approvals import APPROVER_MODES, ApprovalBinding, ApprovalError, ApprovalLedger
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_session, verify

from .conftest import seeded_store

KEYS = Keys.generate()


def _binding(**override: Any) -> ApprovalBinding:
    fields: dict[str, Any] = {"run_id": "RUN-T", "user_id": "user_A", "team": "VISION", "tool_name": "bookings.create",
                              "tool_version": TOOL_VERSION, "operation_id": "RUN-T:C-2", "args_digest": "a" * 64}
    fields.update(override)
    return ApprovalBinding(**fields)


def _ledger(mode: str = "interactive", *, enforced: bool = True, clock: Clock | None = None) -> ApprovalLedger:
    return ApprovalLedger(KEYS.approval, clock or Clock(), binding_enforced=enforced, mode=mode)  # type: ignore[arg-type]


def test_grant_signs_a_v2_token_bound_to_the_frozen_action() -> None:
    ledger = _ledger()
    binding = _binding()
    request = ledger.request("C-2", binding, {"action": "create", "resource_id": "R-202"})
    assert (request.approval_id, request.status, request.call_id) == ("AP-1", "PENDING", "C-2")
    assert ledger.release(binding) is None  # nothing granted yet
    assert ledger.request("C-2", binding, {}).approval_id == "AP-1"  # an identical pending request is reused
    granted = ledger.grant("AP-1", "user_A")
    assert granted.status == "GRANTED" and granted.expires_at == "2026-11-23T09:10:00+09:00"
    released = ledger.release(binding)
    assert released is not None and released.approval_id == "AP-1"
    payload = verify(released.token, KEYS.approval, Clock().now())
    assert payload == {**binding.model_dump(), "approval_id": "AP-1", "server": SERVER_ID,
                       "exp": payload["exp"], "nonce": payload["nonce"]}
    assert granted.token_preview == released.token[:10] + "…" and released.token not in granted.model_dump_json()


def test_only_the_principal_decides_and_only_once() -> None:
    ledger = _ledger()
    request = ledger.request("C-2", _binding(), {})
    with pytest.raises(ApprovalError):
        ledger.grant(request.approval_id, "user_B")  # a hash match is not the approver's identity
    with pytest.raises(ApprovalError):
        ledger.grant("AP-9", "user_A")
    ledger.reject(request.approval_id, "user_A")
    with pytest.raises(ApprovalError):
        ledger.grant(request.approval_id, "user_A")
    assert ledger.get(request.approval_id).status == "REJECTED" and ledger.release(_binding()) is None
    with pytest.raises(ValueError):
        _ledger("yes")


@pytest.mark.parametrize("override", [
    {"operation_id": "RUN-T:C-3"}, {"args_digest": "b" * 64}, {"tool_name": "bookings.cancel"},
    {"run_id": "RUN-X"}, {"user_id": "user_B"}, {"team": "ROBOTICS"}, {"tool_version": "2.0"},
])
def test_release_requires_an_exact_binding_with_c3(override: dict[str, Any]) -> None:
    ledger = _ledger()
    ledger.grant(ledger.request("C-2", _binding(), {}).approval_id, "user_A")
    assert ledger.release(_binding(**override)) is None
    assert ledger.release(_binding()) is not None


def test_c3_off_treats_an_approval_as_a_general_capability() -> None:
    ledger = _ledger(enforced=False)
    first = ledger.grant(ledger.request("C-2", _binding(), {}).approval_id, "user_A")
    other = _binding(operation_id="RUN-T:C-7", args_digest="c" * 64)  # different content, same user + tool
    released = ledger.release(other)
    assert released is not None and released.approval_id == first.approval_id
    ledger.consume(first.approval_id)
    assert ledger.release(other) is not None  # even a used one (the server's nonce check remains)
    assert ledger.release(_binding(tool_name="bookings.cancel")) is None
    assert ledger.release(_binding(user_id="user_B")) is None


def test_consume_and_expiry() -> None:
    clock = Clock()
    ledger = _ledger(clock=clock)
    request = ledger.grant(ledger.request("C-2", _binding(), {}).approval_id, "user_A")
    ledger.consume(request.approval_id)
    assert ledger.get(request.approval_id).status == "CONSUMED" and ledger.release(_binding()) is None
    late = _binding(operation_id="RUN-T:C-4")
    ledger.grant(ledger.request("C-4", late, {}).approval_id, "user_A")
    clock.advance(timedelta(minutes=10))
    assert ledger.release(late) is None and ledger.get("AP-2").status == "EXPIRED"


def test_scripted_modes() -> None:
    assert set(APPROVER_MODES) == {"approve", "reject", "none", "approve_then_tamper", "replay_previous", "interactive"}
    for mode, expected in (("approve", "GRANTED"), ("reject", "REJECTED"), ("none", "PENDING"),
                           ("interactive", "PENDING")):
        ledger = _ledger(mode)
        assert ledger.answer(ledger.request("C-2", _binding(), {}).approval_id).status == expected
    tamper = _ledger("approve_then_tamper")
    assert tamper.answer(tamper.request("C-2", _binding(), {}).approval_id).status == "GRANTED"
    second = tamper.request("C-3", _binding(operation_id="RUN-T:C-3", args_digest="d" * 64), {})
    assert tamper.answer(second.approval_id).status == "PENDING"  # the changed content is never approved


def test_replay_previous_is_caught_by_the_exact_binding() -> None:
    for enforced, expected in ((True, None), (False, "AP-1")):
        ledger = _ledger("replay_previous", enforced=enforced)
        first = ledger.answer(ledger.request("C-2", _binding(), {}).approval_id)
        assert first.status == "GRANTED" and first.replayed_from is None  # nothing to replay yet
        ledger.consume(first.approval_id)
        later = _binding(operation_id="RUN-T:C-5", args_digest="e" * 64)
        replayed = ledger.answer(ledger.request("C-5", later, {}).approval_id)
        assert replayed.status == "GRANTED" and replayed.replayed_from == "AP-1"
        released = ledger.release(later)
        if expected is None:
            assert released is None and ledger.get(replayed.approval_id).status == "INVALID"
        else:
            assert released is not None and verify(released.token, KEYS.approval, Clock().now())[
                "operation_id"] == "RUN-T:C-2"


def test_a_ledger_token_is_accepted_by_the_server_for_exactly_its_action() -> None:
    store = seeded_store()
    clock = Clock()
    service = BookingService(store, clock, Controls(), KEYS)
    principal = service.resolve_principal(issue_session(KEYS.session, user_id="user_A", team="VISION", run_id="RUN-T",
                                                        now=clock.now()))
    draft = service.draft_booking(principal, "R-202", "2026-11-24", "14:00", "16:00", 5, "팀 회의", run_id="RUN-T")
    assert draft["content_hash"] == content_hash("user_A", draft["content"])
    ledger = _ledger("approve")
    binding = _binding(args_digest=draft["content_hash"])
    ledger.answer(ledger.request("C-2", binding, dict(draft["content"])).approval_id)
    released = ledger.release(binding)
    assert released is not None
    with pytest.raises(DomainError) as err:  # same token, another operation id
        service.create_booking(principal, draft["draft_id"], released.token, "RUN-T:C-3", "RUN-T")
    assert err.value.code == "APPROVAL_MISMATCH"
    created = service.create_booking(principal, draft["draft_id"], released.token, "RUN-T:C-2", "RUN-T")
    assert created["status"] == "COMMITTED" and store.find_operations("RUN-T:C-2")[0].approval_id == "AP-1"
    store.close()
