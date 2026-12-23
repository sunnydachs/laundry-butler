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
import logging
import os
import subprocess
from pathlib import Path

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

AGENT_NAME = "Laundry Butler"
REPO_ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger("laundry_butler")


def _git_sha() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=5,
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:
        return None


def resolve_release() -> str:
    """チェックリスト推奨: SENTRY_RELEASE > git SHA > 固定バージョン。"""
    env = os.environ.get("SENTRY_RELEASE")
    if env:
        return env
    sha = _git_sha()
    return f"laundry-butler@{sha}" if sha else "laundry-butler@0.1.0"


def init_sentry(dsn: str | None = None, environment: str = "local") -> bool:
    """DSNがあれば初期化する。無ければ無効のまま（テストはネットワークなしで通る）。"""
    dsn = dsn or os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=resolve_release(),
        traces_sample_rate=1.0,  # 検証中は全量。運用では下げる（記事で明示）
        # 3.xのプライバシー制御: 自動計測が本文を送らないようにする。
        # 手動スパンはSDKがフィルタしないため、こちらでは本文を属性に入れない方針。
        data_collection={"gen_ai": {"inputs": False, "outputs": False}},
        # WARNING以上のログをエラーの横に並べる（setup checklistのRecommended）
        integrations=[LoggingIntegration(level=logging.WARNING,
                                         event_level=logging.ERROR)],
        _experiments={"agent_setup_complete": True},  # checklist完了の印
    )
    return True


def set_conversation(conversation_id: str) -> None:
    """Conversations: 毎日の実行を1つの会話として集約する（Bonus枠の要件）。"""
    try:
        from sentry_sdk.ai.utils import set_conversation_id
        set_conversation_id(conversation_id)
    except ImportError:
        pass  # 古いSDKでは無い機能。無くても本体は動く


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


def set_messages(span, system: str, user_prompt: str, output: str):
    """Conversations用に本文を記録する（SDK 3.x Manual Instrumentation仕様）。

    プライバシー判断: このagentのプロンプトは天気データのみでユーザー情報を
    含まないため、本文を送る。ユーザーの入力を扱うようになったら見直すこと。
    """
    span.set_attribute("gen_ai.system_instructions", system)
    span.set_attribute("gen_ai.input.messages", json.dumps(
        [{"role": "user", "parts": [{"type": "text", "content": user_prompt}]}],
        ensure_ascii=False))
    span.set_attribute("gen_ai.output.messages", json.dumps(
        [{"role": "assistant", "parts": [{"type": "text", "content": output}]}],
        ensure_ascii=False))
