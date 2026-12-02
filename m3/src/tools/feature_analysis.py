"""Summarize individual matching features on labeled training entries."""
import argparse
import json

import numpy as np
import pyarrow as pa
import pyarrow.dataset as ds
from sklearn.metrics import roc_auc_score

from ..contracts import validate_ground_truth_candidates, validate_table
from ..features import FEATURE_NAMES


def analyze(pairs, labels, splits):
    partitions = ds.dataset(splits, format="parquet").to_table()
    validate_table("splits", partitions)
    train = partitions.filter(ds.field("partition") == "train")
    train_only = ds.field("arxiv_id").isin(train["arxiv_id"].combine_chunks())
    keys = ["arxiv_id", "citation_key"]
    gold = ds.dataset(labels, format="parquet").to_table(filter=train_only)
    validate_table("labels", gold)
    candidates = ds.dataset(pairs, format="parquet").to_table(columns=keys + ["ref_arxiv_id", *FEATURE_NAMES],
                                                              filter=train_only)
    validate_table("pairs", candidates)
    validate_ground_truth_candidates(gold, candidates)
    labeled = candidates.join(gold.select(keys + ["groundtruth_arxiv_id"]), keys=keys, join_type="inner")
    positive = np.asarray(pa.compute.equal(labeled["groundtruth_arxiv_id"], labeled["ref_arxiv_id"]), dtype=bool)
    report = {}
    for name in FEATURE_NAMES:
        values = np.asarray(labeled[name].cast(pa.float64()), dtype=float)
        known = np.isfinite(values)
        row = {"null_rate": float((~known).mean()) if len(values) else None, "auc": None}
        if len(np.unique(positive[known])) == 2:
            row["auc"] = float(roc_auc_score(positive[known], values[known]))
        for label, mask in (("positive", positive), ("negative", ~positive)):
            group = values[known & mask]
            row[label] = dict(mean=float(group.mean()) if group.size else None,
                              median=float(np.median(group)) if group.size else None)
        report[name] = row
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pairs", "labels", "splits"):
        parser.add_argument("--" + name, required=True)
    print(json.dumps(analyze(**vars(parser.parse_args())), allow_nan=False))


if __name__ == "__main__":
    main()
