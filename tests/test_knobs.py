"""knobs.load のテスト: 既定値・上書き・未知キー/型の拒否。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import knobs


def test_defaults_when_no_file(tmp_path):
    k = knobs.load(tmp_path / "absent.toml")
    assert k == knobs.DEFAULTS


def test_override_from_toml(tmp_path):
    p = tmp_path / "knobs.toml"
    p.write_text('backoff_s = 5.0\nmax_retries = 3\n')
    k = knobs.load(p)
    assert k["backoff_s"] == 5.0 and k["max_retries"] == 3
    assert k["source_order"] == knobs.DEFAULTS["source_order"]


def test_unknown_knob_rejected(tmp_path):
    p = tmp_path / "knobs.toml"
    p.write_text('temperature = 0.5\n')
    try:
        knobs.load(p)
    except ValueError:
        pass
    else:
        raise AssertionError("unknown knob must be rejected")


def test_wrong_type_rejected(tmp_path):
    p = tmp_path / "knobs.toml"
    p.write_text('max_retries = "three"\n')
    try:
        knobs.load(p)
    except ValueError:
        pass
    else:
        raise AssertionError("wrong type must be rejected")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all knobs tests passed")
