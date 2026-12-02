# Labeling, quotas and publication splits

The labeling command validates member quotas and builds the shared group split. Each member supplies their own reviewed labels for at least five publications, with at least 20 matching entry–reference pairs per publication and 100 pairs in total.

The implementation follows the supplied M3 statement and the instructor's Q&A CSV, which was read directly during the requirements audit. M3 Q&A STT 1 and 4.1 confirm the per-member manual quota; STT 4.1–2 confirm that labels represent matching pairs, entries without a matching reference are excluded from Q, and a publication used for manual labeling cannot enter the automatic pool. This clarification resolves the statement's description of all-negative rows for unmatched entries. Unmatched or ambiguous entries therefore have no row in `labels`. Automatic predictions on reviewed manual entries are used only for the rule audit. Final predictions still cover all entries of split publications; an unknown ground truth remains null.

The supplied Q&A contains STT 1–7, not items 8 or 9. See [the source and requirement mapping](REQUIREMENTS.md) for exact source filenames, checksums and the distinction between instructor requirements and team choices. The public statement is the [matching lab](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/).

## Dependencies and integration

The standalone `m3.src.labeling` command builds the labels and shared splits from the catalog and pair features. See the [matching run and export instructions](EXPERIMENTS.md) for the next steps.

Install the M3 dependencies with `python -m pip install -r m3/src/requirements.txt`. All labeling calculations run offline on CPU.

The proposed function signatures lack the registries needed to protect manually registered publications with zero labels. These explicit keyword arguments carry the existing contract tables without changing their schemas.

| Function | Additional inputs |
| --- | --- |
| `load_manual_labels` | Optional paired `assignments`, `manual_publications`, always supplied by the CLI |
| `choose_auto_publications` | Required `manual_publications` |
| `label_automatically` | Required `assignments`, `manual_publications` |
| `split_publications` | Required `manual_publications`, `auto_publications`; `owners` is the assignments Arrow table |

## Input and output

The run input directory contains `assignments.parquet`, `manual_publications.parquet`, `auto_publications.parquet`, `queries.parquet`, `pairs.parquet` and `crawl_status.parquet`. Use the entire assigned range in assignments when computing quotas. Queries and crawl status come from the catalog. Pairing produces the candidate features. Shared contract validation checks schemas, duplicate keys, ownership and disjoint registries. Join IDs are normalized, including version suffixes and legacy arXiv IDs.

`pairs` must be the unmasked pairing output with baseline features (`title_similarity`, `first_author_match`, `year_diff`, `arxiv_id_match`) and all `auto_rule_v7` diagnostics, including `auto_ref_year_from_id` and `auto_id_full_author_conflict`. A present pairing manifest must declare the current rule version; an older or missing version is rejected even with `--allow-unverified-snapshot`. Rerun pairing before labeling. Labeling checks the full candidate Cartesian product for selected publications against the independent catalog candidate counts and query keys. Removing a rival candidate or a whole query cannot turn an ambiguous or incomplete input into an accepted match. The HF publishing format omits `crawl_status`. Supply the authoritative catalog or M1 manifests for production labeling.

Create a packet for the IDs registered to manual labeling.

```bash
python -m m3.src.labeling packet \
  --bibtex /data/hf/data/bibtex \
  --references /data/hf/data/references \
  --ids-file /data/id/24120046/manual_ids.txt \
  --output-dir /data/m3/manual-packet
```

`entries.csv` contains entry metadata and blank `groundtruth_arxiv_id` and `member_id` fields. `candidates.csv` contains reference metadata grouped by citing publication. Each person reviews their own packet and fills both label fields for confirmed matches. Keep both blank for unreviewed or unmatched entries. Candidate IDs must belong to that entry's publication. Identical repeated labels are deduplicated, contradictory labels fail with the entry key. Invalid or partially filled labels fail explicitly.

```bash
python -m m3.src.labeling run \
  --bibtex /data/hf/data/bibtex \
  --input-dir /data/m3/catalog-and-pairs \
  --pairing-manifest /data/m3/catalog-and-pairs/manifest.json \
  --manual-csv /data/reviewed/member1.csv /data/reviewed/member2.csv \
  --output-dir /data/m3/label-run-001 --seed 2026
```

Packets include a 12-digit SHA-1 prefix of the normalized entry title. Supply the pairing run’s BibTeX snapshot for fingerprint verification. With a pairing manifest, labeling also checks the supplied file or shard checksums against `bibtex_sha256`. A single Parquet file may be renamed when copied. A sharded snapshot must preserve its relative shard names and contents. Reviewed rows require a fingerprint when `--bibtex` is supplied. New fingerprints use frozen NFKD/casefold/alphanumeric SHA-1 v2, independent of feature normalization; the immediately preceding v1 algorithm is accepted for migration. Older packets that fail both checks require human verification and regeneration, not removing the column. Unreviewed rows (both label fields blank) are skipped before fingerprint checks; reviewed rows with empty titles have a weak fingerprint and still require manual identity verification. Optional columns record difficulty (easy/hard), reason, evidence_url and assisted_by.

The command writes `auto_entry_audit.csv` (one diagnostic row per query in the auto registry: `matched`, `abstained`, or `no_candidates`), `label_meta.csv`, `labels.parquet`, `manual_publications.parquet`, `auto_publications.parquet`, `auto_rule_report.json`, `coverage_by_paper.csv`, `quota_report.json` and `manifest.json`. The output registries preserve the selected publications independently of whether they have positive labels. Complete runs also write `splits.parquet`. Incomplete quotas produce a diagnostic run with exit status 2 and a specific quota report. Invalid labels or input schemas fail before publication of a run. A new output directory is required. Inputs are hashed before and after processing. Output files have hashes, seed and commit provenance in the manifest.

`prepare_model_input` copies both registry artifacts and the available `label_meta.csv` from this labeling run and verifies their output checksums. Modeling requires the registries for coverage, per-paper pool classification, manual/auto MRR and CV; labels determine which entries enter Q. A manually registered publication without positive labels remains manual with zero evaluated entries. A publication cannot belong to both pools, and an unknown publication is not implicitly automatic. Model runs automatically load the copied difficulty metadata; missing difficulty stays `unspecified`. Old labeling/model artifacts lacking registry provenance require regeneration from the verified registry inputs.

## Automatic rule and quota

`auto_rule_v7` accepts a unique explicit arXiv-ID hit only when the candidate has an exact normalized title, title similarity at least the configured threshold (default 0.95), or similarity at least 0.80 together with two compatible personal authors. An ID candidate is rejected when both sides supply full personal author names but none are compatible, even if the title matches. With the default threshold and features generated by pairing, `auto_id_metadata_conflict` adds no further rejection: the shared title normalizer makes its below-0.50 similarity condition incompatible with the title-support gate. The column remains in the schema and is checked by the rule (for example, a custom threshold below 0.50 need not make it redundant). Multiple explicit IDs or multiple candidates matching an explicit ID cause abstention. If the ID points outside the candidate pool or its candidate lacks supporting title or author evidence, the rule treats that ID as untrusted and tries only candidates with an exact normalized title, compatible author and year evidence; a rejected ID candidate is excluded from this fallback. Near-title fallback is reserved for entries without an explicit arXiv ID. The accepted ID route has no year gate. Otherwise, normalized-title exact candidates are considered first; if any exist, weaker titles are never used. With known entry year, personal or organization matches allow a two-year gap. If the reference date is missing or unparseable and the ID encodes a valid submission year, the rule uses that arXiv submission year and records `auto_ref_year_from_id`; this is a proxy, not the journal publication year. A valid supplied date remains authoritative even when it differs from the arXiv year: M1 Q&A STT 19 permits S2 publication dates in `ref_submission_date`. Rule v7 changes this fallback, so old pairing manifests and downstream labels/models require regeneration. With missing entry year, an exact title requires two compatible personal authors and a unique candidate; organization and surname-only `et al.` evidence abstain. For entries without an explicit arXiv ID, near titles require similarity at least the configured threshold (default 0.95), known years with a gap of at most two years, a unique candidate, and either two compatible personal authors or a compatible full/initial first author. Pairing counts the maximum number of compatible one-to-one personal author matches. A shared initialled name cannot cancel a conflict between the full personal names on both sides. Regenerate pairs and then automatic labels created before these author checks were corrected. Full given-name conflicts never match solely on surname. Compound given names may match across joined and hyphenated spellings when all full name parts agree (for example, `Honghui` and `Hong-Hui`); initials alone do not trigger this normalization. For the rule only, an exact `Surname; Initials (year)` citation fragment is reconstructed as one person, and a collaboration prefix before an initialled personal name is ignored when comparing that person. The M2 author data and model features are not rewritten. Regenerate pairs with the v7 rule diagnostics before production labeling; the runner rejects older pairs missing these columns. These `auto_*` columns are excluded from model features. Greek TeX commands and Unicode letters are normalized for the auto rule.

The ranker also strips markup while retaining its text, maps Greek letters and TeX commands to the same spelling, and treats publisher placeholders as missing. A title containing MathML can therefore match when its normalized text and the other rule conditions agree. Rerun `m3.src.pairing` to replace stale `pairs.parquet`, then rerun `m3.src.labeling run` to regenerate automatic labels. Existing manual labels can be reused after fingerprint verification.

`choose_auto_publications` excludes the complete manual registry, intersects query availability, usable crawl and candidate availability, and samples sorted IDs using the supplied seed. The quota uses `ceil(0.10 * (assigned - manual))`, giving 500 for 5000 assigned and five manual publications. Insufficient eligible papers raise an error with the shortfall. The full run also checks a minimum of two automatic papers per member to supply valid and test. Preselected IDs can be supplied via `auto_publications`, with eligibility and quota checked by the runner.

Rule precision is correct predictions divided by predictions on reviewed gold entries. Coverage is predictions on reviewed gold entries divided by all reviewed gold entries. Missing denominators are reported as null. Predictions on unreviewed entries are excluded from precision, and the report retains their count. `audit_auto_rule` is the explicit diagnostic entry point for manual publications. Its predictions do not enter the training-label registry.

## Splits

The split is performed jointly at publication level. For each member and each pool, one publication goes to test and one to valid, using seed 2026 by default. Auto valid/test papers must each reach `--min-auto-eval-labels` (positive integer, default 10), recorded as `min_auto_eval_labels` in the manifest. This is a group quality safeguard, not a ten-match requirement from the statement or supplied Q&A. If fewer than two papers meet the evaluation floor, match_rate selection raises ValueError before publishing a run. For random selection or a supplied registry, a shortfall detected at split time produces a diagnostic manifest with complete=false and no splits.parquet. Auto papers with fewer matches than the configured floor may remain in train. The experiment and metrics reports include total publications, publications with/without confirmed labels, unlabeled publication IDs and evaluated entry counts by pool. If the auto pool has no confirmed matches, its MRR is null, not zero. The diagnostic CSV does not change the label schema, training targets or Q. Remaining publications go to train. The complete manual registry remains separate from the auto registry, including manually selected papers with zero labels. Labels, pool and owner are validated before splitting. Quota validation is performed by the run command before final split publication.

## Automatic publication selection

With `--auto-strategy match_rate`, the runner builds the auto registry separately for each
member from eligible assigned papers. It ranks papers meeting the configured evaluation floor first, then by the 95% Wilson lower bound of the match fraction, match count descending and arXiv ID ascending. It fails early if fewer than two papers reach the evaluation floor. Smaller papers can fill remaining train quota. A checksum-verified pairing report with the current rule version allows selection before loading only selected papers' pairs; legacy reports fall back to in-memory selection. It takes
the 10% quota with a minimum of two papers per member for the split. Explicit
`--auto-strategy random` samples eligible papers using the seed. Omitting the flag
uses the supplied registry as before. The manifest records the strategy and selected IDs.
Match-rate selection favors papers on which the rule can produce labels.

**Publication output:** Labeling and modeling require a destination that does not exist (an empty existing directory is rejected). Staging is renamed directly to the new path on success. Do not run two writers against the same output path.

Supply the original unmasked pairing manifest in the input directory or via `--pairing-manifest`; the runner rejects nonzero mask fractions and mismatched pair checksums. Labeling checks the local queries and crawl status against the catalog checksums in that manifest. It records input table digests by logical name so model preparation also works with copied files and symlinks. The pairing checksum and BibTeX snapshot verification are recorded separately. A present manifest must confirm `snapshot_verified_against_tv2=true`. For a provisional or legacy manifest, `--allow-unverified-snapshot` permits false or unknown verification and records the override. A checksum mismatch still fails. A missing manifest is rejected by default; only explicit `--allow-no-manifest` permits unverified provenance, recorded in the output manifest. The `auto_id_match` boolean column is mandatory even with this override. A present invalid manifest is never bypassed. Auto rule diagnostics use the original ID signal and remain excluded from model features. Auto valid/test strictly requires the configured minimum of confirmed labels per paper; there is no fallback. Report match-rate selection bias: rule-selected auto papers are easier and the same rule creates their pseudo-ground-truth; auto MRR is not independent accuracy or a guaranteed mathematical upper bound.

For new official runs, pairing verifies `bibtex`, `elements` and `hierarchy` against the TV2 handoff checksums supplied with `--m2-dir` and `--expected-m2-checksums`. Labeling carries those table hashes and the handoff checksum-file digest in `matching_snapshot`. Final export verifies the same snapshot. Legacy pairing that verified only BibTeX is provisional; an override permits diagnostic labeling but never upgrades missing M2 provenance to verified. See the [run order](../../README.md#thứ-tự-chạy) before regenerating downstream artifacts after metadata changes.
