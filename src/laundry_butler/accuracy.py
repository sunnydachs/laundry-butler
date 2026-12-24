"""Accuracy verdicts: forecasts (2 sources) vs actuals (Open-Meteo past_days),
compared under the same normalization.

Definition of "actuals" (disclosed in the article): Open-Meteo's own
past-days model output (the same forecast API called with past_days=2),
not ground-station observations - this may favor Open-Meteo. Both sources'
forecasts are compared against the same window under the same
normalization. The mean error mixes units (temp C, humidity %, wind m/s,
precip %): it is a rough tiebreak, not a calibrated score. Actual
precipitation arrives as mm amounts, so it is converted to probability with
the same fixed mapping used for MET forecasts (0.5 mm/h = 100%).
"""

import json
import sentry_sdk
from datetime import datetime, timedelta, timezone
from pathlib import Path

from laundry_butler import sources

WINDOW_HOURS = 8
ACTUAL_MM_FULL = 0.5  # 0.5 mm/h = 100% (same definition as the MET mapping)
TIE_EPS = 0.1         # mean-error difference below this counts as a tie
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
    """Actuals for `hours` from start, in the same normalized shape as forecasts."""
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
    """Per-source forecast error. Missing pairs are skipped (never zeroed)."""
    errs = {}
    for k in METRICS:
        f, a = forecast.get(k), actual.get(k)
        if f is None or a is None:
            continue
        errs[k] = round(abs(f - a), 2)
    vals = list(errs.values())
    return {"errors": errs, "mean": round(sum(vals) / len(vals), 2) if vals else None}


def judge(om: dict | None, met: dict | None) -> str | None:
    """Which source was closer to the actuals. None when undecidable."""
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


def _send_verification_to_sentry(verification: dict, trace_id: str | None):
    """Send verification result to Sentry linked to the original trace.

    Uses the trace_id as a tag so it appears connected in Sentry UI.
    """
    if not trace_id:
        return
    try:
        with sentry_sdk.new_scope() as scope:
            scope.set_tag("original_trace_id", trace_id)
            scope.set_tag("verification.window_hours", verification.get("window_hours"))
            scope.set_tag("verification.verdict", verification.get("verdict") or "undecided")
            for src in ("open_meteo", "met_norway"):
                if src in verification.get("errors", {}):
                    mean_err = verification["errors"][src].get("mean")
                    if mean_err is not None:
                        # str() is required: Sentry coerces numeric tag values to int (0.82 -> "0")
                        scope.set_tag(f"verification.{src}_mean_error", str(mean_err))
            sentry_sdk.capture_message(
                f"Forecast verification: {verification.get('verdict', 'no verdict')} "
                f"(window={verification.get('window_hours')}h)",
                level="info"
            )
    except Exception as e:
        # Log but never fail the verify command due to Sentry issues
        import logging
        logging.getLogger("laundry_butler").warning("sentry verification send failed: %s", e)


def verify_run(rec: dict, lat: float, lon: float,
               fetch_actual_fn=fetch_actual) -> dict | None:
    """Verify one runs.jsonl row. None when the window has not elapsed yet.

    The window length comes from the run's own window_hours (short-cycle
    operation).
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
    # Send to Sentry linked to the original trace
    _send_verification_to_sentry(out, rec.get("trace_id"))
    return out


def verify_file(runs_path: Path, out_path: Path, lat: float, lon: float,
                fetch_actual_fn=fetch_actual) -> list[dict]:
    """Verify all unverified, window-elapsed rows in runs.jsonl (idempotent)."""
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
