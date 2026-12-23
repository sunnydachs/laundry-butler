"""Public data export: runs/accuracy -> docs/data.json.

Security rules (what may appear on the public page):
- No coordinates (a "Tokyo" label only). Prevents home-location inference.
- No trace ids, DSNs, keys, or absolute paths.
- Aggregates only: index, verdict, error means, knob values, token counts.
"""

import json
from pathlib import Path

from laundry_butler import knobs

LOCATION_LABEL = "Tokyo"
HISTORY_LIMIT = 20


def build_public(runs: list[dict], accuracy: list[dict], knobs_path: Path) -> dict:
    public = {"location": LOCATION_LABEL, "generated_from": "runs.jsonl"}

    if runs:
        last = runs[-1]
        public["latest"] = {
            "ts": last["ts"],
            "score": last["index"]["score"],
            "verdict": last["index"]["verdict"],
            "message": last.get("message"),
            "sources": {k: last.get(k) for k in ("open_meteo", "met_norway")},
            "comparison": last.get("comparison"),
            "llm": last.get("llm"),
            "wall_ms": last.get("wall_ms"),
            "n_errors": len(last.get("errors", [])),
        }

    def row(rec: dict) -> dict:
        return {
            "ts": rec["ts"],
            "score": rec["index"]["score"],
            "verdict": rec["index"]["verdict"],
            "score_open_meteo": (rec.get("index_open_meteo") or {}).get("score"),
            "score_met_norway": (rec.get("index_met_norway") or {}).get("score"),
            "agree": (rec.get("comparison") or {}).get("agreement"),
            "n_errors": len(rec.get("errors", [])),
        }

    public["history"] = [row(r) for r in runs[-HISTORY_LIMIT:]]

    def acc_row(a: dict) -> dict:
        errs = a.get("errors", {})
        return {
            "ts": a["ts"],
            "verdict": a.get("verdict"),
            "mean_open_meteo": (errs.get("open_meteo") or {}).get("mean"),
            "mean_met_norway": (errs.get("met_norway") or {}).get("mean"),
        }

    public["accuracy"] = [acc_row(a) for a in accuracy[-HISTORY_LIMIT:]]
    public["knobs"] = knobs.load(knobs_path)
    return public


def export_file(runs_path: Path, accuracy_path: Path, knobs_path: Path,
                out_path: Path) -> dict:
    def read_lines(p: Path) -> list:
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

    public = build_public(read_lines(runs_path), read_lines(accuracy_path), knobs_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(public, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    return public
