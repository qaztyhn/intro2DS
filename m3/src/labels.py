"""Offline TV2 labeling tools using the shared M3 v6 contract."""

from __future__ import annotations

import csv
import math
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds

from .fingerprint import title_fingerprint, legacy_title_fingerprint
from .contracts import (
    KEYS,
    MIN_AUTO_EVAL_LABELS,
    validate_min_auto_labels,
    column_rows,
    USABLE_CRAWL,
    auto_quota,
    make_table,
    normalize_arxiv_id,
    check_manual_quota as contract_quota,
    validate_registry,
    validate_table,
)

RULE_COLUMNS = frozenset({
    'auto_author_signal', 'auto_title_exact_match',
    'auto_id_conflict', 'auto_multiple_ids',
    'auto_id_match', 'auto_id_metadata_conflict',
    'auto_id_full_author_conflict', 'auto_year_diff',
    'auto_ref_year_from_id',
    'auto_entry_year_missing', 'auto_author_pair_count',
    'auto_first_author_compatible',
})


META_FIELDS = ("difficulty", "reason", "evidence_url", "assisted_by")
AUTO_RULE_VERSION = "auto_rule_v7"


def fingerprint_index(table):
    index = {}
    for paper, key, title in zip(*(table[col].to_pylist() for col in ("arxiv_id", "citation_key", "title"))):
        entry = normalize_arxiv_id(paper), key
        if entry[0] is None or entry in index:
            raise ValueError(f"[bibtex] invalid or duplicate key {entry}")
        index[entry] = {title_fingerprint(title), legacy_title_fingerprint(title)}
    return index


def canonical_table(name, table):
    """Normalize join IDs and validate after normalization to catch collisions."""
    validate_table(name, table)
    result = table
    if "member_id" in table.column_names:
        for paper, member in column_rows(table, ["arxiv_id", "member_id"]):
            if not (member or "").strip():
                raise ValueError(f"[{name}] empty member_id for {paper}")
    for name_id in ("arxiv_id", "ref_arxiv_id", "groundtruth_arxiv_id"):
        if name_id not in table.column_names:
            continue
        raw = table[name_id]
        canonical = {v: normalize_arxiv_id(v) for v in raw.unique().to_pylist()}
        for value, normalized in canonical.items():
            if normalized is None:
                raise ValueError(f"[{name}] invalid {name_id}: {value!r}")
        if any(value != normalized for value, normalized in canonical.items()):
            idx = table.schema.get_field_index(name_id)
            values = pa.array((canonical[v] for v in raw.to_pylist()), type=raw.type)
            result = result.set_column(idx, table.schema.field(idx), values)
    if result is not table:
        validate_table(name, result)
    return result


def normalize_publications(values):
    ids = [normalize_arxiv_id(value) for value in values]
    if None in ids or len(ids) != len(set(ids)):
        raise ValueError("[publications] invalid or duplicate ID")
    return sorted(ids)


def selected_publication_batches(dataset, selected):
    """Map stored IDs to the canonical split before applying the Parquet filter."""
    stored = set()
    for batch in dataset.to_batches(columns=["arxiv_id"], batch_size=32768):
        stored.update(batch.column(0).unique().to_pylist())
    wanted = set(selected)
    raw_ids = [a for a in stored if normalize_arxiv_id(a) in wanted]
    return dataset.to_batches(filter=ds.field("arxiv_id").isin(pa.array(raw_ids, type=pa.string())),
                              batch_size=32768)


def _sorted_table(name, rows):
    return make_table(
        name, sorted(rows, key=lambda row: tuple(row[k] for k in KEYS[name]))
    )


def _context(queries, pairs, crawl_status):
    queries = canonical_table("queries", queries)
    pairs = canonical_table("pairs", pairs)
    crawl_status = canonical_table("crawl_status", crawl_status)
    keys = set(
        zip(queries["arxiv_id"].to_pylist(), queries["citation_key"].to_pylist())
    )
    for key in column_rows(pairs, KEYS["queries"]):
        if key not in keys:
            raise ValueError(f"[pairs] unknown query {key}")
    usable = {
        r["arxiv_id"] for r in crawl_status.to_pylist() if r["status"] in USABLE_CRAWL
    }
    return keys, pairs, usable


def _check_candidate_matrix(keys, pairs, crawl_status, selected):
    """Require the complete query x candidate matrix for the selected papers.

    A missing rival can turn an ambiguous rule match into a false positive.
    The catalog's candidate_count is independent of the supplied pairs, so an
    omitted query or whole candidate cannot masquerade as an abstention. Other
    papers may be absent when match-rate selection loaded only its chosen pool.
    """
    selected = set(selected)
    if not selected:
        return
    status = {row["arxiv_id"]: row for row in canonical_table("crawl_status", crawl_status).to_pylist()}
    counts, refs = Counter(), defaultdict(set)
    for paper, key, ref in column_rows(pairs, KEYS["pairs"]):
        if paper in selected:
            counts[paper, key] += 1
            refs[paper].add(ref)
    for paper in sorted(selected):
        row = status.get(paper)
        expected = row["candidate_count"] if row is not None else None
        if (expected is None or expected < 0 or len(refs[paper]) != expected
                or row["status"] == "empty" and expected != 0):
            raise ValueError(f"[pairs] {paper}: incomplete candidate matrix; "
                             f"{len(refs[paper])} distinct references, crawl candidate_count={expected}")
    for paper, key in sorted(keys):
        if paper in selected and counts[paper, key] != status[paper]["candidate_count"]:
            raise ValueError(f"[pairs] {(paper, key)}: incomplete candidate matrix; "
                             f"{counts[paper, key]} rows, expected {status[paper]['candidate_count']}")


@dataclass(frozen=True)
class LabelingPacket:
    entries_path: Path
    candidates_path: Path


def write_labeling_packet(*, bibtex, references, publication_ids, output_dir):
    bibtex = canonical_table("bibtex", bibtex)
    references = canonical_table("references", references)
    selected = set(normalize_publications(publication_ids))
    known = set(bibtex["arxiv_id"].to_pylist())
    if selected - known:
        raise ValueError(
            f"[bibtex] missing selected publications: {sorted(selected - known)}"
        )
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=False)
    entries = [
        "arxiv_id",
        "citation_key",
        "title",
        "title_fingerprint",
        *META_FIELDS,
        "authors",
        "year",
        "doi",
        "url",
        "groundtruth_arxiv_id",
        "member_id",
    ]
    candidates = [
        "arxiv_id",
        "ref_arxiv_id",
        "ref_title",
        "ref_authors",
        "ref_submission_date",
    ]
    for filename, table, columns, keys in (
        ("entries.csv", bibtex, entries, KEYS["bibtex"]),
        ("candidates.csv", references, candidates, KEYS["references"]),
    ):
        with (output / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            rows = sorted(table.to_pylist(), key=lambda r: tuple(r[k] for k in keys))
            for row in rows:
                if row["arxiv_id"] in selected:
                    if filename == "entries.csv":
                        row["title_fingerprint"] = title_fingerprint(row["title"])
                    writer.writerow(row)
    return LabelingPacket(output / "entries.csv", output / "candidates.csv")


def load_manual_labels(
    csv_paths,
    *,
    queries,
    pairs,
    crawl_status,
    assignments=None,
    manual_publications=None,
    bibtex=None,
    metadata=None,
    allow_legacy_without_bibtex=False,
):
    """Import reviewed labels with title verification against their BibTeX.

    The explicit legacy escape hatch only accepts fingerprint-free CSVs. It is
    unavailable in the labeling runner and cannot bypass packet fingerprints.
    """
    if bibtex is None and allow_legacy_without_bibtex is not True:
        raise ValueError("[bibtex] BibTeX snapshot required for manual-label import; supply bibtex "
                         "or explicitly set allow_legacy_without_bibtex=True for fingerprint-free legacy CSVs")
    keys, pairs, usable = _context(queries, pairs, crawl_status)
    candidates = set(column_rows(pairs, KEYS["pairs"]))
    fingerprints = fingerprint_index(bibtex) if bibtex is not None else {}
    meta_rows = {}
    rows = {}
    for path in csv_paths:
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            required = {"arxiv_id", "citation_key", "groundtruth_arxiv_id", "member_id"}
            if not required <= set(reader.fieldnames or []):
                raise ValueError(f"[labels] {path}: missing columns {sorted(required)}")
            for raw in reader:
                fingerprint = (raw.get("title_fingerprint") or "").strip()
                if bibtex is None and fingerprint:
                    raise ValueError(f"[bibtex] {path}: legacy import cannot verify title_fingerprint; "
                                     "supply the BibTeX snapshot used to create the labeling packet")
                truth = (raw["groundtruth_arxiv_id"] or "").strip()
                member = (raw["member_id"] or "").strip()
                # Unreviewed rows do not enter ground truth, even if their old fingerprint is stale.
                if not truth and not member:
                    continue
                key = normalize_arxiv_id(raw["arxiv_id"]), raw["citation_key"]
                if fingerprint and fingerprint not in fingerprints.get(key, set()):
                    raise ValueError(f"[bibtex] {key}: mismatched title_fingerprint or entry missing from supplied BibTeX")
                if bibtex is not None and not fingerprint:
                    raise ValueError(f"[bibtex] {key}: title_fingerprint required for reviewed label")
                info = {f: (raw.get(f) or "").strip() for f in META_FIELDS}
                if info["difficulty"] not in ("", "easy", "hard"):
                    raise ValueError(f"[labels] {key}: invalid difficulty")
                target = normalize_arxiv_id(truth)
                if not member or target is None:
                    raise ValueError(
                        f"[labels] {key}: both label fields must be filled"
                    )
                if key not in keys or (*key, target) not in candidates:
                    raise ValueError(
                        f"[labels] {key}: target {truth!r} is not a candidate"
                    )
                if key[0] not in usable:
                    raise ValueError(f"[labels] {key}: unusable crawl")
                row = dict(
                    arxiv_id=key[0],
                    citation_key=key[1],
                    groundtruth_arxiv_id=target,
                    label_source="manual",
                    member_id=member,
                )
                if key in rows and rows[key] != row:
                    raise ValueError(f"[labels] conflicting labels for {key}")
                meta = dict(arxiv_id=key[0], citation_key=key[1], member_id=member, **info)
                if key in meta_rows and meta_rows[key] != meta:
                    raise ValueError(f"[labels] conflicting metadata for {key}")
                meta_rows[key] = meta
                rows[key] = row
    result = _sorted_table("labels", list(rows.values()))
    if (assignments is None) != (manual_publications is None):
        raise ValueError("[labels] supply assignments and manual_publications together")
    if assignments is not None:
        owners = canonical_table("assignments", assignments)
        manual = canonical_table("manual_publications", manual_publications)
        validate_registry(owners, manual, make_table("auto_publications", []))
        allowed = {(r["arxiv_id"], r["member_id"]) for r in manual.to_pylist()}
        for row in result.to_pylist():
            if (row["arxiv_id"], row["member_id"]) not in allowed:
                raise ValueError(
                    f"[labels] unregistered manual owner: {row['arxiv_id']}"
                )
    _check_candidate_matrix(keys, pairs, crawl_status, result["arxiv_id"].to_pylist())
    if metadata is not None:
        metadata.update(meta_rows)
    return result


def check_manual_quota(
    labels, manual, assignments, *, manual_papers=5, min_pairs=20, min_total=100
):
    labels = canonical_table("labels", labels)
    manual = canonical_table("manual_publications", manual)
    assignments = canonical_table("assignments", assignments)
    return contract_quota(
        labels,
        manual,
        assignments,
        manual_papers=manual_papers,
        min_pairs=min_pairs,
        min_total=min_total,
    )


def _wilson_lower(hits, total):
    """Conservative estimate of match rate (95% Wilson lower bound)."""
    if not total:
        return 0.0
    z = 1.959963984540054
    p = hits / total
    return (p + z*z/(2*total) - z*math.sqrt(p*(1-p)/total + z*z/(4*total*total))) / (1 + z*z/total)


def select_auto_from_counts(eligible, totals, hits, count, *, min_eval_papers=0,
                            min_auto_labels=MIN_AUTO_EVAL_LABELS):
    """Reserve evaluation-quality papers, rank by conservative rate, keep quota."""
    validate_min_auto_labels(min_auto_labels)
    ready = [p for p in eligible if hits.get(p, 0) >= min_auto_labels]
    if len(ready) < min_eval_papers:
        raise ValueError(f"[auto selection] need {min_eval_papers} papers with >= {min_auto_labels} "
                         f"matches, got {len(ready)}, missing {min_eval_papers-len(ready)}")
    return sorted(eligible, key=lambda p: (
        hits.get(p, 0) < min_auto_labels,
        -_wilson_lower(hits.get(p, 0), totals[p]), -hits.get(p, 0), p))[:count]


def choose_auto_publications(
    *,
    assigned_publication_ids,
    manual_labels,
    queries,
    crawl_status,
    pairs,
    fraction,
    seed,
    manual_publications,
    strategy="random",
    min_papers=0,
    min_auto_labels=MIN_AUTO_EVAL_LABELS,
):
    validate_min_auto_labels(min_auto_labels)
    assigned = set(normalize_publications(assigned_publication_ids))
    manual = canonical_table("manual_publications", manual_publications)
    labels = canonical_table("labels", manual_labels)
    registered = set(manual["arxiv_id"].to_pylist())
    if any(r["label_source"] != "manual" for r in labels.to_pylist()):
        raise ValueError("[labels] manual_labels contains auto labels")
    if not set(labels["arxiv_id"].to_pylist()) <= registered:
        raise ValueError("[labels] manual labels outside registry")
    if not math.isfinite(fraction) or not 0 <= fraction <= 1:
        raise ValueError("[quota] fraction must be in [0, 1]")
    keys, pairs, usable = _context(queries, pairs, crawl_status)
    candidates = set(pairs["arxiv_id"].to_pylist())
    eligible = sorted(
        (assigned - registered) & {a for a, _ in keys} & usable & candidates
    )
    _check_candidate_matrix(keys, pairs, crawl_status, eligible)
    count = max(min_papers, auto_quota(len(assigned), len(assigned & registered), fraction))
    if len(eligible) < count:
        raise ValueError(
            f"[quota] need {count}, eligible {len(eligible)}, missing {count-len(eligible)}"
        )
    if strategy == "random":
        return sorted(random.Random(seed).sample(eligible, count))
    if strategy != "match_rate":
        raise ValueError(f"Unknown auto selection strategy {strategy!r}")
    totals = Counter(paper for paper, _ in keys)
    hits = Counter(paper for paper, _, _ in _rule_matches(pairs, set(eligible), title_threshold=0.95))
    return select_auto_from_counts(eligible, totals, hits, count, min_eval_papers=min_papers,
                                   min_auto_labels=min_auto_labels)


def _apply_rule(*, queries, pairs, crawl_status, selected, owners, title_threshold):
    keys, pairs, usable = _context(queries, pairs, crawl_status)
    if not math.isfinite(title_threshold) or not 0 <= title_threshold <= 1:
        raise ValueError("[labels] invalid title_threshold")
    if set(selected) - usable:
        raise ValueError(f"[labels] unusable crawl: {sorted(set(selected)-usable)}")
    if set(selected) - owners.keys():
        raise ValueError("[assignments] selected publication has no owner")
    _check_candidate_matrix(keys, pairs, crawl_status, selected)
    result = [dict(arxiv_id=paper, citation_key=key, groundtruth_arxiv_id=target,
                   label_source="auto", member_id=owners[paper])
              for paper, key, target in _rule_matches(pairs, selected, title_threshold)]
    return _sorted_table("labels", result)


def _rule_matches(pairs, selected, title_threshold):
    """Yield the same unique matches for labeling and match-rate selection."""
    required = RULE_COLUMNS | {"title_similarity", "year_diff"}
    if not required <= set(pairs.column_names):
        raise ValueError(f"[pairs] missing auto rule features {sorted(required - set(pairs.column_names))}; rerun unmasked pairing")
    if not pa.types.is_boolean(pairs.schema.field("auto_id_match").type):
        raise ValueError("[pairs] auto_id_match must be boolean")
    groups = defaultdict(list)
    rule_columns = required
    columns = [*KEYS["pairs"], *sorted(rule_columns.intersection(pairs.column_names))]
    for values in column_rows(pairs, columns):
        paper, key = values[:2]
        if paper in selected:
            groups[paper, key].append(dict(zip(columns[2:], values[2:])))
    for (paper, key), candidates in sorted(groups.items()):
        if any(r.get('auto_multiple_ids') is True for r in candidates):
            continue
        has_explicit_id = any(r.get('auto_id_match') is True
                              or r.get('auto_id_conflict') is True for r in candidates)
        rejected_id_refs = set()
        matches = [r for r in candidates if r['auto_id_match'] is True]
        # Multiple exact ID hits remain ambiguous, even if text favors one.
        if len(matches) > 1:
            continue
        if matches:
            hit = matches[0]
            similarity = hit.get('title_similarity')
            title_supported = (hit.get('auto_title_exact_match') is True
                               or similarity is not None and
                               (similarity >= title_threshold
                                or similarity >= 0.80
                                and (hit.get('auto_author_pair_count') or 0) >= 2))
            if (not title_supported or hit.get('auto_id_metadata_conflict') is True
                    or hit.get('auto_id_full_author_conflict') is True):
                rejected_id_refs.add(hit['ref_arxiv_id'])
                matches = []
        if not matches:
            # Treat an unsupported ID as untrusted. Never reconsider the
            # rejected candidate through the weaker metadata route. With an
            # explicit ID, fallback requires an exact normalized title.
            metadata_candidates = [r for r in candidates
                                   if r['ref_arxiv_id'] not in rejected_id_refs]
            exact = [r for r in metadata_candidates if r['auto_title_exact_match'] is True]
            if exact:
                matches = [r for r in exact if
                           (r.get('auto_year_diff', r['year_diff']) is not None
                            and r.get('auto_year_diff', r['year_diff']) <= 2
                            and r.get('auto_author_signal') in
                                ('first', 'coauthors', 'etal', 'organization'))
                           or (r.get('auto_entry_year_missing') is True
                               and r.get('auto_author_signal') in ('first', 'coauthors')
                               and (r.get('auto_author_pair_count') or 0) >= 2)]
            elif not has_explicit_id:
                matches = [r for r in metadata_candidates
                           if r.get('title_similarity') is not None
                           and r['title_similarity'] >= title_threshold
                           and r.get('auto_year_diff', r['year_diff']) is not None
                           and ((r.get('auto_author_pair_count') or 0) >= 2
                                and r.get('auto_year_diff', r['year_diff']) <= 2
                                or r.get('auto_first_author_compatible') is True
                                and r.get('auto_year_diff', r['year_diff']) <= 2)]
        if len(matches) == 1:
            yield paper, key, matches[0]["ref_arxiv_id"]


def label_automatically(
    *,
    queries,
    pairs,
    crawl_status,
    publication_ids,
    title_threshold=0.95,
    assignments,
    manual_publications,
):
    owners = canonical_table("assignments", assignments)
    manual = canonical_table("manual_publications", manual_publications)
    selected = set(normalize_publications(publication_ids))
    owner_map = {r["arxiv_id"]: r["member_id"] for r in owners.to_pylist()}
    auto = make_table(
        "auto_publications",
        [dict(arxiv_id=a, member_id=owner_map.get(a)) for a in selected],
    )
    validate_registry(owners, manual, auto)
    return _apply_rule(
        queries=queries,
        pairs=pairs,
        crawl_status=crawl_status,
        selected=selected,
        owners=owner_map,
        title_threshold=title_threshold,
    )


def evaluate_auto_rule_on_manual(*, auto_labels, manual_labels):
    auto = canonical_table("labels", auto_labels)
    manual = canonical_table("labels", manual_labels)
    truth = {
        (r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"]
        for r in manual.to_pylist()
    }
    guessed = {
        (r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"]
        for r in auto.to_pylist()
    }
    shared = truth.keys() & guessed.keys()
    correct = sum(truth[k] == guessed[k] for k in shared)
    return dict(
        rule=AUTO_RULE_VERSION,
        manual_entries=len(truth),
        predicted_entries=len(guessed),
        evaluated_entries=len(shared),
        correct=correct,
        accuracy=correct / len(shared) if shared else None,
        coverage=len(shared) / len(truth) if truth else None,
    )


def audit_auto_rule(*, queries, pairs, crawl_status, manual_labels, assignments):
    """Evaluate fixed rules on manual gold without registering these predictions as labels."""
    manual = canonical_table("labels", manual_labels)
    owners = canonical_table("assignments", assignments)
    predictions = _apply_rule(
        queries=queries,
        pairs=pairs,
        crawl_status=crawl_status,
        selected=set(manual["arxiv_id"].to_pylist()),
        owners={r["arxiv_id"]: r["member_id"] for r in owners.to_pylist()},
        title_threshold=0.95,
    )
    return evaluate_auto_rule_on_manual(auto_labels=predictions, manual_labels=manual)


def coverage_by_paper(*, queries, labels, publication_ids):
    queries = canonical_table("queries", queries)
    labels = canonical_table("labels", labels)
    keys = set(
        zip(queries["arxiv_id"].to_pylist(), queries["citation_key"].to_pylist())
    )
    for row in labels.to_pylist():
        if (row["arxiv_id"], row["citation_key"]) not in keys:
            raise ValueError("[labels] unknown entry in coverage")
    totals = Counter(queries["arxiv_id"].to_pylist())
    labeled = Counter(labels["arxiv_id"].to_pylist())
    return [
        dict(
            arxiv_id=a,
            entries=totals[a],
            labeled_entries=labeled[a],
            unlabeled_entries=totals[a] - labeled[a],
            coverage=labeled[a] / totals[a] if totals[a] else None,
        )
        for a in normalize_publications(publication_ids)
    ]


def automatic_entry_audit(*, queries, pairs, auto_labels, publication_ids):
    """Record every selected query without inventing negative ground truth.

    "abstained" means the rule did not identify a unique match, not that
    a correct reference is known to be absent. This is a diagnostic, not labels.
    """
    queries = canonical_table("queries", queries)
    pairs = canonical_table("pairs", pairs)
    auto_labels = canonical_table("labels", auto_labels)
    selected = set(normalize_publications(publication_ids))
    keys = {(a, k) for a, k in column_rows(queries, KEYS["queries"]) if a in selected}
    counts = Counter((a, k) for a, k in column_rows(pairs, KEYS["queries"]) if a in selected)
    matches = {(r["arxiv_id"], r["citation_key"]): r["groundtruth_arxiv_id"]
               for r in auto_labels.to_pylist()}
    if any(r["label_source"] != "auto" for r in auto_labels.to_pylist()) or matches.keys() - keys:
        raise ValueError("[auto audit] unexpected auto label")
    return [
        dict(arxiv_id=a, citation_key=k, candidate_count=counts[a, k],
             status=("matched" if (a, k) in matches else
                     "abstained" if counts[a, k] else "no_candidates"),
             groundtruth_arxiv_id=matches.get((a, k)))
        for a, k in sorted(keys)
    ]
