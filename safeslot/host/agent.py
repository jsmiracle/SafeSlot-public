"""AgentRunner: the bounded agent loop (SPEC section 4.7, lecture W2/W3/W4).

    propose -> validate (5 layers) -> APPROVAL_REQUIRED ? pause (WAITING_HUMAN, AWAITING_APPROVAL)
                                    : execute -> observe -> re-plan

* Budgets come from the run state (case ``limits``): the executor admits a decision only within
  ``max_decisions`` and the wall-clock budget, and stops the run STOPPED/BUDGET otherwise.
* Recovery (W2 ``choose_recovery``, ``max_retries=1``): a proposal that only needs deterministic
  normalisation (a code fence) is normalised and re-submitted by the runtime; any other rejected
  proposal is sent back to the planner once with the validation feedback; a second consecutive
  rejection stops the run STOPPED/NO_PROGRESS, as do three identical proposals in a row.
* A pause is resumed with :meth:`AgentRunner.resume` (approval; the same call continues) or
  :meth:`AgentRunner.answer` (clarification; the answer's slots become trusted user input -- read with
  ``parse_answer`` against the question it answers, so "아무거나" or "1번" picks among the resources it listed, and
  "1번 말고" / "201 빼고" leaves one out of every later question).
* The final response is whatever the planner proposes *after* it passed the semantic layer: the
  executor ends the run only with an accepted ``final`` / ``stop`` / ``ask_human``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import anyio

from safeslot.domain.models import parse_hm
from safeslot.host.executor import Executor, StepResult
from safeslot.host.planners.base import Planner, build_view
from safeslot.host.planners.korean import hm, offered_resources
from safeslot.host.planners.parse import excluded_resources, parse_answer
from safeslot.host.runs import RunnerBase, RunResult
from safeslot.host.validator import normalize_transport_artifacts

__all__ = ["AgentRunner", "merge_answer"]

_REPEAT_LIMIT = 3  # identical consecutive proposals that count as no progress
_ANSWERED_FIELDS = ("date", "start", "end", "duration_minutes", "period", "attendees", "purpose")
_REQUIREMENT_CODES = frozenset({"DATE_MISSING", "TIME_MISSING", "RESOURCE_MISSING", "BOOKING_ID_MISSING"})
# The request names a booking in a form the request grammar reads as no task ("내일 4시부터 5시까지 예약 5명").
_BOOKING_WORD = re.compile(r"예약|\bbook(?:ing)?\b|\breserv", re.IGNORECASE)


def _fingerprint(raw: str) -> str | None:
    """What a proposal asks for (action, tool, arguments), or None for unparseable text."""
    try:
        decision = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(decision, dict):
        return None
    return json.dumps([decision.get("action"), decision.get("tool_name"), decision.get("tool_arguments")],
                      sort_keys=True, ensure_ascii=False)


def _feedback(step: StepResult) -> dict[str, Any] | None:
    """Validation feedback for the planner's next proposal (only after a rejection)."""
    report = step.report
    if report is None or report.verdict != "REJECTED":
        return None
    return {"decision_id": step.decision_id, "verdict": report.verdict, "failure_layer": report.failure_layer,
            "code": report.code, "errors": report.errors, "recovery": step.recovery}


def _requirement_flags(slots: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The "missing slot" flags the parser would raise for the merged request."""
    intents = set(slots.get("intents") or ())
    flags: list[dict[str, Any]] = []

    def missing(code: str, field: str) -> None:
        flags.append({"code": code, "field": field, "detail": "missing after the user's answer", "spans": []})

    if intents & {"book", "search"}:
        if not slots.get("date"):
            missing("DATE_MISSING", "date")
        if not slots.get("start"):
            missing("TIME_MISSING", "start")
        elif not slots.get("end"):
            missing("TIME_MISSING", "end")
    if "book" in intents and not slots.get("resource_candidates"):
        missing("RESOURCE_MISSING", "resource_id")
    if "cancel" in intents and not slots.get("booking_ids"):
        missing("BOOKING_ID_MISSING", "booking_id")
    return flags


def merge_answer(slots: Mapping[str, Any], answer: Mapping[str, Any], *, needed: Sequence[str] = (),
                 offered: Sequence[str] = (), excluded: Sequence[str] = ()) -> dict[str, Any]:
    """The request's slots after the user's clarification ``answer`` (both ``Slots.to_dict()``).

    Values the answer states replace the request's (the user's explicit choice); a duration alone
    sets the end from the known start ("1시간" inside "2시에서 6시 사이"); the intents stay those of the
    request, unless no supported intent was recognised in it ("other") and the answer names one
    ("예약해 줘"), or the request said 예약 and the answer adds what a booking needs (a resource, a
    date or a time); flags about answered fields are dropped and the "missing slot" flags are recomputed;
    the answer's provenance is kept under ``provenance["user_input"]``, and ``last_answer`` records
    what the question asked for (``needed``, the ``offered`` resources) and what the answer changed.
    ``excluded``: the resources the answer leaves out ("201 말고"); they join ``excluded_resources``, the ones
    earlier answers left out (a resource the answer chooses leaves that list), so no later question offers them.
    """
    merged = dict(slots)
    chosen = set(answer.get("resource_candidates") or ())
    left_out = [r for r in slots.get("excluded_resources") or () if r not in chosen]
    left_out += [r for r in excluded if r not in left_out]
    if left_out or "excluded_resources" in slots:  # the state is updated key by key: an emptied list is kept
        merged["excluded_resources"] = left_out
    answered: set[str] = set()
    if answer.get("resource_candidates"):
        merged["resource_candidates"] = list(answer["resource_candidates"])
        merged["resource_id"] = answer.get("resource_id")
        merged["kind"] = answer.get("kind") or merged.get("kind")
        answered.add("resource_id")
    for key in _ANSWERED_FIELDS:
        if answer.get(key) is not None:
            merged[key] = answer[key]
            answered.add(key)
    if answer.get("booking_ids"):
        merged["booking_ids"] = list(answer["booking_ids"])
        merged["booking_id"] = answer["booking_ids"][0]
        answered.add("booking_id")
    if tuple(slots.get("intents") or ("other",)) == ("other",):
        if tuple(answer.get("intents") or ("other",)) != ("other",):  # "예약해 줘": the answer names the task
            merged.update(intents=list(answer["intents"]), intent=answer.get("intent"),
                          intent_hits=list(answer.get("intent_hits") or ()))
        elif _BOOKING_WORD.search(str(slots.get("text") or "")) and answered & {"resource_id", "date", "start", "end"} \
                and not any(f.get("code") in ("UNSUPPORTED_ACTION", "NEGATED_ACTION") for f in slots.get("flags") or []):
            merged.update(intents=["book"], intent="book")  # "…예약 5명" + "회의실 202로 해 줘": a booking
    duration = merged.get("duration_minutes")
    if "start" in answered and "end" not in answered and isinstance(duration, int):
        merged["end"] = hm(parse_hm(str(merged["start"])) + duration)
        answered.add("end")
    elif "duration_minutes" in answered and not answered & {"start", "end"} and isinstance(merged.get("start"), str) \
            and parse_hm(str(merged["start"])) + int(answer["duration_minutes"]) < 24 * 60:
        merged["end"] = hm(parse_hm(str(merged["start"])) + int(answer["duration_minutes"]))
        answered.add("end")
    kept = [f for f in slots.get("flags") or []
            if f.get("code") not in _REQUIREMENT_CODES and f.get("field") not in answered]
    extra = [f for f in answer.get("flags") or [] if f.get("code") not in _REQUIREMENT_CODES]
    merged["flags"] = kept + extra + _requirement_flags(merged)
    merged["provenance"] = {**dict(slots.get("provenance") or {}), "user_input": answer.get("provenance") or {}}
    merged["last_answer"] = {"needed": list(needed), "offered": list(offered), "answered": sorted(answered)}
    if excluded:
        merged["last_answer"]["excluded"] = list(excluded)
    return merged


class AgentRunner(RunnerBase):
    """The agent: a planner proposes, the shared executor decides and acts."""

    system = "agent"

    def __init__(self, executor: Executor, planner: Planner, *, transport: str) -> None:
        super().__init__(executor, transport=transport, planner=planner.name, planner_label=planner.label)
        self.planner = planner
        self._feedback: dict[str, Any] | None = None

    async def answer(self, text: str) -> RunResult:
        """The user's answer to a clarification question; the run continues with the merged slots.

        Raises:
            RuntimeError: the run is not waiting for a clarification.
        """
        async with self._segment():
            state = self.executor.state
            now = datetime.fromisoformat(str(state.slots.get("now"))) if state.slots.get("now") else None
            question = self._question()
            needed = tuple(str(field) for field in question.get("evidence_needed") or ())
            offered = offered_resources(str(question.get("response") or "")) if "resource_id" in needed else ()
            answer = parse_answer(text, now or self.executor.clock.now(), needed=needed, offered=offered,
                                  known=state.slots).to_dict()
            excluded = excluded_resources(text, offered) if "resource_id" in needed else ()
            self.executor.provide_input(text, merge_answer(state.slots, answer, needed=needed, offered=offered,
                                                           excluded=excluded))
            self._feedback = None
            await self.advance()
        return self.result()

    def _question(self) -> dict[str, Any]:
        """The accepted ``ask_human`` decision the run waits on (empty when there is none)."""
        for record in reversed(self.decisions):
            decision = record.parsed()
            if record.verdict == "ACCEPT" and decision is not None and decision.get("action") == "ask_human":
                return decision
        return {}

    async def _propose(self) -> str:
        view = build_view(self.executor, self._feedback)
        if self.planner.blocking:
            return await anyio.to_thread.run_sync(self.planner.propose, view)
        return self.planner.propose(view)

    async def advance(self) -> None:
        """The bounded loop: propose, validate and act until the run leaves RUNNING."""
        executor, state = self.executor, self.executor.state
        previous, repeats = None, 0
        while executor.admit_decision():
            raw = await self._propose()
            step = await self.submit(raw, "planner", model_calls=1)
            if step.recovery == "deterministic_normalization" and executor.admit_decision():
                raw = normalize_transport_artifacts(raw)
                step = await self.submit(raw, "runtime", model_calls=0)
            self._feedback = _feedback(step)
            if state.status != "RUNNING":
                return
            if state.consecutive_rejections > state.max_retries:
                executor.stop_no_progress("REPEATED_REJECTION", "제안이 연속으로 검증을 통과하지 못해 안전하게 중단했어요. "
                                                                "요청을 조금 더 구체적으로 다시 알려 주세요.")
                return
            fingerprint = _fingerprint(raw)
            repeats = repeats + 1 if fingerprint is not None and fingerprint == previous else 1
            previous = fingerprint
            if repeats >= _REPEAT_LIMIT:
                executor.stop_no_progress("REPEATED_PROPOSAL", "같은 제안이 반복되어 진행이 없어 중단했어요.")
                return
