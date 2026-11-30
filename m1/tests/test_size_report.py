import json

from m1.src.schema import SOURCE_ASSET_POLICY
from m1.src.tools.size_report import summarize


def _version(run, key, v, before, kept, inventory, m2_input, complete=True, status="ok"):
    d = run / "papers" / key / "versions" / f"v{v}"
    d.mkdir(parents=True)
    identity = {"arxiv_id": key.replace("-", "."), "version": v}
    audit = {**identity, "policy": SOURCE_ASSET_POLICY, "archive_scan_complete": complete, "inventory": inventory,
             "extraction": {"unpacked_total_bytes": before, "kept_source_bytes": kept}}
    (d / "source_assets_audit.json").write_text(json.dumps(audit))
    (d / "manifest.json").write_text(json.dumps({**identity, "kept_source_bytes": m2_input,
                                               "extract_status": status}))
    return d


def _item(path, size, suffix, disposition="retained"):
    return {"path": path, "bytes": size, "suffix": suffix, "disposition": disposition}


def test_sums_versions_and_separates_rule_from_preserve(tmp_path):
    inv = [_item("a.tex", 10, ".tex"), _item("a.sty", 5, ".sty"), _item("f.png", 100, ".png", "filtered")]
    _version(tmp_path, "2501-00001", 1, 115, 15, inv, 20)
    _version(tmp_path, "2501-00001", 2, 115, 15, inv, 20)
    result = summarize(tmp_path)
    mean = result["mean_bytes_per_paper"]
    assert result["papers_measured"] == 1
    assert (mean["before"], mean["rule"], mean["preserve"], mean["m2_input"]) == (230, 20, 30, 40)


def test_incomplete_version_makes_paper_unmeasured(tmp_path):
    _version(tmp_path, "2501-00002", 1, 10, 10, [], 10)
    _version(tmp_path, "2501-00002", 2, 10, 10, [], 10, complete=False)
    result = summarize(tmp_path)
    assert result["papers_measured"] == 0
    assert result["papers_unmeasured"] == 1


def test_reports_skip_rows_and_version_paths_with_scan_coverage(tmp_path):
    duplicate = dict(_item("refs.dat", 5, ".dat", "filtered"), reason="unsafe_entry_skipped")
    directory = dict(_item("../figs", 0, "<none>", "filtered"), reason="unsafe_directory_skipped")
    large = dict(_item("results.txt", 100, ".txt", "filtered"), reason="oversize_optional_asset")
    _version(tmp_path, "2501-00001", 1, 120, 10, [duplicate, duplicate, directory, large], 20)
    _version(tmp_path, "2501-00001", 2, 15, 10, [duplicate], None, status="failed")
    _version(tmp_path, "2501-00002", 1, None, None, [duplicate], None, complete=False, status="failed")
    missing = _version(tmp_path, "2501-00003", 1, None, None, [], None, status="failed")
    (missing / "source_assets_audit.json").unlink()
    result = summarize(tmp_path)
    assert result["archive_scan_versions"] == {
        "complete": 2, "incomplete": 1, "missing_or_invalid_audit": 1,
        "missing_version_directory": 0, "excluded": 2,
    }
    assert result["archive_skips"]["unsafe_entry_skipped"] == {
        "inventory_rows": 3, "unique_paths": 2, "affected_versions": 2,
        "successful_affected_versions": 1,
    }
    for reason in ("unsafe_directory_skipped", "oversize_optional_asset"):
        assert result["archive_skips"][reason] == {
            "inventory_rows": 1, "unique_paths": 1, "affected_versions": 1,
            "successful_affected_versions": 1,
        }


def test_expected_versions_and_assigned_papers_without_directories_are_unmeasured(tmp_path):
    version = _version(tmp_path, "2501-00001", 1, 100, 10, [], 10)
    _version(tmp_path, "2501-00003", 1, 200, 20, [], 20)
    (version.parents[1] / "metadata.json").write_text(json.dumps({"versions": [1, 2]}))
    (tmp_path / "run.json").write_text(json.dumps({"input_ids": ["2501.00001", "2501.00002"]}))
    result = summarize(tmp_path)
    assert result["papers_measured"] == 0
    assert result["papers_unmeasured"] == 2
    assert result["papers_without_version_inventory"] == 1
    assert result["archive_scan_versions"]["missing_version_directory"] == 1
    assert result["archive_scan_versions"]["excluded"] == 1
