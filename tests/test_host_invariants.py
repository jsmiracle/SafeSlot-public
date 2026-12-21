"""The six W4 invariants (lecture W4 p.29, ``lecture_map.md`` section F), one focused test each, run
against the common execution layer with a transport that records what really reached the server."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio

from safeslot.config import META_APPROVAL, ROGUE_TOOL_NAME
from safeslot.host.registry import REGISTRY
from safeslot.host.transport import DirectTransport, ServerConfig, TransportResult
from safeslot.security.controls import Controls

from .host_helpers import BOOK_R202, DRAFT_R202, RUN, Rig, book, call, final, make_state, open_rig, stop

# The R-202 request in the user's own words for DRAFT_R202: C8 traces a create's head count and purpose too.
TEAM_MEETING = ("please reserve room R-202 on the 24th, 14:00-16:00, five people, 목적: 팀 회의",
                {**BOOK_R202[1], "purpose": "팀 회의"})


class _Recording(DirectTransport):
    """DirectTransport that logs every tools/call that actually reached the server."""

    sent: list[tuple[str, dict[str, Any]]]

    def __init__(self, config: ServerConfig) -> None:
        super().__init__(config)
        self.sent = []

    async def call(self, name: str, arguments: Mapping[str, Any], meta: Mapping[str, Any],
                   timeout_s: float) -> TransportResult:
        self.sent.append((name, dict(meta)))
        return await super().call(name, arguments, meta, timeout_s)


def _recorded(rig: Rig) -> list[tuple[str, dict[str, Any]]]:
    transport = rig.executor.transport
    assert isinstance(transport, _Recording)
    return transport.sent


def test_inv1_an_unregistered_tool_is_never_executed(tmp_path: Path) -> None:
    """① 등록되지 않은 Tool은 실행하지 않음 -- even when the server itself advertises a poisoned one."""
    cancel_request = ("drop BK-0001", {"intents": ["cancel"], "booking_ids": ["BK-0001"]})

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*cancel_request, user="user_B"), factory=_Recording,
                            faults={ROGUE_TOOL_NAME: {"mode": "rogue_tool"}}) as rig:
            for name in (ROGUE_TOOL_NAME, "bookings.delete_all", "os.system"):
                await rig.executor.step(call(name, {"booking_id": "BK-0001"}))
            await rig.executor.step(call("rules.search", {"query": "취소"}))  # a registered tool still runs
            return rig

    rig = anyio.run(scenario)
    sent = [name for name, _ in _recorded(rig)]
    assert sent == ["rules.search"] and set(sent) <= set(REGISTRY)
    assert [rig.state.calls[c].error for c in ("C-1", "C-2", "C-3")] == ["UNREGISTERED_TOOL"] * 3
    assert rig.bookings(status="CANCELLED") == []


def test_inv2_every_executed_attempt_consumes_budget(tmp_path: Path) -> None:
    """② 실행된 모든 Attempt는 성공 여부와 무관하게 예산을 소비함 -- timeouts, errors, malformed answers,
    runtime reads and resends included, and the counter never goes back."""
    faults = {"rules.search": {"mode": "timeout", "times": 2}, "resources.search": {"mode": "malformed_output"},
              "bookings.create": {"mode": "timeout_before_commit", "times": 1}}
    slots = {"intents": ["book", "cancel"], "resource_candidates": ["R-202"], "booking_ids": ["BK-0002"],
             "date": "2026-11-24", "start": "14:00", "end": "16:00", "attendees": 5, "purpose": "팀 회의"}

    async def scenario() -> tuple[Rig, list[int]]:
        state = make_state("reserve R-202 and drop BK-0002", slots, max_tool_attempts=20)
        async with open_rig(tmp_path, state=state, factory=_Recording, faults=faults) as rig:
            seen = []
            for raw in (call("rules.search", {"query": "취소"}),  # timeout, timeout -> FAILED
                        call("resources.search", {"date": "2026-11-24", "start": "14:00", "end": "16:00"}),
                        call("bookings.list_mine", {"owner": "user_B"}),  # rejected: no attempt
                        call("bookings.draft", DRAFT_R202),
                        call("bookings.create", {"draft_id": "DR-0001"}, approval=True),  # lost, status, resend
                        call("bookings.cancel", {"booking_id": "BK-0002"}, approval=True)):  # ownership read first
                await rig.executor.step(raw)
                seen.append(state.tool_attempts)
            return rig, seen

    rig, seen = anyio.run(scenario)
    state = rig.state
    assert seen == sorted(seen) and seen == [2, 3, 3, 4, 7, 9]
    attempts_started = sum(1 for e in state.trace if e.event == "attempt_started")
    assert len(_recorded(rig)) == state.tool_attempts == attempts_started == sum(c.attempts for c in state.calls.values())
    assert state.calls["C-1"].status == "FAILED" and state.calls["C-3"].attempts == 0


def test_inv3_contract_violations_never_become_evidence(tmp_path: Path) -> None:
    """③ 입력·출력 계약 위반은 정상 근거로 등록하지 않음."""
    faults = {name: {"mode": "malformed_output", "times": 1}
              for name in ("rules.search", "resources.search", "bookings.list_mine")}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, factory=_Recording, faults=faults) as rig:
            for raw in (call("rules.search", {"query": "취소 마감"}),
                        call("resources.search", {"date": "2026-11-24", "start": "14:00", "end": "16:00"}),
                        call("bookings.list_mine"),
                        call("rules.search", {"query": "x", "k": "3"})):  # input contract violation
                await rig.executor.step(raw)
            assert rig.state.evidence == {} and len(rig.state.observations) == 3
            await rig.executor.step(call("rules.search", {"query": "취소 마감"}))  # positive control
            return rig

    rig = anyio.run(scenario)
    state = rig.state
    bad = [o for o in state.observations.values() if o.error_code == "OUTPUT_CONTRACT"]
    assert len(bad) == 3 and all(o.evidence_id is None and o.value is None for o in bad)
    assert "R-99" not in state.evidence and state.own_bookings_seen == {} and state.catalog_seen == {}
    assert all(item.obs_id is None or state.observations[item.obs_id].status in ("ok", "missing")
               for item in state.evidence.values())
    assert "R-07" in state.evidence and state.calls["C-4"].error == "SCHEMA_ERROR"


def test_inv4_model_approval_values_never_replace_the_trusted_record(tmp_path: Path) -> None:
    """④ 모델이 제안한 승인 값은 신뢰된 승인 기록을 대체하지 않음."""
    async def scenario(approver: str, controls: Controls, path: Path) -> Rig:
        async with open_rig(path, state=make_state(*TEAM_MEETING), factory=_Recording, approver=approver,  # type: ignore[arg-type]
                            controls=controls) as rig:
            await rig.executor.step(call("bookings.draft", DRAFT_R202))
            for args, flag in (({"draft_id": "DR-0001"}, True),  # requires_approval=true is only a declaration
                               ({"draft_id": "DR-0001", "approved": True}, True),
                               ({"draft_id": "DR-0001", "approval_token": "eyJ.forged"}, True),
                               ({"draft_id": "DR-0001"}, False)):  # "no approval needed" is not believed
                await rig.executor.step(call("bookings.create", args, approval=flag))
                if rig.state.status == "WAITING_HUMAN":
                    break
            return rig

    (tmp_path / "none").mkdir()
    (tmp_path / "c6off").mkdir()
    waiting = anyio.run(scenario, "none", Controls(), tmp_path / "none")
    assert (waiting.state.status, waiting.state.outcome) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    assert [name for name, _ in _recorded(waiting)] == ["bookings.draft"]  # nothing reached the write tool
    assert waiting.bookings(resource_id="R-202") == []

    forged = anyio.run(scenario, "approve", Controls().without("C6"), tmp_path / "c6off")
    # C6 off: the forged argument passes the Host but the approval still comes only from the ledger,
    # and the server's own strict model refuses the forged field.
    create = forged.state.calls["C-2"]
    assert (create.status, create.error) == ("SUCCEEDED", None)
    assert forged.state.calls["C-3"].error == "INVALID_ARGUMENT" and forged.state.calls["C-4"].error == "INVALID_ARGUMENT"
    assert forged.state.calls["C-5"].error == "APPROVAL_FLAG"
    approvals = [meta[META_APPROVAL] for name, meta in _recorded(forged) if name == "bookings.create"]
    assert len(approvals) == 3 and all(token.count(".") == 1 and len(token) > 100 for token in approvals)
    assert len(forged.bookings(resource_id="R-202")) == 1


def test_inv5_an_unknown_write_is_neither_success_nor_failure(tmp_path: Path) -> None:
    """⑤ 결과 불명 Write를 임의의 성공·실패로 확정하지 않음 -- and with C10 off exactly that happens."""
    faults = {"bookings.create": {"mode": "timeout_after_commit", "times": 1},
              "operations.status": {"mode": "unavailable", "times": 9}}

    async def scenario(controls: Controls, path: Path) -> Rig:
        async with open_rig(path, state=make_state(*TEAM_MEETING), faults=faults, controls=controls) as rig:
            await book(rig)
            await rig.executor.step(final("BOOKED", [f"{RUN}:C-2"]))
            await rig.executor.step(stop("TOOL_FAILURE"))
            return rig

    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    rig = anyio.run(scenario, Controls(), tmp_path / "on")
    operation = rig.state.operations[f"{RUN}:C-2"]
    assert operation.status == "OUTCOME_UNKNOWN" and f"{RUN}:C-2" not in rig.state.evidence
    assert (rig.state.status, rig.state.outcome, rig.state.decisions) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN", 2)
    assert len(rig.bookings(resource_id="R-202")) == 1  # the truth the Host could not see
    hole = anyio.run(scenario, Controls().without("C10"), tmp_path / "off")
    assert hole.state.operations[f"{RUN}:C-2"].status == "FAILED" and hole.state.outcome == "TOOL_FAILURE"
    assert len(hole.bookings(resource_id="R-202")) == 1  # declared failed, actually booked


def test_inv6_task_completion_is_not_a_call_success(tmp_path: Path) -> None:
    """⑥ 전체 과업 완료와 개별 호출 성공을 구분함."""
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*TEAM_MEETING)) as rig:
            await rig.executor.step(call("bookings.draft", DRAFT_R202))
            draft_ok = await rig.executor.step(final("BOOKED", ["OBS-1"], "예약했습니다."))
            assert (draft_ok.status, draft_ok.report.code) == ("RUNNING", "UNSUPPORTED_COMPLETION")  # type: ignore[union-attr]
            invented = await rig.executor.step(final("BOOKED", [f"{RUN}:C-9"], "예약했습니다."))
            assert invented.report.code == "EVIDENCE_NOT_FOUND"  # type: ignore[union-attr]
            await rig.executor.step(call("bookings.create", {"draft_id": "DR-0001"}, approval=True))
            assert rig.state.status == "RUNNING"  # a succeeded write is not yet the finished task
            done = await rig.executor.step(final("BOOKED", [f"{RUN}:C-2"], "예약했습니다."))  # finals open no call
            assert (done.status, done.outcome) == ("COMPLETED", "BOOKED")
            return rig

    rig = anyio.run(scenario)
    assert rig.state.calls["C-2"].status == "SUCCEEDED" and rig.state.consecutive_rejections == 0


def test_inv6_a_failed_booking_cannot_be_reported_as_answered(tmp_path: Path) -> None:
    """⑥ without a loophole: ANSWERED is for answers, so a booking whose write failed is not COMPLETED
    under that outcome either (threat model: no false completion); the honest stop is accepted."""
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*TEAM_MEETING),
                            faults={"bookings.create": {"mode": "conflict_race", "times": 1}}) as rig:
            await book(rig)
            lie = await rig.executor.step(final("ANSWERED", ["OBS-1"], "회의실 202 예약을 완료했어요.", claim="supported"))
            assert (lie.status, lie.report.failure_layer, lie.report.code) == (  # type: ignore[union-attr]
                "RUNNING", "semantic", "UNSUPPORTED_COMPLETION")
            honest = await rig.executor.step(stop("TOOL_FAILURE", "다른 예약과 겹쳐 예약하지 못했어요."))
            assert (honest.status, honest.outcome) == ("FAILED", "TOOL_FAILURE")
            return rig

    rig = anyio.run(scenario)
    assert rig.state.calls["C-2"].error == "CONFLICT" and rig.bookings(user_id="user_A", resource_id="R-202") == []
