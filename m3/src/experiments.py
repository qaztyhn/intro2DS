"""Bộ thí nghiệm của TV3: ghi `experiments.json` (D9: chạy offline, chỉ dùng pyarrow/numpy/pandas/sklearn/lightgbm).

Các thí nghiệm
  title_baseline       xếp hạng thẳng theo `title_similarity`, không huấn luyện.
  logistic_regression  C ∈ {0.01, 0.1, 1, 10} chọn qua CV theo paper train; test đánh giá đúng một lần với C đã chọn.
  lightgbm_ranker      LGBMRanker lambdarank (n_jobs=1, deterministic); lưới nhỏ 2x2 chọn qua CV theo paper train.
  ablation             bỏ từng nhóm đặc trưng (title/author/year/id/other), giữ C đã chọn ở logistic_regression.
  mask                 che url/DOI/arXiv ID 0/25/50/100%, chạy cả LR và LGBM; cần `masked_pairs` (đặc trưng tính lại bởi TV1),
                       nếu không thì skipped. Ghi tỉ lệ dòng còn đặc trưng id khác null; mức 1.0 mà còn giá trị -> ValueError.
  candidate_distribution  số ứng viên mỗi bài test (min/median/max, histogram).
  random_baseline      MRR kỳ vọng của xếp hạng ngẫu nhiên: mỗi entry (1/n)·Σ_{k=1..min(5,n)} 1/k, lấy trung bình trên Q.

Q = entry có nhãn của bài thuộc partition đánh giá. Mọi MRR đi qua `evaluate.evaluate_mrr_at_5`; khoảng tin cậy 95% là
bootstrap theo paper và theo entry (1000 lần, numpy.random.default_rng(seed), percentile 2.5/97.5). Pool và chủ publication
lấy từ manual_publications/auto_publications; labels chỉ quyết định các entry được chấm điểm.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
import json
import os
import platform
import random
import tempfile
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import sklearn

from .masking import mask_fraction_name, mask_validator
from .contracts import MaskConfig, MrrResult, column_rows, make_table, validate_ground_truth_candidates, validate_pairs, validate_table
from .evaluate import evaluate_mrr_at_5, per_entry_reciprocal_rank
from .model import (KEY_COLUMNS, RULE_DIAGNOSTIC_PREFIX, TOP_K, fit_ranker, predict_top5,
                    _training_rows, _candidate_features, _fit_prepared)
from .provenance import git_commit as _git_commit

N_BOOT = 1000
LR_GRID = [{"C": c} for c in (0.01, 0.1, 1, 10)]
LGBM_GRID = [{"n_estimators": n, "num_leaves": leaves, "min_child_samples": 5} for n in (50, 100) for leaves in (4, 8)]
GROUPS = ("title_base", "title_fuzzy", "title_relative", "author", "year", "id", "other")
HISTOGRAM_BINS = [("0", 0, 0), ("1-5", 1, 5), ("6-10", 6, 10), ("11-20", 11, 20), ("21-50", 21, 50),
                  ("51-100", 51, 100), ("101-200", 101, 200), ("201-500", 201, 500), ("501+", 501, None)]
SELECTION_RULE = "CV macro-MRR@5 theo paper manual train nếu có; nếu không, macro theo mọi paper train. Hòa: cấu hình đơn giản đứng trước trong lưới."


# ---------------------------------------------------------------------------------------------
# Tiện ích thuần
# ---------------------------------------------------------------------------------------------
def group_features(columns: list[str]) -> dict[str, str]:
    """Ánh xạ cột đặc trưng -> nhóm theo tên: title, author, year, id (arxiv_id/doi/url), còn lại là other."""
    out = {}
    for c in columns:
        low = c.lower()
        if low in {"title_similarity_rank", "title_similarity_gap_best", "title_similarity_margin",
                   "title_similarity_z", "title_compact_gap_best"}:
            out[c] = "title_relative"
        elif low in {"title_similarity", "title_missing", "title_length_ratio", "title_exact_match"}:
            out[c] = "title_base"
        elif "title" in low:
            out[c] = "title_fuzzy"
        elif "author" in low:
            out[c] = "author"
        elif "year" in low:
            out[c] = "year"
        elif any(t in low for t in ("arxiv_id", "doi", "url")):
            out[c] = "id"
        else:
            out[c] = "other"
    return out


def expected_random_rr(n: int, k: int = TOP_K) -> float:
    """MRR@k kỳ vọng khi groundtruth đứng đều ngẫu nhiên trong n ứng viên: (1/n)·Σ_{j=1..min(k,n)} 1/j. n=0 -> 0."""
    return sum(1.0 / j for j in range(1, min(k, n) + 1)) / n if n > 0 else 0.0


def bootstrap_ci(scores, seed: int, n_boot: int = N_BOOT) -> dict | None:
    """CI 95% (percentile) của trung bình, bootstrap theo entry. None nếu không có entry."""
    arr = np.asarray(scores, dtype=float)
    if arr.size == 0:
        return None
    rng = np.random.default_rng(seed)
    means = arr[rng.integers(0, arr.size, size=(n_boot, arr.size))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"low": float(lo), "high": float(hi), "n_boot": n_boot, "level": 0.95}


def _versions() -> dict:
    out = {"python": platform.python_version(), "scikit-learn": sklearn.__version__, "pyarrow": pa.__version__,
           "numpy": np.__version__, "pandas": pd.__version__}
    try:
        import lightgbm
        out["lightgbm"] = lightgbm.__version__
    except ImportError:
        out["lightgbm"] = None
    return out


class ColumnScoreModel:
    """'Model' không huấn luyện: điểm = một cột đặc trưng (NaN xếp cuối). Tương thích `predict_top5`."""

    def __init__(self, column: str):
        self.features_used_ = [column]

    def decision_function(self, X: pd.DataFrame) -> np.ndarray:
        v = X.iloc[:, 0].to_numpy(dtype=float)
        return np.where(np.isnan(v), -np.inf, v)


def _subset(table: pa.Table, papers: set[str]) -> pa.Table:
    return table.filter(pc.is_in(table.column("arxiv_id"), value_set=pa.array(sorted(papers), pa.string())))


# ---------------------------------------------------------------------------------------------
# Ngữ cảnh dữ liệu
# ---------------------------------------------------------------------------------------------
class _Context:
    def __init__(self, labels: pa.Table, splits: pa.Table, *, manual_publications: pa.Table,
                 auto_publications: pa.Table, partitions=("valid", "test")):
        self.difficulty = None
        self.labels, self.splits = labels, splits
        self.part_of = {r["arxiv_id"]: r["partition"] for r in splits.to_pylist()}
        self.papers = {p: {a for a, q in self.part_of.items() if q == p} for p in ("train", "valid", "test")}
        self.manual, self.auto = manual_publications, auto_publications
        self.member_of, self.pool_of = {}, {}
        for pool, registry in (("manual", self.manual), ("auto", self.auto)):
            validate_table(f"{pool}_publications", registry)
            for row in registry.to_pylist():
                paper, owner = row["arxiv_id"], row["member_id"]
                if paper in self.pool_of:
                    raise ValueError(f"[registries] {paper}: publication belongs to both manual and auto pools")
                if not owner.strip():
                    raise ValueError(f"[{pool}_publications] {paper}: empty member_id")
                self.member_of[paper], self.pool_of[paper] = owner, pool
        self.manual_papers = set(self.manual["arxiv_id"].to_pylist())
        self.auto_papers = set(self.auto["arxiv_id"].to_pylist())
        if missing := self.part_of.keys() - self.pool_of.keys():
            raise ValueError(f"[registries] split publications missing manual/auto membership: {sorted(missing)}")
        if missing := self.pool_of.keys() - self.part_of.keys():
            raise ValueError(f"[splits] missing partition for registered publications: {sorted(missing)}")
        for row in labels.to_pylist():
            paper = row["arxiv_id"]
            if (self.member_of.get(paper), self.pool_of.get(paper)) != (row["member_id"], row["label_source"]):
                raise ValueError(f"[labels] {paper}: member_id or label_source differs from publication registry")
        self.labels_in, self.splits_in, self.splits_eval = {}, {}, {}
        for p in partitions:
            self.labels_in[p] = _subset(labels, self.papers[p])
            self.splits_in[p] = _subset(splits, self.papers[p])
            # `evaluate_mrr_at_5` chỉ chấm partition test: với valid thì đánh dấu các bài valid là "test"
            self.splits_eval[p] = make_table("splits", [{"arxiv_id": a, "partition": "test"} for a in sorted(self.papers[p])])
            if self.labels_in[p].num_rows == 0:
                raise ValueError(f"[labels] không có entry có nhãn nào trong partition {p}")

    def evaluate(self, model, pairs: pa.Table, part: str) -> tuple[MrrResult, pa.Table]:
        """Dự đoán và chấm điểm CHỈ các entry có nhãn của partition `part`."""
        sub_pairs = _subset(pairs, self.papers[part])
        keys = {(r["arxiv_id"], r["citation_key"]) for r in self.labels_in[part].to_pylist()}
        keys.update(column_rows(sub_pairs, ["arxiv_id", "citation_key"]))
        queries = make_table("queries", [{"arxiv_id": a, "citation_key": k} for a, k in sorted(keys)])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            preds = predict_top5(model, queries=queries, pairs=sub_pairs, labels=self.labels_in[part],
                                 splits=self.splits_in[part], scope="labeled_only")
        kw = dict(predictions=preds, labels=self.labels_in[part], splits=self.splits_eval[part])
        return (evaluate_mrr_at_5(manual=self.manual, **kw), per_entry_reciprocal_rank(**kw))

    def pool_coverage(self, part: str) -> dict:
        counts = {}
        labeled = set(self.labels['arxiv_id'].to_pylist())
        for pool, papers in (("all", self.papers[part]),
                             ("manual", self.papers[part] & self.manual_papers),
                             ("auto", self.papers[part] & self.auto_papers)):
            with_labels = papers & labeled
            counts[pool] = {"papers_total": len(papers), "papers_with_labels": len(with_labels),
                            "papers_without_labels": len(papers - labeled),
                            "unlabeled_publication_ids": sorted(papers - labeled)}
        return counts

    def summarize(self, result: MrrResult, scores: pa.Table, seed: int, part: str) -> dict:
        a = scores.column("arxiv_id").to_pylist()
        k = scores.column("citation_key").to_pylist()
        s = np.asarray(scores.column("reciprocal_rank").to_pylist(), dtype=float)
        is_manual = np.array([x in self.manual_papers for x in a], dtype=bool)
        is_auto = np.array([x in self.auto_papers for x in a], dtype=bool)
        members = np.array([self.member_of[x] for x in a], dtype=object)

        paper_ids = np.asarray(a)

        def block(mask: np.ndarray) -> dict:
            sel = s[mask]
            papers, groups, counts = np.unique(paper_ids[mask], return_inverse=True, return_counts=True)
            summary = {"mrr_at_5": float(sel.mean()) if sel.size else None, "entries": int(sel.size),
                       "ci95_entry": bootstrap_ci(sel, seed), "ci95": None}
            if len(papers) < 2:
                summary["ci95_reason"] = "Cần ít nhất hai paper có nhãn"
            else:
                sums = np.bincount(groups, weights=sel)
                draw = np.random.default_rng(seed).integers(len(papers), size=(N_BOOT, len(papers)))
                means = sums[draw].sum(axis=1) / counts[draw].sum(axis=1)
                low, high = np.percentile(means, [2.5, 97.5])
                summary["ci95"] = dict(low=float(low), high=float(high), n_boot=N_BOOT, level=0.95)
            return summary

        out = block(np.ones(s.size, dtype=bool))
        out["manual"], out["auto"] = block(is_manual), block(is_auto)
        coverage = self.pool_coverage(part)
        for pool, blk in (("all", out), ("manual", out["manual"]), ("auto", out["auto"])):
            blk.update(coverage[pool], evaluated_entries=blk["entries"])
            if not blk["entries"]:
                blk["mrr_unavailable_reason"] = "No confirmed positive labels in this pool; no entries in Q."
        for blk, value, n in ((out, result.mrr_at_5, result.evaluated_entries),     # số chính thức lấy từ evaluate_mrr_at_5
                              (out["manual"], result.manual_mrr_at_5, result.manual_entries),
                              (out["auto"], result.auto_mrr_at_5, result.auto_entries)):
            if blk["entries"] != n or (value is not None and abs(blk["mrr_at_5"] - value) > 1e-9):
                raise RuntimeError(f"điểm từng entry không khớp evaluate_mrr_at_5: {blk} vs {value}, {n}")
            blk["mrr_at_5"] = value
        out["by_member"] = {str(m): block(members == m) for m in sorted(set(members.tolist()))}
        if self.difficulty is not None:
            levels = np.array([self.difficulty.get((x, y)) for x, y in zip(a, k)], dtype=object)
            out["by_difficulty"] = {}
            selections = {"easy": is_manual & (levels == "easy"),
                          "hard": is_manual & (levels == "hard"),
                          "unspecified": is_manual & ~np.isin(levels, ["easy", "hard"]),
                          "auto": is_auto}
            for level, selected in selections.items():
                subset = s[selected]
                out["by_difficulty"][level] = {"entries": int(subset.size),
                                               "mrr_at_5": float(subset.mean()) if subset.size else None}
        out["per_paper"] = {
            paper: {"entries": int((paper_ids == paper).sum()), "mrr_at_5": float(s[paper_ids == paper].mean()),
                    "pool": self.pool_of[paper]}
            for paper in sorted(set(a))}
        for paper in self.papers[part] - set(a):
            out["per_paper"][paper] = {"entries": 0, "mrr_at_5": None, "pool": self.pool_of[paper]}
        return out


# ---------------------------------------------------------------------------------------------
# Chạy từng thí nghiệm
# ---------------------------------------------------------------------------------------------
def _record(ctx: _Context, *, name, model, features, hyper, valid, test, selection, seed) -> dict:
    return {"model": name, "features": list(features), "hyperparameters": hyper,
            "selection": selection,
            "valid": {**ctx.summarize(*valid, seed, "valid"), "evaluated_entries": valid[0].evaluated_entries},
            "test": ctx.summarize(*test, seed, "test")}


def _fit_select(ctx: _Context, pairs: pa.Table, *, estimator: str, grid: list[dict], features, seed: int, name: str) -> tuple[dict, object]:
    papers = sorted(ctx.papers["train"].intersection(ctx.labels["arxiv_id"].to_pylist()))
    random.Random(seed).shuffle(papers)
    k = min(5, len(papers))
    if k < 2:
        raise ValueError("CV cần ít nhất hai paper train có nhãn")
    training_labels = _subset(ctx.labels, set(papers))
    training_pairs = _subset(pairs, set(papers))
    # Only candidates of entries with confirmed ground truth may supply negatives.
    truth = {(r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"]
             for r in training_labels.to_pylist()}
    counts = {p: [0, 0] for p in papers}  # positive, negative
    for a, key, ref in column_rows(training_pairs, KEY_COLUMNS):
        if (a, key) in truth:
            counts[a][int(ref != truth[a, key])] += 1
    informative = [p for p in papers if all(counts[p])]
    if len(informative) < 2:
        raise ValueError("[CV] cần ít nhất hai paper train có cả mẫu dương và âm để giữ hai lớp "
                         f"trong mọi fold; informative={len(informative)}, "
                         f"positive={sum(v[0] for v in counts.values())}, "
                         f"negative={sum(v[1] for v in counts.values())}. "
                         "Bổ sung paper train có entry đã match và ít nhất hai candidates; không dùng valid/test.")
    # Seeded round-robin, distributing informative papers before singleton-only papers.
    informative_set = set(informative)
    papers = informative + [p for p in papers if p not in informative_set]
    folds, fold_counts = [], []
    for i in range(k):
        held = set(papers[i::k])
        splits = make_table("splits", [{"arxiv_id": p, "partition": "valid" if p in held else "train"}
                                       for p in papers])
        train_counts = [sum(counts[p][j] for p in papers if p not in held) for j in (0, 1)]
        if not all(train_counts):
            raise ValueError(f"[CV] fold {i} thiếu lớp: positive={train_counts[0]}, negative={train_counts[1]}")
        fold_counts.append({"fold": i, "train_positive": train_counts[0], "train_negative": train_counts[1],
                            "held_out_papers": sorted(held)})
        folds.append(_Context(training_labels, splits, manual_publications=_subset(ctx.manual, set(papers)),
                              auto_publications=_subset(ctx.auto, set(papers)), partitions=("valid",)))
    # Fold outermost: prepare once for the grid, release before the next fold.
    candidates, skipped, excluded = _candidate_features(training_pairs, features)
    paper_scores = [defaultdict(lambda: [0.0, 0]) for _ in grid]
    for fold in folds:
        prepared = _training_rows(training_pairs, training_labels, fold.splits)
        for i, params in enumerate(grid):
            model = _fit_prepared(prepared, candidates, skipped, excluded, seed=seed,
                                  estimator=estimator, params=params)
            _, scores = fold.evaluate(model, training_pairs, "valid")
            for a, score in column_rows(scores, ["arxiv_id", "reciprocal_rank"]):
                paper_scores[i][a][0] += score
                paper_scores[i][a][1] += 1
        del prepared
    tried = []
    for params, by_paper in zip(grid, paper_scores):
        per_paper = {a: total / n for a, (total, n) in by_paper.items()}
        manual = [v for a, v in per_paper.items() if a in ctx.manual_papers]
        auto = [v for a, v in per_paper.items() if a not in ctx.manual_papers]
        macro = float(np.mean(list(per_paper.values())))
        manual_macro = float(np.mean(manual)) if manual else None
        n = sum(v[1] for v in by_paper.values())
        tried.append({"params": params, "cv_mrr_at_5": manual_macro if manual_macro is not None else macro,
                      "cv_micro_mrr_at_5": sum(v[0] for v in by_paper.values()) / n,
                      "cv_macro_mrr_at_5": macro, "cv_manual_macro_mrr_at_5": manual_macro,
                      "cv_auto_macro_mrr_at_5": float(np.mean(auto)) if auto else None,
                      "manual_papers": len(manual), "auto_papers": len(auto), "entries": n})
    idx = max(range(len(grid)), key=lambda i: tried[i]["cv_mrr_at_5"])
    tied = [i for i, item in enumerate(tried) if item["cv_mrr_at_5"] == tried[idx]["cv_mrr_at_5"]]
    model = fit_ranker(pairs=pairs, labels=ctx.labels, splits=ctx.splits, seed=seed, features=features,
                       estimator=estimator, params=grid[idx])
    valid = ctx.evaluate(model, pairs, "valid")
    test = ctx.evaluate(model, pairs, "test")                 # test chỉ được chấm một lần, với cấu hình đã chọn
    if estimator == "logreg":
        clf = model.named_steps["clf"]
        hyper = {"C": clf.C, "class_weight": clf.class_weight, "max_iter": clf.max_iter, "random_state": seed}
    else:
        p = model.named_steps["ranker"].get_params()
        hyper = {k: p[k] for k in ("objective", "n_estimators", "num_leaves", "min_child_samples", "learning_rate",
                                   "random_state", "n_jobs", "deterministic")}
    rec = _record(ctx, name=name, model=model, features=model.features_used_, hyper=hyper, valid=valid, test=test,
                  selection={"rule": SELECTION_RULE, "grid": tried, "chosen_index": idx,
                             "criterion": "manual_paper_macro" if tried[idx]["manual_papers"] else "all_paper_macro",
                             "tied_indices": tied, "tie_break": "first grid configuration (stronger LR regularization / smaller LGBM complexity)",
                             "cv": {"n_folds": k, "fold_class_counts": fold_counts, "mrr_at_5": [t["cv_mrr_at_5"] for t in tried]},
                             "cv_mrr_at_5": tried[idx]["cv_mrr_at_5"]}, seed=seed)
    rec["features_dropped_all_null"] = list(model.features_dropped_)
    rec["train_counts"] = dict(model.train_counts_)
    return rec, model


def _title_baseline(ctx: _Context, pairs: pa.Table, seed: int) -> dict:
    if "title_similarity" not in pairs.schema.names:
        return {"status": "skipped", "reason": "pairs không có cột title_similarity"}
    model = ColumnScoreModel("title_similarity")
    valid, test = ctx.evaluate(model, pairs, "valid"), ctx.evaluate(model, pairs, "test")
    return _record(ctx, name="title_similarity_ranking", model=model, features=model.features_used_,
                   hyper={}, valid=valid, test=test, selection=None, seed=seed)


def _ablation(ctx: _Context, pairs: pa.Table, lr_model, lr_rec: dict, seed: int) -> dict:
    used = lr_model.features_used_
    mapping = group_features(used + lr_model.features_dropped_)
    runs = {}
    C = lr_rec["hyperparameters"]["C"]
    for g in GROUPS:
        cols = [c for c in used if mapping[c] == g]
        if not cols:
            continue
        keep = [c for c in used if mapping[c] != g]
        key = f"drop_{g}"
        if not keep:
            runs[key] = {"status": "skipped", "reason": f"bỏ nhóm {g} thì không còn đặc trưng nào", "dropped_columns": cols}
            continue
        try:
            rec, _ = _fit_select(ctx, pairs, estimator="logreg", grid=[{"C": C}], features=keep, seed=seed,
                                 name=f"logistic_regression_without_{g}")
        except ValueError as e:                                # vd. phần còn lại toàn null hoặc mất một lớp
            runs[key] = {"status": "skipped", "reason": str(e), "dropped_columns": cols}
            continue
        rec["dropped_group"], rec["dropped_columns"] = g, cols
        runs[key] = rec
    return {"feature_groups": mapping, "group_rule": "tên cột chứa title/author/year/(arxiv_id|doi|url); còn lại là other",
            "fixed_C": C, "reference": "logistic_regression (đủ đặc trưng)", "runs": runs}


ID_RATE_DEFINITION = ("tử số = số dòng pairs có ít nhất một cột nhóm id khác null (NaN coi là null); mẫu số = tổng số dòng pairs "
                      "của các bài thuộc partition đó; tính trên bảng pairs đã che của mức che tương ứng")


def _nonnull(table: pa.Table, col: str) -> pa.ChunkedArray:
    c = table.column(col)
    ok = pc.is_valid(c)
    if pa.types.is_floating(c.type):
        ok = pc.and_(ok, pc.invert(pc.fill_null(pc.is_nan(c), False)))
    return ok


def _numeric_columns(table: pa.Table) -> list[str]:
    return [n for n in table.schema.names if n not in KEY_COLUMNS
            and (pa.types.is_boolean(table.schema.field(n).type) or pa.types.is_integer(table.schema.field(n).type)
                 or pa.types.is_floating(table.schema.field(n).type))]


def id_columns(table: pa.Table) -> list[str]:
    g = group_features(_numeric_columns(table))
    return [c for c, grp in g.items() if grp == "id"]


def id_nonnull_rate(table: pa.Table, papers: set[str], cols: list[str]) -> dict:
    """Tỉ lệ dòng pairs của `papers` có ít nhất một cột trong `cols` khác null (kèm tử số, mẫu số, và cột còn giá trị)."""
    sub = _subset(table, papers)
    n = sub.num_rows
    if n == 0 or not cols:
        return {"rows_with_nonnull_id": 0, "rows": n, "rate": 0.0 if n else None, "columns_with_values": []}
    any_ok = _nonnull(sub, cols[0])
    for c in cols[1:]:
        any_ok = pc.or_(any_ok, _nonnull(sub, c))
    hit = int(pc.sum(any_ok.cast(pa.int64())).as_py() or 0)
    live = [c for c in cols if pc.sum(_nonnull(sub, c).cast(pa.int64())).as_py()]
    return {"rows_with_nonnull_id": hit, "rows": n, "rate": hit / n, "columns_with_values": live}


def _id_coverage_warning(cols: list[str]) -> str | None:
    """Chỉ cảnh báo khi pairs không có cột nhóm id nào (che không tác động lên đặc trưng nào)."""
    if cols:
        return None
    return "pairs không có cột nhóm id: thí nghiệm che không tác động lên đặc trưng nào"


def _mask(ctx: _Context, masked_pairs, seed: int, original_pairs: pa.Table, mask_seed=2026) -> dict:
    if not masked_pairs:
        return {"status": "skipped",
                "reason": "run_experiments không nhận masked_pairs: che url/DOI/arXiv ID cần tính lại đặc trưng "
                          "(MaskConfig + build_pair_batch của TV1); xem CONTRACT_PROPOSALS_TV3.md"}
    with mask_validator(original_pairs, original_pairs.schema,
                        maskable=("arxiv_id_match", "doi_match", "url_match")) as check:
        return _mask_levels(ctx, masked_pairs, seed, mask_seed, check)


def _mask_levels(ctx, masked_pairs, seed, mask_seed, check):
    levels, all_id_cols = {}, []
    for frac in sorted(masked_pairs):
        if not isinstance(frac, (int, float)) or isinstance(frac, bool) or not 0.0 <= frac <= 1.0:
            raise ValueError(f"[masked_pairs] tỉ lệ che phải là số trong [0, 1], nhận {frac!r}")
        level = mask_fraction_name(frac)
        source = masked_pairs[frac]
        table = pq.read_table(source) if isinstance(source, (str, Path)) else source
        validate_table("pairs", table)
        cols = id_columns(table)
        all_id_cols += [c for c in cols if c not in all_id_cols]
        rate = {part: id_nonnull_rate(table, ctx.papers[part], cols) for part in ("train", "valid", "test")}
        if frac == 1.0:                                      # che 100% mà vẫn còn giá trị -> che không có tác dụng
            leaked = sorted({c for r in rate.values() for c in r["columns_with_values"]})
            if leaked:
                raise ValueError(
                    f"[masked_pairs] mức che 1: cột nhóm id còn giá trị khác null: {leaked} "
                    f"(train {rate['train']['rows_with_nonnull_id']}/{rate['train']['rows']}, "
                    f"valid {rate['valid']['rows_with_nonnull_id']}/{rate['valid']['rows']}, "
                    f"test {rate['test']['rows_with_nonnull_id']}/{rate['test']['rows']})")
        check(table, MaskConfig(fraction=frac, seed=mask_seed))
        lr, lr_model = _fit_select(ctx, table, estimator="logreg", grid=LR_GRID, features=None, seed=seed,
                                   name=f"logistic_regression_mask_{level}")
        features_used = {"logistic_regression": lr_model.features_used_}
        try:
            lgbm, lgbm_model = _fit_select(ctx, table, estimator="lgbm_ranker", grid=LGBM_GRID, features=None,
                                           seed=seed, name=f"lightgbm_lambdarank_mask_{level}")
            features_used["lightgbm_ranker"] = lgbm_model.features_used_
        except ImportError as e:
            lgbm = {"status": "skipped", "reason": f"không import được lightgbm: {e}"}
        for name, columns in features_used.items():
            leaked = [c for c in columns if c.startswith(RULE_DIAGNOSTIC_PREFIX)]
            if leaked:
                raise ValueError(f"[masked_pairs] mức che {level}: {name} dùng cột chẩn đoán luật {leaked}")
        levels[level] = {
            "mask_fraction": float(frac), "id_columns": cols, "features_used": features_used,
            "id_columns_used_by_logistic_regression": [c for c in lr_model.features_used_ if c in cols],
            "id_feature_nonnull_rate": rate,
            "logistic_regression": lr, "lightgbm_ranker": lgbm}
        del table, lr_model
        if "lgbm_model" in locals():
            del lgbm_model
    warn = _id_coverage_warning(all_id_cols)
    wanted = (0.0, 0.25, 0.5, 1.0)
    return {"status": "ok", "mask_seed": mask_seed, "models": ["logistic_regression", "lightgbm_ranker"],
            "applied_to": "train và đánh giá (cùng bảng pairs đã che)", "id_columns": all_id_cols,
            "id_feature_nonnull_rate_definition": ID_RATE_DEFINITION,
            "warnings": [warn] if warn else [],
            "levels": levels, "missing_levels": [w for w in wanted if w not in masked_pairs]}


def _candidate_distribution(ctx: _Context, pairs: pa.Table) -> dict:
    refs: dict[str, set] = {a: set() for a in ctx.papers["test"]}
    for a, r in zip(pairs.column("arxiv_id").to_pylist(), pairs.column("ref_arxiv_id").to_pylist()):
        if a in refs:
            refs[a].add(r)
    counts = {a: len(v) for a, v in sorted(refs.items())}
    arr = np.array(list(counts.values()), dtype=float)
    hist = {label: sum(1 for c in counts.values() if c >= lo and (hi is None or c <= hi)) for label, lo, hi in HISTOGRAM_BINS}
    return {"scope": "bài có partition test; số ứng viên = số ref_arxiv_id khác nhau trong pairs của bài",
            "papers": len(counts), "min": int(arr.min()) if arr.size else None,
            "median": float(np.median(arr)) if arr.size else None, "max": int(arr.max()) if arr.size else None,
            "histogram": hist, "per_paper": counts}


ARXIV_SIGNAL_DEFINITION = (
    "mẫu số = số entry có nhãn của bài partition test (kể cả entry không có dòng pairs nào); tính trên bảng pairs gốc, không che. "
    "extracted: entry có ít nhất một cặp (entry, ứng viên) với arxiv_id_match khác null; "
    "hit: entry có ít nhất một cặp với arxiv_id_match == True")


def _arxiv_signal(ctx: _Context, pairs: pa.Table) -> dict:
    """Hai tỉ lệ theo entry giải thích vì sao baseline có thể gần 1.0 và vì sao MRR giảm khi che."""
    if "arxiv_id_match" not in pairs.schema.names:
        return {"status": "skipped", "reason": "pairs không có cột arxiv_id_match"}
    seen: dict[tuple, bool] = {}                     # entry -> có cặp True; có mặt trong dict = có cặp khác null
    for a, k, v in zip(pairs.column("arxiv_id").to_pylist(), pairs.column("citation_key").to_pylist(),
                       pairs.column("arxiv_id_match").to_pylist()):
        if v is not None:
            seen[(a, k)] = seen.get((a, k), False) or bool(v)
    q = {(r["arxiv_id"], r["citation_key"]) for r in ctx.labels_in["test"].to_pylist()}
    n = len(q)
    extracted = sum(1 for e in q if e in seen)
    hit = sum(1 for e in q if seen.get(e))
    block = lambda num: {"numerator": num, "denominator": n, "rate": num / n if n else None}
    return {"entries_with_extracted_arxiv_id_rate": block(extracted),
            "entries_with_arxiv_id_hit_rate": block(hit),
            "arxiv_id_signal_definition": ARXIV_SIGNAL_DEFINITION}


def _random_baseline(ctx: _Context, pairs: pa.Table) -> dict:
    n_of: dict[tuple, int] = {}
    for a, k in zip(pairs.column("arxiv_id").to_pylist(), pairs.column("citation_key").to_pylist()):
        n_of[(a, k)] = n_of.get((a, k), 0) + 1
    out = {"definition": "mỗi entry: (1/n)·Σ_{k=1..min(5,n)} 1/k với n = số ứng viên của entry; entry 0 ứng viên = 0; "
                         "trung bình trên Q (entry có nhãn của partition), không phải trên bài"}
    for part in ("valid", "test"):
        rows = [(r["arxiv_id"], expected_random_rr(n_of.get((r["arxiv_id"], r["citation_key"]), 0)))
                for r in ctx.labels_in[part].to_pylist()]
        man = [v for a, v in rows if a in ctx.manual_papers]
        aut = [v for a, v in rows if a in ctx.auto_papers]
        mean = lambda xs: float(np.mean(xs)) if xs else None
        out[part] = {"mrr_at_5": mean([v for _, v in rows]), "entries": len(rows),
                     "manual": {"mrr_at_5": mean(man), "entries": len(man)},
                     "auto": {"mrr_at_5": mean(aut), "entries": len(aut)}}
    return out


def _data_summary(ctx: _Context) -> dict:
    rows = ctx.labels.to_pylist()
    out = {"papers_by_partition": {p: len(v) for p, v in ctx.papers.items()},
           "publication_coverage_by_partition_and_pool": {p: ctx.pool_coverage(p) for p in ctx.papers}}
    out["labeled_entries_by_partition"] = {
        p: sum(1 for r in rows if ctx.part_of.get(r["arxiv_id"]) == p) for p in ("train", "valid", "test")}
    out["labeled_entries_by_partition_and_pool"] = {
        p: {s: sum(1 for r in rows if ctx.part_of.get(r["arxiv_id"]) == p and ctx.pool_of[r["arxiv_id"]] == s)
            for s in ("manual", "auto")} for p in ("train", "valid", "test")}
    return out


def _validate_candidate_matrix(pairs, queries, references, assigned):
    """Check the query × reference product before fitting or evaluating."""
    if queries is None:
        queries = pairs.select(KEY_COLUMNS[:2]).group_by(KEY_COLUMNS[:2]).aggregate([])
    if references is not None:
        validate_pairs(queries, references, pairs)
        return
    if "candidate_count" not in pairs.column_names:
        raise ValueError("[pairs] candidate_count or references.parquet is required to verify the candidate matrix")
    # Pair keys are already unique. A common paper-wide reference union of size n
    # and exactly n rows for each query imply identical candidate sets.
    ref_counts = dict(column_rows(pairs.group_by("arxiv_id").aggregate(
        [("ref_arxiv_id", "count_distinct")]), ["arxiv_id", "ref_arxiv_id_count_distinct"]))
    counts = pairs.group_by(KEY_COLUMNS[:2]).aggregate([
        ("ref_arxiv_id", "count"), ("candidate_count", "min"), ("candidate_count", "max"),
        ("candidate_count", "count")])
    remaining = set(column_rows(queries, KEY_COLUMNS[:2]))
    for paper, key, actual, low, high, declared in column_rows(counts, counts.column_names):
        if (paper, key) not in remaining:
            raise ValueError(f"[pairs] unknown query {(paper, key)}")
        remaining.remove((paper, key))
        if not (actual == ref_counts[paper] == low == high == declared):
            raise ValueError(f"[pairs] incomplete candidate matrix for {(paper, key)}: "
                             f"{actual} pairs, {ref_counts[paper]} distinct paper references, "
                             f"candidate_count={low}..{high}")
    for paper, key in remaining:
        if paper in assigned or paper in ref_counts:
            raise ValueError(f"[pairs] no candidates for {(paper, key)}; supply references.parquet "
                             "to verify a publication with zero candidates")


def run_experiments(*, pairs: pa.Table, labels: pa.Table, splits: pa.Table,
                    manual_publications: pa.Table, auto_publications: pa.Table, seed: int, output_dir,
                    masked_pairs: dict[float, pa.Table] | None = None, difficulty=None,
                    queries: pa.Table | None = None, references: pa.Table | None = None, mask_seed=2026) -> Path:
    """Chạy toàn bộ thí nghiệm và ghi `<output_dir>/experiments.json`; trả đường dẫn file.

    `masked_pairs`: {tỉ lệ che: bảng pairs đã tính lại đặc trưng với che}. Không truyền thì mục `mask` là skipped.
    `manual_publications`, `auto_publications`: sổ đăng ký chính thức, kể cả publication chưa có nhãn.
    Không sửa dữ liệu đầu vào.
    """
    for name, t in (("pairs", pairs), ("labels", labels), ("splits", splits)):
        validate_table(name, t)
    assigned = set(splits["arxiv_id"].to_pylist())
    if missing := set(labels["arxiv_id"].to_pylist()) - assigned:
        raise ValueError(f"[splits] thiếu partition cho bài có nhãn {min(missing)}")
    validate_ground_truth_candidates(labels, pairs)
    _validate_candidate_matrix(pairs, queries, references, assigned)
    ctx = _Context(labels, splits, manual_publications=manual_publications, auto_publications=auto_publications)
    ctx.difficulty = difficulty
    exps: dict = {"title_baseline": _title_baseline(ctx, pairs, seed)}
    lr_rec, lr_model = _fit_select(ctx, pairs, estimator="logreg", grid=LR_GRID, features=None, seed=seed,
                                   name="logistic_regression")
    exps["logistic_regression"] = lr_rec
    try:
        exps["lightgbm_ranker"] = _fit_select(ctx, pairs, estimator="lgbm_ranker", grid=LGBM_GRID, features=None,
                                              seed=seed, name="lightgbm_lambdarank")[0]
    except ImportError as e:
        exps["lightgbm_ranker"] = {"status": "skipped", "reason": f"không import được lightgbm: {e}"}
    exps["ablation"] = _ablation(ctx, pairs, lr_model, lr_rec, seed)
    exps["mask"] = _mask(ctx, masked_pairs, seed, pairs, mask_seed)
    result = {
        "metadata": {"seed": seed, "commit": _git_commit(), "versions": _versions(), "n_bootstrap": N_BOOT,
                     "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")},
        "data_summary": _data_summary(ctx),
        "random_baseline": _random_baseline(ctx, pairs),
        "candidate_distribution": {**_candidate_distribution(ctx, pairs), **_arxiv_signal(ctx, pairs)},
        **exps,
    }
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "experiments.json"
    text = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    fd, tmp = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.chmod(tmp, 0o644)                                   # mkstemp tạo file 0600
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path
