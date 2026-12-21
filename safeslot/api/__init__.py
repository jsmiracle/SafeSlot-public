"""HTTP API (SPEC §8): FastAPI app serving the web UI at ``/`` and the API at ``/api/*``.

* :mod:`safeslot.api.app` -- the app factory and every endpoint (``uvicorn safeslot.api.app:app``).
* :mod:`safeslot.api.bodies` -- strict JSON request bodies (malformed input is a 422, never a 500).
* :mod:`safeslot.api.edge` -- the HTTP edge: 64 KiB body limit (413) and the security headers (CSP hash at start).
* :mod:`safeslot.api.sessions` -- demo login, signed ``ss_session`` cookie, sandbox worlds and their sweep, world view.
* :mod:`safeslot.api.runs` -- interactive runs on the evaluated path (stdio MCP server per run), admission limits,
  restart closing, resume and reconcile.
* :mod:`safeslot.api.records` -- run records (``<var>/runs``) and the access audit (``<var>/audit.jsonl``).
* :mod:`safeslot.api.redact` -- evaluation traces as another student may see them (no one else's private values).
* :mod:`safeslot.api.ready` -- ``GET /api/ready`` (readiness) and the cached ``tools/list``.
* :mod:`safeslot.api.jobs` -- evaluation jobs (:mod:`safeslot.api.evaljob`: ``python -m safeslot.eval <kind>`` with
  its runtime folder under the API's) writing ``<var>/jobs/<job_id>``, never ``results/latest``; results files.
* :mod:`safeslot.api.presets` -- demo request presets.
* :mod:`safeslot.api.snapshot` -- ``python -m safeslot.api.snapshot`` records the API into web/snapshot/.
"""
