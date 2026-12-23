"""Deterministic laundry index computation. No LLM involved (testable -
this is the "answer" side of the trace).

Input is pre-normalized weather metrics:
    {"precip_prob": 0-100, "humidity": 0-100, "wind_ms": float, "temp_c": float}
Missing values raise ValueError instead of silently defaulting.

Design notes (golden-set validated, see tests/golden_data.json):
- Rain is the dominant factor: penalty from 0% at 0.9/point.
- Humidity above 50% penalized at 1.2/point (80% hum = clothes barely dry).
- Hard caps override everything: 30%+ rain = at most indoor recommended,
  50%+ rain = indoor mandatory; wind > 10 m/s = at most indoor recommended.
"""

REQUIRED = ("precip_prob", "humidity", "wind_ms", "temp_c")

# Tolerances used for the "do the sources agree?" check
AGREE_TOLERANCE = {"precip_prob": 10, "humidity": 10, "wind_ms": 1.5, "temp_c": 2.0}

# Verdict thresholds (score -> verdict)
BEST_THRESHOLD = 80
OK_THRESHOLD = 60
INDOOR_REC_THRESHOLD = 40


def compute_index(m: dict) -> dict:
    """Metrics -> {"score": 0-100, "verdict": str}. Deterministic, no deps."""
    for k in REQUIRED:
        if k not in m or m[k] is None:
            raise ValueError(f"missing metric: {k}")

    score = 100.0
    score -= max(0, m["precip_prob"]) * 0.9           # rain (no free tier)
    score -= max(0, m["humidity"] - 50) * 1.2         # humidity (strong)
    wind = m["wind_ms"]
    if wind < 1.5:
        score -= 15                                    # still air never dries
    elif wind <= 8.0:
        score += 5                                     # drying breeze
    if m["temp_c"] < 5:
        score -= 5                                     # cold slows drying

    score = max(0, min(100, round(score)))

    # Hard caps: rain and strong wind override everything else. Without
    # these, 50% rain still scored high enough for "best outdoor drying".
    if m["precip_prob"] >= 50:
        score = min(score, 29)   # forces "indoor mandatory"
    elif m["precip_prob"] >= 30:
        score = min(score, 49)   # at most "indoor recommended"
    if wind > 10.0:
        score = min(score, 49)   # too windy even without rain

    # Verdicts are Japanese by design: this agent serves Japanese users.
    if score >= BEST_THRESHOLD:
        verdict = "外干しベスト"
    elif score >= OK_THRESHOLD:
        verdict = "外干しOK"
    elif score >= INDOOR_REC_THRESHOLD:
        verdict = "部屋干し推奨"
    else:
        verdict = "部屋干し必至"
    return {"score": score, "verdict": verdict}


def compare_sources(a: dict, b: dict) -> dict:
    """Compare two sources' normalized metrics. {"agreement": bool, "max_diff": {...}}."""
    diffs = {}
    for k in REQUIRED:
        va, vb = a.get(k), b.get(k)
        if va is None or vb is None:
            diffs[k] = None
            continue
        diffs[k] = round(abs(va - vb), 2)
    ok = all(
        d is not None and d <= AGREE_TOLERANCE[k]
        for k, d in diffs.items()
    )
    return {"agreement": ok, "max_diff": diffs}
