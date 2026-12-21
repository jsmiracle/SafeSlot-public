"""Planners: turn a PlannerView into AgentDecision proposals.

* ``base``         the Planner interface, the PlannerView (world text wrapped as untrusted data), proposals
* ``context``      read helpers over a view (calls, results, own bookings, budget, request slots)
* ``rule``         the deterministic default planner (SPEC 4.6)
* ``susceptible``  the labelled worst-case model simulation (obeys injections, forges identity, abuses approvals)
* ``llm``          the optional LLM adapter (anthropic SDK or an OpenAI-compatible endpoint)
* ``parse``        the deterministic request slot parser; ``retrieval`` and ``korean`` help with rule
                   evidence and Korean responses
"""
