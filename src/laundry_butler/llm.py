"""Minimal LLM call with NIM primary + OpenRouter fallback. urllib only."""

import json
import os
import urllib.request

NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "z-ai/glm-5.3-flash"
OPENROUTER_MODEL = "google/gemma-4-26b-a4b-it:free"  # fallback model

# System prompt is Japanese by design: this agent serves Japanese users.
SYSTEM = (
    "あなたは洗濯指数係。与えられた指数と2つの予報ソースの比較から、"
    "朝の一言を日本語で返す。厳守ルール:\n"
    "1) 40文字以内（句読点・記号も含む）\n"
    "2) 句読点（、。）は使わない\n"
    "3) 記号（.,!?）は使わない\n"
    "4) 結論（外干し/部屋干し）を最初に言う\n"
    "例: 外干しベスト 降水確率ゼロ 両予報一致 風弱め 湿度やや差あり\n"
    "例: 部屋干し推奨 降水30パーセント 両予報一致 風弱め 湿度高め"
)


def _post(url: str, body: dict, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode())


def chat(message: str, model: str = MODEL, timeout: float = 60.0) -> dict:
    """One chat call with NIM -> OpenRouter fallback on 429/errors."""
    base_body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": message}],
        "max_tokens": 300,  # Nemotron needs room for reasoning + output
        "temperature": 0.3,
        "reasoning_effort": "low",
    }

    # Try NIM first
    nim_key = os.environ.get("NVIDIA_API_KEY")
    if nim_key:
        try:
            data = _post(
                NIM_URL,
                {**base_body, "model": MODEL},
                {"Authorization": f"Bearer {nim_key}",
                 "Content-Type": "application/json",
                 "Accept": "application/json"},
                timeout,
            )
            choice = data["choices"][0]
            usage = data.get("usage", {})
            return {
                "content": choice["message"]["content"],
                "input_tokens": usage.get("prompt_tokens", 0),
                "output_tokens": usage.get("completion_tokens", 0),
                "model": data.get("model", MODEL),
                "finish": choice.get("finish_reason") or "unknown",
            }
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            # 429 -> fall through to OpenRouter

    # OpenRouter fallback
    or_key = os.environ.get("OPENROUTER_API_KEY")
    if or_key:
        data = _post(
            OPENROUTER_URL,
            {**base_body, "model": OPENROUTER_MODEL},
            {"Authorization": f"Bearer {or_key}",
             "Content-Type": "application/json",
             "Accept": "application/json",
             "HTTP-Referer": "https://github.com/sunnydachs/laundry-butler"},
            timeout,
        )
        choice = data["choices"][0]
        usage = data.get("usage", {})
        return {
            "content": choice["message"]["content"],
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
            "model": data.get("model", OPENROUTER_MODEL),
            "finish": choice.get("finish_reason") or "unknown",
        }

    raise RuntimeError("NVIDIA_API_KEY and OPENROUTER_API_KEY both unavailable")