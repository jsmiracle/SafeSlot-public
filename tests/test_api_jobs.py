"""HTTP API jobs: the SPEC §10 CLI contract as a subprocess (flags, progress lines, exit code, log tail,
result name), each job writing its own folder ``<var>/jobs/<job_id>`` and never the official results (T1/ENG-01/
AI-01), one running job per kind, validation, shutdown clean-up, and the real ``selftest`` job end to end. A
stand-in CLI that follows the contract makes the mechanics deterministic."""

from __future__ import annotations

import importlib.util
import json
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_api_support import Browser, api_client, child_processes, no_children, wait_for

FAKE_CLI = textwrap.dedent('''
    """Stand-in for `python -m safeslot.eval` that follows the SPEC section 10 CLI contract."""
    import argparse, json, sys, time
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("kind")
    for flag in ("--out", "--progress", "--split"):
        parser.add_argument(flag)
    for flag in ("--seed", "--n", "--workers"):
        parser.add_argument(flag, type=int)
    args = parser.parse_args()
    print("argv " + json.dumps(sys.argv[1:]), flush=True)
    out, progress = Path(args.out), Path(args.progress)

    def emit(record):
        with progress.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\\n")

    if args.kind == "leak":
        emit({"t": "x", "kind": "leak", "done": 1, "total": 3, "msg_ko": "검사 중"})
        print("boom", flush=True)
        sys.exit(3)
    for done in (1, 2):
        emit({"t": "x", "kind": args.kind, "done": done, "total": 2, "msg_ko": f"단계 {done}/2"})
    if args.kind in ("fuzz", "redteam"):
        while not (out / "release").exists():
            time.sleep(0.05)
    out.mkdir(parents=True, exist_ok=True)
    name = {"eval": "summary"}.get(args.kind, args.kind)
    (out / f"{name}.json").write_text(json.dumps({"meta": {}, "kind": args.kind}), encoding="utf-8")
    emit({"kind": args.kind, "done": 2, "total": 2, "status": "ok", "result": f"{name}.json"})
''')


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    script = tmp_path / "fake_eval_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    with api_client(tmp_path, eval_command=(sys.executable, str(script))) as client:
        yield client, tmp_path / "results" / "latest"
    assert no_children("fake_eval_cli"), child_processes("fake_eval_cli")


def _finished(browser: Browser, job_id: str, timeout: float = 30.0) -> dict[str, Any]:
    assert wait_for(lambda: browser.get(f"/api/jobs/{job_id}").json()["status"] != "running", timeout=timeout)
    return browser.get(f"/api/jobs/{job_id}").json()


def test_job_runs_to_done_and_its_result_is_served(fake: tuple[TestClient, Path]) -> None:
    client, results = fake
    browser = Browser(client, "user_A")
    started = browser.post("/api/jobs/selftest", json={}).json()
    assert started["job_id"].startswith("JOB-") and started["result_name"] == "selftest"
    assert started["out"] == f"jobs/{started['job_id']}"
    job = _finished(browser, started["job_id"])
    assert (job["status"], job["returncode"], job["result_name"], job["out"]) == ("done", 0, "selftest",
                                                                                  started["out"])
    assert job["progress"] == {"done": 2, "total": 2}
    jobs = results.parents[1] / "var" / "jobs"
    argv = json.loads(job["log_tail"][0].removeprefix("argv "))
    assert argv == ["selftest", "--out", str(jobs / job["job_id"]), "--progress", str(jobs / f"{job['job_id']}.jsonl")]
    # the job's own output is served with ?job=; the official results were never written
    assert browser.get(f"/api/results/selftest?job={job['job_id']}").json() == {"meta": {}, "kind": "selftest"}
    assert browser.get("/api/results/selftest").json()["detail"]["code"] == "NOT_GENERATED"
    assert not results.exists()
    # the command shown names no host path
    assert job["command"] == (f"python fake_eval_cli.py selftest --out jobs/{job['job_id']} "
                              f"--progress jobs/{job['job_id']}.jsonl")


def test_a_jobs_results_are_served_by_job_id_and_allow_listed_name_only(fake: tuple[TestClient, Path]) -> None:
    client, _ = fake
    browser = Browser(client, "user_A")
    job_id = browser.post("/api/jobs/policy", json={}).json()["job_id"]
    assert _finished(browser, job_id)["status"] == "done"
    assert browser.get(f"/api/results/policy?job={job_id}").json()["kind"] == "policy"
    for job, name, code in ((job_id, "summary", "NOT_FOUND"), (job_id, "secret", "UNKNOWN_RESULT"),
                            ("JOB-0000000G", "policy", "NOT_FOUND"), ("../" + job_id, "policy", "NOT_FOUND"),
                            (job_id.lower(), "policy", "NOT_FOUND")):
        response = browser.get(f"/api/results/{name}", params={"job": job})
        assert response.status_code == 404 and response.json()["detail"]["code"] == code, (job, name)


def test_body_options_map_to_the_cli_flags(fake: tuple[TestClient, Path]) -> None:
    client, _ = fake
    browser = Browser(client, "user_A")
    job_id = browser.post("/api/jobs/eval", json={"n": 5, "seed": 7, "split": "dev", "workers": 2}).json()["job_id"]
    job = _finished(browser, job_id)
    argv = json.loads(job["log_tail"][0].removeprefix("argv "))
    assert argv[argv.index("--split"):] == ["--split", "dev", "--seed", "7", "--n", "5", "--workers", "2"]
    assert job["result_name"] == "summary" and "--workers 2" in job["command"]


def test_one_running_job_per_kind(fake: tuple[TestClient, Path]) -> None:
    client, results = fake
    browser = Browser(client, "user_A")
    first = browser.post("/api/jobs/fuzz", json={"n": 50, "seed": 1}).json()["job_id"]
    assert wait_for(lambda: browser.get(f"/api/jobs/{first}").json()["progress"].get("done") == 2)
    running = browser.get(f"/api/jobs/{first}").json()
    assert running["status"] == "running" and running["progress"]["msg_ko"] == "단계 2/2"
    second = browser.post("/api/jobs/fuzz", json={})
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "JOB_RUNNING" and second.json()["detail"]["job_id"] == first
    other = browser.post("/api/jobs/policy", json={}).json()["job_id"]
    assert _finished(browser, other)["status"] == "done"
    (results.parents[1] / "var" / "jobs" / first / "release").touch()  # the fuzz job's own output folder
    assert _finished(browser, first)["status"] == "done"
    assert browser.post("/api/jobs/fuzz", json={}).status_code == 200  # free again (it waits for release)


def test_at_most_two_jobs_run_at_once_in_the_whole_app(fake: tuple[TestClient, Path]) -> None:
    client, results = fake
    browser = Browser(client, "user_A")
    jobs = results.parents[1] / "var" / "jobs"
    first = browser.post("/api/jobs/fuzz", json={"n": 5}).json()["job_id"]
    second = browser.post("/api/jobs/redteam", json={"n": 5}).json()["job_id"]
    assert wait_for(lambda: all(browser.get(f"/api/jobs/{job}").json()["progress"].get("done") == 2
                                for job in (first, second)))
    third = Browser(client, "user_B").post("/api/jobs/policy", json={})
    assert third.status_code == 429
    assert third.json()["detail"]["code"] == "SERVER_BUSY" and sorted(third.json()["detail"]["running"]) == sorted(
        [first, second])
    for job in (first, second):
        (jobs / job / "release").touch()
        assert _finished(browser, job)["status"] == "done"
    assert _finished(browser, browser.post("/api/jobs/policy", json={}).json()["job_id"])["status"] == "done"


def test_a_failing_job_reports_error(fake: tuple[TestClient, Path]) -> None:
    client, _ = fake
    browser = Browser(client, "user_A")
    job = _finished(browser, browser.post("/api/jobs/leak").json()["job_id"])
    assert (job["status"], job["returncode"], job["progress"]["done"]) == ("error", 3, 1)
    assert job["log_tail"][-1] == "boom"
    assert browser.get("/api/results/leak").json()["detail"]["code"] == "NOT_GENERATED"
    assert browser.get(f"/api/results/leak?job={job['job_id']}").json()["detail"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize(("url", "body", "status", "code"), [
    ("/api/jobs/everything", {}, 404, "UNKNOWN_JOB_KIND"),
    ("/api/jobs/fuzz", {"n": 0}, 422, "INVALID_ARGUMENT"),
    ("/api/jobs/fuzz", {"n": "5"}, 422, "INVALID_ARGUMENT"),
    ("/api/jobs/fuzz", {"n": 2001}, 422, "INVALID_ARGUMENT"),  # JobBody caps the size of a web job
    ("/api/jobs/eval", {"workers": 9}, 422, "INVALID_ARGUMENT"),
    ("/api/jobs/eval", {"split": "secret"}, 422, "INVALID_ARGUMENT"),
    ("/api/jobs/eval", {"out": "/tmp"}, 422, "INVALID_ARGUMENT"),
])
def test_job_requests_are_validated(fake: tuple[TestClient, Path], url: str, body: dict[str, Any], status: int,
                                    code: str) -> None:
    client, _ = fake
    response = Browser(client, "user_A").post(url, json=body)
    assert response.status_code == status and response.json()["detail"]["code"] == code


def test_unknown_job_ids_are_404(fake: tuple[TestClient, Path]) -> None:
    client, _ = fake
    assert Browser(client, "user_A").get("/api/jobs/JOB-12345678").status_code == 404


def test_shutdown_stops_running_jobs(tmp_path: Path) -> None:
    script = tmp_path / "fake_eval_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    with api_client(tmp_path, eval_command=(sys.executable, str(script))) as client:
        browser = Browser(client, "user_A")
        job_id = browser.post("/api/jobs/fuzz", json={}).json()["job_id"]
        assert wait_for(lambda: browser.get(f"/api/jobs/{job_id}").json()["progress"].get("done") == 2)
        assert child_processes("fake_eval_cli")
    assert no_children("fake_eval_cli"), child_processes("fake_eval_cli")


@pytest.mark.skipif(importlib.util.find_spec("safeslot.eval.__main__") is None,
                    reason="the evaluation CLI (safeslot/eval/__main__.py) is not built yet")
def test_real_selftest_job_end_to_end(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        browser = Browser(client, "user_A")
        job_id = browser.post("/api/jobs/selftest", json={}).json()["job_id"]
        job = _finished(browser, job_id, timeout=300.0)
        assert job["status"] == "done", job["log_tail"]
        assert job["progress"]["done"] == job["progress"]["total"]
        selftest = browser.get(f"/api/results/{job['result_name']}?job={job_id}").json()
        assert selftest["meta"]["system_version"].startswith("ss-")
        assert selftest["rows"] and selftest["ok"]["n"] == len(selftest["rows"])
        assert (tmp_path / "var" / "jobs" / job_id / "selftest.json").is_file()
        assert not (tmp_path / "results").exists()  # the official results are never written
        assert not (tmp_path / "var" / "sandboxes" / f"job-{job_id}").exists()  # its temporary folder is gone
    assert no_children()
