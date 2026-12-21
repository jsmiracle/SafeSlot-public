"""``python -m safeslot.eval <kind> [options]`` -- the SPEC §10 CLI contract.

Kinds: ``eval | policy | selftest | security | ablation | fuzz | leak | redteam | all`` and, on demand,
``case``. Options: ``--out`` (default ``results/latest``; ``case`` needs its own), ``--split dev|frozen|all``,
``--transport stdio|direct``, ``--progress PATH`` (JSON lines ``{t, kind, done, total, msg_ko}`` and a final
``{kind, done, total, status, result}``), ``--seed N``, ``--n N``, ``--workers N``, ``--sandbox-root DIR``
(where eval, security and case create their temporary sandbox worlds; default ``var/sandboxes``) and, for
``case`` only, ``--cases FILE``.

Every kind is a module with ``run(out_dir: Path, progress: Progress, **opts) -> list[Path]`` that writes
its SPEC §12 file(s) atomically; only the options given on the command line are passed on. The
ablation / fuzz / leak / redteam modules are imported when their kind runs, so a missing module fails
that kind alone. ``all`` runs selftest, policy, security, eval, ablation, fuzz, redteam and finally
leak (it scans the other outputs). ``case`` (``safeslot.eval.cases_cli``) grades a new case file with the
evaluation's harness and grader into a folder of its own and is never part of ``all``: it refuses
``results/`` and every repository folder except ``var/unseen/``. Exit code 0 on success, 1 when a kind
failed, 3 when a kind's module is not available, 2 for a usage error.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

from safeslot.eval.common import LATEST, Progress

__all__ = ["KINDS", "main"]

# kind -> (module, function); every function has the signature run(out_dir, progress, **opts).
_RUNNERS: dict[str, tuple[str, str]] = {
    "selftest": ("safeslot.eval.grader_selftest", "run"),
    "policy": ("safeslot.eval.policy_tests", "run"),
    "security": ("safeslot.eval.security", "run"),
    "eval": ("safeslot.eval.harness", "run_eval"),
    "ablation": ("safeslot.eval.ablation", "run"),
    "fuzz": ("safeslot.eval.fuzz", "run"),
    "redteam": ("safeslot.eval.redteam", "run"),
    "leak": ("safeslot.eval.leak", "run"),
}
# Kinds run only when asked for by name, never by "all" (they need inputs of their own).
_ON_DEMAND: dict[str, tuple[str, str]] = {
    "case": ("safeslot.eval.cases_cli", "run"),
}
KINDS: tuple[str, ...] = (*_RUNNERS, *_ON_DEMAND, "all")  # "all" runs _RUNNERS in this order: leak last
_OPTIONS = ("split", "transport", "seed", "n", "workers", "sandbox_root", "cases")
EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_UNAVAILABLE = 0, 1, 2, 3


class _TrackedProgress(Progress):
    """Progress that remembers the last step and whether the kind already wrote its final line."""

    def __init__(self, path: Path | None, kind: str) -> None:
        super().__init__(path, kind)
        self.done = self.total = 0
        self.finished = False

    def step(self, done: int, total: int, msg_ko: str) -> None:
        """Record and emit one progress line."""
        self.done, self.total = done, total
        super().step(done, total, msg_ko)

    def finish(self, done: int, total: int, status: Literal["ok", "error"], result: str | None) -> None:
        """Emit the final line (once)."""
        self.finished = True
        super().finish(done, total, status, result)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m safeslot.eval",
                                     description="SafeSlot evaluation (W12), security suites (W11), ablation, fuzzing, "
                                                 "leakage, and new cases graded on the spot (case).")
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("--out", type=Path, default=None,
                        help="results directory (default results/latest; case needs its own folder)")
    parser.add_argument("--split", choices=("dev", "frozen", "all"), help="case split for eval (default all)")
    parser.add_argument("--transport", choices=("stdio", "direct"), help="MCP transport (default stdio)")
    parser.add_argument("--progress", type=Path, help="append JSON progress lines to this file")
    parser.add_argument("--seed", type=int, help="random seed (fuzz, redteam)")
    parser.add_argument("--n", type=int, help="number of examples or variants (fuzz, redteam)")
    parser.add_argument("--workers", type=int, help="concurrent runs (default 4)")
    parser.add_argument("--sandbox-root", type=Path, dest="sandbox_root",
                        help="parent folder of the temporary sandbox worlds of eval, security and case "
                             "(default var/sandboxes)")
    parser.add_argument("--cases", type=Path,
                        help="case: JSON-lines file in the dev-case schema (expected values written before running)")
    return parser


def _runner(kind: str) -> tuple[str, str]:
    return _RUNNERS[kind] if kind in _RUNNERS else _ON_DEMAND[kind]


def _module(kind: str) -> ModuleType | None:
    """The kind's module, or None when it does not exist (other modules' import errors propagate)."""
    name = _runner(kind)[0]
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name:
            return None
        raise


def _run_kind(kind: str, out_dir: Path, progress_path: Path | None, options: dict[str, Any]) -> int:
    """Run one kind; report its outcome on stdout/stderr and in the progress file."""
    progress = _TrackedProgress(progress_path, kind)
    try:
        module = _module(kind)
        if module is None:
            print(f"safeslot.eval: '{kind}' is not available — module {_runner(kind)[0]} does not exist yet",
                  file=sys.stderr)
            progress.finish(0, 0, "error", None)
            return EXIT_UNAVAILABLE
        paths: list[Path] = getattr(module, _runner(kind)[1])(out_dir, progress, **options)
    except Exception as exc:  # noqa: BLE001 - one kind failing is reported, not a crash of the CLI
        if getattr(exc, "show_traceback", True):  # e.g. an unusable case file is reported by its message alone
            traceback.print_exc(file=sys.stderr)
        print(f"safeslot.eval: '{kind}' failed — {type(exc).__name__}: {exc}", file=sys.stderr)
        if not progress.finished:
            progress.finish(progress.done, progress.total, "error", None)
        return EXIT_FAILED
    for path in paths:
        print(path)
    if not progress.finished:
        progress.finish(progress.done, progress.total, "ok", paths[0].name if paths else None)
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the command line and run the requested kind(s); returns the exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.kind == "case":
        if args.cases is None or args.out is None:
            parser.error("case needs --cases FILE and --out DIR (a folder outside the repository or under "
                         "var/unseen/; never results/latest)")
        if args.split is not None:
            parser.error("--split does not apply to case: the case file is the split")
    elif args.cases is not None:
        parser.error("--cases is only for the case kind")
    options = {name: getattr(args, name) for name in _OPTIONS if getattr(args, name) is not None}
    kinds = list(_RUNNERS) if args.kind == "all" else [args.kind]
    out = LATEST if args.out is None else args.out
    codes = [_run_kind(kind, out, args.progress, options) for kind in kinds]
    return next((code for code in codes if code != EXIT_OK), EXIT_OK)


if __name__ == "__main__":
    sys.exit(main())
