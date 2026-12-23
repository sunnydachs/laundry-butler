"""Sentry initialization and manual AI spans (SDK 3.x Manual Instrumentation).

Span hierarchy:
    invoke_agent Laundry Butler  (gen_ai.invoke_agent)
      ├── execute_tool open_meteo  (gen_ai.execute_tool)
      ├── execute_tool met_norway  (gen_ai.execute_tool)
      └── chat z-ai/glm-5.3-flash  (gen_ai.chat)

Privacy: by default, prompt bodies and LLM output are NOT recorded as
attributes. What IS always recorded: model name, token counts, finish
reason, latency. set_messages() opts in to recording bodies for the
Conversations view — allowed here because this agent's prompts contain
only weather data, never user input. Revisit if that changes.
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
    """Checklist recommendation: SENTRY_RELEASE > git SHA > fixed version."""
    env = os.environ.get("SENTRY_RELEASE")
    if env:
        return env
    sha = _git_sha()
    return f"laundry-butler@{sha}" if sha else "laundry-butler@0.1.0"


def init_sentry(dsn: str | None = None, environment: str = "local") -> bool:
    """Initialize if a DSN is available; stay disabled otherwise (tests run offline)."""
    dsn = dsn or os.environ.get("SENTRY_DSN")
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=resolve_release(),
        traces_sample_rate=1.0,  # full sampling during development; lower in prod
        # SDK 3.x privacy control: stop auto-instrumentation from sending bodies.
        # Manual spans are not filtered by the SDK, so this module's policy is
        # to never put bodies into attributes in the first place.
        data_collection={"gen_ai": {"inputs": False, "outputs": False}},
        # Send WARNING+ logs next to the errors they belong to (setup checklist)
        integrations=[LoggingIntegration(level=logging.WARNING,
                                         event_level=logging.ERROR)],
        _experiments={"agent_setup_complete": True},  # checklist done
    )
    return True


def set_conversation(conversation_id: str) -> None:
    """Conversations: group daily runs into one conversation (challenge bonus)."""
    try:
        from sentry_sdk.ai.utils import set_conversation_id
        set_conversation_id(conversation_id)
    except ImportError:
        pass  # not available on older SDKs; harmless to skip


def tool_span(tool_name: str):
    """execute_tool span. On failure, records error.type then re-raises."""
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
    """Small wrapper: set attributes on start, error.type on failure."""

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
    """Record message bodies for Conversations (SDK 3.x Manual Instrumentation).

    Privacy decision: this agent's prompt contains only weather data and no
    user information, so bodies are sent. Revisit if user input is ever added.
    """
    span.set_attribute("gen_ai.system_instructions", system)
    span.set_attribute("gen_ai.input.messages", json.dumps(
        [{"role": "user", "parts": [{"type": "text", "content": user_prompt}]}],
        ensure_ascii=False))
    span.set_attribute("gen_ai.output.messages", json.dumps(
        [{"role": "assistant", "parts": [{"type": "text", "content": output}]}],
        ensure_ascii=False))
