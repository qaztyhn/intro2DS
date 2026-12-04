"""Cross-check frozen manual/rule counts, denominators and model-label scope."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path


def validate(root):
    def rows(name):
        with (root / name).open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))
    provenance = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
    for name, expected in provenance["files_sha256"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == expected, name
    cases = rows("case_details.csv")
    assert len(cases) == len({(r["member_id"], r["arxiv_id"], r["citation_key"]) for r in cases}) == 1938
    manual = {r["member_id"]: r for r in rows("summary_manual_normalized.csv")}
    auto = {r["member_id"]: r for r in rows("summary_auto_normalized.csv")}
    metrics = {r["member_id"]: r for r in rows("summary_metrics_normalized.csv")}
    paper_rows = rows("summary_manual_papers.csv")
    assert len(paper_rows) == 20 and len({(r["member_id"], r["arxiv_id"]) for r in paper_rows}) == 20
    for member in manual:
        scope = [r for r in cases if member == "TOTAL" or r["member_id"] == member]
        gt = sum(bool(r["manual_ref_arxiv_id"]) for r in scope)
        predictions = sum(bool(r["auto_ref_arxiv_id"]) for r in scope)
        outcomes = Counter(r["outcome"] for r in scope)
        blank_checks = Counter(r["blank_gt_evaluation"] for r in scope)
        assert int(manual[member]["manual_entries_evaluated"]) == len(scope)
        assert int(manual[member]["manual_matches"]) == int(auto[member]["manual_matches"]) == gt
        assert int(manual[member]["manual_ground_truth_blank"]) == len(scope) - gt
        assert int(auto[member]["auto_matches_total"]) == predictions
        assert int(auto[member]["auto_correct_on_manual_gt"]) == outcomes["true_match"]
        assert int(auto[member]["auto_wrong_target_on_manual_gt"]) == outcomes["wrong_target"]
        assert int(auto[member]["auto_abstained_on_manual_gt"]) == outcomes["missed_manual_match"]
        assert gt == outcomes["true_match"] + outcomes["wrong_target"] + outcomes["missed_manual_match"]
        assert int(auto[member]["auto_assigned_on_blank_gt"]) == outcomes["auto_on_blank_gt"]
        assert outcomes["auto_on_blank_gt"] == blank_checks["verified_false_positive"] + blank_checks["not_scored"]
        assert int(auto[member]["verified_false_positive_on_blank_gt"]) == blank_checks["verified_false_positive"]
        assert int(auto[member]["auto_on_blank_gt_not_scored"]) == blank_checks["not_scored"]
        denominator = predictions - blank_checks["not_scored"]
        assert float(metrics[member]["precision_verified_auto_assignments"]) == outcomes["true_match"] / denominator
        assert float(metrics[member]["recall_manual_gt"]) == outcomes["true_match"] / gt
    for row in paper_rows:
        scope = [r for r in cases if r["member_id"] == row["member_id"] and r["arxiv_id"] == row["arxiv_id"]]
        assert int(row["manual_entries_evaluated"]) == len(scope)
        assert int(row["manual_matches"]) == sum(bool(r["manual_ref_arxiv_id"]) for r in scope)
        assert int(row["manual_ground_truth_blank"]) == sum(not r["manual_ref_arxiv_id"] for r in scope)
    comparison = root.parent / "m3/model_results/label_snapshot_comparison.csv"
    with comparison.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            assert int(row["replay_manual_gt"]) == int(row["model_manual_gt"]) == int(manual[row["member_id"]]["manual_matches"])
            assert int(row["difference"]) == 0
    rejected = {(r["arxiv_id"], r["citation_key"]) for r in cases if r["blank_gt_evaluation"] == "not_scored"}
    assert rejected == {("2507.12511", "ott2025decision"), ("2507.13046", "Cunha:2019dwb")}
    assert int(manual["24120046"]["manual_matches"]) == 333
    assert int(manual["TOTAL"]["manual_matches"]) == 1262
    print("Label audit: 1,262 GT, 333 for range 46; all counts, scoring scope and model-label totals PASS")


if __name__ == "__main__":
    import sys
    validate(Path(sys.argv[1] if len(sys.argv) > 1 else "book/data/label_audit"))
