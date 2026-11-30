# Preserved source extraction and recovery

Fresh normal M1 crawls now use `preserve_source_assets: true` by default. The
normal extract hook preserves original text assets, invokes the same converters
as the recovery tool, and produces `.tex/.bib` inputs for the existing M2 parser.
Setting the option to false retains legacy `.tex/.bib/.bbl` extraction. The
low-level `extract_source` API keeps its original default whitelist; both preservation
entry points opt into bounded content/dependency selection for other suffixes.

## Source layout and retention decision

M1's **Requirement** calls for extracting only `.tex` and `.bib` into the
working corpus and retaining the original TeX, including figure commands. M1
Q&A #18 asks the group to try converting BBL to BibTeX and permits keeping the
BBL with a note if conversion fails. M2 Q&A #2 allows entries recovered from
BBL in the `bibtex` table and leaves intermediate file storage to the group.
These are the rules behind the three views used by fresh crawls and recovery.

| Per-version view | Contents and use |
| --- | --- |
| `m1_source/` | M1 working corpus. Original `.tex` and `.bib` keep their bytes and paths. Complete BBL-to-BibTeX conversions contribute a derived `.bib`. Failed or partial conversions retain the original `.bbl` for review, with any usable derived `.bib`. |
| `original_assets/` | Original selected text resources for audit and another conversion pass. They include supported dependencies such as `.inc`, `.sty` and extensionless TeX under their original names. BBL originals are kept here even after successful conversion. |
| `source/` | Derived `.tex`/`.bib` inputs for M2. The manifest's `source_files` indexes this view. Conversion may rewrite dependency paths and preserve classic BBL citation text as a `.tex` input. |

For example, an extensionless `paper` that includes `sections/body.inc` can
provide both originals in `original_assets/` and the derived `paper.tex` and
`sections/body.inc.tex` in `source/`, with an empty `m1_source/` for that
version. This keeps the compilation inputs available to M2 and avoids copying
extra original dependencies into another directory. Retention is bounded by
archive safety and size checks, and by text and dependency detection. The raw
archive provides the remaining inputs for later inspection or conversion.

The official dataset in M3's **Final Data Submission** has six tables.
`papers` and `references` come from the complete M1 snapshot, and M3
matching also reads the M2 `bibtex` table. If the team builds an internal
`sources` snapshot to inspect original text, use `original_assets/` with the
audit's retained paths and original hashes. Compilation sidecars such as
`00README.json` are provenance. Keep the strict M1 corpus view in
`m1_source/` for the corpus-size report.

Each normal version also writes `source_assets_audit.json`: archive member names,
suffixes, sizes, retained/filtered decisions, conversion records, warnings and
SHA-256 provenance. Filtered files with TeX/BibTeX-looking content in their first
64 KiB are flagged for review; this bounded heuristic cannot identify every
possible source format. All filtered filenames remain in the audit, even when
the heuristic finds no source syntax. Failed/partial archive scans are labeled
incomplete. Console and `events.jsonl` source_assets events summarize filtered
suffixes and resources needing attention.

The downloaded raw `tmp/<paper_key>/v<N>/source.archive` is retained. Include
that directory in saved/exported runs: retrying an unknown filtered format
requires the raw archive, not just the already filtered `source/` directory.
Original unpacked/retained byte counts are in the audit's extraction record;
the derived manifest's kept_source_bytes measures parser inputs, and its
unpacked_total_bytes is null because derivation can enlarge text.

Completed legacy caches are left intact and emit `SOURCE_POLICY_NOT_APPLIED`.
Use a fresh run ID for a full recrawl. Fresh member configs are
`m1/configs/team/preserve_<member_id>.yaml`; their timestamped run IDs prevent
accidentally resuming the earlier dataset.

```powershell
python -B -m m1.src.main m1/configs/team/preserve_24120027.yaml
python -B -m m1.src.tools.audit_sources --run-dir experiments/recrawl_20261128/<RUN_ID> --member-id 24120027 --output tmp/audit_<RUN_ID>
python -B -m m2.src.parsing.cli --run-dir experiments/recrawl_20261128/<RUN_ID> --ids-file m1/configs/team/ids_24120027.txt --output-dir experiments/m2_recrawl_20261128 --label <RUN_ID>
```

Replace `<RUN_ID>` with the actual ID printed by M1, and use the matching member
config and IDs for each other range. These commands do not launch a crawl merely
by creating the configs. The audit command creates `report.json` and
`retry_plan.json` in a new directory. The latter is compatible with the recovery
tool below: available archives are reused offline; use `--download` if they are
missing. Review candidates are not guaranteed repairable by another extraction.
Genuine PDF-only sources are reported as no-TeX, not sent into an endless retry.

Run M2 after its member's M1 snapshot is ready; keep all sibling versions.
The upgraded M2 code reads these sources without an additional overlay step.
Audit/policy metadata and diagnostics are optional manifest additions; official
M2 table schemas are unchanged. Structural ambiguities and unverified metadata
conflicts still produce partial/failed versions.

## Recover selected versions separately

Run from the repository root. This standalone recovery path does not overwrite
canonical M1 inputs. It uses the same bounded extractor and converters as fresh
normal crawls, with an additional text-asset whitelist.
The publication processing pipeline and official Parquet schemas are unchanged.

```powershell
python -B -m m1.src.tools.recover_sources --plan PLAN.json --output NEW_RUN
```

The plan is a JSON list. Each row has `arxiv_id`, integer `version`, optional
`member_id`, optional `archive` (an original arXiv source archive), and optional
`paper_dir` (existing metadata/references to copy). Duplicate versions are rejected.
Use a new output directory. A recovery paper's `metadata.json` has
`version_scope=recovered_subset` and `status=skipped` for discovery. Its
`versions` lists published recovery versions, and
`latest_version` is the largest of those. `revised_dates` follows the
ascending recovered version numbers above v1, or is null when those dates
cannot all be mapped to the original discovery. For example, recovering v1
and v3 gives `versions=[1,3]` and only the v3 revision date if it is known.
When available, the full original metadata is kept as
`recovery_source_metadata.json` beside the subset record. Recovery validates
both the subset metadata and each version's extraction manifest. Failed
attempts stay in `recovery_attempts/` outside the version tree. Use an overlay
with the original paper to process the full publication. To parse a recovery
subset directly as a pilot, pass `--allow-recovered-subset` to the M2 CLI. The
QA report records published versions, the lists of complete and partial extractions,
known original versions and recovery attempt statuses when available.
Recovery copies reference metadata when available.
Manifest errors leave the attempted manifest, files and validation diagnostics
in `recovery_attempts/`. The paper's published recovery version list is updated
only after successful validation. Warnings remain in the provenance of published
versions and travel with them into an overlay.
An extraction with missing core assets is published as `recovered_partial`
when its manifest is valid. Its manifest retains `extract_status=partial`.
Recovery reports, audits and profiling expose the partial recovery status.

```json
[
  {
    "arxiv_id": "2507.01659",
    "version": 1,
    "member_id": "24120058",
    "archive": "D:/archives/2507.01659v1/source.archive",
    "paper_dir": "D:/old-run/papers/2507-01659"
  }
]
```

If archives are unavailable, `--download` fetches the versioned source endpoint
sequentially, with at least 3.1 seconds between request starts, a 90-second
timeout and a 256 MiB response limit. Failed downloads remain explicit in the
report; never interpret a failure as an empty bibliography. Transient network,
truncated-response and retryable HTTP failures get at most three paced attempts.
Successful archives are published only after size checks. Use a new output
directory for another attempt. No model, GPU, TeX execution or external metadata
lookup is involved. The network option needs network access and was not required
for the local 220-version pilot.

Each recovered version contains:

- `original_assets/`: retained original text assets, with original names/bytes.
- `m1_source/`: the M1 corpus. Original `.tex` and `.bib` are copied byte for
  byte. A BBL with complete BibTeX conversion contributes the derived `.bib`.
  The original `.bbl` is retained here when conversion fails or is partial.
- `source/`: derived parser inputs using only `.tex` and `.bib` suffixes.
- `manifest.json`: valid M1 extraction fields plus optional recovery diagnostics.
- `recovery_provenance.json`: archive location/hash, original/derived hashes,
  conversions, rewritten directives, extraction byte counts and validation.
- `recovery_compilation.json`, when available: compilation hints verified against
  original `00README.json`. The README stays in `original_assets`, never in TeX.

The original archive stays at its recorded location. A downloaded archive is
kept alongside the recovered version. Figure binaries never enter either source
directory. Derivation byte counts differ from original archive extraction counts;
the original unpacked total is in provenance, while the derived manifest leaves
`unpacked_total_bytes` null rather than reporting an invented extraction size.

## Conversions

| Input | Derived input | Limits |
| --- | --- | --- |
| `.tex`, `.bib` | Original name/bytes, except explicit dependency rewrites | Originals remain independently available |
| Classic BBL with `\bibitem` | `name.bbl.tex` | Lossless citation text; structured metadata remains best effort |
| BibLaTeX/Biber BBL | `name.bbl.bib` | Supported fields/names only; malformed/unsupported records diagnosed |
| AMSRefs BBL with `\bib{key}{type}{fields}` | `name.bbl.bib` | Repeated authors/editors preserved; unsupported nested metadata diagnosed |
| `.ltx`, `.latex` | Original name plus `.tex` | Document source |
| `.sty`, `.cls`, `.def` and package definitions | Original only unless explicitly included | Never document roots; no package execution |
| `.inc`, `.tikz`, `.pgf`, `.pdf_tex`, `.eps_tex` | Original, plus `.tex` if literally included | Unused source remains original only |
| Extensionless/custom suffix | Original if source-like or reached by literal dependency; derive `.tex`/`.bib` when identified | Nonstandard roots require a document envelope; binary, graphics and unrelated prose are excluded |
| `.txt` containing valid BibTeX | Original name plus `.bib` | Parse errors prevent conversion |
| `.txt` containing a complete LaTeX document | Original name plus `.tex` | Recognized even without a native `.tex` file |
| Plain `.txt` reached by active literal `input/include/subfile` | Original name plus `.tex` | Requires a known compilation root and resolved conditional path |
| `.bst` | Original assets only | Style source is preserved, not mislabeled as bibliography or document text |

Binary/NUL assets and HTML responses are not converted. A support file alone does
not create a document record. Existing original paths win over colliding derived
names; collisions are diagnosed. Conversion never guesses a missing title/year,
downloads a bibliography mentioned in a text instruction, or converts PDF to TeX.

Static input/include paths are rewritten when a retained resource was renamed.
Root/jobname BBL fallback covers unavailable bibliography resources. When a
native bibliography is available, the automatic BBL supplement contributes
entries whose keys are cited or present in an explicitly loaded bibliography.
M2 resolves BBL suffixes case-insensitively and reports distinct candidates as
ambiguous. Unknown conditional text is retained in the M2 review artifact.

BBL conversion diagnostics are also carried in
`manifest.recovery_bibliography_warnings` and propagated into M2 partial status.
An unknown BBL cannot silently turn into a fully reliable `ok` document merely
because some other reference file was readable.

The extractor can retain the exact filename `00README.json` without enabling
arbitrary JSON input. M2 verifies the sidecar identity, bounded README content and
hash before using a unique declared top-level file. `usage=ignore` is not an
instruction to discard BBL/resources. Multiple actual top-level documents remain
ambiguous; no supplementary text is silently thrown away. Embedded `subfiles`
children contribute their document bodies and declared bibliography resources,
while their standalone document envelopes are excluded.

The bibliography reader supports bounded IEEE, natbib/ACL, REVTeX `bibinfo` and
AMSRefs cases. Repeated-author marks use only an explicit preceding author list
in the same bibliography context. Unknown macros, ambiguous dates and unsupported
metadata retain diagnostics instead of guessed values. Citation checks resolve
canonical/case aliases and exclude wildcard `nocite` and BibTeX control commands.

M2 `processing_report.json` includes `bibliography_reconciliation` records with
source paths, native/fallback canonical values, conflicting/equivalent fields,
filled fields and identity evidence. Native populated fields are preserved.
Compatible missing fields can be filled even when a different field remains in
conflict, but only with independent work identity. Note-only DOI mentions and
arXiv-looking substrings on unrelated hosts cannot establish that identity.
Actual conflicts keep partial status. Identifier URL alternatives are preserved
in reconciliation provenance. Official Parquet column schemas are unchanged.

## Validation and corpus rollout

Run the extraction, recovery, gathering and bibliography tests before processing
new cases. Compare the same version subset, using the same parser, once with
original `.tex/.bib` inputs and once with recovered inputs. Validate exported
tables and inspect regressions in missing citation keys and version status.
Keep archive failures, PDF-only/empty versions and ambiguous roots visible.

The local pilot inventory covers all four assigned member ranges, but only 220
versions/140 publications; it is not a full 20,000-publication rerun. Extending
recovery beyond local archives requires fetching additional original versions.
Keep M3 selection IDs fixed, then compare citation keys and row hashes before
adopting the recovered snapshot for labeling or candidate generation.

### Balanced expansion waves

`plan_recovery` produces a reproducible 64-version wave: 16 versions per member,
with four other-text dependencies, four explicitly missing BBLs, four missing
bibliographies, two root/structure cases and two clean controls. It selects one
version per publication and excludes publications from earlier validation plans.
It fails on quota shortages instead of silently reducing range coverage. Input
report hashes, seed and strata are recorded beside the plan.

```powershell
python -B -m m1.src.tools.plan_recovery --reports-root D:/intro2DS/m2-output --m1-roots roots.json --exclude-plan previous-plan.json --output tmp/next-wave
python -B -m m1.src.tools.recover_sources --plan tmp/next-wave/plan.json --output tmp/next-wave-recovered --download
```

`roots.json` maps each member ID to its existing M1 run directory. Repeated
`--exclude-plan` arguments exclude all previous validation waves. Downloads are
sequential; parsing independent publications may run in parallel. Retain and
reuse downloaded archives when improving conversions, rather than requesting
the same source again. A new offline plan can point `archive` to the retained
archive and omit `--download`.

### Preserve every sibling version before adopting recovery

The recovered sampling run contains only selected versions. Do not use it to
replace an entire publication or merge its single-version Parquet rows into the
full corpus. M2 deduplicates both elements and bibliography across versions.

Add `recovered_run` to each plan row, pointing to the recovery run that supplies
that version, then create a separate overlay:

```powershell
python -B -m m1.src.tools.overlay_recovery --plan overlay-plan.json --output tmp/full-publication-overlay
```

The overlay retains original metadata, references, all other version directories
and declarations of unavailable versions. Only selected version directories
come from recovery. It verifies manifests and byte hashes, writes
`overlay_manifest.json`, and refuses an existing destination. Archive paths
remain relative to the overlay run. For both retained and replacement versions,
overlay copies any referenced raw archive outside the version tree when necessary
and verifies its bytes against the recorded SHA-256 when available. A recovered
version with no declared path uses verified recovery provenance. An unavailable
archive or an integrity mismatch prevents publication. The original M1 run
remains read-only. Different replacement versions can come from different
recovery runs, while all replacements for a publication must share the same
original paper directory.

Run the same frozen M2 parser on the original full publications and the overlay;
compare selected and unmodified version statuses separately. Export and validate
all publication parts together. An accepted replacement must replace that
publication's parts in every M2 table, rather than append duplicate rows. Retain
the previous snapshot and report for rollback.

Inspect clean-control regressions in raw BBL and field reconciliation. Extra
metadata can expose real conflicts, and an unsupported printed style can also
cause a parser error; neither should be hidden by dropping BBL or suppressing
warnings. Keep genuine multiple-root cases pending until compilation evidence
or a documented main/supplement policy resolves them. Scalar AMSRefs `type` and
`review` metadata are retained; unknown nested fields remain diagnostic. A
strictly recognized empty `thebibliography` is valid empty input, not evidence
that an unavailable bibliography was recovered.

For a full recovery rollout, track completed `(arxiv_id, version)` keys, not
only publication IDs: another version of a previously sampled paper may still
need recovery. The one-publication exclusion in `plan_recovery` is specifically
for diverse validation waves. A missing-resource candidate is a reason to
inspect/download source, not proof that the original archive contains that
resource. Increase batch size only after the newly observed syntax and control
regressions have been reviewed. No model or GPU is needed for this workflow.

Unknown or extensionless archive members are staged within the optional-asset
limits and selected by content or literal dependencies. Unreferenced source-like
fragments stay in `original_assets/` for audit. The parser uses recorded
original-to-derived aliases for renamed inputs and verified README root names.
Use a new run or recover from the original archive to apply the limits to
previously completed versions.

## Archive filtering and extraction resource limits (M1 follow-up)

The core in preserve mode consists of `.tex`, `.bib`, `.bbl` and the root
`00README.json`. Other text assets, including named support suffixes and
content/dependency candidates, use the optional limits. M1 reads an oversized
optional payload in chunks and records `oversize_optional_asset` with
`size_limit=per_file` or `size_limit=staging`. When the staging budget is
contended, M1 selects optional files after measuring the core. It ranks known
package/style resources such as `.sty`, `.cls` and `.bst` first, then other
named text suffixes, then `.txt` and general candidates. Ties use path order.
If a selected payload was dropped during the streaming scan, a bounded second
pass restages it. M2 reports a missing literal input if its target was skipped.
Known optional text suffixes also receive content checks. Rejected payloads
use `non_text_optional_asset` in the inventory.

Unsafe optional links, special entries, traversal paths and duplicate paths use
`unsafe_entry_skipped`. Unsafe directory names use `unsafe_directory_skipped`.
Regular files with traversal, absolute paths or other nonportable names are
skipped under their original spelling. Skipped core names are flagged as
`source_like` for review. A scan that skips a core path records
`extract_status=partial`, `CORE_ASSETS_SKIPPED` and the skipped paths in
`skipped_core_assets`. Safe files remain available. M2 reports a partial version
when it can parse the remaining TeX and a failure with that code when none
remains. A genuine no-TeX scan still records `empty` with `NO_TEX_SOURCE`.
Links, sparse or special entries claiming core names,
and core path collisions, fail the version. Case-distinct core paths coexist on
case-sensitive filesystems. On case-insensitive filesystems a collision fails
before publication. Oversized core files report `CORE_FILE_TOO_LARGE`. Staged
entries from a failed extraction are recorded as `aborted`.

An interrupted process may leave a `.preserve-*` directory beside `source/`.
Validation and reporting read the published views and ignore these temporary
directories. Remove an abandoned staging directory after its writer has
stopped. Inventory counts archive members, so a duplicated path can produce
two rows. `unique_paths` counts the path once per version.

| Resource | Default | Enforcement |
| --- | ---: | --- |
| Downloaded archive | 1 GiB | Non-PDF source archive |
| Declared member bytes | 2 GiB | All members, including filtered figures and sparse logical bytes |
| Core file | 64 MiB | Fail if too large |
| Optional file | 8 MiB | Skip if too large. Capped by the core file limit |
| Aggregate staging | 512 MiB | Core and provisional optional bytes. Fail if the core alone exceeds it |
| Archive members | 10,000 | All members |

The decompression budget also covers tar headers and padding. Gzip is read
without materializing the expanded archive. To adjust limits for a run, set the
corresponding fields in `extraction_limits` in its YAML config. Limits are
positive integers in bytes except for the member count. Fresh version audits
record the limits used.
Downloads enforce the archive byte limit while streaming. A resumed pending
version re-downloads an absent, truncated or failed-integrity archive. A
recognized gzip PDF can finish with an empty source and a missing unpacked size
when the measurement budget is exhausted. A recognized DOCX also has an empty
source record.

```yaml
extraction_limits:
  max_file_bytes: 67108864
  max_optional_file_bytes: 8388608
  max_staged_bytes: 536870912
  max_unpacked_bytes: 2147483648
```

### Jupyter Book reporting

Run the report against the specific M1 run used by Book.

```sh
python -m m1.src.tools.size_report <run_dir>
```

`archive_scan_versions` gives the number of complete scans and versions excluded
because of an incomplete scan, missing/unreadable audit or missing version
directory. The denominator uses the union of discovered and observed versions.
Invalid audit identities and malformed inventories are excluded. Recovery
provenance supplies the same inventory fields for recovered versions, and the
retry plan can reuse an archive from that provenance. Every candidate is
compared with the recorded SHA-256 when available. A mismatch is recorded as
`archive_hash_mismatch` and that file is excluded from the plan.
The retry plan carries the expected digest with an accepted cached archive.
Recovery checks it before extraction and checks it again before publishing the
version. An archive changed during processing leaves the attempt and diagnostics
under `recovery_attempts/`. Overlay compares staged copies against hashes of
the original and recovered inputs before publishing the snapshot.
Top-level size statistics cover the full-publication cohort. The
`recovery_subset` section reports measurements for recovered versions only.
Its `coverage` counts original and missing versions for publications with a
usable `recovery_source_metadata.json`. Those counts are null when the original
version lists are unavailable. The published-version count includes
`partial_recovered_versions`, which are excluded from complete size measurements.
Assigned papers with no version inventory are counted separately.
`archive_skips` reports inventory rows and unique
paths for each reason, counting a path once per version. It also gives affected
versions and affected versions whose final manifest extraction status is
`ok` or `empty`. Older cached audits can include unsafe directory rows under
`unsafe_entry_skipped`. Use freshly extracted audits for figures under the new policy.

The M1 corpus follows the `.tex`/`.bib` rule and uses the Q&A allowance for BBL
conversion or fallback. The independent `original_assets/` cache retains
compilation hints and literal inputs that help M2 recover document and
citation context. The report gives mean bytes for each scope.

| Field | Measurement |
| --- | --- |
| `before` | Original unpacked bytes, including figures |
| `rule` | Retained original `.tex` and `.bib` bytes under the strict suffix rule |
| `preserve` | All retained original bytes in `original_assets/` |
| `m2_input` | Derived input bytes in `source/` |

The actual M1 corpus is measured by `mean_m1_corpus_bytes_per_paper`, with its
own count of papers for which `m1_source/` is recorded. Report
`papers_measured` and `papers_unmeasured` alongside the original and derived
means. Pair before and after bytes on the same cohort. The Book reads the
command's JSON output as `book/data/m1_preserve_summary.json`.

An offline re-extraction of the Pilot20 archives in `experiments/B_test01`
measured all 20 papers and 34 versions. Mean bytes per paper were 2,821,703.45
unpacked, 136,353.70 under the strict suffix rule, 211,929.40 in
`original_assets/` and 149,445.10 in derived `source/`. All 34 archive scans
were complete, with zero paths in each of the three skip reasons above.
These figures describe the Pilot20 sample.
