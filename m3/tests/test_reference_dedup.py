"""Reference metadata must survive dedup before catalog and feature creation."""
from copy import deepcopy
from itertools import permutations

import pytest

from m3.src.features import _dedup_refs
from m3.src.inputs import _deduplicate


P, R = "2507.00001", "2301.00001"


def _ref(**metadata):
    return {"arxiv_id": P, "ref_arxiv_id": R, **metadata}


@pytest.mark.parametrize("dedup", [_deduplicate, _dedup_refs])
def test_complementary_fields_merge_without_mutating_inputs(dedup, caplog):
    rows = [_ref(ref_title="Paper", ref_authors=["Alice"], ref_s2_id="S2-123"),
            _ref(ref_title="Paper", ref_submission_date="2023-01-15", ref_s2_id="S2-123")]
    original = deepcopy(rows)
    expected = [_ref(ref_title="Paper", ref_authors=["Alice"],
                     ref_submission_date="2023-01-15", ref_s2_id="S2-123")]
    assert dedup(rows) == dedup(reversed(rows)) == expected
    assert rows == original
    assert "conflicting metadata" not in caplog.text
    # Returned lists must not alias the source snapshot either.
    result = dedup(rows)
    result[0]["ref_authors"].append("not in source")
    assert rows == original


@pytest.mark.parametrize("dedup", [_deduplicate, _dedup_refs])
def test_conflicts_keep_complete_author_lists_and_all_values_in_stable_warning(dedup, caplog):
    rows = [_ref(ref_title="Paper", ref_authors=["Alice", "Bob"], ref_s2_id="S2-A"),
            _ref(ref_title="Paper", ref_authors=["Carol"], ref_s2_id="S2-B"),
            _ref(ref_submission_date="2023-01-15")]
    results, messages = [], []
    for ordering in permutations(rows):
        caplog.clear()
        results.append(dedup(ordering))
        messages.append([record.getMessage() for record in caplog.records])
    assert all(result == results[0] for result in results)
    assert all(message == messages[0] for message in messages)
    merged = results[0][0]
    # Equal completeness uses canonical source-row order, never list union.
    assert merged["ref_authors"] == ["Alice", "Bob"]
    assert merged["ref_s2_id"] == "S2-A"
    assert merged["ref_submission_date"] == "2023-01-15"
    assert len(messages[0]) == 2
    assert 'values=[["Alice","Bob"],["Carol"]] chosen=["Alice","Bob"]' in messages[0][0]
    assert 'values=["S2-A","S2-B"] chosen="S2-A"' in messages[0][1]
    assert all("review source snapshot" in message for message in messages[0])


@pytest.mark.parametrize("dedup", [_deduplicate, _dedup_refs])
def test_conflict_priority_uses_original_rows_before_complementary_merge(dedup):
    rows = [_ref(ref_title="A sparse variant"),
            _ref(ref_authors=["Alice"], ref_s2_id="S2-123"),
            _ref(ref_title="Z richer variant", ref_submission_date="2023-01-15", ref_s2_id="S2-123")]
    for ordering in permutations(rows):
        assert dedup(ordering) == [_ref(ref_title="Z richer variant", ref_authors=["Alice"],
                                       ref_submission_date="2023-01-15", ref_s2_id="S2-123")]


@pytest.mark.parametrize("dedup", [_deduplicate, _dedup_refs])
def test_missing_values_are_canonical_and_do_not_create_conflicts(dedup, caplog):
    rows = [_ref(ref_title=" ", ref_authors=[], ref_submission_date="", ref_s2_id=None),
            _ref(ref_title=None, ref_authors=[" ", ""], ref_submission_date=None)]
    expected = [_ref(ref_title=None, ref_authors=None, ref_submission_date=None, ref_s2_id=None)]
    assert dedup(rows) == dedup(reversed(rows)) == expected
    assert "conflicting metadata" not in caplog.text


@pytest.mark.parametrize("dedup", [_deduplicate, _dedup_refs])
def test_reference_merge_is_scoped_to_publication_and_returns_sorted_keys(dedup):
    rows = [_ref(ref_title="First"),
            dict(_ref(ref_title="Other publication"), arxiv_id="2507.00002"),
            dict(_ref(ref_title="Other candidate"), ref_arxiv_id="2301.00002")]
    result = dedup(reversed(rows))
    assert [(row["arxiv_id"], row["ref_arxiv_id"], row["ref_title"]) for row in result] == [
        (P, R, "First"), (P, "2301.00002", "Other candidate"), ("2507.00002", R, "Other publication")]
