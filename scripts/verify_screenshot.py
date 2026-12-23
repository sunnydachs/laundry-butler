#!/usr/bin/env python3
"""スクショ検証: NIMのvisionモデルに画像を読ませ、チェック可能な質問に答えさせる。

 vision-image-reading スキルの実証済みレシピ（2026-10-06実測・2026-12-23公式可用性再確認）:
- データURL方式（OpenAI互換・ヘッドレスで動く）
- 既定モデル nvidia/nemotron-3-nano-omni-30b-a3b-reasoning（1-8秒・高精度）
- 503/500/429は一時障害 → バックオフ付きリトライ。1回の失敗は死ではない
- 質問は「正解がわかる形」で出し、答えを検定する（リーダーを信じない）
- 項目は番号付きで要求する（一部だけ答えて残りを黙って省く模型があるため）

使い方:
  python scripts/verify_screenshot.py shot.png --question "1. score number 2. verdict text"
  python scripts/verify_screenshot.py a.png b.png --model nvidia/nemotron-3.5-super-vl-120b-a12b
"""

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
# 実測(2026-12-23): NVIDIA側のcontent safety screeningが落ちていると、NIM直結も
# OpenRouterのnvidia/*も一括で503になる（raw errorに "content safety screening
# is temporarily unavailable"）。その場合は非NVIDIA経由へフォールバックする。
OPENROUTER_MODEL = "particle-ai/particle-1:free"  # 無料・6.8s・実画像の読み取りを検定済み
RETRY_CODES = (503, 500, 429)
MAX_EDGE = 2400  # これを超える画像は縮小（503/500対策・スキル実測）


def load_image(path: str) -> str:
    """画像をデータURL化。PILがあれば長辺2400px超を縮小、無ければ原寸。"""
    with open(path, "rb") as f:
        raw = f.read()
    try:
        from PIL import Image
    except ImportError:
        return "data:image/png;base64," + base64.b64encode(raw).decode()
    im = Image.open(io.BytesIO(raw))
    if max(im.size) > MAX_EDGE:
        im.thumbnail((MAX_EDGE, MAX_EDGE))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        raw = buf.getvalue()
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def build_payload(image_paths: list[str], question: str, model: str) -> dict:
    content = [{"type": "text", "text": question}]
    for p in image_paths:
        content.append({"type": "image_url", "image_url": {"url": load_image(p)}})
    return {"model": model, "max_tokens": 1200, "temperature": 0,
            "messages": [{"role": "user", "content": content}]}


def ask(image_paths: list[str], question: str, model: str = DEFAULT_MODEL,
        attempts: int = 5, key: str | None = None, provider: str = "nim") -> dict:
    """1リクエスト。一時障害はバックオフ付きリトライ。最終失敗は例外。

    provider="openrouter" はNVIDIA側障害時のフォールバック（非NVIDIA経由の
    無料visionモデルへ。鍵はOPENROUTER_API_KEY）。
    """
    if provider == "openrouter":
        key = key or os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY is not set")
        url, model = OPENROUTER_URL, (model if model != DEFAULT_MODEL else OPENROUTER_MODEL)
    else:
        key = key or os.environ.get("NVIDIA_API_KEY")
        if not key:
            raise RuntimeError("NVIDIA_API_KEY is not set")
        url = NIM_URL
    payload = build_payload(image_paths, question, model)
    last_err = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(
                url, data=json.dumps(payload).encode(),
                headers={"Authorization": f"Bearer {key}",
                         "Content-Type": "application/json",
                         "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as res:
                d = json.loads(res.read().decode())
            ch = d["choices"][0]
            return {"model": model, "finish": ch.get("finish_reason"),
                    "content": ch["message"].get("content") or "",
                    "latency_s": None}
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in RETRY_CODES and i < attempts - 1:
                time.sleep(8 * (i + 1))
                continue
            raise
    raise RuntimeError(f"NIM vision failed after {attempts} attempts: {last_err}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+", help="スクショのパス")
    ap.add_argument("--question", required=True,
                    help="番号付きの質問（正解が検定できる形で聞く）")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--provider", default="nim", choices=("nim", "openrouter"),
                    help="openrouter はNVIDIA側が503のときのフォールバック")
    args = ap.parse_args(argv)
    out = ask(args.images, args.question, args.model, provider=args.provider)
    print(f"model: {out['model']} finish: {out['finish']}")
    print(out["content"])
    return 0 if out["content"].strip() else 1


if __name__ == "__main__":
    sys.exit(main())
