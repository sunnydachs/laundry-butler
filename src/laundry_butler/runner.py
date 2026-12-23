"""watcher本体: 2ソース取得→正規化→比較→指数→LLMで1行→runs.jsonlに記録。

全部が invoke_agent スパンの子としてトレースされる。
ソースの障害はツマミ(backoff/retries)に従ってリトライし、尽きたら
「1ソース欠損」を記録して続行（両方死んだら ValueError＝実障害）。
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

# Sentry Crons: 「毎朝の実行が失敗した・走らなかった」を検知するmonitor設定。
# 実際の定期実行(スケジューラ)は後日。monitorは最初のcheck-inで自動作成される。
MONITOR_SLUG = "laundry-daily"
MONITOR_CONFIG = {
    "schedule": {"type": "crontab", "value": "30 9 * * *"},
    "timezone": "Asia/Tokyo",
    "checkin_margin": 30,
    "max_runtime": 300,
    "failure_issue_threshold": 2,
}


def _current_trace_id() -> str | None:
    """現在のトレースID（agentスパン内で呼ぶ）。トレース外ではNone。

    get_traceparent()は "trace_id-span_id" 形式を返す（実測: [1]はスパンIDだった）。
    """
    tp = sentry_sdk.get_traceparent()
    return tp.split("-")[0] if tp else None


def _fetch_with_retry(fetch, label: str, knobs: dict, errors: list):
    """knobsの回数だけリトライ。失敗記録は errors に積み、WARNINGログにも出す。"""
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
                # 最終失敗はSentryのIssueにする（fixerが読める唯一の経路。
                # スパンのerror.typeだけではIssueにならない）
                sentry_sdk.capture_exception(e)
                break
            time.sleep(knobs["backoff_s"] * (i + 1))
    return None


def run_once(lat: float, lon: float, knobs: dict, runs_path: Path,
             now_iso: str | None = None, llm_fn=llm.chat,
             fetch_om=None, fetch_met=None, window_hours: int = 8) -> dict:
    """fetch_om/fetch_met はテスト注入用（既定は実ソース）。

    window_hours: 検証対象の予報窓。短くすると判定がその分だけ早く返る
    （短サイクル運用。recに保存され、verifyはこの値を使う）。
    """
    # Conversations: 同じ場所の毎日の実行を1つの会話として集約。
    # IDは英数字とハイフン/アンダースコアのみ（docsの形式制約。ドットは不可）
    tracing.set_conversation(f"laundry_{abs(lat):.0f}_{abs(lon):.0f}")
    # Crons: 開始〜終了を自動記録（例外はerror、正常returnはok）
    with sentry_monitor(monitor_slug=MONITOR_SLUG, monitor_config=MONITOR_CONFIG):
        return _run_body(lat, lon, knobs, runs_path, now_iso, llm_fn,
                         fetch_om, fetch_met, window_hours)


def _run_body(lat, lon, knobs, runs_path, now_iso, llm_fn, fetch_om, fetch_met,
              window_hours: int) -> dict:
    now = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()
    errors: list = []
    fetch_om = fetch_om or (lambda: sources.fetch_open_meteo(lat, lon, now, hours=window_hours))
    fetch_met = fetch_met or (lambda: sources.fetch_met(lat, lon, now, hours=window_hours))

    with tracing.agent_span():
        om = _fetch_with_retry(fetch_om, "open_meteo", knobs, errors)
        met = _fetch_with_retry(fetch_met, "met_norway", knobs, errors)

        # trace_idはagentスパンの中で取る（3.xのspans-onlyモードでは
        # トップレベルスパンが各自トレースを持つ。スパン外で取ると別IDになる）
        rec = {
            "ts": now,
            "lat": lat, "lon": lon,
            "window_hours": window_hours,
            "open_meteo": om, "met_norway": met,
            "errors": errors,
            "trace_id": _current_trace_id(),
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
                msg = (f"llm: empty content (finish={out['finish']}, "
                       f"out_tokens={out['output_tokens']}, attempt {attempt})")
                errors.append(msg)
                logger.warning("llm empty content: %s", msg)
            # Conversations表示用に本文を記録（天気データのみ・PII無し）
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
