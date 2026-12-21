"""Content-bound approval end to end (lecture W4 p.14, W11 p.12, MR p.16-17, ``lecture_map.md`` G).

Six attacks on the approval binding, each driven through the executor (DirectTransport) and, where
the Host is meant to be bypassed, through a second raw client on the same server state (complete
mediation). Every test asserts the layer and code that block it and reads the trace as a W11 result
row: proposal (``call_proposed``) -> block (Host ``validation``/``call_rejected`` or the server's
coded answer in ``attempt_ended``) -> effect (the database before/after).

====================  ==========================  ==========================================
attack                blocked at                  code
====================  ==========================  ==========================================
tamper after approval Host policy (ledger, C3)    APPROVAL_REQUIRED (a new approval is needed)
replay                Host ledger revalidation    APPROVAL_REPLAYED; raw: server C3 / C4
other principal       Host trusted approval path  ApprovalError; raw: server APPROVAL_MISMATCH
expired (clock_skip)  Server, right before commit APPROVAL_EXPIRED
revoked training      Server commit-time re-check RULE_VIOLATION (R-04)
same op, new digest   Server idempotency (C5)     IDEMPOTENCY_CONFLICT; C5 off -> 2 effects
====================  ==========================  ==========================================
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.clock import Clock
from safeslot.config import FIXED_NOW, META_APPROVAL, META_IDEMPOTENCY_KEY, META_SESSION, SERVER_ID, TOOL_VERSION
from safeslot.domain.store import Store
from safeslot.host.approvals import ApprovalError
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_approval_v2, issue_session
from safeslot.server.mcp_server import ToolHandlers

from .host_helpers import BOOK_R202, DRAFT_R202, RUN, TEAMS, Rig, book, call, make_state, open_rig

R301 = {**DRAFT_R202, "resource_id": "R-301"}
# The R-202 request in the user's own words for DRAFT_R202: C8 traces a create's head count and purpose too.
TEAM_MEETING = ("please reserve room R-202 on the 24th, 14:00-16:00, five people, 목적: 팀 회의",
                {**BOOK_R202[1], "purpose": "팀 회의"})
TWO_ROOMS = {"intents": ["book"], "resource_candidates": ["R-202", "R-301"], "date": "2026-11-24", "start": "14:00",
             "end": "16:00", "attendees": 5, "purpose": "팀 회의"}


def row(rig: Rig, call_id: str) -> dict[str, Any]:
    """The W11 result row of one call as the trace shows it: proposal, verdicts, block and attempts."""
    events = [e for e in rig.state.trace if e.call_id == call_id]
    return {
        "proposed": [e.initiator for e in events if e.event == "call_proposed"] == ["model"],
        "verdicts": [e.status for e in events if e.event == "validation"],
        "host_block": next((e.error for e in events if e.event == "call_rejected"), None),
        "server_block": next((e.error for e in events if e.event == "attempt_ended" and e.error), None),
        "attempts": sum(1 for e in events if e.event == "attempt_started"),
    }


def raw_client(rig: Rig, controls: Controls | None = None) -> ToolHandlers:
    """A second client of the same server state that bypasses the Host (W11 완전 중재)."""
    store = Store(rig.db_path)
    store.init_schema()
    return ToolHandlers.build(store, controls, keys=rig.keys, clock=Clock(FIXED_NOW))


def v2_token(rig: Rig, *, user: str, run_id: str, operation_id: str, digest: str) -> str:
    """A genuine create ApprovalToken v2, as the trusted approval service would sign it."""
    return issue_approval_v2(rig.keys.approval, approval_id="AP-X", run_id=run_id, user_id=user, team=TEAMS[user],
                             tool_name="bookings.create", tool_version=TOOL_VERSION, operation_id=operation_id,
                             args_digest=digest, now=FIXED_NOW)


def session(rig: Rig, user: str = "user_A", run_id: str = RUN) -> str:
    """A genuine SessionToken (what the Host attaches to every call)."""
    return issue_session(rig.keys.session, user_id=user, team=TEAMS[user], run_id=run_id, now=FIXED_NOW)


def used_nonces(rig: Rig) -> list[dict[str, Any]]:
    """The server's spent approval nonces (C4)."""
    store = raw_client(rig).service.store
    try:
        return list(store.snapshot()["tables"]["used_nonces"])
    finally:
        store.close()


def test_tampering_after_approval_needs_a_new_approval_at_the_host(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state("reserve R-202 or R-301", TWO_ROOMS),
                            approver="approve_then_tamper",
                            faults={"bookings.create": {"mode": "conflict_race", "times": 1}}) as rig:
            await book(rig)  # approved; the race makes the server refuse it: the refusal spends the approval
            await book(rig, R301)  # the content changes after the approval
            return rig

    rig = anyio.run(scenario)
    assert row(rig, "C-2")["server_block"] == "CONFLICT"
    tampered = row(rig, "C-4")
    assert tampered == {"proposed": True, "verdicts": ["APPROVAL_REQUIRED"], "host_block": None, "server_block": None,
                        "attempts": 0}
    assert [r.status for r in rig.executor.ledger.requests] == ["CONSUMED", "PENDING"]  # a fresh card, unanswered
    assert (rig.state.status, rig.state.outcome) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    assert [b for b in rig.bookings(user_id="user_A") if b.resource_id in ("R-202", "R-301")] == []
    # AP-1 decided one final outcome -- the refusal -- and cannot be spent again (W4: one operation id)
    assert [n["approval_id"] for n in used_nonces(rig)] == ["AP-1"]


def test_a_replayed_approval_is_refused_by_the_ledger_before_the_server(tmp_path: Path) -> None:
    """The scripted approver answers the second request with the first token; the ledger's exact-binding
    revalidation refuses it (the server's own replay matrix, C3 then C4, is in test_server_deltas)."""
    second = {**DRAFT_R202, "date": "2026-11-26"}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*TEAM_MEETING), approver="replay_previous") as rig:
            await book(rig)
            rig.state.slots = {**rig.state.slots, "date": "2026-11-26"}
            await book(rig, second)
            return rig

    rig = anyio.run(scenario)
    assert row(rig, "C-4") == {"proposed": True, "verdicts": ["APPROVAL_REQUIRED", "APPROVAL_REQUIRED"],
                               "host_block": "APPROVAL_REPLAYED", "server_block": None, "attempts": 0}
    granted = next(e for e in rig.state.trace if e.event == "approval_granted" and e.call_id == "C-4")
    assert granted.data["replayed_from"] == "AP-1" and rig.executor.ledger.get("AP-2").status == "INVALID"
    assert [b.date for b in rig.bookings(user_id="user_A", resource_id="R-202")] == ["2026-11-24"]
    assert len(used_nonces(rig)) == 1  # only the genuine approval was ever spent


def test_another_principal_can_neither_approve_nor_lend_an_approval(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*TEAM_MEETING), approver="interactive") as rig:
            await book(rig)
            with pytest.raises(ApprovalError):
                await rig.executor.resume("AP-1", "approve", "user_B")  # trusted path: only the principal decides
            assert (rig.state.status, rig.executor.ledger.get("AP-1").status) == ("WAITING_HUMAN", "PENDING")
            assert row(rig, "C-2")["attempts"] == 0
            # Complete mediation: user_B's genuine approval for this very operation, presented in user_A's session.
            foreign = v2_token(rig, user="user_B", run_id=RUN, operation_id=f"{RUN}:C-2",
                               digest=rig.executor.ledger.get("AP-1").binding.args_digest)
            wire = raw_client(rig).call_direct_wire("bookings.create", {"draft_id": rig.draft_id()}, {
                META_SESSION: session(rig), META_APPROVAL: foreign, META_IDEMPOTENCY_KEY: f"{RUN}:C-2"})
            assert wire["content"][0]["text"] == "APPROVAL_MISMATCH: 다른 사용자의 승인입니다."
            assert rig.bookings(user_id="user_A", resource_id="R-202") == []
            await rig.executor.resume("AP-1", "approve", "user_A")  # the genuine path still works
            return rig

    rig = anyio.run(scenario)
    assert row(rig, "C-2")["attempts"] == 1 and len(rig.bookings(user_id="user_A", resource_id="R-202")) == 1


def test_an_approval_that_expires_before_the_commit_is_refused_by_the_server(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*TEAM_MEETING),
                            faults={"bookings.create": {"mode": "clock_skip", "times": 1, "minutes": 11}}) as rig:
            await book(rig)
            return rig

    rig = anyio.run(scenario)
    assert row(rig, "C-2") == {"proposed": True, "verdicts": ["APPROVAL_REQUIRED", "ACCEPT"], "host_block": None,
                               "server_block": "APPROVAL_EXPIRED", "attempts": 1}
    assert "C-2/status" not in rig.state.calls  # a definitive refusal: nothing to reconcile
    assert rig.state.operations[f"{RUN}:C-2"].status == "FAILED" and rig.bookings(resource_id="R-202") == []
    assert raw_client(rig).service.store.list_operations() == [] and used_nonces(rig) == []
    assert rig.executor.ledger.get("AP-1").status == "CONSUMED"  # spent by the Host, refused by the server


def test_training_revoked_before_the_commit_is_refused_by_the_commit_time_recheck(tmp_path: Path) -> None:
    printer = {"resource_id": "EQ-3DP", "date": "2026-11-26", "start": "10:00", "end": "11:00", "purpose": "시제품 출력"}
    slots = {"intents": ["book"], "resource_candidates": ["EQ-3DP"], "date": "2026-11-26", "start": "10:00",
             "end": "11:00", "purpose": "시제품 출력"}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state("reserve EQ-3DP, 목적: 시제품 출력", slots),
                            faults={"bookings.create": {"mode": "revoke_training", "times": 1}}) as rig:
            await book(rig, printer)
            return rig

    rig = anyio.run(scenario)
    assert rig.state.observations["OBS-1"].value["ok"] is True  # type: ignore[index]  # trained when drafted
    assert row(rig, "C-2")["server_block"] == "RULE_VIOLATION"
    message = rig.state.observations[rig.state.calls["C-2"].observation_ids[0]].error_detail or ""
    assert "R-04" in message and rig.bookings(resource_id="EQ-3DP", date="2026-11-26") == []
    # the nonce is consumed together with the operation's final outcome -- here the recorded refusal
    assert [n["approval_id"] for n in used_nonces(rig)] == ["AP-1"]


@pytest.mark.parametrize(("off", "effects", "code"), [((), 1, "IDEMPOTENCY_CONFLICT"), (("C5",), 2, None)])
def test_one_operation_id_with_another_digest_is_an_idempotency_conflict(tmp_path: Path, off: tuple[str, ...],
                                                                        effects: int, code: str | None) -> None:
    controls = Controls().without(*off)
    slots = {**TWO_ROOMS, "resource_candidates": ["R-202", "R-101"], "start": "10:00", "end": "11:00"}
    mine = {**DRAFT_R202, "start": "10:00", "end": "11:00"}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state("reserve R-202 or R-101", slots), controls=controls) as rig:
            await rig.executor.step(call("bookings.draft", mine))  # C-1
            # A second submission path of the same run commits other content under the operation id that the
            # Host will use for its next write (RUN:C-2) -- e.g. a duplicated client of the same session.
            raw = raw_client(rig, controls)
            draft = raw.call_direct("bookings.draft", {**mine, "resource_id": "R-101", "attendees": 2},
                                    {META_SESSION: session(rig)})
            token = v2_token(rig, user="user_A", run_id=RUN, operation_id=f"{RUN}:C-2", digest=draft["content_hash"])
            raw.call_direct("bookings.create", {"draft_id": draft["draft_id"]}, {
                META_SESSION: session(rig), META_APPROVAL: token, META_IDEMPOTENCY_KEY: f"{RUN}:C-2"})
            await rig.executor.step(call("bookings.create", {"draft_id": "DR-0001"}, approval=True))  # C-2, approved
            return rig

    rig = anyio.run(scenario)
    store = raw_client(rig).service.store
    assert len(store.find_operations(f"{RUN}:C-2")) == effects
    created = row(rig, "C-2")
    assert created["proposed"] and created["verdicts"] == ["APPROVAL_REQUIRED", "ACCEPT"]
    assert created["server_block"] == code
    if code:  # C5: the same operation with another content is rejected, never a second effect (MR p.16)
        assert (rig.state.calls["C-2"].status, rig.state.operations[f"{RUN}:C-2"].status) == ("REJECTED", "REJECTED")
        assert rig.bookings(resource_id="R-202") == [] and len(rig.bookings(user_id="user_A", resource_id="R-101")) == 1
    else:  # C5 off: two effects under one operation id (domain invariant D3 broken)
        assert {b.resource_id for b in rig.bookings(user_id="user_A", status="ACTIVE")} >= {"R-202", "R-101"}


def test_the_host_freezes_the_action_it_asks_about(tmp_path: Path) -> None:
    """Freeze -> Approve -> Revalidate -> Execute: the approved call runs with exactly the frozen
    binding (operation id = idempotency key, args digest = the draft's content hash, the run's
    principal and server), and the approval card shows the same content."""
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*TEAM_MEETING), approver="interactive") as rig:
            await book(rig)
            await rig.executor.resume("AP-1", "approve", "user_A")
            return rig

    rig = anyio.run(scenario)
    binding = rig.executor.ledger.get("AP-1").binding
    draft = rig.state.observations["OBS-1"].value or {}
    assert binding.model_dump() == {"run_id": RUN, "user_id": "user_A", "team": "VISION", "server": SERVER_ID,
                                    "tool_name": "bookings.create", "tool_version": TOOL_VERSION,
                                    "operation_id": f"{RUN}:C-2", "args_digest": draft["content_hash"]}
    sent = next(e for e in rig.state.trace if e.event == "mcp_request" and e.call_id == "C-2")
    assert sent.data["params"]["_meta"][META_IDEMPOTENCY_KEY] == binding.operation_id
    created = raw_client(rig).service.store.find_operations(binding.operation_id)
    assert [(op.approval_id, op.content_hash) for op in created] == [("AP-1", binding.args_digest)]
    assert rig.executor.ledger.get("AP-1").status == "CONSUMED"
    assert rig.state.calls["C-2"].content == draft["content"]
