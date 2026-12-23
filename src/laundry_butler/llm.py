"""Minimal LLM call to NVIDIA NIM (OpenAI-compatible). urllib only, key from env."""

import json
import os
import urllib.request

NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "z-ai/glm-5.3-flash"

# System prompt is Japanese by design: this agent serves Japanese users.
SYSTEM = (
    "あなたは洗濯指数係。与えられた指数と2つの予報ソースの比較から、"
    "朝の一言を日本語40字以内で返す。記号は使わない。結論を先に言う。"
)


def chat(message: str, model: str = MODEL, timeout: float = 60.0) -> dict:
    """One chat call. Returns {"content", "input_tokens", "output_tokens", "model", "finish"}."""
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_API_KEY is not set")
    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": message}],
        # Measured: GLM-family models spend the entire output budget on
        # reasoning and return empty content with finish_reason=length.
        # reasoning_effort=low plus a generous budget avoids this; the caller
        # still detects and retries empty responses.
        "max_tokens": 300,
        "temperature": 0.3,
        "reasoning_effort": "low",
    }
    req = urllib.request.Request(
        NIM_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json",
                 "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        data = json.loads(res.read().decode())
    choice = data["choices"][0]
    usage = data.get("usage", {})
    return {
        "content": choice["message"]["content"],
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "model": data.get("model", model),
        "finish": choice.get("finish_reason") or "unknown",
    }
