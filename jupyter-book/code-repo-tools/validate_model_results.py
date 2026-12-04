"""Check published model-report summaries without original training inputs."""
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path


def validate(root):
    def read(name):
        return json.loads((root / name).read_text(encoding="utf-8"))
    def rows(name):
        with (root / name).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))
    provenance, metrics, summary = [read(name) for name in ("provenance.json", "metrics.json", "summary.json")]
    for name, expected in provenance["files_sha256"].items():
        assert Path(name).name == name
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, name
    workspace = Path(__file__).resolve().parents[1]
    for name, expected in provenance.get("source_audit_files_sha256_lf", {}).items():
        source = workspace / name
        assert hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == expected, name
    test = rows("test_entries.csv")
    assert len(test) == len({(r["arxiv_id"], r["citation_key"]) for r in test}) == metrics["test"]["entries"]
    assert len({r["arxiv_id"] for r in test}) == metrics["test"]["papers_total"]
    scores = []
    for row in test:
        candidates = [row[f"cand_{i}"] for i in range(1, 6)]
        rank = next((i for i, candidate in enumerate(candidates, 1) if candidate == row["groundtruth_arxiv_id"]), None)
        score = 1 / rank if rank else 0.0
        assert math.isclose(score, float(row["reciprocal_rank"]), abs_tol=1e-14)
        assert (str(rank) if rank else "") == row["rank"]
        scores.append(score)
    assert math.isclose(sum(scores) / len(scores), metrics["test"]["mrr_at_5"], abs_tol=1e-14)
    split = rows("split_summary.csv")
    assert sum(int(r["publications"]) for r in split) == summary["publications"]
    assert sum(int(r["entries"]) for r in split) == summary["predictions"]
    assert sum(int(r["labeled_entries"]) for r in split) == summary["labeled_entries"]
    for part in ("train", "valid", "test"):
        current = [r for r in split if r["partition"] == part]
        assert len(current) == 2
        if part in ("valid", "test"):
            assert sum(int(r["labeled_entries"]) for r in current) == metrics[part]["entries"]
    comparison = rows("label_snapshot_comparison.csv")
    assert sum(int(r["model_manual_gt"]) for r in comparison) == summary["manual_gt"]
    assert sum(int(r["replay_manual_gt"]) for r in comparison) == summary["replay_manual_gt"]
    for row in comparison:
        assert int(row["model_manual_gt"]) - int(row["replay_manual_gt"]) == int(row["difference"])
    assert metrics["selected_model"]["name"] == summary["selected_model"]
    print("Model reports: output hashes, test MRR, split totals and label snapshot scopes PASS")


if __name__ == "__main__":
    import sys
    validate(Path(sys.argv[1] if len(sys.argv) > 1 else "book/data/m3/model_results"))
