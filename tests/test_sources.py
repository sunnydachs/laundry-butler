"""sources.parse_* のテスト。canned JSON のみ・ネットワークなし。"""

import json
import sys
import unittest.mock as mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import sources

NOW = "2026-12-23T10:00:00Z"


def om_payload():
    times = [f"2026-12-23T{h:02d}:00" for h in range(8, 22)]
    n = len(times)
    return {"hourly": {
        "time": times,
        "temperature_2m": [10.0 + i * 0.1 for i in range(n)],
        "relative_humidity_2m": [60 + (i % 3) for i in range(n)],
        # 雨は18:00から（窓10-17時の外）
        "precipitation_probability": [10 if h < 18 else 90 for h in range(8, 22)],
        "wind_speed_10m": [3.0] * n,
    }}


def met_payload():
    ts = []
    for i, h in enumerate(range(8, 22)):
        ts.append({"time": f"2026-12-23T{h:02d}:00:00Z", "data": {
            "instant": {"details": {
                "air_temperature": 5.0 + i * 0.1,
                "relative_humidity": 70.0 + (i % 2),
                "wind_speed": 2.5,
            }},
            # 雨は18:00から（窓10-17時の外）
            "next_1_hours": {"details": {"precipitation_amount": 0.0,
                                         "precipitation_probability": 5 if h < 18 else 85}},
        }})
    return {"properties": {"timeseries": ts}}


def test_open_meteo_window_and_aggregation():
    out = sources.parse_open_meteo(om_payload(), NOW)
    # 窓は10:00-17:00の8時間 → 降水確率は窓内の最大=10
    assert out["precip_prob"] == 10
    assert out["humidity"] == 61.0
    assert out["wind_ms"] == 3.0
    assert 10.0 <= out["temp_c"] <= 10.8


def test_met_window_and_aggregation():
    out = sources.parse_met(met_payload(), NOW)
    assert out["precip_prob"] == 5          # 窓内はi=8..15 → 全て5
    assert out["humidity"] in (70.0, 70.5)
    assert out["wind_ms"] == 2.5


def test_met_missing_prob_derives_from_amount():
    """METは確率をよく欠く。mm量からの固定換算で落とさない（換算式は0.5mm/h=100%）。"""
    p = met_payload()
    for e, amt in zip(p["properties"]["timeseries"], [0.0, 0.1, 0.5, 2.0] * 4):
        e["data"]["next_1_hours"]["details"]["precipitation_probability"] = None
        e["data"]["next_1_hours"]["details"]["precipitation_amount"] = amt
    out = sources.parse_met(p, NOW)
    assert out["precip_prob"] == 100.0      # 窓内はamount=0.0..2.0 → 最大2.0mm → 100%


def test_met_prob_and_amount_both_missing_stays_none():
    p = met_payload()
    for e in p["properties"]["timeseries"]:
        e["data"]["next_1_hours"]["details"]["precipitation_probability"] = None
        e["data"]["next_1_hours"]["details"]["precipitation_amount"] = None
    out = sources.parse_met(p, NOW)
    assert out["precip_prob"] is None       # 換算不能は欠けのまま（黙って0にしない）


def test_empty_window_raises():
    try:
        sources.parse_open_meteo(om_payload(), "2026-12-23T22:00:00Z")  # 全行が過去
    except ValueError:
        pass
    else:
        raise AssertionError("should raise on empty window")


def test_fetch_open_meteo_sends_request_and_parses():
    captured = {}

    class Res:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(om_payload()).encode()

    def fake_urlopen(req, timeout=15.0):
        captured["url"] = req.full_url
        captured["ua"] = req.headers.get("User-agent")
        return Res()

    with mock.patch.object(sources.urllib.request, "urlopen", fake_urlopen):
        out = sources.fetch_open_meteo(35.68, 139.76, NOW)

    assert "api.open-meteo.com" in captured["url"]
    assert "35.68" in captured["url"] and "139.76" in captured["url"]
    # 単位と時間軸はMET側と揃える（km/h・現地時刻のまま混ぜない）
    assert "wind_speed_unit=ms" in captured["url"]
    assert "timezone=UTC" in captured["url"]
    assert out["wind_ms"] == 3.0


def test_fetch_met_sends_contact_ua():
    captured = {}

    class Res:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(met_payload()).encode()

    def fake_urlopen(req, timeout=15.0):
        captured["ua"] = req.headers.get("User-agent")
        return Res()

    with mock.patch.object(sources.urllib.request, "urlopen", fake_urlopen):
        sources.fetch_met(35.68, 139.76, NOW)

    assert "laundry-butler" in (captured["ua"] or "")
    assert "contact" in (captured["ua"] or "")  # MET規約: 連絡先必須


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all sources tests passed")
