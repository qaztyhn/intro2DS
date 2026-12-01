import pyarrow.parquet as pq
import pytest
from m3.src.contracts import make_table
from m3.src.tools.feature_analysis import analyze
from m3.src.features import FEATURE_NAMES, build_pair_batch


@pytest.fixture
def input_tables(tmp_path):
    import pyarrow as pa
    tables, labels, splits = [], [], []
    for i, part in enumerate(["train", "test"]):
        p = f"2507.0000{i}"
        bib = make_table("bibtex", [dict(arxiv_id=p, citation_key=k, title="abc") for k in ("k", "unlabeled")])
        refs = make_table("references", [dict(arxiv_id=p, ref_arxiv_id=f"2301.0000{j}", ref_title=t)
                                         for j, t in enumerate(["abc", "xyz"])])
        tables.append(build_pair_batch(arxiv_id=p, bibtex=bib, references=refs).pairs)
        labels.append(dict(arxiv_id=p, citation_key="k", groundtruth_arxiv_id=f"2301.0000{i}", member_id="m", label_source="manual"))
        splits.append(dict(arxiv_id=p, partition=part))
    for n, table in dict(pairs=pa.concat_tables(tables), splits=make_table("splits", splits),
                         labels=make_table("labels", labels)).items():
        pq.write_table(table, tmp_path / n)
    return tuple(tmp_path / n for n in ("pairs", "labels", "splits"))


def test_feature_analysis_uses_only_labeled_training_entries(input_tables):
    report = analyze(*input_tables)
    assert set(report) == set(FEATURE_NAMES)
    assert report["title_similarity"] == dict(positive=dict(mean=1, median=1), negative=dict(mean=0, median=0), auc=1, null_rate=0)
    assert report["arxiv_id_match"]["auc"] is None and report["arxiv_id_match"]["null_rate"] == 1


@pytest.mark.parametrize("problem", ["missing_gold", "duplicate_label", "split_overlap"])
def test_feature_analysis_rejects_invalid_training_inputs(input_tables, problem):
    _, labels, splits = input_tables
    if problem == "split_overlap":
        rows = pq.read_table(splits).to_pylist()
        pq.write_table(make_table("splits", rows + [dict(rows[0], partition="test")]), splits)
    else:
        rows = pq.read_table(labels).to_pylist()
        if problem == "missing_gold":
            rows[0]["groundtruth_arxiv_id"] = "2301.99999"
        else:
            rows.append(rows[0])
        pq.write_table(make_table("labels", rows), labels)
    with pytest.raises(ValueError, match="ground truth|khóa trùng"):
        analyze(*input_tables)
