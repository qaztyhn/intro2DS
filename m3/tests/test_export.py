"""Test cho export.py: xuất dataset Hugging Face và kiểm tra bằng check_dataset."""
import json
import hashlib
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from m3.src.contracts import HF_TABLES, fixture, make_table
from m3.src.export import EXTRA_SCHEMAS, HF_SCHEMAS, DatasetInputs, check_dataset, export_dataset
from m3.src.labels import AUTO_RULE_VERSION
from m3.src.pipeline import main
from m3.src.pairing import bibtex_checksums, sha256
from m3.src.provenance import M2_TABLES, matching_snapshot

P, P2, P3 = "2507.00001", "2507.00002", "2507.00003"
OTHER_REF = "2301.00077"   # chỉ tồn tại trong references của bài P2
ALL = [P, P2, P3]


def make_inputs(predictions="fixture") -> DatasetInputs:
    f = fixture()
    papers = make_table("papers", [{"arxiv_id": a, "title": f"Paper {a}"} for a in ALL])
    references = make_table("references", f["references"].to_pylist()
                            + [{"arxiv_id": P2, "ref_arxiv_id": OTHER_REF}])
    bibtex = make_table("bibtex", [{"arxiv_id": P, "citation_key": k, "entry_type": "article"} for k in ("q1", "q2", "q3")]
                        + [{"arxiv_id": P2, "citation_key": "q4", "entry_type": "article"}])
    elements = pa.Table.from_pylist([
        {"element_id": "2507-00001#root1", "arxiv_id": P, "kind": "document", "content": "root"},
        {"element_id": "2507-00001#s1", "arxiv_id": P, "kind": "sentence", "content": "Hello."},
        {"element_id": "2507-00002#root1", "arxiv_id": P2, "kind": "document", "content": "root"}],
        schema=EXTRA_SCHEMAS["elements"])
    hierarchy = pa.Table.from_pylist([
        {"arxiv_id": P, "version": 1, "element_id": "2507-00001#s1", "parent_id": "2507-00001#root1"}],
        schema=EXTRA_SCHEMAS["hierarchy"])
    preds = f["predictions"] if predictions == "fixture" else predictions
    return DatasetInputs(papers=papers, references=references, elements=elements, hierarchy=hierarchy,
                         bibtex=bibtex, splits=f["splits"], labels=f["labels"], predictions=preds)


def make_two_split_inputs() -> DatasetInputs:
    inputs = make_inputs()
    inputs.splits = make_table("splits", inputs.splits.to_pylist() + [dict(arxiv_id=P2, partition="valid")])
    inputs.labels = make_table("labels", inputs.labels.to_pylist() + [dict(
        arxiv_id=P2, citation_key="q4", groundtruth_arxiv_id=OTHER_REF,
        label_source="auto", member_id="24120058")])
    inputs.predictions = make_table("predictions", inputs.predictions.to_pylist() + [dict(
        arxiv_id=P2, citation_key="q4", partition="valid", groundtruth_arxiv_id=OTHER_REF,
        cand_1=OTHER_REF)])
    return inputs


def test_export_schema_and_row_counts(tmp_path):
    res = export_dataset(make_inputs(), output_dir=tmp_path / "ds", publication_ids=ALL)
    for name in HF_TABLES:
        files = sorted((tmp_path / "ds" / "data" / name).glob("*.parquet"))
        t = pa.concat_tables([pq.read_table(p) for p in files])
        assert t.schema.names == HF_SCHEMAS[name].names, name
        assert all(t.schema.field(n).type == HF_SCHEMAS[name].field(n).type for n in t.schema.names), name
        assert sum(pq.ParquetFile(p).metadata.num_rows for p in files) == t.num_rows == res.row_counts[name]
    assert check_dataset(tmp_path / "ds", publication_ids=ALL, splits=fixture()["splits"])["ok"]


def _replace_exported_reference_id(root, old, new):
    """Change already-exported IDs consistently, leaving all foreign keys intact."""
    columns = {"references": ["ref_arxiv_id"],
               "predictions": ["groundtruth_arxiv_id", *[f"cand_{i}" for i in range(1, 6)]]}
    for name, fields in columns.items():
        for path in (root / "data" / name).glob("*.parquet"):
            table = pq.read_table(path)
            rows = table.to_pylist()
            for row in rows:
                for field in fields:
                    if row[field] == old:
                        row[field] = new
            pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)


@pytest.mark.parametrize("bad_id", [
    "not-an-arxiv-id", "2413.12345", "2400.12345", "hep-th/9913001",
    "2401.123", "2401.123456", "๒๔๐๑.๑๒๓๔๕", "arXiv:2401.12345",
    "https://arxiv.org/abs/2401.12345", "https://arxiv.org/pdf/2401.12345.pdf",
    "2401.12345v2", " 2401.12345 ", "2401.12345\n", "", " ",
])
@pytest.mark.parametrize("preview", [False, True])
def test_checker_rejects_matching_invalid_reference_and_prediction_ids(tmp_path, bad_id, preview):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=1)
    assert check_dataset(root, publication_ids=ALL, splits=inputs.splits)["ok"]
    old = inputs.references["ref_arxiv_id"][0].as_py()
    _replace_exported_reference_id(root, old, bad_id)
    before = {path: sha256(path) for path in root.rglob("*.parquet")}
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits, preview=preview)
    assert not report["ok"]
    assert any("[references]" in e and "invalid base arXiv ID" in e and "ref_arxiv_id" in e
               for e in report["errors"])
    for field in ("groundtruth_arxiv_id", "cand_1"):
        assert any("[predictions]" in e and "invalid base arXiv ID" in e and field in e
                   for e in report["errors"])
    assert not any("không thuộc references" in e for e in report["errors"])
    # Validation reports aliases instead of silently normalizing published data.
    assert {path: sha256(path) for path in before} == before


def test_checker_rejects_invalid_reference_without_predictions(tmp_path):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    _replace_exported_reference_id(root, OTHER_REF, "2413.12345")
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert not report["ok"]
    assert any("[references]" in e and P2 in e and "invalid base arXiv ID" in e
               for e in report["errors"])


@pytest.mark.parametrize("field", ["groundtruth_arxiv_id", *[f"cand_{i}" for i in range(1, 6)]])
def test_checker_checks_syntax_of_every_prediction_id_column(tmp_path, field):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    path = next((root / "data/predictions").glob("*.parquet"))
    table = pq.read_table(path)
    rows = table.to_pylist()
    rows[0][field] = "not-an-arxiv-id"
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert not report["ok"]
    assert any("[predictions]" in e and "invalid base arXiv ID" in e and field in e
               for e in report["errors"])


@pytest.mark.parametrize("ref_id", ["0704.0001", "2401.12345", "hep-th/9901001", "math.GT/0309136"])
def test_checker_accepts_modern_and_legacy_references_outside_exported_papers(tmp_path, ref_id):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    assert ref_id not in ALL
    _replace_exported_reference_id(root, inputs.references["ref_arxiv_id"][0].as_py(), ref_id)
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert report["ok"], report["errors"]


@pytest.mark.parametrize("name", HF_TABLES)
@pytest.mark.parametrize("preview", [False, True])
def test_checker_checks_citing_id_syntax_in_every_table(tmp_path, name, preview):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    path = next((root / "data" / name).glob("*.parquet"))
    table = pq.read_table(path)
    rows = table.to_pylist()
    bad_id = "2513.00001"
    rows[0]["arxiv_id"] = bad_id
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
    report = check_dataset(root, publication_ids=[*ALL, bad_id], splits=inputs.splits, preview=preview)
    assert not report["ok"]
    assert any(f"[{name}]" in e and "invalid base arXiv ID in arxiv_id" in e
               for e in report["errors"])


@pytest.mark.parametrize("bad_id", [None, 250700001, "not-an-arxiv-id", "2507.00001v2"])
def test_checker_validates_publication_id_input_in_preview(tmp_path, bad_id):
    root = tmp_path / "dataset"
    export_dataset(make_inputs(), output_dir=root, publication_ids=ALL)
    report = check_dataset(root, publication_ids=[*ALL, bad_id], preview=True)
    assert not report["ok"]
    assert any("[publication_ids] invalid base arXiv ID" in e for e in report["errors"])


@pytest.mark.parametrize("preview", [False, True])
def test_checker_rejects_invalid_split_id_outside_member_slice(tmp_path, preview):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    splits = make_table("splits", inputs.splits.to_pylist() + [dict(arxiv_id="2513.00001", partition="valid")])
    report = check_dataset(root, publication_ids=ALL, splits=splits, preview=preview)
    assert not report["ok"]
    assert any("[splits] invalid base arXiv ID in arxiv_id" in e for e in report["errors"])


@pytest.mark.parametrize("arxiv_id,prefix", [
    ("0704.0001", "0704-0001"), ("hep-th/9901001", "hep-th__9901001"),
    ("math.GT/0309136", "math-GT__0309136"),
])
def test_checker_accepts_modern_and_legacy_citing_ids(tmp_path, arxiv_id, prefix):
    inputs = make_inputs()
    for name in (*HF_TABLES, "splits", "labels"):
        table = getattr(inputs, name)
        rows = table.to_pylist()
        for row in rows:
            if row["arxiv_id"] == P:
                row["arxiv_id"] = arxiv_id
                for field in ("element_id", "parent_id"):
                    if field in row:
                        row[field] = prefix + "#" + row[field].split("#", 1)[1]
        setattr(inputs, name, pa.Table.from_pylist(rows, schema=table.schema))
    root = tmp_path / "dataset"
    ids = [arxiv_id, P2, P3]
    export_dataset(inputs, output_dir=root, publication_ids=ids)
    report = check_dataset(root, publication_ids=ids, splits=inputs.splits)
    assert report["ok"], report["errors"]


@pytest.mark.parametrize("shard_size", [1, 100])
def test_check_dataset_reports_duplicate_elements(tmp_path, shard_size):
    from dataclasses import replace

    inputs = make_inputs()
    duplicate = inputs.elements.slice(0, 1)
    inputs = replace(inputs, elements=pa.concat_tables([inputs.elements, duplicate]))
    root = tmp_path / "ds"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=shard_size)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    assert any("[elements] duplicate" in e and duplicate["element_id"][0].as_py() in e
               for e in report["errors"])


@pytest.mark.parametrize("shard_size,version", [(100, 1), (1, 1), (1, None)])
def test_checker_reports_duplicate_hierarchy_edge(tmp_path, shard_size, version):
    inputs = make_inputs()
    edge = dict(inputs.hierarchy.to_pylist()[0], version=version)
    inputs.hierarchy = pa.Table.from_pylist([edge, edge], schema=inputs.hierarchy.schema)
    root = tmp_path / "ds"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=shard_size)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    assert any("[hierarchy] duplicate" in e and edge["element_id"] in e and edge["parent_id"] in e
               for e in report["errors"])


def test_same_hierarchy_edge_in_different_versions_is_valid(tmp_path):
    inputs = make_inputs()
    edge = inputs.hierarchy.to_pylist()[0]
    inputs.hierarchy = pa.Table.from_pylist([edge, dict(edge, version=2)], schema=inputs.hierarchy.schema)
    root = tmp_path / "ds"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=1)
    assert check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])["ok"]


def test_check_dataset_detects_candidate_from_other_paper(tmp_path):
    rows = fixture()["predictions"].to_pylist()
    rows[0]["cand_1"] = OTHER_REF                      # ID chỉ có ở bài P2
    bad = pa.Table.from_pylist(rows, schema=fixture()["predictions"].schema)
    export_dataset(make_inputs(bad), output_dir=tmp_path / "ds", publication_ids=ALL)
    r = check_dataset(tmp_path / "ds", publication_ids=ALL, splits=fixture()["splits"])
    assert not r["ok"] and any("không thuộc references" in e and "cand_1" in e for e in r["errors"])


def test_check_dataset_rejects_gaps_and_repeated_candidates(tmp_path):
    rows = fixture()["predictions"].to_pylist()
    rows[0]["cand_1"] = None
    rows[1]["cand_2"] = rows[1]["cand_1"]
    bad = make_table("predictions", rows)
    export_dataset(make_inputs(bad), output_dir=tmp_path / "ds", publication_ids=ALL)
    report = check_dataset(tmp_path / "ds", publication_ids=ALL, splits=fixture()["splits"])
    assert sum("cần 2 ứng viên khác nhau" in error for error in report["errors"]) == 2


def test_export_slices_by_publication_ids(tmp_path):
    export_dataset(make_inputs(), output_dir=tmp_path / "ds", publication_ids=[P])
    for name in HF_TABLES:
        t = pa.concat_tables([pq.read_table(p) for p in (tmp_path / "ds" / "data" / name).glob("*.parquet")])
        assert set(t["arxiv_id"].to_pylist()) <= {P}, name
    preds = pq.read_table(next((tmp_path / "ds" / "data" / "predictions").glob("*.parquet")))
    assert set(preds["partition"].to_pylist()) == {"test"}          # partition lấy từ splits chung
    assert check_dataset(tmp_path / "ds", publication_ids=[P], splits=fixture()["splits"])["ok"]


def test_dataset_card_has_six_configs_and_loads_streaming(tmp_path):
    export_dataset(make_inputs(), output_dir=tmp_path / "ds", publication_ids=ALL)
    readme = (tmp_path / "ds" / "README.md").read_text(encoding="utf-8")
    assert AUTO_RULE_VERSION in readme
    assert "auto_rule_v3" not in readme
    assert readme.count("config_name:") == 6
    assert not list((tmp_path / "ds").rglob("*.py"))              # không có script nạp tùy biến
    datasets = pytest.importorskip("datasets")
    for name in HF_TABLES:
        ds = datasets.load_dataset(str(tmp_path / "ds"), name, split="train", streaming=True)
        next(iter(ds), None)                                      # bảng rỗng trả None, không lỗi


def test_only_preview_can_export_empty_predictions(tmp_path):
    inputs = make_inputs(predictions=None)
    with pytest.raises(ValueError, match="cần kết quả"):
        export_dataset(inputs, output_dir=tmp_path / "ds", publication_ids=ALL)
    assert not (tmp_path / "ds").exists()
    res = export_dataset(inputs, output_dir=tmp_path / "ds", publication_ids=ALL, preview=True)
    assert res.row_counts["predictions"] == 0 and res.shard_counts["predictions"] == 1
    assert not check_dataset(tmp_path / "ds", publication_ids=ALL, splits=fixture()["splits"])["ok"]
    assert check_dataset(tmp_path / "ds", publication_ids=ALL, preview=True)["ok"]


def test_final_export_rejects_missing_predictions_and_mismatched_split(tmp_path):
    inputs = make_inputs()
    inputs.predictions = inputs.predictions.slice(0, 2)
    with pytest.raises(ValueError, match="thiếu 1"):
        export_dataset(inputs, output_dir=tmp_path / "ds", publication_ids=ALL)
    inputs.predictions = fixture()["predictions"]
    inputs.splits = make_table("splits", [{"arxiv_id": P, "partition": "valid"}])
    with pytest.raises(ValueError, match="partition hoặc ground truth"):
        export_dataset(inputs, output_dir=tmp_path / "ds", publication_ids=ALL)
    assert not (tmp_path / "ds").exists()


@pytest.fixture
def export_run(tmp_path):
    inputs = make_inputs()
    work, m2, labeling, model, output = (tmp_path / n for n in ("work", "m2", "labeling", "model", "output"))
    for path in (work, m2, labeling, model):
        path.mkdir()
    pq.write_table(fixture()["assignments"], work / "assignments.parquet")
    for name, path in (("papers", work), ("references", work), ("elements", m2), ("hierarchy", m2),
                       ("bibtex", m2), ("splits", labeling), ("labels", labeling)):
        pq.write_table(getattr(inputs, name), path / f"{name}.parquet")
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump({"seed": 2026, "members": ["24120058"],
                                     "paths": {"work_dir": str(work), "m2_dir": str(m2),
                                               "output_dir": str(output)}}), encoding="utf-8")
    args = ["--stage", "export", "--config", str(config), "--run-id", "demo", "--member", "24120058",
            "--labeling-dir", str(labeling), "--model-dir", str(model)]
    for name in ("pairs", "queries"):
        pq.write_table(fixture()[name], work / f"{name}.parquet")
    for name in ("manual_publications", "auto_publications"):
        pq.write_table(fixture()[name], labeling / f"{name}.parquet")
    (labeling / "label_meta.csv").write_text(
        f"arxiv_id,citation_key,difficulty\n{P},q1,easy\n{P},q2,hard\n", encoding="utf-8")
    m2_checksums = {name: bibtex_checksums(m2 / f"{name}.parquet") for name in M2_TABLES}
    m2_manifest = tmp_path / "tv2_checksums.json"
    m2_manifest.write_text(json.dumps(m2_checksums))
    pairing = tmp_path / "pairing.json"
    pairing.write_text(json.dumps({"snapshot_verified_against_tv2": True, "rule": AUTO_RULE_VERSION,
                                   **{f"{name}_sha256": hashes for name, hashes in m2_checksums.items()},
                                   "m2_manifest_sha256": sha256(m2_manifest),
                                   "catalog_sha256": {name: sha256(work / name) for name in ("papers.parquet", "references.parquet")}}))
    (labeling / "manifest.json").write_text(json.dumps({
        "complete": True, "pairing_manifest_verified": True, "snapshot_verified_against_tv2": True,
        "bibtex_snapshot_verified": True, "manual_fingerprints_verified": True,
        "rule": AUTO_RULE_VERSION,
        "input_table_sha256": {name: sha256(work / name) for name in ("pairs.parquet", "queries.parquet", "assignments.parquet")},
        "input_sha256": {str(pairing): sha256(pairing)},
        "output_sha256": {name: sha256(labeling / name) for name in
                          ("labels.parquet", "splits.parquet", "manual_publications.parquet", "auto_publications.parquet", "label_meta.csv")},
    }))
    args += ["--pairing-manifest", str(pairing)]
    return args, output / "demo" / "export_24120058", inputs


def write_model_fixture(tmp_path, predictions):
    model, labeling = tmp_path / "model", tmp_path / "labeling"
    pq.write_table(predictions, model / "predictions.parquet")
    for name in ("metrics.json", "experiments.json", "handoff_G4.md"):
        (model / name).write_text("synthetic test fixture", encoding="utf-8")
    label_manifest = json.loads((labeling / "manifest.json").read_bytes())
    source = {name: label_manifest["input_table_sha256"][name] for name in ("pairs.parquet", "queries.parquet")} | label_manifest["output_sha256"]
    prepared = {"stage": "prepare_model_input", "version": 1,
                "labeling_manifest_sha256": sha256(labeling / "manifest.json"),
                "source_sha256": source, "output_sha256": dict(source)}
    manifest = {"stage": "run_tv3", "version": 1, "complete": True, "scope": "all_entries",
                "prepared_input": prepared,
                "prepared_input_manifest_json": json.dumps(prepared, indent=2, sort_keys=True) + "\n",
                "prepared_input_manifest_sha256": hashlib.sha256((json.dumps(prepared, indent=2, sort_keys=True) + "\n").encode("utf-8")).hexdigest(),
                "input_sha256": {name.removesuffix(".parquet"): {name: digest} for name, digest in source.items()
                                 if name.endswith(".parquet")},
                "label_meta_sha256": source.get("label_meta.csv"),
                "output_sha256": {name: sha256(model / name) for name in
                                  ("predictions.parquet", "metrics.json", "experiments.json", "handoff_G4.md")}}
    (model / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def test_export_cli_connects_labeling_and_model_outputs(tmp_path, export_run):
    args, target, inputs = export_run
    model = tmp_path / "model"
    with pytest.raises(FileNotFoundError, match="predictions"):
        main(args)
    assert not target.exists()
    write_model_fixture(tmp_path, inputs.predictions)
    main(args)
    assert check_dataset(target / "dataset", publication_ids=ALL, splits=fixture()["splits"])["row_counts"]["predictions"] == 3
    exported = json.loads((target / "manifest.json").read_bytes())
    assert exported["matching_snapshot"]["papers_sha256"] == sha256(tmp_path / "work/papers.parquet")
    for name in ("elements", "hierarchy"):
        assert exported["matching_snapshot"][f"{name}_sha256"] == bibtex_checksums(tmp_path / f"m2/{name}.parquet")
    assert exported["matching_snapshot"]["m2_manifest_sha256"] == sha256(tmp_path / "tv2_checksums.json")
    assert exported["assignments_sha256"] == sha256(tmp_path / "work/assignments.parquet")
    assert exported["prepared_input_manifest_sha256"] == json.loads((model / "manifest.json").read_bytes())["prepared_input_manifest_sha256"]


@pytest.mark.parametrize("name,parent,field", [
    ("papers", "work", "title"), ("references", "work", "ref_title"), ("bibtex", "m2", "title"),
    ("elements", "m2", "content"), ("hierarchy", "m2", "parent_id"),
])
def test_final_export_rejects_changed_metadata_with_same_keys(tmp_path, export_run, name, parent, field):
    args, target, inputs = export_run
    write_model_fixture(tmp_path, inputs.predictions)
    path = tmp_path / parent / f"{name}.parquet"
    table = pq.read_table(path)
    rows = table.to_pylist()
    rows[0][field] = "Changed after matching"
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
    with pytest.raises(ValueError, match=f"{name}.*checksum"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("name", M2_TABLES)
def test_export_from_embedded_snapshot_checks_all_m2_shards(tmp_path, export_run, name):
    args, target, inputs = export_run
    write_model_fixture(tmp_path, inputs.predictions)
    path = tmp_path / f"m2/{name}.parquet"
    path.unlink()
    path.mkdir()
    for i, batch in enumerate(getattr(inputs, name).to_batches(max_chunksize=2)):
        pq.write_table(pa.Table.from_batches([batch]), path / f"{i}.parquet")
    label_path = tmp_path / "labeling/manifest.json"
    manifest = json.loads(label_path.read_text())
    pairing = tmp_path / "pairing.json"
    recorded = json.loads(pairing.read_bytes())
    recorded[f"{name}_sha256"] = bibtex_checksums(path)
    pairing.write_text(json.dumps(recorded))
    manifest["input_sha256"] = {str(pairing): sha256(pairing)}
    manifest["matching_snapshot"] = matching_snapshot(recorded, sha256(pairing))
    label_path.write_text(json.dumps(manifest))
    pairing.unlink()
    write_model_fixture(tmp_path, inputs.predictions)
    args = args[:args.index("--pairing-manifest")]
    main(args)
    assert json.loads((target / "manifest.json").read_text())["matching_snapshot"] == manifest["matching_snapshot"]
    args[args.index("--run-id") + 1] = "changed-shard"
    (path / "0.parquet").rename(path / "renamed.parquet")
    with pytest.raises(ValueError, match=f"{name} checksum"):
        main(args)


@pytest.mark.parametrize("first_owner", ["24120058", "another-member"])
def test_export_rejects_conflicting_owners_before_member_filter(tmp_path, export_run, first_owner):
    args, target, inputs = export_run
    write_model_fixture(tmp_path, inputs.predictions)
    rows = fixture()["assignments"].to_pylist()
    rows[-1]["member_id"] = first_owner
    rows.append(dict(rows[-1], member_id="third-member"))
    pq.write_table(make_table("assignments", rows), tmp_path / "work/assignments.parquet")
    with pytest.raises(ValueError, match="assignments.*checksum"):
        main(args)
    assert not target.exists()


def test_export_rejects_unlinked_pairing_manifest(tmp_path, export_run):
    args, target, inputs = export_run
    write_model_fixture(tmp_path, inputs.predictions)
    path = tmp_path / "pairing.json"
    path.write_text(path.read_text() + "\n")
    with pytest.raises(ValueError, match="pairing manifest checksum"):
        main(args)
    assert not target.exists()


def test_predictions_scope_changes_row_count(tmp_path):
    a = export_dataset(make_inputs(), output_dir=tmp_path / "a", publication_ids=ALL, predictions_scope="all_entries")
    b = export_dataset(make_inputs(), output_dir=tmp_path / "b", publication_ids=ALL,
                       predictions_scope="labeled_only", preview=True)
    assert (a.row_counts["predictions"], b.row_counts["predictions"]) == (3, 2)   # q3 chưa có nhãn
    with pytest.raises(ValueError):
        export_dataset(make_inputs(), output_dir=tmp_path / "c", publication_ids=ALL, predictions_scope="x")


def test_no_internal_tables_and_output_dir_must_be_new(tmp_path):
    export_dataset(make_inputs(), output_dir=tmp_path / "ds", publication_ids=ALL)
    assert {p.name for p in (tmp_path / "ds" / "data").iterdir()} == set(HF_TABLES)
    with pytest.raises(FileExistsError):
        export_dataset(make_inputs(), output_dir=tmp_path / "ds", publication_ids=ALL)


@pytest.mark.parametrize("nested", [False, True])
def test_read_table_filters_papers_in_parquet_shards(tmp_path, nested):
    import pyarrow.compute as pc
    from m3.src.pipeline import read_table
    table = make_inputs().bibtex
    folder = tmp_path / "shards" if nested else tmp_path
    folder.mkdir(exist_ok=True)
    for i, batch in enumerate(table.to_batches(max_chunksize=2)):
        pq.write_table(pa.Table.from_batches([batch]), folder / f"{i}.parquet")
    full = read_table(tmp_path)
    assert read_table(tmp_path, [P2]).equals(full.filter(pc.equal(full["arxiv_id"], P2)))
    assert read_table(tmp_path, []).num_rows == 0


@pytest.mark.parametrize("name", ["papers", "references", "bibtex"])
def test_checker_rejects_duplicate_catalog_keys_across_shards(tmp_path, name):
    root = tmp_path / "ds"
    export_dataset(make_inputs(), output_dir=root, publication_ids=ALL, rows_per_shard=1)
    folder = root / "data" / name
    (folder / "extra.parquet").write_bytes(next(folder.glob("part-*.parquet")).read_bytes())
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    assert any(f"[{name}] duplicate" in error for error in report["errors"])


def test_checker_reports_missing_shard(tmp_path):
    root = tmp_path / "ds"
    export_dataset(make_inputs(), output_dir=root, publication_ids=ALL)
    next((root / "data" / "bibtex").glob("*.parquet")).unlink()
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"] and any("[bibtex]" in error for error in report["errors"])


@pytest.mark.parametrize("verified", [False, None, "true"])
def test_final_export_rejects_unverified_tv2_snapshot(tmp_path, export_run, verified):
    args, target, inputs = export_run
    label_path = tmp_path / "labeling/manifest.json"
    manifest = json.loads(label_path.read_bytes())
    manifest["snapshot_verified_against_tv2"] = verified
    label_path.write_text(json.dumps(manifest))
    write_model_fixture(tmp_path, inputs.predictions)
    with pytest.raises(ValueError, match="snapshot_verified_against_tv2"):
        main(args)
    assert not target.exists()
    main(args + ["--preview"])
    assert json.loads((target / "manifest.json").read_bytes())["preview"] is True


@pytest.mark.parametrize("change", ["predictions", "labeling", "pairs", "queries", "labels", "splits",
                                    "manual_publications", "auto_publications", "missing_manifest"])
def test_final_export_rejects_mixed_model_run(tmp_path, export_run, change):
    args, target, inputs = export_run
    manifest = write_model_fixture(tmp_path, inputs.predictions)
    path = tmp_path / "model/manifest.json"
    if change == "predictions":
        rows = inputs.predictions.to_pylist()
        rows[0]["cand_1"], rows[0]["cand_2"] = rows[0]["cand_2"], rows[0]["cand_1"]
        pq.write_table(pa.Table.from_pylist(rows, schema=inputs.predictions.schema), tmp_path / "model/predictions.parquet")
    elif change == "labeling":
        manifest["prepared_input"]["labeling_manifest_sha256"] = "0" * 64
    elif change == "missing_manifest":
        path.unlink()
        with pytest.raises(FileNotFoundError, match="manifest.json"):
            main(args)
        assert not target.exists()
        return
    else:
        manifest["input_sha256"][change][change + ".parquet"] = "0" * 64
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="differs from embedded" if change == "labeling" else "checksum"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("change", ["missing_digest", "wrong_digest", "embedded_content", "raw_text"])
def test_final_export_rejects_inconsistent_prepared_manifest(tmp_path, export_run, change):
    args, target, inputs = export_run
    manifest = write_model_fixture(tmp_path, inputs.predictions)
    if change == "missing_digest":
        del manifest["prepared_input_manifest_sha256"]
    elif change == "wrong_digest":
        manifest["prepared_input_manifest_sha256"] = "0" * 64
    elif change == "embedded_content":
        manifest["prepared_input"]["extra"] = "changed"
    else:
        manifest["prepared_input_manifest_json"] += "\n"
    (tmp_path / "model/manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="prepared.input.manifest"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_legacy_model_manifest_checks_original_writer_hash(tmp_path, export_run, newline):
    args, target, inputs = export_run
    manifest = write_model_fixture(tmp_path, inputs.predictions)
    raw = manifest.pop("prepared_input_manifest_json").replace("\n", newline)
    manifest["prepared_input_manifest_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    (tmp_path / "model/manifest.json").write_text(json.dumps(manifest))
    main(args)
    assert target.exists()


def test_legacy_snapshot_requires_original_pairing_to_recover_papers_checksum(tmp_path, export_run):
    args, target, inputs = export_run
    label_path = tmp_path / "labeling/manifest.json"
    manifest = json.loads(label_path.read_bytes())
    pairing = tmp_path / "pairing.json"
    manifest["matching_snapshot"] = matching_snapshot(json.loads(pairing.read_bytes()), sha256(pairing))
    del manifest["matching_snapshot"]["papers_sha256"]
    label_path.write_text(json.dumps(manifest))
    write_model_fixture(tmp_path, inputs.predictions)
    with pytest.raises(ValueError, match="papers checksum"):
        main(args[:args.index("--pairing-manifest")])
    assert not target.exists()
    main(args)
    assert json.loads((target / "manifest.json").read_bytes())["matching_snapshot"]["papers_sha256"] == sha256(tmp_path / "work/papers.parquet")


def test_pairing_without_papers_checksum_cannot_be_exported_as_final(tmp_path, export_run):
    args, target, inputs = export_run
    pairing = tmp_path / "pairing.json"
    data = json.loads(pairing.read_bytes())
    del data["catalog_sha256"]["papers.parquet"]
    pairing.write_text(json.dumps(data))
    label_path = tmp_path / "labeling/manifest.json"
    manifest = json.loads(label_path.read_bytes())
    manifest["input_sha256"][str(pairing)] = sha256(pairing)
    label_path.write_text(json.dumps(manifest))
    write_model_fixture(tmp_path, inputs.predictions)
    with pytest.raises(ValueError, match="papers checksum"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("field", ["elements_sha256", "hierarchy_sha256", "m2_manifest_sha256"])
@pytest.mark.parametrize("embedded", [False, True])
def test_final_export_rejects_legacy_incomplete_m2_provenance(tmp_path, export_run, field, embedded):
    args, target, inputs = export_run
    pairing_path = tmp_path / "pairing.json"
    data = json.loads(pairing_path.read_bytes())
    del data[field]
    pairing_path.write_text(json.dumps(data))
    label_path = tmp_path / "labeling/manifest.json"
    manifest = json.loads(label_path.read_bytes())
    manifest["input_sha256"][str(pairing_path)] = sha256(pairing_path)
    if embedded:
        manifest["matching_snapshot"] = matching_snapshot(data, sha256(pairing_path))
        args = args[:args.index("--pairing-manifest")]
    label_path.write_text(json.dumps(manifest))
    write_model_fixture(tmp_path, inputs.predictions)
    with pytest.raises(ValueError, match="M2 snapshot"):
        main(args)
    assert not target.exists()
    # A legacy run may still be inspected, but current files do not retroactively
    # establish the snapshot used when the run was created.
    main(args + ["--preview"])
    exported = json.loads((target / "manifest.json").read_bytes())
    assert exported["preview"] is True
    assert exported["snapshot_verified_against_tv2"] is False
    assert exported["matching_snapshot"] is None


@pytest.mark.parametrize("name", ["manual_publications", "auto_publications"])
def test_final_export_requires_registry_model_provenance(tmp_path, export_run, name):
    args, target, inputs = export_run
    manifest = write_model_fixture(tmp_path, inputs.predictions)
    del manifest["input_sha256"][name]
    (tmp_path / "model/manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=f"{name}.*checksum"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("change", ["owner", "missing_publication", "extra_publication"])
def test_final_export_uses_original_member_assignments(tmp_path, export_run, change):
    args, target, inputs = export_run
    write_model_fixture(tmp_path, inputs.predictions)
    path = tmp_path / "work/assignments.parquet"
    rows = pq.read_table(path).to_pylist()
    if change == "owner":
        rows[-1]["member_id"] = "another-member"
    elif change == "missing_publication":
        rows.pop()
    else:
        rows.append(dict(arxiv_id="2507.99999", member_id="24120058"))
    pq.write_table(make_table("assignments", rows), path)
    with pytest.raises(ValueError, match="assignments.*checksum"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("source", ["labeling", "pairing"])
@pytest.mark.parametrize("old_rule", [None, "auto_rule_v1", "auto_rule_v6"])
def test_final_export_rejects_old_or_unknown_label_rule(tmp_path, export_run, source, old_rule):
    args, target, inputs = export_run
    path = tmp_path / ("labeling/manifest.json" if source == "labeling" else "pairing.json")
    data = json.loads(path.read_bytes())
    if old_rule is None:
        data.pop("rule")
    else:
        data["rule"] = old_rule
    path.write_text(json.dumps(data))
    if source == "pairing":
        label_path = tmp_path / "labeling/manifest.json"
        label_data = json.loads(label_path.read_bytes())
        label_data["input_sha256"][str(path)] = sha256(path)
        label_path.write_text(json.dumps(label_data))
    write_model_fixture(tmp_path, inputs.predictions)
    with pytest.raises(ValueError, match=f"{source} rule must be"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("change", ["model_digest", "prepared_source", "prepared_output"])
def test_final_export_rejects_unlinked_label_difficulty_metadata(tmp_path, export_run, change):
    args, target, inputs = export_run
    manifest = write_model_fixture(tmp_path, inputs.predictions)
    if change == "model_digest":
        manifest["label_meta_sha256"] = "0" * 64
    else:
        section = "source_sha256" if change == "prepared_source" else "output_sha256"
        manifest["prepared_input"][section].pop("label_meta.csv")
        raw = json.dumps(manifest["prepared_input"], indent=2, sort_keys=True) + "\n"
        manifest["prepared_input_manifest_json"] = raw
        manifest["prepared_input_manifest_sha256"] = hashlib.sha256(raw.encode()).hexdigest()
    (tmp_path / "model/manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="label_meta.csv checksum"):
        main(args)
    assert not target.exists()


@pytest.mark.parametrize("version", [None, 0, -1])
def test_checker_rejects_invalid_hierarchy_versions(tmp_path, version):
    inputs = make_inputs()
    rows = [dict(row, version=version) for row in inputs.hierarchy.to_pylist()]
    inputs.hierarchy = pa.Table.from_pylist(rows, schema=inputs.hierarchy.schema)
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    assert any("version must be a positive integer" in error for error in report["errors"])


@pytest.mark.parametrize("case", ["self_loop", "cycle", "non_document_root", "multiple_roots"])
def test_checker_rejects_broken_hierarchy_graph(tmp_path, case):
    inputs = make_inputs()
    rows = inputs.hierarchy.to_pylist()
    elements = inputs.elements.to_pylist()
    edge = rows[0]
    if case == "self_loop":
        edge["parent_id"] = edge["element_id"]
        diagnostic = "self-loop"
    elif case == "cycle":
        rows.append(dict(edge, element_id=edge["parent_id"], parent_id=edge["element_id"]))
        diagnostic = "cycle"
    elif case == "non_document_root":
        elements[0]["kind"] = "section"
        diagnostic = "not a document"
    else:
        elements.append(dict(elements[0], element_id="2507-00001#other-root"))
        rows.append(dict(edge, parent_id="2507-00001#other-root"))
        diagnostic = "expected one document root"
    inputs.elements = pa.Table.from_pylist(elements, schema=inputs.elements.schema)
    inputs.hierarchy = pa.Table.from_pylist(rows, schema=inputs.hierarchy.schema)
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=1)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    assert any(diagnostic in error for error in report["errors"])


@pytest.mark.parametrize("shard_size", [1, 100])
def test_checker_rejects_multiple_parents_in_same_version(tmp_path, shard_size):
    inputs = make_inputs()
    elements = inputs.elements.to_pylist()
    elements.extend(dict(elements[1], element_id=f"2507-00001#section{i}", kind="section") for i in (1, 2))
    rows = [dict(arxiv_id=P, version=1, element_id=f"2507-00001#section{i}", parent_id="2507-00001#root1")
            for i in (1, 2)]
    rows.extend(dict(arxiv_id=P, version=1, element_id="2507-00001#s1", parent_id=f"2507-00001#section{i}")
                for i in (1, 2))
    inputs.elements = pa.Table.from_pylist(elements, schema=inputs.elements.schema)
    inputs.hierarchy = pa.Table.from_pylist(rows, schema=inputs.hierarchy.schema)
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=shard_size)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    # A single-root acyclic graph still violates the tree contract here.
    assert report["n_errors"] == 1
    error = report["errors"][0]
    assert f"[hierarchy] {P} v1:" in error
    assert "2507-00001#s1" in error and "multiple parents" in error


@pytest.mark.parametrize("shard_size", [1, 100])
def test_checker_allows_shared_element_with_different_parents_across_versions(tmp_path, shard_size):
    inputs = make_inputs()
    elements = inputs.elements.to_pylist()
    elements.append(dict(elements[0], element_id="2507-00001#root2"))
    elements.extend(dict(elements[1], element_id=f"2507-00001#section{i}", kind="section") for i in (1, 2))
    rows = [dict(arxiv_id=P, version=i, element_id=f"2507-00001#section{i}", parent_id=f"2507-00001#root{i}")
            for i in (1, 2)]
    rows.extend(dict(arxiv_id=P, version=i, element_id="2507-00001#s1", parent_id=f"2507-00001#section{i}")
                for i in (1, 2))
    inputs.elements = pa.Table.from_pylist(elements, schema=inputs.elements.schema)
    inputs.hierarchy = pa.Table.from_pylist(rows, schema=inputs.hierarchy.schema)
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=shard_size)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert report["ok"], report["errors"]


def test_checker_requires_exact_declared_nullability(tmp_path):
    root = tmp_path / "dataset"
    export_dataset(make_inputs(), output_dir=root, publication_ids=ALL)
    path = next((root / "data/papers").glob("*.parquet"))
    table = pq.read_table(path)
    changed_schema = pa.schema([field.with_nullable(True) for field in table.schema])
    pq.write_table(table.cast(changed_schema), path)
    report = check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"] and any("[papers] sai schema" in error for error in report["errors"])


def test_checker_validates_legacy_publication_element_prefix(tmp_path):
    legacy = "hep-th/9901001"
    inputs = make_inputs()
    inputs.papers = make_table("papers", inputs.papers.to_pylist() + [dict(arxiv_id=legacy)])
    inputs.elements = pa.Table.from_pylist(inputs.elements.to_pylist() + [
        dict(arxiv_id=legacy, element_id="unrelated#root1", kind="document", content="Document")],
        schema=inputs.elements.schema)
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=[*ALL, legacy])
    report = check_dataset(root, publication_ids=[*ALL, legacy], splits=fixture()["splits"])
    assert not report["ok"] and any("unrelated#root1" in error for error in report["errors"])


def test_checker_requires_assigned_papers_but_allows_no_tex_outputs(tmp_path):
    root = tmp_path / "dataset"
    # P3 has a papers row but legitimately no elements, hierarchy or bibliography.
    export_dataset(make_inputs(), output_dir=root, publication_ids=ALL)
    assert check_dataset(root, publication_ids=ALL, splits=fixture()["splits"])["ok"]
    missing = check_dataset(root, publication_ids=[*ALL, "2507.99999"], splits=fixture()["splits"])
    assert not missing["ok"]
    assert any("[papers] thiếu 1 bài được giao" in error for error in missing["errors"])


@pytest.mark.parametrize("shard_size", [1, 100])
def test_checker_detects_entire_missing_split_publication(tmp_path, shard_size):
    inputs = make_two_split_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=shard_size)
    assert check_dataset(root, publication_ids=ALL, splits=inputs.splits)["ok"]
    # Drop EVERY prediction for P2 while P1's predictions remain. With one-row
    # shards this removes whole files; with a shared shard it removes only rows.
    for path in (root / "data/predictions").glob("*.parquet"):
        table = pq.read_table(path)
        remaining = [r for r in table.to_pylist() if r["arxiv_id"] != P2]
        if remaining:
            pq.write_table(pa.Table.from_pylist(remaining, schema=table.schema), path)
        else:
            path.unlink()
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert not report["ok"]
    assert report["row_counts"]["predictions"] == 3
    assert any("thiếu 1 entry" in error and P2 in error and "q4" in error for error in report["errors"])


@pytest.mark.parametrize("shard_size", [1, 100])
def test_checker_rejects_split_publication_missing_bibtex_and_predictions(tmp_path, shard_size):
    inputs = make_two_split_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL, rows_per_shard=shard_size)
    original = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert original["ok"]
    # Remove both sources of entry keys for P2, keeping papers/references and
    # P1's complete matching output. The original split must still require P2.
    for name in ("bibtex", "predictions"):
        for path in (root / "data" / name).glob("*.parquet"):
            table = pq.read_table(path)
            remaining = [r for r in table.to_pylist() if r["arxiv_id"] != P2]
            if remaining:
                pq.write_table(pa.Table.from_pylist(remaining, schema=table.schema), path)
            else:
                path.unlink()
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert not report["ok"]
    assert any("[splits]" in error and "thiếu BibTeX" in error and P2 in error for error in report["errors"])
    assert report["row_counts"]["bibtex"] == report["row_counts"]["predictions"] == 3
    for name in ("papers", "references"):
        assert report["row_counts"][name] == original["row_counts"][name]
    assert check_dataset(root, publication_ids=ALL, splits=inputs.splits, preview=True)["ok"]


def test_official_checker_requires_independent_splits(tmp_path):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    report = check_dataset(root, publication_ids=ALL)
    assert not report["ok"]
    assert any("requires independent splits" in error for error in report["errors"])
    assert check_dataset(root, publication_ids=ALL, preview=True)["ok"]
    assert check_dataset(root, publication_ids=ALL, splits=inputs.splits)["ok"]


@pytest.mark.parametrize("change", ["duplicate_key", "invalid_partition", "null_partition", "wrong_schema", "not_table"])
def test_checker_validates_independent_split_input(tmp_path, change):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    rows = inputs.splits.to_pylist()
    if change == "duplicate_key":
        rows.append(dict(rows[0]))
    elif change == "invalid_partition":
        rows[0]["partition"] = "validation"
    elif change == "null_partition":
        rows[0]["partition"] = None
    splits = make_table("splits", rows)
    if change == "wrong_schema":
        splits = pa.table({"arxiv_id": [P], "partition": [1]})
    elif change == "not_table":
        splits = rows
    report = check_dataset(root, publication_ids=ALL, splits=splits)
    assert not report["ok"]
    assert any("[splits]" in error for error in report["errors"])


def test_checker_scopes_global_split_to_member_publications(tmp_path):
    inputs = make_two_split_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=[P, P3])
    # P2 belongs to the trusted global split but is outside the exported slice.
    # P3 is assigned to this slice and has no matching task, so needs no predictions.
    report = check_dataset(root, publication_ids=[P, P3], splits=inputs.splits)
    assert report["ok"], report["errors"]
    assert report["row_counts"]["papers"] == 2
    assert report["row_counts"]["predictions"] == 3
    assert {p.name for p in (root / "data").iterdir()} == set(HF_TABLES)


@pytest.mark.parametrize("change", ["out_of_split", "wrong_partition"])
def test_checker_compares_publication_partition_to_independent_splits(tmp_path, change):
    inputs = make_inputs()
    root = tmp_path / "dataset"
    export_dataset(inputs, output_dir=root, publication_ids=ALL)
    path = next((root / "data/predictions").glob("*.parquet"))
    rows = pq.read_table(path).to_pylist()
    if change == "out_of_split":
        # A genuine BibTeX key and candidate belonging to a nonmatching paper.
        rows.append(dict(arxiv_id=P2, citation_key="q4", partition="valid", cand_1=OTHER_REF))
        diagnostic = "không thuộc splits"
    else:
        # All rows agree with each other but disagree with the trusted split.
        for row in rows:
            row["partition"] = "train"
        diagnostic = "khác splits"
    pq.write_table(make_table("predictions", rows), path)
    report = check_dataset(root, publication_ids=ALL, splits=inputs.splits)
    assert not report["ok"]
    assert any(diagnostic in error for error in report["errors"])


@pytest.mark.parametrize("flag", ["bibtex_snapshot_verified", "manual_fingerprints_verified"])
@pytest.mark.parametrize("value", [None, False, "true", 1])
def test_final_export_requires_verified_bibtex_and_manual_fingerprints(tmp_path, export_run, flag, value):
    args, target, inputs = export_run
    path = tmp_path / "labeling/manifest.json"
    manifest = json.loads(path.read_bytes())
    if value is None:
        manifest.pop(flag)
    else:
        manifest[flag] = value
    path.write_text(json.dumps(manifest))
    write_model_fixture(tmp_path, inputs.predictions)
    with pytest.raises(ValueError, match=f"{flag} must be true"):
        main(args)
    assert not target.exists()
    main(args + ["--preview"])
    assert json.loads((target / "manifest.json").read_bytes())["preview"] is True
