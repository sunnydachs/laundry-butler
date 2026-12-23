"""洗濯指数の決定的計算。LLMは使わない（テスト可能・トレースの「答え」側）。

入力は正規化済みの気象指標:
    {"precip_prob": 0-100, "humidity": 0-100, "wind_ms": float, "temp_c": float}
欠けは黙ってデフォルト化しない（ValueError）。ソース側の欠損は sources.py で
集約し、最終的に欠けていたら「実障害」として扱う。
"""

REQUIRED = ("precip_prob", "humidity", "wind_ms", "temp_c")

# ソース間の「意見の一致」判定に使う許容差
AGREE_TOLERANCE = {"precip_prob": 10, "humidity": 10, "wind_ms": 1.5, "temp_c": 2.0}


def compute_index(m: dict) -> dict:
    """指標 → {"score": 0-100, "verdict": str}。決定的・依存なし。"""
    for k in REQUIRED:
        if k not in m or m[k] is None:
            raise ValueError(f"missing metric: {k}")

    score = 100.0
    score -= max(0, m["precip_prob"] - 20) * 0.8      # 降水確率
    score -= max(0, m["humidity"] - 60) * 0.6         # 湿度
    wind = m["wind_ms"]
    if wind < 1.0:
        score -= 10                                    # 無風では乾かない
    elif wind <= 6.0:
        score += 5                                     # 乾く風
    if m["temp_c"] < 5:
        score -= 5                                     # 寒さは乾きが遅い

    score = max(0, min(100, round(score)))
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
    """2ソースの正規化指標を比較。{"agreement": bool, "max_diff": {...}}。"""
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
