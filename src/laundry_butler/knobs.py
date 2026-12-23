"""The four knobs the fixer is allowed to tune. knobs.toml overrides defaults.

The fixer never touches anything else (code is off-limits).
"""

import tomllib
from pathlib import Path

DEFAULTS = {
    "backoff_s": 2.0,        # retry wait seconds (nth retry = backoff_s * n)
    "max_retries": 2,        # extra attempts per source
    "cache_ttl_s": 0,        # forecast cache seconds (0 = disabled)
    "source_order": ["open_meteo", "met_norway"],  # forecast source priority
}

ALLOWED = set(DEFAULTS)


def load(path: Path | None = None) -> dict:
    """Merge defaults with knobs.toml overrides. Unknown keys and wrong types
    are rejected (never silently accepted)."""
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
