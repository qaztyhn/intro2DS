"""Export offline M1/M2 evidence into per-range JSON consumed by the book.

Run with a JSON plan: python export_corpus_results.py PLAN.json --out book/data/corpus_results
An optional plan key ``m2_bibtex_before`` points to the output of derive_bibtex_before_085.py;
an already exported range is updated with
``--patch-bibtex-before book/data/corpus_results/24120085.json book/data/corpus_results/evidence/24120085_bibtex_before.json``.
The plan selects local M1 directories or cached JSON bundles read from shared ZIPs.
No crawl, source mutation, or networking occurs here. Only summaries and coverage CSVs
are published; cached source records stay outside book/data.
"""
import argparse
import csv
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def version_number(name):
    return int(name.rsplit("/versions/v", 1)[1].split("/", 1)[0])


def summarize_paper(identity, records):
    meta = records.get("metadata.json", {})
    refs = records.get("references.json", {})
    expected = set(meta.get("versions") or [])
    manifests = {version_number("/" + name): value for name, value in records.items()
                 if name.startswith("versions/v") and name.endswith("/manifest.json")}
    if meta and meta.get("arxiv_id") != identity:
        raise ValueError(f"Metadata identity mismatch: {identity}")
    for number, record in manifests.items():
        if record.get("arxiv_id") != identity or record.get("version") != number:
            raise ValueError(f"Manifest identity mismatch: {identity}v{number}")
    observed = set(manifests)
    versions = []
    for number in sorted(expected | observed):
        m = manifests.get(number, {})
        directory = f"versions/v{number}/"
        audit = records.get(directory + "source_assets_audit.json")
        recovery = records.get(directory + "recovery_provenance.json")
        audit = audit if audit is not None else recovery
        audit = audit or {}
        ex = audit.get("extraction") or {}
        inv = audit.get("inventory", ex.get("asset_inventory", []))
        skipped = m.get("skipped_core_assets")
        if skipped is None and audit.get("policy") == "preserve-convert-v1":
            skipped = [x["path"] for x in inv if x.get("reason") == "unsafe_entry_skipped"
                       and x.get("source_like") is True]
        status = m.get("extract_status", "missing")
        if status in ("ok", "empty") and skipped:
            status = "partial"
        complete_scan = audit.get("archive_scan_complete", ex.get("archive_scan_complete")) is True
        before = ex.get("unpacked_total_bytes") if complete_scan else None
        if not audit:
            before = m.get("unpacked_total_bytes")
        versions.append(dict(arxiv_id=identity, version=number,
                             download=m.get("download_status", "missing"), extract=status,
                             error_code=("CORE_ASSETS_SKIPPED" if status == "partial" and skipped
                                         else m.get("error_code")),
                             before_bytes=before, m1_bytes=m.get("m1_source_bytes"),
                             m2_bytes=m.get("kept_source_bytes"),
                             original_bytes=ex.get("kept_source_bytes") if complete_scan else None))
    good = (bool(expected) and expected == observed and meta.get("latest_version") == max(expected)
            and expected == set(range(1, max(expected) + 1)))
    complete = good and meta.get("status") == "ok" and all(
        v["download"] == "ok" and v["extract"] in ("ok", "empty") for v in versions)
    observed_paper = bool(meta or manifests)
    if complete:
        incomplete_reason = None
    elif not observed_paper:
        incomplete_reason = "missing_record"
    elif meta.get("status") != "ok":
        incomplete_reason = "metadata_not_ok"
    elif any(v["download"] == "failed" for v in versions):
        incomplete_reason = "download_failed"
    elif any(v["extract"] == "failed" for v in versions):
        incomplete_reason = "extract_failed"
    elif any(v["extract"] == "partial" for v in versions):
        incomplete_reason = "extract_partial"
    elif not good:
        incomplete_reason = "version_coverage_mismatch"
    else:
        incomplete_reason = "unfinished_or_unknown"
    values = refs.get("references") or []
    sizes = {}
    for field in ("before_bytes", "m1_bytes", "m2_bytes", "original_bytes"):
        sizes[field] = sum(v[field] for v in versions) if good and all(
            isinstance(v[field], int) and v[field] >= 0 for v in versions) else None
    return dict(arxiv_id=identity, observed=observed_paper, metadata=meta.get("status", "missing"),
                incomplete_reason=incomplete_reason,
                expected_versions=len(expected), observed_versions=len(observed), complete=complete,
                references_status=refs.get("status", "missing"), references=len(values),
                references_with_arxiv=sum(bool(v.get("ref_arxiv_id")) for v in values),
                version_count=len(versions), sizes=sizes), versions


def load_m1(plan):
    ids = [line.split("#")[0].strip() for line in Path(plan["ids_file"]).read_text().splitlines()]
    ids = [value for value in ids if value]
    if len(ids) != len(set(ids)):
        raise ValueError("Assigned ID list contains duplicates")
    evidence, results = [], []
    if plan.get("m1_dir"):
        def load_one(identity):
            folder = Path(plan["m1_dir"]) / "papers" / identity.replace(".", "-")
            records = {}
            for name in ("metadata.json", "references.json"):
                if (folder / name).is_file():
                    records[name] = read(folder / name)
            for path in (folder / "versions").glob("v*/*.json"):
                if path.name in ("manifest.json", "source_assets_audit.json", "recovery_provenance.json"):
                    records[path.relative_to(folder).as_posix()] = read(path)
            return summarize_paper(identity, records)
        with ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(load_one, ids))
        local_evidence = {"directory": plan["m1_dir"], "ids_sha256": digest(plan["ids_file"])}
        overlay = Path(plan["m1_dir"]) / "overlay_manifest.json"
        if overlay.is_file():
            local_evidence["overlay_manifest_sha256"] = digest(overlay)
        evidence.append(local_evidence)
    else:
        papers = defaultdict(dict)
        conflicts = []
        for path in sorted(Path(plan["m1_bundles"]).glob("*.json")):
            bundle = read(path)
            evidence.append({"archive": bundle["archive_name"], "file_id": bundle["file_id"],
                             "archive_bytes": bundle["archive_size"], "selected_json_sha256": digest(path)})
            for name, record in bundle["records"].items():
                parts = name.split("/papers/", 1) if "/papers/" in name else name.split("papers/", 1)
                if len(parts) != 2:
                    continue
                key, relative = parts[1].split("/", 1)
                identity = key.replace("-", ".")
                if identity not in ids:
                    continue
                value = record["data"]
                if relative in papers[identity] and papers[identity][relative] != value:
                    conflicts.append(f"{identity}/{relative}")
                papers[identity][relative] = value
        if conflicts:
            raise ValueError(f"Conflicting M1 records across ZIPs; require explicit snapshot policy: {conflicts[:8]}")
        results = [summarize_paper(identity, papers[identity]) for identity in ids]
    publications = [r for r, _ in results]
    versions = [v for _, vv in results for v in vv]
    paired = [p for p in publications if p["sizes"]["before_bytes"] is not None
              and p["sizes"]["m1_bytes"] is not None]
    sizes = dict(papers_measured=len(paired), papers_unmeasured=len(ids)-len(paired),
                 before_bytes=sum(p["sizes"]["before_bytes"] for p in paired),
                 after_m1_bytes=sum(p["sizes"]["m1_bytes"] for p in paired),
                 definition="Paired publication totals over all recorded versions: original unpacked bytes from complete audit scans versus m1_source bytes. Missing measurements are excluded together.")
    failures = defaultdict(list)
    for v in versions:
        for stage, field in (("download", "download"), ("extract", "extract")):
            if v[field] == "failed":
                failures[stage, v["error_code"] or "NOT_RECORDED"].append(v)
    failure_counts = [dict(stage=stage, error_code=code, versions=len(rows),
                           publications=len({r["arxiv_id"] for r in rows}))
                      for (stage, code), rows in sorted(failures.items())]
    summary = dict(assigned=len(ids), observed=sum(p["observed"] for p in publications),
                   complete=sum(p["complete"] for p in publications), versions=len(versions),
                   incomplete_by_reason=dict(Counter(p["incomplete_reason"] for p in publications if not p["complete"])),
                   failure_counts=failure_counts,
                   metadata_status=dict(Counter(p["metadata"] for p in publications)),
                   extract_status=dict(Counter(v["extract"] for v in versions)),
                   references_status=dict(Counter(p["references_status"] for p in publications)),
                   references_total=sum(p["references"] for p in publications),
                   references_with_arxiv=sum(p["references_with_arxiv"] for p in publications),
                   version_histogram=dict(Counter(p["expected_versions"] for p in publications)), sizes=sizes)
    return summary, publications, versions, evidence


def pub_status(versions):
    states = {v["status"] for v in versions}
    if states & {"ok", "partial"}:
        return "ok" if states <= {"ok", "no_tex"} else "partial"
    return "no_tex" if states == {"no_tex"} else "failed"


def apply_bibtex_before(summary, evidence, source, relative):
    """Set m2.bibtex_before from a derivation file (see derive_bibtex_before_085.py).

    Only accepted when the file's merged after-dedup total equals the exported
    ``bibtex_after``: the same subtraction was done on both sides.
    """
    derived = read(source)
    result = derived["result"]
    if result["bibtex_after_merged"] != summary["bibtex_after"]:
        raise ValueError("BibTeX derivation describes another merged scope than the exported bibtex_after")
    if not result["bibtex_before"] >= summary["bibtex_after"]:
        raise ValueError("BibTeX before dedup is smaller than after dedup")
    summary["bibtex_before"] = result["bibtex_before"]
    summary["bibtex_before_file"] = relative
    unavailable = summary.get("unavailable_measurements", {})
    unavailable.pop("bibtex_before", None)
    if not unavailable:
        summary.pop("unavailable_measurements", None)
    evidence.append({"file": relative, "sha256": digest(source), "definition": derived["method"],
                     "inputs_sha256": derived["inputs_sha256"],
                     "pass_qa_report_sha256": {p["directory"]: p["qa_report_sha256"] for p in derived["passes"]},
                     "rerun_qa_report_sha256": {r["dropped_run"]: r["qa_report_sha256"] for r in derived["overlap"]["reruns"]}})


def load_m2(plan):
    if plan.get("m2_verified_summary"):
        # Merged tables may lack per-version processing reports. Preserve the
        # explicitly unknown classifications and unavailable pre-dedup counts.
        payload = read(plan["m2_verified_summary"])
        summary = payload["summary"]
        publication_rows = {r["arxiv_id"]: r for r in payload["publications"]}
        if len(publication_rows) != len(payload["publications"]):
            raise ValueError("Duplicate publication in verified merged summary")
        assert len(publication_rows) == summary["publications_reported"]
        assert dict(Counter(r["status"] for r in publication_rows.values())) == summary["publication_status"]
        assert sum(summary["version_status"].values()) == summary["versions"]
        evidence = payload.get("evidence", []) + [{"file": plan["m2_verified_summary"],
                     "sha256": digest(plan["m2_verified_summary"]),
                     "definition": payload["definition"]}]
        return summary, publication_rows, evidence
    qa_reports, publication_rows, evidence = [], {}, []
    if plan.get("m2_bundles"):
        for path in sorted(Path(plan["m2_bundles"]).glob("*.json")):
            bundle = read(path)
            evidence.append({"archive": bundle["archive_name"], "file_id": bundle["file_id"],
                             "archive_bytes": bundle["archive_size"], "selected_json_sha256": digest(path)})
            for name, record in bundle["records"].items():
                value = record["data"]
                if name.endswith("qa_report.json"):
                    qa_reports.append(value)
                if name.endswith("batch_manifest.json"):
                    for identity, state in value.get("statuses", {}).items():
                        publication_rows[identity] = {"arxiv_id": identity, "status": state}
                if name.endswith("processing_report.json") and "publications" in value:
                    for r in value["publications"]:
                        vv = r["version_status"]
                        publication_rows[r["arxiv_id"]] = dict(arxiv_id=r["arxiv_id"], status=pub_status(vv),
                            recorded_versions=len(vv), usable_versions=sum(v["status"] in ("ok", "partial") for v in vv))
    else:
        qa_reports = [read(plan["m2_qa"])]
        report = read(plan["m2_report"])
        for r in report["publications"]:
            vv = r["version_status"]
            publication_rows[r["arxiv_id"]] = dict(arxiv_id=r["arxiv_id"], status=pub_status(vv),
                recorded_versions=len(vv), usable_versions=sum(v["status"] in ("ok", "partial") for v in vv))
        evidence = [{"file": plan[k], "sha256": digest(plan[k])} for k in ("m2_qa", "m2_report")]
    if plan.get("m2_version_coverage"):
        coverage_path = Path(plan["m2_version_coverage"])
        pairs = set()
        with coverage_path.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                pairs.add((row["arxiv_id"], int(row["version"])))
        counts = Counter(identity for identity, _ in pairs)
        for identity, row in publication_rows.items():
            row["usable_versions"] = counts[identity]
        evidence.append({"file": str(coverage_path), "sha256": digest(coverage_path),
                         "definition": "Distinct publication/version pairs independently observed in exported tables; this alone does not prove non-root hierarchy content."})
    statuses, kinds = Counter(), Counter()
    totals = Counter()
    for qa in qa_reports:
        counts = qa["versions"]["counts"]
        statuses.update(counts["by_status"])
        totals.update({"versions": counts["versions"], "versions_with_tex": counts["versions_with_tex"]})
        t = qa["tables"]
        for label, field, target in [("elements_before", "non_root_occurrences", "element_dedup"),
                                     ("elements_after", "unique_non_root_elements", "element_dedup"),
                                     ("bibtex_before", "entries_before_dedup", "bibtex"),
                                     ("bibtex_after", "entries_after_dedup", "bibtex")]:
            totals[label] += t[target][field]
        for k, v in t.get("elements_by_kind", {}).items():
            if isinstance(v, int): kinds[k] += v
        totals["validation_errors"] += qa["validation"]["error_total"]
        totals["validation_warnings"] += qa["validation"]["warning_total"]
        rate = qa["validation"].get("citation_coverage") or {}
        totals["citation_found"] += rate.get("numerator", 0)
        totals["citation_total"] += rate.get("denominator", 0)
        consistency = qa["versions"].get("consistency", {})
        totals["missing_table_versions"] += consistency.get("versions_expected_in_tables_but_missing", 0)
        totals["unexpected_table_versions"] += consistency.get("versions_in_tables_without_an_exported_status", 0)
    if not qa_reports:
        raise ValueError("No M2 QA report; cannot publish zero counts for unknown data")
    if sum(q["versions"]["counts"]["publications"] for q in qa_reports) != len(publication_rows):
        raise ValueError("M2 QA and publication registry do not describe the same disjoint scope")
    summary = dict(totals, publication_status=dict(Counter(p["status"] for p in publication_rows.values())),
                   publications_reported=len(publication_rows), version_status=dict(statuses), elements_by_kind=dict(kinds))
    if plan.get("m2_table_coverage"):
        with Path(plan["m2_table_coverage"]).open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        roots = {(r["arxiv_id"], int(r["version"])) for r in rows}
        hierarchy = {(r["arxiv_id"], int(r["version"])) for r in rows if r["has_hierarchy"] == "True"}
        if len(roots) != len(rows) or {a for a, _ in roots} - set(publication_rows):
            raise ValueError("M2 table coverage has duplicate or unexpected version identities")
        output_counts = Counter(a for a, _ in roots)
        hierarchy_counts = Counter(a for a, _ in hierarchy)
        for identity, row in publication_rows.items():
            if row.get("usable_versions") is not None and row["usable_versions"] != output_counts[identity]:
                raise ValueError(f"M2 status/output coverage mismatch: {identity}")
            row["usable_versions"] = output_counts[identity]
            row["hierarchy_versions"] = hierarchy_counts[identity]
        if len(roots) != statuses["ok"] + statuses["partial"]:
            raise ValueError("M2 exported roots differ from ok + partial version counts")
        summary.update(output_root_versions=len(roots), hierarchy_versions=len(hierarchy),
                       root_only_versions=len(roots - hierarchy))
        evidence.append({"file": plan["m2_table_coverage"], "sha256": digest(plan["m2_table_coverage"]),
                         "definition": "Document roots and actual non-root hierarchy coverage read independently from the exported Parquet tables."})
    if plan.get("m2_partial_qa_summary"):
        qa = read(plan["m2_partial_qa_summary"])
        member_qa = next(r for r in qa["members"] if r["member"] == str(plan["member"]))
        if member_qa["partial_publications"] != summary["publication_status"].get("partial", 0):
            raise ValueError("Partial QA does not describe the same publication scope")
        summary["partial_qa"] = dict(member_qa, code_commit=qa["code_commit"],
                                     validator_sha256=qa["validator_sha256"], scope=qa["scope"])
        evidence.append({"file": plan["m2_partial_qa_summary"],
                         "sha256": digest(plan["m2_partial_qa_summary"]), "definition": qa["scope"]})
    return summary, publication_rows, evidence


def export(plan, out):
    member = str(plan["member"])
    m1, papers, versions, evidence1 = load_m1(plan)
    m2, p2, evidence2 = load_m2(plan)
    if plan.get("m2_bibtex_before"):
        folder = out / "evidence"
        folder.mkdir(exist_ok=True)
        relative = f"evidence/{member}_bibtex_before.json"
        if (out / relative).resolve() != Path(plan["m2_bibtex_before"]).resolve():
            shutil.copyfile(plan["m2_bibtex_before"], out / relative)
        apply_bibtex_before(m2, evidence2, out / relative, relative)
    if set(p2) - {p["arxiv_id"] for p in papers}:
        raise ValueError("M2 report contains publications outside the assigned ID list")
    m2["publications_missing"] = m1["assigned"] - len(p2)
    if m2["publications_missing"] < 0:
        raise ValueError("M2 publication count exceeds assigned range")
    for p in papers:
        other = p2.get(p["arxiv_id"], {})
        p["m2_status"] = other.get("status", "missing")
        p["m2_recorded_versions"] = other.get("recorded_versions")
        p["m2_usable_versions"] = other.get("usable_versions")
        p["m2_hierarchy_versions"] = other.get("hierarchy_versions")
        del p["sizes"]
    for filename, rows in [(f"{member}_papers.csv", papers), (f"{member}_versions.csv", versions)]:
        with (out / filename).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)
    qa_dir = out / "qa"
    for key, suffix, target in [("m2_table_coverage", "table_versions.csv", "table_coverage_file"),
                                ("m2_partial_qa_csv", "partial_publications.csv", "partial_qa_file")]:
        if plan.get(key):
            qa_dir.mkdir(exist_ok=True)
            name = f"{member}_{suffix}"
            shutil.copyfile(plan[key], qa_dir / name)
            m2[target] = "qa/" + name
    if bool(plan.get("m1_collection_audit")) != bool(plan.get("m1_missing_audit")):
        raise ValueError("Collection audit requires both its summary and per-ID CSV")
    if plan.get("m1_collection_audit"):
        audit = read(plan["m1_collection_audit"])
        with Path(plan["m1_missing_audit"]).open(encoding="utf-8") as handle:
            missing_rows = list(csv.DictReader(handle))
        missing_ids = {p["arxiv_id"] for p in papers if not p["observed"]}
        if (audit["member"] != member or audit["assigned_ids"] != m1["assigned"]
                or audit["corpus_publications"] != m1["observed"]
                or {r["arxiv_id"] for r in missing_rows} != missing_ids
                or len(missing_rows) != len(missing_ids)):
            raise ValueError("Collection state audit does not match the corpus coverage")
        folder = out / "evidence"
        folder.mkdir(exist_ok=True)
        name = f"{member}_missing_audit.csv"
        target = folder / name
        if target.resolve() != Path(plan["m1_missing_audit"]).resolve():
            shutil.copyfile(plan["m1_missing_audit"], target)
        audit["coverage_file"] = name
        relative = f"evidence/{member}_collection_audit.json"
        (out / relative).write_text(json.dumps(audit, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        m1["collection_audit_file"] = relative
        evidence1.append({"definition": "Separate collection/retry state evidence; does not add corpus or M2 output records.",
                          "audit_sha256": digest(plan["m1_collection_audit"]),
                          "coverage_sha256": digest(plan["m1_missing_audit"])})
    result = dict(schema_version=1, member=member, status="available", expected_publications=m1["assigned"],
                  m1=m1, m2=m2, coverage_file=f"{member}_papers.csv",
                  versions_file=f"{member}_versions.csv", source=plan.get("source", {}),
                  evidence={"m1": evidence1, "m2": evidence2},
                  definitions={"m1_complete": "Metadata ok, expected/observed version sets equal and contiguous, every version download ok and extraction ok/empty. References measured separately.",
                               "m2_ok": "At least one ok version; all other recorded versions ok/no_tex.",
                               "m2_partial": "At least one ok/partial version with output, but some recorded version is partial/failed/skipped. Output can be root-only; usefulness depends on diagnostics and the downstream task.",
                               "m2_usage_success": "Status-based ok + partial, not verified content completeness; no_tex, failed, skipped, missing are excluded from numerator. Assigned publications form the publication denominator; recorded M2 versions form the version denominator.",
                               "m2_hierarchy_versions": "Versions with actual hierarchy edges; distinct from versions with only a document root. Unknown measurements stay null."})
    (out / f"{member}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(member, "M1", m1["complete"], "M2", m2["publication_status"], "versions", m2["version_status"], flush=True)


def patch_bibtex_before(range_json, derivation):
    """Add the derived BibTeX count to an already exported range JSON (its source inputs are not needed)."""
    range_path, derivation = Path(range_json), Path(derivation)
    data = read(range_path)
    relative = f"evidence/{data['member']}_bibtex_before.json"
    if (range_path.parent / relative).resolve() != derivation.resolve():
        raise ValueError(f"the derivation must be stored at {range_path.parent / relative}")
    evidence = [e for e in data["evidence"]["m2"] if e.get("file") != relative]
    apply_bibtex_before(data["m2"], evidence, derivation, relative)
    data["evidence"]["m2"] = evidence
    range_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(data["member"], "bibtex_before", data["m2"]["bibtex_before"], "bibtex_after", data["m2"]["bibtex_after"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", nargs="?"); parser.add_argument("--out", default="book/data/corpus_results")
    parser.add_argument("--patch-bibtex-before", nargs=2, metavar=("RANGE_JSON", "DERIVATION_JSON"),
                        help="only add the derived m2.bibtex_before (derive_bibtex_before_085.py output) to an exported range")
    args = parser.parse_args()
    if args.patch_bibtex_before:
        patch_bibtex_before(*args.patch_bibtex_before)
    else:
        if not args.plan:
            parser.error("a plan file or --patch-bibtex-before is required")
        output = Path(args.out); output.mkdir(parents=True, exist_ok=True)
        for entry in read(args.plan): export(entry, output)
