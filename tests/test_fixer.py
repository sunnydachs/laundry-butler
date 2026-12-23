"""fixer のテスト。Sentry CLIと再実行はモック。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import knobs, fixer

DEF = dict(knobs.DEFAULTS)


def ok_rec(trace_id="t1"):
    return {"errors": [], "trace_id": trace_id, "index": {"score": 90, "verdict": "x"}}


def bad_rec():
    return {"errors": ["open_meteo: attempt 1/2 HTTPError"], "trace_id": "t2",
            "index": {"score": 80, "verdict": "x"}}


def test_decide_maps_rate_limit_to_knobs():
    issues = [{"title": "RuntimeError: HTTP Error 429: Too Many Requests"}]
    out = fixer.decide(issues, DEF)
    assert out["change"] == {"backoff_s": 5.0, "max_retries": 3}


def test_decide_maps_httperror_to_knobs():
    # 一時的上流障害もリトライ対象（恒久的エラーはrevertが面倒を見る）
    issues = [{"title": "URLError: HTTPError: HTTP Error 400"}]
    out = fixer.decide(issues, DEF)
    assert out is not None and "backoff_s" in out["change"]


def test_decide_no_downgrade_when_already_strict():
    issues = [{"title": "ReadTimeout from source"}]
    current = dict(DEF, backoff_s=10.0, max_retries=5)
    assert fixer.decide(issues, current) is None  # 既に緩い→変更なし


def test_decide_ignores_unrelated_issues():
    assert fixer.decide([{"title": "ValueError: Sentry test error"}], DEF) is None


def test_apply_change_writes_valid_toml(tmp_path):
    p = tmp_path / "knobs.toml"
    before, after = fixer.apply_change(p, {"backoff_s": 5.0})
    assert "backoff_s = 5.0" in after
    assert knobs.load(p)["backoff_s"] == 5.0
    assert "max_retries" in after  # defaults preserved in the output


def test_run_fixer_applies_when_rerun_clean(tmp_path):
    p = tmp_path / "knobs.toml"
    runs = tmp_path / "runs.jsonl"
    calls = {"n": 0}

    def rerun():
        calls["n"] += 1
        return ok_rec()

    out = fixer.run_fixer("sunnydachs/laundry-butler", p, runs, 35.68, 139.76,
                          reader=lambda op: [{"title": "HTTP 429"}],
                          rerun=rerun)
    assert out["action"] == "applied"
    assert calls["n"] == 1
    assert knobs.load(p)["backoff_s"] == 5.0
    assert "trace_id" in out


def test_run_fixer_reverts_when_rerun_still_broken(tmp_path):
    p = tmp_path / "knobs.toml"
    runs = tmp_path / "runs.jsonl"
    out = fixer.run_fixer("sunnydachs/laundry-butler", p, runs, 35.68, 139.76,
                          reader=lambda op: [{"title": "HTTP 429"}],
                          rerun=lambda: bad_rec())
    assert out["action"] == "reverted"
    assert knobs.load(p) == DEF  # 元に戻っている
    assert p.read_text() == fixer.to_toml(DEF)


def test_run_fixer_reverts_when_rerun_raises(tmp_path):
    p = tmp_path / "knobs.toml"

    def boom():
        raise RuntimeError("network down")
    out = fixer.run_fixer("sunnydachs/laundry-butler", p, tmp_path / "runs.jsonl",
                          35.68, 139.76,
                          reader=lambda op: [{"title": "timeout again"}],
                          rerun=boom)
    assert out["action"] == "reverted"
    assert knobs.load(p) == DEF


def test_run_fixer_noop_without_signals(tmp_path):
    p = tmp_path / "knobs.toml"
    out = fixer.run_fixer("sunnydachs/laundry-butler", p, tmp_path / "runs.jsonl",
                          35.68, 139.76,
                          reader=lambda op: [{"title": "ValueError: something"}],
                          rerun=lambda: ok_rec())
    assert out["action"] == "noop"
    assert not p.exists()  # 触っていない


def test_run_fixer_dry_run_touches_nothing(tmp_path):
    p = tmp_path / "knobs.toml"
    out = fixer.run_fixer("sunnydachs/laundry-butler", p, tmp_path / "runs.jsonl",
                          35.68, 139.76, dry_run=True,
                          reader=lambda op: [{"title": "HTTP 429"}],
                          rerun=lambda: ok_rec())
    assert out["action"] == "planned"
    assert not p.exists()


def test_read_issues_uses_cli_json(monkeypatch):
    captured = {}

    def fake_run(args, **kw):
        captured["args"] = args
        class R:
            returncode = 0
            stdout = json.dumps([{"title": "x"}])
            stderr = ""
        return R()

    import subprocess
    monkeypatch.setattr(fixer.subprocess, "run", fake_run)
    out = fixer.read_issues("sunnydachs/laundry-butler")
    assert out == [{"title": "x"}]
    assert "--json" in captured["args"]
    assert "sunnydachs/laundry-butler" in captured["args"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all fixer tests passed")
