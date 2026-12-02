"""Model xếp hạng và dự đoán top-5 cho reference matching (TV3).

- `fit_ranker`: chỉ học từ bài partition `train`; mặc định Pipeline(SimpleImputer, StandardScaler,
  LogisticRegression(class_weight="balanced")). `estimator="lgbm_ranker"` chọn LightGBM lambdarank.
- `predict_top5`: chấm điểm mọi cặp, CHỈ trong ứng viên của chính bài đó (D8), xếp (score giảm, ref_arxiv_id tăng),
  chỉ nối `groundtruth_arxiv_id` và `partition` SAU khi đã xếp hạng.

Chạy offline (D9): chỉ dùng pyarrow, numpy, pandas, scikit-learn, lightgbm. Không sửa dữ liệu đầu vào.
Lỗi dữ liệu là ValueError kèm tên bảng và khóa.
"""
from __future__ import annotations

import warnings
from collections import defaultdict

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
from bisect import insort
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .contracts import SCHEMAS, validate_table, column_rows

KEY_COLUMNS = ("arxiv_id", "citation_key", "ref_arxiv_id")
# Cột chứa thông tin nhãn/phân chia: tuyệt đối không được làm đặc trưng.
FORBIDDEN_FEATURES = frozenset({"groundtruth_arxiv_id", "label_source", "member_id", "partition"})
RULE_DIAGNOSTIC_PREFIX = "auto_"
ESTIMATORS = ("logreg", "lgbm_ranker")
SCOPES = ("all_entries", "labeled_only")
TOP_K = 5


# ---------------------------------------------------------------------------------------------
# Đặc trưng
# ---------------------------------------------------------------------------------------------
def _is_numeric(t: pa.DataType) -> bool:
    return pa.types.is_boolean(t) or pa.types.is_integer(t) or pa.types.is_floating(t)


def _as_float(col: pa.ChunkedArray) -> np.ndarray:
    """bool/int/float -> float64, null -> NaN."""
    return col.cast(pa.float64()).to_numpy()


def _feature_frame(pairs: pa.Table, names: list[str]) -> pd.DataFrame:
    return pd.DataFrame({n: _as_float(pairs.column(n)) for n in names})


def _candidate_features(pairs: pa.Table, features: list[str] | None) -> tuple[list[str], list[str], list[str]]:
    """(cột ứng viên, cột bị bỏ vì không phải số, cột chẩn đoán luật auto_*). Kiểm tra cột cấm và cột không tồn tại."""
    names = pairs.schema.names
    if features is None:
        banned = [n for n in names if n in FORBIDDEN_FEATURES]
        if banned:
            raise ValueError(f"[pairs] chứa cột cấm làm đặc trưng: {banned}")
        rest = [n for n in names if n not in KEY_COLUMNS]
        excluded_rule = [n for n in rest if n.startswith(RULE_DIAGNOSTIC_PREFIX)]
        rest_non_rule = [n for n in rest if not n.startswith(RULE_DIAGNOSTIC_PREFIX)]
        numeric = [n for n in rest_non_rule if _is_numeric(pairs.schema.field(n).type)]
        return numeric, [n for n in rest_non_rule if n not in numeric], excluded_rule
    features = list(features)
    rule_cols = [n for n in features if n.startswith(RULE_DIAGNOSTIC_PREFIX)]
    if rule_cols:
        raise ValueError(
            f"[features] cột chẩn đoán luật gán nhãn ({RULE_DIAGNOSTIC_PREFIX}*) không được làm đặc trưng "
            f"vì rò rỉ tín hiệu ID chưa che: {rule_cols}"
        )
    banned = [n for n in features if n in FORBIDDEN_FEATURES or n in KEY_COLUMNS]
    if banned:
        raise ValueError(f"[features] cột cấm hoặc cột khóa không được làm đặc trưng: {banned}")
    if len(set(features)) != len(features):
        raise ValueError(f"[features] có cột lặp: {features}")
    missing = [n for n in features if n not in names]
    if missing:
        raise ValueError(f"[pairs] thiếu cột đặc trưng yêu cầu: {missing}")
    bad = [n for n in features if not _is_numeric(pairs.schema.field(n).type)]
    if bad:
        raise ValueError(f"[features] cột không phải số/bool: {bad}")
    return features, [], []


# ---------------------------------------------------------------------------------------------
# Huấn luyện
# ---------------------------------------------------------------------------------------------
def _training_rows(pairs: pa.Table, labels: pa.Table, splits: pa.Table) -> tuple[pa.Table, np.ndarray, list[int]]:
    """Bảng pairs đã sắp theo khóa, y (0/1) và kích thước nhóm theo entry. Chỉ bài train, chỉ entry có nhãn."""
    train = {r["arxiv_id"] for r in splits.to_pylist() if r["partition"] == "train"}
    gt = {(r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"]
          for r in labels.to_pylist() if r["arxiv_id"] in train}
    paper_pairs = pairs.filter(pc.is_in(pairs["arxiv_id"], value_set=pa.array(sorted(train), pa.string())))
    joined = pc.binary_join_element_wise(paper_pairs["arxiv_id"], paper_pairs["citation_key"], "\x1f")
    wanted = pa.array([a + "\x1f" + k for a, k in gt], pa.string())
    table = paper_pairs.filter(pc.is_in(joined, value_set=wanted)).sort_by(
        [(c, "ascending") for c in KEY_COLUMNS])
    found = set()
    groups, targets = [], []
    prev = None
    for a, k, ref in column_rows(table, KEY_COLUMNS):
        entry = (a, k)
        hit = ref == gt[entry]
        if hit:
            found.add(entry)
        targets.append(int(hit))
        if entry == prev:
            groups[-1] += 1
        else:
            groups.append(1)
            prev = entry
    if missing := gt.keys() - found:
        entry = min(missing)
        raise ValueError(f"[labels] entry {entry}: groundtruth '{gt[entry]}' không có trong pairs")
    return table, np.asarray(targets, dtype=np.int8), groups


def fit_ranker(*, pairs: pa.Table, labels: pa.Table, splits: pa.Table, seed: int,
               features: list[str] | None = None, estimator: str = "logreg",
               params: dict | None = None) -> Pipeline:
    """Huấn luyện chỉ trên bài `train`. `params` truyền cho estimator (vd. {"C": 1.0} hoặc tham số LGBMRanker).

    Model trả về là Pipeline đã fit, kèm thuộc tính: `features_used_`, `features_dropped_` (toàn null trên tập train),
    `features_skipped_nonnumeric_`, `features_excluded_rule_`, `estimator_name_`, `seed_`, `train_counts_`.
    """
    if estimator not in ESTIMATORS:
        raise ValueError(f"[model] estimator '{estimator}' không thuộc {list(ESTIMATORS)}")
    for name, t in (("pairs", pairs), ("labels", labels), ("splits", splits)):
        validate_table(name, t)
    candidates, skipped, excluded_rule = _candidate_features(pairs, features)
    return _fit_prepared(_training_rows(pairs, labels, splits), candidates, skipped, excluded_rule,
                         seed=seed, estimator=estimator, params=params)


def _fit_prepared(prepared, candidates, skipped, excluded_rule, *, seed, estimator, params):
    """Fit one configuration using already-validated, train-only rows."""
    table, y, groups = prepared
    n_pos, n_neg = int(y.sum()), int(len(y) - y.sum())
    if n_pos == 0 or n_neg == 0:
        raise ValueError(f"[train] thiếu một lớp: {n_pos} mẫu dương, {n_neg} mẫu âm "
                         f"({len(groups)} entry có nhãn trong bài train)")
    X = _feature_frame(table, candidates)
    dropped = X.columns[X.isna().all()].tolist()
    used = [n for n in candidates if n not in dropped]
    if not used:
        raise ValueError(f"[pairs] không còn đặc trưng nào để huấn luyện; cột ứng viên={candidates}, "
                         f"bị bỏ vì toàn null={dropped}")
    X = X[used]
    params = dict(params or {})
    if estimator == "logreg":
        model = Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(**{"class_weight": "balanced", "max_iter": 1000,
                                          "random_state": seed, **params}))])
        model.fit(X, y)
    else:
        from lightgbm import LGBMRanker                      # import muộn: logreg không cần lightgbm
        model = Pipeline([("ranker", LGBMRanker(**{"objective": "lambdarank", "random_state": seed, "n_jobs": 1,
                                                   "deterministic": True, "force_row_wise": True,
                                                   "verbose": -1, **params}))])
        model.fit(X, y, ranker__group=groups)
    model.features_used_ = list(used)
    model.features_dropped_ = list(dropped)
    model.features_skipped_nonnumeric_ = list(skipped)
    model.features_excluded_rule_ = list(excluded_rule)
    model.estimator_name_ = estimator
    model.seed_ = seed
    model.train_counts_ = {"positive": n_pos, "negative": n_neg, "entries": len(groups)}
    return model


def feature_names(model: Pipeline) -> list[str]:
    names = getattr(model, "features_used_", None)
    if names is None:
        names = getattr(model, "feature_names_in_", None)
    if names is None:
        raise ValueError("[model] không có danh sách đặc trưng đã dùng (features_used_ / feature_names_in_)")
    return list(names)


def score_pairs(model: Pipeline, pairs: pa.Table) -> np.ndarray:
    """Điểm cho từng dòng pairs, chỉ từ các cột đặc trưng của model. Điểm càng cao càng có khả năng là cặp đúng."""
    names = feature_names(model)
    missing = [n for n in names if n not in pairs.schema.names]
    if missing:
        raise ValueError(f"[pairs] thiếu cột đặc trưng mà model đã dùng: {missing}")
    if pairs.num_rows == 0:
        return np.empty(0)
    X = _feature_frame(pairs, names)
    scores = model.decision_function(X) if hasattr(model, "decision_function") else model.predict(X)
    return np.asarray(scores, dtype=float)


# ---------------------------------------------------------------------------------------------
# Dự đoán
# ---------------------------------------------------------------------------------------------
def rank_candidates(pairs: pa.Table, scores: np.ndarray, k: int = TOP_K) -> dict[tuple[str, str], list[str]]:
    """Top-k ref_arxiv_id của từng entry: (score giảm, ref_arxiv_id tăng), bỏ ứng viên trùng. NaN xếp cuối."""
    if len(scores) != pairs.num_rows:
        raise ValueError("[scores] count differs from pairs")
    if k < 1:
        return {}
    best = defaultdict(list)
    _accumulate_topk(best, pairs, scores, k)
    return {entry: [item[2] for item in top] for entry, top in best.items()}


def _accumulate_topk(best, pairs, scores, k):
    for (a, key, ref), score in zip(column_rows(pairs, KEY_COLUMNS), scores):
        item = (bool(np.isnan(score)), 0.0 if np.isnan(score) else -float(score), ref)
        top = best[a, key]
        existing = next((i for i, value in enumerate(top) if value[2] == ref), None)
        if existing is not None:
            if top[existing] <= item:
                continue
            top.pop(existing)
        insort(top, item)
        if len(top) > k:
            top.pop()


def predict_top5(model: Pipeline, *, queries: pa.Table, pairs: pa.Table, labels: pa.Table,
                 splits: pa.Table, scope: str = "all_entries") -> pa.Table:
    """Bảng predictions theo `SCHEMAS["predictions"]`, sắp theo (arxiv_id, citation_key).

    scope="all_entries": mọi entry của bài có trong `splits`; "labeled_only": chỉ entry có trong `labels`.
    Bài có trong `queries` nhưng không có trong `splits` bị bỏ và ghi warning (contract chưa quy định).
    """
    if scope not in SCOPES:
        raise ValueError(f"[predictions] scope '{scope}' không thuộc {list(SCOPES)}")
    for name, t in (("queries", queries), ("pairs", pairs), ("labels", labels), ("splits", splits)):
        validate_table(name, t)
    query_keys = set(zip(queries.column("arxiv_id").to_pylist(), queries.column("citation_key").to_pylist()))
    for a, k, r in column_rows(pairs, KEY_COLUMNS):
        if (a, k) not in query_keys:
            raise ValueError(f"[pairs] entry {(a, k)} (ứng viên '{r}') không có trong queries")
    best = defaultdict(list)
    for batch in pairs.to_batches(max_chunksize=32768):
        table = pa.Table.from_batches([batch])
        _accumulate_topk(best, table, score_pairs(model, table), TOP_K)
    ranked = {key: [v[2] for v in values] for key, values in best.items()}
    # Từ đây mới nối partition và groundtruth.
    partition = {r["arxiv_id"]: r["partition"] for r in splits.to_pylist()}
    truth = {(r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"] for r in labels.to_pylist()}
    dropped = sorted({a for a, _ in query_keys if a not in partition})
    if dropped:
        warnings.warn(f"[predictions] bỏ {len(dropped)} bài không có trong splits: {dropped}", stacklevel=2)
    rows = []
    for a, k in sorted(query_keys):
        if a not in partition or (scope == "labeled_only" and (a, k) not in truth):
            continue
        cands = ranked.get((a, k), [])
        rows.append({"arxiv_id": a, "partition": partition[a], "citation_key": k,
                     "groundtruth_arxiv_id": truth.get((a, k)),
                     **{f"cand_{i + 1}": (cands[i] if i < len(cands) else None) for i in range(TOP_K)}})
    out = (pa.Table.from_pylist(rows, schema=SCHEMAS["predictions"]) if rows
           else SCHEMAS["predictions"].empty_table())
    validate_table("predictions", out)
    return out
