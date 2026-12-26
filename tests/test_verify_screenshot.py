"""verify_screenshot のテスト: ペイロード構造とリトライ。ネットワークなし。"""

import importlib.util
import json
import sys
import unittest.mock as mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "verify_screenshot", ROOT / "scripts" / "verify_screenshot.py")
vs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vs)

# A real 1x1 PNG (PIL is installed in the venv and validates the bytes)
import base64 as _b64
PNG = _b64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def test_payload_uses_data_url_and_numbered_question(tmp_path):
    p = tmp_path / "shot.png"
    p.write_bytes(PNG)
    payload = vs.build_payload([str(p)], "1. score 2. verdict", "test-model")
    assert payload["model"] == "test-model"
    content = payload["messages"][0]["content"]
    assert content[0]["type"] == "text" and "1. score" in content[0]["text"]
    url = content[1]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    assert base64_ok(url)


def base64_ok(data_url):
    import base64
    b64 = data_url.split(",", 1)[1]
    return base64.b64decode(b64) == PNG


def test_ask_retries_on_503_then_succeeds(tmp_path, monkeypatch):
    p = tmp_path / "shot.png"
    p.write_bytes(PNG)
    monkeypatch.setenv("VISION_PRIMARY_KEY", "test-key")
    monkeypatch.setenv("VISION_PRIMARY_URL", "https://example.test/v1/chat/completions")
    calls = {"n": 0}

    class Res:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"finish_reason": "stop",
                "message": {"content": "1. 90"}}]}).encode()

    def fake_urlopen(req, timeout=120):
        calls["n"] += 1
        if calls["n"] < 3:
            raise vs.urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
        return Res()

    monkeypatch.setattr(vs.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(vs.time, "sleep", lambda s: None)
    out = vs.ask([str(p)], "q")
    assert calls["n"] == 3
    assert out["content"] == "1. 90"


def test_ask_raises_on_permanent_error(tmp_path, monkeypatch):
    p = tmp_path / "shot.png"
    p.write_bytes(PNG)
    monkeypatch.setenv("VISION_PRIMARY_KEY", "test-key")
    monkeypatch.setenv("VISION_PRIMARY_URL", "https://example.test/v1/chat/completions")

    def fake_urlopen(req, timeout=120):
        raise vs.urllib.error.HTTPError(req.full_url, 404, "no model", {}, None)

    monkeypatch.setattr(vs.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(vs.time, "sleep", lambda s: None)
    try:
        vs.ask([str(p)], "q")
    except vs.urllib.error.HTTPError as e:
        assert e.code == 404  # 404は即raise（スキル: モデル不在）
    else:
        raise AssertionError("404 should raise immediately")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all verify_screenshot tests passed")
