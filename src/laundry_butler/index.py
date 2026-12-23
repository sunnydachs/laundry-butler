"""Deterministic laundry index computation. No LLM involved (testable -
this is the "answer" side of the trace).

Input is pre-normalized weather metrics:
    {"precip_prob": 0-100, "humidity": 0-100, "wind_ms": float, "temp_c": float}
Missing values raise ValueError instead of silently defaulting. Source-side
gaps are aggregated in sources.py; if a metric is still missing after that,
it is treated as a real incident.
"""

REQUIRED = ("precip_prob", "humidity", "wind_ms", "temp_c")

# Tolerances used for the "do the sources agree?" check
AGREE_TOLERANCE = {"precip_prob": 10, "humidity": 10, "wind_ms": 1.5, "temp_c": 2.0}


def compute_index(m: dict) -> dict:
    """Metrics -> {"score": 0-100, "verdict": str}. Deterministic, no deps."""
    for k in REQUIRED:
        if k not in m or m[k] is None:
            raise ValueError(f"missing metric: {k}")

    score = 100.0
    # Rain is the dominant factor for laundry: penalty starts at 10% and is
    # steep (0.9/point). At 50% the score drops to ~64 ("outdoor OK", not
    # "best"); at 100% it drops to ~19 ("indoor mandatory").
    score -= max(0, m["precip_prob"] - 10) * 0.9      # rain probability
    score -= max(0, m["humidity"] - 60) * 0.6         # humidity
    wind = m["wind_ms"]
    if wind < 1.0:
        score -= 10                                    # still air never dries
    elif wind <= 6.0:
        score += 5                                     # drying breeze
    if m["temp_c"] < 5:
        score -= 5                                     # cold slows drying

    score = max(0, min(100, round(score)))
    # Hard caps: rain probability overrides everything else. Without these,
    # 50% rain still scored high enough for "best outdoor drying".
    if m["precip_prob"] >= 50:
        score = min(score, 29)   # forces "indoor mandatory"
    elif m["precip_prob"] >= 30:
        score = min(score, 49)   # at most "indoor recommended"
    # Verdicts are Japanese by design: this agent serves Japanese users.
    if score >= 70:
        verdict = "外干しベスト"
    elif score >= 50:
        verdict = "外干しOK"
    elif score >= 30:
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
