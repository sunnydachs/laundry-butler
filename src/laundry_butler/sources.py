"""天気ソース2種（鍵なし・無料）。正規化して同一形式で返す。

A: Open-Meteo forecast API   (https://api.open-meteo.com/v1/forecast)
B: MET Norway Locationforecast 2.0 (https://api.met.no/weatherapi/locationforecast/2.0/status)
   - User-Agent に連絡先が必須（無いと403）

出力の正規化形（index.py の入力）:
    {"precip_prob": float|None(0-100), "humidity": float|None,
     "wind_ms": float|None, "temp_c": float|None}
「次の8時間」の窓で集計: 降水確率=最大値, その他=平均値。
窓内が全て欠けたらその指標は None → index.compute_index が ValueError
（= 実障害としてトレースに残る。黙って0にしない）。
"""

import json
import urllib.request
from datetime import datetime, timezone


def _t(s: str) -> datetime:
    """ISO文字列をdatetimeへ。書式混在(T10:00 / T10:00:00Z)を吸収し、naiveはUTC扱い。"""
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt

OPEN_METEO_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&hourly=temperature_2m,relative_humidity_2m,precipitation_probability,wind_speed_10m"
    "&forecast_days=1"
    # 正規化: MET(m/s・UTC)と揃える。デフォルトはkm/h・現地時刻で、混ぜると比較が壊れる
    "&wind_speed_unit=ms&timezone=UTC"
)
MET_URL = (
    "https://api.met.no/weatherapi/locationforecast/2.0/compact"
    "?lat={lat}&lon={lon}"
)
# MET利用規約: 連絡先つきUA必須
USER_AGENT = "laundry-butler/0.1 (github.com/sunnydachs/laundry-butler; contact: sunnydachs)"
WINDOW_HOURS = 8


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _window(entries, now_iso, n=WINDOW_HOURS):
    """[{time, ...}] から now 以降 n 件を返す（datetime比較・書式混在OK）。"""
    now = _t(now_iso)
    return [e for e in entries if _t(e["time"]) >= now][:n]


def parse_open_meteo(data: dict, now_iso: str) -> dict:
    h = data["hourly"]
    rows = _window(
        [{"time": t,
          "temp_c": data["hourly"]["temperature_2m"][i],
          "humidity": h["relative_humidity_2m"][i],
          "precip_prob": h["precipitation_probability"][i],
          "wind_ms": h["wind_speed_10m"][i]}
         for i, t in enumerate(h["time"])],
        now_iso,
    )
    if not rows:
        raise ValueError("open-meteo: no forecast rows in window")
    return {
        "precip_prob": max((r["precip_prob"] for r in rows if r["precip_prob"] is not None), default=None),
        "humidity": _mean([r["humidity"] for r in rows]),
        "wind_ms": _mean([r["wind_ms"] for r in rows]),
        "temp_c": _mean([r["temp_c"] for r in rows]),
    }


# METは降水「確率」でなくmm量を返し、確率は晴れ時には欠ける。
# 欠けている場合は固定換算で rain-risk(%) にする。換算式は記事で明示する（定義公開）。
MET_MM_FULL = 0.5  # 0.5mm/h で100%とみなす


def _met_prob(details: dict) -> float | None:
    prob = details.get("precipitation_probability")
    if prob is not None:
        return prob
    amt = details.get("precipitation_amount")
    if amt is None:
        return None
    return round(min(100.0, amt / MET_MM_FULL * 100.0), 1)


def parse_met(data: dict, now_iso: str) -> dict:
    ts = data["properties"]["timeseries"]
    rows = _window(
        [{"time": e["time"],
          "temp_c": e["data"]["instant"]["details"].get("air_temperature"),
          "humidity": e["data"]["instant"]["details"].get("relative_humidity"),
          "wind_ms": e["data"]["instant"]["details"].get("wind_speed"),
          "precip_prob": _met_prob((e["data"].get("next_1_hours") or e["data"].get("next_6_hours") or {})
                                   .get("details", {}))}
         for e in ts],
        now_iso,
    )
    if not rows:
        raise ValueError("met-norway: no forecast rows in window")
    return {
        "precip_prob": max((r["precip_prob"] for r in rows if r["precip_prob"] is not None), default=None),
        "humidity": _mean([r["humidity"] for r in rows]),
        "wind_ms": _mean([r["wind_ms"] for r in rows]),
        "temp_c": _mean([r["temp_c"] for r in rows]),
    }


def _get_json(url: str, timeout: float = 15.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def fetch_open_meteo(lat: float, lon: float, now_iso: str, timeout: float = 15.0,
                     hours: int = WINDOW_HOURS) -> dict:
    data = _get_json(OPEN_METEO_URL.format(lat=lat, lon=lon), timeout)
    h = data["hourly"]
    rows = _window(
        [{"time": t,
          "temp_c": h["temperature_2m"][i],
          "humidity": h["relative_humidity_2m"][i],
          "precip_prob": h["precipitation_probability"][i],
          "wind_ms": h["wind_speed_10m"][i]}
         for i, t in enumerate(h["time"])],
        now_iso, n=hours,
    )
    if not rows:
        raise ValueError("open-meteo: no forecast rows in window")
    return {
        "precip_prob": max((r["precip_prob"] for r in rows if r["precip_prob"] is not None), default=None),
        "humidity": _mean([r["humidity"] for r in rows]),
        "wind_ms": _mean([r["wind_ms"] for r in rows]),
        "temp_c": _mean([r["temp_c"] for r in rows]),
    }


def fetch_met(lat: float, lon: float, now_iso: str, timeout: float = 15.0,
              hours: int = WINDOW_HOURS) -> dict:
    data = _get_json(MET_URL.format(lat=lat, lon=lon), timeout)
    ts = data["properties"]["timeseries"]
    rows = _window(
        [{"time": e["time"],
          "temp_c": e["data"]["instant"]["details"].get("air_temperature"),
          "humidity": e["data"]["instant"]["details"].get("relative_humidity"),
          "wind_ms": e["data"]["instant"]["details"].get("wind_speed"),
          "precip_prob": _met_prob((e["data"].get("next_1_hours") or e["data"].get("next_6_hours") or {})
                                   .get("details", {}))}
         for e in ts],
        now_iso, n=hours,
    )
    if not rows:
        raise ValueError("met-norway: no forecast rows in window")
    return {
        "precip_prob": max((r["precip_prob"] for r in rows if r["precip_prob"] is not None), default=None),
        "humidity": _mean([r["humidity"] for r in rows]),
        "wind_ms": _mean([r["wind_ms"] for r in rows]),
        "temp_c": _mean([r["temp_c"] for r in rows]),
    }
