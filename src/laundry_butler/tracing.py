"""Sentry初期化と手動AIスパン（SDK 3.x の Manual Instrumentation 仕様に準拠）。

スパン階層:
    invoke_agent Laundry Butler  (gen_ai.invoke_agent)
      ├── execute_tool open_meteo  (gen_ai.execute_tool)
      ├── execute_tool met_norway  (gen_ai.execute_tool)
      └── chat z-ai/glm-5.3-flash  (gen_ai.chat)

プライバシー: プロンプト本文やLLM出力は属性に入れない（外部LLMに送る値を
トレースにも残さない）。記録するのはモデル名・トークン数・finish理由・遅延。
"""

import json
import os

import sentry_sdk

RELEASE = "laundry-butler@0.1.0"
AGENT_NAME = "Laundry Butler"


def init_sentry(dsn: str | None = None, environment: str = "local") -> bool:
    """DSNがあれば初期化する。無ければ無効のまま（テストはネットワークなしで通る）。"""
    dsn = dsn or os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=RELEASE,
        traces_sample_rate=1.0,  # 検証中は全量。運用では下げる（記事で明示）
        # 3.xのプライバシー制御: 自動計測が本文を送らないようにする。
        # 手動スパンはSDKがフィルタしないため、こちらでは本文を属性に入れない方針。
        data_collection={"gen_ai": {"inputs": False, "outputs": False}},
    )
    return True


def tool_span(tool_name: str):
    """execute_tool スパン。失敗時は error.type を記録してから例外を再送出。"""
    return _span(
        name=f"execute_tool {tool_name}",
        attrs={
            "sentry.op": "gen_ai.execute_tool",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": tool_name,
            "gen_ai.agent.name": AGENT_NAME,
        },
    )


def chat_span(model: str, provider: str = "nim"):
    return _span(
        name=f"chat {model}",
        attrs={
            "sentry.op": "gen_ai.chat",
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": model,
            "gen_ai.provider.name": provider,
            "gen_ai.agent.name": AGENT_NAME,
        },
    )


def agent_span():
    return _span(
        name=f"invoke_agent {AGENT_NAME}",
        attrs={
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": AGENT_NAME,
        },
    )


class _span:
    """小さなラッパー: 開始時に属性、失敗時に error.type を付けて再送出。"""

    def __init__(self, name: str, attrs: dict):
        self._name, self._attrs = name, attrs

    def __enter__(self):
        self._s = sentry_sdk.start_span(name=self._name, attributes=dict(self._attrs))
        return self._s

    def __exit__(self, exc_type, exc, tb):
        if exc is not None:
            self._s.set_attribute("error.type", type(exc).__name__)
        self._s.__exit__(exc_type, exc, tb)
        return False


def set_usage(span, input_tokens: int, output_tokens: int, response_model: str, finish: str):
    span.set_attribute("gen_ai.response.model", response_model)
    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
    span.set_attribute("gen_ai.response.finish_reasons", json.dumps([finish]))
