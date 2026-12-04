"""Publish the post-training robustness (masking) evaluation for the Book.

Copies ``robustness_eval.json`` (written by ``robustness_eval.py``) into
``book/data/m3/robustness_eval/``, removes local absolute paths, and writes
``provenance.json`` with the SHA-256 of the source file, of the published file and of
the two scripts (``robustness_eval.py`` and its test ``test_robustness_eval.py``), plus
a short ``README.md``. The published model-result package is only read; nothing is
trained and nothing touches the network.

Before anything is written the run is checked and the export stops on the first
failed condition:

* unmasked (level 0) test MRR@5 of the title baseline, Logistic Regression and
  LightGBM equals the Book's ``experiments.json`` (and, rounded to four decimals,
  0.9938 / 0.9958 / 0.9954); level-0 valid MRR@5 and the test CI95 as well;
* the number of masked test entries is 0 / 109 / 200 / 399 out of 399 at levels
  0 / 0.25 / 0.5 / 1 in every branch, and the title baseline gives the same MRR in
  every branch that masks the title (same entries masked);
* model parameters: LR ``C=1``; LightGBM ``n_estimators=100``, ``num_leaves=8``,
  ``min_child_samples=5``; seed 2026 (equal to the parameters chosen in
  ``experiments.json``);
* the six branches mask 14 / 5 / 1 / 15 / 19 / 20 columns, and the model features
  left by the three-group branch are ``year_diff``, ``year_missing``,
  ``candidate_count``; every ``delta_vs_unmasked`` equals the MRR minus the level-0 MRR.

Example (paths are illustrative)::

    python code-repo-tools/export_robustness_eval.py \
        --source <robustness_eval.json> --script <robustness_eval.py> \
        --test-script <test_robustness_eval.py> \
        --experiments book/data/m3/model_results/experiments.json \
        --out book/data/m3/robustness_eval

The output is byte-identical when the script is run twice on the same inputs.
"""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path

ABSOLUTE = re.compile(r"(/home/|/Users/|/mnt/|[A-Za-z]:\\|\\Users\\)")
# Local paths recorded by the run; replaced by null, never copied.
PATH_FIELDS = ("experiments_json", "model_input")
BRANCHES = ("title", "author", "id", "title+id", "title+author", "title+author+id")
MODELS = ("title_baseline", "logistic_regression", "lightgbm_ranker")
LEVELS = ("0.0", "0.25", "0.5", "1.0")
EXPECTED_MASKED = {"0.0": 0, "0.25": 109, "0.5": 200, "1.0": 399}
EXPECTED_COLUMNS = {"title": 14, "author": 5, "id": 1, "title+id": 15, "title+author": 19, "title+author+id": 20}
EXPECTED_UNMASKED_4DP = {"title_baseline": 0.9938, "logistic_regression": 0.9958, "lightgbm_ranker": 0.9954}
EXPECTED_LEFT = {"year_diff", "year_missing", "candidate_count"}
EXPECTED_PARAMS = {"logistic_regression": {"C": 1},
                   "lightgbm_ranker": {"n_estimators": 100, "num_leaves": 8, "min_child_samples": 5}}
POOLS = ("all", "manual", "auto")

README = """# Post-training robustness evaluation (masking at inference)

`robustness_eval.json` holds the MRR@5 of three models when part of the input of the
validation/test entries is hidden **after** training:

* The Logistic Regression and the LightGBM ranker are fitted **once** on the full
  feature set (the configuration chosen in `book/data/m3/model_results/experiments.json`);
  nothing is retrained and no hyper-parameter is selected again. The title baseline
  ranks candidates by `title_similarity`.
* Only the entries of the valid and test partitions are masked. Masked entries are chosen
  with `masking.is_masked(arxiv_id, citation_key, MaskConfig(fraction, seed=2026))`. That
  function hashes `(arxiv_id, citation_key, seed)` and compares it with a threshold derived
  from `fraction`; it does not depend on the branch, so every branch masks the same entries
  at the same level, and the set at a lower level is contained in the set at a higher one
  (the file stores counts, not the entry lists). Levels: 0, 0.25, 0.5, 1.
* Six branches: `title`, `author`, `id`, `title+id`, `title+author`, `title+author+id`.
  Combined branches mask all their groups on the same entries. Masking sets the feature
  columns of the pairs table to null (and the `*_missing` flags to true), which the test
  `test_robustness_eval.py` shows equal to removing the field from the BibTeX entry and
  recomputing the features. The `id` branch lists `arxiv_id_match`, `doi_match` and
  `url_match`; only `arxiv_id_match` exists in the pairs table.
* GT, splits, queries, candidates and labels are unchanged; masked entries stay in the MRR
  denominator. `delta_vs_unmasked` is the MRR at the level minus the MRR at level 0, for the
  same model, partition and pool. `ci95` is the bootstrap over publications written by the run.
* Results are stored for partitions `valid` and `test` and for pools `all`, `manual`, `auto`.

Because the models are not retrained, this measures robustness to missing fields at
inference. It does not measure what a model would learn if it were trained on masked data
(the retrained ID masking is in `experiments.json`).

`provenance.json` lists the SHA-256 of the source file, of the published file and of the
two scripts. The published file differs from the source only in that
`source.experiments_json` and `source.model_input` (local absolute paths) are set to null.
The export script checked the run against the Book's `experiments.json` before writing: level-0
valid and test MRR@5 and the test CI95 of the title baseline, Logistic Regression and LightGBM, and
the chosen configuration of both models (LR `C=1`; LightGBM `n_estimators=100`, `num_leaves=8`,
`min_child_samples=5`) all match. The SHA-256 of the `experiments.json` the run read is kept in
`provenance.json` (`source_experiments_sha256`) and need not equal that of the Book's file.
Files are kept with LF line endings (`.gitattributes`) so the checksums are stable.
"""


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


def check(run: dict, experiments: dict) -> dict:
    problems = []
    results = run["results"]
    if set(results) != set(BRANCHES):
        problems.append(f"branches {sorted(results)} != {sorted(BRANCHES)}")
    for branch in BRANCHES:
        if set(results.get(branch, {})) != set(LEVELS):
            problems.append(f"{branch}: levels {sorted(results.get(branch, {}))} != {list(LEVELS)}")
    if problems:
        raise SystemExit("Unexpected layout:\n  - " + "\n  - ".join(problems))

    # 1. unmasked level against the Book's experiments.json
    for model in MODELS:
        book = experiments[model]
        for part in ("valid", "test"):
            want = book[part]["mrr_at_5"]
            for branch in BRANCHES:
                got = results[branch]["0.0"]["models"][model][part]["all"]["mrr_at_5"]
                if not close(got, want):
                    problems.append(f"{branch} level 0 {model} {part}: {got} != experiments.json {want}")
        ci = results["id"]["0.0"]["models"][model]["test"]["all"]["ci95"]
        for edge in ("low", "high"):
            if not close(ci[edge], book["test"]["ci95"][edge]):
                problems.append(f"level 0 test ci95 {edge} {model}: {ci[edge]} != experiments.json {book['test']['ci95'][edge]}")
        got = results["id"]["0.0"]["models"][model]["test"]["all"]["mrr_at_5"]
        if round(got, 4) != EXPECTED_UNMASKED_4DP[model]:
            problems.append(f"level 0 test {model}: {got:.4f} != expected {EXPECTED_UNMASKED_4DP[model]}")

    # 2. masked entries
    for branch in BRANCHES:
        for level, want in EXPECTED_MASKED.items():
            item = results[branch][level]
            if item["test_entries_in_Q"] != 399 or item["test_entries_masked"] != want:
                problems.append(f"{branch} level {level}: masked {item['test_entries_masked']}/"
                                f"{item['test_entries_in_Q']}, expected {want}/399")
    for level in LEVELS:  # branches that mask the title mask the same entries -> same title baseline
        values = {branch: results[branch][level]["models"]["title_baseline"]["test"]["all"]["mrr_at_5"]
                  for branch in BRANCHES if "title" in branch.split("+")}
        if max(values.values()) - min(values.values()) > 1e-12:
            problems.append(f"level {level}: title baseline differs between title branches: {values}")
        others = {branch: results[branch][level]["models"]["title_baseline"]["test"]["all"]["mrr_at_5"]
                  for branch in BRANCHES if "title" not in branch.split("+")}
        if any(not close(v, results["title"]["0.0"]["models"]["title_baseline"]["test"]["all"]["mrr_at_5"])
               for v in others.values()):
            problems.append(f"level {level}: the title baseline changed in a branch that does not mask the title")

    # 3. model parameters and seed
    for model, params in EXPECTED_PARAMS.items():
        if run["models"][model]["params"] != params:
            problems.append(f"{model} params {run['models'][model]['params']} != {params}")
        record = experiments[model]["selection"]
        chosen = record["grid"][record["chosen_index"]]["params"]
        if chosen != params:
            problems.append(f"{model}: experiments.json chose {chosen}, not {params}")
    if run["metadata"]["seed"] != 2026 or run["metadata"]["mask_seed"] != 2026:
        problems.append(f"seeds {run['metadata']['seed']}/{run['metadata']['mask_seed']} != 2026")

    # 4. masked columns, remaining features, delta definition
    design = run["design"]["branches"]
    for branch, count in EXPECTED_COLUMNS.items():
        if len(design[branch]["columns_present_and_masked"]) != count:
            problems.append(f"{branch}: {len(design[branch]['columns_present_and_masked'])} masked columns, expected {count}")
    features = run["models"]["logistic_regression"]["features"]
    if features != run["models"]["lightgbm_ranker"]["features"]:
        problems.append("LR and LightGBM use different features")
    left = set(features) - set(design["title+author+id"]["columns_present_and_masked"])
    if left != EXPECTED_LEFT:
        problems.append(f"features left by title+author+id: {sorted(left)} != {sorted(EXPECTED_LEFT)}")
    for branch in BRANCHES:
        for level in LEVELS:
            for model in MODELS:
                for part in ("valid", "test"):
                    for pool in POOLS:
                        cell = results[branch][level]["models"][model][part][pool]
                        base = results[branch]["0.0"]["models"][model][part][pool]["mrr_at_5"]
                        if cell["mrr_at_5"] is None or cell["delta_vs_unmasked"] is None or \
                                not close(cell["delta_vs_unmasked"], cell["mrr_at_5"] - base):
                            problems.append(f"{branch} {level} {model} {part} {pool}: delta differs from MRR - level 0")
                        if cell["ci95"] is None:
                            problems.append(f"{branch} {level} {model} {part} {pool}: no ci95")
    if problems:
        raise SystemExit("Run does not match the expected conditions:\n  - " + "\n  - ".join(problems[:20]))
    return {
        "status": "ok",
        "level0_equals_book_experiments_json": ["title_baseline", "logistic_regression", "lightgbm_ranker"],
        "compared_with_book_experiments_json": ["valid_mrr_at_5", "test_mrr_at_5", "test_ci95", "chosen configuration"],
        "masked_entries_per_level": EXPECTED_MASKED,
        "masked_columns_per_branch": EXPECTED_COLUMNS,
        "same_masked_entries_argument": ("masking.is_masked hashes (arxiv_id, citation_key, seed) and compares it with a "
                                        "threshold derived from fraction; it does not depend on the branch, so every branch "
                                        "masks the same entries and the set at a lower level is contained in the set at a "
                                        "higher level. The file stores counts, not entry lists; counts and the title-baseline "
                                        "MRR are equal across branches, as this argument implies."),
        "parameters": EXPECTED_PARAMS,
        "seed": 2026,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", required=True, type=Path, help="robustness_eval.json (read only)")
    parser.add_argument("--script", required=True, type=Path, help="robustness_eval.py (hashed only)")
    parser.add_argument("--test-script", required=True, type=Path, help="test_robustness_eval.py (hashed only)")
    parser.add_argument("--experiments", required=True, type=Path,
                        help="book/data/m3/model_results/experiments.json (read only)")
    parser.add_argument("--out", required=True, type=Path, help="book/data/m3/robustness_eval")
    args = parser.parse_args()

    raw = args.source.read_bytes()
    run = json.loads(raw.decode("utf-8"))
    experiments = json.loads(args.experiments.read_text(encoding="utf-8"))
    checks = check(run, experiments)

    removed = []
    for field in PATH_FIELDS:
        if run["source"].get(field) is not None:
            removed.append(f"source.{field}")
            run["source"][field] = None
    run["source"]["local_paths_removed"] = list(PATH_FIELDS)
    leftovers = [(path, value) for path, value in strings(run) if ABSOLUTE.search(value)]
    if leftovers:
        raise SystemExit(f"absolute paths remain: {leftovers[:3]}")

    published = (json.dumps(run, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "robustness_eval.json").write_bytes(published)
    (args.out / "README.md").write_bytes(README.encode("utf-8"))
    provenance = {
        "schema_version": 1,
        "source_file": {"name": "robustness_eval.json", "sha256": sha256(raw), "bytes": len(raw)},
        "scripts": {args.script.name: sha256(args.script.read_bytes()),
                    args.test_script.name: sha256(args.test_script.read_bytes())},
        "files_sha256": {"robustness_eval.json": sha256(published)},
        "transformation": ("JSON re-serialized with sorted keys and indent 2; the only content changes are that "
                           f"the fields {', '.join(removed)} (local absolute paths) are set to null and "
                           "source.local_paths_removed is added"),
        "code_commit": run["metadata"]["commit"],
        "seed": run["metadata"]["seed"],
        "mask_seed": run["metadata"]["mask_seed"],
        "source_experiments_sha256": run["source"]["experiments_sha256"],
        "source_experiments_note": ("the SHA-256 above is that of the experiments.json the run read; it need not equal the "
                                    "SHA-256 of the Book's experiments.json. What the export verified is that the reference numbers "
                                    "match the Book's file: level-0 valid and test MRR@5, test CI95 and the chosen configuration of "
                                    "each model (see checks_before_export)"),
        "checks_before_export": checks,
    }
    (args.out / "provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
    print(f"published {len(published):,} bytes; checks ok; removed {removed}")


if __name__ == "__main__":
    main()
