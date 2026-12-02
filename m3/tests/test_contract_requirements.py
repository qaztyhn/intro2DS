"""Q&A STT 4: a label is a real match with a declared evaluation split."""
import pytest

from m3.src import contracts, evaluate
from m3.src.contracts import fixture, make_table, validate_registry, validate_table


@pytest.mark.parametrize("blank", ["", " ", "\t\n"])
@pytest.mark.parametrize("scorer", [contracts.evaluate_mrr_at_5, evaluate.evaluate_mrr_at_5])
def test_blank_groundtruth_cannot_be_a_positive_sample(blank, scorer):
    data = fixture()
    labels, predictions = data["labels"].to_pylist(), data["predictions"].to_pylist()
    labels[0]["groundtruth_arxiv_id"] = blank
    predictions[0]["cand_1"] = blank
    with pytest.raises(ValueError, match=r"\[labels\] empty groundtruth_arxiv_id"):
        scorer(labels=make_table("labels", labels), predictions=make_table("predictions", predictions),
               splits=data["splits"])


def test_matching_blank_owners_do_not_make_a_valid_registry():
    row = {"arxiv_id": "2507.00001", "member_id": " "}
    with pytest.raises(ValueError, match=r"\[assignments\] empty member_id"):
        validate_registry(make_table("assignments", [row]), make_table("manual_publications", [row]),
                          make_table("auto_publications", []))


@pytest.mark.parametrize("scorer", [contracts.evaluate_mrr_at_5, evaluate.evaluate_mrr_at_5])
def test_duplicate_rankings_cannot_silently_replace_a_score(scorer):
    data = fixture()
    rows = data["predictions"].to_pylist()
    rows.append(dict(rows[0], cand_1=rows[0]["groundtruth_arxiv_id"]))
    with pytest.raises(ValueError, match=r"\[predictions\].*khóa trùng"):
        scorer(labels=data["labels"], predictions=make_table("predictions", rows), splits=data["splits"])


def test_unknown_prediction_groundtruth_can_still_be_null():
    data = fixture()
    rows = data["predictions"].to_pylist()
    rows[0]["groundtruth_arxiv_id"] = None
    validate_table("predictions", make_table("predictions", rows))
