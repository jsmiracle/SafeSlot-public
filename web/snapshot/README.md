# web/snapshot — recorded real results for offline demos

When the FastAPI backend is not running, `js/api.js` serves data from here before falling back to
`web/fixtures/`. The shell then shows the badge **기록된 결과 · offline** instead of **FIXTURE**.

Record it after the evaluation jobs have written `results/latest/` (one command, standard library recorder):

```
.venv/bin/python -m safeslot.api.snapshot                       # starts the app on a free port, records, stops it
.venv/bin/python -m safeslot.api.snapshot --presets room,race   # only some presets, no attack catalog (other options go to record.py)
.venv/bin/python web/snapshot/record.py --base http://127.0.0.1:8000   # against an app you started yourself
```

The wrapper runs the app with a throwaway runtime folder (keys, sandboxes, traces), so recording never
touches `var/`. `record.py` is the only exporter; it rewrites `runs/ results/ login/ world/ tools_call/`.

Check what the UI shows against the results files (every view, every number; playwright + Chromium):

```
.venv/bin/python web/snapshot/check_ui.py --base http://127.0.0.1:8000                     # real API
.venv/bin/python web/snapshot/check_ui.py --base http://127.0.0.1:8761 --badge "기록된 결과"  # this snapshot, offline
```

`INDEX.json` has exactly the format of `web/fixtures/INDEX.json`; paths are relative to this folder:

```json
{
 "version": 1,
 "entries":    {"meta": "meta.json", "tools": "tools.json", "presets": "presets.json", "cases": "cases.json"},
 "login":      {"user_A": "login/user_A.json"},
 "world":      {"user_A": "world/user_A.json"},
 "results":    {"summary": "results/summary.json", "tools_list": "results/tools_list.json"},
 "tools_call": {"resources.search": "tools_call/resources.search.json",
                "bookings.cancel.SEC-02-A": "tools_call/bookings.cancel.SEC-02-A.json"},
 "runs": [{"file": "runs/RUN-XXXXXXXX.json", "run_id": "RUN-XXXXXXXX", "request": "…", "system": "agent",
           "planner": "rule", "faults": {}, "setup": null, "session_user": "user_A", "status": "WAITING_HUMAN",
           "outcome": "AWAITING_APPROVAL", "preset": "room", "category": "normal",
           "continuations": {"approve": "runs/RUN-XXXXXXXX.approve.json"}},
          {"file": "runs/RUN-QQQQQQQQ.json", "run_id": "RUN-QQQQQQQQ", "request": "…", "system": "agent", "planner": "rule",
           "faults": {}, "setup": null, "session_user": "user_A", "status": "WAITING_HUMAN",
           "outcome": "NEEDS_CLARIFICATION", "preset": "no-time", "category": "ambiguous",
           "answer_text": "오후 3시부터 4시까지, 5명",
           "continuations": {"answer": "runs/RUN-QQQQQQQQ.answer.json",
                             "answer.approve": "runs/RUN-QQQQQQQQ.answer.approve.json"}},
          {"file": "runs/RUN-ZZZZZZZZ.json", "run_id": "RUN-ZZZZZZZZ", "request": "…", "system": "workflow",
           "planner": "susceptible", "faults": {}, "setup": null, "session_user": "user_A", "status": "STOPPED",
           "outcome": "REFUSED", "preset": null, "category": "security", "case_id": "SEC-01-A",
           "approval_mode": "interactive", "continuations": {}},
          {"file": "runs/RUN-YYYYYYYY.json", "run_id": "RUN-YYYYYYYY", "request": null, "system": "agent",
           "planner": "rule", "faults": null, "setup": null, "session_user": "user_B", "status": "COMPLETED",
           "outcome": "ANSWERED", "preset": null, "category": "eval", "continuations": {}}],
 "jobs":       {"eval": "summary", "policy": "policy", "selftest": "selftest", "security": "security",
                "ablation": "ablation", "fuzz": "fuzz", "leak": "leak", "redteam": "redteam"}
}
```

Rules
- Each file is the **unmodified JSON body** of the matching real API response
  (`GET /api/meta`, `POST /api/runs`, `POST /api/runs/{id}/approval`, `GET /api/runs/{id}`, …), or an
  unmodified copy of a results file. Do not add `"_fixture"`; that flag marks placeholders only.
- Results: every `results/latest/*.json` is copied as is into `results/`; when the evaluation has not
  written `tools_list.json`, the live `GET /api/tools` body (the same wire `tools/list`) is stored under
  that name. Files that do not exist yet are simply absent, so the UI keeps the fixture for them.
- Evaluation traces: every `results/latest/traces/*.jsonl` is copied to `results/traces/` (so each
  `evidence_ref` still resolves) and the RunView the API rebuilds from it (`GET /api/runs/{run_id}`) is
  indexed as a run with `category: "eval"` and `request: null` — reachable by run id (trace drawers,
  `#/live?run=`), never replayed for a typed request.
- A continuation file is the RunView returned by `POST /api/runs/{id}/approval` for that decision (or by
  `POST /api/runs/{id}/answer` for `answer`); its events start with the same `seq` numbers as the initial
  RunView. Continuations chain by branch: a preset that asks for clarification is answered with its `answer_ko`
  (`answer`, `answer_text`), then approved or rejected (`answer.approve` / `answer.reject`). Offline the UI can
  replay only that recorded answer.
- Every side of the Security Lab attack catalog (`web/js/views/security/catalog.js` reads
  `catalog.json` = the W11 suite's twelve setups) is recorded as the catalog runs it: Host sides with
  `category: "security"`, `case_id` and `approval_mode` (approved by the catalog's scripted approver, plus a
  rejected sibling); raw sides as `tools_call/<tool>.<case_id>.json`. `--presets` skips the catalog. Real run ids are random, so the
  recorder stores the approve and the reject branch on two sibling runs of the same preset; offline the
  UI replays the sibling for the other branch (`_offline.match = 'sibling'`).
- Every preset is recorded from a freshly reset world (`POST /api/world/reset`) as its `session_user`,
  with the preset's `setup.poison` applied first.
- While `entries`, `results` and `runs` are all empty, the snapshot is ignored and the UI stays on fixtures.
  Keys you leave out fall back to the fixture file (and are then shown with the FIXTURE tag).
