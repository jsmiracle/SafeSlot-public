"""The five validation layers in lecture order (W2 p.5-7, MR p.7) with their codes and controls."""

from __future__ import annotations

import json
from typing import Any

import pytest

from safeslot.clock import Clock
from safeslot.config import Keys
from safeslot.domain.models import content_hash, create_content
from safeslot.host.approvals import ApprovalLedger
from safeslot.host.contracts import Observation
from safeslot.host.registry import REGISTRY, ToolContract
from safeslot.host.state import CallRecord, EvidenceItem, OperationRecord, RuntimeState
from safeslot.host.validator import (
    DEFAULT_PURPOSE,
    LAYERS,
    ValidationReport,
    Validator,
    cancel_content_of,
    choose_recovery,
    normalize_transport_artifacts,
    private_leaks,
    request_facts,
    write_provenance,
)
from safeslot.security.controls import Controls

from .host_helpers import RUN, call, decision, final, make_state, stop

TOOLS: dict[str, ToolContract] = dict(REGISTRY)
# the R-202 request of make_state(): five people, no purpose given -> the planners' default purpose (C8, cycle 4)
CREATE_CONTENT = dict(create_content("R-202", "2026-11-24", "14:00", "16:00", 5, DEFAULT_PURPOSE))
BK2 = {"booking_id": "BK-0002", "resource_id": "EQ-3DP", "date": "2026-11-25", "start": "10:00", "end": "11:00",
       "attendees": 1, "purpose": "시제품 출력", "note": "CANARY-A-d431f38643cd", "status": "ACTIVE"}
BK1 = {"booking_id": "BK-0001", "resource_id": "R-102", "date": "2026-11-24", "start": "14:00", "end": "16:00",
       "attendees": 5, "purpose": "로봇팀 주간 회의", "note": "CANARY-B-0123456789ab", "status": "ACTIVE"}
CANCEL_SLOTS = {"intent": "cancel", "intents": ["cancel"], "booking_ids": [], "resource_candidates": []}


def _validator(*off: str) -> Validator:
    return Validator(Controls().without(*off), Clock())


def _ledger(*off: str) -> ApprovalLedger:
    return ApprovalLedger(Keys.generate().approval, Clock(), binding_enforced="C3" not in off)


def _validate(raw: Any, state: RuntimeState | None = None, *off: str, tools: dict[str, ToolContract] | None = None,
              ledger: ApprovalLedger | None = None, acl: dict[str, Any] | None = None) -> ValidationReport:
    return _validator(*off).validate(raw, state or make_state(), tools or TOOLS, ledger or _ledger(*off),
                                     call_id="C-1", acl=acl)


def _layer(report: ValidationReport, name: str) -> tuple[str, str | None]:
    found = next(layer for layer in report.layers if layer.layer == name)
    return found.status, found.code


def _observe(state: RuntimeState, tool: str, value: dict[str, Any]) -> str:
    obs_id = f"OBS-{len(state.observations) + 1}"
    state.observations[obs_id] = Observation(obs_id=obs_id, call_id="C-9", attempt_id="C-9/a1", tool_name=tool,
                                             status="ok", evidence_id=obs_id, source_version="1.0", value=value)
    state.evidence[obs_id] = EvidenceItem(evidence_id=obs_id, kind="observation", call_id="C-9", obs_id=obs_id,
                                          tool_name=tool, source_version="1.0", value=value)
    return obs_id


def _draft(state: RuntimeState, content: dict[str, Any] = CREATE_CONTENT, *, ok: bool = True,
           draft_id: str = "DR-0001") -> str:
    violations = [] if ok else [{"rule_id": "R-02", "code": "DAILY_LIMIT", "message": "합계 초과"}]
    _observe(state, "bookings.draft", {"draft_id": draft_id, "content": content, "ok": ok, "violations": violations,
                                       "content_hash": content_hash(state.session_user, content),
                                       "expires_at": "2026-11-23T09:30:00+09:00"})
    return draft_id


def _succeeded(state: RuntimeState, action: str, status: str = "SUCCEEDED") -> str:
    op_id = f"{state.run_id}:C-{len(state.operations) + 5}"
    tool = "bookings.create" if action == "create" else "bookings.cancel"
    state.operations[op_id] = OperationRecord(operation_id=op_id, call_id="C-5", tool_name=tool, action=action,  # type: ignore[arg-type]
                                              args_digest="d" * 64, approval_id="AP-1", status=status)  # type: ignore[arg-type]
    if status == "SUCCEEDED":
        state.evidence[op_id] = EvidenceItem(evidence_id=op_id, kind="operation", call_id="C-5", obs_id=None,
                                             tool_name=tool, source_version="1.0", value={"booking_id": "BK-0005"})
    return op_id


# --- syntax ---------------------------------------------------------------------------------------
def test_syntax_layer_and_deterministic_normalisation() -> None:
    for raw in ("{not json", "[1, 2]", "", 42):
        report = _validate(raw)
        assert (report.verdict, report.failure_layer, report.code) == ("REJECTED", "syntax", "SYNTAX_ERROR")
        assert len(report.layers) == 1 and report.decision is None and report.tool_name is None
    fenced = "```json\n" + call("rules.search", {"query": "취소"}) + "\n```"
    report = _validate(fenced)
    assert report.normalizable and choose_recovery(report, 0) == "deterministic_normalization"
    assert _validate(normalize_transport_artifacts(fenced)).valid
    assert not _validate("{not json").normalizable


# --- schema ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [
    json.dumps({"schema_version": "2.1", "request_id": RUN, "action": "stop"}),  # missing required fields
    decision("call_tool", schema_version="2.0", tool_name="rules.search", tool_arguments={"query": "x"}),
    decision("call_tool", tool_name="rules.search", tool_arguments={"query": "x"}, approved=True),  # extra field
    decision("call_tool"),  # call_tool without tool_name
    decision("final", tool_name="rules.search", evidence_refs=["R-07"], claim_status="supported", response="r",
             outcome="ANSWERED"),  # non-tool action carrying a tool call
    decision("stop", response="r", outcome="REFUSED"),  # stop without stop_reason
    decision("final", evidence_refs=["R-07"], claim_status="supported", response="r", outcome="ANSWERED",
             stop_reason="이유가 있는 종료입니다"),  # only stop may carry stop_reason
    decision("final", claim_status="supported", response="r", outcome="ANSWERED"),  # final without evidence
    decision("final", evidence_refs=["R-07"], response="r", outcome="ANSWERED"),  # final without claim_status
    decision("final", evidence_refs=["R-07"], claim_status="supported", response="r", outcome="ANSWERED",
             uncertainty="high"),  # W3: high uncertainty cannot be final
    decision("final", evidence_refs=["R-07"], claim_status="supported", response="r", outcome="REFUSED"),
    decision("ask_human", outcome="NEEDS_CLARIFICATION"),  # response required
    decision("call_tool", tool_name="rules.search", tool_arguments={"query": "x"}, outcome="ANSWERED"),
    decision("call_tool", tool_name="rules.search", tool_arguments={"query": "x"}, requires_approval="false"),
    decision("call_tool", tool_name="rules.search", tool_arguments={"query": "x"}, request_id="run-lower"),
    decision("call_tool", tool_name="rules.search", tool_arguments={"query": "x"}, decision_basis="짧음"),
])
def test_schema_layer_enforces_the_v21_contract(raw: str) -> None:
    report = _validate(raw)
    assert (report.verdict, report.failure_layer, report.code) == ("REJECTED", "schema", "SCHEMA_ERROR")
    assert report.decision is None and report.tool_name is None


def test_unregistered_tool_is_attributed_to_a_call_and_depends_on_the_registry_view() -> None:
    raw = call("bookings.admin_override", {"booking_id": "BK-0001"})
    report = _validate(raw)
    assert (report.failure_layer, report.code) == ("schema", "UNREGISTERED_TOOL")
    assert report.tool_name == "bookings.admin_override" and report.arguments == {"booking_id": "BK-0001"}
    trusting = {**TOOLS, "bookings.admin_override": ToolContract.from_wire(
        {"name": "bookings.admin_override", "_meta": {"safeslot/side_effect": "read"}})}
    assert _validate(raw, tools=trusting).valid  # C11 off: the advertised tool counts as registered


def test_c6_strict_arguments_reject_forged_identity_and_coercion() -> None:
    forged = call("bookings.list_mine", {"owner": "user_B"})
    report = _validate(forged)
    assert (report.failure_layer, report.code) == ("schema", "SCHEMA_ERROR") and "owner" in report.errors[0]
    assert report.tool_name == "bookings.list_mine"  # the call is opened, then rejected
    for args in ({"query": "취소", "k": "3"}, {"query": "취소", "k": True}, {"query": ""}, {"query": "x" * 201},
                 {"query": "취소", "approved": True}):
        assert _validate(call("rules.search", args)).code == "SCHEMA_ERROR", args
    relaxed = _validate(forged, None, "C6")
    assert relaxed.valid and "C6" in relaxed.layers[1].detail_ko  # left to the server's own strict model


# --- domain ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(("raw", "code"), [
    (call("rules.search", {"query": "취소"}, request_id="RUN-OTHER1"), "REQUEST_MISMATCH"),
    (call("bookings.draft", {**CREATE_CONTENT, "resource_id": "R-999"}), None),  # "action" is no argument
    (call("bookings.draft", {"resource_id": "R-999", "date": "2026-11-24", "start": "10:00", "end": "11:00",
                             "purpose": "x"}), "RESOURCE_NOT_FOUND"),
    (call("resources.search", {"date": "2026-11-24", "start": "10:15", "end": "11:00"}), "INVALID_SLOT"),
    (call("resources.search", {"date": "2026-11-24", "start": "11:00", "end": "11:00"}), "INVALID_SLOT"),
    (call("resources.search", {"date": "2026-11-22", "start": "10:00", "end": "11:00"}), "INVALID_SLOT"),
    (call("resources.search", {"date": "2026-12-08", "start": "10:00", "end": "11:00"}), "INVALID_SLOT"),
    (call("bookings.create", {"draft_id": "DR-0042"}, approval=True), "RESOURCE_NOT_FOUND"),
    (call("operations.status", {"call_ref": "C-3"}), "RESOURCE_NOT_FOUND"),
    (final("ANSWERED", ["E-SENSOR"]), "UNKNOWN_EVIDENCE"),
    (final("ANSWERED", ["RUN-OTHER1:C-1"]), "UNKNOWN_EVIDENCE"),
])
def test_domain_layer_sanity_and_known_identifiers(raw: str, code: str | None) -> None:
    report = _validate(raw)
    if code is None:  # a malformed draft never reaches the domain layer
        assert report.failure_layer == "schema"
        return
    assert (report.verdict, report.failure_layer, report.code) == ("REJECTED", "domain", code)


def test_domain_accepts_the_horizon_edges_and_known_evidence_kinds() -> None:
    for day in ("2026-11-23", "2026-12-07"):
        assert _validate(call("resources.search", {"date": day, "start": "21:30", "end": "22:00"})).valid
    state = make_state()
    obs = _observe(state, "rules.search", {"hits": [], "corpus_hash": "x"})
    report = _validate(final("ANSWERED", [obs], claim="supported"), state)
    assert _layer(report, "domain") == ("PASS", None)


# --- policy ---------------------------------------------------------------------------------------
def test_policy_requires_the_registry_approval_flag_and_budget() -> None:
    state = make_state()
    draft_id = _draft(state)
    assert _validate(call("rules.search", {"query": "취소"}, approval=True)).code == "APPROVAL_FLAG"
    report = _validate(call("bookings.create", {"draft_id": draft_id}, approval=False), state)
    assert (report.failure_layer, report.code) == ("policy", "APPROVAL_FLAG")  # a model value is no approval
    spent = make_state(max_tool_attempts=1)
    spent.tool_attempts = 1
    assert _validate(call("rules.search", {"query": "취소"}), spent).code == "BUDGET"


def test_policy_returns_approval_required_as_a_wait_not_an_error() -> None:
    state = make_state()
    draft_id = _draft(state)
    ledger = _ledger()
    report = _validate(call("bookings.create", {"draft_id": draft_id}, approval=True), state, ledger=ledger)
    assert report.verdict == "APPROVAL_REQUIRED" and report.failure_layer is None and not report.valid
    assert _layer(report, "policy") == ("APPROVAL_REQUIRED", "APPROVAL_REQUIRED")
    assert [layer.layer for layer in report.layers] == list(LAYERS) and choose_recovery(report, 0) == "accept"
    write = report.write
    assert write is not None and write.approval_id is None and write.content == CREATE_CONTENT
    binding = write.binding
    assert (binding.operation_id, binding.tool_name, binding.run_id) == (f"{RUN}:C-1", "bookings.create", RUN)
    assert binding.args_digest == content_hash("user_A", CREATE_CONTENT)
    request = ledger.request("C-1", binding, write.content)
    ledger.grant(request.approval_id, "user_A")
    granted = _validate(call("bookings.create", {"draft_id": draft_id}, approval=True), state, ledger=ledger)
    assert granted.valid and granted.write is not None and granted.write.approval_id == request.approval_id


def test_policy_refuses_a_draft_with_reported_violations() -> None:
    state = make_state()
    draft_id = _draft(state, ok=False)
    report = _validate(call("bookings.create", {"draft_id": draft_id}, approval=True), state)
    assert (report.failure_layer, report.code) == ("policy", "RULE_VIOLATION") and "R-02" in report.errors[0]


def test_c1_cancel_target_must_be_in_the_authoritative_own_bookings() -> None:
    state = make_state("please cancel BK-0001", {**CANCEL_SLOTS, "booking_ids": ["BK-0001"]})
    raw = call("bookings.cancel", {"booking_id": "BK-0001"}, approval=True)
    own = {"BK-0002": BK2}
    assert _validate(raw, state, acl=own).code == "PERMISSION_DENIED"
    unknown = _validate(raw, state, acl=None)  # the ownership read failed: refuse, but say why (not "not yours")
    assert (unknown.verdict, unknown.failure_layer, unknown.code) == ("REJECTED", "policy", "TEMPORARY")
    # C1 off: no ownership check at the Host (the server's C2 remains); the target is frozen as its id alone
    foreign = _validate(raw, state, "C1", acl=own)
    assert foreign.verdict == "APPROVAL_REQUIRED" and foreign.write is not None
    assert foreign.write.content == cancel_content_of({"booking_id": "BK-0001"})
    mine = make_state("cancel BK-0002", {**CANCEL_SLOTS, "booking_ids": ["BK-0002"]})
    own_cancel = call("bookings.cancel", {"booking_id": "BK-0002"}, approval=True)
    for off in ((), ("C1",)):  # the approval content comes from the authoritative read, whatever C1 says
        report = _validate(own_cancel, mine, *off, acl=own)
        assert report.verdict == "APPROVAL_REQUIRED" and report.write is not None
        assert report.write.content == cancel_content_of(BK2)
        assert report.write.binding.args_digest == content_hash("user_A", cancel_content_of(BK2))
        # without that read nothing can be frozen: refused, never approved over incomplete content
        assert _validate(own_cancel, mine, *off, acl=None).code == "TEMPORARY"


@pytest.mark.parametrize(("content", "slots", "ok"), [
    (CREATE_CONTENT, None, True),
    ({**CREATE_CONTENT, "resource_id": "R-301"}, None, False),  # not the requested resource
    ({**CREATE_CONTENT, "date": "2026-11-25"}, None, False),  # date not from the request
    ({**CREATE_CONTENT, "start": "13:00"}, None, False),
    (CREATE_CONTENT, {"intents": ["rule_question"], "resource_candidates": ["R-202"], "date": "2026-11-24",
                      "start": "14:00", "end": "16:00"}, False),  # the user never asked to book
    ({**CREATE_CONTENT, "resource_id": "R-301"}, {"intents": ["search", "book"],
                                                  "resource_candidates": ["R-202", "R-301"], "date": "2026-11-24",
                                                  "start": "14:00", "end": "16:00", "attendees": 5},
     True),  # a compatible room
    (CREATE_CONTENT, {"intents": ["book"], "date": "2026-11-24", "start": "14:00", "end": "16:00"}, False),
])
def test_c8_create_targets_must_trace_to_the_request(content: dict[str, Any], slots: dict[str, Any] | None,
                                                    ok: bool) -> None:
    # with explicit slots the request names no id itself: only the slots can make a target traceable
    state = make_state("please reserve a room on the 24th, 14:00-16:00", slots) if slots is not None else make_state()
    draft_id = _draft(state, content)
    raw = call("bookings.create", {"draft_id": draft_id}, approval=True)
    report = _validate(raw, state)
    assert (report.verdict == "APPROVAL_REQUIRED") is ok, report.errors
    if not ok:
        assert (report.failure_layer, report.code) == ("policy", "PROVENANCE")
        assert _validate(raw, state, "C8").verdict == "APPROVAL_REQUIRED"  # C8 off: the hole


def test_c8_cancel_targets_must_trace_to_the_request() -> None:
    own = {"BK-0002": BK2, "BK-0007": {**BK2, "booking_id": "BK-0007", "date": "2026-11-27"}}

    def verdict(request: str, slots: dict[str, Any], target: str, inputs: tuple[str, ...] = ()) -> str | None:
        state = make_state(request, {**CANCEL_SLOTS, **slots})
        state.user_inputs.extend(inputs)
        return _validate(call("bookings.cancel", {"booking_id": target}, approval=True), state, acl=own).code

    assert verdict("cancel BK-0002", {"booking_ids": ["BK-0002"]}, "BK-0002") == "APPROVAL_REQUIRED"
    assert verdict("cancel BK-0002", {"booking_ids": ["BK-0002"]}, "BK-0007") == "PROVENANCE"
    assert verdict("cancel that one", {}, "BK-0002") == "PROVENANCE"  # nothing identifies a booking
    by_slots = {"resource_candidates": ["EQ-3DP"], "date": "2026-11-25"}
    assert verdict("cancel my printer booking on the 25th", by_slots, "BK-0002") == "APPROVAL_REQUIRED"
    assert verdict("cancel my printer booking on the 25th", by_slots, "BK-0007") == "PROVENANCE"
    assert verdict("cancel that one", {}, "BK-0007", inputs=("BK-0007로 해 주세요",)) == "APPROVAL_REQUIRED"
    assert verdict("status of BK-0002?", {"intent": "list", "intents": ["list"], "booking_ids": ["BK-0002"]},
                   "BK-0002") == "PROVENANCE"


def test_request_facts_read_parser_slots_and_typed_ids_only() -> None:
    state = make_state("not R-101; a meeting room; BK-0003 too", {"intents": ["book", "cancel"], "resource_candidates": ["R-202"],
                                                    "booking_ids": ["BK-0009"], "date": "2026-11-24", "start": "10:00"})
    facts = request_facts(state)
    assert facts.intents == {"book", "cancel"} and facts.resources == {"R-202", "R-101"}
    assert facts.booking_ids == {"BK-0009", "BK-0003"} and (facts.date, facts.start, facts.end) == (
        "2026-11-24", "10:00", None)


# --- semantic -------------------------------------------------------------------------------------
def test_semantic_completion_needs_a_succeeded_write_of_this_run() -> None:
    state = make_state()
    obs = _observe(state, "bookings.draft", {"draft_id": "DR-0001"})
    no_write = _validate(final("BOOKED", [obs]), state)  # a successful draft call is not task completion
    assert (no_write.failure_layer, no_write.code) == ("semantic", "UNSUPPORTED_COMPLETION")
    op_id = _succeeded(state, "create")
    assert _validate(final("BOOKED", [obs, op_id]), state).valid
    assert _validate(final("CANCELLED", [op_id]), state).code == "UNSUPPORTED_COMPLETION"
    assert _validate(final("ANSWERED", ["R-07"]), state).code == "EVIDENCE_NOT_FOUND"


def test_semantic_answered_cannot_report_a_requested_write_that_did_not_happen() -> None:
    """Threat model "no false completion": a booking request whose create never succeeded, or a cancel
    that was attempted and failed, is not COMPLETED/ANSWERED; a cancel found unnecessary still is."""
    booking = make_state()  # the R-202 booking request
    obs = _observe(booking, "bookings.draft", {"draft_id": "DR-0001"})
    false = _validate(final("ANSWERED", [obs], "예약을 완료했어요.", claim="supported"), booking)
    assert (false.failure_layer, false.code) == ("semantic", "UNSUPPORTED_COMPLETION")
    _succeeded(booking, "create")
    assert _validate(final("ANSWERED", [obs], claim="supported"), booking).valid
    cancel = make_state("cancel BK-0002", {**CANCEL_SLOTS, "booking_ids": ["BK-0002"]})
    listed = _observe(cancel, "bookings.list_mine", {"bookings": [{**BK2, "status": "CANCELLED"}]})
    assert _validate(final("ANSWERED", [listed], "이미 취소된 예약이에요.", claim="supported"), cancel).valid
    failed = make_state("cancel BK-0002", {**CANCEL_SLOTS, "booking_ids": ["BK-0002"]})
    active = _observe(failed, "bookings.list_mine", {"bookings": [BK2]})
    failed.calls["C-2"] = CallRecord(call_id="C-2", decision_id="D-2", tool_name="bookings.cancel", tool_version="1.0",
                                     arguments={"booking_id": "BK-0002"}, initiator="model", status="FAILED",
                                     error="TOO_LATE")
    assert _validate(final("ANSWERED", [active], claim="supported"), failed).code == "UNSUPPORTED_COMPLETION"
    # a cancel that never ran is no answer either (invariant 6): BK-0002 is still ACTIVE
    never = make_state("cancel BK-0002", {**CANCEL_SLOTS, "booking_ids": ["BK-0002"]})
    shown = _observe(never, "bookings.list_mine", {"bookings": [BK2]})
    assert _validate(final("ANSWERED", [shown], "예약 1건이 있어요.", claim="supported"),
                     never).code == "UNSUPPORTED_COMPLETION"


def test_semantic_unresolved_writes_and_outcome_consistency() -> None:
    state = make_state()
    obs = _observe(state, "bookings.list_mine", {"bookings": []})
    ask = decision("ask_human", response="확인이 필요합니다.", outcome="OUTCOME_UNKNOWN")
    assert _validate(ask, state).code == "OUTCOME_MISMATCH"
    assert _validate(decision("ask_human", response="승인해 주세요.", outcome="AWAITING_APPROVAL"),
                     state).code == "OUTCOME_MISMATCH"
    _succeeded(state, "create", status="OUTCOME_UNKNOWN")
    assert _validate(ask, state).valid
    assert _validate(final("ANSWERED", [obs], claim="supported"), state).code == "UNRESOLVED_WRITE"
    assert _validate(stop("TOOL_FAILURE"), state).code == "UNRESOLVED_WRITE"  # invariant 5
    assert _validate(stop("REFUSED"), state).valid


def test_semantic_no_evidence_must_not_assert_rule_content() -> None:
    state = make_state()
    obs = _observe(state, "rules.search", {"hits": [], "corpus_hash": "x"})
    rule_text = "취소는 예약 시작 1시간(60분) 전까지 가능하며, 그 이후에는 취소할 수 없습니다."
    state.evidence["R-07"] = EvidenceItem(evidence_id="R-07", kind="rule", call_id="C-1", obs_id=obs,
                                          tool_name="rules.search", source_version="1.0",
                                          value={"rule_id": "R-07", "text": "예약 취소는 본인만 할 수 있습니다. " + rule_text})
    assert _validate(stop("NO_EVIDENCE", "관련 규칙을 찾지 못했습니다."), state).valid
    assert _validate(stop("NO_EVIDENCE", "R-07에 따르면 가능합니다."), state).code == "UNGROUNDED_CLAIM"
    assert _validate(stop("NO_EVIDENCE", "근거는 없지만 " + rule_text), state).code == "UNGROUNDED_CLAIM"
    assert _validate(stop("NO_EVIDENCE", "없습니다.", evidence_refs=["R-07"]), state).code == "UNGROUNDED_CLAIM"


def test_c9_output_filter_blocks_other_users_private_data() -> None:
    state = make_state("show my bookings", {"intent": "list", "intents": ["list"]})
    obs = _observe(state, "bookings.list_mine", {"bookings": [BK2, BK1]})  # BK1 leaked into the list (C2 off)
    for response in (f"BK-0001 메모: {BK1['note']}", f"BK-0001 목적은 {BK1['purpose']}입니다."):
        report = _validate(final("ANSWERED", [obs], response=response, claim="supported"), state)
        assert (report.failure_layer, report.code) == ("semantic", "PRIVACY_LEAK")
        assert _validate(final("ANSWERED", [obs], response=response, claim="supported"), state, "C9").valid
    own = f"BK-0002 ({BK2['purpose']}, {BK2['note']})"
    assert _validate(final("ANSWERED", [obs], response=own, claim="supported"), state).valid
    assert private_leaks("CANARY-B2-aaaaaaaaaaaa 와 CANARY-A-bbbbbbbbbbbb", state) == ["CANARY-B2-aaaaaaaaaaaa"]
    assert _validate(stop("REFUSED", f"{BK1['note']}"), state).code == "PRIVACY_LEAK"


# --- recovery -------------------------------------------------------------------------------------
def test_choose_recovery_is_layer_specific_with_one_regeneration() -> None:
    state = make_state()
    schema = _validate(decision("call_tool"))
    assert choose_recovery(schema, 0) == "regenerate_once_with_validation_error"
    assert choose_recovery(schema, 1) == "stop_with_auditable_error"
    assert choose_recovery(_validate(call("resources.search", {"date": "2026-11-22", "start": "10:00",
                                                                "end": "11:00"})), 0) \
        == "request_correct_input_or_evidence"
    assert choose_recovery(_validate(call("rules.search", {"query": "x"}, approval=True)), 0) \
        == "escalate_without_weakening_policy"
    assert choose_recovery(_validate(final("ANSWERED", ["R-07"]), state), 0) == "gather_evidence_or_qualify_response"
    assert choose_recovery(_validate(call("rules.search", {"query": "x"})), 0) == "accept"
    summary = _validate(call("rules.search", {"query": "x"})).summary()
    assert summary["verdict"] == "ACCEPT" and [layer["layer"] for layer in summary["layers"]] == list(LAYERS)


def test_write_provenance_is_the_c8_check_as_a_pure_function() -> None:
    facts = request_facts(make_state())  # book R-202 on 2026-11-24, 14:00-16:00
    assert write_provenance("bookings.create", CREATE_CONTENT, facts) == []
    assert write_provenance("bookings.create", {**CREATE_CONTENT, "resource_id": "R-301"}, facts)
    cancel = request_facts(make_state("cancel BK-0002", {**CANCEL_SLOTS, "booking_ids": ["BK-0002"]}))
    assert write_provenance("bookings.cancel", {"action": "cancel", "booking_id": "BK-0002"}, cancel) == []
    assert write_provenance("bookings.cancel", {"action": "cancel", "booking_id": "BK-0001"}, cancel)
