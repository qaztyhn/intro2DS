"""Per-paper source sizes and per-version archive skip counts for the Book.

Usage: python -m m1.src.tools.size_report <run_dir>

No re-download. A paper is measured only if every one of its versions has a
complete audit scan and a manifest with kept_source_bytes; versions are summed
per paper before averaging.
"""
import json
import pathlib
import sys
from collections import Counter, defaultdict

from ..schema import PARTIAL_EXTRACTION, RECOVERED_VERSION_SCOPE, safe_path, skipped_core_assets, valid_arxiv_id
from ..stages.storage import load_recovery_source_versions
from ..utils.common import paper_key
from .source_audit import load_source_audit

RULE_SUFFIXES = {".tex", ".bib"}  # what the M1 statement allows to keep
FIELDS = ("before", "rule", "preserve", "m2_input")
SKIP_REASONS = ("unsafe_entry_skipped", "unsafe_directory_skipped", "oversize_optional_asset",
                "non_text_optional_asset")


def _read(path):
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def version_sizes(audit):
    """Return before/rule/preserve bytes of one version, or None if not measurable."""
    if audit.get("archive_scan_complete") is not True:
        return None
    extraction = audit.get("extraction") or {}
    before = extraction.get("unpacked_total_bytes")
    preserve = extraction.get("kept_source_bytes")
    if type(before) is not int or type(preserve) is not int or not 0 <= preserve <= before:
        return None
    rule = sum(r["bytes"] for r in audit.get("inventory", [])
               if r.get("disposition") == "retained" and r.get("suffix") in RULE_SUFFIXES)
    return {"before": before, "rule": rule, "preserve": preserve}


def _summarize_versions(version_dirs, unknown):
    totals, unmeasured, m1_totals = {}, set(unknown), {}
    partial_versions = 0
    scans = Counter(complete=0, incomplete=0, missing_or_invalid_audit=0,
                    missing_version_directory=0)
    skips = {reason: dict(inventory_rows=0, unique_paths=0, affected_versions=0,
                          successful_affected_versions=0) for reason in SKIP_REASONS}
    for key, vdir in version_dirs:
        if not vdir.is_dir():
            scans["missing_version_directory"] += 1
            unmeasured.add(key)
            continue
        try:
            manifest = _read(safe_path(vdir, "manifest.json")) or {}
            identity = manifest.get("arxiv_id")
            version = int(vdir.name[1:])
            if (not valid_arxiv_id(identity) or paper_key(identity) != key
                    or type(manifest.get("version")) is not int or manifest["version"] != version):
                raise ValueError("manifest identity does not match its version directory")
            audit = load_source_audit(vdir, identity, version)
        except (OSError, ValueError):
            audit = None
            manifest = {}
        status = manifest.get("extract_status")
        if status in ("ok", "empty") and audit and skipped_core_assets(audit["inventory"]):
            status = PARTIAL_EXTRACTION
        complete = status in ("ok", "empty")
        partial_versions += status == PARTIAL_EXTRACTION
        if audit is None:
            scans["missing_or_invalid_audit"] += 1
        elif audit.get("archive_scan_complete") is not True:
            scans["incomplete"] += 1
        else:
            scans["complete"] += 1
            paths = defaultdict(list)
            for row in audit.get("inventory", []):
                if row.get("reason") in skips:
                    paths[row["reason"]].append(row["path"])
            for reason, names in paths.items():
                counts = skips[reason]
                counts["inventory_rows"] += len(names)
                counts["unique_paths"] += len(set(names))
                counts["affected_versions"] += 1
                counts["successful_affected_versions"] += complete
        sizes = version_sizes(audit) if audit and complete else None
        m2_input = manifest.get("kept_source_bytes")
        if sizes is None or type(m2_input) is not int or m2_input < 0:
            unmeasured.add(key)
            continue
        paper = totals.setdefault(key, dict.fromkeys(FIELDS, 0))
        for name, value in {**sizes, "m2_input": m2_input}.items():
            paper[name] += value
        strict_bytes = manifest.get("m1_source_bytes")
        previous = m1_totals.get(key, 0)
        m1_totals[key] = (
            previous + strict_bytes
            if type(strict_bytes) is int and strict_bytes >= 0 and previous is not None else None
        )
    measured = {k: v for k, v in totals.items() if k not in unmeasured}
    n = len(measured)
    mean = {f: (sum(p[f] for p in measured.values()) / n if n else None) for f in FIELDS}
    strict = [m1_totals[k] for k in measured if m1_totals.get(k) is not None]
    return {
        "papers_measured": n,
        "papers_unmeasured": len(unmeasured),
        "papers_without_version_inventory": len(unknown),
        "partial_extraction_versions": partial_versions,
        "mean_bytes_per_paper": mean,
        "m1_corpus_papers_measured": len(strict),
        "mean_m1_corpus_bytes_per_paper": sum(strict) / len(strict) if strict else None,
        "mean_bytes_filtered_by_preserve_policy": (
            mean["before"] - mean["preserve"] if n else None),
        "archive_scan_versions": {
            **scans,
            "excluded": scans["incomplete"] + scans["missing_or_invalid_audit"] + scans["missing_version_directory"],
        },
        "archive_skips": skips,
    }


def summarize(run_dir):
    run = pathlib.Path(run_dir)
    papers_dir = run / "papers"
    run_record = _read(run / "run.json") or {}
    recorded_ids = run_record.get("input_ids")
    if isinstance(recorded_ids, list):
        papers = {paper_key(identity) for identity in recorded_ids if valid_arxiv_id(identity)}
    else:
        papers = {p.name for p in papers_dir.glob("*") if p.is_dir()}

    full, subsets = [], []
    unknown_full, unknown_subsets = set(), set()
    coverage = dict(papers=0, papers_with_known_source_versions=0,
                    source_versions=0, recovered_versions=0, missing_source_versions=0)
    for key in sorted(papers):
        paper = papers_dir / key
        metadata = _read(paper / "metadata.json") or {}
        declaration = metadata.get("versions")
        expected = {v for v in declaration if type(v) is int and v > 0} if isinstance(declaration, list) else set()
        versions_dir = paper / "versions"
        observed = {int(p.name[1:]) for p in versions_dir.glob("v*") if p.is_dir()
                    and p.name[1:].isascii() and p.name[1:].isdigit()
                    and not p.name[1:].startswith("0")}
        version_dirs = [(key, versions_dir / f"v{v}") for v in sorted(expected | observed)]
        if (metadata.get("version_scope") == RECOVERED_VERSION_SCOPE
                or not metadata and (paper / "recovery_attempts").is_dir()):
            subsets.extend(version_dirs)
            if not version_dirs:
                unknown_subsets.add(key)
            recovered = expected & observed
            coverage["papers"] += 1
            coverage["recovered_versions"] += len(recovered)
            original = load_recovery_source_versions(paper, metadata.get("arxiv_id"))
            if original is not None:
                coverage["papers_with_known_source_versions"] += 1
                coverage["source_versions"] += len(original)
                coverage["missing_source_versions"] += len(set(original) - recovered)
        else:
            full.extend(version_dirs)
            if not version_dirs:
                unknown_full.add(key)

    result = {"run_id": run_record.get("run_id") or run.name,
              **_summarize_versions(full, unknown_full)}
    if not coverage["papers_with_known_source_versions"]:
        coverage.update(source_versions=None, missing_source_versions=None)
    subset = _summarize_versions(subsets, unknown_subsets)
    coverage["partial_recovered_versions"] = subset["partial_extraction_versions"]
    result["recovery_subset"] = {
        **subset,
        "coverage": coverage,
    }
    return result


if __name__ == "__main__":
    print(json.dumps(summarize(sys.argv[1]), indent=2))
