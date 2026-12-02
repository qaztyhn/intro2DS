# M2 integration

Integration is based on `origin/main` at `1705c36`, including its M1 restructuring.
Merged branches (original commits remain ancestors):

| Component | Branch | Revision |
| --- | --- | --- |
| Adapter / gathering | feature/m2-gathering | c8c8e0a |
| Hierarchy / normalization | feature/m2-hierarchy | c18469d |
| Bibliography / profiling | feature/m2-bibliography | f46f212 |
| Dedup / export / QA / benchmark | feature/m2-dedup-export | e6b885e |

Requirements checked against the team contract `Intro2DS_Project.md` and
[official M2 specification](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/)
on 2026-11-15. Integration tests are synthetic; this is not a full-corpus validation.

## One package and one contract

Use `m2.src.parsing` from the repository root. M1 remains in `m1.src`.
The six shared dataclasses live only in `m2/src/parsing/contracts.py`, with their
agreed fields and public signatures unchanged. The duplicated provisional
contracts and root-level M2 modules were consolidated, not maintained as aliases.
Existing component tests were retained and imports updated for the new layout.

The `process_publication(run_dir, arxiv_id)` contract returns three lists:
elements, hierarchy rows (including internal position), and mapped bibliography
rows. `process_publication_detailed` additionally supplies version QA, warnings,
bibliography counts and stage durations without extending the shared dataclasses.

Order: adapter → gathering → bibliography extraction across versions → unified
citation mapping → hierarchy/normalization → deduplication → Parquet export → QA.
Partial versions retain usable text/bibliography and warnings; they are never
reported as fully successful. Each publication includes all its recorded versions.
Version errors are logged and isolated; publication errors are recorded by the CLI
and do not terminate the remaining ID list. Missing metadata/versions are recorded
as publication errors, without inventing a version number.

## Integration corrections

- **No-TeX:** the original exporter branch emitted a synthetic root for an empty
  version. The official requirement says no parsed elements. Integration emits no
  root/edges for `no_tex` and keeps the version in QA. Related fixture expectations
  were corrected, with explicit coverage assertions retained.
- **Windows:** `resource` is optional. On Windows the lifetime peak is the process
  peak working set from psutil; Linux retains `getrusage`. The measurement source is
  labeled, not silently substituted. Sampling still measures the process tree.
- **Arrow:** integer bounds are checked before conversion so out-of-range int32
  values consistently raise a contextual ValueError, including on Windows.
- **UTF-8:** the profiling test reads generated UTF-8 Markdown explicitly instead
  of depending on Windows' default encoding.
- No M1 crawler files or data were changed. Missing `.bbl` cannot be reconstructed
  from absent input; integration does not download archives or alter extraction.

## Run later, after corpus preparation

Python 3.12 is used for local tests. Install repository `requirements.txt`.
From the repository root:

```powershell
python -B -m m2.src.parsing.cli --run-dir "<M1_CORPUS_ROOT>" --ids-file "<IDS.txt>" --output-dir "<NEW_M2_OUTPUT_ROOT>" --label "<UNIQUE_LABEL>"
```

`run-dir` contains `papers/` with extracted canonical M1 manifests/sources. It is
not a ZIP or the parent of retry runs. Resolve verified Drive shortcuts first.
Consolidate retries outside this parser. ID lists may be non-contiguous and use
M1's existing load_ids rules; no member range is hardcoded.

The output must be outside the M1 run. Existing labels are refused, not resumed or
overwritten. There is no resume/checkpoint guarantee in this initial M2 CLI.
For a later retry, use a separate output label and an explicit ID list.

Outputs:

- `benchmark_<label>.json`: measured processing/export/merge wall time, RAM,
  counts, sizes, checksums and separate validation/checksum timings.
- `<label>/tables/{elements,hierarchy,bibtex}.parquet`: the three final schemas.
- `<label>/tables/hierarchy_internal.parquet`: auxiliary sibling/preorder data;
  position is not added to the official four-column hierarchy.
- `<label>/tables/qa_report.json`: per-version coverage and table validation.
- `<label>/processing_report.json`: publication failures, version statuses,
  warnings and successful-publication stage-duration sums.

Capture stderr for detailed component logging. Benchmark `publications_ok` means
the publication call/export completed, not that every version parsed successfully;
use QA status counts for parse success. Versions that failed before loading have
unknown coverage and appear in publication errors, not the known-version denominator.
CLI exits nonzero for publication exceptions or table-validation failure; partial
or failed versions remain explicit in QA and must still be reviewed.

## Validation and remaining gates

```powershell
python -B -m pytest m2/tests -q -p no:cacheprovider
```

The integration fixture exercises nested source inclusion, unused files, multiple
versions, key renaming, shared sentences, missing manifests, no-TeX, immutable M1
inputs, partial gathering, version/publication failures, export and validation.
It does not replace a real publication pilot or a CPU-only Colab benchmark.
No corpus processing or notebook modification was performed during integration.

Before a full run, review representative real papers from each member. The current
dedup policy in `DEDUP_POLICY.md` follows exact content matching across versions
for every kind, independent of parent or position. Distinct structural occurrences
within a version and cycle-unsafe reuse require separate representatives and
explicit warnings to preserve the hierarchy under its fixed four-column schema.
The handoff in `decisions/dedup_export.md` contains historical proposals; current
policy supersedes its parent-dependent matching and no-TeX-root behavior.
The independent M2 validator now treats `multi_parent` and `duplicate_edge` within
one `(arxiv_id, version)` as errors (not warnings), matching the final M3 tree
integrity requirement. References to the same element with different parents
across *different* versions remain valid.
Gathering remains a bounded literal
TeX interpreter, with unsupported constructs explicitly partial/failed.
Missing bibliography sources, unsupported TeX and real-data coverage remain QA
limitations; passing unit tests does not establish completion of milestone 2.

For reviewed root selection, conservative bibliography field recovery and richer
per-version completeness diagnostics, see [recovery behavior](RECOVERY.md).


## P0/P1 bibliography integrity and audit note (2026-11-30)

- A merged bibliography cluster now requires compatible **all-member DOI and arXiv eprint identities**.
  A title-only intermediary must not bridge two references whose identifier values disagree.
  A differing publication year alone does **not** block a valid preprint/published-version merge.
  This may alter canonical citation keys, rewritten `\cite` strings and BibTeX row counts;
  do not reuse a downstream M3 registry without comparing the changed outputs.
- `merge_variants` retains every distinct canonical-field value with source version and
  citation key, marks exactly the current selected value and removes repeated values.
  The provenance is intentionally **not** in the nine-column BibTeX Parquet export.
- Cross-version bibliography field conflicts describe the **shared publication bibliography**
  and therefore set the paper-level `bib_review` flag, not the status of an individual
  version. Explicit key-mapping errors still mark their affected version `partial`.
  Unknown-kind dedup warnings also affect their version; safe cycle-avoidance is informational.
- The QA report accepts optional `publication_diagnostics` and exposes
  `publication_bibliography.rates.bib_review_among_processed`; the denominator is
  publications for which the pipeline yielded a detailed result, excluding exceptions
  with no result. `ok_among_versions_with_tex` remains an independent version-based rate.
- The journal alias `Chin. Phys. C` / `Chinese Physics C` and isotope formatting
  `$^{48}$` / `48` are **targeted audit-backed equivalence rules**, not a generic
  claim about all journal names or isotope typography.
- Generic non-DOI/non-arXiv URLs that differ only by scheme, `www`, or a trailing
  slash are **not** broadly normalized in this revision. They may still raise a
  conflict warning: this is a known, lower-priority limitation.
- `bibitem_parse_stats.json` records `mode:<mode>` counts and, for the `raw_only`
  mode, `mode:<mode>:no_title` counts for every mode, plus the backwards-compatible
  `raw_only_no_title` total. The CLI now writes these values to
  `<label>/tables/bibitem_parse_stats.json`; Colab batch runners may aggregate
  these into a quality-by-mode report. Add support for APAC or other macros only
  after reviewing their actual frequency and their missing-title impact.
- A historical count of identifier-conflicting clusters under the *old* parser
  cannot be reconstructed reliably from merged `bibtex.parquet` outputs alone:
  they omit per-source DOI/eprint cluster membership. Such a count needs a
  controlled replay of original bibliography extraction/unification at the old SHA.
- Passing unit tests does not establish accuracy over the entire corpus. Run the
  full test suite and a fresh, separately labeled corpus snapshot before accepting
  this revision for downstream M3.

- Unanchored bibliography records (no DOI/eprint) are considered **after** the
  identifier-anchored records. When a reference matches multiple compatible
  clusters, `BIB_UNIFY_AMBIGUOUS_MATCH` identifies its source version, and
  the entry is **kept separate** rather than arbitrarily rewriting its citation.
  The affected version is marked `partial`. This may increase BibTeX row counts
  and change the M3 (arxiv_id, citation_key) registry, so compare snapshots.
- `DEDUP_UNKNOWN_KIND` is detected at deduplication time, after hierarchy
  parsing. The final `version_status` is therefore changed to `partial`
  while the intermediate `ParsedDocument.status` object may remain `ok`.
  QA and exported reports must treat `version_status` as authoritative.
- Bibliography warnings routed through both publication and version are included
  only once in `PublicationResult.warnings`. In contrast, identical deduplication
  warning strings represent distinct events and must **not** be deduplicated.
  `publication_diagnostics.dedup_warning_counts` and QA
  `publication_deduplication.warning_occurrences` retain their frequencies.
- A version made `partial` by `BIB_UNIFY_KEY_MAPPING_CONFLICT`,
  `BIB_UNIFY_MISSING_KEY` or `BIB_UNIFY_AMBIGUOUS_MATCH` records
  `stage=bibliography_merge` and the specific warning code in `reason`,
  unless a more specific failure is already recorded.
- `BIB_UNIFY_AMBIGUOUS_MATCH` does **not** choose a cluster without a
  unique match. QA reports both the number of ambiguous-match events and
  the number/rate of processed publications with at least one such event.
  Retain this conservative policy until full-corpus counts and downstream
  key comparisons justify an alternative.
- Citation normalization uses the version's exact-first, casefold-if-unique
  resolver and preserves optional citation arguments. Pipeline QA and table
  validation both check the written keys against the exact canonical keys
  exported to `bibtex`. A case variant without a version-local mapping can
  produce a missing-key diagnostic.
- Citation mappings are applied once to raw content. The shared citation
  reader handles BibLaTeX multicite groups and excludes verbatim examples.
  CLI runs save unresolved conditional fragments under `conditional_review/`
  and link them from `processing_report.json`.
- Bibliography-merge diagnostics use explicit reason precedence:
  KEY_MAPPING_CONFLICT > MISSING_KEY > AMBIGUOUS_MATCH. A `partial` version
  without a more specific stage/reason falls back to `stage=parse` and the
  first diagnostic code. Hierarchy-originated warnings carry a
  `<arxiv_id>v<version> stage=hierarchy` prefix.
- The corpus `processing_report.json` keeps exact per-warning-code occurrence
  counts but only up to 20 sample messages per code per paper and 20
  bibliography reconciliation samples. `PublicationResult.warnings` remains
  complete in memory. `warning_total`, `warning_counts`, and
  `bibliography_reconciliation_count` are authoritative over sampled arrays.
  A peak-RSS benchmark is still necessary before a 20,000-paper CPU run.
- M1's preserve/convert branch keeps additional source assets (including
  style/class/bibliography/text files) and both original and converted assets.
  Figure binaries remain excluded. For file-size plots in the book, state
  whether the figure excludes binary figures, whether the numerator includes
  `original_assets` plus converted `source`, and whether unpacked sizes
  were measured; do **not** treat `unpacked_total_bytes=None` as zero.


## Follow-up parser audit: exact twins, warning previews, and runtime (2026-11-30)

- A bibliography reference without DOI/eprint is still **kept separate** when
  several different works match its metadata. However, if it has exactly one
  cluster containing the **identical normalized `_Sig`**, it reuses that
  cluster across versions. This prevents repeated C/C2/C3 duplicate entries,
  unnecessary key collisions, and inflated ambiguity counts. Never choose
  between multiple non-identical plausible works. Cross-version fixtures
  check both unchanged keys and a renamed C2.
- `normalize_citations` creates its casefold-unique resolver **lazily** after
  encountering an actual valid citation command. Non-citation paragraphs do
  not rebuild large key maps; the exact-first behavior stays unchanged.
  Performance gains still need an end-to-end timing comparison.
- The full per-version recovery categories are computed **before** warning
  sampling and stored as `warning_categories_by_version` in
  `processing_report.json`. `m1.src.tools.plan_recovery.categories`
  uses these values when present and retains support for older report files.
  Never infer a clean control from a truncated `warnings` preview.
- Dedup diagnostics for wrong/missing roots are classified as
  `DEDUP_INVALID_ROOT`, not `BIBLIOGRAPHY_WARNINGS`.
- A hierarchy-only partial reason has `stage=hierarchy` rather than the
  generic `stage=parse`. Hierarchy warnings carry version provenance.
- The preserve/convert M1 branch still requires size-metric validation:
  retained `original_assets` and converted sources are both accounted for
  when comparing storage sizes; `unpacked_total_bytes=None` means no
  measurement. No claim is made yet about peak RSS for a 20,000-paper run.
- Before merging, run `pytest -q m2/tests m1/tests/test_plan_recovery.py`
  and compare canonical keys of the M3 handoff papers across old/new snapshots.

## Lineage, HTTP provenance and normalization follow-up (2026-11-30)

- A unique exact-signature twin has priority over generic bibliography
  ambiguity. Otherwise a citation without DOI/eprint can reuse an
  identifierless predecessor **from another version** when the original
  citation key matches case-insensitively and the existing identifier- and
  content-compatibility checks still pass. This allows edited `raw` text or
  the addition/removal of a year while preventing C/C_2/C_3 duplicates.
  A renamed key *combined with changed raw metadata* remains ambiguous;
  without sufficient lineage evidence it stays a separate entry and is
  flagged for manual review. Never infer identity from the key alone.
- Dedup is a separate processing stage. If its authoritative
  `stats.version_status[v]` reports `failed`, the final QA row is marked
  `failed` with `reason=DEDUP_INVALID_ROOT`, even if the intermediate
  hierarchy parser returned `ok`. Invalid root-kind warnings also affect
  the owning version's partial diagnostics.
- A confirmed arXiv source download 404 (`NOT_FOUND`) retains a version
  record as `no_tex`, `reason=SOURCE_404`, and produces no invented
  hierarchy/content. This is distinct from `NO_TEX_SOURCE` (a successfully
  downloaded empty/PDF-only source). The original M1 manifest continues to
  record its actual failed HTTP download; no on-disk M1 history is rewritten.
- Semantic Scholar reference pacing is 1 second with `S2_API_KEY`, otherwise
  3 seconds. The shared HTTP throttle is marked at the end of requests and
  download attempts. Valid HTTP 429 Retry-After is honored up to a documented
  300-second ceiling; other exponential backoff remains capped at 30 seconds.
  This is a bounded policy, **not** a guarantee against further rate limits.
- Display-math delimiters and equivalent single-row, unaligned
  `align`/`gather` blocks normalize to `equation` or `equation*` according to
  their original numbering policy. Structured displays keep their alignment,
  row boundaries, number policy, labels and tags for Book and downstream export.
  The M2 statement gives `equation` as an example of a unified display format.
  The group applies a canonical wrapper where it preserves the display's
  meaning. For example, `$$x$$`, `\[x\]` and a `displaymath` block share the
  same unnumbered representation. A multiline `align` can number or suppress
  numbers on individual rows and align columns at `&`. Flattening its wrapper
  would change those semantics and could make exact deduplication merge
  distinct displays. The structured content is exported as an `equation`
  element with its environment and normalized whitespace. The supplied M2
  Q&A does not specify how these structured cases are graded.
- The hierarchy parser skips in-body `\\title{...}` metadata when forming
  paragraphs/sentences, while retaining the title in the document root.
- Do not freeze M3 citation keys or training labels until the lineage patch
  has been regression-tested and its M2 output compared against the existing
  2,020-paper handoff snapshot. Record key changes and their effects on label
  provenance before adopting a new M3 dataset.
- The uploaded M1 figures/size definitions and any public Pages output should
  be audited before publication. In particular, do not treat null unpacked
  byte measurements as zero or expose raw student identifiers in public
  report pages. Existing historical run identifiers should not be rewritten
  without an explicit migration plan.


### Follow-up review: HTTP, metadata, and M3 lineage

- The shared M1 HTTP layer records the end of a failed attempt with
  `throttle.mark()` **before** sleeping for retry backoff. It does not
  re-mark the retry in a `finally` block after the sleep, avoiding an extra
  full throttle interval. This applies to streamed source downloads as well
  as buffered requests; keep the fake-clock `503 → 200` regression tests.
- An HTTP `503` `Retry-After` now uses the same 300-second cap as `429`.
  Ordinary retry backoff and other statuses keep the 30-second cap.
- HTTP `404` for a source version may leave an M1 download manifest with
  `download_status=failed` and `error_code=NOT_FOUND` (preserving the
  transport record). Downstream gathering classifies unavailable TeX as
  `no_tex`, not an M2 parser failure. In the M1 Jupyter Book, report
  *source missing (404)* separately from other *download failures*; do not
  silently relabel or rewrite the original manifest.
- Metadata-only `\\keywords{...}` is excluded from hierarchy paragraphs
  and sentences. The root document title removes `\\thanks{...}` footnote
  content and turns explicit LaTeX `\\\\` line breaks into spaces; its
  normalized text still participates in `elements` deduplication.
- A citation-key resolver is created once for each parsed version, then
  shared by its normalized elements. Keep citation-key ambiguity conservative:
  an ambiguous case-folded key is never guessed.
- Different works retaining the same `original_key` must **not** be merged
  without title evidence. If both citation key and raw bibliography content
  change across versions and lineage is ambiguous, retain separate entries
  and flag them for M3 manual review. Never promote that ambiguous pair
  directly to an automatic ground-truth label.
- Preserve `equation` and `equation*` separately. If desirable, a
  numbering-insensitive math key may be **derived for exploratory dedup
  comparison only**, not substituted for the hierarchy's canonical content.
- Student IDs in historical run IDs/filenames are intentionally not renamed
  by this patch; before a public release, audit exposed filenames and
  `user_agent` strings and plan migration of any referenced run names.
- Running M1 reference processing concurrently with arXiv source downloading
  remains configuration-dependent. Avoid turning on cross-host parallelism
  globally without checking output dependencies, HTTP pacing and shared
  retry metrics.

### M1 extraction policy update for M2 input readiness

- M1 records skipped unsafe files and directories under `unsafe_entry_skipped`
  and `unsafe_directory_skipped` in `source_assets_audit.json`. Unsafe regular
  paths are skipped. A core link, sparse or special entry, or a core path
  collision, fails the version.
- The per-file defaults are 64 MiB for core assets and 8 MiB for optional
  assets, including candidate text. Core files take priority within the
  512 MiB staging budget, with package/style files ranked first among optional
  assets. Optional files dropped for size use
  `oversize_optional_asset`. Missing literal inputs can still produce M2
  diagnostics while the rest of the TeX is parsed.
- Use `python -m m1.src.tools.size_report <run_dir>` for Book. It reports
  skip inventory rows, distinct paths per version, affected versions, complete
  and excluded audits, and original versus derived sizes. See
  [the M1 reporting instructions](../../m1/docs/SOURCE_RECOVERY.md#jupyter-book-reporting).
- Keyword metadata environments embedded inside a sentence can cause a
  paragraph boundary in M2 hierarchy. This minor segmentation limitation
  is documented rather than silently altering sentence parsing.

The M2 CLI requires an overlay for selective recovery inputs by default.
`--allow-recovered-subset` enables a pilot and records the subset and known
missing versions in `qa_report.json`. M2 uses the recorded `resource_alias`
to resolve a converted `.bib.txt` when a nested TeX file refers to it from the
compilation root. An existing native `.bib` path keeps precedence.
