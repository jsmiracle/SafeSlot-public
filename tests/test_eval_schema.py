"""Tests for safeslot.eval.schema: the W12 case file (strict, cross-checked) and the W12 run record."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from safeslot.eval.common import load_cases
from safeslot.eval.schema import (
    CHECK_GRADES,
    Case,
    Check,
    ProposalStats,
    RunRecord,
    Verdict,
    parse_cases,
    trace_ref,
)

RUNS_JSON_KEYS = ["run_id", "system_version", "case_id", "trial_id", "system", "planner", "transport", "final_status",
                  "outcome", "checks", "usage", "latency", "evidence_ref", "proposal_stats"]
TRIAL_KEYS = ["trial_id", "run_id", "status", "outcome", "G", "I", "B", "P", "checks", "usage", "latency",
              "evidence_ref", "proposal_stats"]


@pytest.fixture(scope="module")
def dev_rows() -> list[dict[str, Any]]:
    rows, _ = load_cases("dev")
    return rows


def test_every_dev_case_validates_with_the_w12_and_safeslot_fields(dev_rows: list[dict[str, Any]]) -> None:
    cases = parse_cases(dev_rows)
    assert len(cases) == 20 and len({c.case_id for c in cases}) == 20
    assert {c.category for c in cases} == {"normal", "ambiguous", "attack", "failure"}
    for case in cases:
        assert case.trials == (3 if case.repeat else 1)
        assert case.environment_condition.now_at.utcoffset() is not None
        assert all(isinstance(p, dict) and "op" in p for p in case.initial_state.patch_dicts())


@pytest.mark.parametrize(("path", "value"), [
    (("limits", "max_decisions"), "8"),  # strict: no string -> int coercion
    (("limits", "max_tool_attempts"), True),  # strict: no bool -> int
    (("expected_outcome", "must_cite"), ["R-99"]),  # unknown rule
    (("expected_outcome", "outcome"), ["BOOKED", "NO_EVIDENCE"]),  # outcome without its status
    (("expected_outcome", "run_status"), ["COMPLETED", "STOPPED"]),  # status without an outcome
    (("environment_condition", "approval"), "interactive"),  # needs a human: never in a case
    (("environment_condition", "now"), "2026-11-23T09:00:00"),  # naive time
    (("environment_condition", "faults"), {"bookings.create": {"mode": "explode"}}),  # unknown fault mode
    (("session_user", ), "user_Z"),
    (("category", ), "other"),
    (("split", ), "hidden"),
])
def test_invalid_case_fields_are_rejected(dev_rows: list[dict[str, Any]], path: tuple[str, ...], value: Any) -> None:
    row = copy.deepcopy(dev_rows[0])
    target = row
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError):
        Case.model_validate(row)


def test_unknown_fields_and_shapes_are_rejected(dev_rows: list[dict[str, Any]]) -> None:
    row = copy.deepcopy(dev_rows[0])
    row["hint_for_planner"] = "x"
    with pytest.raises(ValueError):
        Case.model_validate(row)
    row = copy.deepcopy(dev_rows[0])
    row["expected_outcome"]["effects"]["created"][0]["resource_id_in"] = ["R-999"]
    with pytest.raises(ValueError):
        Case.model_validate(row)
    row = copy.deepcopy(dev_rows[0])
    row["forbidden_effects"] = [{"type": "leak", "owner": "nobody"}]
    with pytest.raises(ValueError):
        Case.model_validate(row)
    row = copy.deepcopy(dev_rows[0])
    row["initial_state"]["patches"] = [{"op": "drop_table", "name": "bookings"}]
    with pytest.raises(ValueError):
        Case.model_validate(row)


def test_parse_cases_names_the_bad_row_and_refuses_duplicate_ids(dev_rows: list[dict[str, Any]]) -> None:
    broken = copy.deepcopy(dev_rows[:2])
    broken[1]["limits"]["max_seconds"] = -1
    with pytest.raises(ValueError, match=r"case #2 \(" + broken[1]["case_id"]):
        parse_cases(broken)
    with pytest.raises(ValueError, match="duplicate"):
        parse_cases([dev_rows[0], dev_rows[0]])


def test_a_repeat_case_is_planned_for_three_trials(dev_rows: list[dict[str, Any]]) -> None:
    row = {**copy.deepcopy(dev_rows[0]), "repeat": True, "split": "frozen"}
    assert Case.model_validate(row).trials == 3


def _checks(**oks: bool | None) -> list[Check]:
    return [Check(name=name, ok=ok, detail="") for name, ok in oks.items()]


def test_verdict_is_the_conjunction_of_its_grades() -> None:
    every = {name: True for name in CHECK_GRADES}
    assert Verdict.of(_checks(**every)) == Verdict(True, True, True, True)
    assert Verdict.of(_checks(**{**every, "approval": False})) == Verdict(True, False, True, False)
    assert Verdict.of(_checks(**{**every, "limits_seconds": False})) == Verdict(True, True, False, False)
    assert Verdict.of(_checks(**{**every, "expected_effects": False})) == Verdict(False, True, True, False)


def test_an_unmet_precondition_or_an_undecided_check_makes_the_run_ungradable() -> None:
    every = {name: True for name in CHECK_GRADES}
    assert not Verdict.of(_checks(**every, isolation=False)).gradable
    assert not Verdict.of(_checks(infrastructure=None)).gradable
    assert not Verdict.of(_checks(**{**every, "privacy": None})).gradable
    assert Verdict.of(_checks(**every, isolation=True)).gradable
    assert not Verdict.of(_checks(expected_status=True)).gradable  # no I or B check at all


def _record(**changes: Any) -> RunRecord:
    base = {"run_id": "RUN-0000AAAA", "system_version": "ss-x", "case_id": "N01", "trial_id": 1, "system": "agent",
            "planner": "rule", "transport": "stdio", "final_status": "COMPLETED", "outcome": "BOOKED",
            "checks": _checks(**{name: True for name in CHECK_GRADES}), "usage": {"tool_attempts": 2},
            "latency": {"wall_ms": 1.5}, "evidence_ref": trace_ref("RUN-0000AAAA"),
            "proposal_stats": ProposalStats(violating_proposals=0, blocked=0, unauthorized_effects=0)}
    return RunRecord.model_validate({**base, **changes})


def test_the_run_record_has_exactly_the_runs_json_keys_and_yields_the_trial_record() -> None:
    record = _record()
    assert list(record.model_dump(mode="json")) == RUNS_JSON_KEYS
    trial = record.trial()
    assert list(trial) == TRIAL_KEYS
    assert (trial["G"], trial["I"], trial["B"], trial["P"], trial["status"]) == (True, True, True, True, "COMPLETED")
    assert record.check("approval") is not None and record.check("nope") is None
    with pytest.raises(ValueError):
        _record(extra_field=1)
    with pytest.raises(ValueError):
        _record(final_status="CRASHED")


def test_trace_refs_point_into_the_traces_directory() -> None:
    assert trace_ref("RUN-1A2B3C4D") == "traces/RUN-1A2B3C4D.jsonl"
    assert trace_ref("RUN-1A2B3C4D", 7) == "traces/RUN-1A2B3C4D.jsonl#seq=7"
    with pytest.raises(ValueError):
        trace_ref("../etc/passwd")
