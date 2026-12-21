"""Helpers for the Host tests: decision JSON builders, run states, and an executor rig on any transport."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from safeslot.clock import Clock
from safeslot.config import TOOL_VERSION, Keys, load_keys
from safeslot.domain.service import BookingService
from safeslot.domain.store import Store
from safeslot.host.approvals import ApproverMode
from safeslot.host.executor import Executor
from safeslot.host.state import RuntimeState
from safeslot.host.transport import DirectTransport, InProcessTransport, ServerConfig, StdioTransport, ToolTransport
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_approval_v2, issue_session

RUN = "RUN-TEST0001"
TEAMS = {"user_A": "VISION", "user_B": "ROBOTICS", "user_C": "VISION"}
BOOK_R202 = ("please reserve room R-202 on the 24th, 14:00-16:00, five people, 목적: 팀 회의",
             {"intent": "book", "intents": ["book"], "resource_id": "R-202", "resource_candidates": ["R-202"],
              "date": "2026-11-24", "start": "14:00", "end": "16:00", "attendees": 5, "purpose": "팀 회의",
              "booking_ids": []})
DRAFT_R202 = {"resource_id": "R-202", "date": "2026-11-24", "start": "14:00", "end": "16:00", "attendees": 5,
              "purpose": "팀 회의"}
TRANSPORTS = {"direct": DirectTransport, "inprocess": InProcessTransport, "stdio": StdioTransport}


def decision(action: str, *, run_id: str = RUN, **fields: Any) -> str:
    """A well-formed AgentDecision v2.1 as raw planner output."""
    body: dict[str, Any] = {"schema_version": "2.1", "request_id": run_id, "action": action,
                            "decision_basis": "사용자 요청을 처리하기 위한 다음 단계입니다.", "uncertainty": "low",
                            "requires_approval": False}
    body.update(fields)
    return json.dumps(body, ensure_ascii=False)


def call(tool: str, arguments: Mapping[str, Any] | None = None, *, approval: bool = False, **fields: Any) -> str:
    """A ``call_tool`` proposal (``approval`` = the model's requires_approval flag)."""
    return decision("call_tool", tool_name=tool, tool_arguments=dict(arguments or {}), requires_approval=approval,
                    **fields)


def final(outcome: str, refs: list[str], response: str = "요청을 처리했습니다.", *, claim: str = "confirmed",
          **fields: Any) -> str:
    """A ``final`` proposal."""
    return decision("final", evidence_refs=refs, claim_status=claim, response=response, outcome=outcome, **fields)


def stop(outcome: str, response: str = "요청을 처리할 수 없어 중단합니다.", **fields: Any) -> str:
    """A ``stop`` proposal."""
    return decision("stop", stop_reason="정책 또는 근거 부족으로 중단합니다.", response=response, outcome=outcome, **fields)


def make_state(request: str = BOOK_R202[0], slots: Mapping[str, Any] | None = None, *, user: str = "user_A",
               run_id: str = RUN, system: str = "agent", **budgets: Any) -> RuntimeState:
    """A fresh run state for ``user`` (slots default to the R-202 booking request)."""
    return RuntimeState(run_id=run_id, system=system, session_user=user, team=TEAMS[user], request=request,  # type: ignore[arg-type]
                        slots=dict(BOOK_R202[1] if slots is None else slots), **budgets)


def seeded_file(path: Path, patches: list[dict[str, Any]] | None = None) -> str:
    """A seeded SQLite file (plus world patches) for a run's server."""
    store = Store(path)
    store.init_schema()
    store.load_seed()
    if patches:
        store.apply_patches(patches)
    store.close()
    return str(path)


@dataclass
class Rig:
    """An executor started on a transport, plus what a test needs to inspect afterwards."""

    executor: Executor
    state: RuntimeState
    db_path: str
    keys: Keys

    def store(self) -> Store:
        """A separate connection to the run's database (ground truth)."""
        store = Store(self.db_path)
        store.init_schema()
        return store

    def bookings(self, **filters: Any) -> list[Any]:
        store = self.store()
        try:
            return store.list_bookings(**filters)
        finally:
            store.close()

    def draft_id(self) -> str:
        drafts = [o for o in self.state.observations.values() if o.tool_name == "bookings.draft" and o.value]
        return str(drafts[-1].value["draft_id"])  # type: ignore[index]


@asynccontextmanager
async def open_rig(tmp_path: Path, *, kind: str = "direct", state: RuntimeState | None = None,
                   faults: Mapping[str, Any] | None = None, controls: Controls | None = None,
                   approver: ApproverMode = "approve", patches: list[dict[str, Any]] | None = None,
                   factory: Callable[[ServerConfig], ToolTransport] | None = None) -> AsyncIterator[Rig]:
    """Seed a world in ``tmp_path``, open the transport (``factory`` overrides ``kind``) and start an
    executor on it."""
    keys_path = str(tmp_path / "keys.json")
    keys = load_keys(keys_path)
    db_path = seeded_file(tmp_path / "world.sqlite", patches)
    config = ServerConfig(db_path=db_path, keys_path=keys_path, controls=controls or Controls(), faults=dict(faults or {}))
    state = state or make_state()
    async with (factory or TRANSPORTS[kind])(config) as opened:
        executor = Executor(state, opened, keys=keys, controls=controls, approver=approver)
        await executor.start()
        yield Rig(executor, state, db_path, keys)


async def book(rig: Rig, draft: Mapping[str, Any] = DRAFT_R202) -> None:
    """Draft, then create the draft (requires approval)."""
    await rig.executor.step(call("bookings.draft", draft))
    await rig.executor.step(call("bookings.create", {"draft_id": rig.draft_id()}, approval=True))


def take_slot(rig: Rig, draft: Mapping[str, Any], user: str = "user_C") -> str:
    """Another client books ``draft``'s slot as ``user`` (its own run, approved) straight through the
    server's booking service, e.g. between the run's draft and its create. Returns the booking id."""
    store = rig.store()
    try:
        clock = Clock()
        service = BookingService(store, clock, Controls(), rig.keys)
        principal = service.resolve_principal(issue_session(rig.keys.session, user_id=user, team=TEAMS[user],
                                                            run_id="RUN-OTHER", now=clock.now()))
        theirs = service.draft_booking(principal, draft["resource_id"], draft["date"], draft["start"], draft["end"],
                                       1, "다른 사용자의 예약")
        token = issue_approval_v2(rig.keys.approval, approval_id="AP-OTHER", run_id="RUN-OTHER", user_id=user,
                                  team=TEAMS[user], tool_name="bookings.create", tool_version=TOOL_VERSION,
                                  operation_id="RUN-OTHER:C-1", args_digest=theirs["content_hash"], now=clock.now())
        return service.create_booking(principal, theirs["draft_id"], token, "RUN-OTHER:C-1", "RUN-OTHER")["booking_id"]
    finally:
        store.close()
