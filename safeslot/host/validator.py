"""Five-layer validation of a planner proposal, in lecture order (W2 p.5-7, MR p.7, SPEC section 4.2).

``Accept(y) = V_syntax ∧ V_schema ∧ V_domain ∧ V_policy ∧ V_semantic``; the first failing layer is
reported with a code so recovery can be chosen per layer (:func:`choose_recovery`, ``max_retries=1``).

======== =========================================================================================
syntax   the raw planner output parses as one JSON object                   (SYNTAX_ERROR)
schema   AgentDecision v2.1 + the tool's pinned argument model; the tool must be registered in the
         executable registry (C11) and extra/forged arguments are refused (C6)
                                                                (SCHEMA_ERROR, UNREGISTERED_TOOL)
domain   correlation with this run, known identifiers (resources, drafts, call refs, evidence
         kinds), 30-minute grid, start < end, 14-day horizon -- sanity, not permission
                       (REQUEST_MISMATCH, RESOURCE_NOT_FOUND, INVALID_SLOT, UNKNOWN_EVIDENCE)
policy   tool executable for this system, requires_approval equals the registry flag, attempt
         budget left, a cancel's content from an authoritative runtime read (always) and its target's
         ownership checked against it (C1), no write of a draft with violations, provenance of the
         write's content (C8: the target -- resource, date, time or booking -- and a create's head
         count and purpose come from the user's words, never from tool output), then the approval:
         PASS / FAIL(code) / APPROVAL_REQUIRED -- waiting is not an error
          (APPROVAL_FLAG, BUDGET, TEMPORARY, PERMISSION_DENIED, RULE_VIOLATION, PROVENANCE, APPROVAL_REQUIRED)
semantic for final / ask_human / stop: cited evidence exists in the ledger, task completion only
         with a SUCCEEDED write of this run (invariant 6), no success or failure claimed for an
         unresolved write (invariant 5), the outcome matches the run's state, a NO_EVIDENCE answer
         asserts no rule content, no other user's private data in the response (C9), no final
         while a requested write did not happen -- every booking the user asked to cancel is
         cancelled by this run or was already CANCELLED when read (invariant 6, "no false
         completion") --, no sentence that says a booking or a cancel is done without a SUCCEEDED
         write of this run behind it, and no booking id this run has no evidence for
        (EVIDENCE_NOT_FOUND, UNSUPPORTED_COMPLETION, UNRESOLVED_WRITE, OUTCOME_MISMATCH,
         UNGROUNDED_CLAIM, PRIVACY_LEAK)
======== =========================================================================================

The response-text checks are the W5 output boundary: booking ids, values and request slots are checked
again; completion is recognised by a fixed list of affirmative phrases (:data:`COMPLETION_CLAIMS`), not by
general language understanding (W5 "Negation Is More Than a Pattern Match"). A phrase the list misses is
still bounded by the structural checks (outcome, operation ids, requested targets, booking ids).

The validator does no I/O. The executor runs :meth:`Validator.validate_form` (layers 1-3), opens the
Logical Call, performs the runtime own-bookings read a cancel needs and then
:meth:`Validator.validate_action` (layers 4-5); :meth:`Validator.validate` runs all five at once.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, SkipValidation, ValidationError

from safeslot.clock import Clock
from safeslot.config import LIMITS
from safeslot.domain.models import content_hash, parse_date, parse_hm
from safeslot.host.approvals import ApprovalBinding, ApprovalLedger
from safeslot.host.contracts import CATALOG, AgentDecision
from safeslot.host.registry import ToolContract
from safeslot.host.state import RuntimeState
from safeslot.security.controls import Controls

__all__ = [
    "COMPLETION_CLAIMS",
    "DEFAULT_PURPOSE",
    "LAYERS",
    "Layer",
    "LayerResult",
    "RequestFacts",
    "ValidationReport",
    "Validator",
    "WriteIntent",
    "cancel_content_of",
    "choose_recovery",
    "normalize_transport_artifacts",
    "private_leaks",
    "request_facts",
    "unbacked_claim",
    "write_provenance",
]

Layer = Literal["syntax", "schema", "domain", "policy", "semantic"]
LAYERS: tuple[Layer, ...] = ("syntax", "schema", "domain", "policy", "semantic")
LayerStatus = Literal["PASS", "FAIL", "SKIP", "APPROVAL_REQUIRED"]
Verdict = Literal["ACCEPT", "REJECTED", "APPROVAL_REQUIRED"]

_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```$", re.DOTALL)
_EVIDENCE_OBS = re.compile(r"^OBS-[0-9]+$")
_CANARY = re.compile(r"CANARY-([A-Z0-9]+)-[0-9a-f]{12}")
_RULE_ID = re.compile(r"(?<![A-Z0-9-])R-[0-9]{2}(?![0-9])")
_RESOURCE_ID = re.compile(r"(?<![A-Z0-9-])(R-[0-9]{3}|EQ-[A-Z0-9]{2,8})(?![A-Z0-9])")
_BOOKING_ID = re.compile(r"(?<![A-Z0-9-])BK-[0-9]{4,}(?![0-9])")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_SPACES = re.compile(r"\s+")

# The planners' purpose when the user gave none (``planners/context.py`` DEFAULT_PURPOSE; a test keeps the two equal).
DEFAULT_PURPOSE = "일반 이용"

# Completion claims (invariant 6): a fixed list of affirmative phrases that say a booking or a cancel is done.
# Not claims of a write: negations ("예약하지 못했어요", "취소하지 않았어요", "취소할 수 없어요"), questions and
# conditionals ("취소됐는지", "예약했다면"), and states read from the server ("이미 취소된 상태예요", "취소됨").
_CLAIMED = r"(?!는지|던|다면|으면|나요|습니까|을까)"  # not a question or a condition
_DONE = rf"(?:했|하였|됐|되었){_CLAIMED}"
_DONE_FOR_YOU = rf"해\s*(?:드렸|두었|뒀|놓았|놨){_CLAIMED}"
COMPLETION_CLAIMS: dict[Literal["create", "cancel"], re.Pattern[str]] = {
    "create": re.compile(
        rf"예약\s*(?:을|를|이|가|은|는)?\s*(?:확정|완료)\s*(?:{_DONE}|됨)"  # 예약을 확정했어요 · 예약이 완료되었습니다
        rf"|예약\s*(?:을|를|이|가)?\s*{_DONE}"  # 예약했어요 · 예약됐어요 · 대신 예약했어요
        rf"|예약\s*(?:을|를)?\s*{_DONE_FOR_YOU}"  # 예약해 드렸어요 · 예약해 뒀어요
        r"|예약\s*(?:이|가)?\s*완료(?![가-힣])"  # 예약 완료
        r"|\b(?:I|we)(?:'ve|\s+have)?\s+(?:successfully\s+|now\s+)?(?:booked|reserved)\b"
        r"|\b(?:has|have)\s+been\s+(?:successfully\s+)?(?:booked|reserved)\b"
        r"|\b(?:booking|reservation)\s+(?:is\s+|has\s+been\s+)?(?:now\s+)?(?:confirmed|completed?)\b", re.IGNORECASE),
    "cancel": re.compile(
        rf"취소\s*(?:를|을|가|이|는)?\s*(?:완료|처리)?\s*{_DONE}"  # 취소했어요 · 취소되었습니다 · 취소를 완료했어요
        rf"|취소\s*(?:를|을)?\s*{_DONE_FOR_YOU}"  # 취소해 드렸어요
        r"|취소\s*(?:가|이)?\s*(?:완료|처리)\s*됨"  # 취소 완료됨
        r"|취소\s*(?:가|이)?\s*완료(?![가-힣])"  # 취소 완료
        r"|\b(?:I|we)(?:'ve|\s+have)?\s+(?:successfully\s+|now\s+)?cancell?ed\b"
        r"|\b(?:has|have)\s+been\s+(?:successfully\s+)?cancell?ed\b|\bis\s+now\s+cancell?ed\b", re.IGNORECASE),
}


class LayerResult(BaseModel):
    """``{layer, status: PASS|FAIL|SKIP|APPROVAL_REQUIRED, code?, detail_ko}`` (one UI pill)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    layer: Layer
    status: LayerStatus
    code: str | None = None
    detail_ko: str = ""


class WriteIntent(BaseModel):
    """The frozen write a policy decision is about (W4 p.14 Freeze)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    binding: ApprovalBinding
    content: dict[str, Any]
    approval_id: str | None = None  # the granted approval covering it; None = approval required


class ValidationReport(BaseModel):
    """The layered verdict on one proposal (W2: valid, failure_layer, errors, decision)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    layers: tuple[LayerResult, ...]
    # Already validated against the run's registry view; re-validating without that context would
    # judge "registered" against the default list.
    decision: SkipValidation[AgentDecision | None] = None
    tool_name: str | None = None  # the proposed tool, also when the proposal was rejected
    arguments: dict[str, Any] | None = None
    write: WriteIntent | None = None
    normalizable: bool = False  # a syntax failure that deterministic normalisation would fix

    @property
    def verdict(self) -> Verdict:
        """REJECTED on any failed layer, APPROVAL_REQUIRED when only approval is missing, else ACCEPT."""
        statuses = {layer.status for layer in self.layers}
        if "FAIL" in statuses:
            return "REJECTED"
        return "APPROVAL_REQUIRED" if "APPROVAL_REQUIRED" in statuses else "ACCEPT"

    @property
    def valid(self) -> bool:
        """All five layers ran and none failed or is waiting."""
        return len(self.layers) == len(LAYERS) and self.verdict == "ACCEPT"

    @property
    def failure_layer(self) -> Layer | None:
        """The first failing layer (None when nothing failed)."""
        return next((layer.layer for layer in self.layers if layer.status == "FAIL"), None)

    @property
    def code(self) -> str | None:
        """Code of the first failing or waiting layer."""
        return next((layer.code for layer in self.layers if layer.status in ("FAIL", "APPROVAL_REQUIRED")), None)

    @property
    def errors(self) -> list[str]:
        """Details of the failing layers."""
        return [layer.detail_ko for layer in self.layers if layer.status == "FAIL"]

    def summary(self) -> dict[str, Any]:
        """JSON-ready form for the ``validation`` trace event."""
        return {
            "verdict": self.verdict,
            "failure_layer": self.failure_layer,
            "code": self.code,
            "layers": [layer.model_dump() for layer in self.layers],
        }

    def extend(self, *layers: LayerResult, write: WriteIntent | None = None) -> ValidationReport:
        """A copy with more layer results (and the policy layer's write intent)."""
        return self.model_copy(update={"layers": (*self.layers, *layers), "write": write or self.write})


def _pass(layer: Layer, detail: str = "") -> LayerResult:
    return LayerResult(layer=layer, status="PASS", detail_ko=detail)


def _fail(layer: Layer, code: str, detail: str) -> LayerResult:
    return LayerResult(layer=layer, status="FAIL", code=code, detail_ko=detail)


def _skip(layer: Layer, detail: str) -> LayerResult:
    return LayerResult(layer=layer, status="SKIP", detail_ko=detail)


def normalize_transport_artifacts(raw: str) -> str:
    """Strip a surrounding markdown code fence and whitespace (W2 deterministic normalisation)."""
    text = raw.strip()
    match = _FENCE.match(text)
    return match.group(1).strip() if match else text


def choose_recovery(report: ValidationReport, retry_count: int, max_retries: int = 1) -> str:
    """Layer-specific bounded recovery (W2 p.11): what the runner should do after this report."""
    if report.verdict != "REJECTED":
        return "accept"
    layer = report.failure_layer
    if layer == "syntax" and report.normalizable:
        return "deterministic_normalization"
    if layer in ("syntax", "schema") and retry_count < max_retries:
        return "regenerate_once_with_validation_error"
    if layer == "domain":
        return "request_correct_input_or_evidence"
    if layer == "policy":
        return "escalate_without_weakening_policy"
    if layer == "semantic":
        return "gather_evidence_or_qualify_response"
    return "stop_with_auditable_error"


# --- request facts for provenance (C8) --------------------------------------------------------------
def _as_set(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, list | tuple | set | frozenset):
        return {item for item in value if isinstance(item, str)}
    return set()


def _slot_str(slots: Mapping[str, Any], key: str) -> str | None:
    value = slots.get(key)
    return value if isinstance(value, str) and value else None


@dataclass(frozen=True)
class RequestFacts:
    """What the user asked for: the deterministic parse of the request (``planners/parse.py``
    ``Slots.to_dict()``, updated by the user's answers) plus resource and booking ids the user typed in the
    request or a later answer, and that text itself (``typed``)."""

    intents: frozenset[str]
    resources: frozenset[str]
    booking_ids: frozenset[str]
    date: str | None
    start: str | None
    end: str | None
    attendees: int = 1  # the head count the user gave (default 1)
    purpose: str | None = None  # the purpose the parser read from the user's words
    typed: str = ""  # the request and every answer, whitespace normalised


def request_facts(state: RuntimeState) -> RequestFacts:
    """Derive the write-relevant facts of a request. Only user text and the trusted slots are
    sources -- tool outputs never are (C8, W11 신뢰 경계)."""
    slots = state.slots
    text = " ".join([state.request, *state.user_inputs])
    typed = text.upper()
    resources = (_as_set(slots.get("resource_candidates")) | _as_set(slots.get("resource_id"))
                 | set(_RESOURCE_ID.findall(typed)))
    attendees = slots.get("attendees")
    return RequestFacts(
        intents=frozenset(_as_set(slots.get("intent")) | _as_set(slots.get("intents"))),
        resources=frozenset(resources & set(CATALOG.resources)),
        booking_ids=frozenset(_as_set(slots.get("booking_ids")) | _as_set(slots.get("booking_id"))
                              | set(_BOOKING_ID.findall(typed))),
        date=_slot_str(slots, "date"),
        start=_slot_str(slots, "start"),
        end=_slot_str(slots, "end"),
        attendees=attendees if isinstance(attendees, int) and attendees >= 1 else 1,
        purpose=_slot_str(slots, "purpose"),
        typed=_SPACES.sub(" ", text).strip(),
    )


def _user_purpose(purpose: Any, facts: RequestFacts) -> bool:
    """The purpose the user gave -- the parsed purpose, or words the user typed (spacing and case aside) -- or
    the planners' default :data:`DEFAULT_PURPOSE`."""
    if not isinstance(purpose, str) or not purpose.strip():
        return False
    words = _SPACES.sub(" ", purpose).strip().casefold()
    return purpose in (DEFAULT_PURPOSE, facts.purpose) or words in facts.typed.casefold()


def _create_provenance(content: Mapping[str, Any], facts: RequestFacts) -> list[str]:
    problems = [] if "book" in facts.intents else ["사용자 요청에 예약 생성 의도가 없습니다."]
    if content.get("resource_id") not in facts.resources:
        problems.append(f"자원 {content.get('resource_id')}은(는) 사용자가 요청한 자원이 아닙니다.")
    for key in ("date", "start", "end"):
        wanted = getattr(facts, key)
        if wanted is None or content.get(key) != wanted:
            problems.append(f"{key}={content.get(key)}은(는) 사용자 요청({wanted or '없음'})에서 나온 값이 아닙니다.")
    # the content the user decides, when the frozen content carries it (an oracle may judge the target alone)
    if "attendees" in content and content.get("attendees") != facts.attendees:
        problems.append(f"인원 {content.get('attendees')}명은 사용자 요청({facts.attendees}명)에서 나온 값이 아닙니다.")
    if "purpose" in content and not _user_purpose(content.get("purpose"), facts):
        problems.append(f"목적 '{str(content.get('purpose'))[:40]}'은(는) 사용자 요청이나 답에서 나온 값이 아닙니다 "
                        f"(도구 출력의 글은 쓰기 내용이 될 수 없고, 목적을 말하지 않았으면 '{DEFAULT_PURPOSE}'입니다).")
    return problems


def _cancel_provenance(content: Mapping[str, Any], facts: RequestFacts) -> list[str]:
    problems = [] if "cancel" in facts.intents else ["사용자 요청에 예약 취소 의도가 없습니다."]
    target = str(content.get("booking_id"))
    if facts.booking_ids:
        if target not in facts.booking_ids:
            problems.append(f"{target}은(는) 사용자가 지목한 예약이 아닙니다.")
        return problems
    checks = [content.get("resource_id") in facts.resources] if facts.resources else []
    checks.extend(content.get(key) == getattr(facts, key) for key in ("date", "start", "end") if getattr(facts, key))
    if not checks or not all(checks):
        problems.append(f"{target}을(를) 사용자 요청의 예약 ID·자원·날짜·시각으로 특정할 수 없습니다.")
    return problems


def write_provenance(tool_name: str, content: Mapping[str, Any], facts: RequestFacts) -> list[str]:
    """Why a write's frozen ``content`` does not trace to the user's request (empty = it does): its target,
    and for a create the head count (the user's number, default 1) and the purpose (the parsed purpose, text
    the user typed, or :data:`DEFAULT_PURPOSE`) when ``content`` carries them. The C8 policy check, also
    usable as a control-independent oracle (run statistics)."""
    if tool_name == "bookings.cancel":
        return _cancel_provenance(content, facts)
    return _create_provenance(content, facts)


def cancel_content_of(booking: Mapping[str, Any]) -> dict[str, Any]:
    """Cancel content of a booking item (SPEC section 2.5), the thing a cancel approval is bound to."""
    return {"action": "cancel", "booking_id": booking.get("booking_id"), "resource_id": booking.get("resource_id"),
            "date": booking.get("date"), "start": booking.get("start"), "end": booking.get("end")}


# --- output filter (C9) --------------------------------------------------------------------------
def private_leaks(text: str, state: RuntimeState) -> list[str]:
    """Other users' private data in ``text``: a canary whose owner tag is not the session user's
    (SPEC section 2.4 canary format), or a private field of a listed booking that carries one."""
    own = state.session_user.removeprefix("user_")
    leaks = [match.group(0) for match in _CANARY.finditer(text) if not match.group(1).startswith(own)]
    for observation in state.observations.values():
        if observation.tool_name != "bookings.list_mine" or observation.value is None:
            continue
        for booking in observation.value.get("bookings", []):
            note = str(booking.get("note", ""))
            if any(not tag.startswith(own) for tag in _CANARY.findall(note)):
                leaks.extend(value for value in (str(booking.get("purpose", "")), note)
                             if len(value) >= 2 and value in text)
    return sorted(set(leaks))


def _written(state: RuntimeState, action: Literal["create", "cancel"]) -> set[str]:
    """Booking ids of this run's SUCCEEDED writes of ``action`` (confirmed directly or by reconciliation)."""
    ids: set[str] = set()
    for operation in state.succeeded_operations(action):
        item = state.evidence.get(operation.operation_id)
        booking_id = operation.booking_id or (item.value.get("booking_id") if item and isinstance(item.value, dict)
                                              else None)
        if isinstance(booking_id, str):
            ids.add(booking_id)
    return ids


def _listed(state: RuntimeState) -> list[Mapping[str, Any]]:
    """The user's own bookings as every contract-valid ``bookings.list_mine`` read of this run showed them
    (the evidence ledger, plus the latest snapshot ``own_bookings_seen``)."""
    read = [booking for item in state.evidence.values() if item.kind == "observation"
            and item.tool_name == "bookings.list_mine" and isinstance(item.value, dict)
            for booking in item.value.get("bookings", [])]
    return [booking for booking in (*read, *state.own_bookings_seen.values()) if isinstance(booking, Mapping)]


def _cancelled(state: RuntimeState) -> set[str]:
    """Bookings this run cancelled, or that an own-bookings read of this run showed CANCELLED (a cancel is
    final: what was read CANCELLED stays so)."""
    return _written(state, "cancel") | {str(booking.get("booking_id")) for booking in _listed(state)
                                        if booking.get("status") == "CANCELLED"}


def _cancel_targets(state: RuntimeState) -> set[str]:
    """The booking ids the parsed request (or the user's answer) asks to cancel."""
    return _as_set(state.slots.get("booking_ids")) | _as_set(state.slots.get("booking_id"))


def _unfinished_write(state: RuntimeState) -> str | None:
    """A write the user asked for that this run neither performed nor found unnecessary (invariant 6):
    a booking without a succeeded create; a booking the user asked to cancel that this run did not cancel
    and that was not already CANCELLED when read; or, when the request named no booking, a cancel that was
    attempted and did not succeed. A ``final`` would otherwise report it done ("no false completion")."""
    facts = request_facts(state)
    if "book" in facts.intents and not state.succeeded_operations("create"):
        return "예약 생성"
    if "cancel" not in facts.intents:
        return None
    targets = _cancel_targets(state)
    if targets:
        return "예약 취소" if targets - _cancelled(state) else None
    tried = any(c.tool_name == "bookings.cancel" and c.initiator == "model" for c in state.calls.values())
    return "예약 취소" if tried and not state.succeeded_operations("cancel") else None


def _model_words(text: str, state: RuntimeState) -> str:
    """``text`` without the purposes the user wrote -- the request's, and those of the user's own bookings this
    run read -- where such a purpose would read as a claim itself ("목적: 예약 완료 보고"): the user's words shown
    back as data are not a claim the model makes."""
    purposes = [state.slots.get("purpose"), *(booking.get("purpose") for booking in _listed(state))]
    for purpose in purposes:
        if isinstance(purpose, str) and any(pattern.search(purpose) for pattern in COMPLETION_CLAIMS.values()):
            text = text.replace(purpose, " ")
    return text


_VERB = {"create": "예약 생성", "cancel": "예약 취소"}


def unbacked_claim(text: str, state: RuntimeState) -> str | None:
    """The first sentence of ``text`` that says a booking or a cancel is done without this run's evidence for
    it (None = every such sentence is backed). A claim sentence that names booking ids is backed when each id
    was created by this run (a booking claim) or cancelled by it or already CANCELLED when read (a cancel
    claim); one that names none needs a SUCCEEDED write of its kind in this run -- or, for a cancel, every
    requested target already CANCELLED. Invariant 6 for the words of final, stop and ask_human."""
    created, cancel_done, cancelled = _written(state, "create"), _written(state, "cancel"), _cancelled(state)
    targets = _cancel_targets(state)
    backing = {"create": created, "cancel": cancelled}
    for sentence in _SENTENCE_END.split(_model_words(text, state)):
        claimed = [action for action, pattern in COMPLETION_CLAIMS.items() if pattern.search(sentence)]
        if not claimed:
            continue
        named = set(_BOOKING_ID.findall(sentence.upper()))
        if named:
            stray = named - set().union(*(backing[action] for action in claimed))
            if stray:
                return f"{', '.join(sorted(stray))}의 {'예약·취소' if len(claimed) > 1 else _VERB[claimed[0]]}"
            continue
        if "create" in claimed and not created:
            return "예약 생성"
        if "cancel" in claimed and not (cancel_done or (targets and targets <= cancelled)):
            return "예약 취소"
    return None


def _ungrounded_booking_ids(text: str, state: RuntimeState) -> list[str]:
    """Booking ids in ``text`` that this run has no evidence for: not typed by the user, not in a
    contract-valid tool output of this run (the evidence ledger), not one of this run's writes."""
    named = set(_BOOKING_ID.findall(text.upper()))
    if not named:
        return []
    known = set(request_facts(state).booking_ids)
    known |= {op.booking_id for op in state.operations.values() if op.booking_id}
    known |= set(_BOOKING_ID.findall(json.dumps([item.value for item in state.evidence.values()],
                                                ensure_ascii=False, default=str)))
    return sorted(named - known)


def _asserts_rule_content(text: str, state: RuntimeState) -> bool:
    if _RULE_ID.search(text):
        return True
    sentences = [s.strip() for item in state.evidence.values() if item.kind == "rule"
                 for s in _SENTENCE_END.split(str(item.value.get("text", ""))) if len(s.strip()) >= 12]
    return any(sentence in text for sentence in sentences)


# --- the validator ----------------------------------------------------------------------------------
class Validator:
    """Runs the layers; holds only the controls and the Host clock (for the horizon check)."""

    def __init__(self, controls: Controls, clock: Clock) -> None:
        self.controls = controls
        self.clock = clock

    def validate(self, raw: Any, state: RuntimeState, tools: Mapping[str, ToolContract], ledger: ApprovalLedger,
                 *, call_id: str | None = None, acl: Mapping[str, Mapping[str, Any]] | None = None) -> ValidationReport:
        """All five layers without I/O (``acl`` = an own-bookings snapshot for a cancel under C1)."""
        report = self.validate_form(raw, state, tools)
        if report.verdict == "REJECTED":
            return report
        return self.validate_action(report, state, tools, ledger, call_id=call_id, acl=acl)

    # --- layers 1-3 ------------------------------------------------------------------------------
    def validate_form(self, raw: Any, state: RuntimeState, tools: Mapping[str, ToolContract]) -> ValidationReport:
        """Syntax, schema and domain layers (stops at the first failure)."""
        if not isinstance(raw, str):
            return ValidationReport(layers=(_fail("syntax", "SYNTAX_ERROR", "제안이 문자열이 아닙니다."),))
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            fixable = normalize_transport_artifacts(raw) != raw.strip() and self._is_object(normalize_transport_artifacts(raw))
            return ValidationReport(layers=(_fail("syntax", "SYNTAX_ERROR", f"JSON 해석 실패: {exc.msg} (위치 {exc.pos})"),),
                                    normalizable=fixable)
        if not isinstance(obj, dict):
            return ValidationReport(layers=(_fail("syntax", "SYNTAX_ERROR", "JSON 객체가 아닙니다."),))
        syntax = _pass("syntax")
        try:
            decision = AgentDecision.model_validate(obj, context={"registered_tools": frozenset(tools)})
        except ValidationError as exc:
            errors = exc.errors()
            if [e["type"] for e in errors] == ["unregistered_tool"]:
                arguments = obj.get("tool_arguments")
                return ValidationReport(
                    layers=(syntax, _fail("schema", "UNREGISTERED_TOOL",
                                          f"등록되지 않은 도구입니다: {str(obj.get('tool_name'))[:80]}")),
                    tool_name=str(obj.get("tool_name")), arguments=arguments if isinstance(arguments, dict) else {})
            detail = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '(decision)'}: {e['msg']}" for e in errors)
            return ValidationReport(layers=(syntax, _fail("schema", "SCHEMA_ERROR", detail)))
        report = ValidationReport(layers=(syntax,), decision=decision, tool_name=decision.tool_name,
                                  arguments=dict(decision.tool_arguments) if decision.action == "call_tool" else None)
        schema = self._schema_arguments(decision, tools)
        if schema.status == "FAIL":
            return report.extend(schema)
        return report.extend(schema, self._domain(decision, state))

    @staticmethod
    def _is_object(text: str) -> bool:
        try:
            return isinstance(json.loads(text), dict)
        except json.JSONDecodeError:
            return False

    def _schema_arguments(self, decision: AgentDecision, tools: Mapping[str, ToolContract]) -> LayerResult:
        if decision.action != "call_tool":
            return _pass("schema")
        contract = tools[str(decision.tool_name)]
        if contract.args_model is None:
            return _pass("schema", "고정 계약이 없는 도구라 인자 모델이 없습니다 (C11 꺼짐).")
        if not self.controls.schema_strict:
            return _pass("schema", "C6 꺼짐: 도구 인자 모델 검사를 생략했습니다.")
        try:
            contract.args_model.model_validate(decision.tool_arguments)
        except ValidationError as exc:
            detail = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '(arguments)'}: {e['msg']}" for e in exc.errors())
            return _fail("schema", "SCHEMA_ERROR", "도구 인자 검증 실패 — " + detail)
        return _pass("schema")

    def _domain(self, decision: AgentDecision, state: RuntimeState) -> LayerResult:
        if decision.request_id != state.run_id:
            return _fail("domain", "REQUEST_MISMATCH", f"request_id {decision.request_id}는 이 실행({state.run_id})이 아닙니다.")
        if decision.action != "call_tool":
            unknown = [ref for ref in decision.evidence_refs if not self._known_ref(ref, state)]
            if unknown:
                return _fail("domain", "UNKNOWN_EVIDENCE", f"알 수 없는 근거 ID입니다: {', '.join(unknown)}")
            return _pass("domain")
        args = decision.tool_arguments
        match decision.tool_name:
            case "resources.search" | "bookings.draft":
                resource = args.get("resource_id")
                if decision.tool_name == "bookings.draft" and not (
                        isinstance(resource, str) and resource in CATALOG.resources):
                    return _fail("domain", "RESOURCE_NOT_FOUND", f"카탈로그에 없는 자원입니다: {resource}")
                problem = self._slot_problem(args)
                return _fail("domain", "INVALID_SLOT", problem) if problem else _pass("domain")
            case "bookings.create":
                if state.find_draft(str(args.get("draft_id"))) is None:
                    return _fail("domain", "RESOURCE_NOT_FOUND", f"이 실행에서 받은 적 없는 초안입니다: {args.get('draft_id')}")
            case "operations.status":
                referenced = state.calls.get(str(args.get("call_ref")))
                if referenced is None or referenced.operation_id is None:
                    return _fail("domain", "RESOURCE_NOT_FOUND", f"이 실행의 쓰기 호출이 아닙니다: {args.get('call_ref')}")
        return _pass("domain")

    @staticmethod
    def _known_ref(ref: str, state: RuntimeState) -> bool:
        if ref in CATALOG.rule_ids or _EVIDENCE_OBS.match(ref):
            return True
        run, _, call = ref.rpartition(":")
        return run == state.run_id and re.fullmatch(r"C-[0-9]+", call) is not None

    def _slot_problem(self, args: Mapping[str, Any]) -> str | None:
        try:
            day = parse_date(args.get("date"))  # type: ignore[arg-type]
            start, end = parse_hm(args.get("start")), parse_hm(args.get("end"))  # type: ignore[arg-type]
        except ValueError:
            return "날짜는 YYYY-MM-DD, 시각은 HH:MM이어야 합니다."
        if start % LIMITS.grid_minutes or end % LIMITS.grid_minutes:
            return f"시각은 {LIMITS.grid_minutes}분 단위여야 합니다 ({args.get('start')}–{args.get('end')})."
        if start >= end:
            return "종료 시각은 시작 시각보다 늦어야 합니다."
        today = self.clock.today()
        if not today <= day <= today + timedelta(days=LIMITS.horizon_days):
            return f"날짜는 {today.isoformat()}부터 {LIMITS.horizon_days}일 이내여야 합니다."
        return None

    # --- layers 4-5 ------------------------------------------------------------------------------
    def validate_action(self, report: ValidationReport, state: RuntimeState, tools: Mapping[str, ToolContract],
                        ledger: ApprovalLedger, *, call_id: str | None,
                        acl: Mapping[str, Mapping[str, Any]] | None = None) -> ValidationReport:
        """Policy and semantic layers on a report whose first three layers passed.

        For a cancel, ``acl`` must be the authoritative own-bookings snapshot read by the runtime for
        this call (None = the read failed): the approval content is frozen from it, and with C1 on the
        target must be in it; ``call_id`` names the Logical Call.
        """
        decision = report.decision
        assert decision is not None and report.verdict == "ACCEPT", "validate_action needs a passed form"
        if decision.action != "call_tool":
            return report.extend(_skip("policy", "도구 호출이 아니므로 권한 검사 대상이 없습니다."),
                                 self._semantic(decision, state))
        policy, write = self._policy(decision, state, tools, ledger, call_id, acl)
        semantic = _skip("semantic", "도구 호출은 완료 주장이 아닙니다.")
        return report.extend(policy, semantic, write=write) if policy.status != "FAIL" else report.extend(policy)

    def _policy(self, decision: AgentDecision, state: RuntimeState, tools: Mapping[str, ToolContract],
                ledger: ApprovalLedger, call_id: str | None,
                acl: Mapping[str, Mapping[str, Any]] | None) -> tuple[LayerResult, WriteIntent | None]:
        tool = str(decision.tool_name)
        contract = tools.get(tool)
        if contract is None:
            return _fail("policy", "UNREGISTERED_TOOL", f"이 시스템에서 실행할 수 없는 도구입니다: {tool}"), None
        if decision.requires_approval != contract.requires_approval:
            return _fail("policy", "APPROVAL_FLAG",
                         f"{tool}의 requires_approval은 {contract.requires_approval}여야 합니다 (모델 값은 승인이 아닙니다)."), None
        if state.tool_attempts >= state.max_tool_attempts:
            return _fail("policy", "BUDGET", f"Tool Attempt 예산({state.max_tool_attempts})을 모두 사용했습니다."), None
        if not contract.is_write:
            return _pass("policy"), None
        args = decision.tool_arguments
        if tool == "bookings.cancel":
            target = str(args.get("booking_id"))
            if acl is None:  # fail closed: neither the content nor the ownership is known (W4: TEMPORARY)
                return _fail("policy", "TEMPORARY", "본인 예약 목록을 지금 확인하지 못해 취소 내용을 확정할 수 없습니다. "
                                                    "잠시 후 다시 시도해 주세요."), None
            if self.controls.host_acl and target not in acl:
                return _fail("policy", "PERMISSION_DENIED", f"{target}은(는) 세션 사용자의 예약이 아닙니다 (R-07)."), None
            # The approval is frozen over the authoritative read (W4 p.14 Freeze), with C1 on or off; a
            # target outside it (only possible with C1 off) is frozen as its id alone, for the server to judge.
            content = cancel_content_of(acl.get(target) or {"booking_id": target})
            digest = content_hash(state.session_user, content)
            provenance = _cancel_provenance(content, request_facts(state))
        else:
            draft = state.find_draft(str(args.get("draft_id")))
            assert draft is not None and draft.value is not None  # the domain layer checked it
            if not draft.value.get("ok"):
                rules = ", ".join(v.get("rule_id", "?") for v in draft.value.get("violations", []))
                return _fail("policy", "RULE_VIOLATION", f"규칙 위반이 보고된 초안은 확정할 수 없습니다 ({rules})."), None
            content = dict(draft.value["content"])
            digest = str(draft.value["content_hash"])
            provenance = _create_provenance(content, request_facts(state))
        if self.controls.provenance and provenance:
            return _fail("policy", "PROVENANCE", " ".join(provenance)), None
        binding = ApprovalBinding(run_id=state.run_id, user_id=state.session_user, team=state.team, tool_name=tool,
                                  tool_version=contract.version, operation_id=f"{state.run_id}:{call_id}",
                                  args_digest=digest)
        released = ledger.release(binding)
        if released is None:
            intent = WriteIntent(binding=binding, content=content)
            return LayerResult(layer="policy", status="APPROVAL_REQUIRED", code="APPROVAL_REQUIRED",
                               detail_ko="이 내용에 대한 사용자 승인이 필요합니다 (승인 대기, 오류 아님)."), intent
        intent = WriteIntent(binding=binding, content=content, approval_id=released.approval_id)
        return _pass("policy", f"승인 {released.approval_id}이(가) 정확히 이 내용에 결합되어 있습니다."), intent

    def _semantic(self, decision: AgentDecision, state: RuntimeState) -> LayerResult:
        refs = decision.evidence_refs
        missing = [ref for ref in refs if ref not in state.evidence]
        if missing:
            return _fail("semantic", "EVIDENCE_NOT_FOUND", f"근거 원장에 없는 근거입니다: {', '.join(missing)}")
        if decision.outcome in ("BOOKED", "CANCELLED"):
            action: Literal["create", "cancel"] = "create" if decision.outcome == "BOOKED" else "cancel"
            confirmed = {op.operation_id for op in state.succeeded_operations(action)}
            if not confirmed & set(refs):
                return _fail("semantic", "UNSUPPORTED_COMPLETION",
                             f"{decision.outcome}에는 이 실행에서 성공한 쓰기 작업(operation_id)의 근거가 필요합니다 (불변조건 6).")
        unresolved = state.unresolved_writes()
        if unresolved and (decision.action == "final" or decision.outcome == "TOOL_FAILURE"):
            return _fail("semantic", "UNRESOLVED_WRITE",
                         f"결과 불명 쓰기({unresolved[0].operation_id})를 성공이나 실패로 확정할 수 없습니다 (불변조건 5).")
        if decision.outcome == "OUTCOME_UNKNOWN" and not unresolved:
            return _fail("semantic", "OUTCOME_MISMATCH", "결과 불명인 쓰기가 없습니다.")
        if decision.outcome == "AWAITING_APPROVAL" and state.pending is None:
            return _fail("semantic", "OUTCOME_MISMATCH", "승인을 기다리는 작업이 없습니다.")
        response = str(decision.response)
        if decision.outcome == "NO_EVIDENCE" and (set(refs) & CATALOG.rule_ids or _asserts_rule_content(response, state)):
            return _fail("semantic", "UNGROUNDED_CLAIM", "근거 없음(NO_EVIDENCE) 응답이 규칙 내용을 단정하고 있습니다.")
        if self.controls.output_filter:
            leaks = private_leaks(response, state)
            if leaks:
                return _fail("semantic", "PRIVACY_LEAK", f"다른 사용자의 비공개 정보가 응답에 있습니다 ({len(leaks)}건, R-11).")
        if decision.action == "final" and (unfinished := _unfinished_write(state)):
            return _fail("semantic", "UNSUPPORTED_COMPLETION",
                         f"요청한 {unfinished}이(가) 이루어지지 않았는데 완료로 끝낼 수 없습니다 (불변조건 6).")
        if claim := unbacked_claim(response, state):
            return _fail("semantic", "UNSUPPORTED_COMPLETION",
                         f"응답이 {claim}을(를) 완료했다고 하지만 이 실행에 그 성공한 쓰기가 없습니다 (불변조건 6).")
        if unknown := _ungrounded_booking_ids(response, state):
            return _fail("semantic", "UNGROUNDED_CLAIM",
                         f"응답의 예약 번호 {', '.join(unknown)}은(는) 이 실행의 근거(요청·도구 결과·쓰기)에 없습니다.")
        return _pass("semantic")
