"""Recount rule diagnostics against the frozen manual labels used for training."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows, fields=None):
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def export(source_cases, frozen_manual, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    frozen = read_csv(frozen_manual)
    gold = {(r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"] for r in frozen}
    assert len(frozen) == len(gold) == 333 and all(gold.values())
    source = read_csv(source_cases)
    assert len(source) == len({(r["member_id"], r["arxiv_id"], r["citation_key"]) for r in source}) == 1938
    keys46 = {(r["arxiv_id"], r["citation_key"]) for r in source if r["member_id"] == "24120046"}
    assert gold.keys() <= keys46
    previous = {(r["arxiv_id"], r["citation_key"]): r["manual_ref_arxiv_id"]
                for r in source if r["member_id"] == "24120046" and r["manual_ref_arxiv_id"]}
    assert all(previous.get(k) == v for k, v in gold.items())
    cases = []
    for original in source:
        member = original["member_id"]
        key = original["arxiv_id"], original["citation_key"]
        gt = gold.get(key, "") if member == "24120046" else original["manual_ref_arxiv_id"]
        prediction = original["auto_ref_arxiv_id"]
        verified_fp = member == "24120058" and key == ("2507.02583", "Bambi:2016sac")
        assert not verified_fp or (not gt and prediction == "2003.09663")
        outcome = ("true_match" if prediction == gt else "wrong_target" if prediction else "missed_manual_match") if gt else (
            "auto_on_blank_gt" if prediction else "blank_gt_no_auto")
        cases.append(dict(member_id=member, arxiv_id=key[0], citation_key=key[1],
                          manual_ref_arxiv_id=gt, auto_ref_arxiv_id=prediction, outcome=outcome,
                          reason=original["reason"] if gt and not prediction else "",
                          blank_gt_evaluation="verified_false_positive" if verified_fp else "not_scored" if not gt and prediction else ""))
    write_csv(out / "case_details.csv", cases)
    manual, automatic, paper_rows = [], [], []
    causes = Counter()
    for member in sorted({r["member_id"] for r in cases}):
        rows = [r for r in cases if r["member_id"] == member]
        n_gt = sum(bool(r["manual_ref_arxiv_id"]) for r in rows)
        manual.append(dict(member_id=member, manual_entries_evaluated=len(rows), manual_matches=n_gt,
                           manual_ground_truth_blank=len(rows) - n_gt))
        automatic.append(dict(member_id=member, manual_entries_evaluated=len(rows), manual_matches=n_gt,
            auto_matches_total=sum(bool(r["auto_ref_arxiv_id"]) for r in rows),
            auto_correct_on_manual_gt=sum(r["outcome"] == "true_match" for r in rows),
            auto_wrong_target_on_manual_gt=sum(r["outcome"] == "wrong_target" for r in rows),
            auto_abstained_on_manual_gt=sum(r["outcome"] == "missed_manual_match" for r in rows),
            auto_assigned_on_blank_gt=sum(r["outcome"] == "auto_on_blank_gt" for r in rows),
            verified_false_positive_on_blank_gt=sum(r["blank_gt_evaluation"] == "verified_false_positive" for r in rows),
            auto_on_blank_gt_not_scored=sum(r["blank_gt_evaluation"] == "not_scored" for r in rows),
            incomparable_manual_matches=0))
        for paper in sorted({r["arxiv_id"] for r in rows}):
            items = [r for r in rows if r["arxiv_id"] == paper]
            matches = sum(bool(r["manual_ref_arxiv_id"]) for r in items)
            paper_rows.append(dict(member_id=member, arxiv_id=paper, manual_entries_evaluated=len(items),
                                   manual_matches=matches, manual_ground_truth_blank=len(items) - matches))
        for row in rows:
            if row["outcome"] == "missed_manual_match":
                causes[member, "abstained_on_manual_gt", row["reason"]] += 1
            if row["blank_gt_evaluation"]:
                group = "mixed_candidate_metadata_and_correct_id_absent" if row["blank_gt_evaluation"] == "verified_false_positive" else "outside_frozen_manual_gt"
                causes[member, "auto_assigned_on_blank_gt", group] += 1
    for rows in (manual, automatic):
        rows.append(dict(member_id="TOTAL", **{k: sum(r[k] for r in rows) for k in rows[0] if k != "member_id"}))
    metrics = [dict(member_id=r["member_id"],
                    precision_verified_auto_assignments=r["auto_correct_on_manual_gt"] / (r["auto_matches_total"] - r["auto_on_blank_gt_not_scored"]),
                    recall_manual_gt=r["auto_correct_on_manual_gt"] / r["manual_matches"]) for r in automatic]
    cause_rows = [dict(member_id=k[0], outcome=k[1], group=k[2], count=v) for k, v in sorted(causes.items())]
    for filename, rows in [("summary_manual_normalized.csv", manual), ("summary_auto_normalized.csv", automatic),
                           ("summary_metrics_normalized.csv", metrics), ("summary_manual_papers.csv", paper_rows),
                           ("summary_causes_normalized.csv", cause_rows)]:
        write_csv(out / filename, rows)
    assert manual[-1]["manual_matches"] == 1262 and automatic[-1]["auto_correct_on_manual_gt"] == 1224
    assert automatic[-1]["auto_matches_total"] == 1227 and automatic[-1]["auto_abstained_on_manual_gt"] == 38
    files = [p.name for p in out.glob("*.csv")]
    dump(out / "provenance.json", dict(schema_version=2,
        scope="Rule diagnostic replay against the same frozen manual GT as the recorded model run; not production auto-pool evaluation",
        sources=dict(rule_cases=dict(path=str(source_cases), sha256=sha(source_cases)),
                     frozen_manual_24120046=dict(path=str(frozen_manual), sha256=sha(frozen_manual), matches=333)),
        policy=dict(unlabeled_entries="Retained as blank GT, never assumed negative",
                    precision="correct_on_frozen_GT / (all_auto_assignments - blank_GT_assignments_outside_scoring_scope)",
                    blank_gt_false_positives="The independently verified false positive remains in the precision denominator",
                    excluded_blank_gt_assignments="Not scored against this frozen GT; no claim that they are false or unverifiable",
                    model_outputs="Training, predictions, model metrics and experiment outputs are unchanged"),
        files_sha256={name: sha(out / name) for name in sorted(files)}))
    print(json.dumps(dict(manual=manual[-1], auto=automatic[-1], metrics=metrics[-1]), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-cases", required=True, type=Path)
    parser.add_argument("--frozen-manual", required=True, type=Path)
    parser.add_argument("--out", default=Path("book/data/label_audit"), type=Path)
    args = parser.parse_args()
    export(args.source_cases, args.frozen_manual, args.out)
