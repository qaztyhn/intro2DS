"""Xuất dataset Hugging Face (6 bảng Parquet) cho MỘT lát cắt publication_ids."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from itertools import groupby

import re
import sqlite3
import tempfile
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from m3.src.labels import AUTO_RULE_VERSION
from m3.src.contracts import HF_TABLES, SCHEMAS, validate_table
from m1.src.schema import valid_arxiv_id
from m1.src.utils.common import paper_key
from m2.src.parsing.hierarchy_graph import find_cycle

STR = pa.string()

# Schema theo parsing.md (contract chưa có hai bảng này)
EXTRA_SCHEMAS = {
    "elements": pa.schema([
        pa.field("element_id", STR, nullable=False), pa.field("arxiv_id", STR, nullable=False),
        pa.field("kind", pa.dictionary(pa.int32(), STR)), pa.field("content", STR)]),
    "hierarchy": pa.schema([
        pa.field("arxiv_id", STR, nullable=False), pa.field("version", pa.int32()),
        pa.field("element_id", STR, nullable=False), pa.field("parent_id", STR, nullable=False)]),
}
HF_SCHEMAS = {t: EXTRA_SCHEMAS.get(t) or SCHEMAS[t] for t in HF_TABLES}

SORT_KEYS = {
    "papers": ["arxiv_id"], "references": ["arxiv_id", "ref_arxiv_id"],
    "elements": ["arxiv_id", "element_id"], "hierarchy": ["arxiv_id", "version", "element_id"],
    "bibtex": ["arxiv_id", "citation_key"], "predictions": ["arxiv_id", "citation_key"],
}


@dataclass
class DatasetInputs:
    """Các bảng đầu vào đã nạp sẵn dưới dạng pa.Table."""
    papers: pa.Table
    references: pa.Table
    elements: pa.Table
    hierarchy: pa.Table
    bibtex: pa.Table
    splits: pa.Table                     # split chung toàn nhóm (bảng nội bộ, không xuất)
    labels: pa.Table
    predictions: pa.Table | None = None  # Chỉ được bỏ qua khi preview=True.


@dataclass
class ExportResult:
    output_dir: Path
    row_counts: dict[str, int]
    shard_counts: dict[str, int]


def _filter_by_pub(t: pa.Table, ids: Iterable[str]) -> pa.Table:
    mask = pc.is_in(t["arxiv_id"], value_set=pa.array(sorted(set(ids)), STR))
    return t.filter(mask)


def _finalize(name: str, t: pa.Table) -> pa.Table:
    schema = HF_SCHEMAS[name]
    t = t.select(schema.names).cast(schema)
    # M2 encodes document position in hierarchy row order before dropping position.
    if name != "hierarchy":
        t = t.sort_by([(c, "ascending") for c in SORT_KEYS[name]])
    if name in SCHEMAS:
        validate_table(name, t)
    return t


def _predictions(inputs: DatasetInputs, ids, scope: str, *, preview: bool) -> pa.Table:
    if scope not in {"all_entries", "labeled_only"}:
        raise ValueError(f"[predictions] predictions_scope không hợp lệ: {scope}")
    if inputs.predictions is None and not preview:
        raise ValueError("[predictions] cần kết quả từ m3.src.run_tv3 để xuất bản cuối")
    t = inputs.predictions if inputs.predictions is not None else SCHEMAS["predictions"].empty_table()
    t = _filter_by_pub(t, ids)
    if not preview:
        return t

    # partition lấy từ splits chung; bài không có trong splits thì không có dòng predictions
    part = {r["arxiv_id"]: r["partition"] for r in inputs.splits.to_pylist()}
    arx = t["arxiv_id"].to_pylist()
    keep = pa.array([a in part for a in arx], pa.bool_())
    t = t.filter(keep)
    arx = t["arxiv_id"].to_pylist()
    idx = t.schema.get_field_index("partition")
    t = t.set_column(idx, "partition", pa.array([part[a] for a in arx], STR))
    if scope == "labeled_only":
        lab = {(r["arxiv_id"], r["citation_key"]) for r in inputs.labels.to_pylist()}
        keys = zip(t["arxiv_id"].to_pylist(), t["citation_key"].to_pylist())
        t = t.filter(pa.array([k in lab for k in keys], pa.bool_()))
    return t


def _check_prediction_coverage(inputs: DatasetInputs, ids, bibtex: pa.Table,
                               predictions: pa.Table) -> None:
    splits = _filter_by_pub(inputs.splits, ids)
    labels = _filter_by_pub(inputs.labels, ids)
    validate_table("splits", splits)
    validate_table("labels", labels)
    if not splits.num_rows or not labels.num_rows:
        raise ValueError("[predictions] lát cắt cần có cả splits và labels trước khi xuất bản cuối")

    partitions = {row["arxiv_id"]: row["partition"] for row in splits.to_pylist()}
    bib_keys = {
        (row["arxiv_id"], row["citation_key"])
        for row in bibtex.select(["arxiv_id", "citation_key"]).to_pylist()
        if row["arxiv_id"] in partitions
    }
    truth = {
        (row["arxiv_id"], row["citation_key"]): row["groundtruth_arxiv_id"]
        for row in labels.select(["arxiv_id", "citation_key", "groundtruth_arxiv_id"]).to_pylist()
    }
    if orphan_labels := truth.keys() - bib_keys:
        raise ValueError(f"[labels] {len(orphan_labels)} nhãn thiếu entry trong bibtex/splits: {min(orphan_labels)}")
    if without_entries := partitions.keys() - {a for a, _ in bib_keys}:
        raise ValueError(f"[splits] {len(without_entries)} bài thiếu BibTeX: {min(without_entries)}")

    actual = set()
    for row in predictions.select(["arxiv_id", "citation_key", "partition", "groundtruth_arxiv_id"]).to_pylist():
        paper = row["arxiv_id"]
        key = (paper, row["citation_key"])
        actual.add(key)
        if row["partition"] != partitions.get(paper) or row["groundtruth_arxiv_id"] != truth.get(key):
            raise ValueError(f"[predictions] partition hoặc ground truth không khớp split/labels: {key}")
    missing, extra = bib_keys - actual, actual - bib_keys
    if missing or extra:
        raise ValueError(f"[predictions] thiếu {len(missing)}, thừa {len(extra)} entry; "
                         f"ví dụ: {min(missing or extra)}")


def _write_shards(table: pa.Table, schema: pa.Schema, out: Path, rows_per_shard: int) -> int:
    out.mkdir(parents=True, exist_ok=True)
    if table.num_rows == 0:
        pq.write_table(schema.empty_table(), out / "part-00000.parquet")
        return 1
    n = 0
    for start in range(0, table.num_rows, rows_per_shard):
        pq.write_table(table.slice(start, rows_per_shard), out / f"part-{n:05d}.parquet")
        n += 1
    return n


def _dataset_card(member: str, ids: list[str]) -> str:
    cfgs = "\n".join(
        f"- config_name: {t}\n  data_files:\n  - split: train\n    path: data/{t}/*.parquet" for t in HF_TABLES)
    return f"""---
pretty_name: arXiv reference matching
task_categories:
- text-ranking
configs:
{cfgs}
---

# arXiv reference matching dataset

Member: {member}. Assigned publication IDs: {ids[0] if ids else 'none'} to {ids[-1] if ids else 'none'} ({len(ids)} assigned IDs; bounds do not imply continuity).
This export contains the citing publications assigned to one member.

| Configuration | Contents |
| --- | --- |
| papers | Metadata for citing publications |
| references | Candidate cited papers for each citing paper |
| elements | Parsed document elements |
| hierarchy | Parent–child relationships between elements |
| bibtex | Bibliography entries keyed by citing paper and citation key |
| predictions | Entry ground truth when available, partition and ranked candidate IDs |

The Hugging Face loader exposes each table under its train split. In predictions, the
partition column records the shared group split by citing paper: train for fitting,
valid for reporting, test for held-out evaluation. Predictions on train papers are in-sample.

A null groundtruth_arxiv_id marks an unlabeled entry. cand_1 through cand_5 list the
top five in ranking order. Each non-null ID belongs to that citing paper's references.
Remaining slots are null when fewer than five candidates are available.

Manual labels record reviewed entry–reference matches. Automatic labels use {AUTO_RULE_VERSION}:
a unique explicit arXiv ID hit takes priority, followed by conservative title, author
and year rules. Ambiguous matches receive no label.

Reference metadata source: [Semantic Scholar Academic Graph](https://www.semanticscholar.org/product/api).
"""


def export_dataset(inputs: DatasetInputs, *, output_dir, publication_ids,
                   rows_per_shard: int = 100_000, predictions_scope: str = "all_entries",
                   preview: bool = False, member: str | None = None) -> ExportResult:
    out = Path(output_dir)
    if out.exists():
        raise FileExistsError(f"Thư mục đích phải mới, đã tồn tại: {out}")
    if rows_per_shard < 1:
        raise ValueError("rows_per_shard phải lớn hơn 0")
    if not preview and predictions_scope != "all_entries":
        raise ValueError("[predictions] bản xuất cuối cần scope all_entries")
    ids = sorted(set(publication_ids))
    tables = {
        "papers": inputs.papers, "references": inputs.references, "elements": inputs.elements,
        "hierarchy": inputs.hierarchy, "bibtex": inputs.bibtex,
        "predictions": _predictions(inputs, ids, predictions_scope, preview=preview),
    }
    final = {}
    for name in HF_TABLES:
        t = tables[name] if name == "predictions" else _filter_by_pub(tables[name], ids)
        final[name] = _finalize(name, t)
    if not preview:
        _check_prediction_coverage(inputs, ids, final["bibtex"], final["predictions"])
    shards = {name: _write_shards(final[name], HF_SCHEMAS[name], out / "data" / name, rows_per_shard)
              for name in HF_TABLES}
    (out / "README.md").write_text(_dataset_card(member or "Unspecified direct export", ids), encoding="utf-8")
    return ExportResult(out, {n: t.num_rows for n, t in final.items()}, shards)


def _shards(root: Path, name: str):
    return sorted((root / "data" / name).glob("*.parquet"))


def _rows(root: Path, name: str, columns=None):
    for path in _shards(root, name):
        for batch in pq.ParquetFile(path).iter_batches(batch_size=8192, columns=columns):
            yield from batch.to_pylist()


def check_dataset(output_dir, *, publication_ids, splits: pa.Table | None = None,
                  preview: bool = False) -> dict:
    """Check an export using independent splits for official prediction coverage.

    ``splits`` may contain the full group split; coverage is scoped to the supplied
    publication IDs. It must come from the trusted labeling run, never reconstructed
    from surviving predictions. Preview may omit it. No internal table is published.

    IDs must use M1's base-ID syntax, including in preview. This is an offline
    format check: it neither normalizes published values nor establishes existence.
    """
    root, ids = Path(output_dir), set(publication_ids)
    errors: list[str] = []
    counts: dict[str, int] = {}
    paper_ids: dict[str, set[str]] = {}
    for a in sorted(ids, key=repr):
        if not valid_arxiv_id(a):
            errors.append(f"[publication_ids] invalid base arXiv ID: {a!r}")
    expected_partitions = None
    if splits is None:
        if not preview:
            errors.append("[splits] official dataset validation requires independent splits from the labeling run")
    elif not isinstance(splits, pa.Table):
        errors.append("[splits] independent splits must be a pyarrow.Table")
    else:
        try:
            # Validate the complete source before selecting this member's slice.
            validate_table("splits", splits)
        except ValueError as exc:
            errors.append(f"[splits] invalid independent splits: {exc}")
        else:
            expected_partitions = {}
            for r in splits.to_pylist():
                a = r["arxiv_id"]
                if not valid_arxiv_id(a):
                    errors.append(f"[splits] invalid base arXiv ID in arxiv_id: {a!r}")
                if a in ids:
                    expected_partitions[a] = r["partition"]

    for name in HF_TABLES:
        counts[name] = 0
        paper_ids[name] = set()
        expected = HF_SCHEMAS[name]
        shards = _shards(root, name)
        if not shards:
            errors.append(f"[{name}] không có shard parquet")
        for path in shards:
            try:
                shard = pq.ParquetFile(path)
            except pa.ArrowInvalid as exc:
                errors.append(f"[{name}] invalid Parquet {path.name}: {exc}")
                continue
            schema = shard.schema_arrow
            if not schema.equals(expected, check_metadata=False):
                errors.append(f"[{name}] sai schema: {path}: {schema}")
                continue
            actual = 0
            for batch in shard.iter_batches(batch_size=8192, columns=["arxiv_id"]):
                actual += batch.num_rows
                if batch.column(0).null_count:
                    errors.append(f"[{name}] null arxiv_id in {path.name}")
                paper_ids[name].update(a for a in batch.column(0).to_pylist() if a is not None)
            counts[name] += actual
            if shard.metadata.num_rows != actual:
                errors.append(f"[{name}] tổng dòng shard {shard.metadata.num_rows} khác số dòng bảng {actual}")
        for a in sorted(paper_ids[name]):
            if not valid_arxiv_id(a):
                errors.append(f"[{name}] invalid base arXiv ID in arxiv_id: {a!r}")
        if extra := paper_ids[name] - ids:
            errors.append(f"[{name}] có arxiv_id ngoài publication_ids: {sorted(extra)[:5]}")
    if counts["papers"] > len(paper_ids["papers"]):
        errors.append("[papers] duplicate or null arxiv_id")
    if errors:
        return {"ok": False, "errors": errors[:50], "n_errors": len(errors), "row_counts": counts}
    if not preview and not counts["predictions"]:
        errors.append("[predictions] bản xuất cuối không có dòng dự đoán")

    # 2. không có bảng nội bộ, không có script nạp, README đúng 6 config
    present = {p.name for p in (root / "data").iterdir()} if (root / "data").exists() else set()
    if present != set(HF_TABLES):
        errors.append(f"thư mục data/ phải có đúng {sorted(HF_TABLES)}, nhận {sorted(present)}")
    if list(root.rglob("*.py")):
        errors.append("dataset không được chứa script nạp .py")
    readme = (root / "README.md").read_text(encoding="utf-8") if (root / "README.md").exists() else ""
    if "điền sau khi chạy" in readme.casefold():
        errors.append("README còn placeholder điền sau khi chạy")
    cfg = re.findall(r"config_name:\s*(\S+)", readme)
    if sorted(cfg) != sorted(HF_TABLES):
        errors.append(f"README phải có đúng 6 config_name {sorted(HF_TABLES)}, nhận {sorted(cfg)}")

    # 3. papers bao phủ mọi bài xuất hiện ở bảng khác
    papers = paper_ids["papers"]
    if not preview and (missing_papers := ids - papers):
        errors.append(f"[papers] thiếu {len(missing_papers)} bài được giao: {min(missing_papers)}")
    for name in HF_TABLES:
        missing = paper_ids[name] - papers
        if missing:
            errors.append(f"[papers] thiếu {len(missing)} bài có ở bảng {name}: {sorted(missing)[:5]}")

    # 4. predictions nối được với bibtex theo (arxiv_id, citation_key)
    bib_keys = set()
    for r in _rows(root, "bibtex", ["arxiv_id", "citation_key"]):
        key = (r["arxiv_id"], r["citation_key"])
        if not (key[1] or "").strip():
            errors.append(f"[bibtex] empty citation_key for {key[0]}")
        elif key in bib_keys:
            errors.append(f"[bibtex] duplicate key {key}")
        bib_keys.add(key)
    # A split paper cannot disappear by losing both its bibliography and predictions.
    if not preview and (without_entries := expected_partitions.keys() - {a for a, _ in bib_keys}):
        errors.append(f"[splits] {len(without_entries)} bài thiếu BibTeX: {min(without_entries)}")
    refs: dict[str, set[str]] = {}
    for r in _rows(root, "references", ["arxiv_id", "ref_arxiv_id"]):
        candidates = refs.setdefault(r["arxiv_id"], set())
        ref = r["ref_arxiv_id"]
        if not valid_arxiv_id(ref):
            errors.append(f"[references] {r['arxiv_id']}: invalid base arXiv ID in ref_arxiv_id: {ref!r}")
        elif ref in candidates:
            errors.append(f"[references] duplicate key {(r['arxiv_id'], ref)}")
        candidates.add(ref)
    candidate_cols = [f"cand_{i}" for i in range(1, 6)]
    cols = ["groundtruth_arxiv_id", *candidate_cols]
    seen_predictions = set()
    paper_partitions = {}
    for r in _rows(root, "predictions"):
        key = (r["arxiv_id"], r["citation_key"])
        partition = r["partition"]
        if partition not in {"train", "valid", "test"} or paper_partitions.setdefault(key[0], partition) != partition:
            errors.append(f"[predictions] {key}: partition không hợp lệ hoặc không nhất quán")
        if expected_partitions is not None:
            if key[0] not in expected_partitions:
                errors.append(f"[predictions] {key}: publication không thuộc splits đã xác minh")
            elif partition != expected_partitions[key[0]]:
                errors.append(f"[predictions] {key}: partition '{partition}' khác splits '{expected_partitions[key[0]]}'")
        if key not in bib_keys:
            errors.append(f"[predictions] {key} không có trong bibtex")
        if key in seen_predictions:
            errors.append(f"[predictions] {key} xuất hiện nhiều lần")
        seen_predictions.add(key)

        allowed = refs.get(r["arxiv_id"], set())
        if not preview:
            ranked = [r[c] for c in candidate_cols]
            count = min(len(candidate_cols), len(allowed))
            if (None in ranked[:count] or len(set(ranked[:count])) != count
                    or any(value is not None for value in ranked[count:])):
                errors.append(f"[predictions] {key}: cần {count} ứng viên khác nhau ở đầu danh sách")
        # 5. mọi ID ứng viên / groundtruth khác null phải thuộc references của CHÍNH bài
        for c in cols:
            v = r[c]
            if v is not None and not valid_arxiv_id(v):
                errors.append(f"[predictions] {key}: invalid base arXiv ID in {c}: {v!r}")
            if v is not None and v not in allowed:
                errors.append(f"[predictions] {key}: {c}='{v}' không thuộc references của bài {r['arxiv_id']}")

    if not preview:
        expected = {key for key in bib_keys if key[0] in expected_partitions}
        if missing := expected - seen_predictions:
            errors.append(f"[predictions] thiếu {len(missing)} entry theo bibtex/splits đã xác minh: {min(missing)}")

    # Disk-backed index supports hierarchy references across shards.
    with tempfile.TemporaryDirectory(prefix="m3-check-") as temp:
        db = sqlite3.connect(str(Path(temp) / "elements.sqlite"))
        try:
            db.execute("CREATE TABLE elements (paper TEXT NOT NULL, element TEXT NOT NULL, kind TEXT, "
                       "PRIMARY KEY (paper, element)) WITHOUT ROWID")
            for path in _shards(root, "elements"):
                for batch in pq.ParquetFile(path).iter_batches(
                        batch_size=8192, columns=["arxiv_id", "element_id", "kind"]):
                    for r in batch.to_pylist():
                        a, e = r["arxiv_id"], r["element_id"]
                        if a is None or e is None or not a.strip() or not e.strip():
                            errors.append("[elements] null publication or element key")
                            continue
                        if not e.startswith(paper_key(a) + "#") or not e.partition("#")[2]:
                            errors.append(f"[elements] element_id '{e}' không bắt đầu bằng '{paper_key(a)}#' kèm discriminant")
                        try:
                            db.execute("INSERT INTO elements VALUES (?, ?, ?)", (a, e, r["kind"]))
                        except sqlite3.IntegrityError:
                            errors.append(f"[elements] duplicate (arxiv_id, element_id): {(a, e)}")
            db.commit()
            db.execute("CREATE TABLE edges (paper TEXT, version INTEGER, child TEXT, parent TEXT, "
                       "PRIMARY KEY (paper, version, child, parent)) WITHOUT ROWID")
            for r in _rows(root, "hierarchy", ["arxiv_id", "version", "element_id", "parent_id"]):
                a, version = r["arxiv_id"], r["version"]
                edge = (a, version, r["element_id"], r["parent_id"])
                if version is None or version < 1:
                    errors.append(f"[hierarchy] {a}: version must be a positive integer, got {version}")
                if edge[2] == edge[3]:
                    errors.append(f"[hierarchy] {a} v{version}: self-loop at {edge[2]}")
                # Arrow versions are int32 or null. A text sentinel keeps null-version edges unique in SQLite.
                if None not in (edge[0], edge[2], edge[3]):
                    try:
                        db.execute("INSERT INTO edges VALUES (?, ?, ?, ?)",
                                   (a, version if version is not None else "unversioned", edge[2], edge[3]))
                    except sqlite3.IntegrityError:
                        errors.append(f"[hierarchy] duplicate edge {edge}")
                for c in ("element_id", "parent_id"):
                    if db.execute("SELECT 1 FROM elements WHERE paper=? AND element=?", (a, r[c])).fetchone() is None:
                        errors.append(f"[hierarchy] {a} v{r['version']}: {c}='{r[c]}' không có trong elements")
            # Each publication/version must be a tree. A deduplicated element
            # may have different parents across versions, never within one.
            rows = db.execute("SELECT paper, version, child, parent FROM edges ORDER BY paper, version, child, parent")
            for (a, version), group in groupby(rows, key=lambda row: row[:2]):
                parents = {}
                for _, _, child, parent in group:
                    parents.setdefault(child, set()).add(parent)
                for child, parent_ids in parents.items():
                    if len(parent_ids) > 1:
                        errors.append(f"[hierarchy] {a} v{version}: {child} has multiple parents "
                                      f"in this version: {sorted(parent_ids)}")
                kinds = dict(db.execute("SELECT element, kind FROM elements WHERE paper=?", (a,)))
                roots = set().union(*parents.values()) - parents.keys()
                if len(roots) != 1:
                    errors.append(f"[hierarchy] {a} v{version}: expected one document root, found {len(roots)}")
                for root in roots:
                    if root in kinds and kinds[root] != "document":
                        errors.append(f"[hierarchy] {a} v{version}: root {root} is not a document")
                if any(kinds.get(child) == "document" for child in parents):
                    errors.append(f"[hierarchy] {a} v{version}: document root cannot be a child")
                if (cycle := find_cycle(parents)) is not None:
                    errors.append(f"[hierarchy] {a} v{version}: cycle through {cycle}")
        finally:
            db.close()

    return {"ok": not errors, "errors": errors[:50], "n_errors": len(errors), "row_counts": counts}
