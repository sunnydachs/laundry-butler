"""watcher本体: 2ソース取得→正規化→比較→指数→LLMで1行→runs.jsonlに記録。

全部が invoke_agent スパンの子としてトレースされる。
ソースの障害はツマミ(backoff/retries)に従ってリトライし、尽きたら
「1ソース欠損」を記録して続行（両方死んだら ValueError＝実障害）。
"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from laundry_butler import index, llm, sources, tracing


def _fetch_with_retry(fetch, label: str, knobs: dict, errors: list):
    """knobsの回数だけリトライ。失敗記録は errors に積む（トレースの実障害）。"""
    attempts = 1 + knobs["max_retries"]
    for i in range(attempts):
        try:
            with tracing.tool_span(label) as span:
                out = fetch()
                span.set_attribute("tool.ok", True)
                return out
        except Exception as e:
            errors.append(f"{label}: attempt {i + 1}/{attempts} {type(e).__name__}")
            if i == attempts - 1:
                break
            time.sleep(knobs["backoff_s"] * (i + 1))
    return None


def run_once(lat: float, lon: float, knobs: dict, runs_path: Path,
             now_iso: str | None = None, llm_fn=llm.chat,
             fetch_om=None, fetch_met=None) -> dict:
    """fetch_om/fetch_met はテスト注入用（既定は実ソース）。"""
    now = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()
    errors: list = []
    fetch_om = fetch_om or (lambda: sources.fetch_open_meteo(lat, lon, now))
    fetch_met = fetch_met or (lambda: sources.fetch_met(lat, lon, now))

    with tracing.agent_span():
        om = _fetch_with_retry(fetch_om, "open_meteo", knobs, errors)
        met = _fetch_with_retry(fetch_met, "met_norway", knobs, errors)

        rec = {
            "ts": now,
            "lat": lat, "lon": lon,
            "open_meteo": om, "met_norway": met,
            "errors": errors,
        }

        # 指数（両ソースそれぞれ）と一致判定。片方欠けでももう一方で判定は出せる。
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

        # LLMで朝の一言（1回呼び・トークンを記録・本文はトレースに残さない）。
        # 空応答（reasoningで予算消滅）は実障害として検知し1回だけ再試行する。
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
                errors.append(f"llm: empty content (finish={out['finish']}, "
                              f"out_tokens={out['output_tokens']}, attempt {attempt})")
        rec["message"] = (out["content"] or "").strip() or None
        rec["llm"] = {"model": out["model"],
                      "input_tokens": out["input_tokens"],
                      "output_tokens": out["output_tokens"],
                      "finish": out["finish"]}

    rec["wall_ms"] = round((time.monotonic() - t0) * 1000)
    with open(runs_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec
