"""NVIDIA NIM (OpenAI互換) への最小LLM呼び出し。urllibのみ・鍵は環境変数。"""

import json
import os
import urllib.request

NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "z-ai/glm-5.3-flash"

SYSTEM = (
    "あなたは洗濯指数係。与えられた指数と2つの予報ソースの比較から、"
    "朝の一言を日本語40字以内で返す。記号は使わない。結論を先に言う。"
)


def chat(message: str, model: str = MODEL, timeout: float = 60.0) -> dict:
    """1回のチャット呼び出し。{"content", "input_tokens", "output_tokens", "model", "finish"} を返す。"""
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_API_KEY is not set")
    body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": message}],
        # 実測: GLM系はreasoningで予算を消し切って本文ゼロでfinish=lengthになる。
        # reasoning_effort=low＋十分な予算で回避。それでも空なら呼び出し側で検知する。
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
