"""Compare BibTeX entry keys and normalized title fingerprints."""
import argparse
import json

import pyarrow.dataset as ds

from ..labels import fingerprint_index


def compare(old, new):
    def read(path):
        table = ds.dataset(path, format="parquet").to_table(columns=["arxiv_id", "citation_key", "title"])
        return fingerprint_index(table)

    before, after = read(old), read(new)
    changes = {}
    for group, keys in (("added", after.keys() - before.keys()), ("removed", before.keys() - after.keys()),
                        ("changed", [k for k in before.keys() & after.keys() if before[k] != after[k]])):
        for paper, key in sorted(keys):
            changes.setdefault(paper, {}).setdefault(group, []).append(key)
    return {"old_papers": len({p for p, _ in before}), "new_papers": len({p for p, _ in after}), "changes": changes}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    args = parser.parse_args(argv)
    report = compare(args.old, args.new)
    print(json.dumps(report, sort_keys=True))
    return int(bool(report["changes"]))


if __name__ == "__main__":
    raise SystemExit(main())
