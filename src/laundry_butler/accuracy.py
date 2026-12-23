"""的中判定: 予報(2ソース) vs 実測(Open-Meteo past_days) を同じ正規化で比較。

「実測」の定義（記事に明記）: Open-Meteoの再解析値。地上の観測値ではない。
判定は2ソースの予報値を同じ8時間窓・同じ正規化で実測と比較する。
降水量の実測はmm量で来るため、既存の固定換算（0.5mm/h=100%）で確率化する。
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from laundry_butler import sources

WINDOW_HOURS = 8
ACTUAL_MM_FULL = 0.5  # 0.5mm/h で100%（MET換算と同じ定義・記事で明示）
TIE_EPS = 0.1         # 平均誤差の差がこれ未満なら引き分け
METRICS = ("temp_c", "humidity", "wind_ms", "precip_prob")

ACTUAL_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&hourly=temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m"
    "&past_days=2&forecast_days=1"
    "&wind_speed_unit=ms&timezone=UTC"
)


def _actual_prob(mm) -> float | None:
    if mm is None:
        return None
    return round(min(100.0, mm / ACTUAL_MM_FULL * 100.0), 1)


def fetch_actual(lat: float, lon: float, start_iso: str,
                 hours: int = WINDOW_HOURS, timeout: float = 15.0) -> dict:
    """start時点からhours時間の実測を、予報と同じ正規化形式で返す。"""
    data = sources._get_json(ACTUAL_URL.format(lat=lat, lon=lon), timeout)
    h = data["hourly"]
    rows = sources._window(
        [{"time": t,
          "temp_c": h["temperature_2m"][i],
          "humidity": h["relative_humidity_2m"][i],
          "wind_ms": h["wind_speed_10m"][i],
          "precip_prob": _actual_prob(h["precipitation"][i])}
         for i, t in enumerate(h["time"])],
        start_iso,
    )
    if len(rows) < hours:
        raise ValueError(f"actual window incomplete: {len(rows)}/{hours}")
    rows = rows[:hours]
    return {
        "precip_prob": max((r["precip_prob"] for r in rows if r["precip_prob"] is not None), default=None),
        "humidity": sources._mean([r["humidity"] for r in rows]),
        "wind_ms": sources._mean([r["wind_ms"] for r in rows]),
        "temp_c": sources._mean([r["temp_c"] for r in rows]),
    }


def compare_to_actual(forecast: dict, actual: dict) -> dict:
    """1ソースの予報誤差。欠けた組はスキップ（黙って0にしない）。"""
    errs = {}
    for k in METRICS:
        f, a = forecast.get(k), actual.get(k)
        if f is None or a is None:
            continue
        errs[k] = round(abs(f - a), 2)
    vals = list(errs.values())
    return {"errors": errs, "mean": round(sum(vals) / len(vals), 2) if vals else None}


def judge(om: dict | None, met: dict | None) -> str | None:
    """どちらのソースが実測に近いか。判定できない場合はNone。"""
    if om and om.get("mean") is not None and met and met.get("mean") is not None:
        if abs(om["mean"] - met["mean"]) < TIE_EPS:
            return "tie"
        return "open_meteo" if om["mean"] < met["mean"] else "met_norway"
    if om and om.get("mean") is not None:
        return "open_meteo"
    if met and met.get("mean") is not None:
        return "met_norway"
    return None


def window_elapsed(ts_iso: str, hours: int = WINDOW_HOURS, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    start = sources._t(ts_iso)
    return now >= start + timedelta(hours=hours)


def verify_run(rec: dict, lat: float, lon: float,
               fetch_actual_fn=fetch_actual) -> dict | None:
    """runs.jsonlの1行を検証。窓が未経過ならNone。

    窓の長さはそのrun自身が記録した window_hours（短サイクル運用対応）。
    """
    wh = rec.get("window_hours", WINDOW_HOURS)
    if not window_elapsed(rec["ts"], hours=wh):
        return None
    actual = fetch_actual_fn(lat, lon, rec["ts"], hours=wh)
    out = {"ts": rec["ts"], "window_hours": wh, "errors": {}, "verdict": None}
    for key in ("open_meteo", "met_norway"):
        fc = rec.get(key)
        if fc:
            out["errors"][key] = compare_to_actual(fc, actual)
    out["verdict"] = judge(out["errors"].get("open_meteo"), out["errors"].get("met_norway"))
    out["actual"] = actual
    return out


def verify_file(runs_path: Path, out_path: Path, lat: float, lon: float,
                fetch_actual_fn=fetch_actual) -> list[dict]:
    """runs.jsonlの未検証・窓経過行を全て検証してaccuracy.jsonlに追記（冪等）。"""
    done = set()
    if out_path.exists():
        for line in out_path.read_text().splitlines():
            if line.strip():
                done.add(json.loads(line)["ts"])
    results = []
    for line in runs_path.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec["ts"] in done or not window_elapsed(rec["ts"],
                                                   hours=rec.get("window_hours", WINDOW_HOURS)):
            continue
        out = verify_run(rec, lat, lon, fetch_actual_fn)
        if out is None:
            continue
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(out, ensure_ascii=False) + "\n")
        results.append(out)
    return results
