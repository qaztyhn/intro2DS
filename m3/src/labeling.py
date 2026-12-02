"""TV2 CLI. Run python -m m3.src.labeling --help from the repository root."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

import pyarrow as pa
import pyarrow.dataset as ds
from collections import Counter
import pyarrow.parquet as pq

from .contracts import MIN_AUTO_EVAL_LABELS, validate_min_auto_labels, auto_quota, make_table, validate_labels, validate_registry
from .labels import (
    META_FIELDS,
    AUTO_RULE_VERSION,
    audit_auto_rule,
    automatic_entry_audit,
    canonical_table,
    check_manual_quota,
    choose_auto_publications,
    select_auto_from_counts,
    selected_publication_batches,
    coverage_by_paper,
    label_automatically,
    load_manual_labels,
    normalize_publications,
    RULE_COLUMNS,
    write_labeling_packet,
)
from .splits import split_publications
from .provenance import git_commit, git_dirty, matching_snapshot, verify_m2_snapshot


def file_checksums(paths):
    result = {}
    for path in paths:
        with path.open("rb") as stream:
            result[str(path.resolve())] = hashlib.file_digest(
                stream, "sha256"
            ).hexdigest()
    return result


def _check_pairing_manifest(path, source, checksums, *, allow_unverified_snapshot):
    """Reject known masked inputs and verify the pairing checksum when supplied."""
    manifest = json.loads(path.read_text(encoding="utf-8"))
    fraction = manifest.get("mask_fraction")
    if not isinstance(fraction, (int, float)) or isinstance(fraction, bool) or fraction != 0:
        raise ValueError(f"[pairing manifest] expected mask_fraction=0, got {fraction!r}")
    if manifest.get("rule") != AUTO_RULE_VERSION:
        raise ValueError(f"[pairing manifest] expected rule={AUTO_RULE_VERSION}; rerun pairing "
                         "and review labels because older or unknown rule features cannot be reused")
    for name, section in (("pairs.parquet", "output_sha256"),
                          ("queries.parquet", "catalog_sha256"),
                          ("crawl_status.parquet", "catalog_sha256")):
        local = source / name
        expected = manifest.get(section, {}).get(name)
        if not expected or checksums[str(local.resolve())] != expected:
            raise ValueError(f"[pairing manifest] missing or mismatched {name} checksum")
    if manifest.get("inputs_unchanged_during_run") is False:
        raise ValueError("[pairing manifest] inputs changed during pairing")
    verified = manifest.get("snapshot_verified_against_tv2")
    if verified is not None and type(verified) is not bool:
        raise ValueError("[pairing manifest] invalid snapshot_verified_against_tv2")
    if verified is True:
        try:
            verify_m2_snapshot(manifest)
        except ValueError:
            if not allow_unverified_snapshot:
                raise
            # Older manifests verified only BibTeX. An explicit override permits
            # diagnosis, but cannot confer verification on missing M2 evidence.
            manifest["snapshot_verified_against_tv2"] = verified = False
    if verified is not True and not allow_unverified_snapshot:
        raise ValueError("[pairing manifest] expected snapshot_verified_against_tv2=true; "
                         "use --allow-unverified-snapshot for a provisional run")
    return manifest


def run_labeling(*, input_dir, manual_csvs, output_dir, seed=2026, bibtex=None, auto_strategy=None,
                 pairing_manifest=None, allow_no_manifest=False, allow_unverified_snapshot=False,
                 min_auto_eval_labels=MIN_AUTO_EVAL_LABELS):
    """Write one atomic, independently inspectable TV2 run from TV1's tables."""
    if bibtex is None:
        raise ValueError("[bibtex] BibTeX snapshot required for labeling; supply bibtex=... "
                         "or --bibtex with the snapshot used to create the labeling packet")
    validate_min_auto_labels(min_auto_eval_labels)
    source, output = Path(input_dir), Path(output_dir)
    if os.path.lexists(output):
        raise FileExistsError(output)
    manifest_path = Path(pairing_manifest) if pairing_manifest is not None else source / "manifest.json"
    manifest_verified = manifest_path.is_file()
    pairing_info = None
    if not manifest_verified and (pairing_manifest is not None or not allow_no_manifest):
        raise FileNotFoundError(f"[pairing manifest] missing {manifest_path}; supply the original manifest "
                                "or explicitly use --allow-no-manifest for an unverified diagnostic run")
    names = (
        "assignments",
        "manual_publications",
        "auto_publications",
        "queries",
        "pairs",
        "crawl_status",
    )
    if auto_strategy is not None:
        if auto_strategy not in ("random", "match_rate"):
            raise ValueError(f"Unknown auto selection strategy {auto_strategy!r}")
        names = tuple(n for n in names if n != "auto_publications")
    manual_csvs = list(map(Path, manual_csvs))
    paths = [source / f"{name}.parquet" for name in names] + manual_csvs
    bibtex = Path(bibtex)
    bibtex_files = sorted(bibtex.rglob("*.parquet")) if bibtex.is_dir() else [bibtex]
    if not bibtex_files:
        raise FileNotFoundError(f"No Parquet under {bibtex}")
    paths.extend(bibtex_files)
    if manifest_verified:
        paths.append(manifest_path)
    checksums = file_checksums(paths)
    bibtex_snapshot_verified = False
    if manifest_verified:
        pairing_info = _check_pairing_manifest(manifest_path, source, checksums,
                                               allow_unverified_snapshot=allow_unverified_snapshot)
        expected = pairing_info.get("bibtex_sha256")
        actual = {p.relative_to(bibtex).as_posix() if bibtex.is_dir() else p.name:
                  checksums[str(p.resolve())] for p in bibtex_files}
        # A single Parquet file can be renamed when copied.
        matches = (actual == expected if bibtex.is_dir() else
                   isinstance(expected, dict) and list(actual.values()) == list(expected.values()))
        if not matches:
            raise ValueError("[pairing manifest] missing or mismatched BibTeX snapshot checksum")
        bibtex_snapshot_verified = True

    # Check schema before loading the potentially large table.
    schema = pq.ParquetFile(source / "pairs.parquet").schema_arrow
    if "auto_id_match" not in schema.names or not pa.types.is_boolean(schema.field("auto_id_match").type):
        raise ValueError("[pairs] missing or invalid auto_id_match; rerun pairing with --mask-fraction 0")
    missing_rule_columns = RULE_COLUMNS - set(schema.names)
    if missing_rule_columns:
        raise ValueError(f"[pairs] missing {AUTO_RULE_VERSION} columns {sorted(missing_rule_columns)}; rerun TV1 pairing")
    summary_path = manifest_path.parent / "pairing_report.csv"
    use_summary = (auto_strategy == "match_rate" and pairing_info is not None
                   and pairing_info.get("rule") == AUTO_RULE_VERSION
                   and summary_path.is_file())
    if use_summary:
        expected = pairing_info.get("output_sha256", {}).get("pairing_report.csv")
        checksums.update(file_checksums([summary_path]))
        if not expected or checksums[str(summary_path.resolve())] != expected:
            raise ValueError("[pairing manifest] mismatched pairing_report.csv checksum")
        paths.append(summary_path)
    tables = {
        name: canonical_table(name, pq.read_table(source / f"{name}.parquet"))
        for name in names if not (use_summary and name == "pairs")
    }
    assignments, manual = tables["assignments"], tables["manual_publications"]
    if not len(assignments):
        raise ValueError("[assignments] empty publication registry")
    if use_summary:
        totals = Counter(tables["queries"]["arxiv_id"].to_pylist())
        crawl = {r["arxiv_id"]: r for r in tables["crawl_status"].to_pylist()}
        hits, eligible = {}, set()
        with summary_path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                a = row["arxiv_id"]
                if a in hits or a not in crawl:
                    raise ValueError(f"[pairing report] duplicate or unknown publication {a}")
                n, c, h = (int(row[k]) for k in ("bibtex_count", "candidate_count", "rule_matched_entries"))
                is_eligible = row["eligible"] == "True"
                pair_count = int(row["pair_count"])
                if row.get("reason", "").startswith("error:") and not is_eligible:
                    if pair_count or h:
                        raise ValueError(f"[pairing report] inconsistent counts for {a}")
                    hits[a] = 0
                    continue
                if (n != totals[a] or c != crawl[a]["candidate_count"] or not 0 <= h <= n
                        or (is_eligible and pair_count != n*c) or row["crawl_status"] != crawl[a]["status"]):
                    raise ValueError(f"[pairing report] inconsistent counts for {a}")
                hits[a] = h
                if is_eligible and n and c and crawl[a]["status"] in {"ok", "empty"}:
                    eligible.add(a)
        selection = []
        manual_ids = set(manual["arxiv_id"].to_pylist())
        owners = assignments.to_pylist()
        for member in sorted({r["member_id"] for r in owners}):
            own = {r["arxiv_id"] for r in owners if r["member_id"] == member}
            pool = own - manual_ids
            if missing := pool - hits.keys():
                raise ValueError(f"[pairing report] missing {len(missing)} assigned publications for {member}; "
                                 "match_rate needs a report for the full assigned auto-eligible search range")
            candidates = sorted(pool & eligible)
            count = max(2, auto_quota(len(own), len(own & manual_ids)))
            if len(candidates) < count:
                raise ValueError(f"[quota] {member}: need {count}, eligible {len(candidates)}")
            selection.extend(dict(arxiv_id=a, member_id=member) for a in
                             select_auto_from_counts(candidates, totals, hits, count, min_eval_papers=2,
                                                     min_auto_labels=min_auto_eval_labels))
        tables["auto_publications"] = make_table("auto_publications", selection)
        selected = sorted(manual_ids | {r["arxiv_id"] for r in selection})
        dataset = ds.dataset(source / "pairs.parquet", format="parquet")
        tables["pairs"] = canonical_table("pairs", pa.Table.from_batches(
            selected_publication_batches(dataset, selected), schema=dataset.schema))
    context = {n: tables[n] for n in ("queries", "pairs", "crawl_status")}
    metadata = {}
    manual_labels = load_manual_labels(
        manual_csvs, **context, assignments=assignments, manual_publications=manual, metadata=metadata,
        bibtex=pq.read_table(bibtex_files, columns=["arxiv_id", "citation_key", "title"])
    )
    if auto_strategy is None or use_summary:
        auto = tables["auto_publications"]
    else:
        selection = []
        for member in sorted(set(assignments["member_id"].to_pylist())):
            assigned = [a for a, m in zip(assignments["arxiv_id"].to_pylist(), assignments["member_id"].to_pylist())
                        if m == member]
            selected_ids = choose_auto_publications(
                **context, assigned_publication_ids=assigned, manual_labels=manual_labels,
                manual_publications=manual, fraction=0.10, seed=seed, strategy=auto_strategy, min_papers=2,
                min_auto_labels=min_auto_eval_labels)
            selection.extend(dict(arxiv_id=a, member_id=member) for a in selected_ids)
        auto = make_table("auto_publications", selection)
    validate_registry(assignments, manual, auto)
    auto_labels = label_automatically(
        **context,
        publication_ids=auto["arxiv_id"].to_pylist(),
        assignments=assignments,
        manual_publications=manual,
    )
    if use_summary:
        actual_hits = Counter(auto_labels["arxiv_id"].to_pylist())
        for a in auto["arxiv_id"].to_pylist():
            if actual_hits[a] != hits[a]:
                raise ValueError(f"[pairing report] rule count mismatch for selected publication {a}")
    labels = pa.concat_tables([manual_labels, auto_labels]).sort_by(
        [("arxiv_id", "ascending"), ("citation_key", "ascending")]
    )
    validate_labels(
        labels, tables["pairs"], tables["crawl_status"], assignments, manual, auto
    )
    quota = {}
    for member in sorted(set(assignments["member_id"].to_pylist())):
        own = make_table(
            "assignments",
            [r for r in assignments.to_pylist() if r["member_id"] == member],
        )
        registry = make_table(
            "manual_publications",
            [r for r in manual.to_pylist() if r["member_id"] == member],
        )
        member_labels = make_table(
            "labels", [r for r in manual_labels.to_pylist() if r["member_id"] == member]
        )
        try:
            quota[member] = dict(
                passed=True, **check_manual_quota(member_labels, registry, own)[member]
            )
        except ValueError as exc:
            quota[member] = dict(passed=False, error=str(exc))
        quota[member]["by_difficulty"] = {
            level or "unspecified": sum(m["difficulty"] == level and m["member_id"] == member for m in metadata.values())
            for level in ("easy", "hard", "")}
        required_auto = max(2, auto_quota(len(own), len(registry)))
        member_auto = {
            r["arxiv_id"] for r in auto.to_pylist() if r["member_id"] == member
        }
        actual_auto = len(member_auto)
        query_papers = set(tables["queries"]["arxiv_id"].to_pylist())
        candidate_papers = set(tables["pairs"]["arxiv_id"].to_pylist())
        ineligible = sorted(member_auto - (query_papers & candidate_papers))
        quota[member].update(
            required_auto_papers=required_auto,
            auto_papers=actual_auto,
            ineligible_auto_papers=ineligible,
        )
        if ineligible:
            quota[member]["passed"] = False
        if actual_auto < required_auto:
            quota[member]["passed"] = False
            quota[member][
                "auto_error"
            ] = f"Need {required_auto} auto papers, got {actual_auto}"
    split_error = None
    splits = None
    if all(r["passed"] for r in quota.values()):
        try:
            splits = split_publications(
                manual_labels=manual_labels,
                auto_labels=auto_labels,
                owners=assignments,
                manual_publications=manual,
                auto_publications=auto,
                seed=seed,
                min_auto_labels=min_auto_eval_labels,
            )
        except ValueError as exc:
            split_error = str(exc)
    else:
        split_error = "Quota or eligibility incomplete. See quota_report.json before final splits."
    report = audit_auto_rule(
        **context, manual_labels=manual_labels, assignments=assignments
    )
    selected = manual["arxiv_id"].to_pylist() + auto["arxiv_id"].to_pylist()
    coverage = coverage_by_paper(
        queries=tables["queries"], labels=labels, publication_ids=selected
    )
    auto_audit = automatic_entry_audit(queries=tables['queries'], pairs=tables['pairs'],
                                       auto_labels=auto_labels, publication_ids=auto['arxiv_id'].to_pylist())
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".labeling-", dir=output.parent))
    try:
        pq.write_table(labels, staging / "labels.parquet")
        # Preserve membership independently of positive matches, including zero-label papers.
        pq.write_table(manual, staging / "manual_publications.parquet")
        pq.write_table(auto, staging / "auto_publications.parquet")
        with (staging / "auto_entry_audit.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["arxiv_id", "citation_key", "candidate_count",
                                                        "status", "groundtruth_arxiv_id"])
            writer.writeheader()
            writer.writerows(auto_audit)
        with (staging / "label_meta.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["arxiv_id", "citation_key", "member_id", *META_FIELDS])
            writer.writeheader()
            writer.writerows(metadata[key] for key in sorted(metadata))
        if splits is not None:
            pq.write_table(splits, staging / "splits.parquet")
        for filename, data in (
            ("auto_rule_report.json", report),
            ("quota_report.json", quota),
        ):
            (staging / filename).write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        with (staging / "coverage_by_paper.csv").open(
            "w", newline="", encoding="utf-8"
        ) as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "arxiv_id",
                    "entries",
                    "labeled_entries",
                    "unlabeled_entries",
                    "coverage",
                ],
            )
            writer.writeheader()
            writer.writerows(coverage)
        if checksums != file_checksums(paths):
            raise ValueError("Input files changed during labeling")
        manifest = dict(
            run_id=output.name,
            min_auto_eval_labels=min_auto_eval_labels,
            seed=seed,
            commit=git_commit(),
            rule=AUTO_RULE_VERSION,
            pairing_manifest_verified=manifest_verified,
            matching_snapshot=(matching_snapshot(pairing_info, checksums[str(manifest_path.resolve())])
                               if manifest_verified else None),
            pairs_checksum_verified=manifest_verified,
            bibtex_snapshot_verified=bibtex_snapshot_verified,
            # The runner always uses strict import, including diagnostic runs.
            manual_fingerprints_verified=True,
            snapshot_verified_against_tv2=(pairing_info or {}).get("snapshot_verified_against_tv2"),
            snapshot_verification_override_used=(manifest_verified and
                pairing_info.get("snapshot_verified_against_tv2") is not True),
            allow_no_manifest=bool(allow_no_manifest),
            pairing_manifest_override_used=not manifest_verified,
            labels=len(labels),
            auto_entry_audit={"entries": len(auto_audit), **{
                status: sum(row['status'] == status for row in auto_audit)
                for status in ('matched', 'abstained', 'no_candidates')}},
            selected_papers=len(selected),
            auto_strategy=auto_strategy or "registered",
            match_rate_selection_from_verified_report=use_summary,
            manual_publications=manual.to_pylist(),
            auto_publications=auto.to_pylist(),
            complete=splits is not None,
            git_dirty=git_dirty(),
            output_sha256={
                Path(k).name: v
                for k, v in file_checksums(sorted(staging.iterdir())).items()
            },
            split_error=split_error,
            input_sha256=checksums,
            input_table_sha256={f"{name}.parquet": checksums[str((source / f"{name}.parquet").resolve())]
                                for name in names},
        )
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        # Rename into a new destination; replacing an existing directory fails on Windows.
        if os.path.lexists(output):
            raise FileExistsError(output)
        os.rename(staging, output)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    packet = sub.add_parser("packet")
    packet.add_argument("--bibtex", required=True, type=Path)
    packet.add_argument("--references", required=True, type=Path)
    packet.add_argument("--ids-file", required=True, type=Path)
    packet.add_argument("--output-dir", required=True, type=Path)
    run = sub.add_parser("run")
    run.add_argument("--input-dir", required=True, type=Path)
    run.add_argument("--manual-csv", nargs="*", default=[])
    run.add_argument("--output-dir", required=True, type=Path)
    run.add_argument("--auto-strategy", choices=("random", "match_rate"))
    run.add_argument("--bibtex", required=True, type=Path,
                     help="BibTeX snapshot used for the manual labeling packet")
    run.add_argument("--pairing-manifest", type=Path, help="Original unmasked pairing manifest (if separate)")
    run.add_argument("--allow-unverified-snapshot", action="store_true",
                     help="Allow a provisional BibTeX snapshot in a checksum-verified pairing manifest")
    run.add_argument("--allow-no-manifest", action="store_true", help="Explicitly permit missing manifest; provenance unverified")
    run.add_argument("--min-auto-eval-labels", type=int, default=MIN_AUTO_EVAL_LABELS)
    run.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args(argv)
    if args.command == "packet":
        ids = normalize_publications(
            args.ids_file.read_text(encoding="utf-8-sig").split()
        )
        write_labeling_packet(
            bibtex=pq.read_table(args.bibtex),
            references=pq.read_table(args.references),
            publication_ids=ids,
            output_dir=args.output_dir,
        )
        return 0
    result = run_labeling(
        input_dir=args.input_dir,
        manual_csvs=args.manual_csv,
        output_dir=args.output_dir,
        seed=args.seed, bibtex=args.bibtex, auto_strategy=args.auto_strategy, pairing_manifest=args.pairing_manifest,
        allow_unverified_snapshot=args.allow_unverified_snapshot,
        allow_no_manifest=args.allow_no_manifest, min_auto_eval_labels=args.min_auto_eval_labels,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
