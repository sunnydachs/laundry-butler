"""export のテスト: 公開JSONのサニタイズが主目的。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from laundry_butler import export

RUN = {"ts": "2026-12-23T02:00:00Z",
       "lat": 35.68, "lon": 139.76,
       "open_meteo": {"temp_c": 10.0, "humidity": 60.0, "wind_ms": 3.0, "precip_prob": 10.0},
       "met_norway": {"temp_c": 10.5, "humidity": 55.0, "wind_ms": 2.5, "precip_prob": 15.0},
       "index_open_meteo": {"score": 88, "verdict": "外干しベスト"},
       "index_met_norway": {"score": 92, "verdict": "外干しベスト"},
       "comparison": {"agreement": False, "max_diff": {"humidity": 5.0}},
       "index": {"score": 88, "verdict": "外干しベスト"},
       "message": "乾きます",
       "llm": {"model": "z-ai/glm-5.3-flash", "input_tokens": 200, "output_tokens": 60,
               "finish": "stop"},
       "errors": [], "wall_ms": 3000, "trace_id": "deadbeef"}


def test_public_json_has_no_private_fields():
    out = export.build_public([RUN], [], Path("/nonexistent"))
    text = json.dumps(out, ensure_ascii=False)
    # 位置情報・トレースID・パスは公開しない
    assert "35.68" not in text and "139.76" not in text
    assert "lat" not in out["latest"] and "lon" not in out["latest"]
    assert "trace_id" not in text
    assert "deadbeef" not in text
    assert out["location"] == "Tokyo"


def test_public_json_contains_the_story(tmp_path):
    out = export.build_public([RUN], [], Path("/nonexistent"))
    assert out["latest"]["score"] == 88
    assert out["latest"]["verdict"] == "外干しベスト"
    assert out["latest"]["n_errors"] == 0
    assert out["latest"]["comparison"]["agreement"] is False
    assert out["history"][-1]["score_open_meteo"] == 88
    assert out["knobs"]["max_retries"] == 2


def test_accuracy_rows_are_summarized():
    acc = [{"ts": "2026-12-23T02:00:00Z", "window_hours": 8, "verdict": "open_meteo",
            "errors": {"open_meteo": {"mean": 3.0}, "met_norway": {"mean": 4.0}},
            "actual": {"temp_c": 10.0}}]
    out = export.build_public([RUN], acc, Path("/nonexistent"))
    row = out["accuracy"][0]
    assert row["verdict"] == "open_meteo"
    assert row["mean_open_meteo"] == 3.0
    # actualの生値は載せない（軽量に保つ・再解析値である旨は記事で説明）
    assert "actual" not in row


def test_export_file_writes_json(tmp_path):
    runs = tmp_path / "runs.jsonl"
    runs.write_text(json.dumps(RUN) + "\n")
    out_path = tmp_path / "docs" / "data.json"
    out = export.export_file(runs, tmp_path / "missing.jsonl", Path("/nonexistent"), out_path)
    assert out_path.exists()
    assert json.loads(out_path.read_text())["latest"]["score"] == 88


def test_empty_inputs_do_not_crash():
    out = export.build_public([], [], Path("/nonexistent"))
    assert "latest" not in out
    assert out["history"] == []


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("all export tests passed")
