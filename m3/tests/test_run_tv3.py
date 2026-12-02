"""`run_tv3.run` end-to-end trên dữ liệu tổng hợp (không phải dữ liệu thật), chạy khi chặn socket."""
import hashlib
from pathlib import Path
import json
import socket

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from m3.src import run_tv3
from m3.src.contracts import make_table, validate_table
from m3.src.evaluate import evaluate_mrr_at_5
from m3.src.run_tv3 import choose_model, main, run
from m3.tests.test_experiments import make_design, masked_versions

SEED = 2026


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_inputs(root, d, *, extra_query=True):
    root.mkdir(parents=True, exist_ok=True)
    queries = d["queries"]
    if extra_query:                                         # bài có query nhưng không có trong splits
        queries = make_table("queries", queries.to_pylist() + [{"arxiv_id": "2507.99999", "citation_key": "z"}])
    for name, table in (("pairs", d["pairs"]), ("labels", d["labels"]), ("splits", d["splits"]), ("queries", queries)):
        pq.write_table(table, root / f"{name}.parquet")
    for name in ("manual_publications", "auto_publications"):
        pq.write_table(d[name], root / f"{name}.parquet")
    return root


def write_masks(root, pairs):
    for frac, table in masked_versions(pairs).items():
        (root / f"mask_{frac:g}").mkdir(parents=True)
        pq.write_table(table, root / f"mask_{frac:g}" / "pairs.parquet")
    return root


@pytest.fixture(scope="module")
def design():
    return make_design()


@pytest.fixture(scope="module")
def full_run(design, tmp_path_factory):
    base = tmp_path_factory.mktemp("run_full")
    inp, masks = write_inputs(base / "in", design), write_masks(base / "masks", design["pairs"])
    with pytest.MonkeyPatch.context() as mp:                # toàn bộ lần chạy diễn ra khi mạng bị chặn
        def blocked(*a, **k):
            raise AssertionError("truy cập mạng bị chặn trong test offline")
        for fn in ("socket", "create_connection", "getaddrinfo"):
            mp.setattr(socket, fn, blocked)
        with pytest.raises(AssertionError):
            socket.socket()
        info = run(input_dir=inp, output_dir=base / "out", seed=SEED, masked_pairs_dir=masks)
    return base, inp, info


def test_five_files_written_and_nothing_else(full_run):
    base, _, info = full_run
    out = base / "out"
    assert sorted(p.name for p in out.iterdir()) == ["experiments.json", "handoff_G4.md", "manifest.json", "metrics.json", "predictions.parquet"]
    assert [p.name for p in base.iterdir() if p.name.startswith(".")] == []          # không để thư mục tạm
    assert info["predictions"] == str(out / "predictions.parquet")


def test_predictions_valid_and_cover_all_papers_in_splits(full_run, design):
    base, _, _ = full_run
    preds = pq.read_table(base / "out" / "predictions.parquet")
    validate_table("predictions", preds)
    assert pa.types.is_dictionary(preds.schema.field("partition").type)
    papers = {r["arxiv_id"] for r in design["splits"].to_pylist()}
    assert set(preds.column("arxiv_id").to_pylist()) == papers                      # all_entries: mọi bài trong splits
    assert preds.num_rows == design["queries"].num_rows
    assert {r["partition"] for r in preds.to_pylist()} == {"train", "valid", "test"}
    keys = list(zip(preds.column("arxiv_id").to_pylist(), preds.column("citation_key").to_pylist()))
    assert keys == sorted(keys)


def test_metrics_content_and_mrr_matches_independent_evaluation(full_run, design):
    base, _, _ = full_run
    out = base / "out"
    m = json.loads((out / "metrics.json").read_text())
    exp = json.loads((out / "experiments.json").read_text())
    assert m["seed"] == SEED and m["scope"] == "all_entries"
    assert m["selected_model"]["name"] in ("logistic_regression", "lightgbm_ranker") and m["selected_model"]["reason"]
    assert m["hyperparameters"] and m["features_used"] and "features_dropped_all_null" in m
    assert m["commit"] is None or isinstance(m["commit"], str)
    assert {"scikit-learn", "lightgbm", "pyarrow"} <= set(m["versions"])
    assert m["predictions"]["papers_in_queries_not_in_splits"] == ["2507.99999"]
    assert m["masked_pairs_levels"] == [0.0, 0.25, 0.5, 1.0]
    for blk in (m["test"], m["test"]["manual"], m["test"]["auto"]):
        assert blk["ci95"]["low"] <= blk["ci95"]["high"] and blk["entries"] > 0
    # MRR trong metrics = chấm lại độc lập từ predictions.parquet đã ghi
    preds = pq.read_table(out / "predictions.parquet")
    res = evaluate_mrr_at_5(predictions=preds, labels=design["labels"], splits=design["splits"],
                            manual=design["manual_publications"])
    assert (m["test"]["mrr_at_5"], m["test"]["entries"]) == (res.mrr_at_5, res.evaluated_entries)
    assert (m["test"]["manual"]["mrr_at_5"], m["test"]["auto"]["mrr_at_5"]) == (res.manual_mrr_at_5, res.auto_mrr_at_5)
    # model được chọn theo CV-MRR (hòa thì LR)
    lr, gb = exp["logistic_regression"]["selection"]["cv_mrr_at_5"], exp["lightgbm_ranker"]["selection"]["cv_mrr_at_5"]
    assert m["selected_model"]["name"] == ("lightgbm_ranker" if gb > lr else "logistic_regression")
    assert m["valid"] == exp[m["selected_model"]["name"]]["valid"]
    assert exp["mask"]["status"] == "ok"                                             # masked_pairs_dir đã được dùng


def test_handoff_has_paths_rows_sha256_and_checklist(full_run):
    base, inp, _ = full_run
    out = base / "out"
    text = (out / "handoff_G4.md").read_text()
    for name in ("predictions.parquet", "metrics.json", "experiments.json"):
        assert str(out.resolve() / name) in text and sha(out / name) in text
    assert f"{pq.ParquetFile(out / 'predictions.parquet').metadata.num_rows} (dòng dữ liệu)" in text
    assert f"--input {inp.resolve()} --output {out.resolve()} --seed {SEED} --scope all_entries --masked-pairs-dir" in text
    assert "predictions_scope: `all_entries`" in text and f"seed: `{SEED}`" in text
    for code in ("T3-1", "T3-2", "T3-3", "T3-4", "T3-5", "T3-6", "T3-7", "T3-8", "Tích hợp"):
        assert f"| {code} |" in text
    assert "python -m pytest m3/tests -q" in text and "TODO" not in text
    assert sha(inp / "pairs.parquet") in text


def test_same_seed_gives_identical_predictions_and_empty_existing_dir_is_rejected(full_run, design, tmp_path):
    base, inp, _ = full_run
    out2 = tmp_path / "out2"
    out2.mkdir()
    with pytest.raises(FileExistsError, match="không ghi đè"):
        run(input_dir=inp, output_dir=out2, seed=SEED)
    assert list(out2.iterdir()) == []
    out2.rmdir()
    run(input_dir=inp, output_dir=out2, seed=SEED)           # lần này không có masked_pairs
    assert sha(out2 / "predictions.parquet") == sha(base / "out" / "predictions.parquet")
    a, b = (json.loads((d / "metrics.json").read_text()) for d in (base / "out", out2))
    assert a["test"] == b["test"] and a["hyperparameters"] == b["hyperparameters"]
    assert json.loads((out2 / "experiments.json").read_text())["mask"]["status"] == "skipped"


def test_non_empty_output_dir_raises_and_is_untouched(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("giữ nguyên")
    with pytest.raises(FileExistsError, match="không ghi đè"):
        run(input_dir=inp, output_dir=out, seed=SEED)
    assert [p.name for p in out.iterdir()] == ["keep.txt"] and (out / "keep.txt").read_text() == "giữ nguyên"
    f = tmp_path / "afile"
    f.write_text("x")
    with pytest.raises(FileExistsError):
        run(input_dir=inp, output_dir=f, seed=SEED)


def test_missing_input_file_raises_and_creates_nothing(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    (inp / "queries.parquet").unlink()
    with pytest.raises(FileNotFoundError, match="queries.parquet"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in"]
    with pytest.raises(FileNotFoundError):
        run(input_dir=tmp_path / "nope", output_dir=tmp_path / "out", seed=SEED)


def test_input_tables_are_validated_on_read(design, tmp_path, monkeypatch):
    def must_not_run(**kw):
        raise AssertionError("run_experiments không được chạy khi bảng đầu vào không hợp lệ")

    monkeypatch.setattr(run_tv3, "run_experiments", must_not_run)         # lỗi phải đến từ bước đọc + validate
    inp = write_inputs(tmp_path / "in", design)
    bad = [{**r, "label_source": "robot"} for r in design["labels"].to_pylist()]
    pq.write_table(pa.Table.from_pylist(bad, schema=design["labels"].schema), inp / "labels.parquet")
    with pytest.raises(ValueError, match=r"\[labels\]"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert not (tmp_path / "out").exists()


def test_masked_pairs_dir_errors(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError, match="mask_"):
        run(input_dir=inp, output_dir=tmp_path / "o1", seed=SEED, masked_pairs_dir=tmp_path / "empty")
    (tmp_path / "half" / "mask_0.25").mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="pairs.parquet"):
        run(input_dir=inp, output_dir=tmp_path / "o2", seed=SEED, masked_pairs_dir=tmp_path / "half")
    with pytest.raises(FileNotFoundError):
        run(input_dir=inp, output_dir=tmp_path / "o3", seed=SEED, masked_pairs_dir=tmp_path / "missing")
    assert not any((tmp_path / n).exists() for n in ("o1", "o2", "o3"))


def test_invalid_scope_raises(design, tmp_path):
    with pytest.raises(ValueError, match="scope"):
        run(input_dir=write_inputs(tmp_path / "in", design), output_dir=tmp_path / "o", seed=SEED, scope="everything")


def test_failure_midway_leaves_no_output_and_no_temp_dir(design, tmp_path, monkeypatch):
    inp = write_inputs(tmp_path / "in", design)

    def boom(*, output_dir, **kw):
        (output_dir / "experiments.json").write_text("{}")
        raise RuntimeError("lỗi giữa chừng")

    monkeypatch.setattr(run_tv3, "run_experiments", boom)
    with pytest.raises(RuntimeError, match="giữa chừng"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in"]


def test_cli_with_labeled_only_scope(design, tmp_path, capsys):
    inp = write_inputs(tmp_path / "in", design)
    code = main(["--input", str(inp), "--output", str(tmp_path / "out"), "--scope", "labeled_only", "--seed", "7"])
    assert code == 0
    text = capsys.readouterr().out
    assert "MRR@5 test" in text and str(tmp_path / "out") in text
    m = json.loads((tmp_path / "out" / "metrics.json").read_text())
    assert m["seed"] == 7 and m["scope"] == "labeled_only"
    preds = pq.read_table(tmp_path / "out" / "predictions.parquet")
    assert preds.num_rows == design["labels"].num_rows == m["predictions"]["rows"]
    assert "predictions_scope: `labeled_only`" in (tmp_path / "out" / "handoff_G4.md").read_text()


def test_choose_model_tie_prefers_logistic_regression():
    def e(lr, gb):
        out = {"logistic_regression": {"selection": {"cv_mrr_at_5": lr}}}
        out["lightgbm_ranker"] = {"selection": {"cv_mrr_at_5": gb}} if gb is not None else {"status": "skipped", "reason": "x"}
        return out
    assert choose_model(e(0.8, 0.8))[0] == "logistic_regression"
    assert choose_model(e(0.8, 0.7))[0] == "logistic_regression"
    assert choose_model(e(0.8, 0.8001))[0] == "lightgbm_ranker"
    name, reason = choose_model(e(0.8, None))
    assert name == "logistic_regression" and "bị bỏ qua" in reason


def test_cli_reports_errors_with_exit_code_1(design, tmp_path, capsys):
    inp = write_inputs(tmp_path / "in", design)
    out = tmp_path / "out"
    out.mkdir()
    (out / "x").write_text("x")
    assert main(["--input", str(inp), "--output", str(out)]) == 1
    assert "FileExistsError" in capsys.readouterr().err
    assert main(["--input", str(tmp_path / "nope"), "--output", str(tmp_path / "o2")]) == 1
    assert "FileNotFoundError" in capsys.readouterr().err


def test_output_files_are_world_readable(full_run):
    base, _, _ = full_run
    for p in (base / "out").iterdir():
        assert p.stat().st_mode & 0o044 == 0o044, p.name


def test_label_meta_reports_manual_difficulty(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    meta = tmp_path / "label_meta.csv"
    rows = [r for r in design["labels"].to_pylist() if r["label_source"] == "manual"]
    meta.write_text("arxiv_id,citation_key,difficulty\n" +
                    "".join(f"{r['arxiv_id']},{r['citation_key']},easy\n" for r in rows))
    info = run(input_dir=inp, output_dir=tmp_path / "out", seed=7, label_meta=meta)
    test = json.loads(Path(info["experiments"]).read_text())[info["selected_model"]]["test"]
    assert test["by_difficulty"]["hard"] == {"entries": 0, "mrr_at_5": None}
    assert test["by_difficulty"]["unspecified"] == {"entries": 0, "mrr_at_5": None}
    for level, pool in (("easy", "manual"), ("auto", "auto")):
        for key in ("entries", "mrr_at_5"):
            assert test["by_difficulty"][level][key] == test[pool][key]


@pytest.mark.parametrize("removal", ["one_entry", "all_entries", "whole_query"])
def test_direct_model_rejects_incomplete_candidates(design, tmp_path, removal):
    inp = write_inputs(tmp_path / "in", design)
    labels = design["labels"].to_pylist()
    paper, citation = labels[0]["arxiv_id"], labels[0]["citation_key"]
    gold = {r["groundtruth_arxiv_id"] for r in labels if r["arxiv_id"] == paper}
    rows = design["pairs"].to_pylist()
    opponent = next(r["ref_arxiv_id"] for r in rows if r["arxiv_id"] == paper and r["ref_arxiv_id"] not in gold)
    if removal == "whole_query":
        queries = design["queries"].to_pylist() + [dict(arxiv_id=paper, citation_key="lost")]
        pq.write_table(make_table("queries", queries), inp / "queries.parquet")
    else:
        rows = [r for r in rows if not (r["arxiv_id"] == paper and r["ref_arxiv_id"] == opponent and
                                        (removal == "all_entries" or r["citation_key"] == citation))]
        pq.write_table(pa.Table.from_pylist(rows, schema=design["pairs"].schema), inp / "pairs.parquet")
    with pytest.raises(ValueError, match="candidate"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert not (tmp_path / "out").exists()


def test_direct_model_can_verify_legacy_pairs_from_references(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    pq.write_table(design["pairs"].drop(["candidate_count"]), inp / "pairs.parquet")
    with pytest.raises(ValueError, match="references.parquet"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    pq.write_table(design["references"], inp / "references.parquet")
    assert run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)["predictions"]


def test_direct_mask_directory_rejects_feature_drift(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    folder = tmp_path / "masks" / "mask_0.25"
    folder.mkdir(parents=True)
    masked = masked_versions(design["pairs"], fractions=[.25], seed=11)[.25]
    rows = list(reversed(masked.to_pylist()))
    rows[0]["title_similarity"] = -1.
    pq.write_table(pa.Table.from_pylist(rows, schema=masked.schema), folder / "pairs.parquet")
    with pytest.raises(ValueError, match=r"Mask 0.25.*title_similarity"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED,
            masked_pairs_dir=folder.parent, mask_seed=11)
    assert not (tmp_path / "out").exists()


def test_mask_fraction_directory_aliases_are_ambiguous(tmp_path):
    for name in ("mask_0.5", "mask_0.50"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "pairs.parquet").touch()
    with pytest.raises(ValueError, match="duplicate mask fraction"):
        run_tv3._read_masked(tmp_path)


def test_model_manifest_records_actual_input_and_output_hashes(full_run):
    base, inp, info = full_run
    out = base / "out"
    manifest = json.loads(Path(info["manifest"]).read_bytes())
    assert manifest["complete"] is True and manifest["stage"] == "run_tv3"
    for name in run_tv3.INPUT_TABLES:
        assert manifest["input_sha256"][name] == {name + ".parquet": sha(inp / (name + ".parquet"))}
    for name in ("predictions.parquet", "metrics.json", "experiments.json", "handoff_G4.md"):
        assert manifest["output_sha256"][name] == sha(out / name)
    assert len(manifest["masked_pairs_sha256"]) == 4
    assert manifest["prepared_input"] is None
    assert manifest["prepared_input_manifest_json"] is None
    assert manifest["prepared_input_manifest_sha256"] is None


@pytest.mark.parametrize("changed", ["pairs", "manual_publications", "auto_publications"])
def test_rejects_changed_prepared_model_input_before_fit(design, tmp_path, changed):
    inp = write_inputs(tmp_path / "in", design)
    manifest = {"stage": "prepare_model_input", "version": 1,
                "output_sha256": {name + ".parquet": sha(inp / (name + ".parquet"))
                                  for name in run_tv3.INPUT_TABLES}}
    manifest["output_sha256"][changed + ".parquet"] = "0" * 64
    (inp / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=changed + " checksum"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("registry", ["manual_publications", "auto_publications"])
def test_model_requires_both_publication_registries(design, tmp_path, registry, monkeypatch):
    inp = write_inputs(tmp_path / "in", design)
    (inp / f"{registry}.parquet").unlink()
    def must_not_run(**kwargs):
        pytest.fail("missing registry must fail before modeling")
    monkeypatch.setattr(run_tv3, "run_experiments", must_not_run)
    with pytest.raises(FileNotFoundError, match=registry):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert not (tmp_path / "out").exists()


def test_model_reports_manual_publication_without_positive_labels(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    manual = set(design["manual_publications"]["arxiv_id"].to_pylist())
    test = {r["arxiv_id"] for r in design["splits"].to_pylist() if r["partition"] == "test"}
    empty = manual & test
    labels = make_table("labels", [r for r in design["labels"].to_pylist() if r["arxiv_id"] not in empty])
    pq.write_table(labels, inp / "labels.parquet")
    result = run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    metrics = result["metrics_content"]["test"]
    assert metrics["manual"]["papers_total"] == len(empty)
    assert metrics["manual"]["papers_without_labels"] == len(empty)
    assert metrics["manual"]["evaluated_entries"] == 0
    assert metrics["manual"]["mrr_at_5"] is None
    for paper in empty:
        assert metrics["per_paper"][paper] == {"entries": 0, "mrr_at_5": None, "pool": "manual"}


@pytest.mark.parametrize("invalid", ["unknown_entry", "auto_entry", "owner", "duplicate", "missing_header"])
def test_label_meta_rejects_stale_or_inconsistent_rows(design, tmp_path, invalid):
    manual = next(r for r in design["labels"].to_pylist() if r["label_source"] == "manual")
    row = dict(manual, difficulty="hard")
    if invalid == "unknown_entry":
        row["citation_key"] = "removed-key"
    elif invalid == "auto_entry":
        row = dict(next(r for r in design["labels"].to_pylist() if r["label_source"] == "auto"), difficulty="hard")
    elif invalid == "owner":
        row["member_id"] = "different-owner"
    headers = "arxiv_id,citation_key,member_id,difficulty\n"
    line = f"{row['arxiv_id']},{row['citation_key']},{row['member_id']},{row['difficulty']}\n"
    if invalid == "missing_header":
        headers = headers.replace("difficulty", "level")
    metadata = tmp_path / "label_meta.csv"
    metadata.write_text(headers + line + (line if invalid == "duplicate" else ""))
    with pytest.raises(ValueError, match=r"\[label_meta\]"):
        run_tv3._read_label_meta(metadata, design["labels"])


def test_prepared_label_meta_is_loaded_automatically_and_reports_unspecified(design, tmp_path):
    inp = write_inputs(tmp_path / "in", design)
    test = {r["arxiv_id"] for r in design["splits"].to_pylist() if r["partition"] == "test"}
    row = next(r for r in design["labels"].to_pylist() if r["label_source"] == "manual" and r["arxiv_id"] in test)
    metadata = inp / "label_meta.csv"
    metadata.write_text(f"arxiv_id,citation_key,difficulty\n{row['arxiv_id']},{row['citation_key']},hard\n")
    prepared = {"stage": "prepare_model_input", "version": 1,
                "output_sha256": {name + ".parquet": sha(inp / (name + ".parquet"))
                                  for name in run_tv3.INPUT_TABLES}}
    prepared["output_sha256"]["label_meta.csv"] = sha(metadata)
    (inp / "manifest.json").write_text(json.dumps(prepared))
    info = run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    report = info["metrics_content"]["test"]
    assert report["by_difficulty"]["hard"]["entries"] == 1
    assert report["by_difficulty"]["easy"]["entries"] == 0
    assert report["by_difficulty"]["unspecified"]["entries"] == report["manual"]["entries"] - 1
    assert json.loads(Path(info["manifest"]).read_bytes())["label_meta_sha256"] == sha(metadata)


@pytest.mark.parametrize("change", ["modified", "missing_provenance"])
def test_model_rejects_label_meta_not_linked_to_prepared_input(design, tmp_path, change, monkeypatch):
    inp = write_inputs(tmp_path / "in", design)
    row = next(r for r in design["labels"].to_pylist() if r["label_source"] == "manual")
    metadata = inp / "label_meta.csv"
    metadata.write_text(f"arxiv_id,citation_key,difficulty\n{row['arxiv_id']},{row['citation_key']},easy\n")
    prepared = {"stage": "prepare_model_input", "version": 1,
                "output_sha256": {name + ".parquet": sha(inp / (name + ".parquet"))
                                  for name in run_tv3.INPUT_TABLES}}
    if change == "modified":
        prepared["output_sha256"]["label_meta.csv"] = sha(metadata)
        metadata.write_text(metadata.read_text().replace(",easy", ",hard"))
    (inp / "manifest.json").write_text(json.dumps(prepared))
    def must_not_run(**kwargs):
        pytest.fail("unverified difficulty metadata must fail before modeling")
    monkeypatch.setattr(run_tv3, "run_experiments", must_not_run)
    with pytest.raises(ValueError, match=r"label_meta.csv checksum"):
        run(input_dir=inp, output_dir=tmp_path / "out", seed=SEED)
    assert not (tmp_path / "out").exists()
