"""runner.run_once のテスト。LLMとソースはモック・ネットワークなし・Sentry無効。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import knobs, runner

NOW = "2026-12-23T10:00:00Z"
OM = {"precip_prob": 10, "humidity": 60, "wind_ms": 3.0, "temp_c": 15.0}
MET = {"precip_prob": 20, "humidity": 55, "wind_ms": 2.5, "temp_c": 16.0}


def fake_llm_fn(message):
    assert isinstance(message, str)
    assert "index" in message  # 指数はLLMに渡る
    return {"content": "外干しベストです", "input_tokens": 50,
            "output_tokens": 8, "model": "test-model", "finish": "stop"}


def test_happy_path_records_everything(tmp_path):
    runs = tmp_path / "runs.jsonl"
    rec = runner.run_once(35.68, 139.76, dict(knobs.DEFAULTS), runs,
                          now_iso=NOW, llm_fn=fake_llm_fn,
                          fetch_om=lambda *a: dict(OM), fetch_met=lambda *a: dict(MET))
    assert rec["index"]["verdict"] == "外干しベスト"
    assert rec["llm"]["input_tokens"] == 50
    assert rec["comparison"]["agreement"] is True
    assert rec["errors"] == []
    rows = [json.loads(l) for l in runs.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["ts"] == NOW


def test_one_source_down_still_answers_with_warning(tmp_path):
    def boom(*a):
        raise RuntimeError("HTTP 429")
    runs = tmp_path / "runs.jsonl"
    rec = runner.run_once(35.68, 139.76, dict(knobs.DEFAULTS), runs,
                          now_iso=NOW, llm_fn=fake_llm_fn,
                          fetch_om=lambda *a: dict(OM), fetch_met=boom)
    assert rec["index_open_meteo"]["score"] >= 0
    assert any("met_norway" in e for e in rec["errors"])
    assert rec["met_norway"] is None


def test_retries_happen_per_knobs(tmp_path):
    calls = {"n": 0}

    def flaky(*a):
        calls["n"] += 1
        if calls["n"] < 3:  # 3回目で成功
            raise RuntimeError("timeout")
        return dict(MET)

    k = dict(knobs.DEFAULTS, backoff_s=0.0, max_retries=2)
    rec = runner.run_once(35.68, 139.76, k, tmp_path / "runs.jsonl",
                          now_iso=NOW, llm_fn=fake_llm_fn,
                          fetch_om=lambda *a: dict(OM), fetch_met=flaky)
    assert calls["n"] == 3
    assert rec["met_norway"]["wind_ms"] == 2.5
    assert len(rec["errors"]) == 2  # 失敗2回は記録に残る


def test_both_sources_down_raises(tmp_path):
    def boom(*a):
        raise RuntimeError("down")
    try:
        runner.run_once(35.68, 139.76, dict(knobs.DEFAULTS, backoff_s=0.0),
                        tmp_path / "runs.jsonl", now_iso=NOW,
                        llm_fn=fake_llm_fn, fetch_om=boom, fetch_met=boom)
    except ValueError:
        pass
    else:
        raise AssertionError("all sources down should raise")


def test_llm_failure_recorded_but_run_completes(tmp_path):
    """LLM failure is recorded in errors but run completes (non-fatal)."""
    def bad_llm(message):
        raise RuntimeError("provider 500")
    runs = tmp_path / "runs.jsonl"
    rec = runner.run_once(35.68, 139.76, dict(knobs.DEFAULTS), runs,
                          now_iso=NOW, llm_fn=bad_llm,
                          fetch_om=lambda *a: dict(OM), fetch_met=lambda *a: dict(MET))
    assert rec["index"]["verdict"] == "外干しベスト"
    assert any("llm: RuntimeError" in e for e in rec["errors"])
    assert rec["message"] is None
    assert rec["llm"]["finish"] == "error"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all runner tests passed")
