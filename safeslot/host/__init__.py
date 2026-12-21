"""Host: the common execution layer (W4 "공통 실행 계층") shared by the agent and the fixed workflow.

Model proposes -> **Host decides** -> Server verifies -> DB records.

* ``contracts``  AgentDecision v2.1, tool input/output contracts, the observation contract, pinned world
* ``registry``   the pinned Tool Registry and its comparison with ``tools/list`` (C11)
* ``validator``  the five validation layers in lecture order (C1, C6, C8, C9, invariants 5 and 6)
* ``approvals``  the trusted approval service: content-bound, single-use, expiring tokens (C3)
* ``transport``  stdio / in-process / direct transports with identical behaviour
* ``executor``   IDs, attempts, bounded retry, reconciliation (C10), budgets, trusted ``_meta``, C7
* ``state``      RuntimeState (W3 field names) and its ledgers
* ``trace``      typed events, redaction, JSONL, counters rebuilt from events
* ``planners``   who proposes: the deterministic rule planner, the labelled worst-case (susceptible)
                 planner, the optional LLM adapter, and the request parser
* ``agent``      the bounded agent loop (propose -> validate -> approve/execute -> observe -> re-plan)
* ``workflow``   the fixed baseline B0 on the same executor
* ``runs``       run results (usage, latency, proposal statistics) and the shared runner skeleton
* ``runtime``    ``make_runtime`` / ``run_request``: one place that wires a run for tests, eval and API
"""
