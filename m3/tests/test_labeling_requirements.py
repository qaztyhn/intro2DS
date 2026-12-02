"""Regression checks for M3 labeling requirements and the supplied instructor Q&A."""
import csv
import json
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from m3.src.contracts import make_table
from m3.src.features import build_pair_batch
from m3.src.labeling import run_labeling
from m3.src.labels import choose_auto_publications, label_automatically, load_manual_labels
from m3.tests.test_labels import write_runner_inputs


P, R, S = "2507.00001", "2301.00001", "2301.00002"


@pytest.mark.parametrize("overrides", [{}, {"allow_no_manifest": True},
                                        {"allow_unverified_snapshot": True},
                                        {"allow_no_manifest": True, "allow_unverified_snapshot": True}])
def test_labeling_requires_bibtex_even_with_provenance_overrides(tmp_path, overrides):
    inputs, gold = write_runner_inputs(tmp_path)
    output = tmp_path / "labels"
    with pytest.raises(ValueError, match="BibTeX.*required.*--bibtex"):
        run_labeling(input_dir=inputs, manual_csvs=[gold], output_dir=output, **overrides)
    assert not output.exists()


@pytest.mark.parametrize("overrides", [[], ["--allow-no-manifest"], ["--allow-unverified-snapshot"],
                                        ["--allow-no-manifest", "--allow-unverified-snapshot"]])
def test_labeling_cli_requires_bibtex_before_reading_inputs(tmp_path, capsys, overrides):
    from m3.src.labeling import main

    with pytest.raises(SystemExit) as exc:
        main(["run", "--input-dir", str(tmp_path / "absent"), "--output-dir", str(tmp_path / "labels"),
              *overrides])
    assert exc.value.code == 2
    assert "required: --bibtex" in capsys.readouterr().err
    assert not (tmp_path / "labels").exists()


@pytest.mark.parametrize("reviewed", [False, True])
def test_packet_roundtrip_requires_its_bibtex(tmp_path, reviewed):
    from m3.src.labels import write_labeling_packet
    from m3.tests.test_labels import context

    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="Reviewed title")])
    packet = write_labeling_packet(bibtex=bibtex,
                                   references=make_table("references", [dict(arxiv_id=P, ref_arxiv_id=R)]),
                                   publication_ids=[P], output_dir=tmp_path / "packet")
    with packet.entries_path.open() as stream:
        rows = list(csv.DictReader(stream))
    if reviewed:
        rows[0].update(groundtruth_arxiv_id=R, member_id="m1")
    with packet.entries_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    assert load_manual_labels([packet.entries_path], bibtex=bibtex, **context()).num_rows == int(reviewed)
    with pytest.raises(ValueError, match="BibTeX.*required"):
        load_manual_labels([packet.entries_path], **context())
    with pytest.raises(ValueError, match="legacy.*title_fingerprint"):
        load_manual_labels([packet.entries_path], allow_legacy_without_bibtex=True, **context())


def test_fingerprint_free_import_requires_explicit_legacy_mode(tmp_path):
    from m3.tests.test_labels import context

    path = tmp_path / "legacy.csv"
    path.write_text("arxiv_id,citation_key,groundtruth_arxiv_id,member_id\n" + f"{P},k,{R},m1\n")
    with pytest.raises(ValueError, match="BibTeX.*required"):
        load_manual_labels([path], **context())
    assert load_manual_labels([path], allow_legacy_without_bibtex=True, **context()).num_rows == 1
    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="Reviewed title")])
    # A legacy opt-in cannot suppress verification when BibTeX is supplied.
    with pytest.raises(ValueError, match="title_fingerprint required"):
        load_manual_labels([path], bibtex=bibtex, allow_legacy_without_bibtex=True, **context())


def test_packet_cli_roundtrip_records_both_verification_steps(tmp_path, capsys):
    from m3.src.labeling import main

    inputs, gold = write_runner_inputs(tmp_path)
    with gold.open() as stream:
        reviewed = {(row["arxiv_id"], row["citation_key"]): row for row in csv.DictReader(stream)}
    references = make_table("references", [dict(arxiv_id=paper, ref_arxiv_id=target)
                          for paper, target in sorted({(row["arxiv_id"], row["groundtruth_arxiv_id"])
                                                       for row in reviewed.values()})])
    refs_path = tmp_path / "references.parquet"
    pq.write_table(references, refs_path)
    ids = tmp_path / "ids.txt"
    ids.write_text("\n".join(sorted({key[0] for key in reviewed})))
    packet_dir = tmp_path / "packet"
    bibtex = inputs / "bibtex.parquet"
    assert main(["packet", "--bibtex", str(bibtex), "--references", str(refs_path),
                 "--ids-file", str(ids), "--output-dir", str(packet_dir)]) == 0
    entries = packet_dir / "entries.csv"
    with entries.open() as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        label = reviewed[row["arxiv_id"], row["citation_key"]]
        row.update(groundtruth_arxiv_id=label["groundtruth_arxiv_id"], member_id=label["member_id"])
    with entries.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    output = tmp_path / "labeled"
    assert main(["run", "--input-dir", str(inputs), "--manual-csv", str(entries),
                 "--bibtex", str(bibtex), "--output-dir", str(output)]) == 0
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["complete"] and manifest["labels"] == 130
    assert manifest["bibtex_snapshot_verified"] is True
    assert manifest["manual_fingerprints_verified"] is True
    assert json.loads(capsys.readouterr().out) == manifest


def test_runner_cannot_import_fingerprint_free_legacy_csv(tmp_path):
    inputs, gold = write_runner_inputs(tmp_path)
    with gold.open() as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        row.pop("title_fingerprint")
    with gold.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    output = tmp_path / "labeled"
    with pytest.raises(ValueError, match="title_fingerprint required"):
        run_labeling(input_dir=inputs, manual_csvs=[gold], bibtex=inputs / "bibtex.parquet", output_dir=output)
    assert not output.exists()


def _ambiguous_inputs():
    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key=key,
                                       title="Matching paper", authors=["Alice Smith"], year=2023)
                                  for key in ("first", "second")])
    references = make_table("references", [dict(arxiv_id=P, ref_arxiv_id=ref,
                                                ref_title="Matching paper", ref_authors=["Alice Smith"],
                                                ref_submission_date="2023-01-15") for ref in (R, S)])
    batch = build_pair_batch(arxiv_id=P, bibtex=bibtex, references=references)
    return dict(queries=batch.queries, pairs=batch.pairs,
                crawl_status=make_table("crawl_status", [dict(arxiv_id=P, status="ok", candidate_count=2)]),
                publication_ids=[P], assignments=make_table("assignments", [dict(arxiv_id=P, member_id="m")]),
                manual_publications=make_table("manual_publications", []))


@pytest.mark.parametrize("dropped", ["one_candidate", "one_query", "whole_publication"])
def test_auto_labels_reject_truncated_candidate_matrix(dropped):
    args = _ambiguous_inputs()
    assert label_automatically(**args).num_rows == 0  # Both references match equally well.
    rows = args["pairs"].to_pylist()
    if dropped == "one_candidate":
        rows = rows[1:]
    elif dropped == "one_query":
        rows = [row for row in rows if row["citation_key"] == "first"]
    else:
        rows = []
    args["pairs"] = pa.Table.from_pylist(rows, schema=args["pairs"].schema)
    # Losing a rival must not silently turn an ambiguous match into a label;
    # losing all rows is not equivalent to a verified zero-candidate crawl.
    with pytest.raises(ValueError, match="candidate matrix"):
        label_automatically(**args)


def test_labeling_cannot_complete_with_missing_rows_on_registered_auto_paper(tmp_path):
    inputs, gold = write_runner_inputs(tmp_path)
    target = pq.read_table(inputs / "auto_publications.parquet")["arxiv_id"][0].as_py()
    pairs_path = inputs / "pairs.parquet"
    pairs = pq.read_table(pairs_path)
    rows = [row for row in pairs.to_pylist()
            if (row["arxiv_id"], row["citation_key"]) != (target, "k0")]
    pq.write_table(pa.Table.from_pylist(rows, schema=pairs.schema), pairs_path)
    (inputs / "manifest.json").unlink()
    output = tmp_path / "labeling"
    # An explicit provenance override does not waive candidate integrity. The
    # other two auto papers still meet the evaluation quota, so quota alone
    # cannot catch this partial candidate file.
    with pytest.raises(ValueError, match="candidate matrix"):
        run_labeling(input_dir=inputs, manual_csvs=[gold], bibtex=inputs / "bibtex.parquet",
                     output_dir=output, allow_no_manifest=True)
    assert not output.exists()


def test_manual_import_rejects_a_missing_rival_even_when_its_target_remains(tmp_path):
    from m3.src.labels import title_fingerprint

    args = _ambiguous_inputs()
    args["pairs"] = args["pairs"].slice(1)
    path = tmp_path / "manual.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["arxiv_id", "citation_key", "groundtruth_arxiv_id", "member_id",
                                                   "title_fingerprint"])
        writer.writeheader()
        writer.writerow(dict(arxiv_id=P, citation_key="first", groundtruth_arxiv_id=S, member_id="m",
                             title_fingerprint=title_fingerprint("Matching paper")))
    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key="first", title="Matching paper")])
    with pytest.raises(ValueError, match="candidate matrix"):
        load_manual_labels([path], bibtex=bibtex,
                           **{name: args[name] for name in ("queries", "pairs", "crawl_status")})


@pytest.mark.parametrize("strategy", ["random", "match_rate"])
def test_auto_selection_rejects_partial_candidates_before_ranking_publications(strategy):
    args = _ambiguous_inputs()
    args["pairs"] = args["pairs"].slice(1)
    with pytest.raises(ValueError, match="candidate matrix"):
        choose_auto_publications(**{name: args[name] for name in ("queries", "pairs", "crawl_status", "manual_publications")},
                                 assigned_publication_ids=[P], manual_labels=make_table("labels", []),
                                 fraction=1, seed=2026, strategy=strategy)


def test_matrix_validation_does_not_require_pairs_outside_selected_pool():
    args = _ambiguous_inputs()
    other = "2507.00002"
    args["queries"] = make_table("queries", args["queries"].to_pylist() + [dict(arxiv_id=other, citation_key="k")])
    args["crawl_status"] = make_table("crawl_status", args["crawl_status"].to_pylist()
                                      + [dict(arxiv_id=other, status="ok", candidate_count=3)])
    # match_rate loads chosen-publication pairs but retains the full catalog.
    assert label_automatically(**args).num_rows == 0


def test_verified_zero_candidates_are_allowed_without_inventing_labels():
    args = _ambiguous_inputs()
    args["pairs"] = args["pairs"].slice(0, 0)
    args["crawl_status"] = make_table("crawl_status", [dict(arxiv_id=P, status="empty", candidate_count=0)])
    assert label_automatically(**args).num_rows == 0


def test_s2_publication_date_is_not_overridden_by_older_arxiv_submission():
    # M1 Q&A STT 19 permits S2 publication_date in ref_submission_date. A late
    # publication date does not make a reference's valid metadata corrupt.
    old_reference = "1401.00001"
    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="Journal paper",
                                       authors=["Alice Smith"], year=2023)])
    refs = make_table("references", [dict(arxiv_id=P, ref_arxiv_id=old_reference,
                                          ref_title="Journal paper", ref_authors=["Alice Smith"],
                                          ref_submission_date="2023-01-15")])
    batch = build_pair_batch(arxiv_id=P, bibtex=bibtex, references=refs)
    feature = batch.pairs.to_pylist()[0]
    assert feature["year_diff"] == feature["auto_year_diff"] == 0
    assert feature["auto_ref_year_from_id"] is False
    labels = label_automatically(queries=batch.queries, pairs=batch.pairs,
                                crawl_status=make_table("crawl_status", [dict(arxiv_id=P, status="ok", candidate_count=1)]),
                                publication_ids=[P], assignments=make_table("assignments", [dict(arxiv_id=P, member_id="m")]),
                                manual_publications=make_table("manual_publications", []))
    assert labels["groundtruth_arxiv_id"].to_pylist() == [old_reference]


@pytest.mark.parametrize("date", [None, "", "2023-99-01"])
def test_arxiv_year_remains_a_fallback_when_reference_date_is_unavailable(date):
    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="Paper", authors=["Alice Smith"], year=2023)])
    references = make_table("references", [dict(arxiv_id=P, ref_arxiv_id=R, ref_title="Paper",
                                                ref_authors=["Alice Smith"], ref_submission_date=date)])
    pair = build_pair_batch(arxiv_id=P, bibtex=bibtex, references=references).pairs.to_pylist()[0]
    assert pair["year_diff"] is None
    assert pair["auto_year_diff"] == 0 and pair["auto_ref_year_from_id"] is True


@pytest.mark.parametrize("rule", [None, "auto_rule_v5", "auto_rule_v6"])
@pytest.mark.parametrize("allow_unverified", [False, True])
def test_labeling_rejects_old_or_unknown_rule_features_even_with_snapshot_override(tmp_path, rule, allow_unverified):
    inputs, gold = write_runner_inputs(tmp_path)
    path = inputs / "manifest.json"
    manifest = json.loads(path.read_text())
    if rule is None:
        manifest.pop("rule")
    else:
        manifest["rule"] = rule
    path.write_text(json.dumps(manifest))
    output = tmp_path / "labeling"
    with pytest.raises(ValueError, match="expected rule=auto_rule_v7; rerun pairing"):
        run_labeling(input_dir=inputs, manual_csvs=[gold], bibtex=inputs / "bibtex.parquet", output_dir=output,
                     allow_unverified_snapshot=allow_unverified)
    assert not output.exists()
