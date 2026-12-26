"""Minimal LLM call with a primary + fallback provider. urllib only.

Model ids and endpoints come from the environment (LAUNDRY_* vars), so the
public repo pins no provider or model name. Any OpenAI-compatible chat API
works."""

import json
import os
import urllib.request

PRIMARY_URL = os.environ.get("LAUNDRY_LLM_URL", "")
FALLBACK_URL = os.environ.get("LAUNDRY_FALLBACK_URL", "")
MODEL = os.environ.get("LAUNDRY_LLM_MODEL", "")
FALLBACK_MODEL = os.environ.get("LAUNDRY_FALLBACK_MODEL", "")

# System prompt is English as of 2026-12-24 (the public dashboard shows English
# only). Internal verdict values stay Japanese; tests pin them.
SYSTEM = (
    "You are a laundry-drying advisor for Tokyo. Given a drying index and a "
    "two-source weather comparison, write one short morning line in English.\n"
    "Rules:\n"
    "1) 20 words or fewer\n"
    "2) No punctuation symbols (.,!?)\n"
    "3) State the conclusion first (outdoor drying or indoor drying)\n"
    "4) Mention agreement only if the data says so. Never claim the sources "
    "agree when they disagree.\n"
    "Example: Best for outdoor drying zero rain light wind\n"
    "Example: Dry indoors thirty percent rain humid air"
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
    """One chat call; falls back to the second provider on 429/errors."""
    base_body = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": message}],
        "max_tokens": 300,  # room for reasoning + output
        "temperature": 0.3,
        "reasoning_effort": "low",
    }

    # Try the primary provider first
    primary_key = os.environ.get("LAUNDRY_PRIMARY_KEY")
    if primary_key:
        if not (MODEL and PRIMARY_URL):
            raise RuntimeError(
                "Set LAUNDRY_LLM_MODEL and LAUNDRY_LLM_URL")
        try:
            data = _post(
                PRIMARY_URL,
                {**base_body, "model": MODEL},
                {"Authorization": f"Bearer {primary_key}",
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
            # 429 -> fall through to the fallback

    # Fallback provider
    or_key = os.environ.get("LAUNDRY_FALLBACK_KEY")
    if or_key:
        if not (FALLBACK_MODEL and FALLBACK_URL):
            raise RuntimeError(
                "Set LAUNDRY_FALLBACK_MODEL and LAUNDRY_FALLBACK_URL")
        data = _post(
            FALLBACK_URL,
            {**base_body, "model": FALLBACK_MODEL},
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
            "model": data.get("model", FALLBACK_MODEL),
            "finish": choice.get("finish_reason") or "unknown",
        }

    raise RuntimeError("No provider key: set LAUNDRY_PRIMARY_KEY or LAUNDRY_FALLBACK_KEY")