#!/usr/bin/env python3
"""Run the golden-set eval and print a summary.

Usage:
    python scripts/run_eval.py          # table + pass/fail counts
    python scripts/run_eval.py --failures-only
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from laundry_butler import index  # noqa: E402

GOLDEN = Path(__file__).resolve().parents[1] / "tests" / "golden_data.json"


def main():
    fail_only = "--failures-only" in sys.argv
    cases = json.loads(GOLDEN.read_text(encoding="utf-8"))
    passed, failed = 0, 0
    for case in cases:
        out = index.compute_index(case["input"])
        ok = out["verdict"] == case["expect_verdict"]
        min_ok = out["score"] >= case.get("expect_min_score", 0)
        max_ok = out["score"] <= case.get("expect_max_score", 100)
        ok = ok and min_ok and max_ok
        if ok:
            passed += 1
        else:
            failed += 1
        if not fail_only or not ok:
            status = "PASS" if ok else "FAIL"
            print(f"[{status}] {case['desc']}: "
                  f"score={out['score']} verdict={out['verdict']} "
                  f"(expected {case['expect_verdict']})")
    print(f"\n{passed}/{len(cases)} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
