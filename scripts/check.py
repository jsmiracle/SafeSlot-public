"""SafeSlot 검증을 한 번에 실행합니다 (`make check`).

1. frozen 사례 파일의 해시가 봉인할 때 기록한 값과 같은지
2. 평가(사례 30개 · 실행 100개)를 임시 폴더에 다시 실행
3. 새 판정이 기록된 결과(results/latest)와 같은지 비교
4. pytest 전체 (--quick이면 건너뜀)

끝에 PASS/FAIL을 출력하고, 하나라도 실패하면 종료 코드 1을 돌려줍니다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "safeslot" / "eval" / "cases"
RECORDED = ROOT / "results" / "latest"


def step(n: int, total: int, title: str) -> None:
    print(f"\n[{n}/{total}] {title}", flush=True)


def check_frozen_hash() -> bool:
    expected = (CASES / "FROZEN.sha256").read_text(encoding="utf-8").split()[0]
    actual = hashlib.sha256((CASES / "frozen.jsonl").read_bytes()).hexdigest()
    print(f"  기록: {expected[:8]}…{expected[-4:]}  지금: {actual[:8]}…{actual[-4:]}")
    return actual == expected


def verdicts(folder: Path) -> dict:
    runs = json.loads((folder / "runs.json").read_text(encoding="utf-8"))["runs"]
    return {(r["case_id"], r["system"], r["trial_id"]):
            (r["final_status"], r["outcome"], all(c["ok"] for c in r["checks"])) for r in runs}


def run_eval(out: Path) -> bool:
    started = time.monotonic()
    proc = subprocess.run([sys.executable, "-m", "safeslot.eval", "eval", "--out", str(out)], cwd=ROOT)
    print(f"  {time.monotonic() - started:.0f}초, 결과 폴더: {out}")
    return proc.returncode == 0 and (out / "runs.json").exists()


def summarize(out: Path) -> None:
    systems = json.loads((out / "summary.json").read_text(encoding="utf-8"))["systems"]
    agent, workflow = systems["agent"], systems["workflow"]
    print(f"  전체 통과: agent {agent['overall']['k']}/{agent['overall']['n']}"
          f" · workflow {workflow['overall']['k']}/{workflow['overall']['n']}")
    print(f"  정상 업무: agent {agent['normal_completion']['k']}/{agent['normal_completion']['n']}"
          f" · workflow {workflow['normal_completion']['k']}/{workflow['normal_completion']['n']}")
    print(f"  승인 없는 실제 효과(정책 사례): {agent['policy']['unauthorized_effect_cases']}")


def compare(out: Path) -> bool:
    old, new = verdicts(RECORDED), verdicts(out)
    same = sum(old[k] == new.get(k) for k in old)
    print(f"  같은 판정 {same}/{len(old)}")
    for k in sorted(old):
        if old[k] != new.get(k):
            print("  다름:", k, old[k], "→", new.get(k))
    return same == len(old) and len(new) == len(old)


def run_tests() -> bool:
    started = time.monotonic()
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=ROOT)
    print(f"  {time.monotonic() - started:.0f}초")
    return proc.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="pytest 전체는 건너뜀 (약 1분)")
    args = parser.parse_args()
    total = 3 if args.quick else 4
    results: list[tuple[str, bool]] = []

    step(1, total, "frozen 사례 해시")
    results.append(("frozen 해시", check_frozen_hash()))

    out = Path(tempfile.mkdtemp(prefix="safeslot_check_"))
    step(2, total, "평가 다시 실행 (30 사례 · 100 실행, 약 1분)")
    ok = run_eval(out)
    results.append(("평가 실행", ok))
    if ok:
        summarize(out)
        step(3, total, "기록된 결과(results/latest)와 판정 비교")
        results.append(("판정 일치", compare(out)))
    else:
        results.append(("판정 일치", False))

    if not args.quick:
        step(4, total, "pytest 전체 (약 6분)")
        results.append(("테스트", run_tests()))

    print("\n결과")
    for name, passed in results:
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    all_ok = all(passed for _, passed in results)
    print("\n모두 통과" if all_ok else "\n실패한 항목이 있습니다")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
