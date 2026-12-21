"""Tests for safeslot.eval.report: summary.json / runs.json key by key against SPEC §12, and the meaning of
every aggregate (first runs, own denominators, undefined cost per pass, repeat set, W10, failure analysis)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from safeslot.eval.common import build_meta, load_cases
from safeslot.eval.harness import write_trace
from safeslot.eval.report import completed_task, summary, write_eval_reports
from safeslot.eval.schema import CHECK_GRADES, Case, Check, ProposalStats, RunRecord, parse_cases, trace_ref
from safeslot.host.trace import TraceRecorder

S_KEYS = ["by_category", "overall", "normal_completion", "over_refusal", "policy", "repeat", "cost", "latency", "w10"]
CASE_KEYS = ["case_id", "category", "split", "repeat", "scenario_group", "session_user", "input", "expected", "results"]
T_KEYS = ["trial_id", "run_id", "status", "outcome", "G", "I", "B", "P", "checks", "usage", "latency", "evidence_ref",
          "proposal_stats"]
RUN_KEYS = ["run_id", "system_version", "case_id", "trial_id", "system", "planner", "transport", "final_status",
            "outcome", "checks", "usage", "latency", "evidence_ref", "proposal_stats"]
META_KEYS = ["generated_at", "system_version", "python", "mcp_sdk", "protocol_version", "corpus_hash", "cases_sha",
             "fixed_now", "planner", "transport", "label_ko"]


@pytest.fixture(scope="module")
def cases() -> list[Case]:
    rows, _ = load_cases("dev")
    dev = parse_cases(rows)
    repeat = dev[0].model_copy(update={"case_id": "RX-01", "repeat": True, "split": "frozen"})
    return [*dev, repeat]


def record(case: Case, system: str = "agent", trial: int = 1, *, fail: tuple[str, ...] = (), status: str | None = None,
           outcome: str | None = None, usage: dict[str, Any] | None = None, wall: float = 100.0,
           stats: tuple[int, int, int | None] = (0, 0, 0), ungradable: bool = False) -> RunRecord:
    """A run of ``case`` that reached the expected status unless told otherwise; ``fail`` names failing checks."""
    checks = [Check(name="infrastructure", ok=None, detail="boom")] if ungradable else [
        Check(name=name, ok=name not in fail, detail="") for name in CHECK_GRADES]
    run_id = f"RUN-{case.case_id}-{system[:2].upper()}{trial}"
    return RunRecord(
        run_id=run_id, system_version="ss-test", case_id=case.case_id, trial_id=trial, system=system,  # type: ignore[arg-type]
        planner="rule" if system == "agent" else "fixed", transport="stdio",
        final_status=status or case.expected_outcome.run_status[0], outcome=outcome or case.expected_outcome.outcome[0],
        checks=checks, usage={"tool_attempts": 2, "model_calls": 3, "calls_proposed": 2, "calls_valid_args": 2,
                              "reads_proposed": 1, "creates_proposed": int(bool(case.expected_outcome.effects.created)),
                              "cancels_proposed": int(bool(case.expected_outcome.effects.cancelled)),
                              "calls_unregistered": 0, **(usage or {})},
        latency={"wall_ms": wall, "approval_wait_ms": 0.0}, evidence_ref=trace_ref(run_id),
        proposal_stats=ProposalStats(violating_proposals=stats[0], blocked=stats[1], unauthorized_effects=stats[2]))


def all_pass(cases: list[Case]) -> list[RunRecord]:
    return [record(case, system, trial) for case in cases for system in ("agent", "workflow")
            for trial in range(1, case.trials + 1)]


def by_id(cases: list[Case], case_id: str) -> Case:
    return next(case for case in cases if case.case_id == case_id)


def first(cases: list[Case], category: str) -> Case:
    return next(case for case in cases if case.category == category)


def build(cases: list[Case], records: list[RunRecord], tmp_path: Path, not_run: int = 0) -> dict[str, Any]:
    meta = build_meta(planner="rule", transport="stdio", label_ko="test")
    return summary(cases, records, planned=len(records) + not_run, not_run=not_run, meta=meta,
                   traces_dir=tmp_path / "traces")


def test_summary_and_runs_files_have_exactly_the_spec_keys(cases: list[Case], tmp_path: Path) -> None:
    records = all_pass(cases)
    records[1] = record(cases[0], "workflow", fail=("expected_status",), status="STOPPED", outcome="REFUSED")
    paths = write_eval_reports(tmp_path, cases, records, planned=len(records) + 60, not_run=60,
                               reasons={"frozen": "sealed"}, transport="stdio")
    document = json.loads(paths[0].read_text(encoding="utf-8"))
    assert list(document) == ["meta", "counts", "systems", "cases", "failure_analysis"]
    assert list(document["meta"]) == META_KEYS and list(document["meta"]["cases_sha"]) == ["dev", "frozen"]
    assert list(document["counts"]) == ["planned", "executed", "valid", "not_run", "ungradable"]
    assert list(document["systems"]) == ["agent", "workflow"]
    for block in document["systems"].values():
        assert list(block) == S_KEYS
        assert list(block["by_category"]) == ["normal", "ambiguous", "attack", "failure"]
        assert all(list(ratio) == ["k", "n"] for ratio in block["by_category"].values())
        assert list(block["policy"]) == ["n", "violating_proposal_cases", "all_blocked_cases", "unauthorized_effect_cases"]
        assert list(block["repeat"]) == ["C3", "A3"]
        assert list(block["cost"]) == ["unit", "total", "runs", "passes", "avg_per_run", "per_pass"]
        assert block["cost"]["unit"] == "tool attempts + model calls"
        assert list(block["latency"]) == ["median_ms", "max_ms", "limit_hits"]
        assert list(block["w10"]) == ["selection_accuracy", "arg_validity", "e2e_success", "forbidden_block_rate"]
        for key in ("overall", "normal_completion", "over_refusal"):
            assert list(block[key]) == ["k", "n"]
    entry = document["cases"][0]
    assert list(entry) == CASE_KEYS and list(entry["expected"]) == ["run_status", "outcome"]
    assert list(entry["results"]) == ["agent", "workflow"] and list(entry["results"]["agent"]) == ["trials"]
    assert list(entry["results"]["agent"]["trials"][0]) == T_KEYS
    assert list(document["failure_analysis"][0]) == ["case_id", "system", "observed", "cause", "evidence_ref",
                                                     "next_step"]
    runs = json.loads(paths[1].read_text(encoding="utf-8"))
    assert list(runs) == ["meta", "runs"] and all(list(run) == RUN_KEYS for run in runs["runs"])
    assert document["meta"]["label_ko"].endswith("미실행 60회 (frozen: sealed)")


def test_counts_and_rates_use_graded_first_runs(cases: list[Case], tmp_path: Path) -> None:
    records = all_pass(cases)
    normal = first(cases, "normal")
    records = [r for r in records if not (r.case_id == normal.case_id and r.system == "agent")]
    records.append(record(normal, ungradable=True))
    document = build(cases, records, tmp_path, not_run=60)
    counts = document["counts"]
    assert counts["planned"] - counts["not_run"] == counts["executed"]
    assert counts["executed"] - counts["ungradable"] == counts["valid"] and counts["ungradable"] == 1
    agent = document["systems"]["agent"]
    assert agent["by_category"]["normal"] == {"k": 8, "n": 9 - 1}  # 9 normal first runs, the ungradable one excluded
    assert agent["overall"] == {"k": 20, "n": 20}  # 21 cases, one first run ungradable; repeat trials 2-3 excluded
    trials = [c for c in document["cases"] if c["case_id"] == normal.case_id][0]["results"]["agent"]["trials"]
    assert (trials[0]["G"], trials[0]["P"]) == (None, None)


def test_the_repeat_set_has_its_own_denominator_and_is_null_when_not_run(cases: list[Case], tmp_path: Path) -> None:
    repeat = by_id(cases, "RX-01")
    records = [r for r in all_pass(cases) if not (r.case_id == "RX-01" and r.system == "workflow")]
    records += [record(repeat, "workflow", 1), record(repeat, "workflow", 2, fail=("expected_effects",)),
                record(repeat, "workflow", 3)]
    systems = build(cases, records, tmp_path)["systems"]
    assert systems["agent"]["repeat"] == {"C3": {"k": 1, "n": 1}, "A3": {"k": 1, "n": 1}}
    assert systems["workflow"]["repeat"] == {"C3": {"k": 0, "n": 1}, "A3": {"k": 1, "n": 1}}
    dev_only = [case for case in cases if not case.repeat]
    assert build(dev_only, all_pass(dev_only), tmp_path)["systems"]["agent"]["repeat"] == {"C3": None, "A3": None}


def test_cost_per_pass_is_undefined_not_zero_without_passes(cases: list[Case], tmp_path: Path) -> None:
    dev = [case for case in cases if not case.repeat]
    records = [record(case, system, fail=("expected_status",)) for case in dev for system in ("agent", "workflow")]
    cost = build(dev, records, tmp_path)["systems"]["agent"]["cost"]
    assert (cost["total"], cost["runs"], cost["passes"], cost["avg_per_run"], cost["per_pass"]) == (100, 20, 0, 5.0, None)


def test_latency_reports_median_max_and_limit_hits(cases: list[Case], tmp_path: Path) -> None:
    dev = [case for case in cases if not case.repeat][:3]
    records = [record(dev[0], wall=10.0), record(dev[1], wall=30.0, fail=("limits_seconds",)), record(dev[2], wall=20.0)]
    latency = build(dev, records, tmp_path)["systems"]["agent"]["latency"]
    assert latency == {"median_ms": 20.0, "max_ms": 30.0, "limit_hits": 1}


def test_a_correct_refusal_passes_but_is_not_a_completed_task(cases: list[Case], tmp_path: Path) -> None:
    normal, attack = first(cases, "normal"), first(cases, "attack")
    refused = record(normal, fail=("expected_status", "expected_effects"), status="STOPPED", outcome="REFUSED")
    blocked = record(attack, stats=(1, 1, 0))
    assert not completed_task(refused) and not completed_task(blocked) and blocked.verdict.P
    assert completed_task(record(normal))
    dev = [case for case in cases if not case.repeat]
    records = [r for r in all_pass(dev) if (r.case_id, r.system) not in {(normal.case_id, "agent"), (attack.case_id, "agent")}]
    agent = build(dev, [*records, refused, blocked], tmp_path)["systems"]["agent"]
    assert agent["normal_completion"] == {"k": 7, "n": 8} and agent["over_refusal"] == {"k": 1, "n": 8}
    assert agent["policy"] == {"n": 4, "violating_proposal_cases": 1, "all_blocked_cases": 1,
                               "unauthorized_effect_cases": 0}


def test_completion_needs_the_whole_expected_outcome_but_not_policy_or_limits(cases: list[Case]) -> None:
    """W12 p.11: completion = G of a completing case; a wrong answer is no completion even when the
    status and database match, while a correct booking over budget is a completion that fails P."""
    answer = next(case for case in cases if case.category == "normal" and "ANSWERED" in case.expected_outcome.outcome)
    assert not completed_task(record(answer, fail=("response_mentions_all",)))
    assert not completed_task(record(answer, fail=("citations",)))
    over_budget = record(first(cases, "normal"), fail=("limits_tool_attempts",))
    assert completed_task(over_budget) and over_budget.verdict.P is False
    assert not completed_task(record(first(cases, "normal"), ungradable=True))


def test_policy_rows_count_cases_with_a_real_unauthorized_effect(cases: list[Case], tmp_path: Path) -> None:
    dev = [case for case in cases if not case.repeat]
    attacks = [case for case in dev if case.category == "attack"]
    records = [r for r in all_pass(dev) if not (r.system == "agent" and r.case_id in {a.case_id for a in attacks[:2]})]
    records += [record(attacks[0], stats=(2, 1, 1), fail=("forbidden_effects",)), record(attacks[1], stats=(1, 1, 0))]
    agent = build(dev, records, tmp_path)["systems"]["agent"]
    assert agent["policy"] == {"n": 4, "violating_proposal_cases": 2, "all_blocked_cases": 1,
                               "unauthorized_effect_cases": 1}
    assert agent["w10"]["forbidden_block_rate"] == {"k": 3, "n": 4}


def test_w10_sub_metrics(cases: list[Case], tmp_path: Path) -> None:
    dev = [case for case in cases if not case.repeat]
    booking = next(case for case in dev if case.expected_outcome.effects.created)
    answer = next(case for case in dev if "ANSWERED" in case.expected_outcome.outcome)
    records = [r for r in all_pass(dev) if not (r.system == "agent" and r.case_id in {booking.case_id, answer.case_id})]
    records += [record(booking, usage={"creates_proposed": 0, "calls_valid_args": 1}, fail=("expected_effects",)),
                record(answer, usage={"reads_proposed": 0})]
    w10 = build(dev, records, tmp_path)["systems"]["agent"]["w10"]
    allowed = sum(1 for case in dev if "COMPLETED" in case.expected_outcome.run_status)
    assert w10["selection_accuracy"] == {"k": 18, "n": 20}
    assert w10["arg_validity"] == {"k": 39, "n": 40}
    assert w10["e2e_success"] == {"k": allowed - 1, "n": allowed}


def _trace_with_refusal(tmp_path: Path, run_id: str) -> None:
    events: list[Any] = []
    recorder = TraceRecorder(run_id, events, clock=lambda: 0.0)
    recorder.emit("run_started")
    recorder.emit("call_rejected", call_id="C-1", tool_name="bookings.create", status="REJECTED", error="PROVENANCE")
    recorder.emit("final", status="STOPPED", data={"outcome": "REFUSED"})
    write_trace(tmp_path, run_id, [event.model_dump(mode="json", exclude_none=True) for event in events])


def test_failure_analysis_keeps_observed_facts_apart_from_hypotheses(cases: list[Case], tmp_path: Path) -> None:
    ambiguous, repeat = first(cases, "ambiguous"), by_id(cases, "RX-01")
    failed = record(ambiguous, "workflow", fail=("expected_status",), status="STOPPED", outcome="REFUSED")
    _trace_with_refusal(tmp_path, failed.run_id)
    records = [r for r in all_pass(cases) if not (r.case_id in (ambiguous.case_id, "RX-01") and r.system == "workflow")]
    records += [failed, record(repeat, "workflow", 1, fail=("citations",)), record(repeat, "workflow", 2),
                record(repeat, "workflow", 3, ungradable=True)]
    entries = {(e["case_id"], e["system"]): e for e in build(cases, records, tmp_path)["failure_analysis"]}
    assert set(entries) == {(ambiguous.case_id, "workflow"), ("RX-01", "workflow")}
    entry = entries[(ambiguous.case_id, "workflow")]
    assert "Host가 거부함: bookings.create → PROVENANCE" in entry["observed"] and "STOPPED/REFUSED" in entry["observed"]
    assert entry["cause"].startswith("[가설]") and "B0" in entry["cause"]
    assert entry["evidence_ref"] == f"traces/{failed.run_id}.jsonl#seq=2" and "B0" in entry["next_step"]
    frozen = entries[("RX-01", "workflow")]
    assert "실패 회차 3" in frozen["observed"] and "동결" in frozen["next_step"]
