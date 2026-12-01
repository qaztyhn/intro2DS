# TV2 labeling, quotas and publication splits

TV2 maintains labeling tools, validates member quotas and builds the shared group split. Each member supplies their own reviewed labels for at least five publications, with at least 20 matching entry–reference pairs per publication and 100 pairs in total.

The implementation follows the supplied M3 contract v6 and the instructor's QA reply supplied on 28 November 2026. The instructor clarified that labels represent matching pairs, entries without a matching reference are excluded from evaluation, and a publication used for manual labeling cannot enter the automatic pool. This is the team's recorded interpretation of the Q&A, not a verified verbatim quotation. The original reply is not stored in this repository; the published lab statement explicitly describes all-negative rows and every entry of an automatic publication. Until the original reply is attached and checked, compliance with that conflicting requirement remains open. We retain the existing positive-only contract to avoid treating heuristic abstentions as verified negatives. Unmatched or ambiguous entries therefore have no row in `labels`. Automatic predictions on reviewed manual entries are used only for the rule audit.

Sources are the supplied `Intro2DS_Project (1).md`, `Intro2DS_Project (2).md`, the instructor QA reply, and the [matching lab](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/).

## Dependencies and integration

The standalone `m3.src.labeling` command builds the labels and shared splits from the catalog and pair features. See the [matching run and export instructions](EXPERIMENTS.md) for the next steps.

Install the M3 dependencies with `python -m pip install -r m3/src/requirements.txt`. All labeling calculations run offline on CPU. Fetching an existing dataset for the pilot is a preparation step.

The proposed function signatures lack the registries needed to protect manually registered publications with zero labels. These explicit keyword arguments carry the existing contract tables without changing their schemas.

| Function | Additional inputs |
| --- | --- |
| `load_manual_labels` | Optional paired `assignments`, `manual_publications`, always supplied by the CLI |
| `choose_auto_publications` | Required `manual_publications` |
| `label_automatically` | Required `assignments`, `manual_publications` |
| `split_publications` | Required `manual_publications`, `auto_publications`; `owners` is the assignments Arrow table |

## Input and output

The run input directory contains `assignments.parquet`, `manual_publications.parquet`, `auto_publications.parquet`, `queries.parquet`, `pairs.parquet` and `crawl_status.parquet`. Use the entire assigned range in assignments when computing quotas. Queries, pairs and crawl status come from TV1. Shared contract validation checks schemas, duplicate keys, ownership and disjoint registries. Join IDs are normalized, including version suffixes and legacy arXiv IDs.

`pairs` must be the unmasked TV1 output with baseline features (`title_similarity`, `first_author_match`, `year_diff`, `arxiv_id_match`) and all `auto_rule_v5` diagnostics, including `auto_ref_year_from_id` and `auto_id_full_author_conflict`. The labeling runner rejects older pairs without these diagnostics; rerun TV1 pairing before labeling. Validate the full candidate Cartesian product with TV1's `validate_pairs` before handoff. The HF publishing format omits `crawl_status`. Supply the authoritative TV1 catalog or M1 manifests for production labeling.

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
  --output-dir /data/m3/tv2-run-001 --seed 2026
```

Packets include a 12-digit SHA-1 prefix of the normalized entry title. Supply the current BibTeX for fingerprint verification. Reviewed rows require a fingerprint when `--bibtex` is supplied. New fingerprints use frozen NFKD/casefold/alphanumeric SHA-1 v2, independent of feature normalization; the immediately preceding v1 algorithm is accepted for migration. Older packets that fail both checks require human verification and regeneration, not removing the column. Unreviewed rows (both label fields blank) are skipped before fingerprint checks; reviewed rows with empty titles have a weak fingerprint and still require manual identity verification. Optional columns record difficulty (easy/hard), reason, evidence_url and assisted_by.

The command writes `auto_entry_audit.csv` (one diagnostic row per query in the auto registry: `matched`, `abstained`, or `no_candidates`), `label_meta.csv`, `labels.parquet`, `auto_rule_report.json`, `coverage_by_paper.csv`, `quota_report.json` and `manifest.json`. Complete runs also write `splits.parquet`. Incomplete quotas produce a diagnostic run with exit status 2 and a specific quota report. Invalid labels or input schemas fail before publication of a run. A new output directory is required. Inputs are hashed before and after processing. Output files have hashes, seed and commit provenance in the manifest.

## Automatic rule and quota

`auto_rule_v5` accepts a unique explicit arXiv-ID hit only when the candidate has an exact normalized title, title similarity at least 0.95, or similarity at least 0.80 together with two compatible personal authors. An ID candidate is rejected when both sides supply full personal author names but none are compatible, even if the title matches. Multiple explicit IDs abstain. If the ID points outside the candidate pool or its candidate lacks supporting title or author evidence, the rule treats that ID as untrusted and tries the ordinary title-author-year route; a rejected ID candidate is excluded from this fallback. The accepted ID route has no year gate. Otherwise, normalized-title exact candidates are considered first; if any exist, weaker titles are never used. With known entry year, personal or organization matches allow a two-year gap. If the reference date is missing or its year differs from the year encoded in its arXiv ID by more than one, the rule uses the arXiv submission year and records `auto_ref_year_from_id`; this is a proxy, not the journal publication year. With missing entry year, an exact title requires two compatible personal authors and a unique candidate; organization and surname-only `et al.` evidence abstain. Near titles require similarity at least 0.95, known years, a unique candidate, and either two compatible personal authors or a compatible full/initial first author within two years. Full given-name conflicts never match solely on surname. Compound given names may match across joined and hyphenated spellings when all full name parts agree (for example, `Honghui` and `Hong-Hui`); initials alone do not trigger this normalization. For the rule only, an exact `Surname; Initials (year)` citation fragment is reconstructed as one person, and a collaboration prefix before an initialled personal name is ignored when comparing that person. The M2 author data and model features are not rewritten. Regenerate TV1 pairs with the v5 rule diagnostics before production labeling; the runner rejects older pairs missing these columns. These `auto_*` columns are excluded from model features. Greek TeX commands and Unicode letters are normalized for the auto rule.

The ranker also strips markup while retaining its text, maps Greek letters and TeX commands to the same spelling, and treats publisher placeholders as missing. A title containing MathML can therefore match when its normalized text and the other rule conditions agree. Rerun `m3.src.pairing` to replace stale `pairs.parquet`, then rerun `m3.src.labeling run` to regenerate automatic labels. Existing manual labels can be reused after fingerprint verification.

`choose_auto_publications` excludes the complete manual registry, intersects query availability, usable crawl and candidate availability, and samples sorted IDs using the supplied seed. The quota uses `ceil(0.10 * (assigned - manual))`, giving 500 for 5000 assigned and five manual publications. Insufficient eligible papers raise an error with the shortfall. The full run also checks a minimum of two automatic papers per member to supply valid and test. Preselected IDs can be supplied via `auto_publications`, with eligibility and quota checked by the runner.

Rule precision is correct predictions divided by predictions on reviewed gold entries. Coverage is predictions on reviewed gold entries divided by all reviewed gold entries. Missing denominators are reported as null. Predictions on unreviewed entries are excluded from precision, and the report retains their count. `audit_auto_rule` is the explicit diagnostic entry point for manual publications. Its predictions do not enter the training-label registry.

## Splits

The split is performed jointly at publication level. For each member and each pool, one publication goes to test and one to valid, using seed 2026 by default. Auto valid/test papers must each reach `--min-auto-eval-labels` (positive integer, default 10), recorded as `min_auto_eval_labels` in the manifest. This is a group quality safeguard. Instructor Q&A item 8.2 sets no minimum number of matching entries. If fewer than two papers meet the evaluation floor, match_rate selection raises ValueError before publishing a run. For random selection or a supplied registry, a shortfall detected at split time produces a diagnostic manifest with complete=false and no splits.parquet. Auto papers with fewer matches than the configured floor may remain in train. The TV3 experiment/metrics reports include total publications, publications with/without confirmed labels, unlabeled publication IDs and evaluated entry counts by pool. If the auto pool has no confirmed matches, its MRR is null, not zero. The diagnostic CSV does not change the label schema, training targets or Q. Remaining publications go to train. The complete manual registry remains separate from the auto registry, including manually selected papers with zero labels. Labels, pool and owner are validated before splitting. Quota validation is performed by the run command before final split publication.

## Verification and pilot on 28 November 2026

The TV2 tests cover T2-1 through T2-8, normalized-key collisions, owner rejection, ambiguous automatic matches, zero-label registry handling, quota shortfall, deterministic splits, report denominators and the complete command workflow. Synthetic fixtures are used for reviewed labels. All 13 TV2 tests and all 33 tests in the combined PR #41–#43 checkout passed, including HF streaming with offline mode enabled. The shared contract self-test also checks MRR@5 = 0.75. Real manual accuracy remains unavailable until members supply reviewed labels.

The pilot used the user-confirmed HF dataset `minhh-45/intro2ds-24120046` at revision `c7e62fb85cf45b055bdc2d6003e5442c48f2fd5a`, with original selections from `id.zip`. It reused `build_pair_batch` from PR #43. The original ZIP exceeds the tool's 32 MiB download limit, so the confirmed HF copy was used.

| Measurement | Result |
| --- | --- |
| Selected papers processed | 505 / 505, 100% |
| Runtime on this CPU environment | 32.40 seconds |
| Processing exceptions | 0 |
| Auto entries inspected | 27,907 |
| Provisional matching pairs | 4,912, 17.60% of auto entries |
| Auto papers with at least one provisional match | 397 / 500, 79.40% |
| Auto papers without candidates | 85 / 500, 17.00% |
| Auto papers with candidates but no rule match | 18 / 500, 3.60% |
| Gold manual labels supplied | 0 |
| Measurable real-data rule precision | Unavailable |

HF has no authoritative crawl status. The sensitivity pilot assumed `ok` for nonempty reference lists and wrote explicitly provisional auto matches. These assumptions require confirmation from the TV1 catalog before production use. The 415 auto publications with candidates represent 83% of the planned 500 eligible publications. The 100 auto reserve IDs include 88 with entries and candidates, which is enough to propose replacements for the 85 missing-candidate selections after checking crawl status. Original registries are preserved for review.

| Manual publication | Entries | Candidates |
| --- | --- | --- |
| 2507.11865 | 49 | 12 |
| 2507.13803 | 57 | 10 |
| 2507.14500 | 75 | 0 |
| 2507.15761 | 68 | 31 |
| 2507.15901 | 58 | 24 |

`2507.14500` cannot supply a matching pair from this snapshot. The other four publications still require manual review to establish the minimum 20 pairs each. Candidate counts alone do not establish match counts, and several distinct entries may map to one reference. The manual reserve IDs with at least 20 candidates include `2507.15264`, `2507.14129`, `2507.13040`, `2507.12998` and `2507.14677`. Selection must be based on confirmed matching pairs.

The supplied four-member ID lists each have five manual and 500 automatic papers, disjoint manual/auto selections, consistent selected lists and no cross-member selected-ID overlap. This verifies those files structurally. It does not establish full-range ownership or other members' data readiness.

TV2 tooling is implemented and tested. The real-data G3 handoff remains pending authoritative crawl status, eligible replacements, reviewed manual labels and the final joint group run. `labels.parquet` and `splits.parquet` for the complete group require those inputs. Model fitting, MRR evaluation of a trained model and HF publication belong to the other assigned roles.


With `--auto-strategy match_rate`, the runner builds the auto registry separately for each
member from eligible assigned papers. It ranks papers meeting the configured evaluation floor first, then by the 95% Wilson lower bound of the match fraction, match count descending and arXiv ID ascending. It fails early if fewer than two papers reach the evaluation floor. Smaller papers can fill remaining train quota. A checksum-verified pairing report with the current rule version allows selection before loading only selected papers' pairs; legacy reports fall back to in-memory selection. It takes
the 10% quota with a minimum of two papers per member for the split. Explicit
`--auto-strategy random` samples eligible papers using the seed. Omitting the flag
uses the supplied registry as before. The manifest records the strategy and selected IDs.
Match-rate selection favors papers on which the rule can produce labels.

**Publication output:** TV2 and TV3 require a destination that does not exist (an empty existing directory is rejected). Staging is renamed directly to the new path on success. Do not run two writers against the same output path.

Supply the original unmasked pairing manifest in the input directory or via `--pairing-manifest`; the runner rejects nonzero mask fractions and mismatched pair checksums. A missing manifest is rejected by default; only explicit `--allow-no-manifest` permits unverified provenance, recorded in the output manifest. The `auto_id_match` boolean column is mandatory even with this override. A present invalid manifest is never bypassed. Auto rule diagnostics use the original ID signal and remain excluded from model features. Auto valid/test strictly requires the configured minimum of confirmed labels per paper; there is no fallback. Report match-rate selection bias: rule-selected auto papers are easier and the same rule creates their pseudo-ground-truth; auto MRR is not independent accuracy or a guaranteed mathematical upper bound.
