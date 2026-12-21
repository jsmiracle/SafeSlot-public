"""SafeSlot: a shared equipment / study-room booking agent built to be measured, not trusted.

Core flow: Model proposes -> Host decides -> Server verifies -> DB records.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

__all__ = ["__version__", "system_version"]

__version__ = "1.0.0"

_PACKAGE_DIR = Path(__file__).resolve().parent


def system_version() -> str:
    """Return a content fingerprint of the code that produced a result.

    Defined as ``"ss-" + sha256(bytes of every safeslot/**/*.py, sorted by path)[:12]``.
    Paths are sorted by their POSIX path relative to the package directory so the value
    is identical on every machine; any code change produces a new version string.
    """
    digest = hashlib.sha256()
    for path in sorted(_PACKAGE_DIR.rglob("*.py"), key=lambda p: p.relative_to(_PACKAGE_DIR).as_posix()):
        digest.update(path.read_bytes())
    return "ss-" + digest.hexdigest()[:12]
