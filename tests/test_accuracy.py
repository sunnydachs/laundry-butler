"""accuracy のテスト。実測取得はモック・ネットワークなし。"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import accuracy

NOW = datetime.now(timezone.utc)


def om_payload():
    # 48行: 昨日00:00から今日23:00
    base = datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc)
    times, temps, hums, preps, winds = [], [], [], [], []
    for i in range(48):
        t = base + timedelta(hours=i)
        times.append(t.strftime("%Y-%m-%dT%H:%M"))
        temps.append(5.0 + i * 0.1)
        hums.append(60 + (i % 5))
        preps.append(0.0 if i < 24 else 1.0)
        winds.append(3.0)
    return {"hourly": {"time": times, "temperature_2m": temps,
                       "relative_humidity_2m": hums, "precipitation": preps,
                       "wind_speed_10m": winds}}


def start_iso(hours_ago):
    t = NOW - timedelta(hours=hours_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def fake_fetch(lat, lon, start, hours=8, timeout=15.0):
    """start+8hの一様な実測を返すモック。"""
    return {"temp_c": 10.0, "humidity": 50.0, "wind_ms": 2.0, "precip_prob": 20.0}


def test_fetch_actual_uses_window_and_mm_mapping():
    payload = om_payload()
    saved = {}
    class Res:
        status = 200
        headers = {"Content-Encoding": "", "Expires": "", "Last-Modified": ""}
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return json.dumps(payload).encode()
    def fake_urlopen(req, timeout=15.0):
        saved["url"] = req.full_url
        return Res()
    accuracy.sources._response_cache.clear()
    import unittest.mock as mock
    with mock.patch.object(accuracy.sources.urllib.request, "urlopen", fake_urlopen):
        # 窓を固定時刻にする（実時刻に依存させない）
        out = accuracy.fetch_actual(35.68, 139.76, "2026-12-22T02:00:00Z")
        # 雨の時間帯（12-23の02:00 = i=26..33 → prep=1.0mm → 100%）
        out2 = accuracy.fetch_actual(35.68, 139.76, "2026-12-23T02:00:00Z")
    assert "past_days=2" in saved["url"]
    # i=2..9は全て prep=0.0mm → 換算で0%
    assert out["precip_prob"] == 0.0
    assert out["wind_ms"] == 3.0
    assert out2["precip_prob"] == 100.0


def test_compare_to_actual_mean_error():
    fc = {"temp_c": 12.0, "humidity": 60.0, "wind_ms": 3.0, "precip_prob": 10.0}
    actual = {"temp_c": 10.0, "humidity": 50.0, "wind_ms": 2.0, "precip_prob": 20.0}
    out = accuracy.compare_to_actual(fc, actual)
    assert out["errors"] == {"temp_c": 2.0, "humidity": 10.0, "wind_ms": 1.0, "precip_prob": 10.0}
    assert out["mean"] == 5.75


def test_compare_skips_missing_pairs():
    fc = {"temp_c": 12.0, "humidity": None, "wind_ms": 3.0, "precip_prob": None}
    actual = {"temp_c": 10.0, "humidity": 50.0, "wind_ms": None, "precip_prob": 20.0}
    out = accuracy.compare_to_actual(fc, actual)
    assert set(out["errors"]) == {"temp_c"}


def test_judge_picks_closer_source():
    om = {"mean": 5.75}
    met = {"mean": 3.0}
    assert accuracy.judge(om, met) == "met_norway"
    assert accuracy.judge(met, om) == "open_meteo"


def test_judge_tie_within_epsilon():
    assert accuracy.judge({"mean": 3.00}, {"mean": 3.05}) == "tie"
    assert accuracy.judge({"mean": 3.00}, {"mean": 3.20}) == "open_meteo"


def test_judge_with_one_source_missing():
    assert accuracy.judge({"mean": 3.0}, None) == "open_meteo"
    assert accuracy.judge(None, {"mean": 3.0}) == "met_norway"
    assert accuracy.judge(None, None) is None


def test_verify_run_and_idempotent_file(tmp_path):
    runs = tmp_path / "runs.jsonl"
    acc = tmp_path / "accuracy.jsonl"
    rec = {"ts": start_iso(20),  # 窓経過済み
           "open_meteo": {"temp_c": 12.0, "humidity": 60.0, "wind_ms": 3.0, "precip_prob": 10.0},
           "met_norway": {"temp_c": 10.5, "humidity": 55.0, "wind_ms": 2.5, "precip_prob": 15.0}}
    runs.write_text(json.dumps(rec) + "\n")
    out = accuracy.verify_file(runs, acc, 35.68, 139.76, fetch_actual_fn=fake_fetch)
    assert len(out) == 1 and out[0]["verdict"] == "met_norway"  # met誤差の方が小さい
    # 冪等: 2回目は何もしない
    out2 = accuracy.verify_file(runs, acc, 35.68, 139.76, fetch_actual_fn=fake_fetch)
    assert out2 == []
    assert len(acc.read_text().splitlines()) == 1


def test_verify_skips_unelapsed_window(tmp_path):
    runs = tmp_path / "runs.jsonl"
    acc = tmp_path / "accuracy.jsonl"
    rec = {"ts": start_iso(1),  # 窓未経過
           "open_meteo": {"temp_c": 12.0, "humidity": 60.0, "wind_ms": 3.0, "precip_prob": 10.0},
           "met_norway": {"temp_c": 10.5, "humidity": 55.0, "wind_ms": 2.5, "precip_prob": 15.0}}
    runs.write_text(json.dumps(rec) + "\n")
    out = accuracy.verify_file(runs, acc, 35.68, 139.76, fetch_actual_fn=fake_fetch)
    assert out == []


def test_send_verification_to_sentry_called_with_tags(tmp_path, monkeypatch):
    """_send_verification_to_sentry calls capture_message with trace_id tag."""
    import sentry_sdk
    captured = {}
    def fake_capture(msg, level=None):
        captured["msg"] = msg
        captured["level"] = level
    monkeypatch.setattr(sentry_sdk, "capture_message", fake_capture)
    monkeypatch.setattr(sentry_sdk, "new_scope", lambda: __import__("contextlib").nullcontext(
        type("Scope", (), {"tags": {}, "set_tag": lambda self, k, v: self.tags.__setitem__(k, v)})()))

    verification = {
        "window_hours": 2,
        "verdict": "open_meteo",
        "errors": {"open_meteo": {"mean": 1.5}, "met_norway": {"mean": 3.0}}
    }
    accuracy._send_verification_to_sentry(verification, "test-trace-123")
    assert "Forecast verification: open_meteo (window=2h)" in captured["msg"]
    assert captured["level"] == "info"


def test_mean_error_tags_are_strings(monkeypatch):
    """Mean-error tags must be str: Sentry coerces numeric tag values to int."""
    import sentry_sdk
    captured_tags = {}
    class FakeScope:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def set_tag(self, k, v): captured_tags[k] = v
    monkeypatch.setattr(sentry_sdk, "new_scope", lambda: FakeScope())
    monkeypatch.setattr(sentry_sdk, "capture_message", lambda *a, **k: None)

    verification = {
        "window_hours": 2,
        "verdict": "open_meteo",
        "errors": {"open_meteo": {"mean": 0.82}, "met_norway": {"mean": 4.45}}
    }
    accuracy._send_verification_to_sentry(verification, "trace-abc")
    assert captured_tags["verification.open_meteo_mean_error"] == "0.82"
    assert captured_tags["verification.met_norway_mean_error"] == "4.45"
    assert all(isinstance(v, str) for k, v in captured_tags.items() if "mean_error" in k)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all accuracy tests passed")
