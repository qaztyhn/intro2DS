"""Derive the BibTeX entry count before dedup for range 24120085 (offline).

Range 24120085 was parsed by five M2 passes whose outputs were merged
("newest wins"). Each pass has a QA report with its total before/after dedup,
but no per-publication count survives, and seven publications were parsed by
two passes. Summing the five totals counts those seven twice, so::

    before(085) = sum(pass totals before) - sum(before of the seven publications in the pass(es) not kept)

The seven per-publication numbers come from re-running M2 for those seven
publications only (rerun_m2_overlap.py), at the code commit and on the M1 run
directory of the dropped pass. The result is used only if every check holds:

* the re-run was made at the git SHA recorded by the dropped pass, with a clean tree;
* its per-publication BibTeX rows after dedup equal the rows of the dropped pass,
  of the kept pass and of the merged table, and its version statuses equal the
  original processing reports;
* sum(pass totals after) - sum(after of the dropped seven) equals the row count
  of the merged ``bibtex`` table (the cross-check).

Nothing is written outside ``--out``. No absolute path or user name is written.

Example::

    python code-repo-tools/derive_bibtex_before_085.py --source-root <m3work> \
        --merge-report <m3work>/full/m2_24120085/merge_report.json \
        --rerun selected_r1=/tmp/m2_dup7/selected_r1 \
        --range-json book/data/corpus_results/24120085.json \
        --out book/data/corpus_results/evidence/24120085_bibtex_before.json

``--rerun LABEL=DIR``: LABEL is the dropped pass; DIR holds ``dup7_record.json`` written by
rerun_m2_overlap.py (with ``--record DIR/dup7_record.json``) and the re-run's own
``<label>/tables/qa_report.json`` and ``benchmark_<label>.json``.
"""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

MEMBER = "24120085"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def run_dir(source_root, run_path):
    """'/x/m2_selected/selected_r1' -> '<root>/m2_selected/selected_r1' (the merge report stores absolute paths)."""
    path = Path(run_path)
    return Path(source_root) / path.parent.name / path.name


def rows_per_publication(table_path, identities):
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    table = pq.read_table(table_path, columns=["arxiv_id"])
    table = table.filter(pc.is_in(table["arxiv_id"], value_set=pa.array(sorted(identities))))
    return Counter(table["arxiv_id"].to_pylist())


def statuses_by_publication(report_path, identities):
    return {p["arxiv_id"]: [(v["version"], v["status"]) for v in p["version_status"]]
            for p in read(report_path)["publications"] if p["arxiv_id"] in identities}


def derive(args):
    merge = read(args.merge_report)
    order = [Path(p).name for p in merge["runs_oldest_to_newest"]]
    dirs = {Path(p).name: run_dir(args.source_root, p) for p in merge["runs_oldest_to_newest"]}
    overlaps = merge["overlaps_newest_wins"]
    duplicated = sorted(overlaps)
    # Newest wins: the kept pass is the last of the overlapping passes in merge order.
    kept = {i: max((Path(r).name for r in runs), key=order.index) for i, runs in overlaps.items()}
    dropped = {i: sorted((Path(r).name for r in runs if Path(r).name != kept[i]), key=order.index)
               for i, runs in overlaps.items()}

    runs, evidence_files = [], {}
    for label in order:
        base = dirs[label]
        qa_path = base / "tables" / "qa_report.json"
        qa = read(qa_path)
        bench_path = base.parent / f"benchmark_{label}.json"
        bench = read(bench_path)
        bibtex = qa["tables"]["bibtex"]
        runs.append({"label": label, "directory": f"{base.parent.name}/{base.name}",
                     "publications": qa["versions"]["counts"]["publications"],
                     "bibtex_before": bibtex["entries_before_dedup"], "bibtex_after": bibtex["entries_after_dedup"],
                     "git_sha": bench["environment"]["git_sha"], "git_dirty": bench["environment"]["git_dirty"],
                     "m1_run_dir_name": bench["run_dir_name"],
                     "qa_report_sha256": sha256(qa_path), "benchmark_sha256": sha256(bench_path)})
    by_label = {r["label"]: r for r in runs}
    assert all(len(runs_) == 2 for runs_ in overlaps.values()), "an overlap spans more than two passes: extend the script"

    # Re-runs of the dropped (publication, pass) pairs.
    reruns = {}
    for item in args.rerun:
        label, directory = item.split("=", 1)
        reruns[label] = Path(directory)
    expected_labels = {r for rs in dropped.values() for r in rs}
    if set(reruns) != expected_labels:
        raise SystemExit(f"re-runs needed for {sorted(expected_labels)}, got {sorted(reruns)}")
    merged_rows = rows_per_publication(args.merged_bibtex, duplicated)
    pairs = []
    rerun_evidence = []
    for label, directory in sorted(reruns.items()):
        record = read(directory / "dup7_record.json")
        names = record["label"]
        qa_path = directory / names / "tables" / "qa_report.json"
        bench_path = directory / f"benchmark_{names}.json"
        want = sorted(i for i in duplicated if label in dropped[i])
        original = by_label[label]
        assert sorted(record["publications"]) == want, "re-run publications differ from the dropped overlap"
        assert record["git_sha"] == original["git_sha"] and record["git_dirty"] is False and original["git_dirty"] is False, \
            "re-run is not at the code commit of the original pass"
        assert record["qa_bibtex_before_total"] == sum(v["bibtex_before"] for v in record["publications"].values())
        assert record["qa_bibtex_after_total"] == sum(v["bibtex_after"] for v in record["publications"].values())
        assert read(qa_path)["tables"]["bibtex"]["entries_before_dedup"] == record["qa_bibtex_before_total"]
        assert read(bench_path)["run_dir_name"] == original["m1_run_dir_name"], "re-run read another M1 directory"
        original_rows = rows_per_publication(dirs[label] / "tables" / "bibtex.parquet", want)
        original_status = statuses_by_publication(dirs[label] / "processing_report.json", set(want))
        kept_status = {}
        for kept_label in {kept[i] for i in want}:
            kept_status.update(statuses_by_publication(dirs[kept_label] / "processing_report.json",
                                                       {i for i in want if kept[i] == kept_label}))
        for i in want:
            item = record["publications"][i]
            statuses = [(v["version"], v["status"]) for v in item["versions"]]
            assert item["bibtex_after"] == original_rows[i] == merged_rows[i], f"{i}: BibTeX rows after dedup differ"
            assert statuses == original_status[i], f"{i}: version statuses differ from the original report"
            pairs.append({"arxiv_id": i, "dropped_run": label, "kept_run": kept[i],
                          "bibtex_before": item["bibtex_before"], "bibtex_after": item["bibtex_after"],
                          "versions": len(statuses), "version_statuses": [s for _, s in statuses],
                          "rows_in_dropped_run_table": original_rows[i], "rows_in_merged_table": merged_rows[i],
                          "same_versions_and_statuses_as_kept_run": statuses == kept_status[i]})
        rerun_evidence.append({"dropped_run": label, "git_sha": record["git_sha"], "git_dirty": record["git_dirty"],
                               "m1_run_dir_name": original["m1_run_dir_name"], "ids_sha256": record["ids_sha256"],
                               "publications": len(want),
                               "qa_report_sha256": sha256(qa_path), "benchmark_sha256": sha256(bench_path),
                               "record_sha256": sha256(directory / "dup7_record.json")})
    pairs.sort(key=lambda p: p["arxiv_id"])
    assert {p["arxiv_id"] for p in pairs} == set(duplicated)

    total_before = sum(r["bibtex_before"] for r in runs)
    total_after = sum(r["bibtex_after"] for r in runs)
    drop_before = sum(p["bibtex_before"] for p in pairs)
    drop_after = sum(p["bibtex_after"] for p in pairs)
    merged_total = merge["row_counts"]["bibtex"]
    if total_after - drop_after != merged_total:
        raise SystemExit(f"cross-check failed: {total_after} - {drop_after} != merged rows {merged_total}")
    if args.range_json:  # the QA reports used here must be the ones already published as evidence
        published = {entry["path"]: entry["sha256"]
                     for e in read(args.range_json)["evidence"]["m2"] if e.get("file") == "m2_reports.tar.gz"
                     for entry in e["records"]}
        for r in runs:
            assert published[f"{r['directory']}/tables/qa_report.json"] == r["qa_report_sha256"], \
                f"{r['label']}: qa_report differs from the published evidence"
    merge_hash = sha256(args.merge_report)
    return {
        "schema_version": 1, "member": MEMBER,
        "method": ("BibTeX entries before cross-version dedup = sum of the five pass totals minus the before-dedup counts of the "
                   f"{len(duplicated)} publications that two passes both parsed, taken from the pass that the merged table does not keep. "
                   "Those counts come from re-running M2 for these publications only, at the code commit of the original pass and on "
                   "the same M1 run directory; the re-run was accepted only after its per-publication rows after dedup, version counts "
                   "and statuses matched the original pass, and after the same subtraction on the after-dedup totals reproduced the "
                   "row count of the merged table."),
        "formula": {
            "before": f"{total_before} - {drop_before} = {total_before - drop_before}",
            "after_cross_check": f"{total_after} - {drop_after} = {total_after - drop_after} = merged bibtex rows ({merged_total})"},
        "passes": runs,
        "overlap": {"publications": duplicated, "kept_run": sorted(set(kept.values())),
                    "dropped_runs": sorted(expected_labels), "per_publication": pairs, "reruns": rerun_evidence},
        "result": {"bibtex_before": total_before - drop_before, "bibtex_after_merged": merged_total,
                   "sum_pass_before": total_before, "sum_pass_after": total_after,
                   "dropped_before": drop_before, "dropped_after": drop_after},
        "inputs_sha256": {"merge_report.json": merge_hash},
        "scope": "Counts only; no publication text. The re-run outputs are not kept.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--merge-report", type=Path, required=True)
    parser.add_argument("--merged-bibtex", type=Path, help="merged bibtex.parquet (default: next to the merge report)")
    parser.add_argument("--rerun", action="append", default=[], metavar="LABEL=DIR", required=True)
    parser.add_argument("--range-json", type=Path, help="published range JSON, to confirm the QA report hashes")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.merged_bibtex = args.merged_bibtex or args.merge_report.parent / "bibtex.parquet"
    result = derive(args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(result["formula"]["before"], "|", result["formula"]["after_cross_check"])


if __name__ == "__main__":
    main()
