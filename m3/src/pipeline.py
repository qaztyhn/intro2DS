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

from m3.src.contracts import SCHEMAS, validate_table
from m3.src.export import DatasetInputs, check_dataset, export_dataset
from m3.src.labels import AUTO_RULE_VERSION
from m3.src.provenance import (bibtex_checksums, git_commit, git_dirty, matching_snapshot, sha256,
                               verify_m2_snapshot, verify_prepared_manifest)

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
    if p.is_dir() and not any(p.rglob("*.parquet")):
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


def write_manifest(path: Path, *, stage: str, seed: int, run_id: str, files_root: Path, extra: dict) -> dict:
    """Ghi manifest.json: stage, seed, commit, danh sách file parquet kèm số dòng và sha256."""
    files = []
    for f in sorted(files_root.rglob("*.parquet")):
        files.append({"path": str(f.relative_to(files_root)),
                      "rows": pq.ParquetFile(f).metadata.num_rows,
                      "sha256": sha256(f)})
    manifest = {"stage": stage, "seed": seed, "run_id": run_id, "commit": git_commit(),
                "git_dirty": git_dirty(), "files": files, **extra}
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


# ---------------------------------------------------------------- stage export
def member_publication_ids(assignments: pa.Table, member_id: str) -> list[str]:
    validate_table("assignments", assignments)
    rows = assignments.to_pylist()
    ids = sorted(r["arxiv_id"] for r in rows if r["member_id"] == member_id)
    if not ids:
        raise ValueError(f"[assignments] thành viên {member_id} không có bài nào được giao")
    return ids


def _export_snapshot(labeling_dir, pairing_path):
    label_raw = (labeling_dir / "manifest.json").read_bytes()
    manifest = json.loads(label_raw)
    if manifest.get("complete") is not True or manifest.get("pairing_manifest_verified") is not True:
        raise ValueError("[export] cần manifest labeling hoàn tất và đã kiểm tra manifest pairing")
    if manifest.get("rule") != AUTO_RULE_VERSION:
        raise ValueError(f"[export] labeling rule must be {AUTO_RULE_VERSION}; rerun pairing, labeling and modeling")
    if manifest.get("snapshot_verified_against_tv2") is not True:
        raise ValueError("[export] snapshot_verified_against_tv2 must be true for final export; use --preview for provisional data")
    for flag in ("bibtex_snapshot_verified", "manual_fingerprints_verified"):
        if manifest.get(flag) is not True:
            raise ValueError(f"[export] {flag} must be true; rerun labeling with the verified BibTeX snapshot "
                             "and reviewed manual fingerprints, then rerun preparation/modeling")
    snapshot = manifest.get("matching_snapshot")
    if pairing_path is not None:
        raw = pairing_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest not in manifest.get("input_sha256", {}).values():
            raise ValueError("[export] pairing manifest checksum differs from labeling")
        pairing = json.loads(raw)
        if pairing.get("rule") != AUTO_RULE_VERSION:
            raise ValueError(f"[export] pairing rule must be {AUTO_RULE_VERSION}; rerun pairing and downstream stages")
        if pairing.get("snapshot_verified_against_tv2") is not True:
            raise ValueError("[export] pairing snapshot_verified_against_tv2 must be true")
        original = matching_snapshot(pairing, digest)
        if snapshot is not None:
            # A legacy snapshot may lack papers_sha256. Only the original,
            # checksum-linked pairing manifest can supply that missing field.
            comparable = original if "papers_sha256" in snapshot else {
                k: v for k, v in original.items() if k != "papers_sha256"}
            if snapshot != comparable:
                raise ValueError("[export] pairing manifest differs from recorded matching snapshot")
        snapshot = original
    if not snapshot:
        raise ValueError("[export] cần --pairing-manifest của lượt labeling này")
    if not snapshot.get("papers_sha256"):
        raise ValueError("[export] missing papers checksum (papers_sha256); supply original --pairing-manifest "
                         "or rerun pairing/labeling if the original has no papers checksum")
    verify_m2_snapshot(snapshot)
    return snapshot, manifest, hashlib.sha256(label_raw).hexdigest()


def _read_verified_table(base, name, ids, expected):
    path = find_table(base, name)
    hashes = bibtex_checksums(path)
    if isinstance(expected, str):
        matches = list(hashes.values()) == [expected]
    elif isinstance(expected, dict) and path.is_file():
        matches = list(hashes.values()) == list(expected.values())
    else:
        matches = hashes == expected
    if not matches:
        raise ValueError(f"[export] {name} checksum differs from matching snapshot")
    files = [path] if path.is_file() else [path / shard for shard in hashes]
    selection = ds.field("arxiv_id").isin(pa.array(ids, type=pa.string())) if ids is not None else None
    table = ds.dataset(files, format="parquet").to_table(filter=selection)
    if hashes != bibtex_checksums(path):
        raise ValueError(f"[export] {name} checksum changed during export")
    return table


def _verify_model_run(model_dir, labeling_manifest, labeling_digest, snapshot):
    """Check the model run against the exact completed labeling and prepared inputs."""
    path = model_dir / "manifest.json"
    raw = path.read_bytes()
    manifest = json.loads(raw)
    if (manifest.get("stage") != "run_tv3" or manifest.get("version") != 1
            or manifest.get("complete") is not True or manifest.get("scope") != "all_entries"):
        raise ValueError("[export] invalid model manifest or predictions scope")
    prepared = manifest.get("prepared_input")
    if not isinstance(prepared, dict) or prepared.get("stage") != "prepare_model_input" or prepared.get("version") != 1:
        raise ValueError("[export] model needs verified prepare_model_input provenance")
    verify_prepared_manifest(prepared, manifest.get("prepared_input_manifest_sha256"),
                             raw_json=manifest.get("prepared_input_manifest_json"))
    if prepared.get("labeling_manifest_sha256") != labeling_digest:
        raise ValueError("[export] model labeling manifest checksum differs")
    source = prepared.get("source_sha256", {})
    prepared_outputs = prepared.get("output_sha256", {})
    actual_inputs = manifest.get("input_sha256", {})
    from m3.src.tools.prepare_model_input import _input_digest
    copied = ("labels.parquet", "splits.parquet", "manual_publications.parquet", "auto_publications.parquet")
    for name in ("pairs.parquet", "queries.parquet", *copied):
        expected = (_input_digest(labeling_manifest, name) if name in ("pairs.parquet", "queries.parquet")
                    else labeling_manifest.get("output_sha256", {}).get(name))
        if not expected or source.get(name) != expected:
            raise ValueError(f"[export] model source {name} checksum differs from labeling")
        filtered = prepared_outputs.get(name)
        if (not filtered or actual_inputs.get(Path(name).stem) != {name: filtered}
                or (name in copied and filtered != expected)):
            raise ValueError(f"[export] model input {name} checksum differs from prepared input")
    if "references" in actual_inputs:
        if actual_inputs["references"] != {"references.parquet": snapshot.get("references_sha256")}:
            raise ValueError("[export] model references checksum differs from matching snapshot")
    if manifest.get("label_meta_sha256") is not None:
        expected = labeling_manifest.get("output_sha256", {}).get("label_meta.csv")
        if (not expected or manifest["label_meta_sha256"] != expected
                or source.get("label_meta.csv") != expected
                or prepared_outputs.get("label_meta.csv") != expected):
            raise ValueError("[export] model label_meta.csv checksum differs from labeling/prepared input")
    outputs = manifest.get("output_sha256", {})
    # Check all run artifacts, not just the rankings, against this run's manifest.
    for name in ("predictions.parquet", "metrics.json", "experiments.json", "handoff_G4.md"):
        expected = outputs.get(name)
        if not expected or sha256(model_dir / name) != expected:
            raise ValueError(f"[export] model {name} checksum differs from model manifest")
    return manifest, hashlib.sha256(raw).hexdigest()


def stage_export(cfg: dict, args) -> Path:
    if not args.member:
        raise ValueError("stage export cần --member <member_id>")
    if args.member not in cfg["members"]:
        raise ValueError(f"[config] thành viên {args.member} không có trong danh sách members")
    m2, work = Path(cfg["paths"]["m2_dir"]), Path(cfg["paths"]["work_dir"])
    labeling_dir = args.labeling_dir or work
    model_dir = args.model_dir or work
    snapshot = None
    model_digest = labeling_digest = None
    assignments_digest = None
    if args.preview:
        ids = member_publication_ids(read_table(find_table(work, "assignments")), args.member)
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
        splits = read_table(find_table(labeling_dir, "splits"), ids)
        papers = read_table(find_table(work, "papers"), ids)
        references = read_table(find_table(work, "references"), ids)
        bibtex = read_table(find_table(m2, "bibtex"), ids)
        elements = read_table(find_table(m2, "elements"), ids)
        hierarchy = read_table(find_table(m2, "hierarchy"), ids)
    else:
        # Preserve the missing-predictions diagnostic for an unfinished model run.
        find_table(model_dir, "predictions")
        snapshot, label_manifest, labeling_digest = _export_snapshot(labeling_dir, args.pairing_manifest)
        from m3.src.tools.prepare_model_input import _input_digest
        assignments_digest = _input_digest(label_manifest, "assignments.parquet")
        assignments = _read_verified_table(work, "assignments", None, assignments_digest)
        ids = member_publication_ids(assignments, args.member)
        model_manifest, model_digest = _verify_model_run(model_dir, label_manifest, labeling_digest, snapshot)
        predictions = _read_verified_table(model_dir, "predictions", ids, model_manifest["output_sha256"]["predictions.parquet"])
        outputs = label_manifest.get("output_sha256", {})
        labels = _read_verified_table(labeling_dir, "labels", ids, outputs.get("labels.parquet"))
        splits = _read_verified_table(labeling_dir, "splits", ids, outputs.get("splits.parquet"))
        papers = _read_verified_table(work, "papers", ids, snapshot["papers_sha256"])
        references = _read_verified_table(work, "references", ids, snapshot.get("references_sha256"))
        bibtex = _read_verified_table(m2, "bibtex", ids, snapshot.get("bibtex_sha256"))
        elements = _read_verified_table(m2, "elements", ids, snapshot["elements_sha256"])
        hierarchy = _read_verified_table(m2, "hierarchy", ids, snapshot["hierarchy_sha256"])

    inputs = DatasetInputs(
        papers=papers,
        references=references,
        elements=elements,
        hierarchy=hierarchy,
        bibtex=bibtex,
        splits=splits,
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
        report = check_dataset(dataset, publication_ids=ids, splits=inputs.splits, preview=args.preview)
        if not report["ok"]:
            raise ValueError(f"[check_dataset] {report['n_errors']} lỗi, ví dụ: {report['errors'][:5]}")
        if not args.preview and (sha256(labeling_dir / "manifest.json") != labeling_digest
                                 or sha256(model_dir / "manifest.json") != model_digest):
            raise ValueError("[export] labeling or model manifest checksum changed during export")
        write_manifest(staging / "manifest.json", stage="export", seed=cfg["seed"], run_id=args.run_id,
                       files_root=dataset,
                       extra={"matching_snapshot": snapshot, "snapshot_verified_against_tv2": not args.preview,
                              "labeling_manifest_sha256": labeling_digest, "model_manifest_sha256": model_digest,
                              "prepared_input_manifest_sha256": model_manifest["prepared_input_manifest_sha256"] if not args.preview else None,
                              "model_predictions_sha256": model_manifest["output_sha256"]["predictions.parquet"] if not args.preview else None,
                              "member": args.member, "n_publications": len(ids), "preview": args.preview,
                              "assignments_sha256": assignments_digest,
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
    p.add_argument("--pairing-manifest", type=Path, help="Manifest pairing gốc nếu manifest labeling cũ thiếu checksum snapshot")
    p.add_argument("--model-dir", type=Path, help="Thư mục đầu ra run_tv3, mặc định paths.work_dir")
    p.add_argument("--preview", action="store_true", help="Xuất provisional để kiểm tra, không xác nhận snapshot/model provenance")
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
