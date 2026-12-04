# Post-training robustness evaluation (masking at inference)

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
