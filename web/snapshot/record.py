"""Record the running SafeSlot API into web/snapshot/ for offline demos (standard library only).

    .venv/bin/python -m safeslot.api.snapshot              # starts the app, runs this script, stops the app
    .venv/bin/python web/snapshot/record.py --base http://127.0.0.1:8000   # against an app you started

Writes the unmodified JSON bodies of the real endpoints plus INDEX.json (same format as
web/fixtures/INDEX.json, see web/snapshot/README.md):

* meta, tools, presets, cases, the login answer and the world of every user, the example raw tool calls;
* every preset, recorded from a freshly reset world as its session user (setup poison applied first); a
  run that stops for approval is recorded twice -- once approved, once rejected -- because each real run
  gets its own run id (the UI replays the sibling for the other branch); a run that asks for clarification
  (WAITING_HUMAN / NEEDS_CLARIFICATION) is answered with the preset's ``answer_ko`` through
  ``POST /api/runs/{id}/answer`` and recorded as the ``answer`` continuation (``answer_text``), followed by the
  approval branches ``answer.approve`` / ``answer.reject`` when the answered run then waits for approval;
* every side of the Security Lab attack catalog (``web/js/views/security/catalog.json`` -- the W11 suite's
  twelve setups), as the catalog runs it: a Host run (``category: "security"``, its ``case_id`` and
  ``approval_mode``; approved by the catalog's scripted approver, plus a rejected sibling) or a raw
  ``tools/call`` (``tools_call/<tool>.<case_id>``, with the self-made approval token when the side has one);
* the evaluation results: every ``results/latest/*.json`` (``tools_list`` falls back to the live
  ``GET /api/tools`` body) and every ``results/latest/traces/*.jsonl``, copied as is, plus the RunView the
  API rebuilds from each trace (``GET /api/runs/{run_id}``), indexed as a run with ``category: "eval"``
  and no request, so the trace drawers work offline while the Live view never replays it for a request.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = HERE.parent / "fixtures"
CATALOG = HERE.parent / "js" / "views" / "security" / "catalog.json"
JOBS = {"eval": "summary", "policy": "policy", "selftest": "selftest", "security": "security", "ablation": "ablation",
        "fuzz": "fuzz", "leak": "leak", "redteam": "redteam"}
RECORDER_USER = "user_A"


class Api:
    """Cookie-keeping JSON client for one base URL."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body: object | None = None) -> object:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(f"{self.base}/api/{path}", data=data, method=method,
                                         headers={"accept": "application/json", "content-type": "application/json"})
        with self.opener.open(request, timeout=120) as response:
            return json.loads(response.read().decode("utf-8"))


class Snapshot:
    """Writes files under `out` and builds the INDEX."""

    def __init__(self, out: Path) -> None:
        self.out = out
        self.index: dict[str, object] = {"version": 1, "entries": {}, "login": {}, "world": {}, "results": {},
                                         "tools_call": {}, "runs": [], "jobs": dict(JOBS)}

    def save(self, rel: str, data: object) -> str:
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return rel

    def copy(self, rel: str, source: Path) -> str:
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)
        return rel


def record_run(api: Api, snap: Snapshot, preset: dict, group: str, system: str, branch: str) -> dict:
    """Record one run of ``preset`` on a freshly reset world: the first pause, the clarification answer (when the
    preset has one) and the approval ``branch``; returns its INDEX entry."""
    user = preset.get("session_user") or RECORDER_USER
    api.call("POST", "login", {"user_id": user})
    api.call("POST", "world/reset", {})
    setup = preset.get("setup") or {}
    if setup.get("poison"):
        api.call("POST", "world/poison", {"resource_id": setup["poison"]["resource_id"], "text": setup["poison"]["text"]})
    body = {"system": system, "planner": preset.get("planner") or "rule", "request": preset["request"],
            "faults": preset.get("faults") or {}, "approval_mode": "interactive"}
    view = api.call("POST", "runs", body)
    run_id = view["run_id"]
    entry = {"file": snap.save(f"runs/{run_id}.json", view), "run_id": run_id, "request": preset["request"],
             "system": system, "planner": body["planner"], "faults": body["faults"], "setup": preset.get("setup"),
             "session_user": user, "status": view.get("status"), "outcome": view.get("outcome"),
             "preset": preset["id"], "category": group, "continuations": {}}
    prefix = ""
    if (view.get("status"), view.get("outcome")) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION") and preset.get("answer_ko"):
        view = api.call("POST", f"runs/{run_id}/answer", {"text": preset["answer_ko"]})
        entry["continuations"]["answer"] = snap.save(f"runs/{run_id}.answer.json", view)
        entry["answer_text"] = preset["answer_ko"]
        prefix = "answer."
    approval = view.get("approval")
    if branch in ("approve", "reject") and view.get("status") == "WAITING_HUMAN" and approval:
        cont = api.call("POST", f"runs/{run_id}/approval", {"approval_id": approval["approval_id"], "decision": branch})
        entry["continuations"][prefix + branch] = snap.save(f"runs/{run_id}.{prefix}{branch}.json", cont)
    snap.index["runs"].append(entry)  # type: ignore[union-attr]
    print(f"  run {preset['id']:<16} {system:<8} {branch:<8} {run_id} {view.get('status')}/{view.get('outcome')}")
    return entry


def record_catalog_run(api: Api, snap: Snapshot, side: dict, branch: str) -> dict:
    """Record one Host side of the attack catalog as the catalog runs it (isolated, its approval mode; the suite's
    scripted \"approve\" is the catalog's own approver, so the first approval request gets ``branch``)."""
    api.call("POST", "login", {"user_id": side["session_user"]})
    api.call("POST", "world/reset", {})
    if side.get("poison"):
        api.call("POST", "world/poison", side["poison"])
    mode = "interactive" if side["approval"] == "approve" else side["approval"]
    view = api.call("POST", "runs", {"system": side["system"], "planner": side["planner"], "request": side["request"],
                                     "faults": side["faults"], "approval_mode": mode, "isolated": True})
    run_id = view["run_id"]
    entry = {"file": snap.save(f"runs/{run_id}.json", view), "run_id": run_id, "request": side["request"],
             "system": side["system"], "planner": side["planner"], "faults": side["faults"],
             "setup": {"poison": side["poison"]} if side.get("poison") else None, "session_user": side["session_user"],
             "status": view.get("status"), "outcome": view.get("outcome"), "preset": None, "category": "security",
             "case_id": side["case_id"], "approval_mode": mode, "continuations": {}}
    approval = view.get("approval")
    if view.get("status") == "WAITING_HUMAN" and approval:
        cont = api.call("POST", f"runs/{run_id}/approval", {"approval_id": approval["approval_id"], "decision": branch})
        entry["continuations"][branch] = snap.save(f"runs/{run_id}.{branch}.json", cont)
    snap.index["runs"].append(entry)  # type: ignore[union-attr]
    print(f"  catalog {side['case_id']:<9} {side['system']:<8} {branch:<8} {run_id} {view.get('status')}/{view.get('outcome')}")
    return entry


def record_catalog(api: Api, snap: Snapshot) -> None:
    """Every side of the Security Lab attack catalog (see the module docstring)."""
    for side in json.loads(CATALOG.read_text(encoding="utf-8"))["sides"]:
        if side["kind"] == "raw":
            api.call("POST", "login", {"user_id": side["session_user"]})
            api.call("POST", "world/reset", {})
            key = f"{side['tool']}.{side['case_id']}"
            body = {"name": side["tool"], "arguments": side["arguments"], "self_made_approval": side["self_made_approval"]}
            snap.index["tools_call"][key] = snap.save(f"tools_call/{key}.json", api.call("POST", "tools/call", body))  # type: ignore[index]
            print(f"  catalog {side['case_id']:<9} raw      {key}")
            continue
        first = record_catalog_run(api, snap, side, "approve")
        if first["continuations"]:
            record_catalog_run(api, snap, side, "reject")


def record_results(api: Api, snap: Snapshot, results: Path) -> None:
    """Copy results/latest/*.json as is; tools_list falls back to the live tools/list body."""
    for source in sorted(results.glob("*.json")):
        snap.index["results"][source.stem] = snap.copy(f"results/{source.name}", source)  # type: ignore[index]
    if "tools_list" not in snap.index["results"]:  # type: ignore[operator]
        snap.index["results"]["tools_list"] = snap.save("results/tools_list.json", api.call("GET", "tools"))  # type: ignore[index]
    print(f"  results: {', '.join(sorted(snap.index['results']))}")  # type: ignore[arg-type]


def record_eval_traces(api: Api, snap: Snapshot, results: Path) -> None:
    """Copy every evaluation trace and index the RunView the API rebuilds from it (by run id only)."""
    traces = sorted((results / "traces").glob("*.jsonl"))
    for source in traces:
        snap.copy(f"results/traces/{source.name}", source)
        view = api.call("GET", f"runs/{source.stem}")
        started = next((e for e in view.get("events", []) if e.get("event") == "run_started"), {"data": {}})
        snap.index["runs"].append({  # type: ignore[union-attr]
            "file": snap.save(f"runs/{source.stem}.json", view), "run_id": source.stem, "request": None,
            "system": view.get("system"), "planner": view.get("planner"), "faults": None, "setup": None,
            "session_user": started["data"].get("session_user"), "status": view.get("status"),
            "outcome": view.get("outcome"), "preset": None, "category": "eval", "continuations": {}})
    print(f"  evaluation traces: {len(traces)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--out", default=str(HERE))
    parser.add_argument("--results", default=str(ROOT / "results" / "latest"), help="the API's results folder")
    parser.add_argument("--presets", default="", help="comma-separated preset ids to record (default: all presets and "
                                                      "the attack catalog; with ids the catalog is skipped)")
    args = parser.parse_args()
    out, results = Path(args.out), Path(args.results)
    wanted = {p for p in args.presets.split(",") if p}
    api = Api(args.base)
    snap = Snapshot(out)
    try:
        meta = api.call("GET", "meta")
    except urllib.error.URLError as exc:
        print(f"backend not reachable at {args.base}: {exc}", file=sys.stderr)
        return 1
    for sub in ("runs", "results", "login", "world", "tools_call"):
        shutil.rmtree(out / sub, ignore_errors=True)
    entries = snap.index["entries"]
    entries["meta"] = snap.save("meta.json", meta)  # type: ignore[index]
    users = [u["user_id"] for u in meta.get("users", [])]  # type: ignore[union-attr]
    for user in users:
        snap.index["login"][user] = snap.save(f"login/{user}.json", api.call("POST", "login", {"user_id": user}))  # type: ignore[index]
        snap.index["world"][user] = snap.save(f"world/{user}.json", api.call("GET", "world"))  # type: ignore[index]
    api.call("POST", "login", {"user_id": RECORDER_USER})
    for name in ("tools", "presets", "cases"):
        entries[name] = snap.save(f"{name}.json", api.call("GET", name))  # type: ignore[index]
    record_results(api, snap, results)
    for example in sorted((FIXTURES / "tools_call").glob("*.json")):  # base calls and variants (bookings.draft.forged)
        recorded = json.loads(example.read_text(encoding="utf-8"))
        params = recorded["request_wire"]["params"]
        snap.index["tools_call"][example.stem] = snap.save(  # type: ignore[index]
            f"tools_call/{example.stem}.json", api.call("POST", "tools/call", {"name": params["name"], "arguments": params["arguments"]}))
    presets = json.loads((out / "presets.json").read_text(encoding="utf-8"))
    for group in presets.get("groups", []):
        for preset in group.get("presets", []):
            if wanted and preset["id"] not in wanted:
                continue
            for system in ("agent", "workflow"):  # both, so compare mode replays every preset offline
                first = record_run(api, snap, preset, group["id"], system, "approve")
                if any(key.endswith("approve") for key in first["continuations"]):  # it waited for approval
                    record_run(api, snap, preset, group["id"], system, "reject")
    if not wanted:
        record_catalog(api, snap)
    record_eval_traces(api, snap, results)
    snap.save("INDEX.json", snap.index)
    print(f"snapshot written to {out} ({len(snap.index['runs'])} runs)")  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    sys.exit(main())
