"""The fixer: reads Sentry issues, tunes exactly the four knobs in knobs.toml,
and re-runs the agent.

Safety rules (also disclosed in the article):
- Never touches code. Only the four keys in knobs.toml.
- Every change is printed as a before/after diff (human-reviewable).
- After applying, the agent is re-run once; if the rerun still fails, the
  change is automatically reverted (one A/B cycle).
- Sentry reads go through the authenticated sentry CLI. No passwords involved.
"""

import json
import subprocess
from pathlib import Path

from laundry_butler import knobs, runner

# Which incident signals map to which knobs (v0: rule-based, deterministic).
# HTTPError is included: transient upstream failures recover with wait+retry.
# Permanent errors (e.g. 400) fail the rerun too and are auto-reverted.
RETRY_SIGNALS = ("429", "too many requests", "timeout", "readtimeout", "httperror")


def read_issues(org_project: str) -> list[dict]:
    """Unresolved issues via the sentry CLI (auth handled by the CLI).

    The CLI's --json sometimes returns a {"data": [...]} wrapper (measured),
    so both shapes are handled.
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
    """Map issue titles to one knob change. None when nothing applies.

    Never downgrades: only loosens toward the target values.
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
    """Serialize a knobs dict to TOML text (keys sorted for stability)."""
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
    """Write the knob change to knobs.toml. Returns (before, after) texts."""
    current = knobs.load(knobs_path)
    before = to_toml(current)
    merged = {**current, **change}
    after = to_toml(merged)
    knobs_path.write_text(after, encoding="utf-8")
    return before, after


def run_fixer(org_project: str, knobs_path: Path, runs_path: Path,
              lat: float, lon: float, dry_run: bool = False,
              reader=read_issues, rerun=None) -> dict:
    """Read -> decide -> (unless dry-run) apply -> rerun -> revert if not improved."""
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
