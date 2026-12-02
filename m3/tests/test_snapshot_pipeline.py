"""Synthetic full-pipeline provenance regression; these are not corpus metrics."""
import csv
import json
import shutil

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from m1.src.utils.common import paper_key
from m3.src.contracts import HF_TABLES, make_table, toy_design
from m3.src.export import EXTRA_SCHEMAS, check_dataset
from m3.src.fingerprint import title_fingerprint
from m3.src.inputs import prepare_catalog
from m3.src.labeling import run_labeling
from m3.src.pairing import main as run_pairing
from m3.src.pipeline import main as export_main
from m3.src.provenance import bibtex_checksums, sha256
from m3.src.run_tv3 import run as run_model
from m3.src.tools.prepare_model_input import prepare_model_input


def _synthetic_sources(root):
    """Eight publications meet real quota/CV gates using small candidate spaces."""
    design = toy_design(n_members=1, n_manual=5, n_auto=3)
    m1, m2 = root / "m1", root / "m2"
    m2.mkdir()
    bibtex, elements, hierarchy, manual = [], [], [], []
    for row in design["labels"].to_pylist():
        paper, target = row["arxiv_id"], row["groundtruth_arxiv_id"]
        folder = m1 / "papers" / paper_key(paper)
        folder.mkdir(parents=True)
        # The target's two source rows contain complementary metadata. Catalog
        # construction must preserve both author and date before features run.
        references = [
            dict(arxiv_id=paper, ref_arxiv_id=f"arXiv:{target}v2", ref_title="Matched reference",
                 ref_authors=["Alice Smith"], ref_s2_id=f"S2-{target}"),
            dict(arxiv_id=paper, ref_arxiv_id=target, ref_title="Matched reference",
                 ref_submission_date="2023-01-15", ref_s2_id=f"S2-{target}"),
            dict(arxiv_id=paper, ref_arxiv_id="2301.99999", ref_title="Different reference",
                 ref_authors=["Bob Jones"], ref_submission_date="2020-01-15"),
        ]
        source = {
            "metadata": dict(arxiv_id=paper, status="ok", title=f"Synthetic publication {paper}"),
            "references": dict(arxiv_id=paper, status="ok", references=references),
            "validation": dict(arxiv_id=paper, status="ok"),
        }
        for name, record in source.items():
            (folder / f"{name}.json").write_text(json.dumps(record), encoding="utf-8")
        count = 20 if row["label_source"] == "manual" else 10
        for i in range(count):
            key = f"k{i:02d}"
            bibtex.append(dict(arxiv_id=paper, citation_key=key, entry_type="article",
                               title="Matched reference", authors=["Alice Smith"], year=2023,
                               url=f"https://arxiv.org/abs/{target}"))
            if row["label_source"] == "manual":
                manual.append(dict(arxiv_id=paper, citation_key=key, groundtruth_arxiv_id=target,
                                   member_id=row["member_id"],
                                   title_fingerprint=title_fingerprint("Matched reference")))
        prefix = paper.replace(".", "-")
        elements.extend([
            dict(arxiv_id=paper, element_id=f"{prefix}#root1", kind="document", content="Document"),
            dict(arxiv_id=paper, element_id=f"{prefix}#s1", kind="sentence", content="Synthetic sentence."),
        ])
        hierarchy.append(dict(arxiv_id=paper, version=1, element_id=f"{prefix}#s1", parent_id=f"{prefix}#root1"))
    pq.write_table(make_table("bibtex", bibtex), m2 / "bibtex.parquet")
    for name, rows in (("elements", elements), ("hierarchy", hierarchy)):
        pq.write_table(pa.Table.from_pylist(rows, schema=EXTRA_SCHEMAS[name]), m2 / f"{name}.parquet")
    gold = root / "manual.csv"
    with gold.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(manual[0]))
        writer.writeheader()
        writer.writerows(manual)
    # The upstream handoff is fixed BEFORE pairing, not regenerated at export.
    m2_checksums = {name: bibtex_checksums(m2 / f"{name}.parquet")
                    for name in ("bibtex", "elements", "hierarchy")}
    handoff = root / "m2_checksums.json"
    handoff.write_text(json.dumps(m2_checksums), encoding="utf-8")
    return design, m1, m2, gold, handoff, m2_checksums


def test_verified_snapshot_survives_real_pipeline_and_rejects_m2_drift(tmp_path):
    design, m1, m2, gold, handoff, upstream = _synthetic_sources(tmp_path)
    ids = design["assignments"]["arxiv_id"].to_pylist()
    catalog = prepare_catalog(m1_runs=[m1], consolidation_plan=None,
                              bibtex_path=m2 / "bibtex.parquet", publication_ids=ids,
                              output_dir=tmp_path / "catalog")
    refs = pq.read_table(catalog / "references.parquet").to_pylist()
    assert len(refs) == 16
    assert all(row["ref_authors"] == ["Alice Smith"] and row["ref_submission_date"] == "2023-01-15"
               for row in refs if row["ref_arxiv_id"] != "2301.99999")
    for name in ("assignments", "manual_publications", "auto_publications"):
        pq.write_table(design[name], catalog / f"{name}.parquet")
    ids_path = tmp_path / "ids.txt"
    ids_path.write_text("\n".join(ids) + "\n", encoding="utf-8")
    pairing = tmp_path / "pairing"
    assert run_pairing([
        "--catalog-dir", str(catalog), "--bibtex-path", str(m2 / "bibtex.parquet"),
        "--m2-dir", str(m2), "--expected-m2-checksums", str(handoff),
        "--ids-file", str(ids_path), "--output-dir", str(pairing),
    ]) == 0
    pairing_manifest = json.loads((pairing / "manifest.json").read_text())
    assert pairing_manifest["snapshot_verified_against_tv2"] is True
    assert pairing_manifest["total_pairs"] == 260
    assert pairing_manifest["m2_manifest_sha256"] == sha256(handoff)
    pairs = pq.read_table(pairing / "pairs.parquet").to_pylist()
    assert all(row["first_author_match"] is True and row["year_diff"] == 0
               for row in pairs if row["ref_arxiv_id"] != "2301.99999")

    # Use the actual manifest and table files produced above, with no fabricated
    # downstream manifests or bypass of verification gates.
    shutil.copyfile(pairing / "pairs.parquet", catalog / "pairs.parquet")
    labeled = tmp_path / "labeled"
    label_manifest = run_labeling(input_dir=catalog, manual_csvs=[gold], output_dir=labeled,
                                  bibtex=m2 / "bibtex.parquet", pairing_manifest=pairing / "manifest.json")
    assert label_manifest["complete"] is True
    snapshot = label_manifest["matching_snapshot"]
    assert snapshot["pairing_manifest_sha256"] == sha256(pairing / "manifest.json")
    assert snapshot["m2_manifest_sha256"] == sha256(handoff)
    for name, checksums in upstream.items():
        assert pairing_manifest[f"{name}_sha256"] == snapshot[f"{name}_sha256"] == checksums
    assert pq.read_table(labeled / "labels.parquet").num_rows == 130

    prepared_dir = prepare_model_input(labeling_dir=labeled, pairs_path=catalog / "pairs.parquet",
                                        queries_path=catalog / "queries.parquet", output_dir=tmp_path / "prepared")
    prepared = json.loads((prepared_dir / "manifest.json").read_text())
    assert prepared["labeling_manifest_sha256"] == sha256(labeled / "manifest.json")
    for name in ("manual_publications", "auto_publications"):
        file = f"{name}.parquet"
        digest = sha256(labeled / file)
        assert pq.read_table(labeled / file).equals(design[name])
        assert label_manifest["output_sha256"][file] == prepared["source_sha256"][file] == digest
        assert prepared["output_sha256"][file] == sha256(prepared_dir / file) == digest

    model_dir = tmp_path / "model"
    run_model(input_dir=prepared_dir, output_dir=model_dir, seed=2026)
    model_manifest = json.loads((model_dir / "manifest.json").read_text())
    assert model_manifest["prepared_input"] == prepared
    assert model_manifest["prepared_input_manifest_sha256"] == sha256(prepared_dir / "manifest.json")
    for name in ("manual_publications", "auto_publications"):
        assert model_manifest["input_sha256"][name] == {f"{name}.parquet": sha256(labeled / f"{name}.parquet")}
    # Check the reporting pool sizes without treating synthetic MRR as evidence
    # about the real project corpus.
    metrics = json.loads((model_dir / "metrics.json").read_text())
    assert metrics["test"]["manual"]["entries"] == 20
    assert metrics["test"]["auto"]["entries"] == 10
    assert metrics["test"]["manual"]["papers_total"] == metrics["test"]["auto"]["papers_total"] == 1

    exports = tmp_path / "exports"
    config = tmp_path / "members.yaml"
    config.write_text(yaml.safe_dump(dict(seed=2026, members=["m1"], paths=dict(
        m2_dir=str(m2), work_dir=str(catalog), output_dir=str(exports)))), encoding="utf-8")
    arguments = ["--stage", "export", "--config", str(config), "--member", "m1",
                 "--labeling-dir", str(labeled), "--model-dir", str(model_dir), "--rows-per-shard", "25"]
    export_main([*arguments, "--run-id", "verified"])
    stage = exports / "verified" / "export_m1"
    dataset = stage / "dataset"
    exported = json.loads((stage / "manifest.json").read_text())
    assert exported["matching_snapshot"] == snapshot
    assert exported["snapshot_verified_against_tv2"] is True and exported["preview"] is False
    assert exported["labeling_manifest_sha256"] == sha256(labeled / "manifest.json")
    assert exported["model_manifest_sha256"] == sha256(model_dir / "manifest.json")
    expected_counts = dict(papers=8, references=16, elements=16, hierarchy=8, bibtex=130, predictions=130)
    assert exported["row_counts"] == expected_counts
    assert {folder.name for folder in (dataset / "data").iterdir()} == set(HF_TABLES)
    for name, count in expected_counts.items():
        shards = sorted((dataset / "data" / name).glob("*.parquet"))
        assert sum(pq.ParquetFile(shard).metadata.num_rows for shard in shards) == count
    assert check_dataset(dataset, publication_ids=ids, splits=pq.read_table(labeled / "splits.parquet"))["ok"]

    # Reuse the same trained run: changes to either M2 table must fail against
    # the ORIGINAL upstream snapshot and must publish no new export directory.
    for name in ("elements", "hierarchy"):
        source = m2 / f"{name}.parquet"
        original = source.read_bytes()
        table = pq.read_table(source)
        changed = table.to_pylist()
        changed[0]["content" if name == "elements" else "version"] = "Changed after training" if name == "elements" else 2
        try:
            pq.write_table(pa.Table.from_pylist(changed, schema=table.schema), source)
            with pytest.raises(ValueError, match=f"{name} checksum differs from matching snapshot"):
                export_main([*arguments, "--run-id", f"changed-{name}"])
            assert not (exports / f"changed-{name}").exists()
        finally:
            source.write_bytes(original)
    assert sha256(handoff) == snapshot["m2_manifest_sha256"]
