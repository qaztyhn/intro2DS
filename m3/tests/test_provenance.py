import json
from pathlib import Path
import subprocess

import pytest
import pyarrow.parquet as pq

from m3.src import provenance
from m3.src import pairing
from m3.src.contracts import make_table
from m3.src.labeling import run_labeling
from m3.tests.provenance_helpers import m2_pairing_fields
from m3.tests.test_features import P, tables
from m3.tests.test_labels import write_runner_inputs


@pytest.mark.parametrize("error", [
    subprocess.CalledProcessError(128, "git"),
    FileNotFoundError("git"),
    subprocess.TimeoutExpired("git", 10),
])
def test_git_errors_return_none(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "check_output", fail)
    assert provenance.git_commit() is None
    assert provenance.git_dirty() is None


def test_git_uses_source_directory_from_nonrepo_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(provenance.__file__).resolve().parent)
    head, dirty = provenance.git_commit(), provenance.git_dirty()
    monkeypatch.chdir(tmp_path)
    assert provenance.git_commit() == head
    assert provenance.git_dirty() == dirty


def test_labeling_completes_without_git(tmp_path, monkeypatch):
    inputs, gold = write_runner_inputs(tmp_path)
    output = tmp_path / "complete"

    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "check_output", missing_git)
    result = run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=output)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert result["complete"] is True and result["labels"] == 130
    assert manifest == result
    assert manifest["commit"] is None and manifest["git_dirty"] is None


def pairing_inputs(tmp_path, *, shards=False, benchmark=False):
    catalog, m2 = tmp_path / "catalog", tmp_path / "m2"
    catalog.mkdir()
    m2.mkdir()
    bibtex, references = tables()
    bibtex_path = m2 / "bibtex.parquet"
    pq.write_table(bibtex, bibtex_path)
    m2_pairing_fields(m2, bibtex_path=bibtex_path)
    for name, table in {
        "papers": make_table("papers", [{"arxiv_id": P}]),
        "references": references,
        "queries": make_table("queries", [{"arxiv_id": r["arxiv_id"], "citation_key": r["citation_key"]}
                                           for r in bibtex.to_pylist()]),
        "crawl_status": make_table("crawl_status", [{"arxiv_id": P, "status": "ok", "candidate_count": 2}]),
    }.items():
        pq.write_table(table, catalog / f"{name}.parquet")
    paths = {name: m2 / f"{name}.parquet" for name in provenance.M2_TABLES}
    if shards:
        for name, path in paths.items():
            table = pq.read_table(path)
            path.unlink()
            path.mkdir()
            (path / "shards").mkdir()
            pq.write_table(table, path / "shards/part-00000.parquet")
    checksums = {name: provenance.bibtex_checksums(path) for name, path in paths.items()}
    payload = ({"output": {"files": {f"{name}.parquet": {"sha256": next(iter(hashes.values()))}
                                      for name, hashes in checksums.items()}}}
               if benchmark else checksums)
    handoff = m2 / "tv2_checksums.json"
    handoff.write_text(json.dumps(payload), encoding="utf-8")
    ids = tmp_path / "ids.txt"
    ids.write_text(P + "\n")
    args = ["--catalog-dir", str(catalog), "--bibtex-path", str(bibtex_path),
            "--ids-file", str(ids), "--output-dir", str(tmp_path / "paired"),
            "--m2-dir", str(m2), "--expected-m2-checksums", str(handoff)]
    return args, paths, handoff


@pytest.mark.parametrize("shards,benchmark", [(False, False), (True, False), (False, True)])
def test_pairing_records_verified_full_m2_snapshot(tmp_path, shards, benchmark):
    args, paths, handoff = pairing_inputs(tmp_path, shards=shards, benchmark=benchmark)
    assert pairing.main(args) == 0
    path = tmp_path / "paired/manifest.json"
    manifest = json.loads(path.read_bytes())
    assert manifest["snapshot_verified_against_tv2"] is True
    assert manifest["inputs_unchanged_during_run"] is True
    assert manifest["m2_manifest_sha256"] == provenance.sha256(handoff)
    snapshot = provenance.matching_snapshot(manifest, provenance.sha256(path))
    for name, source in paths.items():
        assert snapshot[f"{name}_sha256"] == provenance.bibtex_checksums(source)
    provenance.verify_m2_snapshot(snapshot)


@pytest.mark.parametrize("name", provenance.M2_TABLES)
def test_pairing_rejects_changed_m2_table_before_start(tmp_path, name):
    args, paths, _ = pairing_inputs(tmp_path)
    table = pq.read_table(paths[name]).replace_schema_metadata({"changed": "after TV2 handoff"})
    pq.write_table(table, paths[name])
    with pytest.raises(ValueError, match=f"{name} SHA256 mismatch"):
        pairing.main(args)
    assert not (tmp_path / "paired").exists()


@pytest.mark.parametrize("name", ["elements", "hierarchy"])
def test_pairing_does_not_fill_missing_upstream_checksums_from_current_files(tmp_path, name):
    args, _, handoff = pairing_inputs(tmp_path)
    expected = json.loads(handoff.read_bytes())
    del expected[name]
    handoff.write_text(json.dumps(expected))
    with pytest.raises(ValueError, match=f"missing or invalid {name} checksums"):
        pairing.main(args)
    assert not (tmp_path / "paired").exists()


@pytest.mark.parametrize("name", ["elements", "hierarchy", "handoff"])
def test_pairing_rejects_m2_changes_during_run(tmp_path, monkeypatch, name):
    args, paths, handoff = pairing_inputs(tmp_path)
    prepare = pairing.prepare_pairs

    def change_during_pairing(**kwargs):
        output = prepare(**kwargs)
        if name == "handoff":
            handoff.write_text(handoff.read_text() + "\n")
        else:
            table = pq.read_table(paths[name]).replace_schema_metadata({"changed": "during pairing"})
            pq.write_table(table, paths[name])
        return output

    monkeypatch.setattr(pairing, "prepare_pairs", change_during_pairing)
    with pytest.raises(RuntimeError, match="Input changed during pairing"):
        pairing.main(args)
    manifest = json.loads((tmp_path / "paired/manifest.json").read_bytes())
    assert manifest["snapshot_verified_against_tv2"] is False
    assert manifest["inputs_unchanged_during_run"] is False


def test_bibtex_only_verification_stays_provisional(tmp_path):
    args, paths, _ = pairing_inputs(tmp_path)
    args = args[:args.index("--m2-dir")] + ["--expected-bibtex-sha256", provenance.sha256(paths["bibtex"])]
    assert pairing.main(args) == 0
    manifest = json.loads((tmp_path / "paired/manifest.json").read_bytes())
    assert manifest["snapshot_verified_against_tv2"] is False
    assert manifest["elements_sha256"] is None
    assert manifest["m2_manifest_sha256"] is None


@pytest.mark.parametrize("field", ["elements_sha256", "hierarchy_sha256", "m2_manifest_sha256"])
def test_labeling_does_not_promote_legacy_pairing_to_verified(tmp_path, field):
    inputs, gold = write_runner_inputs(tmp_path)
    path = inputs / "manifest.json"
    original = json.loads(path.read_bytes())
    del original[field]
    path.write_text(json.dumps(original))
    with pytest.raises(ValueError, match="M2 snapshot"):
        run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "official")
    assert not (tmp_path / "official").exists()
    result = run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "provisional",
                          allow_unverified_snapshot=True)
    assert result["complete"] is True
    assert result["snapshot_verified_against_tv2"] is False
    assert result["snapshot_verification_override_used"] is True


def test_labeling_carries_original_full_m2_snapshot(tmp_path):
    inputs, gold = write_runner_inputs(tmp_path)
    pairing_path = inputs / "manifest.json"
    original = json.loads(pairing_path.read_bytes())
    result = run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "labels")
    assert result["matching_snapshot"] == provenance.matching_snapshot(original, provenance.sha256(pairing_path))
    assert result["snapshot_verified_against_tv2"] is True
