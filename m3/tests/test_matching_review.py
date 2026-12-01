import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from m3.src.contracts import make_table, toy_design, validate_split_design, validate_splits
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


def test_auto_papers_with_no_matches_still_fill_group_split():
    d = toy_design(n_members=1)
    manual = make_table("labels", [r for r in d["labels"].to_pylist() if r["label_source"] == "manual"])
    splits = split_publications(manual_labels=manual, auto_labels=make_table("labels", []),
                                owners=d["assignments"], manual_publications=d["manual_publications"],
                                auto_publications=d["auto_publications"])
    auto = set(d["auto_publications"]["arxiv_id"].to_pylist())
    parts = [r["partition"] for r in splits.to_pylist() if r["arxiv_id"] in auto]
    assert parts.count("valid") == parts.count("test") == 1
    missing_train = next(r["arxiv_id"] for r in splits.to_pylist() if r["partition"] == "train")
    incomplete = make_table("splits", [r for r in splits.to_pylist() if r["arxiv_id"] != missing_train])
    with pytest.raises(ValueError, match=missing_train):
        validate_splits(incomplete, manual, d["manual_publications"], d["auto_publications"])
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
    report = check_dataset(out, publication_ids=ALL)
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
