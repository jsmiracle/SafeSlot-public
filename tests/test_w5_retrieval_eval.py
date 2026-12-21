"""The W5 retrieval measurement (docs/w5_retrieval_eval.py) reproduces the numbers the report quotes."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_w5_retrieval_numbers_are_reproducible(tmp_path: Path) -> None:
    recorded = json.loads((ROOT / "docs/w5_retrieval.json").read_text(encoding="utf-8"))
    subprocess.run([sys.executable, str(ROOT / "docs/w5_retrieval_eval.py")], check=True, capture_output=True)
    fresh = json.loads((ROOT / "docs/w5_retrieval.json").read_text(encoding="utf-8"))
    assert fresh == recorded
    s = fresh["summary"]
    assert (s["answerable"], s["unanswerable"]) == (24, 8)
    assert (s["answered_right"], s["answered_wrong"], s["over_abstained"]) == (7, 3, 14)
    assert (s["abstained_right"], s["answered_without_evidence"]) == (8, 0)
    assert (s["recall_at_1"], s["recall_at_3"], s["mrr"]) == (0.562, 0.917, 0.729)
