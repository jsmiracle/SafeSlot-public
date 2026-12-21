"""``python -m safeslot.api.evaljob <kind> [options]`` -- the evaluation CLI as the API's jobs run it (SPEC §8
``/api/jobs``): the unchanged ``python -m safeslot.eval`` with its runtime folder moved to the API's own.

The evaluation keeps its temporary sandbox worlds and its signing keys under ``safeslot.config.VAR`` (the
repository's ``var/``), and its CLI has no option to move them. A job started from the web must leave the
repository alone, so this entry point points ``VAR``, ``SANDBOXES`` and ``KEYS_PATH`` at ``$SAFESLOT_JOB_VAR`` (the
API's var folder) before any evaluation module is imported -- they read those names when they are imported -- and
then runs the CLI's own ``main``. Nothing else changes: same kinds, same options, same files written to ``--out``
(always ``<var>/jobs/<job_id>``, never ``results/latest``: :mod:`safeslot.api.jobs`). Without ``SAFESLOT_JOB_VAR``
it is exactly ``python -m safeslot.eval``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path

__all__ = ["ENV_JOB_VAR", "main"]

ENV_JOB_VAR = "SAFESLOT_JOB_VAR"


def main(argv: Sequence[str] | None = None) -> int:
    """Move the runtime folder (when ``SAFESLOT_JOB_VAR`` is set), then run ``safeslot.eval``'s CLI."""
    var = os.environ.get(ENV_JOB_VAR)
    if var:
        import safeslot.config as config

        root = Path(var).resolve()
        config.VAR, config.SANDBOXES, config.KEYS_PATH = root, root / "sandboxes", root / "keys.json"
    from safeslot.eval.__main__ import main as run_cli  # imported only now: it reads the folders moved above

    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
