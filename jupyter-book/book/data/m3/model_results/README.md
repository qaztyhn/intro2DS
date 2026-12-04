# Model result inputs

`metrics.json`, `experiments.json`, `manifest.json` and `timing.json` preserve the bytes of the shared `model_r2_20261203.zip` reports. The source archive ID and SHA-256 are recorded in `provenance.json`. These are one group model run; they are separate from the rule replay in `data/label_audit/` and from final dataset export/checker results.

`split_summary.csv` distinguishes registered publications, publications with GT, all predicted entries and entries with GT. `test_entries.csv` contains only the 399 positively labeled test queries, with the recorded GT/top-5 and independently computed rank/RR. It is a compact evaluation extract, not the full predictions table. ArXiv IDs must be read as strings.

`label_snapshot_comparison.csv` compares the manual GT counts of the model with the rule evaluation on the same frozen manual-label scope: 1,262 matches overall, including 333 for range 24120046. The counts agree for every range, and `label_snapshot_differences.csv` contains only its header. These are derived comparison summaries; the source model outputs and their recorded GT are unchanged. Blank-GT rule assignments outside the scoring scope remain explicit in `data/label_audit/case_details.csv` and are not automatically considered verified false positives.

The offline exporter verifies source output hashes, prediction keys/top-5, MRR, paper-bootstrap CI, and train membership of CV folds. Original pairs, labels, registries and masked-pair bytes are not in this package; recorded input hashes alone do not independently verify or reproduce training. Feature-analysis artifacts and the final six-table dataset checker are separate evidence.

Re-export acquired source files with `code-repo-tools/export_model_results.py`; validate published files with `code-repo-tools/validate_model_results.py`. Export uses pyarrow/numpy locally. Book code reads only these JSON/CSV files and needs no model fitting, source Parquet or networking. Git attributes preserve LF bytes so the published checksums are stable across Windows/Linux checkouts. The README itself is explanatory and is not a source training artifact.
