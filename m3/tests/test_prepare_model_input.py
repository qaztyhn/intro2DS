import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from m3.src.contracts import MaskConfig, make_table
from m3.src.features import PAIR_SCHEMA, prepare_pairs
from m3.src.labeling import run_labeling
from m3.src.labels import AUTO_RULE_VERSION
from m3.src.pairing import sha256
from m3.src.run_tv3 import run
from m3.src.masking import mask_validator
from m3.src.tools.prepare_model_input import prepare_model_input
from m3.tests.test_labels import write_runner_inputs
from m3.tests.provenance_helpers import m2_pairing_fields


def test_labeling_to_masked_model_run(tmp_path):
    catalog, gold = write_runner_inputs(tmp_path)
    rows = pq.read_table(catalog / "pairs.parquet").to_pylist()
    targets = {r["arxiv_id"]: r["ref_arxiv_id"] for r in rows}
    bib = make_table("bibtex", [
        dict(arxiv_id=r["arxiv_id"], citation_key=r["citation_key"], title="Matched paper",
             url=f"https://arxiv.org/abs/{r['ref_arxiv_id']}") for r in rows])
    bib_path = tmp_path / "bib.parquet"
    pq.write_table(bib, bib_path)
    refs = [dict(arxiv_id=a, ref_arxiv_id=ref, ref_title=title) for a, target in targets.items()
            for ref, title in [(target, "Matched paper"), ("2301.99999", "Different paper")]]
    for name, records in [
        ("papers", [dict(arxiv_id=a) for a in targets]),
        ("references", refs),
        ("crawl_status", [dict(arxiv_id=a, status="ok", candidate_count=2) for a in targets]),
    ]:
        pq.write_table(make_table(name, records), catalog / f"{name}.parquet")

    pairs = prepare_pairs(catalog_dir=catalog, bibtex_path=bib_path, publication_ids=targets,
                          output_dir=tmp_path / "original") / "pairs.parquet"
    pairs.replace(catalog / "pairs.parquet")
    pairs = catalog / "pairs.parquet"
    (catalog / "manifest.json").write_text(json.dumps(
        {"mask_fraction": 0, "snapshot_verified_against_tv2": True, "rule": AUTO_RULE_VERSION,
        **m2_pairing_fields(tmp_path / "m2-snapshot", bibtex_path=bib_path),
        "catalog_sha256": {name: sha256(catalog / name) for name in
                           ("queries.parquet", "crawl_status.parquet", "papers.parquet", "references.parquet")},
        "output_sha256": {"pairs.parquet": sha256(pairs)}}))
    labels = tmp_path / "labeled"
    assert run_labeling(input_dir=catalog, bibtex=bib_path, manual_csvs=[gold], output_dir=labels,
                        auto_strategy="match_rate")["complete"]
    args = dict(labeling_dir=labels, pairs_path=pairs, queries_path=catalog / "queries.parquet",
                bibtex_path=bib_path, catalog_dir=catalog, mask_fractions=[0, .25, .5, 1])
    model_input = prepare_model_input(**args, output_dir=tmp_path / "input-model")
    prepared = json.loads((model_input / "manifest.json").read_bytes())
    assert prepared["labeling_manifest_sha256"] == sha256(labels / "manifest.json")
    assert all(sha256(model_input / name) == digest for name, digest in prepared["output_sha256"].items())
    for name in ("manual_publications.parquet", "auto_publications.parquet", "label_meta.csv"):
        assert prepared["source_sha256"][name] == prepared["output_sha256"][name] == sha256(labels / name)
        assert (labels / name).read_bytes() == (model_input / name).read_bytes()
    selected = set(pq.read_table(labels / "splits.parquet")["arxiv_id"].to_pylist())
    assert selected < targets.keys()
    for name in ("queries", "pairs"):
        assert set(pq.read_table(model_input / f"{name}.parquet")["arxiv_id"].to_pylist()) == selected
    with pytest.raises(FileExistsError):
        prepare_model_input(**args, output_dir=model_input)
    result = run(input_dir=model_input, output_dir=tmp_path / "model", seed=2026,
                 masked_pairs_dir=model_input / "masked_pairs_dir")
    assert set(pq.read_table(result["predictions"])["arxiv_id"].to_pylist()) == selected
    from pathlib import Path
    model_manifest = json.loads(Path(result["manifest"]).read_bytes())
    assert model_manifest["prepared_input"] == prepared
    assert model_manifest["prepared_input_manifest_sha256"] == sha256(model_input / "manifest.json")
    assert model_manifest["prepared_input_manifest_json"].encode("utf-8") == (model_input / "manifest.json").read_bytes()

    # Bibliography fields unused by features still belong to the original
    # snapshot. They must not be silently replaced for supplementary masks.
    original_bibtex = bib_path.read_bytes()
    changed_bibtex = bib.to_pylist()
    changed_bibtex[0]["journal"] = "Edited after labeling"
    pq.write_table(make_table("bibtex", changed_bibtex), bib_path)
    with pytest.raises(ValueError, match="bibtex checksum differs"):
        prepare_model_input(**args, output_dir=tmp_path / "nonfeature-drift")
    assert not (tmp_path / "nonfeature-drift").exists()
    bib_path.write_bytes(original_bibtex)

    # A catalog can keep all candidate keys while changing the actual experiment.
    for row in refs[::2]:
        row["ref_title"] = "Changed after labeling"
    pq.write_table(make_table("references", refs), catalog / "references.parquet")
    with pytest.raises(ValueError, match="references checksum differs"):
        prepare_model_input(**{**args, "mask_fractions": [1]}, output_dir=tmp_path / "drift")
    assert not (tmp_path / "drift").exists()

    # Change one distractor on every paper, including selected publications.
    for row in refs[1::2]:
        row["ref_arxiv_id"] = "2301.99998"
    pq.write_table(make_table("references", refs), catalog / "references.parquet")
    with pytest.raises(ValueError, match="references checksum differs"):
        prepare_model_input(**args, output_dir=tmp_path / "mismatch")
    assert not (tmp_path / "mismatch").exists()


@pytest.mark.parametrize("change", ["feature", "incomplete"])
def test_rejects_mixed_labeling_snapshot(tmp_path, change):
    source, gold = write_runner_inputs(tmp_path)
    labeled = tmp_path / "labeled"
    run_labeling(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[gold], output_dir=labeled)
    pairs = source / "pairs.parquet"
    if change == "feature":
        table = pq.read_table(pairs)
        rows = table.to_pylist()
        rows[0]["title_similarity"] = .125
        pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), pairs)
        error = "pairs.parquet checksum"
    else:
        path = labeled / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["complete"] = False
        path.write_text(json.dumps(manifest))
        error = "complete"
    output = tmp_path / "model-input"
    with pytest.raises(ValueError, match=error):
        prepare_model_input(labeling_dir=labeled, pairs_path=pairs,
                            queries_path=source / "queries.parquet", output_dir=output)
    assert not output.exists()


@pytest.mark.parametrize("fraction, feature, value", [
    (0, "arxiv_id_match", None),       # erased on an unmasked entry
    (1, "arxiv_id_match", True),       # leaked on a masked entry
    (1, "auto_id_match", None),        # rule diagnostics always use original IDs
    (1, "title_similarity", None),     # NaN and null remain distinguishable
])
def test_mask_preserves_features_by_key(tmp_path, fraction, feature, value):
    rows = [dict(arxiv_id="2507.00001", citation_key=k, ref_arxiv_id="2301.00001",
                 arxiv_id_match=True, auto_id_match=True, title_similarity=float("nan"),
                 title_missing=True, author_missing=True, year_missing=True) for k in ("a", "b")]
    masked = [dict(r, arxiv_id_match=None if fraction else True) for r in reversed(rows)]
    mask = MaskConfig(fraction=fraction)
    with mask_validator(pa.Table.from_pylist(rows, schema=PAIR_SCHEMA), PAIR_SCHEMA) as check:
        check(pa.Table.from_pylist(masked, schema=PAIR_SCHEMA), mask)
        masked[0][feature] = value
        with pytest.raises(ValueError, match=f"feature mismatch.*{feature}"):
            check(pa.Table.from_pylist(masked, schema=PAIR_SCHEMA), mask)


@pytest.mark.parametrize("versioned", [False, True])
def test_model_input_tracks_logical_table_and_normalizes_ids(tmp_path, versioned):
    from m3.src.contracts import normalize_arxiv_id

    source, gold = write_runner_inputs(tmp_path)
    manifest_path = source / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for name, section in [("pairs", "output_sha256"), ("queries", "catalog_sha256")]:
        path = source / f"{name}.parquet"
        table = pq.read_table(path)
        if versioned:
            rows = table.to_pylist()
            for row in rows:
                row["arxiv_id"] += "v1"
                if name == "pairs":
                    row["ref_arxiv_id"] += "v2"
            pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
        target = tmp_path / f"snapshot-{name}.parquet"
        path.rename(target)
        path.symlink_to(target)
        manifest[section][path.name] = sha256(path)
    manifest_path.write_text(json.dumps(manifest))
    labeled = tmp_path / "labels"
    assert run_labeling(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[gold], output_dir=labeled)["complete"]
    output = prepare_model_input(labeling_dir=labeled, pairs_path=source / "pairs.parquet",
                                 queries_path=source / "queries.parquet", output_dir=tmp_path / "model")
    for name in ("pairs", "queries"):
        table = pq.read_table(output / f"{name}.parquet")
        assert len(table) == 130
        for col in set(table.column_names) & {"arxiv_id", "ref_arxiv_id"}:
            assert all(a == normalize_arxiv_id(a) for a in table[col].to_pylist())


@pytest.mark.parametrize("name", ["manual_publications.parquet", "auto_publications.parquet"])
@pytest.mark.parametrize("change", ["missing_checksum", "changed_file"])
def test_model_input_requires_checksum_linked_registry(tmp_path, name, change):
    source, gold = write_runner_inputs(tmp_path)
    labeled = tmp_path / "labeled"
    run_labeling(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[gold], output_dir=labeled)
    if change == "missing_checksum":
        path = labeled / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["output_sha256"].pop(name)
        path.write_text(json.dumps(manifest))
    else:
        path = labeled / name
        rows = pq.read_table(path).to_pylist()
        rows[0]["member_id"] = "unverified-owner"
        pq.write_table(make_table(path.stem, rows), path)
    output = tmp_path / "model-input"
    with pytest.raises(ValueError, match=name):
        prepare_model_input(labeling_dir=labeled, pairs_path=source / "pairs.parquet",
                            queries_path=source / "queries.parquet", output_dir=output)
    assert not output.exists()


@pytest.mark.parametrize("phase", ["before", "source_during", "copy_during"])
def test_model_input_verifies_original_difficulty_metadata(tmp_path, monkeypatch, phase):
    from m3.src.tools import prepare_model_input as preparation

    source, gold = write_runner_inputs(tmp_path)
    labeled = tmp_path / "labeled"
    run_labeling(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[gold], output_dir=labeled)
    output = tmp_path / "model-input"
    metadata = labeled / "label_meta.csv"
    if phase == "before":
        metadata.write_text(metadata.read_text() + "\n")
    else:
        original = preparation._filter_papers

        def mutate_metadata(*args, **kwargs):
            original(*args, **kwargs)
            path = metadata if phase == "source_during" else output / "label_meta.csv"
            path.write_text(path.read_text() + "\n")

        monkeypatch.setattr(preparation, "_filter_papers", mutate_metadata)
    with pytest.raises(ValueError, match="label_meta.csv checksum"):
        prepare_model_input(labeling_dir=labeled, pairs_path=source / "pairs.parquet",
                            queries_path=source / "queries.parquet", output_dir=output)
    assert not output.exists()
