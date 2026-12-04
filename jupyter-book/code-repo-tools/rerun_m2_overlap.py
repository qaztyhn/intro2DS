"""Re-run the M2 CLI for a few publications and record per-publication BibTeX counts.

The M2 CLI (m2/src/parsing/cli.py) only reports the BibTeX count before dedup as
a sum over the whole ID list. This wrapper runs the *unchanged* CLI flow
(``cli.run``) against the code checkout given by ``--code-root`` and records,
for every publication, the entries before and after cross-version dedup plus the
version statuses. It adds no logic of its own to the pipeline: it only wraps
``process_publication_detailed`` to read its result.

Used for range 24120085, where five M2 passes overlap on seven publications and
only the pass totals survive (see derive_bibtex_before_085.py).

Example::

    git -C <intro2DS> worktree add /tmp/m2_7b378f4 7b378f4
    python code-repo-tools/rerun_m2_overlap.py --code-root /tmp/m2_7b378f4 \
        --run-dir <m1 run dir of the pass> --ids-file ids_dup7.txt \
        --output-dir /tmp/m2_dup7/selected_r1 --label dup7_pp \
        --record /tmp/m2_dup7/selected_r1/per_pub_dup7.json

Run it with the interpreter and libraries of the original pass (the benchmark
JSON of that pass records python/pyarrow versions and the git SHA).
"""
import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--code-root", type=Path, required=True, help="checkout of the code commit used by the original pass")
    parser.add_argument("--run-dir", type=Path, required=True, help="M1 run directory the original pass read")
    parser.add_argument("--ids-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True, help="must be outside the M1 run directory and the book data")
    parser.add_argument("--label", required=True)
    parser.add_argument("--record", type=Path, required=True, help="per-publication JSON to write")
    args = parser.parse_args()
    root = args.code_root.resolve()
    sys.path.insert(0, str(root))
    import m2.src.parsing.cli as cli
    if not Path(cli.__file__).resolve().is_relative_to(root):
        raise SystemExit(f"M2 CLI was imported from {cli.__file__}, not from --code-root")
    original = cli.process_publication_detailed
    seen = {}

    def recording(directory, identity, **kwargs):
        result = original(directory, identity, **kwargs)
        seen[identity] = {"bibtex_before": result.bib_entries_before, "bibtex_after": len(result.bibtex),
                          "versions": [{"version": row["version"], "status": row["status"]}
                                       for row in result.version_status]}
        return result

    cli.process_publication_detailed = recording
    benchmark, qa = cli.run(args.run_dir, args.ids_file, args.output_dir, args.label)
    if qa["tables"]["bibtex"]["entries_before_dedup"] != sum(r["bibtex_before"] for r in seen.values()):
        raise SystemExit("per-publication counts do not add up to the QA report total")
    args.record.write_text(json.dumps({
        "label": args.label, "git_sha": benchmark["environment"]["git_sha"],
        "git_dirty": benchmark["environment"]["git_dirty"], "ids_sha256": benchmark["id_list"]["sha256"],
        "publications": dict(sorted(seen.items())),
        "qa_bibtex_before_total": qa["tables"]["bibtex"]["entries_before_dedup"],
        "qa_bibtex_after_total": qa["tables"]["bibtex"]["entries_after_dedup"]}, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"counts": benchmark["counts"], "validation": qa["validation"]["passed"]}))


if __name__ == "__main__":
    main()
