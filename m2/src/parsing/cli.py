"""Offline M2 CLI. One publication and all its versions per unit of work."""
from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from pathlib import Path

from m1.src.schema import (
    PARTIAL_EXTRACTION, RECOVERED_PARTIAL, RECOVERED_VERSION_SCOPE,
    no_symlinks, paper_directory, require_arxiv_id, safe_path,
)
from m1.src.stages.storage import load_manifest, load_metadata, load_recovery_source_versions
from m1.src.stages.validation import extraction_with_audit
from m1.src.tools.plan_recovery import categories as recovery_categories
from m1.src.utils.common import paper_key, read_json, write_json_atomic
from .benchmark import run_benchmark
from .diagnostics import classify
from .pipeline import process_publication_detailed, validate_root_choice
from .qa_report import build_qa_report


def load_root_choices(path: Path | None):
    """Version-specific reviewed choices, with reasons; never a filename heuristic."""
    if path is None:
        return {}
    raw = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise ValueError('root choices must be an object keyed by arxiv_id')
    result = {}
    for identity, versions in raw.items():
        require_arxiv_id(identity)
        if not isinstance(versions, dict):
            raise ValueError('root choices must contain version objects')
        result[identity] = {}
        for version, choice in versions.items():
            if not isinstance(version, str) or not version.isascii() or not version.isdecimal() or int(version) < 1 or str(int(version)) != version:
                raise ValueError('root choice version must be a canonical positive integer string')
            result[identity][int(version)] = validate_root_choice(identity, version, choice)
    return result


def _warning_audit(messages: list[str], *, samples_per_code: int = 20) -> dict:
    """Bound report size without losing per-event counts (including identical text).

    The detailed PublicationResult.warnings remains untouched for in-memory
    diagnostics; only the long-lived corpus processing_report is sampled.
    """
    counts: Counter[str] = Counter()
    samples: dict[str, list[str]] = {}
    for message in messages:
        code, _ = classify(message)
        counts[code] += 1
        bucket = samples.setdefault(code, [])
        if len(bucket) < samples_per_code:
            bucket.append(message)
    return {
        "warning_total": sum(counts.values()),
        "warning_counts": dict(sorted(counts.items())),
        "warning_samples": {code: samples[code] for code in sorted(samples)},
        "warning_samples_per_code": samples_per_code,
    }


def _recovery_attempts(run_dir):
    attempts = {}
    rows = read_json(safe_path(run_dir, 'recovery_report.json'))
    if isinstance(rows, list):
        for row in rows:
            if (isinstance(row, dict) and isinstance(row.get('arxiv_id'), str)
                    and type(row.get('version')) is int and row['version'] > 0
                    and isinstance(row.get('status'), str)):
                attempts.setdefault(row['arxiv_id'], {})[row['version']] = row['status']
    return attempts


def _recovered_scope(run_dir, identity, attempts):
    cfg = {'output_root': run_dir.parent, 'run_id': run_dir.name}
    metadata = load_metadata(cfg, identity) or {}
    if not attempts and metadata.get('version_scope') != RECOVERED_VERSION_SCOPE:
        return None
    paper = paper_directory(cfg, identity)
    versions = load_recovery_source_versions(paper, identity)
    recovered = metadata.get('versions') or []
    partial = []
    complete = []
    attempts = dict(attempts)
    for version in recovered:
        manifest = load_manifest(cfg, identity, version)
        if manifest is None:
            continue
        manifest = extraction_with_audit(paper / 'versions' / f'v{version}', manifest)
        status = manifest.get('extract_status')
        if status == PARTIAL_EXTRACTION:
            partial.append(version)
            attempts[version] = RECOVERED_PARTIAL
        elif status in ('ok', 'empty'):
            complete.append(version)
    return {
        'arxiv_id': identity,
        'recovered_versions': recovered,
        'partial_recovered_versions': sorted(partial),
        'complete_recovered_versions': sorted(complete),
        'source_versions': versions,
        'missing_source_versions': sorted(set(versions) - set(recovered)) if versions is not None else None,
        'attempt_status_by_version': {str(v): attempts[v] for v in sorted(attempts)},
    }


def run(run_dir: Path, ids_file: Path, output_dir: Path, label: str, *,
        root_choices_path=None, allow_recovered_subset=False):
    choices = load_root_choices(root_choices_path)
    run_dir = no_symlinks(Path(run_dir).absolute())
    output_dir = Path(output_dir).resolve()
    if output_dir == run_dir or run_dir in output_dir.parents:
        raise ValueError('M2 output must be outside the M1 run directory')
    # Refuse reused labels before opening any logs or outputs.
    if (output_dir / label).exists() or (output_dir / f'benchmark_{label}.json').exists():
        raise FileExistsError(f'output label already used: {label}')
    statuses, bib_before, stages = [], {}, {}
    bibitem_total = Counter()
    audit = []
    root_reviews = []
    publication_diagnostics = []
    recovered_subsets = []
    recovery_attempts = _recovery_attempts(run_dir)

    def process(directory, identity):
        try:
            subset = _recovered_scope(directory, identity, recovery_attempts.get(identity, {}))
            if subset is not None:
                recovered_subsets.append(subset)
                if not allow_recovered_subset:
                    raise ValueError('Recovery subset requires an overlay for a full M2 run. '
                                     'Use --allow-recovered-subset for a pilot.')
            result = process_publication_detailed(directory, identity, root_choices=choices.get(identity))
        except Exception as error:
            logging.getLogger(__name__).exception('%s version=unknown stage=publication', identity)
            audit.append({'arxiv_id': identity, 'error_type': type(error).__name__, 'error': str(error)})
            raise
        root_reviews.extend(result.root_reviews)
        statuses.extend(result.version_status)
        bib_before[identity] = result.bib_entries_before
        bibitem_total.update(result.bibitem_stats)
        publication_diagnostics.append({"arxiv_id": identity,
                                        "bib_review": result.bib_review,
                                        **result.publication_diagnostics})
        for stage, seconds in result.stage_seconds.items():
            stages[stage] = stages.get(stage, 0) + seconds
        warning_audit = _warning_audit(result.warnings)
        # Recovery strata must be computed from the complete event stream,
        # not a truncated corpus-report preview (which can hide later versions).
        complete = {'arxiv_id': identity, 'warnings': result.warnings}
        warning_categories_by_version = {
            str(row['version']): sorted(recovery_categories(complete, row))
            for row in result.version_status
        }
        review_path = None
        if result.unresolved_conditionals:
            review_path = Path('conditional_review') / f'{paper_key(identity)}.json'
            write_json_atomic(output_dir / label / review_path, {
                'arxiv_id': identity, 'versions': result.unresolved_conditionals,
            })
        audit.append({'arxiv_id': identity, 'version_status': result.version_status,
                      'conditional_review': review_path.as_posix() if review_path else None,
                      'warning_categories_by_version': warning_categories_by_version,
                      **warning_audit,
                      # Keep a short backwards-compatible warning preview.
                      'warnings': [w for group in warning_audit['warning_samples'].values()
                                   for w in group],
                      'bibliography_reconciliation_count': len(result.bibliography_reconciliation),
                      'bibliography_reconciliation': result.bibliography_reconciliation[:20],
                      'bibliography_reconciliation_samples_limit': 20,
                      'publication_diagnostics': result.publication_diagnostics,
                      'bib_review': result.bib_review})
        if result.version_status and all(
                row['status'] in {'failed', 'skipped'} for row in result.version_status):
            raise RuntimeError(f'{identity}: all recorded versions failed or were skipped')
        return result.elements, result.hierarchy, result.bibtex

    benchmark = run_benchmark(run_dir, ids_file, output_dir, label, process=process,
                              config={'root_choices': {identity: {str(v): c for v, c in vs.items()}
                                                      for identity, vs in choices.items()}} if choices else {})
    tables = output_dir / label / 'tables'
    scope = f'ID list: {Path(ids_file).name}'
    if recovered_subsets:
        scope += ' (recovery subset pilot)' if allow_recovered_subset else ' (recovery subsets rejected)'
    qa = build_qa_report(tables, statuses, output_dir / f'benchmark_{label}.json',
                         bib_entries_before=bib_before, scope=scope,
                         publication_diagnostics=publication_diagnostics,
                         recovered_subsets=recovered_subsets)
    if root_reviews:
        root_reviews.sort(key=lambda row: (row['arxiv_id'], row['version']))
        write_json_atomic(tables / 'root_review.json', root_reviews)
    report = {'publications': audit, 'stage_seconds_sum': stages,
              'bibitem_parse_stats': dict(sorted(bibitem_total.items())),
              'note': 'Per-stage sums include calls returning a detailed result, even when versions failed. '
                      'Publication attempts raising before that result are excluded; benchmark wall time includes them.'}
    (output_dir / label / 'processing_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    write_json_atomic(tables / 'bibitem_parse_stats.json',
                      dict(sorted(bibitem_total.items())))
    return benchmark, qa


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--ids-file', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--label', required=True)
    parser.add_argument('--root-choices', type=Path,
                        help='Reviewed per-publication/version root JSON with reasons')
    parser.add_argument('--allow-recovered-subset', action='store_true',
                        help='Allow selective recovery inputs for a pilot')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    benchmark, qa = run(args.run_dir, args.ids_file, args.output_dir, args.label,
                        root_choices_path=args.root_choices,
                        allow_recovered_subset=args.allow_recovered_subset)
    versions = qa['versions']['counts']['by_status']
    print(json.dumps({'counts': benchmark['counts'], 'versions': versions,
                      'validation': qa['validation']['passed']}))
    return 0 if (qa['validation']['passed']
                 and not benchmark['counts']['publications_failed']
                 and not versions['failed'] and not versions['skipped']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
