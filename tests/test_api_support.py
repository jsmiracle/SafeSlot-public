"""Shared helpers for the HTTP API tests (no tests here): an app over a throwaway var/results folder,
browser sessions that each keep their own cookie, polling, and the child-process census used to prove
that no MCP server or job process is left behind."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from safeslot.api.app import Settings, create_app
from safeslot.api.sessions import COOKIE_NAME

BOOK = "내일 오전 10시부터 12시까지 회의실 202 예약해줘, 6명, 목적: 캡스톤 회의"  # = preset "room"
NO_TIME = "다음 주 화요일에 세미나실 예약해줘"  # = preset "no-time"


@contextmanager
def api_client(tmp_path: Path, *, now: Callable[[], datetime] | None = None, **overrides: Any) -> Iterator[TestClient]:
    """A TestClient (lifespan running) for an app whose var/ and results/ live under ``tmp_path`` (unless the
    overrides name another ``results_dir``, which the app only reads), on the fixed clock unless the overrides say
    ``clock="live"`` (``now`` then stands in for the wall clock)."""
    settings = Settings(**{"var_dir": tmp_path / "var", "results_dir": tmp_path / "results" / "latest",
                           "clock": "fixed", **overrides})
    with TestClient(create_app(settings, now=now)) as client:
        yield client


class Browser:
    """One browser session against a shared TestClient: it sends only its own ``ss_session`` cookie."""

    def __init__(self, client: TestClient, user_id: str | None = None) -> None:
        self.client = client
        self.cookie: str | None = None
        if user_id is not None:
            self.login(user_id)

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.client.cookies.clear()
        cookie = {"cookie": f"{COOKIE_NAME}={self.cookie}"} if self.cookie else {}
        headers = {**(kwargs.pop("headers", None) or {}), **cookie}  # the caller's headers, and only our cookie
        response = self.client.request(method, url, headers=headers, **kwargs)
        self.cookie = response.cookies.get(COOKIE_NAME) or self.cookie
        self.client.cookies.clear()
        return response

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def login(self, user_id: str) -> dict[str, Any]:
        response = self.post("/api/login", json={"user_id": user_id})
        assert response.status_code == 200, response.text
        return response.json()

    def run(self, request: str, **body: Any) -> dict[str, Any]:
        response = self.post("/api/runs", json={"system": "agent", "planner": "rule", "request": request,
                                                "approval_mode": "interactive", **body})
        assert response.status_code == 200, response.text
        return response.json()

    def decide(self, view: dict[str, Any], decision: str) -> httpx.Response:
        return self.post(f"/api/runs/{view['run_id']}/approval",
                         json={"approval_id": view["approval"]["approval_id"], "decision": decision})


def wait_for(predicate: Callable[[], bool], timeout: float = 10.0, interval: float = 0.05) -> bool:
    """Poll ``predicate`` until it holds or ``timeout`` passes."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def child_processes(marker: str = "safeslot") -> list[str]:
    """``ps`` rows of this process's children whose command mentions ``marker``, plus any zombie child."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,stat=,command="], capture_output=True, text=True,
                         check=True).stdout
    me = str(os.getpid())
    rows = [line.split(None, 3) for line in out.splitlines()]
    return [" ".join(row) for row in rows
            if len(row) == 4 and row[1] == me and (marker in row[3] or row[2].startswith("Z"))]


def no_children(marker: str = "safeslot", timeout: float = 10.0) -> bool:
    """True once no child process of ours mentions ``marker`` and none is a zombie."""
    return wait_for(lambda: not child_processes(marker), timeout=timeout, interval=0.1)
