"""Export verified model reports and small evaluation tables for offline Book builds.

Uses already acquired artifacts; never trains a model or accesses the network.
"""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_csv(path, rows, fieldnames=None):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames or list(rows[0]), lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)


def export(source, out, ids_dir, manual_audit, replay_summary, replay_cases, source_info):
    metrics, experiments, manifest = [read(source / name) for name in ("metrics.json", "experiments.json", "manifest.json")]
    for name, expected in manifest["output_sha256"].items():
        if Path(name).name != name:
            raise ValueError("Model output name must be a basename")
        assert sha(source / name) == expected, name
    checksum_file = source / "model_r2_SHA256SUMS.txt"
    if checksum_file.is_file():
        for line in checksum_file.read_text(encoding="utf-8").splitlines():
            expected, name = line.split(maxsplit=1)
            assert sha(source / Path(name.strip()).name) == expected, name
    assert metrics["commit"] == manifest["commit"] == experiments["metadata"]["commit"]
    assert manifest["complete"] and manifest["stage"] == "run_tv3"
    assert hashlib.sha256(manifest["prepared_input_manifest_json"].encode()).hexdigest() == manifest["prepared_input_manifest_sha256"]
    assert read(source / "metrics.json")["seed"] == manifest["seed"]
    with manual_audit.open(encoding="utf-8-sig") as stream:
        manual = {r["arxiv_id"]: r["member_id"] for r in csv.DictReader(stream)}
    with replay_summary.open(encoding="utf-8-sig") as stream:
        replay = {r["member_id"]: int(r["manual_matches"]) for r in csv.DictReader(stream) if r["member_id"].isdigit()}
    owners = {}
    for member in replay:
        for identity in (ids_dir / f"ids_{member}.txt").read_text().split():
            assert identity not in owners
            owners[identity] = member
    predictions = pq.read_table(source / "predictions.parquet").to_pylist()
    assert len(predictions) == metrics["predictions"]["rows"] == metrics["inputs"]["queries"]["rows"]
    assert len({(r["arxiv_id"], r["citation_key"]) for r in predictions}) == len(predictions)
    partitions, grouped, truth = {}, defaultdict(list), {}
    for row in predictions:
        a, key = row["arxiv_id"], row["citation_key"]
        assert a in owners
        if a in partitions: assert partitions[a] == row["partition"]
        partitions[a] = row["partition"]
        pool = "manual" if a in manual else "auto"
        item = dict(row, pool=pool, member_id=owners[a])
        candidates = [row[f"cand_{i}"] for i in range(1, 6)]
        present = [c for c in candidates if c is not None]
        assert len(present) == len(set(present)) and candidates[:len(present)] == present
        if row["groundtruth_arxiv_id"] is not None:
            rank = next((i for i, c in enumerate(candidates, 1) if c == row["groundtruth_arxiv_id"]), None)
            item.update(rank=rank, reciprocal_rank=1 / rank if rank else 0.0)
            truth[a, key] = item
        grouped[row["partition"], pool].append(item)
    assert len(partitions) == metrics["inputs"]["splits"]["rows"]
    assert len(truth) == metrics["inputs"]["labels"]["rows"]
    split_rows = []
    for part in ("train", "valid", "test"):
        for pool in ("manual", "auto"):
            rows = grouped[part, pool]
            papers = {r["arxiv_id"] for r in rows}
            labeled = [r for r in rows if r["groundtruth_arxiv_id"] is not None]
            labeled_papers = {r["arxiv_id"] for r in labeled}
            coverage = experiments["data_summary"]["publication_coverage_by_partition_and_pool"][part][pool]
            assert len(papers) == coverage["papers_total"] and len(labeled_papers) == coverage["papers_with_labels"]
            split_rows.append(dict(partition=part, pool=pool, publications=len(papers), publications_with_gt=len(labeled_papers),
                                   publications_without_gt=len(papers - labeled_papers), entries=len(rows), labeled_entries=len(labeled)))
            if part in ("valid", "test"):
                block = metrics[part][pool]
                assert len(labeled) == block["entries"]
                assert math.isclose(sum(r["reciprocal_rank"] for r in labeled) / len(labeled), block["mrr_at_5"], abs_tol=1e-13)
    test = sorted((r for r in truth.values() if r["partition"] == "test"), key=lambda r: (r["arxiv_id"], r["citation_key"]))
    assert len(test) == metrics["test"]["entries"]
    # Independent paper-cluster bootstrap, preserving the entry-weighted metric.
    paper_ids = sorted({r["arxiv_id"] for r in test})
    sums = np.array([sum(r["reciprocal_rank"] for r in test if r["arxiv_id"] == a) for a in paper_ids])
    sizes = np.array([sum(r["arxiv_id"] == a for r in test) for a in paper_ids])
    draw = np.random.default_rng(metrics["seed"]).integers(len(paper_ids), size=(1000, len(paper_ids)))
    low, high = np.percentile(sums[draw].sum(axis=1) / sizes[draw].sum(axis=1), [2.5, 97.5])
    assert math.isclose(low, metrics["test"]["ci95"]["low"], abs_tol=1e-13)
    assert math.isclose(high, metrics["test"]["ci95"]["high"], abs_tol=1e-13)
    for name in ("logistic_regression", "lightgbm_ranker"):
        folds = experiments[name]["selection"]["cv"]["fold_class_counts"]
        held = [a for fold in folds for a in fold["held_out_papers"]]
        assert len(held) == len(set(held)) and all(partitions[a] == "train" for a in held)
        assert len(held) == sum(r["publications_with_gt"] for r in split_rows if r["partition"] == "train")
    comparisons = []
    for member in sorted(replay):
        count = sum(r["pool"] == "manual" and r["member_id"] == member for r in truth.values())
        comparisons.append(dict(member_id=member, replay_manual_gt=replay[member], model_manual_gt=count, difference=count - replay[member]))
    differences = []
    if replay_cases:
        changed = {r["member_id"] for r in comparisons if r["difference"]}
        pred_map = {(r["arxiv_id"], r["citation_key"]): r for r in predictions}
        with replay_cases.open(encoding="utf-8-sig") as stream:
            for r in csv.DictReader(stream):
                if r["member_id"] not in changed: continue
                current = pred_map.get((r["arxiv_id"], r["citation_key"]))
                gt = current["groundtruth_arxiv_id"] if current else None
                if (r["manual_ref_arxiv_id"] or None) != gt:
                    differences.append(dict(member_id=r["member_id"], arxiv_id=r["arxiv_id"], citation_key=r["citation_key"],
                                            replay_gt=r["manual_ref_arxiv_id"], model_gt=gt,
                                            partition=current["partition"] if current else None))
    out.mkdir(parents=True, exist_ok=True)
    for src, dst in (("metrics.json", "metrics.json"), ("experiments.json", "experiments.json"),
                     ("manifest.json", "manifest.json"), ("model_r2_timing.json", "timing.json")):
        (out / dst).write_bytes((source / src).read_bytes())
    write_csv(out / "split_summary.csv", split_rows)
    write_csv(out / "test_entries.csv", test)
    write_csv(out / "label_snapshot_comparison.csv", comparisons)
    write_csv(out / "label_snapshot_differences.csv", differences,
              ["member_id", "arxiv_id", "citation_key", "replay_gt", "model_gt", "partition"])
    summary = dict(selected_model=metrics["selected_model"]["name"], predictions=len(predictions), publications=len(partitions),
                   labeled_entries=len(truth), manual_gt=sum(r["model_manual_gt"] for r in comparisons),
                   replay_manual_gt=sum(replay.values()), label_snapshot_differences=differences,
                   inputs=metrics["inputs"], code_commit=metrics["commit"], seed=metrics["seed"],
                   test_entries=len(test), test_papers=len(paper_ids), mrr_at_5=metrics["test"]["mrr_at_5"],
                   test_ci95=metrics["test"]["ci95"], test_rank_histogram=dict(Counter(str(r["rank"]) for r in test)),
                   verified=dict(output_checksums=True, prediction_keys_and_top5=True, mrr_recomputed=True,
                                 paper_ci_recomputed=True, cv_papers_in_train=True, original_training_inputs=False),
                   scope="One completed shared model run, not an independent reproduction of training or final six-table dataset validation.")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    provenance = dict(schema_version=1, source=source_info, code_commit=metrics["commit"],
                      source_input_checksums_recorded=manifest["input_sha256"],
                      original_input_bytes_reverified=False,
                      source_audit_files_sha256_lf={str(p): hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                                    for p in (manual_audit, replay_summary)},
                      source_audit_hash_definition="UTF-8 source text bytes with CRLF normalized to LF",
                      source_replay_cases={"path": str(replay_cases), "sha256": sha(replay_cases)} if replay_cases else None,
                      files_sha256={name: sha(out / name) for name in (
                          "metrics.json", "experiments.json", "manifest.json", "timing.json", "summary.json",
                          "split_summary.csv", "test_entries.csv", "label_snapshot_comparison.csv", "label_snapshot_differences.csv")})
    (out / "provenance.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, default=Path("book/data/m3/model_results"))
    parser.add_argument("--ids-dir", type=Path, required=True)
    parser.add_argument("--manual-audit", type=Path, default=Path("book/data/label_audit/summary_manual_papers.csv"))
    parser.add_argument("--replay-summary", type=Path, default=Path("book/data/label_audit/summary_manual_normalized.csv"))
    parser.add_argument("--replay-cases", type=Path)
    parser.add_argument("--source-info", type=Path, required=True)
    args = parser.parse_args()
    export(args.source, args.out, args.ids_dir, args.manual_audit, args.replay_summary, args.replay_cases, read(args.source_info))
