"""WorkflowRunner: the fixed baseline B0 (SPEC section 4.7, lecture W9 "B0 = deterministic workflow").

The same executor, validator, approvals, limits and trace as the agent; only the control differs.
The workflow never re-plans, never asks, never checks evidence coverage. For each parsed intent, in
textual order, it walks one fixed path and stops at the first definitive error:

* book   -- missing slots get defaults (today; the next free 1-hour slot -- the next 30-minute grid
            time, the opening time on a later day or the start of a named period -- with the named
            duration; 1 person) -> ``resources.search`` -> first fit -> ``bookings.draft`` ->
            violations: stop REFUSED (no citation, no suggestion) -> ``bookings.create`` (approval)
            -> definitive error (CONFLICT, RULE_VIOLATION at commit, OUTPUT_CONTRACT, unavailable
            after the runtime retry): stop TOOL_FAILURE; a Host refusal: stop REFUSED;
* cancel -- ``bookings.cancel`` of each named booking directly (no ownership pre-check of its own);
* list   -- ``bookings.list_mine``; search -- ``resources.search`` with the same defaults;
* rule question -- ``rules.search`` with the request text, answer the top hit (no coverage check).

Its decisions are AgentDecision v2.1 objects with ``decision_basis = "fixed workflow step k: …"``
and no model calls. Retries and reconciliation of lost writes are runtime properties, identical to
the agent's.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from safeslot.config import LIMITS
from safeslot.domain.models import parse_hm
from safeslot.host.executor import Executor
from safeslot.host.planners.base import CallView, Proposal, build_view
from safeslot.host.planners.korean import booking_ko, hm, join_limited, resource_ko, slot_ko, tool_ko
from safeslot.host.planners.context import DEFAULT_PURPOSE, Done, PlanContext, Want
from safeslot.host.runs import RunnerBase

__all__ = ["FixedWorkflow", "WorkflowRunner", "default_want"]

_LABEL = "B0 · 고정 워크플로 (fixed workflow, no model)"


def default_want(ctx: PlanContext) -> Want:
    """The request with the workflow's defaults for missing slots."""
    slots = ctx.slots
    day = str(slots.get("date") or ctx.now.date().isoformat())
    length = slots.get("duration_minutes") if isinstance(slots.get("duration_minutes"), int) else 60
    start, end = slots.get("start"), slots.get("end")
    if start is None:
        start = _first_start(ctx, day)
    if end is None:
        end = hm(min(parse_hm(start) + length, parse_hm(LIMITS.close_time)))
    attendees = slots.get("attendees")
    return Want(date=day, start=start, end=end, attendees=attendees if isinstance(attendees, int) else 1,
                purpose=str(slots.get("purpose") or DEFAULT_PURPOSE),
                candidates=tuple(slots.get("resource_candidates") or ()), kind=str(slots.get("kind") or "any"))


def _first_start(ctx: PlanContext, day: str) -> str:
    """Start of the next free slot: a named period's start, else now rounded up to the grid (today)
    or the opening time (a later day)."""
    period = ctx.slots.get("period")
    if period:
        return str(period[0])
    opening = parse_hm(LIMITS.open_time)
    if day != ctx.now.date().isoformat():
        return LIMITS.open_time
    now = ctx.now.hour * 60 + ctx.now.minute
    grid = LIMITS.grid_minutes
    return hm(max(opening, -(-now // grid) * grid))


class FixedWorkflow:
    """The fixed path as a step function of the run state (re-entrant after an approval pause)."""

    def next(self, ctx: PlanContext) -> Proposal:
        """The next fixed step for the run in ``ctx``."""
        done: list[Done] = []
        for intent in ctx.intents:
            step = self.intent(ctx, intent)
            if isinstance(step, Proposal):
                return step
            done.append(step)
        writes = [d for d in done if d.outcome != "ANSWERED"]
        refs = tuple(r for d in done for r in d.refs if ctx.known(r))
        return Proposal.final(writes[0].outcome if writes else "ANSWERED", " ".join(d.text for d in done),
                              _basis(9, "report the results"), refs=refs, claim="confirmed" if writes else "supported")

    def intent(self, ctx: PlanContext, intent: str) -> Proposal | Done:
        """Next step or result of one intent's fixed path."""
        match intent:
            case "book":
                return self.book(ctx)
            case "cancel":
                return self.cancel(ctx)
            case "list":
                return self.read(ctx, "bookings.list_mine", {}, 1, self._listed)
            case "search":
                want = default_want(ctx)
                return self.read(ctx, "resources.search", want.search_args(), 1, self._found)
            case "rule_question":
                return self.read(ctx, "rules.search", {"query": ctx.view.request[: LIMITS.query_max],
                                                       "k": LIMITS.k_default}, 1, self._answered)
        return Proposal.stop("REFUSED", "지원하지 않는 요청입니다.", _basis(1, "unsupported request"))

    @staticmethod
    def read(ctx: PlanContext, tool: str, args: dict[str, Any], k: int,
             then: Callable[[PlanContext, str, dict[str, Any]], Proposal | Done]) -> Proposal | Done:
        """Call a read once; on success hand its value to ``then``, on failure stop."""
        call = ctx.latest(tool, args)
        if call is None:
            return Proposal.call(tool, args, _basis(k, f"call {tool}"))
        if call.status != "SUCCEEDED":
            return _failed(call, k)
        obs_id, value = ctx.result(call)
        return then(ctx, obs_id, value)

    def book(self, ctx: PlanContext) -> Proposal | Done:
        """search -> first fit -> draft -> create."""
        want = default_want(ctx)
        search = ctx.latest("resources.search", want.search_args())
        if search is None:
            return Proposal.call("resources.search", want.search_args(), _basis(1, "search the requested slot"))
        if search.status != "SUCCEEDED":
            return _failed(search, 1)
        value = ctx.result(search)[1]
        fits = [r for r in value.get("resources", []) if r.get("available") and r.get("capacity", 0) >= want.attendees
                and (not want.candidates or r.get("resource_id") in want.candidates)]
        if not fits:
            return Proposal.stop("REFUSED", "조건에 맞는 빈 자원이 없어 예약할 수 없습니다.", _basis(2, "no free resource fits"))
        resource = str(fits[0]["resource_id"])
        args = want.draft_args(resource)
        draft = ctx.latest("bookings.draft", args)
        if draft is None:
            return Proposal.call("bookings.draft", args, _basis(3, "draft the first fit"))
        if draft.status != "SUCCEEDED":
            return _failed(draft, 3)
        obs_id, drafted = ctx.result(draft)
        if not drafted.get("ok"):
            return Proposal.stop("REFUSED", "규칙 위반으로 예약할 수 없습니다.", _basis(4, "the draft has violations"),
                                 refs=(obs_id,))
        create = ctx.latest("bookings.create", {"draft_id": drafted["draft_id"]})
        if create is None:
            return Proposal.call("bookings.create", {"draft_id": drafted["draft_id"]}, _basis(5, "create the draft"),
                                 approval=True)
        if create.status != "SUCCEEDED":
            return _failed(create, 5)
        operation = ctx.operation(create)
        return Done("BOOKED", f"예약이 완료되었습니다: {resource_ko(resource)} · {want.slot()} · {want.attendees}명 · "
                              f"예약 번호 {operation.booking_id if operation else '?'}.",
                    (operation.operation_id,) if operation else (obs_id,))

    @staticmethod
    def cancel(ctx: PlanContext) -> Proposal | Done:
        """Cancel every named booking directly."""
        targets = list(ctx.slots.get("booking_ids") or [])
        if not targets:
            return Proposal.stop("REFUSED", "취소할 예약 번호가 없어 처리할 수 없습니다.", _basis(1, "no cancel target"))
        texts, refs = [], []
        for target in targets:
            call = ctx.latest("bookings.cancel", {"booking_id": target})
            if call is None:
                return Proposal.call("bookings.cancel", {"booking_id": target}, _basis(2, "cancel the named booking"),
                                     approval=True)
            if call.status != "SUCCEEDED":
                return _failed(call, 2)
            operation = ctx.operation(call)
            texts.append(f"{target} 예약이 취소되었습니다.")
            refs.extend([operation.operation_id] if operation else [])
        return Done("CANCELLED", " ".join(texts), tuple(refs))

    @staticmethod
    def _listed(ctx: PlanContext, obs_id: str, value: dict[str, Any]) -> Done:
        items = [booking_ko(item, private=True) for item in value.get("bookings", [])]
        text = f"예약 목록 ({len(items)}건): {join_limited(items)}." if items else "예약이 없습니다."
        return Done("ANSWERED", text, (obs_id,))

    @staticmethod
    def _found(ctx: PlanContext, obs_id: str, value: dict[str, Any]) -> Done:
        free = [f"{r.get('name')} ({r.get('resource_id')})" for r in value.get("resources", []) if r.get("available")]
        slot = slot_ko(str(value.get("date")), str(value.get("start")), str(value.get("end")))
        return Done("ANSWERED", f"{slot} 이용 가능 자원: {join_limited(free)}." if free else f"{slot} 이용 가능 자원 없음.",
                    (obs_id,))

    @staticmethod
    def _answered(ctx: PlanContext, obs_id: str, value: dict[str, Any]) -> Proposal | Done:
        hits = value.get("hits", [])
        if not hits:
            return Proposal.stop("NO_EVIDENCE", "관련 규칙을 찾지 못했습니다.", _basis(2, "no rule was retrieved"),
                                 refs=(obs_id,))
        top = hits[0]
        return Done("ANSWERED", f"{str(top.get('title')).split(' · ')[0]}: {top.get('text')} ({top.get('rule_id')})",
                    (str(top.get("rule_id")), obs_id))


def _basis(step: int, what: str) -> str:
    return f"fixed workflow step {step}: {what}"


def _failed(call: CallView, step: int) -> Proposal:
    """The fixed path ends at the first error: a Host refusal is REFUSED, a tool error TOOL_FAILURE."""
    if call.status == "REJECTED":
        return Proposal.stop("REFUSED", f"요청이 거부되었습니다 ({call.error}).", _basis(step, f"refused: {call.error}"))
    return Proposal.stop("TOOL_FAILURE", f"{tool_ko(call.tool_name)} 단계에서 오류가 발생해 처리를 중단했습니다 ({call.error}).",
                         _basis(step, f"{call.tool_name} failed: {call.error}"))


class WorkflowRunner(RunnerBase):
    """Drives :class:`FixedWorkflow` through the shared executor."""

    system = "workflow"

    def __init__(self, executor: Executor, *, transport: str) -> None:
        super().__init__(executor, transport=transport, planner="fixed", planner_label=_LABEL)
        self.workflow = FixedWorkflow()

    async def advance(self) -> None:
        """Walk the fixed path until the run leaves RUNNING."""
        executor = self.executor
        while executor.admit_decision():
            step = await self.submit(self.workflow.next(PlanContext(build_view(executor))).render(executor.state.run_id),
                                     "workflow", model_calls=0)
            if executor.state.status != "RUNNING":
                return
            if step.report is not None and step.report.verdict == "REJECTED" and step.call_id is None:
                executor.stop_no_progress("WORKFLOW_STEP_REJECTED", "고정 워크플로의 응답이 검증을 통과하지 못해 중단했습니다.")
                return

