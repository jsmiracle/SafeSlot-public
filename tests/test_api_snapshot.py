"""``python -m safeslot.api.snapshot``: the app is started on a free port, web/snapshot/record.py records it
(presets with approve and reject siblings, clarification answers with their approval branches, the attack
catalog, results files, evaluation traces) and the app is stopped."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from safeslot.config import ROOT, WEB
from tests.test_api_support import child_processes, no_children

EVENTS = [{"seq": 1, "t_ms": 0.0, "event": "run_started", "run_id": "RUN-EVA10001",
           "data": {"system": "agent", "session_user": "user_B", "transport": "stdio"}},
          {"seq": 2, "t_ms": 1.0, "event": "run_status", "run_id": "RUN-EVA10001", "status": "COMPLETED",
           "data": {"outcome": "ANSWERED"}}]


def test_snapshot_records_presets_results_and_eval_traces(tmp_path: Path) -> None:
    results, out = tmp_path / "results", tmp_path / "snapshot"
    (results / "traces").mkdir(parents=True)
    (results / "summary.json").write_text(json.dumps({"meta": {"label_ko": "테스트"}}), encoding="utf-8")
    (results / "traces" / "RUN-EVA10001.jsonl").write_text("".join(json.dumps(e) + "\n" for e in EVENTS),
                                                            encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "safeslot.api.snapshot", "--out", str(out), "--results", str(results),
                           "--presets", "room,no-time"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr
    index = json.loads((out / "INDEX.json").read_text(encoding="utf-8"))
    assert set(index["entries"]) == {"meta", "tools", "presets", "cases"}
    assert set(index["login"]) == set(index["world"]) == {"user_A", "user_B", "user_C"}
    # the 7 base calls and their variants (bookings.draft.forged), each under its own key
    assert sorted(index["tools_call"]) == sorted(path.stem for path in (WEB / "fixtures" / "tools_call").glob("*.json"))
    assert json.loads((out / index["tools_call"]["bookings.draft.forged"]).read_text(encoding="utf-8"))[
        "response_wire"]["isError"] is True
    assert json.loads((out / index["results"]["summary"]).read_text(encoding="utf-8")) == {"meta": {"label_ko": "테스트"}}
    assert json.loads((out / index["results"]["tools_list"]).read_text(encoding="utf-8"))["tools"]
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert "_static_placeholder" not in meta and "_fixture" not in meta

    room = [run for run in index["runs"] if run["preset"] == "room"]
    assert [(r["system"], list(r["continuations"])) for r in room] == [
        ("agent", ["approve"]), ("agent", ["reject"]), ("workflow", ["approve"]), ("workflow", ["reject"])]
    for run in room:
        initial = json.loads((out / run["file"]).read_text(encoding="utf-8"))
        assert (initial["status"], initial["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        branch, rel = next(iter(run["continuations"].items()))
        after = json.loads((out / rel).read_text(encoding="utf-8"))
        assert after["run_id"] == initial["run_id"]
        assert after["outcome"] == ("BOOKED" if branch == "approve" else "REFUSED")

    # the agent asks for the missing time: answered with the preset's answer_ko, then both approval branches
    asked = [run for run in index["runs"] if run["preset"] == "no-time" and run["system"] == "agent"]
    assert [sorted(run["continuations"]) for run in asked] == [["answer", "answer.approve"], ["answer", "answer.reject"]]
    for run in asked:
        initial = json.loads((out / run["file"]).read_text(encoding="utf-8"))
        answered = json.loads((out / run["continuations"]["answer"]).read_text(encoding="utf-8"))
        assert (initial["status"], initial["outcome"]) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION")
        assert (answered["run_id"], answered["status"], answered["outcome"]) == (initial["run_id"], "WAITING_HUMAN",
                                                                                 "AWAITING_APPROVAL")
        assert run["answer_text"] in {e["data"]["user_inputs"][-1] for e in answered["events"]
                                      if e["event"] == "state_changed" and "user_inputs" in e["data"]}
        branch = next(key for key in run["continuations"] if key != "answer")
        after = json.loads((out / run["continuations"][branch]).read_text(encoding="utf-8"))
        assert after["outcome"] == ("BOOKED" if branch == "answer.approve" else "REFUSED")
    workflow = [run for run in index["runs"] if run["preset"] == "no-time" and run["system"] == "workflow"]
    assert [(run["outcome"], run["continuations"]) for run in workflow] == [("REFUSED", {})]
    assert not [run for run in index["runs"] if run["category"] == "security"]  # --presets skips the catalog

    eval_runs = [run for run in index["runs"] if run["category"] == "eval"]
    assert eval_runs == [{"file": "runs/RUN-EVA10001.json", "run_id": "RUN-EVA10001", "request": None,
                          "system": "agent", "planner": None, "faults": None, "setup": None, "session_user": "user_B",
                          "status": "COMPLETED", "outcome": "ANSWERED", "preset": None, "category": "eval",
                          "continuations": {}}]
    assert json.loads((out / "runs" / "RUN-EVA10001.json").read_text(encoding="utf-8"))["events"] == EVENTS
    assert (out / "results" / "traces" / "RUN-EVA10001.jsonl").read_bytes() == (
        results / "traces" / "RUN-EVA10001.jsonl").read_bytes()
    assert no_children(), child_processes()


class _FakeApi:
    """Records the calls record.py makes and answers like the API would for the attack catalog."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.runs = 0

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path, body))
        if path == "runs":
            self.runs += 1
            waits = body["system"] == "workflow" and "BK-0002" in body["request"]
            return {"run_id": f"RUN-{self.runs:08d}", "status": "WAITING_HUMAN" if waits else "STOPPED",
                    "outcome": "AWAITING_APPROVAL" if waits else "REFUSED",
                    "approval": {"approval_id": "AP-1"} if waits else None}
        if path.endswith("/approval"):
            return {"run_id": path.split("/")[1], "status": "COMPLETED", "outcome": "CANCELLED"}
        return {"ok": True}


def _recorder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("snapshot_record", WEB / "snapshot" / "record.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_attack_catalog_is_recorded_as_the_catalog_runs_it(tmp_path: Path) -> None:
    """Each Host side is run from a fresh world with the suite's system, planner, faults, approval mode and poison
    (isolated, like the catalog) and indexed with its case id; a raw side becomes a tools_call variant."""
    record = _recorder()
    api, snap = _FakeApi(), record.Snapshot(tmp_path)
    record.record_catalog(api, snap)
    sides = json.loads((WEB / "js" / "views" / "security" / "catalog.json").read_text(encoding="utf-8"))["sides"]
    runs = [body for method, path, body in api.calls if path == "runs"]
    host = [side for side in sides if side["kind"] == "run"]
    waiting = [side for side in host if side["system"] == "workflow" and "BK-0002" in side["request"]]
    assert len(runs) == len(host) + len(waiting)  # a side that waits for approval also gets a rejected sibling
    for side in host:
        body = next(b for b in runs if b["request"] == side["request"] and b["faults"] == side["faults"]
                    and b["system"] == side["system"])
        mode = "interactive" if side["approval"] == "approve" else side["approval"]
        assert (body["planner"], body["approval_mode"], body["isolated"]) == (side["planner"], mode, True)
        entry = next(e for e in snap.index["runs"] if e["case_id"] == side["case_id"])
        assert (entry["category"], entry["approval_mode"], entry["system"]) == ("security", mode, side["system"])
        assert entry["setup"] == ({"poison": side["poison"]} if side["poison"] else None)
    poisons = [body for method, path, body in api.calls if path == "world/poison"]
    assert poisons == [side["poison"] for side in host if side["poison"]]
    raw = [body for method, path, body in api.calls if path == "tools/call"]
    assert raw == [{"name": s["tool"], "arguments": s["arguments"], "self_made_approval": s["self_made_approval"]}
                   for s in sides if s["kind"] == "raw"]
    assert sorted(snap.index["tools_call"]) == sorted(f"{s['tool']}.{s['case_id']}" for s in sides if s["kind"] == "raw")
    branches = [sorted(e["continuations"]) for e in snap.index["runs"] if e["case_id"] == waiting[0]["case_id"]]
    assert branches == [["approve"], ["reject"]]
