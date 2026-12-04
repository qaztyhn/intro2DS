"""Summarize how the merged BibTeX table of range 24120085 is distributed over publications (offline, read only).

Reads ``bibtex.parquet`` of the merged M2 snapshot and writes a small evidence JSON: rows per publication
(median, publications above a threshold, largest publications, share of those publications in all rows) and
the number of rows repeating an (arxiv_id, citation_key) pair. Only the columns ``arxiv_id`` and
``citation_key`` are read. The JSON holds counts, publication IDs and the SHA-256 of the source, no path.

Example::

    python code-repo-tools/export_bibtex_volume_085.py --bibtex <m2_24120085>/bibtex.parquet \
        --out book/data/corpus_results/evidence/24120085_bibtex_volume.json
"""
import argparse
import hashlib
import json
import statistics
from collections import Counter
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.parquet as pq

MEMBER = "24120085"
THRESHOLD = 1000
TOP = 5


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def summarize(bibtex, expected_publications):
    table = pq.read_table(bibtex, columns=["arxiv_id", "citation_key"])
    rows = table.num_rows
    per_publication = Counter(table["arxiv_id"].to_pylist())
    counts = sorted(per_publication.values())
    big = {i: n for i, n in per_publication.items() if n > THRESHOLD}
    pairs = table.group_by(["arxiv_id", "citation_key"]).aggregate([([], "count_all")])
    distinct_pairs = pairs.num_rows
    null_keys = pc.sum(pc.is_null(table["citation_key"]).cast("int64")).as_py()
    top = sorted(per_publication.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP]
    return {
        "rows": rows, "publications_with_rows": len(per_publication),
        "publications_without_rows": expected_publications - len(per_publication),
        "entries_per_publication": {"median": statistics.median(counts), "mean": rows / len(counts),
                                    "min": counts[0], "max": counts[-1]},
        "threshold": THRESHOLD,
        "above_threshold": {"publications": len(big), "rows": sum(big.values()),
                            "share_of_rows": sum(big.values()) / rows,
                            "share_of_publications_with_rows": len(big) / len(per_publication)},
        "top_publications": [{"arxiv_id": i, "entries": n} for i, n in top],
        "duplicate_key_rows": rows - distinct_pairs, "rows_with_null_citation_key": null_keys,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bibtex", type=Path, required=True)
    parser.add_argument("--m1-papers", type=Path, action="append", default=[], help="M1 'papers' folder (repeatable): adds the size of the largest .bib shipped with each top publication")
    parser.add_argument("--expected-publications", type=int, default=5000)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {"schema_version": 1, "member": MEMBER, "source": {"file": "bibtex.parquet (merged M2 snapshot)",
              "sha256": sha256(args.bibtex)},
              "definition": "Rows of the merged bibtex table (after cross-version dedup) counted per arxiv_id; "
                            "duplicate_key_rows = rows - distinct (arxiv_id, citation_key) pairs.",
              **summarize(args.bibtex, args.expected_publications)}
    if args.m1_papers:
        for item in result["top_publications"]:
            sizes = [f.stat().st_size for root in args.m1_papers
                     for f in (root / item["arxiv_id"].replace(".", "-")).glob("versions/v*/source/**/*.bib")]
            item["largest_source_bib_bytes"] = max(sizes) if sizes else None
        result["top_publications_note"] = "largest_source_bib_bytes: largest *.bib file among the extracted source files of any version (M1 source assets); null if none"
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("rows", "entries_per_publication", "above_threshold", "top_publications", "duplicate_key_rows")}, indent=1))


if __name__ == "__main__":
    main()
