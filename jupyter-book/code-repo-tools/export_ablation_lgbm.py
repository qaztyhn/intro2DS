"""Publish the LightGBM feature-group ablation for the Book.

Copies ``ablation_lgbm.json`` (written by ``ablation_lgbm.py``) into
``book/data/m3/ablation_lgbm/``, removes local absolute paths, and writes
``provenance.json`` with the SHA-256 of the source file, of the published file and
of the ablation script. The published model-result package is only read.

Before anything is written the reference ("all features") run is compared with the
Book's ``experiments.json``: LightGBM CV, valid and test MRR@5, the test CI95, the
chosen hyper-parameters and the Logistic Regression deltas that the source file
repeats. Any mismatch stops the export.

Example (paths are illustrative)::

    python code-repo-tools/export_ablation_lgbm.py \
        --source <ablation_lgbm.json> --script <ablation_lgbm.py> \
        --experiments book/data/m3/model_results/experiments.json \
        --out book/data/m3/ablation_lgbm
"""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path

ABSOLUTE = re.compile(r"(/home/|/Users/|/mnt/|[A-Za-z]:\\|\\Users\\)")
# Local paths recorded by the run; replaced by a note, never copied.
PATH_FIELDS = ("experiments_json", "model_input", "label_meta")
GROUPS = ("title_base", "title_fuzzy", "title_relative", "author", "year", "id", "other")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strings(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from strings(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from strings(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


def close(a, b, tol=1e-12):
    return a is not None and b is not None and math.isclose(a, b, abs_tol=tol)


def check_against_book(ablation: dict, experiments: dict) -> dict:
    lgbm = experiments["lightgbm_ranker"]
    selection = lgbm["selection"]
    chosen = selection["grid"][selection["chosen_index"]]["params"]
    block = ablation["ablation_lgbm"]
    reference = block["reference"]
    problems = []
    if block["fixed_params"] != chosen:
        problems.append(f"fixed_params {block['fixed_params']} != chosen {chosen}")
    for name, got, want in (
            ("cv", reference["cv_mrr_at_5"], selection["cv_mrr_at_5"]),
            ("valid", reference["valid_mrr_at_5"], lgbm["valid"]["mrr_at_5"]),
            ("test", reference["test_mrr_at_5"], lgbm["test"]["mrr_at_5"]),
            ("test ci95 low", reference["test_ci95"]["low"], lgbm["test"]["ci95"]["low"]),
            ("test ci95 high", reference["test_ci95"]["high"], lgbm["test"]["ci95"]["high"])):
        if not close(got, want):
            problems.append(f"reference {name}: {got} != Book experiments.json {want}")
    if reference["check"]["status"] != "ok":
        problems.append("the source run skipped its own reference check")
    # The Logistic Regression columns repeated in the source must equal the Book's own ablation.
    lr = experiments["logistic_regression"]
    for row in ablation["comparison_with_lr_ablation"]["rows"]:
        run = experiments["ablation"]["runs"][f"drop_{row['group']}"]
        for key, got in (("lr_delta_cv", run["selection"]["cv_mrr_at_5"] - lr["selection"]["cv_mrr_at_5"]),
                         ("lr_delta_test", run["test"]["mrr_at_5"] - lr["test"]["mrr_at_5"])):
            if not close(row[key], got):
                problems.append(f"{row['group']} {key}: source {row[key]} != Book {got}")
    runs = block["runs"]
    if set(runs) != {f"drop_{g}" for g in GROUPS} or any(r.get("status", "ok") != "ok" for r in runs.values()):
        problems.append("unexpected set of ablation runs")
    if problems:
        raise SystemExit("Reference does not match the Book's experiments.json:\n  - " + "\n  - ".join(problems))
    return {"status": "ok", "compared": ["cv_mrr_at_5", "valid_mrr_at_5", "test_mrr_at_5", "test_ci95",
                                         "fixed_params", "logistic regression ablation deltas"],
            "cv_mrr_at_5": reference["cv_mrr_at_5"], "valid_mrr_at_5": reference["valid_mrr_at_5"],
            "test_mrr_at_5": reference["test_mrr_at_5"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", required=True, type=Path, help="ablation_lgbm.json (read only)")
    parser.add_argument("--script", required=True, type=Path, help="ablation_lgbm.py (hashed only)")
    parser.add_argument("--experiments", required=True, type=Path,
                        help="book/data/m3/model_results/experiments.json (read only)")
    parser.add_argument("--out", required=True, type=Path, help="book/data/m3/ablation_lgbm")
    args = parser.parse_args()

    raw = args.source.read_bytes()
    ablation = json.loads(raw.decode("utf-8"))
    experiments = json.loads(args.experiments.read_text(encoding="utf-8"))
    check = check_against_book(ablation, experiments)

    removed = []
    for field in PATH_FIELDS:
        if ablation["source"].get(field) is not None:
            removed.append(f"source.{field}")
            ablation["source"][field] = None
    ablation["source"]["local_paths_removed"] = list(PATH_FIELDS)
    leftovers = [(path, value) for path, value in strings(ablation) if ABSOLUTE.search(value)]
    if leftovers:
        raise SystemExit(f"absolute paths remain: {leftovers[:3]}")

    published = (json.dumps(ablation, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "ablation_lgbm.json").write_bytes(published)
    provenance = {
        "schema_version": 1,
        "source_file": {"name": "ablation_lgbm.json", "sha256": sha256(raw), "bytes": len(raw)},
        "script": {"name": args.script.name, "sha256": sha256(args.script.read_bytes())},
        "files_sha256": {"ablation_lgbm.json": sha256(published)},
        "transformation": ("JSON re-serialized with sorted keys and indent 2; the only content change is that "
                           f"the fields {', '.join(removed)} (local absolute paths) are set to null"),
        "code_commit": ablation["metadata"]["commit"],
        "seed": ablation["metadata"]["seed"],
        "source_experiments_sha256": ablation["source"]["experiments_sha256"],
        "source_experiments_note": ("the SHA-256 above is that of the experiments.json the run read; it need not equal the "
                                    "SHA-256 of the Book's experiments.json. What the export verified is that the reference "
                                    "numbers match the Book's file (see reference_check_against_book)"),
        "reference_check_against_book": check,
    }
    (args.out / "provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
    print(f"published {len(published):,} bytes; reference check ok; removed {removed}")


if __name__ == "__main__":
    main()
