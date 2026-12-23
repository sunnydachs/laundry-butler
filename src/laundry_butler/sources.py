"""Two keyless weather sources, normalized to one schema.

A: Open-Meteo forecast API   (https://api.open-meteo.com/v1/forecast)
B: MET Norway Locationforecast 2.0 (https://api.met.no/weatherapi/locationforecast/2.0/status)
   - User-Agent with contact info is mandatory (403 without it)

Normalized output (the input schema for index.py):
    {"precip_prob": float|None(0-100), "humidity": float|None,
     "wind_ms": float|None, "temp_c": float|None}
Aggregated over the "next 8 hours" window: rain probability = max,
everything else = mean. If every value in the window is missing, the
metric is None -> index.compute_index raises ValueError (= a real
incident recorded in the trace, never silently zeroed).
"""

import json
import urllib.request
from datetime import datetime, timezone


def _t(s: str) -> datetime:
    """Parse ISO strings; absorbs format mixing (T10:00 vs T10:00:00Z)."""
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt

OPEN_METEO_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&hourly=temperature_2m,relative_humidity_2m,precipitation_probability,wind_speed_10m"
    "&forecast_days=1"
    # Normalize: match MET (m/s, UTC). Defaults are km/h and local time,
    # which silently breaks cross-source comparison.
    "&wind_speed_unit=ms&timezone=UTC"
)
MET_URL = (
    "https://api.met.no/weatherapi/locationforecast/2.0/compact"
    "?lat={lat}&lon={lon}"
)
# MET terms of service: contact-bearing User-Agent required
USER_AGENT = "laundry-butler/0.1 (github.com/sunnydachs/laundry-butler; contact: sunnydachs)"
WINDOW_HOURS = 8


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 1) if xs else None


def _window(entries, now_iso, n=WINDOW_HOURS):
    """Return the first n entries at or after now (datetime comparison)."""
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


# MET returns precipitation as mm amounts, not probabilities, and omits
# the probability entirely in dry conditions. When missing, derive a
# rain-risk percentage with a fixed mapping (disclosed in the article).
MET_MM_FULL = 0.5  # 0.5 mm/h counts as 100%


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
