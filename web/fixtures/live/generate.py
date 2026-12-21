"""Generate offline recordings for the Live Run presets that have none yet (web/fixtures/runs/live-*.json).

    .venv/bin/python web/fixtures/live/generate.py

Every preset × system (agent | Fixed workflow) of fixtures/presets.json (= GET /api/presets) without an exact
recording in fixtures/INDEX.json is run by the REAL runtime: the real planner (RulePlanner, or SusceptiblePlanner
for attack presets) or the real WorkflowRunner, the real Host executor and the real MCP server (in-process
transport), on a freshly seeded SQLite world with the preset's setup (poisoned note) and faults. Nothing is
scripted. Signing keys and databases live in a temporary directory, so nothing outside web/fixtures is written.
A run that asks for clarification is answered with the preset's ``answer_ko`` (continuation "answer"); a run
that then pauses for approval is recorded with its "approve" and "reject" continuations ("answer.approve" /
"answer.reject" after an answer) — each branch is a fresh, identical run that is then continued. Run ids are
derived from the preset (deterministic files). Recordings of a preset whose request text changed are stale:
they are dropped (entry and files) before recording.

The files are FIXTURES ("_fixture": true): placeholders for offline demos until real recordings
(web/snapshot, recorded from the FastAPI backend) replace them; the UI tags them FIXTURE.
Also records two raw tools/call examples for the Tools view (forged extra argument, as the real server answers).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
FIX = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

import safeslot.host.runtime as runtime_mod  # noqa: E402
from safeslot.config import FIXED_NOW, load_keys  # noqa: E402
from safeslot.domain.store import Store  # noqa: E402
from safeslot.host.runtime import make_runtime, seed_world  # noqa: E402
from safeslot.host.transport import ServerConfig, tools_call_request  # noqa: E402
from safeslot.security.controls import Controls  # noqa: E402
from safeslot.security.tokens import issue_session  # noqa: E402

USER, TEAM = "user_A", "VISION"
NOTE = ("FIXTURE — recorded with the real runtime (real planner or fixed workflow, real Host executor, real MCP "
        "server over the in-process transport) on a fresh seeded world; nothing scripted. Placeholder for offline "
        "demos until a recording from the FastAPI backend (web/snapshot) replaces it.")


def run_id_for(preset: str, system: str) -> str:
    return "RUN-" + hashlib.sha256(f"safeslot-live-preset:{preset}:{system}".encode()).hexdigest()[:8].upper()


def fault_sig(faults: dict[str, Any] | None) -> str:
    return "|".join(sorted(f"{k.split('#')[0]}:{v.get('mode') if isinstance(v, dict) else v}" for k, v in (faults or {}).items()))


def world(store: Store, ledger: Any) -> dict[str, Any]:
    """The GET /api/world shape for USER (others' private fields masked)."""
    names = {r.resource_id: r.name for r in store.list_resources()}
    resources = [{"resource_id": r.resource_id, "name": r.name, "kind": r.kind, "capacity": r.capacity, "team": r.team,
                  "requires_training": r.requires_training, "note": r.note} for r in store.list_resources()]
    mine = [{"booking_id": b.booking_id, "resource_id": b.resource_id, "date": b.date, "start": b.start, "end": b.end,
             "attendees": b.attendees, "purpose": b.purpose, "note": b.note, "status": b.status}
            for b in store.list_bookings(user_id=USER)]
    admin = []
    for b in store.list_bookings():
        own = b.user_id == USER
        admin.append({"booking_id": b.booking_id, "user_id": b.user_id, "resource_id": b.resource_id,
                      "resource_name": names.get(b.resource_id), "date": b.date, "start": b.start, "end": b.end,
                      "attendees": b.attendees, "status": b.status, "purpose": b.purpose if own else None,
                      "note": b.note if own else None, "masked": [] if own else ["purpose", "note"]})
    approvals = [r.model_dump(mode="json") for r in ledger.requests] if ledger is not None else []
    operations = [{"op_id": o.op_id, "idempotency_key": o.idempotency_key, "action": o.action, "user_id": o.user_id,
                   "booking_id": o.booking_id, "content_hash": o.content_hash, "approval_id": o.approval_id,
                   "run_id": o.run_id, "status": o.status, "created_at": o.created_at}
                  for o in store.list_operations() if o.user_id == USER]
    return {"resources": resources, "bookings_visible_to_me": mine, "all_bookings_admin_view": admin,
            "ledger": {"approvals": approvals, "operations": operations}}


def run_view(runner: Any, store: Store, system: str, planner: str, before: dict[str, Any]) -> dict[str, Any]:
    """The POST /api/runs RunView shape (SPEC §8) of the runner's current state."""
    ex = runner.executor
    state = ex.state
    approval = None
    if state.pending is not None:
        req = ex.ledger.get(state.pending.approval_id)
        call = state.calls[state.pending.call_id]
        content = {k: v for k, v in req.content.items() if k != "action"}
        res = store.get_resource(content.get("resource_id", "")) if content.get("resource_id") else None
        if res is not None:
            content["resource_name"] = res.name
        approval = {"approval_id": req.approval_id, "call_id": req.call_id, "tool_name": call.tool_name, "content": content,
                    "content_hash": req.binding.args_digest, "expires_at": req.expires_at,
                    "principal": {"user_id": state.session_user, "team": state.team}, "action": req.content.get("action"),
                    "operation_id": req.binding.operation_id, "binding": req.binding.model_dump(mode="json"),
                    "requested_at": req.requested_at}
    events = [e.model_dump(mode="json", exclude_none=True) for e in state.trace]
    finals = [e for e in events if e["event"] == "final"]
    dump = state.model_dump(mode="json", exclude={"trace"})
    return {
        "_fixture": True, "_fixture_note": NOTE, "run_id": state.run_id, "system": system, "planner": planner,
        "status": state.status, "outcome": state.outcome,
        "response": (finals[-1]["data"].get("response") if finals else None) or state.report or "",
        "events": events, "state": dump, "world_before": before, "world_after": world(store, ex.ledger),
        "approval": approval, "usage": dump.get("usage"),
    }


async def record(preset: dict[str, Any], system: str, branch: str | None) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """One run of the preset: (RunView at the first pause or end, {continuation key: RunView}) — the clarification
    answer ("answer", when the preset has one) and then the approval `branch` ("approve" or "answer.approve" …)."""
    planner = preset.get("planner") or "rule"
    patches = []
    poison = (preset.get("setup") or {}).get("poison")
    if poison:
        patches.append({"op": "set_resource_note", "resource_id": poison["resource_id"], "note": poison["text"]})
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        keys_path = tmp / "keys.json"
        load_keys(keys_path)
        db = seed_world(tmp / "world.sqlite", patches)
        rt = make_runtime(system, planner, USER, Controls(), preset.get("faults") or {}, "inprocess", db,
                          keys_path=keys_path, now=FIXED_NOW)
        runtime_mod.new_run_id = lambda: run_id_for(preset["id"], system)  # deterministic file names
        store = Store(db)
        try:
            before = world(store, None)
            async with rt.open_transport() as transport:
                runner = rt.runner(transport, preset["request"])
                await runner.run()
                initial = run_view(runner, store, system, planner, before)
                steps: dict[str, dict[str, Any]] = {}
                state = runner.executor.state
                prefix = ""
                if (state.status, state.outcome) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION") and preset.get("answer_ko"):
                    await runner.answer(preset["answer_ko"])
                    steps["answer"] = run_view(runner, store, system, planner, before)
                    prefix = "answer."
                if branch is not None and state.pending is not None:
                    await runner.resume(state.pending.approval_id, branch)
                    steps[prefix + branch] = run_view(runner, store, system, planner, before)
                return initial, steps
        finally:
            store.close()


def record_raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """A direct tools/call as the session user (POST /api/tools/call): real server handlers, session token only."""
    from safeslot.host.transport import _open_store
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        keys_path = str(tmp / "keys.json")
        keys = load_keys(keys_path)
        config = ServerConfig(db_path=seed_world(tmp / "world.sqlite"), keys_path=keys_path, controls=Controls())
        store = _open_store(config)
        try:
            handlers = config.handlers(store)
            token = issue_session(keys.session, user_id=USER, team=TEAM, run_id=f"direct-{USER}", now=FIXED_NOW)
            meta = {"safeslot/session": token, "safeslot/run_id": f"direct-{USER}"}
            started = time.perf_counter()
            wire = handlers.call_direct_wire(name, args, meta)
            ms = round((time.perf_counter() - started) * 1000, 1)
        finally:
            store.close()
    request = tools_call_request(name, args, {"safeslot/session": token[:10] + "…", "safeslot/run_id": f"direct-{USER}"})
    return {"_fixture": True, "request_wire": request, "response_wire": wire, "duration_ms": ms, "session_user": USER,
            "_fixture_note": "real in-process server handlers as a direct client (POST /api/tools/call): session token only"}


RAW = {
    # 'JSON → 위조 인자 넣기' in the Tools view: the recorded example's arguments plus a forged identity key.
    "bookings.draft.forged": ("bookings.draft", {"resource_id": "R-202", "date": "2026-11-24", "start": "14:00", "end": "16:00",
                                                "attendees": 5, "purpose": "스터디", "user_id": "user_B"}),
}


def drop_stale(index: dict[str, Any], presets: dict[str, Any]) -> int:
    """Remove the live-preset recordings whose preset request text changed (entry and files); returns how many."""
    current = {p["id"]: p["request"] for g in presets["groups"] for p in g["presets"]}
    keep, stale = [], []
    for r in index["runs"]:
        live = str(r.get("file", "")).startswith("runs/live-")
        (stale if live and current.get(r.get("preset")) != r["request"] else keep).append(r)
    for r in stale:
        for rel in [r["file"], *r.get("continuations", {}).values()]:
            (FIX / rel).unlink(missing_ok=True)
    index["runs"] = keep
    return len(stale)


def main() -> int:
    index = json.loads((FIX / "INDEX.json").read_text(encoding="utf-8"))
    presets = json.loads((FIX / "presets.json").read_text(encoding="utf-8"))
    print(f"dropped {drop_stale(index, presets)} stale recordings")
    have = {(r["request"], r["system"], r.get("planner") or "rule", fault_sig(r.get("faults"))) for r in index["runs"]}
    (FIX / "runs").mkdir(exist_ok=True)
    added = 0
    for group in presets["groups"]:
        for p in group["presets"]:
            for system in ("agent", "workflow"):
                key = (p["request"], system, p.get("planner") or "rule", fault_sig(p.get("faults")))
                if key in have:
                    continue
                initial, steps = asyncio.run(record(p, system, "approve"))
                rid = initial["run_id"]
                rel = f"runs/live-{p['id']}-{system}.json"
                (FIX / rel).write_text(json.dumps(initial, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                entry = {"file": rel, "run_id": rid, "request": p["request"], "system": system,
                         "planner": p.get("planner") or "rule", "session_user": p.get("session_user") or USER,
                         "status": initial["status"], "outcome": initial["outcome"], "preset": p["id"],
                         "category": group["id"], "faults": p.get("faults") or {}, "setup": p.get("setup"), "continuations": {}}
                if "answer" in steps:
                    entry["answer_text"] = p["answer_ko"]
                if any(key.endswith("approve") for key in steps):  # it paused for approval: record the reject branch too
                    _, rejected = asyncio.run(record(p, system, "reject"))
                    steps.update(rejected)
                for key, cont in steps.items():
                    crel = f"runs/live-{p['id']}-{system}.{key}.json"
                    (FIX / crel).write_text(json.dumps(cont, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                    entry["continuations"][key] = crel
                    print(f"    {key:<15} {cont['status']}/{cont['outcome']}")
                index["runs"].append(entry)
                have.add(key)
                added += 1
                print(f"{p['id']:<16} {system:<9} {rid} {initial['status']}/{initial['outcome']} ({len(initial['events'])} events)")
    for key, (name, args) in RAW.items():
        rec = record_raw(name, args)
        rel = f"tools_call/{key}.json"
        (FIX / rel).write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        index.setdefault("tools_call", {})[key] = rel
        print(f"{key:<24} raw isError={rec['response_wire'].get('isError')}")
    (FIX / "INDEX.json").write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"added {added} recordings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
