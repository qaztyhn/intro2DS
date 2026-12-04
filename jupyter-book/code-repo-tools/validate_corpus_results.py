"""Check exported counts and denominators against coverage CSVs (offline)."""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path


def validate(root):
    available = []
    for path in sorted(root.glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("status") != "available":
            assert d.get("m1") is None and d.get("m2") is None
            continue
        available.append(d)
        m1, m2 = d["m1"], d["m2"]
        with (root / d["coverage_file"]).open(encoding="utf-8") as stream:
            papers = list(csv.DictReader(stream))
        with (root / d["versions_file"]).open(encoding="utf-8") as stream:
            versions = list(csv.DictReader(stream))
        assert len(papers) == len({p["arxiv_id"] for p in papers}) == d["expected_publications"]
        assert len(versions) == len({(v["arxiv_id"], v["version"]) for v in versions}) == m1["versions"]
        assert sum(p["complete"] == "True" for p in papers) == m1["complete"]
        assert sum(m1["incomplete_by_reason"].values()) + m1["complete"] == len(papers)
        assert dict(Counter(p["incomplete_reason"] for p in papers if p["complete"] != "True")) == m1["incomplete_by_reason"]
        assert dict(Counter(v["extract"] for v in versions)) == m1["extract_status"]
        counts = Counter(p["m2_status"] for p in papers)
        assert counts.pop("missing", 0) == m2["publications_missing"]
        assert dict(counts) == m2["publication_status"]
        assert sum(m2["version_status"].values()) == m2["versions"]
        assert m1["sizes"]["papers_measured"] + m1["sizes"]["papers_unmeasured"] == len(papers)
        assert 0 <= m2["elements_after"] <= m2["elements_before"]
        assert m2["bibtex_after"] >= 0
        if m2["bibtex_before"] is not None:
            assert m2["bibtex_after"] <= m2["bibtex_before"]
        else:
            assert m2.get("unavailable_measurements", {}).get("bibtex_before")
        if m2.get("bibtex_before_file"):
            derived = json.loads((root / m2["bibtex_before_file"]).read_text(encoding="utf-8"))
            r = derived["result"]
            assert derived["member"] == d["member"]
            assert sum(p["bibtex_before"] for p in derived["passes"]) - sum(p["bibtex_before"] for p in derived["overlap"]["per_publication"]) == r["bibtex_before"] == m2["bibtex_before"]
            assert sum(p["bibtex_after"] for p in derived["passes"]) - sum(p["bibtex_after"] for p in derived["overlap"]["per_publication"]) == r["bibtex_after_merged"] == m2["bibtex_after"]
            assert len({p["arxiv_id"] for p in derived["overlap"]["per_publication"]}) == len(derived["overlap"]["publications"])
            assert all(p["rows_in_dropped_run_table"] == p["rows_in_merged_table"] == p["bibtex_after"] for p in derived["overlap"]["per_publication"])
            assert not m2.get("unavailable_measurements", {}).get("bibtex_before")
            evidence = next(e for e in d["evidence"]["m2"] if e.get("file") == m2["bibtex_before_file"])
            assert evidence["sha256"] == hashlib.sha256((root / m2["bibtex_before_file"]).read_bytes()).hexdigest()
        if m2.get("bibtex_volume_file"):
            volume = json.loads((root / m2["bibtex_volume_file"]).read_text(encoding="utf-8"))
            assert volume["member"] == d["member"] and volume["rows"] == m2["bibtex_after"]
            published = {e["name"]: e["sha256"] for e in d["evidence"]["m2"] if e.get("name") == "bibtex.parquet"}
            assert volume["source"]["sha256"] == published["bibtex.parquet"], "volume evidence read another bibtex table"
            above = volume["above_threshold"]
            assert above["rows"] <= volume["rows"] and above["publications"] <= volume["publications_with_rows"]
            assert volume["publications_with_rows"] + volume["publications_without_rows"] == d["expected_publications"]
            assert [t["entries"] for t in volume["top_publications"]] == sorted((t["entries"] for t in volume["top_publications"]), reverse=True)
            assert volume["top_publications"][0]["entries"] == volume["entries_per_publication"]["max"]
        assert 0 <= m2["citation_found"] <= m2["citation_total"]
        if m2.get("version_status_file"):
            with (root / m2["version_status_file"]).open(encoding="utf-8") as stream:
                parser_versions = list(csv.DictReader(stream))
            assert len(parser_versions) == len({(r["arxiv_id"], r["version"]) for r in parser_versions}) == m2["versions"]
            assert dict(Counter(r["status"] for r in parser_versions)) == m2["version_status"]
            assert {r["arxiv_id"] for r in parser_versions} == {p["arxiv_id"] for p in papers if p["m2_status"] != "missing"}
            assert sum(r["has_tex"] == "True" for r in parser_versions) == m2["versions_with_tex"]
            if m2.get("table_coverage_file"):
                with (root / m2["table_coverage_file"]).open(encoding="utf-8") as stream:
                    output_versions = {(r["arxiv_id"], r["version"]) for r in csv.DictReader(stream)}
                expected = {(r["arxiv_id"], r["version"]) for r in parser_versions if r["status"] in ("ok", "partial")}
                assert output_versions == expected
        if "ok_or_partial" in m2["version_status"]:
            assert m2["status_detail_available"] is False
            assert m2["version_status"]["ok_or_partial"] == m2["output_root_versions"]
            assert m2["publication_status"]["ok_or_partial"] == sum(int(p["m2_usable_versions"]) > 0 for p in papers)
            assert "ok" not in m2["publication_status"] and "partial" not in m2["publication_status"]
        if m2.get("version_failures_file"):
            with (root / m2["version_failures_file"]).open(encoding="utf-8") as stream:
                failures = list(csv.DictReader(stream))
            assert len(failures) == len({(r["arxiv_id"], r["version"]) for r in failures}) == m2["version_status"]["failed"]
            failed_ids = {r["arxiv_id"] for r in failures}
            assert {p["arxiv_id"] for p in papers if p["m2_status"] == "failed"} == {
                p["arxiv_id"] for p in papers if p["arxiv_id"] in failed_ids and int(p["m2_usable_versions"]) == 0}
            assert all(p["arxiv_id"] not in failed_ids and int(p["m2_usable_versions"]) == 0 for p in papers if p["m2_status"] == "no_tex")
        if m1.get("collection_audit_file"):
            audit_path = root / m1["collection_audit_file"]
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            with (audit_path.parent / audit["coverage_file"]).open(encoding="utf-8") as stream:
                missing = list(csv.DictReader(stream))
            assert audit["member"] == d["member"]
            assert audit["assigned_ids"] == d["expected_publications"]
            assert audit["corpus_publications"] == m1["observed"]
            assert audit["assigned_ids_with_positive_attempt_count"] <= audit["assigned_ids"]
            assert {r["arxiv_id"] for r in missing} == {p["arxiv_id"] for p in papers if p["observed"] == "False"}
            assert len(missing) == len({r["arxiv_id"] for r in missing}) == audit["remaining"]
            assert dict(Counter(r["failure_group"] for r in missing)) == audit["failure_groups"]
            assert dict(Counter(r["retry_error_code"] for r in missing)) == audit["retry_error_counts"]
            assert sum(audit["original_status_counts"].values()) == audit["assigned_ids"]
            assert audit["retried_ids"] == audit["successful_retry"] + audit["remaining"]
        if m2.get("table_coverage_file"):
            with (root / m2["table_coverage_file"]).open(encoding="utf-8") as stream:
                table_versions = list(csv.DictReader(stream))
            roots = {(r["arxiv_id"], r["version"]) for r in table_versions}
            hierarchy = {(r["arxiv_id"], r["version"]) for r in table_versions if r["has_hierarchy"] == "True"}
            assert len(roots) == len(table_versions) == m2["output_root_versions"]
            assert len(hierarchy) == m2["hierarchy_versions"]
            assert len(roots - hierarchy) == m2["root_only_versions"]
            hc = Counter(a for a, _ in hierarchy)
            rc = Counter(a for a, _ in roots)
            assert all(int(p["m2_hierarchy_versions"]) == hc[p["arxiv_id"]] for p in papers if p["m2_status"] != "missing")
            assert all(int(p["m2_usable_versions"]) == rc[p["arxiv_id"]] for p in papers if p["m2_status"] != "missing")
        if m2.get("partial_qa_file"):
            with (root / m2["partial_qa_file"]).open(encoding="utf-8") as stream:
                partial = list(csv.DictReader(stream))
            q = m2["partial_qa"]
            assert len(partial) == q["partial_publications"] == m2["publication_status"].get("partial", 0)
            assert {p["arxiv_id"] for p in partial} == {p["arxiv_id"] for p in papers if p["m2_status"] == "partial"}
            assert sum(int(p["hierarchy_rows"]) > 0 for p in partial) == q["partial_with_hierarchy"]
            assert sum(int(p["bibtex_entries"]) == 0 for p in partial) == q["partial_without_bibtex"]
            assert sum(int(p["missing_cited_keys"]) > 0 for p in partial) == q["partial_missing_citation_keys"]
        print(d["member"], "counts, coverage, paired measurements and denominators: PASS")
    assert available, "No measured ranges"


if __name__ == "__main__":
    import sys
    validate(Path(sys.argv[1] if len(sys.argv) > 1 else "book/data/corpus_results"))
