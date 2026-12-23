"""fixer: Sentryの障害を読み、knobs.tomlの4ツマミだけを直して再実行する。

安全の規則（記事にも明記する）:
- コードは絶対に触らない。触れるのは knobs.toml の4キーのみ
- 変更は必ず before/after のdiffとして出力（人間がレビューできる）
- 再実行して改善しなければ自動で元に戻す（1回のA/B）
- Sentryの読み取りは sentry CLI（認証済み）に任せる。パスワードは使わない
"""

import json
import subprocess
from pathlib import Path

from laundry_butler import knobs, runner

# どの障害シグナルをどのツマミに映射するか（v0はルールベース・決定的）。
# HTTPErrorも対象: 一時的な上流障害は待ち+リトライで回復する。恒久的な
# エラー(400等)は再実行でも失敗するため自動でrevertする（安全設計）。
RETRY_SIGNALS = ("429", "too many requests", "timeout", "readtimeout", "httperror")


def read_issues(org_project: str) -> list[dict]:
    """sentry CLIで未解決issueを取得（認証はCLIが持っている）。テストでは注入する。

    CLIの--jsonは {"data": [...]} 形式で返ることがある（実測）ので両対応。
    """
    out = subprocess.run(
        ["sentry", "issue", "list", org_project, "--json"],
        capture_output=True, text=True, timeout=60,
    )
    if out.returncode != 0:
        raise RuntimeError(f"sentry issue list failed: {out.stderr[:200]}")
    data = json.loads(out.stdout)
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    return data


def decide(issues: list[dict], current: dict) -> dict | None:
    """issueのタイトルから、適用すべきツマミ変更を1つ返す（なければNone）。

    ダウングレードはしない（現値より緩い方向のみ）。
    """
    titles = " ".join(str(i.get("title", "")) for i in issues).lower()
    if not any(s in titles for s in RETRY_SIGNALS):
        return None
    change = {}
    if current["backoff_s"] < 5.0:
        change["backoff_s"] = 5.0
    if current["max_retries"] < 3:
        change["max_retries"] = 3
    if not change:
        return None
    return {"reason": "rate-limit or timeout signals in Sentry issues",
            "change": change}


def to_toml(current: dict) -> str:
    """knobs辞書をTOMLテキストへ（キーはアルファベット順で安定）。"""
    lines = []
    for k in sorted(current):
        v = current[k]
        if isinstance(v, str):
            lines.append(f'{k} = "{v}"')
        elif isinstance(v, list):
            items = ", ".join(f'"{x}"' for x in v)
            lines.append(f"{k} = [{items}]")
        else:
            lines.append(f"{k} = {v!r}")
    return "\n".join(lines) + "\n"


def apply_change(knobs_path: Path, change: dict) -> tuple[str, str]:
    """ツマミ変更をknobs.tomlに書き込み、(before, after) を返す。"""
    current = knobs.load(knobs_path)
    before = to_toml(current)
    merged = {**current, **change}
    after = to_toml(merged)
    knobs_path.write_text(after, encoding="utf-8")
    return before, after


def run_fixer(org_project: str, knobs_path: Path, runs_path: Path,
              lat: float, lon: float, dry_run: bool = False,
              reader=read_issues, rerun=None) -> dict:
    """読む→決める→（dry-runでなければ）直す→再実行→改善しなければ戻す。"""
    issues = reader(org_project)
    current = knobs.load(knobs_path)
    decision = decide(issues, current)
    if decision is None:
        return {"action": "noop", "reason": "no actionable issues in Sentry"}
    if dry_run:
        return {"action": "planned", **decision}

    before, after = apply_change(knobs_path, decision["change"])

    rerun = rerun or (lambda: runner.run_once(
        lat, lon, knobs.load(knobs_path), runs_path))
    try:
        rec_after = rerun()
    except Exception as e:
        knobs_path.write_text(before, encoding="utf-8")
        return {"action": "reverted", "reason": f"rerun failed: {type(e).__name__}",
                "before": before, "after": after}

    improved = len(rec_after.get("errors", [])) == 0
    if not improved:
        knobs_path.write_text(before, encoding="utf-8")
        return {"action": "reverted", "reason": "rerun still had errors",
                "before": before, "after": after,
                "errors_after": rec_after["errors"]}
    return {"action": "applied", "reason": decision["reason"],
            "before": before, "after": after,
            "trace_id": rec_after.get("trace_id")}
