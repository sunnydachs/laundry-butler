"""index.compute_index / compare_sources のテスト。決定的計算のみ・ネットワークなし。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler.index import AGREE_TOLERANCE, compare_sources, compute_index


def good(precip=10, hum=50, wind=3.0, temp=18):
    return {"precip_prob": precip, "humidity": hum, "wind_ms": wind, "temp_c": temp}


def test_perfect_day_is_best():
    out = compute_index(good())
    assert out["score"] >= 70
    assert out["verdict"] == "外干しベスト"


def test_rain_prob_pulls_score_down():
    dry = compute_index(good(precip=10))["score"]
    wet = compute_index(good(precip=80))["score"]
    assert wet < dry - 30


def test_humidity_pulls_score_down():
    dry = compute_index(good(hum=40))["score"]
    damp = compute_index(good(hum=95))["score"]
    assert damp < dry


def test_no_wind_penalized_moderate_wind_bonus():
    still = compute_index(good(wind=0.2))["score"]
    breeze = compute_index(good(wind=3.0))["score"]
    assert breeze > still


def test_score_bounded_and_verdicts_ordered():
    best = compute_index(good())["score"]
    worst = compute_index(good(precip=100, hum=100, wind=0.0, temp=1))["score"]
    assert 0 <= worst <= best <= 100
    assert compute_index(good(precip=95, hum=95, wind=0.1, temp=2))["verdict"].startswith("部屋干し")


def test_missing_metric_raises_not_defaulted():
    for drop in ("precip_prob", "humidity", "wind_ms", "temp_c"):
        m = good()
        m.pop(drop)
        try:
            compute_index(m)
        except ValueError:
            pass
        else:
            raise AssertionError(f"should raise on missing {drop}")


def test_none_metric_raises_not_defaulted():
    m = good()
    m["precip_prob"] = None
    try:
        compute_index(m)
    except ValueError:
        pass
    else:
        raise AssertionError("should raise on None metric")


def test_verdict_wording_at_rain_thresholds():
    """Hard caps: 30%+ rain forces at most 'indoor recommended';
    50%+ rain forces 'indoor mandatory', regardless of other metrics."""
    base = {"humidity": 50, "wind_ms": 3.0, "temp_c": 18}
    for pp, expect in [(30, "部屋干し推奨"), (50, "部屋干し必至"), (70, "部屋干し必至")]:
        r = compute_index({**base, "precip_prob": pp})
        assert r["verdict"] == expect, f"pp={pp}: got {r['verdict']}, want {expect}"


def test_verdict_wording_best_conditions():
    """No rain + good conditions = 'outdoor best'."""
    r = compute_index({"precip_prob": 5, "humidity": 40, "wind_ms": 3.0, "temp_c": 18})
    assert r["verdict"] == "外干しベスト"


def test_compare_agreement_within_tolerance():
    a = good()
    b = good(precip=a["precip_prob"] + 5, hum=a["humidity"] + 2, wind=a["wind_ms"] + 0.5, temp=a["temp_c"] + 1)
    out = compare_sources(a, b)
    assert out["agreement"] is True


def test_compare_disagreement_on_rain():
    a = good(precip=10)
    b = good(precip=10 + AGREE_TOLERANCE["precip_prob"] + 1)
    out = compare_sources(a, b)
    assert out["agreement"] is False
    assert out["max_diff"]["precip_prob"] > AGREE_TOLERANCE["precip_prob"]


def test_compare_with_missing_source_value_is_not_agreement():
    a = good()
    b = good()
    b["precip_prob"] = None
    out = compare_sources(a, b)
    assert out["agreement"] is False


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all index tests passed")
