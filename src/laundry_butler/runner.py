"""The watcher: fetch two sources -> normalize -> compare -> index -> LLM
one-liner -> append runs.jsonl.

Everything runs as children of the invoke_agent span. Source failures retry
according to the knobs (backoff/retries); when retries are exhausted, the
source is recorded as "missing" and the run continues (both sources failing
raises ValueError = a real incident).
"""

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import sentry_sdk
from sentry_sdk import monitor as sentry_monitor

from laundry_butler import index, llm, sources, tracing

logger = logging.getLogger("laundry_butler")

# Sentry Crons: detects "the daily run failed" or "never ran at all".
# The actual scheduler is a later step; the monitor is auto-created on
# the first check-in.
MONITOR_SLUG = "laundry-daily"
MONITOR_CONFIG = {
    "schedule": {"type": "crontab", "value": "30 9 * * *"},
    "timezone": "Asia/Tokyo",
    "checkin_margin": 30,
    "max_runtime": 300,
    "failure_issue_threshold": 2,
}


def _current_trace_id() -> str | None:
    """Current trace id (call INSIDE the agent span). None outside a trace.

    get_traceparent() returns "trace_id-span_id" (measured: [1] is the
    span id, not the trace id).
    """
    tp = sentry_sdk.get_traceparent()
    return tp.split("-")[0] if tp else None


# Process-level forecast cache keyed by (source, lat, lon). Lives across
# runs within one process invocation, so `fix` re-runs can hit cached data.
_fetch_cache = {}  # {(source, lat, lon): (monotonic_ts, data)}


def _cached(fetch_fn, label: str, lat: float, lon: float, cache_ttl_s: float):
    """Return cached data when fresh, else call fetch_fn and cache it."""
    if cache_ttl_s <= 0:
        return fetch_fn()
    now = time.monotonic()
    key = (label, lat, lon)
    if key in _fetch_cache and now - _fetch_cache[key][0] < cache_ttl_s:
        return _fetch_cache[key][1]
    data = fetch_fn()
    _fetch_cache[key] = (now, data)
    return data


def _fetch_with_retry(fetch, label: str, knobs: dict, errors: list):
    """Retry up to the knob count. Failures accumulate in errors and emit a WARNING log."""
    attempts = 1 + knobs["max_retries"]
    for i in range(attempts):
        try:
            with tracing.tool_span(label) as span:
                out = fetch()
                span.set_attribute("tool.ok", True)
                return out
        except Exception as e:
            msg = f"{label}: attempt {i + 1}/{attempts} {type(e).__name__}"
            errors.append(msg)
            logger.warning("source fetch failed: %s", msg)
            if i == attempts - 1:
                # Promote the final failure to a Sentry Issue (the only path
                # the fixer can read; a span's error.type alone never
                # becomes an Issue).
                sentry_sdk.capture_exception(e)
                break
            time.sleep(knobs["backoff_s"] * (i + 1))
    return None


def run_once(lat: float, lon: float, knobs: dict, runs_path: Path,
             now_iso: str | None = None, llm_fn=llm.chat,
             fetch_om=None, fetch_met=None, window_hours: int = 8) -> dict:
    """fetch_om/fetch_met are test-injection points (default: real sources).

    window_hours: the forecast verification window. Shorter windows return
    verdicts sooner (short-cycle operation); stored per run and used by verify.
    """
    # Conversations: group daily runs at the same location into one conversation.
    # IDs are alphanumeric + hyphens/underscores only (docs constraint; no dots).
    tracing.set_conversation(f"laundry_{abs(lat):.0f}_{abs(lon):.0f}")
    # Crons: start-to-finish recorded automatically (error on exception, ok on return)
    with sentry_monitor(monitor_slug=MONITOR_SLUG, monitor_config=MONITOR_CONFIG):
        return _run_body(lat, lon, knobs, runs_path, now_iso, llm_fn,
                         fetch_om, fetch_met, window_hours)


def _run_body(lat, lon, knobs, runs_path, now_iso, llm_fn, fetch_om, fetch_met,
              window_hours: int) -> dict:
    now = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()
    errors: list = []
    fetch_om = fetch_om or (lambda: _cached(
        lambda: sources.fetch_open_meteo(lat, lon, now, hours=window_hours),
        "open_meteo", lat, lon, knobs["cache_ttl_s"]))
    fetch_met = fetch_met or (lambda: _cached(
        lambda: sources.fetch_met(lat, lon, now, hours=window_hours),
        "met_norway", lat, lon, knobs["cache_ttl_s"]))

    with tracing.agent_span():
        om = _fetch_with_retry(fetch_om, "open_meteo", knobs, errors)
        met = _fetch_with_retry(fetch_met, "met_norway", knobs, errors)

        # Capture trace_id INSIDE the agent span: in SDK 3.x spans-only mode
        # every top-level span owns its own trace, so reading it after the
        # span exits yields a different id (measured).
        rec = {
            "ts": now,
            "lat": lat, "lon": lon,
            "window_hours": window_hours,
            "open_meteo": om, "met_norway": met,
            "errors": errors,
            "trace_id": _current_trace_id(),
        }

        # Index per source + agreement check. One source missing still
        # allows a verdict from the other.
        if om:
            rec["index_open_meteo"] = index.compute_index(om)
        if met:
            rec["index_met_norway"] = index.compute_index(met)
        if om and met:
            rec["comparison"] = index.compare_sources(om, met)
        chosen = rec.get("index_open_meteo") or rec.get("index_met_norway")
        if not chosen:
            raise ValueError("all weather sources failed")
        rec["index"] = chosen

        # LLM one-liner (single call; tokens recorded; bodies not in the trace
        # except via set_messages below). Empty responses (reasoning budget
        # exhaustion) are detected as real incidents and retried once.
        brief = {
            "index": chosen,
            "sources": {k: rec.get(k) for k in ("open_meteo", "met_norway")},
            "comparison": rec.get("comparison"),
            "source_errors": errors,
        }
        prompt = json.dumps(brief, ensure_ascii=False)
        out = None
        with tracing.chat_span(llm.MODEL) as span:
            for attempt in (1, 2):
                out = llm_fn(prompt)
                tracing.set_usage(span, out["input_tokens"], out["output_tokens"],
                                  out["model"], out["finish"])
                if (out["content"] or "").strip():
                    break
                msg = (f"llm: empty content (finish={out['finish']}, "
                       f"out_tokens={out['output_tokens']}, attempt {attempt})")
                errors.append(msg)
                logger.warning("llm empty content: %s", msg)
            # Record bodies for the Conversations view (weather data only, no PII)
            tracing.set_messages(span, llm.SYSTEM, prompt, out["content"] or "")
        rec["message"] = (out["content"] or "").strip() or None
        rec["llm"] = {"model": out["model"],
                      "input_tokens": out["input_tokens"],
                      "output_tokens": out["output_tokens"],
                      "finish": out["finish"]}

    rec["wall_ms"] = round((time.monotonic() - t0) * 1000)
    with open(runs_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec
