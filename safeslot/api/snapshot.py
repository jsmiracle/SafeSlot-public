"""``python -m safeslot.api.snapshot`` -- record the real API into ``web/snapshot/`` for offline demos.

A thin wrapper around the one exporter, ``web/snapshot/record.py``: it starts the app with uvicorn on a
free local port (runtime state in a throwaway folder, results read from ``results/latest``), runs the
recorder against it, and stops the app (its lifespan stops every MCP server it started). Options it does
not know -- e.g. ``--presets room,lost-write`` -- are passed on to the recorder.

The app it starts always runs on the fixed clock (``SAFESLOT_CLOCK=fixed``, whatever the caller's
environment says): the recorded runs and worlds are those of ``FIXED_NOW``, as the evaluation's are, and the
same on every day the snapshot is recorded.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path

from safeslot.api.app import ENV_CLOCK, ENV_RESULTS_DIR, ENV_VAR_DIR
from safeslot.config import RESULTS, ROOT, WEB

__all__ = ["RECORDER", "free_port", "main"]

RECORDER = WEB / "snapshot" / "record.py"
_START_TIMEOUT_S = 60.0
_STOP_TIMEOUT_S = 30.0


def free_port() -> int:
    """A TCP port on 127.0.0.1 that nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_until_up(base: str, server: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + _START_TIMEOUT_S
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"the app exited with code {server.returncode} before it answered")
        try:
            with urllib.request.urlopen(f"{base}/api/meta", timeout=2):
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"the app did not answer at {base} within {_START_TIMEOUT_S:.0f} s")


def _stop(server: subprocess.Popen[bytes]) -> None:
    server.terminate()  # uvicorn shuts down gracefully on SIGTERM: the lifespan stops runs and jobs
    try:
        server.wait(timeout=_STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def main(argv: Sequence[str] | None = None) -> int:
    """Start the app, record the snapshot, stop the app; returns the recorder's exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(WEB / "snapshot"), help="snapshot folder (default web/snapshot)")
    parser.add_argument("--results", default=str(RESULTS / "latest"), help="results folder the app serves")
    args, passthrough = parser.parse_known_args(argv)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="safeslot-snapshot-") as var:
        env = {**os.environ, ENV_VAR_DIR: var, ENV_RESULTS_DIR: str(Path(args.results).resolve()), ENV_CLOCK: "fixed"}
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "safeslot.api.app:app", "--host", "127.0.0.1",
                                   "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
        try:
            _wait_until_up(base, server)
            return subprocess.run([sys.executable, str(RECORDER), "--base", base, "--out", args.out,
                                   "--results", str(Path(args.results).resolve()), *passthrough], cwd=ROOT).returncode
        finally:
            _stop(server)


if __name__ == "__main__":
    sys.exit(main())
