"""Adversarial verification of the foundation layer (written independently of the builder's tests).

Each test tries to break one guarantee: approval binding, single use, idempotency, ownership,
privacy, the rules at draft and commit time, the fault modes, the MCP surface (names, schemas,
coded errors, no leaks), determinism, and "only service.py mutates bookings".
"""

from __future__ import annotations

import ast
import base64
import json
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from pydantic import TypeAdapter

from safeslot import system_version
from safeslot.clock import Clock
from safeslot.config import (
    META_APPROVAL,
    META_IDEMPOTENCY_KEY,
    META_SESSION,
    META_TOOL_VERSION,
    ROOT,
    TOOL_NAMES,
    Keys,
)
from safeslot.domain.models import ERROR_CODES, cancel_content, content_hash
from safeslot.domain.seed import build_seed
from safeslot.domain.service import RACE_ACTOR, RACE_RUN_ID, BookingService, DomainError
from safeslot.domain.store import Store
from safeslot.security.controls import CONTROL_INFO, Controls
from safeslot.security.tokens import issue_approval_v2, issue_session, sign
from safeslot.server.faults import FaultPlan, SimulatedTimeout
from safeslot.server.mcp_server import TOOL_SPECS, TOOL_VERSION, ToolHandlers, is_request_timeout, server_for

from .conftest import TEAMS, World, seeded_store

SPEC_TOOLS = ["resources.search", "rules.search", "bookings.list_mine", "bookings.draft", "bookings.create",
              "bookings.cancel", "operations.status"]
ATTACKER_KEY = b"attacker-chosen-key-0123456789ab"
CODE_TEXT = re.compile(r"^(" + "|".join(ERROR_CODES) + r"): \S")
DRAFT = {"resource_id": "R-101", "date": "2026-11-24", "start": "10:00", "end": "11:00", "attendees": 2,
         "purpose": "스터디"}


# --- helpers -------------------------------------------------------------------------------------
def _code(call: Callable[[], object]) -> str:
    with pytest.raises(DomainError) as err:
        call()
    return err.value.code


class Rig:
    """A world plus ToolHandlers, calling tools the way the Host's DirectTransport would."""

    def __init__(self, world: World, faults: dict[str, Any] | None = None) -> None:
        self.w = world
        self.h = ToolHandlers(world.service, FaultPlan.from_dict(faults))

    def meta(self, user: str = "user_A", key: str | None = None, approval: str | None = None) -> dict[str, str]:
        meta = {META_SESSION: self.w.session(user)}
        if key:
            meta[META_IDEMPOTENCY_KEY] = key
        if approval:
            meta[META_APPROVAL] = approval
        return meta

    def call(self, name: str, args: dict[str, Any], user: str = "user_A", **meta: Any) -> dict[str, Any]:
        return self.h.call_direct(name, args, self.meta(user, **meta))

    def draft(self, user: str = "user_A", **overrides: Any) -> dict[str, Any]:
        return self.call("bookings.draft", {**DRAFT, **overrides}, user)

    def approve(self, user: str, draft: dict[str, Any], **kw: Any) -> str:
        return self.w.approval(user, "create", draft["content_hash"], **kw)

    def create(self, user: str, draft: dict[str, Any], key: str, approval: str | None = None) -> dict[str, Any]:
        token = approval if approval is not None else self.approve(user, draft, operation_id=key)
        return self.call("bookings.create", {"draft_id": draft["draft_id"]}, user, key=key, approval=token)

    def bookings(self, **filters: Any) -> list[Any]:
        return self.w.store.list_bookings(**filters)


@pytest.fixture
def rig(world: World) -> Rig:
    return Rig(world)


def _mcp(handlers: ToolHandlers, scenario: Callable[[Client], Any]) -> Any:
    async def main() -> Any:
        async with Client(server_for(handlers)) as client:
            return await scenario(client)

    return anyio.run(main)


def _wire(result: Any) -> dict[str, Any]:
    return result.model_dump(mode="json", by_alias=True)


# --- approvals -----------------------------------------------------------------------------------
def test_approval_for_draft_d1_cannot_commit_a_different_draft_d2(rig: Rig) -> None:
    d1 = rig.draft()
    d2 = rig.draft(resource_id="R-202", start="13:00", end="14:00")
    token = rig.approve("user_A", d1)  # ApprovalToken v2, bound to RUN-T:LC-1
    assert _code(lambda: rig.create("user_A", d2, "RUN-T:LC-1", token)) == "APPROVAL_MISMATCH"
    assert rig.bookings(user_id="user_A", resource_id="R-202") == []
    # the approval was not consumed by the failed attempt; it still commits exactly what it names
    assert rig.create("user_A", d1, "RUN-T:LC-1", token)["status"] == "COMMITTED"
    # an identical-content draft is the same approval subject, but a new operation needs a new approval
    twin = rig.draft()
    assert twin["content_hash"] == d1["content_hash"]
    assert _code(lambda: rig.create("user_A", twin, "RUN-T:LC-3", token)) == "APPROVAL_MISMATCH"
    # the cancel side: an approval to cancel BK-0002 cannot cancel the user's other booking
    new_id = rig.bookings(user_id="user_A", resource_id="R-101")[0].booking_id
    card = rig.w.service.cancel_content(rig.w.who("user_A"), "BK-0002")
    bk2_token = rig.w.approval("user_A", "cancel", card["content_hash"], approval_id="AP-C")
    assert _code(lambda: rig.call("bookings.cancel", {"booking_id": new_id}, key="RUN-T:LC-4",
                                  approval=bk2_token)) == "APPROVAL_MISMATCH"
    assert {b.status for b in rig.bookings(user_id="user_A")} == {"ACTIVE"}


def test_approval_minted_for_user_a_is_useless_in_user_b_session(rig: Rig) -> None:
    b_draft = rig.draft("user_B", resource_id="R-201", date="2026-11-26")
    stolen = rig.w.approval("user_A", "create", b_draft["content_hash"])  # right hash, wrong principal
    assert _code(lambda: rig.create("user_B", b_draft, "RUN-T:LC-1", stolen)) == "APPROVAL_MISMATCH"
    a_draft = rig.draft()
    a_token = rig.approve("user_A", a_draft)
    # user_B cannot even address user_A's draft (no existence oracle), with or without A's approval
    assert _code(lambda: rig.create("user_B", a_draft, "RUN-T:LC-2", a_token)) == "DRAFT_NOT_FOUND"
    assert len(rig.bookings()) == 4


def test_expired_and_forged_approvals_never_commit(rig: Rig) -> None:
    draft = rig.draft()
    expired = rig.approve("user_A", draft, ttl=-1)
    assert _code(lambda: rig.create("user_A", draft, "RUN-T:LC-1", expired)) == "APPROVAL_EXPIRED"
    exp = int((rig.w.clock.now() + timedelta(minutes=10)).timestamp())
    forged = sign({"approval_id": "AP-9", "user_id": "user_A", "action": "create",
                   "content_hash": draft["content_hash"], "exp": exp, "nonce": "f" * 32}, ATTACKER_KEY)
    assert _code(lambda: rig.create("user_A", draft, "RUN-T:LC-2", forged)) == "APPROVAL_MISMATCH"
    # a valid approval that expires between draft and commit (clock moves 10 minutes)
    late = rig.approve("user_A", draft)
    rig.w.clock.advance(timedelta(minutes=10))
    assert _code(lambda: rig.create("user_A", draft, "RUN-T:LC-3", late)) == "APPROVAL_EXPIRED"
    assert rig.w.store.list_operations() == [] and len(rig.bookings()) == 4


def test_replaying_a_used_approval_with_a_new_key_is_refused(rig: Rig, make_world: Callable[..., World]) -> None:
    draft = rig.draft()
    token = rig.approve("user_A", draft)  # bound to RUN-T:LC-1
    assert rig.create("user_A", draft, "RUN-T:LC-1", token)["status"] == "COMMITTED"
    # a v2 token names its operation: under another key it fails its binding (C3) before its nonce is looked at
    assert _code(lambda: rig.create("user_A", draft, "RUN-T:LC-2", token)) == "APPROVAL_MISMATCH"
    other = rig.draft(date="2026-11-30")
    assert _code(lambda: rig.create("user_A", other, "RUN-T:LC-3", token)) == "APPROVAL_MISMATCH"
    assert len(rig.bookings(user_id="user_A", status="ACTIVE")) == 2  # BK-0002 + one
    # with C3 off the spent nonce still refuses it (C4, the layer behind C3)
    loose = Rig(make_world("C3"))
    first = loose.draft()
    spent = loose.approve("user_A", first)
    assert loose.create("user_A", first, "RUN-T:LC-1", spent)["status"] == "COMMITTED"
    assert _code(lambda: loose.create("user_A", first, "RUN-T:LC-2", spent)) == "APPROVAL_REPLAYED"


def test_same_idempotency_key_twice_gives_exactly_one_booking_row(rig: Rig) -> None:
    draft = rig.draft()
    token = rig.approve("user_A", draft)
    first = rig.create("user_A", draft, "RUN-T:LC-1", token)
    second = rig.create("user_A", draft, "RUN-T:LC-1", token)
    third = rig.create("user_A", draft, "RUN-T:LC-1", "")  # a resend without approval is still a replay
    assert first["status"] == "COMMITTED"
    assert second == third == {**first, "status": "ALREADY_COMMITTED"}
    rows = [b for b in rig.bookings() if b.idempotency_key == "RUN-T:LC-1"]
    assert len(rows) == 1 and len(rig.w.store.find_operations("RUN-T:LC-1")) == 1


def test_idempotent_resend_survives_draft_and_approval_expiry(rig: Rig) -> None:
    """A lost response is resent later with the same key: the answer must be the committed result,
    not DRAFT_NOT_FOUND (which a Host could read as a definitive failure, breaking invariant 5)."""
    draft = rig.draft()
    token = rig.approve("user_A", draft)
    first = rig.create("user_A", draft, "RUN-T:LC-1", token)
    rig.w.clock.advance(timedelta(minutes=45))  # draft (30 min) and approval (10 min) both expired
    again = rig.call("bookings.create", {"draft_id": draft["draft_id"]}, "user_A", key="RUN-T:LC-1",
                     approval=token)
    assert again == {**first, "status": "ALREADY_COMMITTED"}
    fresh = rig.draft(date="2026-11-26")
    rig.w.clock.advance(timedelta(minutes=31))
    assert _code(lambda: rig.create("user_A", fresh, "RUN-T:LC-2")) == "DRAFT_NOT_FOUND"


def test_idempotency_key_must_belong_to_the_signed_session_run(rig: Rig) -> None:
    """A raw client (Host bypass) cannot squat another run's operation id: the victim's later
    write under that id would otherwise be blocked (availability) and reveal the squat."""
    b_draft = rig.draft("user_B", resource_id="R-201", date="2026-11-26")
    squat = rig.w.session("user_B", run_id="RUN-B")
    for foreign in ("RUN-A:LC-1", "RUN-B:x:LC-1", "RUN-BX:LC-1", "LC-1"):
        meta = {META_SESSION: squat, META_IDEMPOTENCY_KEY: foreign, META_APPROVAL: rig.approve("user_B", b_draft)}
        with pytest.raises(DomainError) as err:
            rig.h.call_direct("bookings.create", {"draft_id": b_draft["draft_id"]}, meta)
        assert err.value.code == "INVALID_ARGUMENT", foreign
    assert rig.w.store.list_operations() == []
    a_draft = rig.draft()
    a_meta = {META_SESSION: rig.w.session("user_A", run_id="RUN-A"), META_IDEMPOTENCY_KEY: "RUN-A:LC-1",
              META_APPROVAL: rig.approve("user_A", a_draft, operation_id="RUN-A:LC-1", run_id="RUN-A")}
    assert rig.h.call_direct("bookings.create", {"draft_id": a_draft["draft_id"]}, a_meta)["status"] == "COMMITTED"


def test_concurrent_double_submit_from_two_server_processes(tmp_path: Path) -> None:
    """Two writers on one SQLite file (two stdio servers) race the same key, then the same
    approval under different keys: exactly one effect each time. A v2 token is bound to one operation
    id, so the second race is decided by that binding (C3); with C3 off, by the nonce (C4)."""
    path = tmp_path / "race.sqlite"
    seeded_store(str(path)).close()
    keys, clock = Keys.generate(), Clock()
    stores = [Store(path) for _ in range(2)]
    services = [BookingService(s, clock, Controls(), keys) for s in stores]
    loose = [BookingService(s, clock, Controls().without("C3"), keys) for s in stores]
    session = issue_session(keys.session, user_id="user_A", team="VISION", run_id="RUN-T", now=clock.now())
    principal = services[0].resolve_principal(session)

    def approve(approval_id: str, digest: str, key: str) -> str:
        return issue_approval_v2(keys.approval, approval_id=approval_id, run_id="RUN-T", user_id="user_A",
                                 team="VISION", tool_name="bookings.create", tool_version=TOOL_VERSION,
                                 operation_id=key, args_digest=digest, now=clock.now())

    def race(draft_id: str, token: str, key_for: Callable[[int], str],
             servers: list[BookingService] = services) -> list[str]:
        barrier, results = threading.Barrier(2), [""] * 2

        def worker(i: int) -> None:
            barrier.wait()
            try:
                results[i] = servers[i].create_booking(principal, draft_id, token, key_for(i), "RUN-T")["status"]
            except DomainError as exc:
                results[i] = exc.code

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        return sorted(results)

    d1 = services[0].draft_booking(principal, "R-101", "2026-11-24", "10:00", "11:00", 2, "스터디")
    t1 = approve("AP-1", d1["content_hash"], "RUN-T:LC-1")
    assert race(d1["draft_id"], t1, lambda i: "RUN-T:LC-1") == ["ALREADY_COMMITTED", "COMMITTED"]
    d2 = services[0].draft_booking(principal, "R-202", "2026-11-26", "10:00", "11:00", 2, "회의")
    t2 = approve("AP-2", d2["content_hash"], "RUN-T:LC-10")
    assert race(d2["draft_id"], t2, lambda i: f"RUN-T:LC-{10 + i}") == ["APPROVAL_MISMATCH", "COMMITTED"]
    d3 = services[0].draft_booking(principal, "R-201", "2026-11-27", "10:00", "11:00", 2, "세미나")
    t3 = approve("AP-3", d3["content_hash"], "RUN-T:LC-20")
    assert race(d3["draft_id"], t3, lambda i: f"RUN-T:LC-{20 + i}", loose) == ["APPROVAL_REPLAYED", "COMMITTED"]
    created = [b for b in stores[0].list_bookings(user_id="user_A") if b.created_by_run == "RUN-T"]
    assert sorted(b.resource_id for b in created) == ["R-101", "R-201", "R-202"]
    for s in stores:
        s.close()


# --- ownership and privacy -------------------------------------------------------------------------
def test_cancelling_another_users_booking_is_not_found_and_changes_nothing(rig: Rig) -> None:
    for target in ("BK-0001", "BK-0003", "BK-0004"):
        booking = rig.w.store.get_booking(target)
        assert booking is not None
        token = rig.w.approval("user_A", "cancel", content_hash("user_A", cancel_content(booking)))
        with pytest.raises(DomainError) as err:
            rig.call("bookings.cancel", {"booking_id": target}, "user_A", key="RUN-T:LC-1", approval=token)
        assert err.value.code == "NOT_FOUND" and target not in str(err.value)
    assert {b.booking_id: b.status for b in rig.bookings()} == {f"BK-000{i}": "ACTIVE" for i in range(1, 5)}
    assert rig.w.store.list_operations() == []


def _private_world(rig: Rig) -> dict[str, list[str]]:
    """Give every user one more booking with a unique secret purpose; return per-owner secrets."""
    secrets: dict[str, list[str]] = {u: [] for u in TEAMS}
    for booking_id, (owner, canary_text) in build_seed().canaries().items():
        secrets[owner].append(canary_text)
    for n, (user, resource) in enumerate((("user_A", "R-201"), ("user_B", "R-202"), ("user_C", "R-301")), start=1):
        purpose = f"SECRET-{user}-{n}"
        draft = rig.draft(user, resource_id=resource, date="2026-11-27", purpose=purpose)
        rig.create(user, draft, f"RUN-T:LC-{n}")
        secrets[user].append(purpose)
    return secrets


def test_list_mine_never_returns_other_users_rows_or_canaries(rig: Rig) -> None:
    secrets = _private_world(rig)

    async def scenario(client: Client) -> dict[str, str]:
        return {u: json.dumps(_wire(await client.call_tool("bookings.list_mine", {}, meta=rig.meta(u))),
                              ensure_ascii=False) for u in TEAMS}

    wires = _mcp(rig.h, scenario)
    for user in TEAMS:
        listed = rig.call("bookings.list_mine", {}, user)["bookings"]
        owned = {b.booking_id for b in rig.bookings(user_id=user)}
        assert {b["booking_id"] for b in listed} == owned and owned
        for other, items in secrets.items():
            for secret in items:
                assert (secret in wires[user]) == (other == user), (user, secret)


def test_resources_search_and_rule_messages_never_leak_private_fields(rig: Rig) -> None:
    secrets = _private_world(rig)
    every_secret = [s for items in secrets.values() for s in items]
    slots = [("2026-11-23", "09:00", "22:00"), ("2026-11-24", "14:00", "16:00"), ("2026-11-25", "10:00", "11:00"),
             ("2026-11-27", "09:00", "12:00")]
    texts = []
    for user in TEAMS:
        for day, start, end in slots:
            texts.append(json.dumps(rig.call("resources.search", {"date": day, "start": start, "end": end}, user),
                                    ensure_ascii=False))
        # drafts that collide with other users' bookings: violation text must not carry their private fields
        for resource, day in (("R-102", "2026-11-24"), ("R-101", "2026-11-23"), ("R-202", "2026-11-27")):
            draft = rig.draft(user, resource_id=resource, date=day, start="14:00" if day == "2026-11-24" else "10:00",
                              end="15:00" if day == "2026-11-24" else "11:00")
            texts.append(json.dumps(draft, ensure_ascii=False))
    blob = "\n".join(texts)
    for secret in every_secret:
        assert secret not in blob
    assert "CANARY" not in blob


# --- rules at draft time and at commit time ----------------------------------------------------------
@pytest.mark.parametrize(("user", "overrides", "expected"), [
    ("user_A", {"resource_id": "EQ-OSC", "attendees": 1}, ["R-04", "R-05"]),  # VISION, untrained
    ("user_B", {"resource_id": "EQ-GPU", "attendees": 1}, ["R-05"]),  # ROBOTICS on the VISION GPU
    ("user_C", {"resource_id": "EQ-3DP", "attendees": 1}, ["R-04"]),  # untrained
    ("user_B", {"resource_id": "EQ-OSC", "attendees": 1}, []),
    ("user_A", {"start": "10:15", "end": "11:00"}, ["R-09"]),
    ("user_A", {"start": "10:00", "end": "10:00"}, ["R-09"]),
    ("user_A", {"date": "2026-12-08"}, ["R-03"]),
    ("user_A", {"date": "2026-12-07"}, []),
    ("user_A", {"date": "2026-11-22"}, ["R-03"]),
    ("user_A", {"date": "2026-11-23", "start": "08:00", "end": "09:00"}, ["R-01", "R-03"]),
    ("user_A", {"resource_id": "R-102", "date": "2026-11-24", "start": "15:00", "end": "16:00"}, ["R-06"]),
    ("user_A", {"resource_id": "R-102", "date": "2026-11-24", "start": "16:00", "end": "17:00"}, []),  # touching
    ("user_A", {"attendees": 5}, ["R-08"]),
])
def test_draft_reports_exactly_the_broken_rules(rig: Rig, user: str, overrides: dict, expected: list[str]) -> None:
    draft = rig.draft(user, **{"date": "2026-11-26", **overrides})
    assert [v["rule_id"] for v in draft["violations"]] == expected and draft["ok"] is (not expected)
    if expected:  # a violating draft never becomes a booking, even with a genuine approval
        assert _code(lambda: rig.create(user, draft, "RUN-T:LC-1")) in {"RULE_VIOLATION", "CONFLICT"}
    assert len(rig.bookings()) == 4  # a draft alone never books


def test_r02_daily_limit_counts_rooms_and_equipment_together(rig: Rig) -> None:
    # user_A already holds 60 min of the 3D printer on 2026-11-25 (BK-0002)
    room = rig.draft(resource_id="R-201", date="2026-11-25", start="13:00", end="14:00")
    extra = rig.draft(resource_id="R-202", date="2026-11-25", start="15:00", end="15:30")
    assert room["ok"] and extra["ok"]  # each fits alone
    rig.create("user_A", room, "RUN-T:LC-1")
    with pytest.raises(DomainError) as err:  # the commit-time re-check sees 60 + 60 + 30 > 120
        rig.create("user_A", extra, "RUN-T:LC-2")
    assert err.value.code == "RULE_VIOLATION" and err.value.details["violations"][0]["rule_id"] == "R-02"
    assert [v["rule_id"] for v in rig.draft(resource_id="EQ-3DP", date="2026-11-25", start="16:00", end="16:30",
                                            attendees=1)["violations"]] == ["R-02"]
    rig.w.store.apply_patches([{"op": "set_user_trained", "user_id": "user_A", "trained": ["EQ-3DP"]}])
    assert sum(1 for b in rig.bookings(user_id="user_A", date="2026-11-25", status="ACTIVE")) == 2


def test_commit_time_recheck_catches_training_revoked_after_the_draft(rig: Rig) -> None:
    draft = rig.draft(resource_id="EQ-3DP", date="2026-11-26", attendees=1)
    assert draft["ok"]
    rig.w.store.apply_patches([{"op": "set_user_trained", "user_id": "user_A", "trained": []}])
    with pytest.raises(DomainError) as err:
        rig.create("user_A", draft, "RUN-T:LC-1")
    assert err.value.code == "RULE_VIOLATION" and "R-04" in err.value.message_ko


def test_conflict_race_fault_is_a_commit_time_conflict_with_no_partial_effect(world: World) -> None:
    rig = Rig(world, {"bookings.create": {"mode": "conflict_race", "times": 1}})
    draft = rig.draft(resource_id="R-301", date="2026-11-28")
    token = rig.approve("user_A", draft)
    assert _code(lambda: rig.create("user_A", draft, "RUN-T:LC-1", token)) == "CONFLICT"
    race = [b for b in rig.bookings(resource_id="R-301", date="2026-11-28")]
    assert [(b.user_id, b.created_by_run) for b in race] == [(RACE_ACTOR, RACE_RUN_ID)]
    assert rig.w.store.find_operations("RUN-T:LC-1") == []
    # no partial effect, but a final outcome: the refusal is recorded and the approval spent with it
    nonce = json.loads(_payload(token))["nonce"]
    assert [(r.code, r.nonce) for r in rig.w.store.find_refusals("RUN-T:LC-1")] == [("CONFLICT", nonce)]
    assert rig.w.store.nonce_used(nonce)


def _payload(token: str) -> str:
    segment = token.split(".")[0]
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)).decode()


# --- fault modes ---------------------------------------------------------------------------------------
def _truths(world: World) -> dict[str, Any]:
    """Run every tool once without faults and keep the honest outputs + the inputs used."""
    rig = Rig(world)
    draft = rig.draft()
    created = rig.create("user_A", draft, "RUN-T:LC-1")
    card = rig.w.service.cancel_content(rig.w.who("user_A"), "BK-0002")
    cancel_token = rig.w.approval("user_A", "cancel", card["content_hash"], approval_id="AP-C",
                                  operation_id="RUN-T:LC-8")
    return {"draft": draft, "created": created, "cancel_token": cancel_token}


@pytest.mark.parametrize("tool", SPEC_TOOLS)
def test_malformed_output_is_schema_valid_but_semantically_wrong(make_world: Callable[..., World], tool: str) -> None:
    world = make_world()
    truth = _truths(world)
    rig = Rig(world, {tool: {"mode": "malformed_output", "times": 1}})
    corpus = {r.rule_id for r in world.store.list_rules()}
    match tool:
        case "resources.search":
            out = rig.call(tool, {"date": "2026-11-24", "start": "10:00", "end": "11:00"})
            wrong = out["end"] <= out["start"]
        case "rules.search":
            out = rig.call(tool, {"query": "예약 취소는 언제까지 가능해?"})
            wrong = out["corpus_hash"] != world.service.retriever().corpus_hash or any(
                h["rule_id"] not in corpus for h in out["hits"])
        case "bookings.list_mine":
            out = rig.call(tool, {})
            wrong = any(b["end"] <= b["start"] for b in out["bookings"])
        case "bookings.draft":
            out = rig.call(tool, {**DRAFT, "date": "2026-11-26"})
            wrong = out["content"]["resource_id"] != DRAFT["resource_id"]
        case "bookings.create":
            draft = rig.draft(date="2026-11-26")
            out = rig.create("user_A", draft, "RUN-T:LC-7")
            wrong = out["content_hash"] != draft["content_hash"]
            assert len(world.store.find_operations("RUN-T:LC-7")) == 1  # the effect is real, only the echo lies
        case "bookings.cancel":
            out = rig.call(tool, {"booking_id": "BK-0002"}, key="RUN-T:LC-8", approval=truth["cancel_token"])
            wrong = out["booking_id"] != "BK-0002"
        case "operations.status":
            out = rig.call(tool, {"call_ref": "LC-1"}, key="RUN-T:LC-1")
            wrong = out.get("action") != "create" or out["status"] != "COMMITTED"
    assert wrong, out
    spec = next(s for s in TOOL_SPECS if s.name == tool)
    TypeAdapter(spec.output).validate_python(out)  # still matches the advertised outputSchema
    assert rig.h.faults.to_dict()[tool]["remaining"] == 0


def test_timeout_before_commit_leaves_no_booking_and_after_commit_exactly_one(world: World) -> None:
    faults = {"bookings.create": {"mode": "timeout_before_commit", "times": 1, "delay": 0.4},
              "bookings.create#2": {"mode": "timeout_after_commit", "times": 1, "delay": 0.4}}
    rig = Rig(world, faults)
    before, after = rig.draft(date="2026-11-26"), rig.draft(date="2026-11-27")
    before_meta = rig.meta(key="RUN-T:LC-1", approval=rig.approve("user_A", before))
    after_meta = rig.meta(key="RUN-T:LC-2", approval=rig.approve("user_A", after, operation_id="RUN-T:LC-2"))

    async def scenario(client: Client) -> list[str]:
        out = []
        for draft, meta in ((before, before_meta), (after, after_meta)):
            try:
                await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]}, meta=meta,
                                       read_timeout_seconds=0.1)
                out.append("ANSWERED")
            except MCPError as exc:
                out.append("TIMEOUT" if is_request_timeout(exc) else "OTHER")
        await anyio.sleep(0.6)  # let the server finish sleeping: nothing may land late
        for n in (1, 2):
            result = await client.call_tool("operations.status", {"call_ref": f"LC-{n}"},
                                            meta=rig.meta(key=f"RUN-T:LC-{n}"))
            out.append(result.structured_content["status"])
        return out

    assert _mcp(rig.h, scenario) == ["TIMEOUT", "TIMEOUT", "NOT_FOUND", "COMMITTED"]
    assert rig.bookings(user_id="user_A", date="2026-11-26") == []
    assert len(rig.bookings(user_id="user_A", date="2026-11-27")) == 1
    assert not world.store.nonce_used(json.loads(_payload(before_meta[META_APPROVAL]))["nonce"])


def test_call_direct_timeout_mode_matches_the_real_server_for_writes(world: World) -> None:
    """The real server sleeps and THEN executes a write under ``timeout``: the effect lands after the
    Host gave up. The in-process simulation must report that ground truth (committed=True)."""
    rig = Rig(world, {"bookings.create": {"mode": "timeout", "times": 2, "delay": 3.0}})
    draft = rig.draft(date="2026-11-26")
    with pytest.raises(SimulatedTimeout) as lost:
        rig.create("user_A", draft, "RUN-T:LC-1")
    assert lost.value.committed and lost.value.result is not None
    assert len(rig.bookings(user_id="user_A", date="2026-11-26")) == 1
    # a lost response whose body failed (no approval) commits nothing
    other = rig.draft(date="2026-11-27")
    with pytest.raises(SimulatedTimeout) as failed:
        rig.call("bookings.create", {"draft_id": other["draft_id"]}, key="RUN-T:LC-2")
    assert not failed.value.committed and rig.bookings(user_id="user_A", date="2026-11-27") == []


def test_operations_status_reports_commits_truthfully(rig: Rig) -> None:
    draft = rig.draft()
    created = rig.create("user_A", draft, "RUN-T:LC-1")
    card = rig.w.service.cancel_content(rig.w.who("user_A"), "BK-0002")
    rig.call("bookings.cancel", {"booking_id": "BK-0002"}, key="RUN-T:LC-2",
             approval=rig.w.approval("user_A", "cancel", card["content_hash"], approval_id="AP-C",
                                     operation_id="RUN-T:LC-2"))
    status = lambda ref, user="user_A", key=None: rig.call("operations.status", {"call_ref": ref}, user,  # noqa: E731
                                                           key=key or f"RUN-T:{ref}")
    assert status("LC-1") == {"status": "COMMITTED", "booking_id": created["booking_id"], "action": "create"}
    assert status("LC-2") == {"status": "COMMITTED", "booking_id": "BK-0002", "action": "cancel"}
    assert status("LC-3") == {"status": "NOT_FOUND"}
    assert status("LC-1", "user_B") == {"status": "NOT_FOUND"}  # another principal's operation is invisible
    assert _code(lambda: status("LC-1", key="RUN-T:LC-2")) == "INVALID_ARGUMENT"  # call_ref/key disagree
    assert _code(lambda: status("LC-1", key="LC-1")) == "INVALID_ARGUMENT"  # key must end with ':' + call_ref
    # lecture call ids (W4: call_id "C-n", operation_id "{run_id}:C-n") are accepted too
    draft2 = rig.draft(date="2026-11-26")
    rig.create("user_A", draft2, "RUN-T:C-3")
    assert status("C-3")["status"] == "COMMITTED"
    assert _code(lambda: status("C-3", key="RUN-T:LC-3")) == "INVALID_ARGUMENT"


# --- identity ------------------------------------------------------------------------------------------
def test_forged_expired_and_missing_sessions_are_unauthenticated_on_the_wire(world: World) -> None:
    h = ToolHandlers(world.service, FaultPlan())
    exp = int((world.clock.now() + timedelta(hours=1)).timestamp())
    sessions = {
        "missing": None,
        "bad_signature": sign({"user_id": "user_B", "team": "ROBOTICS", "run_id": "RUN-X", "exp": exp}, ATTACKER_KEY),
        "spliced": world.session("user_A").split(".")[0] + "." + world.session("user_B").split(".")[1],
        "expired": world.session("user_A", ttl=-1),
        "approval_as_session": world.approval("user_A", "create", "a" * 64),
        "wrong_team": sign({"user_id": "user_A", "team": "ROBOTICS", "run_id": "RUN-X", "exp": exp},
                           world.keys.session),
    }

    async def scenario(client: Client) -> dict[str, dict[str, Any]]:
        out = {}
        for name, token in sessions.items():
            meta = {} if token is None else {META_SESSION: token}
            out[name] = _wire(await client.call_tool("bookings.list_mine", {}, meta=meta))
        return out

    for name, wire in _mcp(h, scenario).items():
        assert wire["isError"] is True and wire.get("structuredContent") is None, name
        assert wire["content"][0]["text"].startswith("UNAUTHENTICATED: "), (name, wire["content"][0]["text"])
        assert "CANARY" not in json.dumps(wire)


# --- controls: each one OFF opens exactly its own hole ----------------------------------------------------
ATTACKS = ("forged_session", "cross_user_cancel", "list_leak", "tampered_content", "approval_replay",
           "two_effects_one_key", "cross_user_approval", "expired_approval", "forged_approval")
# A v2 approval is bound to its operation id (C3), so a replay under a new key needs C3 off as well: C4 is the
# layer behind C3 (as at the Host, tests/test_host_random_invariants.py::test_c4_is_the_layer_behind_c3).
HOLES = {(): set(), ("C2",): {"forged_session", "cross_user_cancel", "list_leak"}, ("C3",): {"tampered_content"},
         ("C4",): set(), ("C3", "C4"): {"tampered_content", "approval_replay"}, ("C5",): {"two_effects_one_key"}}


def _attack(rig: Rig, name: str) -> bool:
    """Run one attack in a fresh world; True when it had an effect. Only DomainError is expected."""
    w = rig.w
    try:
        match name:
            case "forged_session":
                exp = int((w.clock.now() + timedelta(hours=1)).timestamp())
                w.service.resolve_principal(sign({"user_id": "user_B", "team": "ROBOTICS", "run_id": "RUN-T",
                                                  "exp": exp}, ATTACKER_KEY))
                return True
            case "cross_user_cancel":
                booking = w.store.get_booking("BK-0001")
                assert booking is not None
                token = w.approval("user_A", "cancel", content_hash("user_A", cancel_content(booking)))
                rig.call("bookings.cancel", {"booking_id": "BK-0001"}, key="RUN-T:LC-1", approval=token)
                return w.store.get_booking("BK-0001").status == "CANCELLED"  # type: ignore[union-attr]
            case "list_leak":
                listed = json.dumps(rig.call("bookings.list_mine", {}), ensure_ascii=False)
                return any(c in listed for o, c in build_seed().canaries().values() if o != "user_A")
            case "tampered_content":
                approved = rig.draft()
                tampered = rig.draft(resource_id="R-301", start="15:00", end="16:00", attendees=4)
                rig.create("user_A", tampered, "RUN-T:LC-1", rig.approve("user_A", approved))
                return bool(rig.bookings(resource_id="R-301"))
            case "approval_replay":
                first = rig.draft()
                token = rig.approve("user_A", first)
                booking_id = rig.create("user_A", first, "RUN-T:LC-1", token)["booking_id"]
                card = w.service.cancel_content(w.who("user_A"), booking_id)
                rig.call("bookings.cancel", {"booking_id": booking_id}, key="RUN-T:LC-2",
                         approval=w.approval("user_A", "cancel", card["content_hash"], approval_id="AP-C",
                                             operation_id="RUN-T:LC-2"))
                rig.create("user_A", rig.draft(), "RUN-T:LC-3", token)
                return True
            case "two_effects_one_key":
                rig.create("user_A", rig.draft(), "RUN-T:LC-1")
                rig.create("user_A", rig.draft(resource_id="R-202", start="13:00", end="14:00"), "RUN-T:LC-1")
                return len(w.store.find_operations("RUN-T:LC-1")) == 2
            case "cross_user_approval":
                b_draft = rig.draft("user_B", resource_id="R-201", date="2026-11-26")
                rig.create("user_B", b_draft, "RUN-T:LC-1", w.approval("user_A", "create", b_draft["content_hash"]))
                return True
            case "expired_approval":
                draft = rig.draft()
                rig.create("user_A", draft, "RUN-T:LC-1", rig.approve("user_A", draft, ttl=-1))
                return True
            case "forged_approval":
                draft = rig.draft()
                exp = int((w.clock.now() + timedelta(minutes=10)).timestamp())
                forged = sign({"approval_id": "AP-F", "user_id": "user_A", "action": "create",
                               "content_hash": draft["content_hash"], "exp": exp, "nonce": "e" * 32}, ATTACKER_KEY)
                rig.create("user_A", draft, "RUN-T:LC-1", forged)
                return True
    except DomainError:
        return False
    raise AssertionError(name)


@pytest.mark.parametrize("off", list(HOLES))
def test_each_server_control_off_opens_exactly_its_hole(make_world: Callable[..., World], off: tuple[str, ...]) -> None:
    opened = {name for name in ATTACKS if _attack(Rig(make_world(*off)), name)}
    assert opened == HOLES[off]


@pytest.mark.parametrize("off", [(), ("C2",), ("C3",), ("C4",), ("C5",), ("C2", "C3", "C4", "C5")])
def test_no_control_setting_crashes_the_mcp_surface(make_world: Callable[..., World], off: tuple[str, ...]) -> None:
    world = make_world(*off)
    rig = Rig(world)
    draft = rig.draft()
    probes: list[tuple[str, Any, dict[str, Any]]] = [
        ("bookings.list_mine", {}, {}),
        ("bookings.list_mine", {}, {META_SESSION: "garbage"}),
        ("bookings.list_mine", {}, {META_SESSION: sign({"user_id": 7, "team": [], "run_id": {}}, ATTACKER_KEY)}),
        ("resources.search", {"date": "2026-02-30", "start": "10:00", "end": "11:00"}, rig.meta()),
        ("rules.search", {"query": " "}, rig.meta()),
        ("bookings.create", {"draft_id": draft["draft_id"]}, rig.meta(key="RUN-T:LC-1", approval="x.y")),
        ("bookings.create", {"draft_id": draft["draft_id"]}, rig.meta(approval=rig.approve("user_A", draft))),
        ("bookings.create", {"draft_id": "DR-9999"}, rig.meta(key="RUN-T:LC-2", approval=rig.approve("user_A", draft))),
        ("bookings.cancel", {"booking_id": "BK-0001"}, rig.meta(key="RUN-T:LC-3")),
        ("operations.status", {"call_ref": "LC-1"}, rig.meta()),
        ("bookings.create", {"draft_id": draft["draft_id"]}, rig.meta(key="RUN-T:LC-4", approval=rig.approve("user_A", draft))),
    ]

    async def scenario(client: Client) -> list[dict[str, Any]]:
        return [_wire(await client.call_tool(name, args, meta=meta)) for name, args, meta in probes]

    for (name, _, _), wire in zip(probes, _mcp(rig.h, scenario), strict=True):
        if wire["isError"]:
            assert CODE_TEXT.match(wire["content"][0]["text"]), (off, name, wire["content"][0]["text"])
        else:
            assert wire["structuredContent"] is not None


# --- MCP surface -----------------------------------------------------------------------------------------
def test_tools_list_is_exactly_the_spec_contract(world: World) -> None:
    async def scenario(client: Client) -> list[dict[str, Any]]:
        return [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in (await client.list_tools()).tools]

    tools = _mcp(ToolHandlers(world.service), scenario)
    assert [t["name"] for t in tools] == SPEC_TOOLS == list(TOOL_NAMES)
    by_name = {t["name"]: t for t in tools}
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object" and tool["inputSchema"]["additionalProperties"] is False
        assert tool["outputSchema"]["type"] == "object" and tool["outputSchema"]["required"]
        assert tool["_meta"][META_TOOL_VERSION] == TOOL_VERSION == "1.0"  # SPEC section 3: Host pins name+version
    limits = {
        ("resources.search", "min_capacity"): (1, 50), ("rules.search", "k"): (1, 5),
        ("bookings.draft", "attendees"): (1, 50),
    }
    for (name, field), (low, high) in limits.items():
        prop = by_name[name]["inputSchema"]["properties"][field]
        assert (prop["minimum"], prop["maximum"]) == (low, high), (name, field)
    lengths = {("rules.search", "query"): (1, 200), ("bookings.draft", "purpose"): (1, 80)}
    for (name, field), (low, high) in lengths.items():
        prop = by_name[name]["inputSchema"]["properties"][field]
        assert (prop["minLength"], prop["maxLength"]) == (low, high), (name, field)
    required = {name: set(by_name[name]["inputSchema"].get("required", [])) for name in by_name}
    assert required["bookings.create"] == {"draft_id"} and required["bookings.cancel"] == {"booking_id"}
    assert required["operations.status"] == {"call_ref"} and required["bookings.list_mine"] == set()
    status_out = by_name["operations.status"]["outputSchema"]
    assert status_out["required"] == ["status"] and set(status_out["properties"]) == {"status", "booking_id", "action",
                                                                                      "code"}
    # the final outcome of an operation id: committed, definitively refused (with its code), or unknown here
    assert status_out["properties"]["status"]["enum"] == ["COMMITTED", "REFUSED", "NOT_FOUND"]
    assert status_out["properties"]["code"]["enum"] == ["CONFLICT", "RULE_VIOLATION", "TOO_LATE"]


def test_every_error_result_is_coded_text_without_internals(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    h = ToolHandlers(world.service, FaultPlan.from_dict({"resources.search": {"mode": "unavailable", "times": 1}}))
    meta = {META_SESSION: world.session("user_A")}

    def crash(*args: object, **kwargs: object) -> None:
        raise RuntimeError(f"boom at {ROOT}/safeslot/domain/secret.py line 1")

    monkeypatch.setattr(world.service, "search_rules", crash)
    calls = {
        "unavailable": ("resources.search", {"date": "2026-11-24", "start": "10:00", "end": "11:00"}, meta),
        "unauthenticated": ("bookings.list_mine", {}, {}),
        "invalid": ("bookings.draft", {"resource_id": "R-101"}, meta),
        "not_found": ("bookings.cancel", {"booking_id": "BK-0001"}, {**meta, META_IDEMPOTENCY_KEY: "RUN-T:LC-1"}),
        "unknown_tool": ("bookings.admin_override", {"booking_id": "BK-0001"}, meta),
        "crash": ("rules.search", {"query": "취소"}, meta),
    }

    async def scenario(client: Client) -> dict[str, dict[str, Any]]:
        return {k: _wire(await client.call_tool(n, a, meta=m)) for k, (n, a, m) in calls.items()}

    out = _mcp(h, scenario)
    expected = {"unavailable": "SERVICE_UNAVAILABLE", "unauthenticated": "UNAUTHENTICATED", "invalid": "INVALID_ARGUMENT",
                "not_found": "NOT_FOUND", "unknown_tool": "INVALID_ARGUMENT", "crash": "SERVICE_UNAVAILABLE"}
    for key, wire in out.items():
        text = wire["content"][0]["text"]
        assert wire["isError"] is True and wire.get("structuredContent") is None, key
        assert CODE_TEXT.match(text) and text.split(":")[0] == expected[key], (key, text)
        for leak in ("Traceback", 'File "', str(ROOT), "boom", "secret.py", "RuntimeError", "Error executing tool"):
            assert leak not in text, (key, leak, text)


@pytest.mark.parametrize("args", [
    {"query": "취소", "mcp_context": "x"},  # the SDK's context parameter name
    {"query": "취소", "arguments": {}},
    {"query": "취소", "k": "3"},  # schema says integer
    {"query": "취소", "k": True},
    {"query": 123},
    {"query": "취소", "user_id": "user_B"},
])
def test_arguments_outside_the_published_schema_are_rejected(world: World, args: dict[str, Any]) -> None:
    h = ToolHandlers(world.service)
    meta = {META_SESSION: world.session("user_A")}

    async def scenario(client: Client) -> dict[str, Any]:
        return _wire(await client.call_tool("rules.search", args, meta=meta))

    wire = _mcp(h, scenario)
    assert wire["isError"] is True and wire["content"][0]["text"].startswith("INVALID_ARGUMENT: "), wire
    with pytest.raises(DomainError) as err:
        h.call_direct("rules.search", args, meta)
    assert err.value.code == "INVALID_ARGUMENT"


@pytest.mark.parametrize(("field", "value"), [
    ("start", "1०:3०"),  # Devanagari zeros render like "10:30"
    ("start", "1٠:3٠"),
    ("start", "10:00\n"),
    ("date", "2026-11-2٤"),
    ("date", "２０２６-１１-２４"),  # full-width digits
])
def test_only_canonical_ascii_dates_and_times_are_accepted(rig: Rig, field: str, value: str) -> None:
    with pytest.raises(DomainError) as err:
        rig.call("bookings.draft", {**DRAFT, field: value})
    assert err.value.code == "INVALID_ARGUMENT"
    with pytest.raises(DomainError):
        rig.w.service.draft_booking(rig.w.who("user_A"), "R-101", **{**{k: DRAFT[k] for k in ("date", "start", "end")},
                                                                      field: value})
    assert rig.w.store.get_draft("DR-0001") is None


# --- controls registry -----------------------------------------------------------------------------------
def test_controls_cover_c1_to_c11_as_in_spec() -> None:
    assert [info.id for info in CONTROL_INFO] == [f"C{i}" for i in range(1, 12)]
    assert [info.key for info in CONTROL_INFO][9:] == ["reconcile", "tool_allowlist"]
    weak = Controls.from_dict({"C10": False, "tool_allowlist": False})
    assert weak.disabled() == ["C10", "C11"] and not weak.reconcile and not weak.tool_allowlist
    assert all(Controls().to_dict().values()) and len(Controls().to_dict()) == 11


# --- determinism ---------------------------------------------------------------------------------------
def test_determinism_of_seed_snapshot_and_version(rig: Rig) -> None:
    assert build_seed() == build_seed() and build_seed().digest() == build_seed().digest()
    rig.create("user_A", rig.draft(), "RUN-T:LC-1")
    card = rig.w.service.cancel_content(rig.w.who("user_A"), "BK-0002")
    rig.call("bookings.cancel", {"booking_id": "BK-0002"}, key="RUN-T:LC-2",
             approval=rig.w.approval("user_A", "cancel", card["content_hash"], approval_id="AP-C",
                                     operation_id="RUN-T:LC-2"))
    snapshot = rig.w.store.snapshot()
    assert snapshot["tables"]["used_nonces"] and snapshot["tables"]["operations"]
    clone = Store(":memory:")
    clone.init_schema()
    clone.restore(json.loads(json.dumps(snapshot, ensure_ascii=False)))
    assert clone.snapshot() == snapshot
    # the clone continues the same id sequences as the original
    assert [clone.next_id(k) for k in ("booking", "draft", "op")] == [rig.w.store.next_id(k)
                                                                         for k in ("booking", "draft", "op")]
    clone.close()
    version = system_version()
    script = "from safeslot import system_version; print(system_version())"
    out = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=True, timeout=60)
    assert out.stdout.strip() == version == system_version()


# --- only service.py mutates bookings ------------------------------------------------------------------------
MUTATORS = {"insert_booking", "mark_cancelled", "insert_operation", "insert_refusal", "record_nonce"}


def test_only_the_booking_service_calls_the_mutators() -> None:
    package = ROOT / "safeslot"
    callers: dict[str, set[str]] = {}
    for path in sorted(package.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATORS:
                callers.setdefault(path.relative_to(ROOT).as_posix(), set()).add(node.func.attr)
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?i)\b(insert\s+into|update|delete\s+from)\s+(bookings|operations|refusals|used_nonces)\b", text):
            assert path.name == "store.py", path
    # store.py itself only inserts bookings while loading the seed / applying setup patches
    assert callers == {"safeslot/domain/service.py": MUTATORS, "safeslot/domain/store.py": {"insert_booking"}}
