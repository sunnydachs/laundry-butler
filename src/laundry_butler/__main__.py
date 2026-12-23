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
    sub.add_parser("crash-test", help="意図的な例外を1回投げる（導入確認用）")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    connected = tracing.init_sentry()

    if args.cmd == "crash-test":
        ts = int(time.time())
        raise ValueError(f"Sentry test error {ts}")

    k = knobs.load()
    rec = run_once(args.lat, args.lon, k, args.runs)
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
