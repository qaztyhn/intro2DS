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

from ..schema import valid_arxiv_id
from ..utils.common import paper_key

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
    if type(before) is not int or type(preserve) is not int:
        return None
    rule = sum(r["bytes"] for r in audit.get("inventory", [])
               if r.get("disposition") == "retained" and r.get("suffix") in RULE_SUFFIXES)
    return {"before": before, "rule": rule, "preserve": preserve}


def summarize(run_dir):
    run = pathlib.Path(run_dir)
    papers_dir = run / "papers"
    totals, unmeasured, m1_totals = {}, set(), {}
    unknown_versions = 0
    scans = Counter(complete=0, incomplete=0, missing_or_invalid_audit=0,
                    missing_version_directory=0)
    skips = {reason: dict(inventory_rows=0, unique_paths=0, affected_versions=0,
                          successful_affected_versions=0) for reason in SKIP_REASONS}
    run_record = _read(run / "run.json") or {}
    recorded_ids = run_record.get("input_ids")
    if isinstance(recorded_ids, list):
        papers = {paper_key(identity) for identity in recorded_ids if valid_arxiv_id(identity)}
    else:
        papers = {p.name for p in papers_dir.glob("*") if p.is_dir()}
    version_dirs = []
    for key in sorted(papers):
        paper = papers_dir / key
        metadata = _read(paper / "metadata.json") or {}
        expected = metadata.get("versions")
        expected = {f"v{v}" for v in expected if type(v) is int and v > 0} if isinstance(expected, list) else set()
        versions = paper / "versions"
        observed = {p.name for p in versions.glob("v*") if p.is_dir()
                    and p.name[1:].isascii() and p.name[1:].isdigit()
                    and not p.name[1:].startswith("0")}
        if not (expected or observed):
            unknown_versions += 1
            unmeasured.add(key)
        version_dirs.extend((key, versions / name) for name in sorted(expected | observed))
    for key, vdir in version_dirs:
        if not vdir.is_dir():
            scans["missing_version_directory"] += 1
            unmeasured.add(key)
            continue
        audit = _read(vdir / "source_assets_audit.json")
        manifest = _read(vdir / "manifest.json") or {}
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
                counts["successful_affected_versions"] += manifest.get("extract_status") in {"ok", "empty"}
        sizes = version_sizes(audit) if audit else None
        m2_input = manifest.get("kept_source_bytes")
        if sizes is None or type(m2_input) is not int:
            unmeasured.add(key)
            continue
        paper = totals.setdefault(key, dict.fromkeys(FIELDS, 0))
        for name, value in {**sizes, "m2_input": m2_input}.items():
            paper[name] += value
        strict_bytes = manifest.get("m1_source_bytes")
        previous = m1_totals.get(key, 0)
        m1_totals[key] = previous + strict_bytes if type(strict_bytes) is int and previous is not None else None
    measured = {k: v for k, v in totals.items() if k not in unmeasured}
    n = len(measured)
    mean = {f: (sum(p[f] for p in measured.values()) / n if n else None) for f in FIELDS}
    strict = [m1_totals[k] for k in measured if m1_totals.get(k) is not None]
    return {
        "run_id": run_record.get("run_id") or run.name,
        "papers_measured": n,
        "papers_unmeasured": len(unmeasured),
        "papers_without_version_inventory": unknown_versions,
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


if __name__ == "__main__":
    print(json.dumps(summarize(sys.argv[1]), indent=2))
