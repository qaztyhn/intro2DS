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

`pairs` must be the unmasked baseline TV1 output, with `title_similarity`, `first_author_match`, `year_diff` and `arxiv_id_match`. Validate the full candidate Cartesian product with TV1's `validate_pairs` before handoff. The HF publishing format omits `crawl_status`. Supply the authoritative TV1 catalog or M1 manifests for production labeling.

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

`auto_rule_v3` first accepts a unique explicit arXiv-ID hit; multiple explicit IDs or hits abstain. Without an ID hit, an explicit ID pointing outside the candidate pool blocks metadata matching. Metadata matching considers normalized-title exact candidates first and never falls back to weaker titles when any exact candidate exists. Exact-title matches require a compatible full/initial first author, two compatible authors in either order, an explicit `et al.` name present among the candidate authors, or a recognized organization/team name. Person matches allow equal years, a one-year publication/preprint gap, or a missing year on either side; organization matches deliberately abstain if either year is missing or the known years differ. A full given name never matches a different full given name just because surnames agree. With no exact title, the original conservative fallback still requires title similarity at least 0.95, matching first-author surname and equal or missing year. Every route accepts only a unique candidate. Candidate pairs carry five rule diagnostics outside the numeric ranker feature list. The ranker and the auto rule share title normalization. Both strip markup while retaining its text, map Greek letters and TeX commands to the same spelling, and treat publisher placeholders as missing. A title containing MathML can therefore match when its normalized text and the other rule conditions agree.

After this normalization change, rerun `m3.src.pairing` to replace stale `pairs.parquet` files, then rerun `m3.src.labeling run` to regenerate automatic labels. Reuse the existing manual labels.

`choose_auto_publications` excludes the complete manual registry, intersects query availability, usable crawl and candidate availability, and samples sorted IDs using the supplied seed. The quota uses `ceil(0.10 * (assigned - manual))`, giving 500 for 5000 assigned and five manual publications. Insufficient eligible papers raise an error with the shortfall. The full run also checks a minimum of two automatic papers per member to supply valid and test. Preselected IDs can be supplied via `auto_publications`, with eligibility and quota checked by the runner.

Rule precision is correct predictions divided by predictions on reviewed gold entries. Coverage is predictions on reviewed gold entries divided by all reviewed gold entries. Missing denominators are reported as null. Predictions on unreviewed entries are excluded from precision, and the report retains their count. `audit_auto_rule` is the explicit diagnostic entry point for manual publications. Its predictions do not enter the training-label registry.

## Splits

The split is performed jointly at publication level. For each member and each pool, one publication goes to test and one to valid, using seed 2026 by default. Auto valid/test papers must each have at least 10 confirmed matches (a group quality safeguard, not a new lab quota). If a member has fewer eligible papers than required, the split raises ValueError with counts and shortfall; the labeling CLI records the error and publishes no splits. Auto papers with fewer than 10 matches may remain in train. The TV3 experiment/metrics reports include total publications, publications with/without confirmed labels, unlabeled publication IDs and evaluated entry counts by pool. If the auto pool has no confirmed matches, its MRR is null, not zero. The diagnostic CSV does not change the label schema, training targets or Q. Remaining publications go to train. The complete manual registry remains separate from the auto registry, including manually selected papers with zero labels. Labels, pool and owner are validated before splitting. Quota validation is performed by the run command before final split publication.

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
member from eligible assigned papers. It ranks papers with at least 10 unique rule matches first, then by the 95% Wilson lower bound of the match fraction, match count descending and arXiv ID ascending. It fails early if fewer than two papers reach the evaluation floor. Smaller papers can fill remaining train quota. A checksum-verified pairing report with the current rule version allows selection before loading only selected papers' pairs; legacy reports fall back to in-memory selection. It takes
the 10% quota with a minimum of two papers per member for the split. Explicit
`--auto-strategy random` samples eligible papers using the seed. Omitting the flag
uses the supplied registry as before. The manifest records the strategy and selected IDs.
Match-rate selection favors papers on which the rule can produce labels.

**Publication output:** TV2 and TV3 require a destination that does not exist (an empty existing directory is rejected). Staging is renamed directly to the new path on success. Do not run two writers against the same output path.

Supply the original unmasked pairing manifest in the input directory or via `--pairing-manifest`; the runner rejects nonzero mask fractions and mismatched pair checksums. A missing manifest is rejected by default; only explicit `--allow-no-manifest` permits unverified provenance, recorded in the output manifest. The `auto_id_match` boolean column is mandatory even with this override. A present invalid manifest is never bypassed. Auto rule diagnostics use the original ID signal and remain excluded from model features. Auto valid/test strictly requires at least 10 confirmed labels per paper; there is no fallback. Report match-rate selection bias: rule-selected auto papers are easier and the same rule creates their pseudo-ground-truth; auto MRR is not independent accuracy or a guaranteed mathematical upper bound.
