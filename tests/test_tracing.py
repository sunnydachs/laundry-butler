"""tracing.resolve_release のテスト（チェックリスト準拠の優先順）。ネットワークなし。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import tracing


def test_env_var_wins(monkeypatch):
    monkeypatch.setattr(tracing, "_git_sha", lambda: "deadbee")
    monkeypatch.setenv("SENTRY_RELEASE", "from-env")
    assert tracing.resolve_release() == "from-env"


def test_git_sha_used_when_no_env(monkeypatch):
    monkeypatch.delenv("SENTRY_RELEASE", raising=False)
    monkeypatch.setattr(tracing, "_git_sha", lambda: "abc1234")
    assert tracing.resolve_release() == "laundry-butler@abc1234"


def test_fallback_version_without_git(monkeypatch):
    monkeypatch.delenv("SENTRY_RELEASE", raising=False)
    monkeypatch.setattr(tracing, "_git_sha", lambda: None)
    assert tracing.resolve_release() == "laundry-butler@0.1.0"


def test_init_without_dsn_is_disabled(monkeypatch):
    # 実環境にSENTRY_DSNがあってもテストは独立していること（repoの規則）
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert tracing.init_sentry(dsn=None) is False


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all tracing tests passed")
