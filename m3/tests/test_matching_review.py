import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from m3.src.contracts import fixture, make_table, toy_design, validate_split_design, validate_splits
from m3.src.export import export_dataset
from m3.src.features import extract_entry_arxiv_ids
from m3.src.model import rank_candidates
from m3.src.splits import split_publications
from m3.tests.test_export import ALL, P, make_inputs


def test_missing_score_cannot_displace_scored_reference_from_top_five():
    refs = [f"2301.0000{i}" for i in range(6)]
    pairs = make_table("pairs", [dict(arxiv_id=P, citation_key="q", ref_arxiv_id=r) for r in refs])
    assert rank_candidates(pairs, np.array([np.nan, 5, 4, 3, 2, 1]))[P, "q"] == refs[1:]


def test_only_explicit_arxiv_identifiers_trigger_id_matches():
    assert not extract_entry_arxiv_ids(dict(url="https://notarxiv.org/abs/2301.00001",
                                            journal="notarxiv:2301.00002", doi="110.48550/arxiv.2301.00003"))
    assert extract_entry_arxiv_ids(dict(url="https://www.arxiv.org/pdf/hep-th/9901001v2.pdf",
                                        journal="(arXiv:2301.00002)", doi="https://doi.org/10.48550/arXiv.2301.00003")
                                   ) == {"hep-th/9901001", "2301.00002", "2301.00003"}


def test_auto_eval_requires_ten_labels_and_no_unlabeled_fallback():
    d = toy_design(n_members=1)
    manual = make_table("labels", [r for r in d["labels"].to_pylist() if r["label_source"] == "manual"])
    auto_rows = [r for r in d["labels"].to_pylist() if r["label_source"] == "auto"]
    args = dict(manual_labels=manual, owners=d["assignments"],
                manual_publications=d["manual_publications"], auto_publications=d["auto_publications"])
    for counts in ((0, 0, 0, 0), (10, 9, 1, 0)):
        auto = make_table("labels", [{**r, "citation_key": f"k{i}"} for r, n in zip(auto_rows, counts)
                                     for i in range(n)])
        with pytest.raises(ValueError, match=r"m1/auto.*missing"):
            split_publications(**args, auto_labels=auto)
    auto = make_table("labels", [{**r, "citation_key": f"k{i}"} for r, n in zip(auto_rows, (10, 10, 9, 0))
                                 for i in range(n)])
    splits = split_publications(**args, auto_labels=auto)
    part = {r["arxiv_id"]: r["partition"] for r in splits.to_pylist()}
    assert {part[r["arxiv_id"]] for r in auto_rows[:2]} == {"valid", "test"}
    assert all(part[r["arxiv_id"]] == "train" for r in auto_rows[2:])
    labels = pa.concat_tables([manual, auto])
    bad = make_table("splits", [{**r, "partition": "valid"} if r["arxiv_id"] == auto_rows[2]["arxiv_id"]
                                else r for r in splits.to_pylist()])
    with pytest.raises(ValueError, match="cần >= 10"):
        validate_splits(bad, labels, d["manual_publications"], d["auto_publications"])
    missing_train = auto_rows[3]["arxiv_id"]
    incomplete = make_table("splits", [r for r in splits.to_pylist() if r["arxiv_id"] != missing_train])
    with pytest.raises(ValueError, match=missing_train):
        validate_splits(incomplete, labels, d["manual_publications"], d["auto_publications"])
    with pytest.raises(ValueError, match=missing_train):
        validate_split_design(incomplete, d["manual_publications"], d["auto_publications"], d["assignments"])


def test_export_preserves_m2_hierarchy_position_across_shards(tmp_path):
    inputs = make_inputs()
    edges = [dict(arxiv_id=P, version=1, element_id=f"2507-00001#{key}", parent_id="2507-00001#root1")
             for key in ("s2", "s10")]
    inputs.hierarchy = pa.Table.from_pylist(edges, schema=inputs.hierarchy.schema)
    inputs.elements = pa.concat_tables([inputs.elements, pa.Table.from_pylist([
        dict(arxiv_id=P, element_id=e["element_id"], kind="sentence", content="text") for e in edges
    ], schema=inputs.elements.schema)])
    export_dataset(inputs, output_dir=tmp_path / "out", publication_ids=ALL, rows_per_shard=1)
    assert pq.read_table(tmp_path / "out/data/hierarchy").to_pylist() == edges


def test_checker_detects_missing_entry_and_mixed_paper_partition(tmp_path):
    from m3.src.export import check_dataset
    out = tmp_path / "ds"
    export_dataset(make_inputs(), output_dir=out, publication_ids=ALL)
    shard = next((out / "data/predictions").glob("*.parquet"))
    table = pq.read_table(shard)
    rows = table.to_pylist()[:-1]
    rows[0]["partition"] = "train"
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), shard)
    report = check_dataset(out, publication_ids=ALL, splits=fixture()["splits"])
    assert not report["ok"]
    assert any("partition" in err for err in report["errors"])
    assert any("thiếu 1 entry" in err for err in report["errors"])


def test_entirely_nan_feature_is_reported_as_missing_on_train():
    from m3.tests.test_model import make_synth, fit
    design = make_synth()
    design["pairs"] = design["pairs"].append_column("dead_score", pa.array([float("nan")] * len(design["pairs"])))
    model = fit(design)
    assert "dead_score" in model.features_dropped_
    assert "dead_score" not in model.features_used_


def test_auto_audit_reports_abstentions_without_negative_labels():
    from m3.src.labels import automatic_entry_audit
    queries = make_table("queries", [dict(arxiv_id=P, citation_key=k) for k in ("a", "b", "c")])
    pairs = make_table("pairs", [dict(arxiv_id=P, citation_key=k, ref_arxiv_id="2301.00001")
                                 for k in ("a", "b")])
    labels = make_table("labels", [dict(arxiv_id=P, citation_key="a", groundtruth_arxiv_id="2301.00001",
                                         member_id="m", label_source="auto")])
    rows = automatic_entry_audit(queries=queries, pairs=pairs, auto_labels=labels, publication_ids=[P])
    assert [r["status"] for r in rows] == ["matched", "abstained", "no_candidates"]
    assert [r["groundtruth_arxiv_id"] for r in rows] == ["2301.00001", None, None]
    assert labels.num_rows == 1


@pytest.mark.parametrize("empty_pool", ["manual", "auto"])
def test_zero_label_pool_keeps_registry_membership_in_test_metrics(empty_pool):
    from m3.src.experiments import _Context, ColumnScoreModel
    from m3.tests.test_experiments import make_design, registries
    d = make_design()
    labels = make_table("labels", [r for r in d["labels"].to_pylist() if r["label_source"] != empty_pool])
    ctx = _Context(labels, d["splits"], **registries(d))
    result, scores = ctx.evaluate(ColumnScoreModel("title_similarity"), d["pairs"], "test")
    report = ctx.summarize(result, scores, 2026, "test")
    assert report[empty_pool]["papers_total"] == 2
    assert report[empty_pool]["papers_without_labels"] == 2
    assert report[empty_pool]["papers_with_labels"] == report[empty_pool]["evaluated_entries"] == 0
    assert report[empty_pool]["mrr_at_5"] is None
    assert report[empty_pool]["mrr_unavailable_reason"]
    other_pool = "auto" if empty_pool == "manual" else "manual"
    assert report["entries"] == report[other_pool]["entries"]
    registered = {r["arxiv_id"] for r in d[f"{empty_pool}_publications"].to_pylist()}
    for paper in ctx.papers["test"] & registered:
        assert report["per_paper"][paper] == {"entries": 0, "mrr_at_5": None, "pool": empty_pool}


@pytest.mark.parametrize("informative_count", [0, 1, 2])
def test_cv_preflight_with_single_candidate_entries(informative_count, monkeypatch):
    from m3.src import experiments as ex
    from m3.tests.test_experiments import make_design, registries
    d = make_design()
    ctx = ex._Context(d["labels"], d["splits"], **registries(d))
    informative = set(sorted(ctx.papers["train"])[:informative_count])
    truth = {(r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"]
             for r in d["labels"].to_pylist()}
    rows = [r for r in d["pairs"].to_pylist()
            if r["arxiv_id"] not in ctx.papers["train"] or r["arxiv_id"] in informative
            or r["ref_arxiv_id"] == truth[r["arxiv_id"], r["citation_key"]]]
    pairs = pa.Table.from_pylist(rows, schema=d["pairs"].schema)
    kwargs = dict(estimator="logreg", grid=[{"C": 1}], features=None, seed=2026, name="test")
    if informative_count < 2:
        def must_not_fit(**kwargs):
            pytest.fail("CV must reject invalid folds before fitting")
        monkeypatch.setattr(ex, "fit_ranker", must_not_fit)
        with pytest.raises(ValueError, match=r"\[CV\].*informative="):
            ex._fit_select(ctx, pairs, **kwargs)
    else:
        report, _ = ex._fit_select(ctx, pairs, **kwargs)
        folds = report["selection"]["cv"]["fold_class_counts"]
        assert len(folds) == 5
        assert all(f["train_positive"] > 0 and f["train_negative"] > 0 for f in folds)
        assert set().union(*(set(f["held_out_papers"]) for f in folds)) == ctx.papers["train"]


def test_checker_streams_shards_and_checks_cross_shard_keys(tmp_path, monkeypatch):
    from m3.src.export import check_dataset
    out = tmp_path / "ds"
    export_dataset(make_inputs(), output_dir=out, publication_ids=ALL, rows_per_shard=1, member="m1")

    def forbidden(*args, **kwargs):
        pytest.fail("checker must not concatenate or read full tables")

    monkeypatch.setattr(pa, "concat_tables", forbidden)
    monkeypatch.setattr(pq, "read_table", forbidden)
    assert check_dataset(out, publication_ids=ALL, splits=fixture()["splits"])["ok"]
    readme = out / "README.md"
    assert "Member: m1." in readme.read_text(encoding="utf-8")
    with readme.open("a", encoding="utf-8") as stream:
        stream.write("\n&lt;điền sau khi chạy&gt;\n")
    report = check_dataset(out, publication_ids=ALL, splits=fixture()["splits"])
    assert any("placeholder" in error for error in report["errors"])
