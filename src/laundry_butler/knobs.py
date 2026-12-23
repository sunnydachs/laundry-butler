"""fixerが直してよい「4つのツマミ」。knobs.toml があれば上書き（無ければ既定値）。

fixerはこの4つ以外を絶対に変えない（コードは触らない）。
"""

import tomllib
from pathlib import Path

DEFAULTS = {
    "backoff_s": 2.0,        # リトライ待ち秒（指数: n回目 = backoff_s * n）
    "max_retries": 2,        # 1ソースあたりの追加試行回数
    "cache_ttl_s": 0,        # 予報キャッシュ秒（0=使わない）
    "source_order": ["open_meteo", "met_norway"],  # 予報ソースの優先順
}

ALLOWED = set(DEFAULTS)


def load(path: Path | None = None) -> dict:
    """既定値に knobs.toml の上書きを合成。未知のキーと型は拒否（黙って通さない）。"""
    knobs = dict(DEFAULTS)
    p = path or Path("knobs.toml")
    if p.exists():
        data = tomllib.loads(p.read_text())
        for k, v in data.items():
            if k not in ALLOWED:
                raise ValueError(f"unknown knob: {k}")
            if not isinstance(v, type(DEFAULTS[k])):
                raise ValueError(f"wrong type for {k}: {type(v).__name__}")
            knobs[k] = v
    return knobs
