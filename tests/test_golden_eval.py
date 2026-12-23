"""Golden-set eval: deterministic verdict checks against human-expected results.

This is the eval layer per the Anthropic evals guide: a golden dataset of
input->expected-verdict pairs, graded by code (not LLM). The LLM one-liner
is separately checked for deterministic constraints (40 chars, no symbols).

Run: pytest tests/test_golden_eval.py -v
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import index

GOLDEN = json.loads(
    (Path(__file__).parent / "golden_data.json").read_text(encoding="utf-8"))


def test_golden_set_all_cases_match():
    """Every golden case must produce the expected verdict."""
    failures = []
    for case in GOLDEN:
        out = index.compute_index(case["input"])
        if out["verdict"] != case["expect_verdict"]:
            failures.append(
                f"{case['desc']}: got score={out['score']} verdict={out['verdict']}, "
                f"want {case['expect_verdict']}")
        if "expect_min_score" in case and out["score"] < case["expect_min_score"]:
            failures.append(
                f"{case['desc']}: score {out['score']} < min {case['expect_min_score']}")
        if "expect_max_score" in case and out["score"] > case["expect_max_score"]:
            failures.append(
                f"{case['desc']}: score {out['score']} > max {case['expect_max_score']}")
    if failures:
        raise AssertionError(
            f"{len(failures)}/{len(GOLDEN)} golden cases failed:\n" + "\n".join(failures))


def test_golden_set_has_both_pass_and_fail_cases():
    """The golden set must cover both drying outcomes (Anthropic: include
    both 'should pass' and 'should fail' cases)."""
    verdicts = {c["expect_verdict"] for c in GOLDEN}
    has_outdoor = any("外干し" in v for v in verdicts)
    has_indoor = any("部屋干し" in v for v in verdicts)
    assert has_outdoor and has_indoor, f"golden set must cover both outcomes: {verdicts}"


def test_golden_set_size():
    """Anthropic: 20-50 realistic tasks to start. We have exactly that range."""
    assert 20 <= len(GOLDEN) <= 50


def test_llm_message_deterministic_constraints():
    """The LLM one-liner must be <= 40 chars, no punctuation symbols.
    Checked against actual runs.jsonl messages (if any)."""
    # Deterministic check on the SYSTEM prompt length claim
    from laundry_butler import llm
    assert "40文字以内" in llm.SYSTEM
    assert "記号" in llm.SYSTEM  # no-symbols instruction exists

    # Validate actual outputs if runs.jsonl exists
    runs_path = Path(__file__).resolve().parents[1] / "runs.jsonl"
    if runs_path.exists():
        import json
        for line in runs_path.read_text().splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            msg = rec.get("message")
            if msg:
                # Check length
                assert len(msg) <= 40, f"LLM message exceeds 40 chars: {len(msg)} - '{msg}'"
                # Check no Japanese punctuation (、。) or common symbols
                for ch in "、。.,!?":
                    assert ch not in msg, f"LLM message contains forbidden symbol '{ch}': '{msg}'"
