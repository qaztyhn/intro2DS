"""Lệnh tích hợp của pipeline M3.

Ví dụ:
  python -m m3.src.pipeline --stage export --member 24120058 --run-id r1 --config m3/configs/members.yaml
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
import yaml

from m3.src.contracts import SCHEMAS
from m3.src.export import DatasetInputs, check_dataset, export_dataset
from m3.src.provenance import git_commit, git_dirty

# ---------------------------------------------------------------- tiện ích chung
def load_config(path) -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for key in ("seed", "paths", "members"):
        if key not in cfg:
            raise ValueError(f"[config] thiếu khóa '{key}' trong {path}")
    for key in ("m2_dir", "work_dir", "output_dir"):
        if key not in cfg["paths"]:
            raise ValueError(f"[config] thiếu paths.{key} trong {path}")
    return cfg


def read_table(path, ids=None) -> pa.Table:
    """Đọc một file .parquet hoặc một thư mục shard."""
    p = Path(path)
    if p.is_dir() and not any(p.glob("*.parquet")):
        raise FileNotFoundError(f"Thư mục không có shard parquet: {p}")
    if not p.exists():
        raise FileNotFoundError(f"Thiếu file đầu vào: {p}")
    if ids is not None:
        return ds.dataset(p, format="parquet").to_table(filter=ds.field("arxiv_id").isin(pa.array(ids, type=pa.string())))
    return pq.read_table(p)


def find_table(base: Path, name: str) -> Path:
    """Tìm <base>/<name>.parquet hoặc thư mục <base>/<name>/."""
    for cand in (base / f"{name}.parquet", base / name):
        if cand.exists():
            return cand
    raise FileNotFoundError(f"Thiếu bảng '{name}' trong {base} (file {name}.parquet hoặc thư mục {name}/)")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_manifest(path: Path, *, stage: str, seed: int, run_id: str, files_root: Path, extra: dict) -> dict:
    """Ghi manifest.json: stage, seed, commit, danh sách file parquet kèm số dòng và sha256."""
    files = []
    for f in sorted(files_root.rglob("*.parquet")):
        files.append({"path": str(f.relative_to(files_root)),
                      "rows": pq.ParquetFile(f).metadata.num_rows,
                      "sha256": sha256_file(f)})
    manifest = {"stage": stage, "seed": seed, "run_id": run_id, "commit": git_commit(),
                "git_dirty": git_dirty(), "files": files, **extra}
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


# ---------------------------------------------------------------- stage export
def member_publication_ids(assignments: pa.Table, member_id: str) -> list[str]:
    rows = assignments.to_pylist()
    ids = sorted(r["arxiv_id"] for r in rows if r["member_id"] == member_id)
    if not ids:
        raise ValueError(f"[assignments] thành viên {member_id} không có bài nào được giao")
    return ids


def stage_export(cfg: dict, args) -> Path:
    if not args.member:
        raise ValueError("stage export cần --member <member_id>")
    if args.member not in cfg["members"]:
        raise ValueError(f"[config] thành viên {args.member} không có trong danh sách members")
    m2, work = Path(cfg["paths"]["m2_dir"]), Path(cfg["paths"]["work_dir"])
    ids = member_publication_ids(read_table(find_table(work, "assignments")), args.member)

    labeling_dir = args.labeling_dir or work
    model_dir = args.model_dir or work
    if args.preview:
        try:
            predictions = read_table(find_table(model_dir, "predictions"), ids)
        except FileNotFoundError:
            predictions = None
        try:
            labels = read_table(find_table(labeling_dir, "labels"), ids)
        except FileNotFoundError:
            if args.predictions_scope == "labeled_only":
                raise
            labels = SCHEMAS["labels"].empty_table()
    else:
        predictions = read_table(find_table(model_dir, "predictions"), ids)
        labels = read_table(find_table(labeling_dir, "labels"), ids)

    inputs = DatasetInputs(
        papers=read_table(find_table(work, "papers"), ids),
        references=read_table(find_table(work, "references"), ids),
        elements=read_table(find_table(m2, "elements"), ids),
        hierarchy=read_table(find_table(m2, "hierarchy"), ids),
        bibtex=read_table(find_table(m2, "bibtex"), ids),
        splits=read_table(find_table(labeling_dir, "splits"), ids),
        labels=labels,
        predictions=predictions,
    )

    stage_dir = Path(cfg["paths"]["output_dir"]) / args.run_id / f"export_{args.member}"
    if stage_dir.exists():
        raise FileExistsError(stage_dir)
    stage_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".export-", dir=stage_dir.parent) as temp:
        staging = Path(temp) / stage_dir.name
        dataset = staging / "dataset"
        result = export_dataset(inputs, output_dir=dataset, publication_ids=ids,
                                rows_per_shard=args.rows_per_shard, predictions_scope=args.predictions_scope,
                                preview=args.preview, member=args.member)
        report = check_dataset(dataset, publication_ids=ids, preview=args.preview)
        if not report["ok"]:
            raise ValueError(f"[check_dataset] {report['n_errors']} lỗi, ví dụ: {report['errors'][:5]}")
        write_manifest(staging / "manifest.json", stage="export", seed=cfg["seed"], run_id=args.run_id,
                       files_root=dataset,
                       extra={"member": args.member, "n_publications": len(ids), "preview": args.preview,
                              "predictions_scope": args.predictions_scope, "row_counts": result.row_counts})
        staging.rename(stage_dir)
    dataset_dir = stage_dir / "dataset"
    print(f"Đã xuất {dataset_dir}: {result.row_counts}")
    return dataset_dir


# ---------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Xuất dataset M3 từ kết quả labeling và run_tv3")
    p.add_argument("--stage", required=True, choices=("export",))
    p.add_argument("--config", required=True)
    p.add_argument("--run-id", required=True, help="tên lần chạy, mỗi lần xuất cần một run-id mới")
    p.add_argument("--member", help="member_id của người cần xuất lát cắt (stage export)")
    p.add_argument("--labeling-dir", type=Path, help="Thư mục chứa labels/splits, mặc định paths.work_dir")
    p.add_argument("--model-dir", type=Path, help="Thư mục đầu ra run_tv3, mặc định paths.work_dir")
    p.add_argument("--preview", action="store_true", help="Cho phép bản xem trước thiếu predictions")
    p.add_argument("--predictions-scope", default="all_entries", choices=("all_entries", "labeled_only"),
                   help="labeled_only chỉ dùng với --preview")
    p.add_argument("--rows-per-shard", type=int, default=100_000)
    return p


def main(argv=None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.predictions_scope == "labeled_only" and not args.preview:
        parser.error("--predictions-scope labeled_only cần --preview")
    cfg = load_config(args.config)
    stage_export(cfg, args)


if __name__ == "__main__":
    main()
