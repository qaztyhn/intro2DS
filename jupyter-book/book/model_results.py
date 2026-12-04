"""Offline model-report loading and formatting for the Book."""
import hashlib
import json
from pathlib import Path

import pandas as pd
import plotly.io as pio

DATA = Path(__file__).parent / "data" / "m3" / "model_results"
pio.renderers.default = "plotly_mimetype"
MODELS = {
    "random_baseline": "Ngẫu nhiên (kỳ vọng)",
    "title_baseline": "Title similarity",
    "logistic_regression": "Logistic Regression",
    "lightgbm_ranker": "LightGBM Ranker",
}


def load():
    provenance = json.loads((DATA / "provenance.json").read_text(encoding="utf-8"))
    for name, expected in provenance["files_sha256"].items():
        if Path(name).name != name:
            raise ValueError("Model-report files must use basenames")
        if hashlib.sha256((DATA / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Model report checksum mismatch: {name}")
    result = {key: json.loads((DATA / f"{key}.json").read_text(encoding="utf-8"))
              for key in ("metrics", "experiments", "manifest", "summary", "timing")}
    for key in ("split_summary", "label_snapshot_comparison", "label_snapshot_differences", "test_entries"):
        id_columns = ["arxiv_id", "member_id", "citation_key", "groundtruth_arxiv_id", "replay_gt", "model_gt"]
        id_columns.extend(f"cand_{i}" for i in range(1, 6))
        result[key] = pd.read_csv(DATA / f"{key}.csv", dtype={name: str for name in id_columns})
    result["provenance"] = provenance
    assert result["metrics"]["commit"] == result["manifest"]["commit"] == result["summary"]["code_commit"]
    return result


def table(rows, decimals=()):
    frame = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    formats = {c: "{:,.0f}" for c in frame.select_dtypes(include="number").columns}
    formats.update({c: "{:.6f}" for c in decimals})
    return frame.style.hide(axis="index").format(formats, na_rep="Không có số đo", escape="html")
