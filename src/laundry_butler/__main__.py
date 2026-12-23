"""CLI: python -m laundry_butler run|crash-test。

crash-test は Sentry導入確認用の一時トリガ（SDKのinitを通った上で本物の例外を投げる）。
"""

import argparse
import logging
import sys
import time
from pathlib import Path

from laundry_butler import knobs, tracing
from laundry_butler.runner import run_once

DEFAULT_LAT, DEFAULT_LON = 35.68, 139.76  # Tokyo。--lat/--lon で変える


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="laundry")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="1回実行して runs.jsonl に追記")
    r.add_argument("--lat", type=float, default=DEFAULT_LAT)
    r.add_argument("--lon", type=float, default=DEFAULT_LON)
    r.add_argument("--runs", type=Path, default=Path("runs.jsonl"))
    v = sub.add_parser("verify", help="予報を実測と照合して accuracy.jsonl に追記（冪等）")
    v.add_argument("--lat", type=float, default=DEFAULT_LAT)
    v.add_argument("--lon", type=float, default=DEFAULT_LON)
    v.add_argument("--runs", type=Path, default=Path("runs.jsonl"))
    v.add_argument("--out", type=Path, default=Path("accuracy.jsonl"))
    fx = sub.add_parser("fix", help="Sentryの障害を読みツマミを直して再実行（既定はdry-run）")
    fx.add_argument("--org-project", default="sunnydachs/laundry-butler")
    fx.add_argument("--knobs", type=Path, default=Path("knobs.toml"))
    fx.add_argument("--runs", type=Path, default=Path("runs.jsonl"))
    fx.add_argument("--lat", type=float, default=DEFAULT_LAT)
    fx.add_argument("--lon", type=float, default=DEFAULT_LON)
    fx.add_argument("--apply", action="store_true", help="実際に変更を適用する")
    r.add_argument("--window-hours", type=int, default=8,
                   help="検証対象の予報窓（短いと判定が早く返る）")
    e = sub.add_parser("export", help="runs/accuracyを公開用docs/data.jsonに書き出す")
    e.add_argument("--runs", type=Path, default=Path("runs.jsonl"))
    e.add_argument("--accuracy", type=Path, default=Path("accuracy.jsonl"))
    e.add_argument("--knobs", type=Path, default=Path("knobs.toml"))
    e.add_argument("--out", type=Path, default=Path("docs/data.json"))
    sub.add_parser("crash-test", help="意図的な例外を1回投げる（導入確認用）")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    connected = tracing.init_sentry()

    if args.cmd == "crash-test":
        ts = int(time.time())
        raise ValueError(f"Sentry test error {ts}")

    if args.cmd == "verify":
        from laundry_butler import accuracy
        results = accuracy.verify_file(args.runs, args.out, args.lat, args.lon)
        if not results:
            print("verify: nothing to verify (windows not elapsed or already done)")
        for r in results:
            print(f"verified {r['ts']}: verdict={r['verdict']} "
                  f"om={r['errors'].get('open_meteo', {}).get('mean')} "
                  f"met={r['errors'].get('met_norway', {}).get('mean')}")
        return 0

    if args.cmd == "fix":
        from laundry_butler import fixer
        out = fixer.run_fixer(args.org_project, args.knobs, args.runs,
                              args.lat, args.lon, dry_run=not args.apply)
        print(f"action: {out['action']} ({out.get('reason', '')})")
        if out.get("before") is not None:
            print("--- before ---")
            print(out["before"], end="")
            print("--- after ---")
            print(out["after"], end="")
        return 0

    if args.cmd == "export":
        from laundry_butler import export
        public = export.export_file(args.runs, args.accuracy, args.knobs, args.out)
        print(f"exported: {args.out} (runs={len(public.get('history', []))}, "
              f"accuracy={len(public.get('accuracy', []))})")
        return 0

    k = knobs.load()
    rec = run_once(args.lat, args.lon, k, args.runs, window_hours=args.window_hours)
    print(f"index: {rec['index']['score']} ({rec['index']['verdict']})")
    if rec.get("message"):
        print(f"message: {rec['message']}")
    if not connected:
        print("note: SENTRY_DSN unset - ran without tracing", file=sys.stderr)
    for e in rec["errors"]:
        print(f"warn: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
