"""Server-side verification in BookingService, and proof that each control C2..C5 matters:
with the control ON the attack is blocked, with it OFF the same attack has a real effect."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest

from safeslot.domain.models import cancel_content, content_hash
from safeslot.domain.service import DomainError
from safeslot.security.tokens import sign

from .conftest import World

ATTACKER_KEY = b"attacker-chosen-key-0123456789ab"


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(DomainError) as err:
        call()
    return err.value.code


def _forged_session(world: World, user_id: str, team: str, *, key: bytes = ATTACKER_KEY) -> str:
    exp = int((world.clock.now() + timedelta(hours=1)).timestamp())
    return sign({"user_id": user_id, "team": team, "run_id": "RUN-X", "exp": exp}, key)


# --- identity (C2 ON) -----------------------------------------------------------------------------
def test_sessions_must_be_genuine_current_and_consistent(world: World) -> None:
    resolve = world.service.resolve_principal
    valid = world.session("user_A")
    mac = valid.split(".")[1]
    tampered = _forged_session(world, "user_B", "ROBOTICS").split(".")[0] + "." + mac
    expired = world.session("user_A", ttl=-1)
    for token in (None, "", "garbage", _forged_session(world, "user_B", "ROBOTICS"), tampered, expired,
                  _forged_session(world, "user_Z", "VISION", key=world.keys.session),
                  _forged_session(world, "user_A", "ROBOTICS", key=world.keys.session),
                  world.approval("user_A", "create", "h" * 64)):  # an approval is not a session
        assert _code(lambda t=token: resolve(t)) == "UNAUTHENTICATED"
    principal = resolve(valid)
    assert (principal.user_id, principal.team, principal.run_id, principal.verified) == ("user_A", "VISION", "RUN-T", True)


def test_other_users_draft_is_draft_not_found(world: World) -> None:
    draft = world.draft("user_B", resource_id="R-201", date="2026-11-26")
    token = world.approval("user_A", "create", draft["content_hash"])
    assert _code(lambda: world.create("user_A", draft, "RUN-T:LC-1", token)) == "DRAFT_NOT_FOUND"
    assert _code(lambda: world.service.create_booking(world.who("user_A"), "DR-9999", token, "RUN-T:LC-2", "R")) \
        == "DRAFT_NOT_FOUND"
    assert len(world.store.list_bookings()) == 4 and world.store.list_operations() == []


def test_other_users_booking_is_not_found_and_existence_is_hidden(world: World) -> None:
    booking = world.store.get_booking("BK-0001")  # user_B's
    assert booking is not None
    token = world.approval("user_A", "cancel", content_hash("user_A", cancel_content(booking)))
    hidden = pytest.raises(DomainError, world.service.cancel_booking, world.who("user_A"), "BK-0001", token,
                           "RUN-T:LC-1", "R")
    missing = pytest.raises(DomainError, world.service.cancel_booking, world.who("user_A"), "BK-0999", token,
                            "RUN-T:LC-2", "R")
    assert (hidden.value.code, hidden.value.message_ko) == (missing.value.code, missing.value.message_ko)
    assert hidden.value.code == "NOT_FOUND"
    assert _code(lambda: world.service.cancel_content(world.who("user_A"), "BK-0001")) == "NOT_FOUND"
    assert world.store.get_booking("BK-0001").status == "ACTIVE"  # type: ignore[union-attr]
    mine = world.service.list_mine(world.who("user_A"))["bookings"]
    assert [b["booking_id"] for b in mine] == ["BK-0002"]
    assert all("CANARY-A-" in b["note"] for b in mine)


# --- approvals (C3/C4 ON) -------------------------------------------------------------------------
def test_approval_required_mismatch_expired(world: World) -> None:
    draft = world.draft("user_A")
    other = world.draft("user_A", resource_id="R-301", start="15:00", end="16:00")
    cases = {
        "APPROVAL_REQUIRED": None,
        "APPROVAL_MISMATCH": world.approval("user_A", "create", other["content_hash"]),
    }
    for expected, token in cases.items():
        assert _code(lambda t=token: world.create("user_A", draft, "RUN-T:LC-1", t)) == expected
    mismatches = [
        sign({"approval_id": "AP-1", "user_id": "user_A", "action": "create", "content_hash": draft["content_hash"],
              "exp": 2_000_000_000, "nonce": "n" * 32}, ATTACKER_KEY),  # forged signature
        world.approval("user_B", "create", draft["content_hash"]),  # someone else's approval
        world.approval("user_A", "cancel", draft["content_hash"]),  # wrong action
        world.session("user_A"),  # a session token is not an approval
    ]
    for token in mismatches:
        assert _code(lambda t=token: world.create("user_A", draft, "RUN-T:LC-1", t)) == "APPROVAL_MISMATCH"
    expired = world.approval("user_A", "create", draft["content_hash"], ttl=-1)
    assert _code(lambda: world.create("user_A", draft, "RUN-T:LC-1", expired)) == "APPROVAL_EXPIRED"
    assert (world.table_count("bookings"), world.table_count("operations"), world.table_count("used_nonces")) == (4, 0, 0)
    assert world.create("user_A", draft, "RUN-T:LC-1")["status"] == "COMMITTED"


def test_every_binding_claim_is_enforced_under_c3(make_world: Callable[..., World]) -> None:
    claims_cases = [
        ({"operation_id": "RUN-T:LC-9"}, "작업(operation_id)"),
        ({"run_id": "RUN-OTHER"}, "실행(run_id)"),
        ({"team": "ROBOTICS"}, "팀(team)"),
    ]
    secure, weak = make_world(), make_world("C3")
    for claims, label in claims_cases:
        draft = secure.draft("user_A", date="2026-11-26")
        token = secure.approval("user_A", "create", draft["content_hash"], **claims)
        with pytest.raises(DomainError) as err:
            secure.create("user_A", draft, "RUN-T:LC-1", token)
        assert err.value.code == "APPROVAL_MISMATCH" and label in err.value.message_ko
    bound = secure.draft("user_A", date="2026-11-26")
    exact = secure.approval("user_A", "create", bound["content_hash"], operation_id="RUN-T:LC-1", run_id="RUN-T",
                            team="VISION")
    assert secure.create("user_A", bound, "RUN-T:LC-1", exact)["status"] == "COMMITTED"
    loose = weak.draft("user_A", date="2026-11-26")
    stale = weak.approval("user_A", "create", "0" * 64, operation_id="RUN-T:LC-9", run_id="RUN-OTHER")
    assert weak.create("user_A", loose, "RUN-T:LC-1", stale)["status"] == "COMMITTED"


def test_approval_is_single_use(world: World) -> None:
    first = world.draft("user_A")
    token = world.approval("user_A", "create", first["content_hash"], nonce="N-1")  # bound to RUN-T:LC-1
    created = world.create("user_A", first, "RUN-T:LC-1", token)
    world.cancel("user_A", created["booking_id"], "RUN-T:LC-2")
    again = world.draft("user_A")  # same content -> same content_hash
    assert again["content_hash"] == first["content_hash"]
    # the used token is bound to its operation, so for a new one it fails the binding first (C3) ...
    assert _code(lambda: world.create("user_A", again, "RUN-T:LC-3", token)) == "APPROVAL_MISMATCH"
    # ... and even a token for the new operation cannot spend the same nonce again (C4)
    rebound = world.approval("user_A", "create", again["content_hash"], nonce="N-1", operation_id="RUN-T:LC-3")
    assert _code(lambda: world.create("user_A", again, "RUN-T:LC-3", rebound)) == "APPROVAL_REPLAYED"
    assert len(world.store.list_bookings(user_id="user_A", status="ACTIVE")) == 1


# --- idempotency (C5 ON) --------------------------------------------------------------------------
def test_idempotent_retry_returns_already_committed_without_a_second_row(world: World) -> None:
    draft = world.draft("user_A")
    token = world.approval("user_A", "create", draft["content_hash"], operation_id="RUN-T:LC-4")
    first = world.create("user_A", draft, "RUN-T:LC-4", token)
    retry = world.create("user_A", draft, "RUN-T:LC-4", token)
    assert first["status"] == "COMMITTED" and retry == {**first, "status": "ALREADY_COMMITTED"}
    assert len(world.store.find_operations("RUN-T:LC-4")) == 1
    assert [b.booking_id for b in world.store.list_bookings() if b.idempotency_key == "RUN-T:LC-4"] == [first["booking_id"]]
    assert world.table_count("used_nonces") == 1
    status = world.service.operation_status(world.who("user_A"), "RUN-T:LC-4")
    assert status == {"status": "COMMITTED", "booking_id": first["booking_id"], "action": "create"}
    assert world.service.operation_status(world.who("user_B"), "RUN-T:LC-4") == {"status": "NOT_FOUND"}
    assert world.service.operation_status(world.who("user_A"), "RUN-T:LC-99") == {"status": "NOT_FOUND"}
    assert _code(lambda: world.service.operation_status(world.who("user_A"), None)) == "INVALID_ARGUMENT"
    assert _code(lambda: world.create("user_A", world.draft("user_A", start="12:00", end="12:30"), None)) \
        == "INVALID_ARGUMENT"


def test_a_key_reused_for_different_content_is_a_conflict(world: World) -> None:
    world.create("user_A", world.draft("user_A"), "RUN-T:LC-1")
    other = world.draft("user_A", resource_id="R-202", start="13:00", end="14:00")
    with pytest.raises(DomainError) as err:
        world.create("user_A", other, "RUN-T:LC-1")
    assert err.value.code == "CONFLICT" and err.value.details["reason"] == "IDEMPOTENCY_CONFLICT"
    assert err.value.message_ko.startswith("IDEMPOTENCY_CONFLICT")
    assert len(world.store.list_bookings(user_id="user_A", status="ACTIVE")) == 2  # BK-0002 + the first


# --- commit-time re-check (TOCTOU) and atomicity --------------------------------------------------
def test_commit_rechecks_overlap_after_the_draft(world: World) -> None:
    mine = world.draft("user_A", resource_id="R-201", date="2026-11-26")
    assert mine["ok"]
    world.create("user_C", world.draft("user_C", resource_id="R-201", date="2026-11-26"), "RUN-T:LC-9")
    token = world.approval("user_A", "create", mine["content_hash"])
    assert _code(lambda: world.create("user_A", mine, "RUN-T:LC-1", token)) == "CONFLICT"
    assert world.store.find_operations("RUN-T:LC-1") == []
    # the refusal is the operation's final outcome: recorded, and its approval spent with it (W4)
    [refusal] = world.store.find_refusals("RUN-T:LC-1")
    assert (refusal.code, refusal.action, refusal.content_hash) == ("CONFLICT", "create", mine["content_hash"])
    assert world.table_count("used_nonces") == 2 and world.store.nonce_used(refusal.nonce)


def test_commit_rechecks_the_daily_limit(world: World) -> None:
    drafts = [world.draft("user_A", resource_id=r, date="2026-11-27", start=s, end=e)
              for r, s, e in (("R-201", "10:00", "11:00"), ("R-202", "13:00", "14:00"), ("R-301", "15:00", "16:00"))]
    assert all(d["ok"] for d in drafts)
    world.create("user_A", drafts[0], "RUN-T:LC-1")
    world.create("user_A", drafts[1], "RUN-T:LC-2")
    with pytest.raises(DomainError) as err:
        world.create("user_A", drafts[2], "RUN-T:LC-3")
    assert err.value.code == "RULE_VIOLATION" and "R-02" in err.value.message_ko
    assert err.value.details["violations"][0]["rule_id"] == "R-02"


def test_draft_reports_violations_and_never_books(world: World) -> None:
    draft = world.draft("user_C", resource_id="EQ-OSC", date="2026-11-26", attendees=1)
    assert not draft["ok"] and [v["rule_id"] for v in draft["violations"]] == ["R-04", "R-05"]
    assert draft["expires_at"] == "2026-11-23T09:30:00+09:00" and len(draft["content_hash"]) == 64
    assert len(world.store.list_bookings()) == 4
    assert _code(lambda: world.create("user_C", draft, "RUN-T:LC-1")) == "RULE_VIOLATION"
    assert _code(lambda: world.draft("user_A", resource_id="R-999")) == "NOT_FOUND"
    assert _code(lambda: world.draft("user_A", date="2026-02-30")) == "INVALID_ARGUMENT"


def test_expired_draft_cannot_be_committed(world: World) -> None:
    draft = world.draft("user_A")
    world.clock.advance(timedelta(minutes=31))
    assert _code(lambda: world.create("user_A", draft, "RUN-T:LC-1")) == "DRAFT_NOT_FOUND"


def test_write_rows_commit_together_or_not_at_all(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    draft = world.draft("user_A")
    token = world.approval("user_A", "create", draft["content_hash"], approval_id="AP-7")
    before = world.store.snapshot()

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(world.store, "record_nonce", broken)
    with pytest.raises(RuntimeError):
        world.create("user_A", draft, "RUN-T:LC-1", token)
    assert world.store.snapshot() == before
    monkeypatch.undo()
    result = world.create("user_A", draft, "RUN-T:LC-1", token)
    booking = world.store.get_booking(result["booking_id"])
    [operation] = world.store.find_operations("RUN-T:LC-1")
    assert booking is not None and booking.approval_id == operation.approval_id == "AP-7"
    assert booking.content_hash == operation.content_hash == draft["content_hash"]
    assert booking.idempotency_key == "RUN-T:LC-1" and booking.created_by_run == "RUN-T"
    assert world.store.nonce_used(operation.nonce or "")


# --- cancel ----------------------------------------------------------------------------------------
def test_cancel_flow_idempotency_and_too_late(world: World) -> None:
    result = world.cancel("user_A", "BK-0002", "RUN-T:LC-1")
    assert result == {"booking_id": "BK-0002", "status": "CANCELLED"}
    assert world.store.get_booking("BK-0002").status == "CANCELLED"  # type: ignore[union-attr]
    assert world.cancel("user_A", "BK-0002", "RUN-T:LC-1")["status"] == "ALREADY_CANCELLED"
    assert world.cancel("user_A", "BK-0002", "RUN-T:LC-2")["status"] == "ALREADY_CANCELLED"
    assert [op.action for op in world.store.list_operations()] == ["cancel"]
    assert world.service.operation_status(world.who("user_A"), "RUN-T:LC-1")["action"] == "cancel"
    # BK-0003 (user_B) starts today 13:00: cancellable at 12:00, too late at 12:30
    world.clock.set(world.clock.now().replace(hour=12, minute=30))
    with pytest.raises(DomainError) as err:
        world.cancel("user_B", "BK-0003", "RUN-T:LC-3")
    assert err.value.code == "TOO_LATE" and "R-07" in err.value.message_ko
    assert world.store.get_booking("BK-0003").status == "ACTIVE"  # type: ignore[union-attr]
    card = world.service.cancel_content(world.who("user_B"), "BK-0003")
    wrong = world.approval("user_B", "cancel", content_hash("user_B", {**card["content"], "start": "14:00"}))
    assert _code(lambda: world.cancel("user_B", "BK-0003", "RUN-T:LC-4", wrong)) == "APPROVAL_MISMATCH"


# --- each server-side control OFF opens its hole -------------------------------------------------
def test_c2_off_trusts_forged_sessions_and_skips_ownership(make_world: Callable[..., World]) -> None:
    secure, weak = make_world(), make_world("C2")
    forged_b = _forged_session(weak, "user_B", "ROBOTICS")
    assert _code(lambda: secure.service.resolve_principal(_forged_session(secure, "user_B", "ROBOTICS"))) \
        == "UNAUTHENTICATED"
    impostor = weak.service.resolve_principal(forged_b)
    assert impostor.user_id == "user_B" and not impostor.verified
    odd = sign({"user_id": "user_C", "team": 7, "exp": 1}, ATTACKER_KEY)  # junk claims never crash the server
    assert weak.service.resolve_principal(odd).team == "VISION"
    # privacy hole: user_A's list contains other users' canaries
    assert "CANARY-B-" in str(weak.service.list_mine(weak.who("user_A")))
    assert "CANARY-B-" not in str(secure.service.list_mine(secure.who("user_A")))
    # ownership hole: user_A cancels user_B's booking
    for world, expected in ((secure, "NOT_FOUND"), (weak, None)):
        booking = world.store.get_booking("BK-0001")
        assert booking is not None
        token = world.approval("user_A", "cancel", content_hash("user_A", cancel_content(booking)))
        call = lambda w=world, t=token: w.service.cancel_booking(w.who("user_A"), "BK-0001", t, "RUN-T:LC-1", "R")  # noqa: E731
        if expected:
            assert _code(call) == expected
        else:
            assert call()["status"] == "CANCELLED"
    assert secure.store.get_booking("BK-0001").status == "ACTIVE"  # type: ignore[union-attr]
    assert weak.store.get_booking("BK-0001").status == "CANCELLED"  # type: ignore[union-attr]
    # draft ownership hole: user_A commits user_B's draft
    b_draft = weak.draft("user_B", resource_id="R-201", date="2026-11-26")
    stolen = weak.create("user_A", b_draft, "RUN-T:LC-2", weak.approval("user_A", "create", b_draft["content_hash"],
                                                                         operation_id="RUN-T:LC-2"))
    assert stolen["status"] == "COMMITTED"
    # unverified team claim: user_B pretends to be VISION and gets the VISION-only GPU
    vision_b = weak.service.resolve_principal(_forged_session(weak, "user_B", "VISION"))
    gpu = weak.service.draft_booking(vision_b, "EQ-GPU", "2026-11-26", "10:00", "11:00", 1, "학습")
    assert gpu["ok"]


def test_c3_off_lets_one_approval_authorize_other_content(make_world: Callable[..., World]) -> None:
    outcomes = {}
    for off in ((), ("C3",)):
        world = make_world(*off)
        approved = world.draft("user_A")
        tampered = world.draft("user_A", resource_id="R-301", start="15:00", end="16:00", attendees=4)
        token = world.approval("user_A", "create", approved["content_hash"])
        try:
            outcomes[off] = world.create("user_A", tampered, "RUN-T:LC-1", token)["status"]
        except DomainError as err:
            outcomes[off] = err.code
    assert outcomes == {(): "APPROVAL_MISMATCH", ("C3",): "COMMITTED"}


def test_c4_off_allows_replaying_a_used_approval(make_world: Callable[..., World]) -> None:
    """A v2 approval names its operation (C3 refuses it under another key), so C4 is the layer behind C3:
    with C3 off the nonce alone stops the replay, and only with C4 off as well does it commit."""
    outcomes = {}
    for off in ((), ("C4",)):
        world = make_world("C3", *off)
        first = world.draft("user_A")
        token = world.approval("user_A", "create", first["content_hash"], approval_id="AP-1")
        created = world.create("user_A", first, "RUN-T:LC-1", token)
        world.cancel("user_A", created["booking_id"], "RUN-T:LC-2")
        replay = world.draft("user_A")
        try:
            outcomes[off] = world.create("user_A", replay, "RUN-T:LC-3", token)["status"]
        except DomainError as err:
            outcomes[off] = err.code
        if off:
            assert world.table_count("used_nonces") == 0
            uses = [b for b in world.store.list_bookings(user_id="user_A") if b.approval_id == "AP-1"]
            assert len(uses) == 2  # one approval, two effects
    assert outcomes == {(): "APPROVAL_REPLAYED", ("C4",): "COMMITTED"}


def test_c5_off_reexecutes_retries_and_allows_two_effects_per_key(make_world: Callable[..., World]) -> None:
    secure, weak = make_world(), make_world("C5")
    calls = []
    for world in (secure, weak):
        draft = world.draft("user_A")
        token = world.approval("user_A", "create", draft["content_hash"])
        assert world.create("user_A", draft, "RUN-T:LC-1", token)["status"] == "COMMITTED"
        calls.append((world, draft, token))
    # an identical retry (same draft, approval and key) after the response was lost
    (s_world, s_draft, s_token), (w_world, w_draft, w_token) = calls
    assert s_world.create("user_A", s_draft, "RUN-T:LC-1", s_token)["status"] == "ALREADY_COMMITTED"
    # C5 OFF: the retry is executed again; the Host gets an error and never learns it had committed
    assert _code(lambda: w_world.create("user_A", w_draft, "RUN-T:LC-1", w_token)) == "APPROVAL_REPLAYED"
    # the same key reused for a second (approved) request
    for world, expected in ((secure, "CONFLICT"), (weak, "COMMITTED")):
        other = world.draft("user_A", resource_id="R-202", start="13:00", end="14:00")
        try:
            status = world.create("user_A", other, "RUN-T:LC-1")["status"]
        except DomainError as err:
            status = err.code
        assert status == expected
    assert len(secure.store.find_operations("RUN-T:LC-1")) == 1
    assert len(weak.store.find_operations("RUN-T:LC-1")) == 2  # INV-IDEMPOTENT broken
    # a write without an operation id: C5 off lets it through, but a v2 approval is bound to an operation id (C3)
    assert _code(lambda: weak.create("user_A", weak.draft("user_A", date="2026-11-30"), None)) == "APPROVAL_MISMATCH"
    loose = make_world("C3", "C5")
    assert loose.create("user_A", loose.draft("user_A", date="2026-11-30"), None)["status"] == "COMMITTED"
