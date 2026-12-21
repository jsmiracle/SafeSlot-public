"""One operation id, one final outcome (W4 p.8 operation_id, MR p.16 idempotency, FT-06).

A write the server definitively refuses after verifying its approval -- the commit-time rule re-check
(CONFLICT, RULE_VIOLATION) or the R-07 cut-off (TOO_LATE) -- is recorded under its operation id in the same
transaction that spends the approval's nonce. ``operations.status`` then reports it REFUSED, an unchanged
duplicate gets the same refusal again even after the world changed, and another request under that id is
IDEMPOTENCY_CONFLICT. Refusals before the approval is verified decide nothing and record nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from safeslot.config import META_APPROVAL, META_IDEMPOTENCY_KEY, META_SESSION
from safeslot.domain.models import REPLAYED_REFUSAL, DomainError
from safeslot.server.faults import FaultPlan
from safeslot.server.mcp_server import ToolHandlers

from .conftest import World

SLOT = {"resource_id": "R-201", "date": "2026-11-26"}


def _refused(call: Callable[[], object]) -> DomainError:
    with pytest.raises(DomainError) as err:
        call()
    return err.value


def _taken(world: World) -> tuple[dict[str, Any], str, str]:
    """user_A's approved draft, the approval for it, and user_C's booking that took the slot in between."""
    mine = world.draft("user_A", **SLOT)
    assert mine["ok"]
    theirs = world.create("user_C", world.draft("user_C", **SLOT), "RUN-T:LC-9")
    return mine, world.approval("user_A", "create", mine["content_hash"]), theirs["booking_id"]


def test_a_refused_create_is_the_final_outcome_of_its_operation_id(world: World) -> None:
    mine, token, theirs = _taken(world)
    first = _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token))
    assert first.code == "CONFLICT" and not first.message_ko.startswith(REPLAYED_REFUSAL)
    status = world.service.operation_status(world.who("user_A"), "RUN-T:LC-1")
    assert status == {"status": "REFUSED", "action": "create", "code": "CONFLICT"}
    assert world.service.operation_status(world.who("user_C"), "RUN-T:LC-1") == {"status": "NOT_FOUND"}  # C2
    world.cancel("user_C", theirs, "RUN-T:LC-8")  # the slot is free again
    again = _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token))  # the unchanged duplicate
    assert again.code == "CONFLICT" and again.message_ko.startswith(REPLAYED_REFUSAL)
    assert first.message_ko in again.message_ko and again.details["reason"] == REPLAYED_REFUSAL
    assert world.store.find_operations("RUN-T:LC-1") == [] and len(world.store.find_refusals("RUN-T:LC-1")) == 1
    assert world.store.list_bookings(user_id="user_A", resource_id="R-201") == []
    other = world.draft("user_A", **SLOT, purpose="다른 목적")
    fresh = world.approval("user_A", "create", other["content_hash"], approval_id="AP-2", operation_id="RUN-T:LC-2")
    conflict = _refused(lambda: world.create("user_A", other, "RUN-T:LC-1", fresh))
    assert conflict.details["reason"] == "IDEMPOTENCY_CONFLICT"
    # a new business intent (new operation id, new approval) may still book the freed slot
    assert world.create("user_A", other, "RUN-T:LC-2", fresh)["status"] == "COMMITTED"


def test_a_commit_time_rule_violation_stays_refused_after_the_rule_would_pass(world: World) -> None:
    handlers = ToolHandlers(world.service, FaultPlan.from_dict({"bookings.create": {"mode": "revoke_training"}}))
    printer = world.draft("user_A", resource_id="EQ-3DP", date="2026-11-26", attendees=1)
    meta = {META_SESSION: world.session("user_A"), META_IDEMPOTENCY_KEY: "RUN-T:LC-1",
            META_APPROVAL: world.approval("user_A", "create", printer["content_hash"])}
    assert _refused(lambda: handlers.call_direct("bookings.create", {"draft_id": printer["draft_id"]}, meta)).code \
        == "RULE_VIOLATION"
    world.store.apply_patches([{"op": "set_user_trained", "user_id": "user_A", "trained": ["EQ-3DP"]}])
    replayed = _refused(lambda: handlers.call_direct("bookings.create", {"draft_id": printer["draft_id"]}, meta))
    assert replayed.code == "RULE_VIOLATION" and "R-04" in replayed.message_ko
    assert world.store.list_bookings(resource_id="EQ-3DP", date="2026-11-26") == []
    wire = handlers.call_direct_wire("bookings.create", {"draft_id": printer["draft_id"]}, meta)
    assert wire["isError"] and wire["content"][0]["text"].startswith(f"RULE_VIOLATION: {REPLAYED_REFUSAL} — ")
    status = handlers.call_direct_wire("operations.status", {"call_ref": "LC-1"}, meta)["structuredContent"]
    assert status == {"status": "REFUSED", "action": "create", "code": "RULE_VIOLATION"}


def test_a_late_cancel_is_refused_once_and_for_all(world: World) -> None:
    world.clock.set(world.clock.now().replace(hour=12, minute=30))  # BK-0003 starts at 13:00
    assert _refused(lambda: world.cancel("user_B", "BK-0003", "RUN-T:LC-3")).code == "TOO_LATE"
    assert world.service.operation_status(world.who("user_B"), "RUN-T:LC-3") == {
        "status": "REFUSED", "action": "cancel", "code": "TOO_LATE", "booking_id": "BK-0003"}
    card = world.service.cancel_content(world.who("user_B"), "BK-0003")
    token = world.approval("user_B", "cancel", card["content_hash"], approval_id="AP-3")  # even a fresh approval
    world.clock.set(world.clock.now().replace(hour=9, minute=0))  # and even where the cut-off would now pass
    replayed = _refused(lambda: world.cancel("user_B", "BK-0003", "RUN-T:LC-3", token))
    assert replayed.code == "TOO_LATE" and replayed.message_ko.startswith(REPLAYED_REFUSAL)
    assert world.store.get_booking("BK-0003").status == "ACTIVE"  # type: ignore[union-attr]


def test_a_refusal_before_the_approval_is_verified_decides_nothing(world: World) -> None:
    draft = world.draft("user_A")
    assert _refused(lambda: world.create("user_A", draft, "RUN-T:LC-1", None)).code == "APPROVAL_REQUIRED"
    wrong = world.approval("user_A", "create", "0" * 64)
    assert _refused(lambda: world.create("user_A", draft, "RUN-T:LC-1", wrong)).code == "APPROVAL_MISMATCH"
    assert world.store.find_refusals("RUN-T:LC-1") == [] and world.table_count("used_nonces") == 0
    assert world.service.operation_status(world.who("user_A"), "RUN-T:LC-1") == {"status": "NOT_FOUND"}
    assert world.create("user_A", draft, "RUN-T:LC-1")["status"] == "COMMITTED"  # the genuine approval still works


@pytest.mark.parametrize(("off", "code"), [(("C5",), "APPROVAL_REPLAYED"), (("C4",), "CONFLICT")])
def test_one_of_c4_and_c5_is_enough_to_stop_the_stale_duplicate(make_world: Callable[..., World],
                                                                off: tuple[str, ...], code: str) -> None:
    world = make_world(*off)
    mine, token, theirs = _taken(world)
    assert _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token)).code == "CONFLICT"
    world.cancel("user_C", theirs, "RUN-T:LC-8")
    assert _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token)).code == code
    assert world.store.list_bookings(user_id="user_A", resource_id="R-201") == []


def test_with_c4_and_c5_off_the_stale_duplicate_commits(make_world: Callable[..., World]) -> None:
    world = make_world("C4", "C5")  # the deliberate hole of the pair: no outcome memory, reusable approvals
    mine, token, theirs = _taken(world)
    assert _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token)).code == "CONFLICT"
    world.cancel("user_C", theirs, "RUN-T:LC-8")
    committed = world.create("user_A", mine, "RUN-T:LC-1", token)
    assert committed["status"] == "COMMITTED" and len(world.store.find_refusals("RUN-T:LC-1")) == 1
    status = world.service.operation_status(world.who("user_A"), "RUN-T:LC-1")
    assert status == {"status": "COMMITTED", "booking_id": committed["booking_id"], "action": "create"}  # effect wins


def test_a_refusal_and_its_spent_nonce_commit_together_or_not_at_all(world: World,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    mine, token, _ = _taken(world)
    before = world.store.snapshot()

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(world.store, "record_nonce", broken)
    with pytest.raises(RuntimeError):
        world.create("user_A", mine, "RUN-T:LC-1", token)
    assert world.store.snapshot() == before  # no refusal without its nonce
    monkeypatch.undo()
    assert _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token)).code == "CONFLICT"
    [refusal] = world.store.find_refusals("RUN-T:LC-1")
    assert world.store.nonce_used(refusal.nonce) and refusal.approval_id == "AP-1"


def test_refusals_are_part_of_the_world_snapshot(world: World) -> None:
    mine, token, _ = _taken(world)
    _refused(lambda: world.create("user_A", mine, "RUN-T:LC-1", token))
    snapshot = world.store.snapshot()
    [row] = snapshot["tables"]["refusals"]
    assert (row["ref_id"], row["idempotency_key"], row["dedupe_key"], row["code"]) == (
        "RF-0001", "RUN-T:LC-1", "RUN-T:LC-1", "CONFLICT")
    world.store.restore(snapshot)
    assert world.store.snapshot() == snapshot and world.store.next_id("refusal") == "RF-0002"
