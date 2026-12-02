"""CLI for TV1: python -m m3.src.pairing --help."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

from .contracts import MaskConfig, normalize_arxiv_id
from .features import FEATURE_NAMES, prepare_pairs
from .provenance import (M2_TABLES, bibtex_checksums, checksums_match, git_commit,
                         git_dirty, read_m2_checksums, sha256)


def read_ids(path):
    ids = []
    for raw in Path(path).read_text(encoding='utf-8-sig').splitlines():
        if not raw.strip():
            continue
        value = normalize_arxiv_id(raw.strip())
        if value is None:
            raise ValueError(f'{path}: invalid ID {raw!r}')
        ids.append(value)
    if not ids or len(ids) != len(set(ids)):
        raise ValueError(f'{path}: empty or duplicate IDs')
    return ids


def git_info():
    return {'commit': git_commit(), 'git_dirty': git_dirty()}


def _m2_paths(args):
    paths = {'bibtex': args.bibtex_path}
    if args.m2_dir is not None:
        for name in ('elements', 'hierarchy'):
            paths[name] = next((p for p in (args.m2_dir / f'{name}.parquet', args.m2_dir / name)
                                if p.exists()), None)
            if paths[name] is None:
                raise FileNotFoundError(f'Missing M2 table {name} under {args.m2_dir}')
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog-dir', required=True, type=Path)
    parser.add_argument('--bibtex-path', required=True, type=Path)
    parser.add_argument('--m2-dir', type=Path,
                        help='Original M2 snapshot with elements/hierarchy; required for verified final runs')
    parser.add_argument('--ids-file', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--member-id', help='Optional owner for this run manifest')
    parser.add_argument('--seed', type=int, default=2026)
    parser.add_argument('--mask-fraction', type=float, default=0.0)
    expected = parser.add_mutually_exclusive_group(required=True)
    expected.add_argument('--expected-m2-checksums', type=Path,
                          help='TV2 handoff JSON (bibtex/elements/hierarchy -> shard -> SHA256), or M2 benchmark report')
    expected.add_argument('--expected-bibtex-sha256', help='TV2 checksum for a single Parquet file')
    expected.add_argument('--expected-bibtex-checksums', type=Path, help='JSON mapping shard-relative filename to TV2 SHA256')
    expected.add_argument('--allow-unverified-snapshot', action='store_true', help='Provisional run only; checksum recorded but not verified against TV2')
    args = parser.parse_args(argv)
    if args.expected_m2_checksums is not None and args.m2_dir is None:
        parser.error('--expected-m2-checksums requires --m2-dir')
    ids = read_ids(args.ids_file)
    m2_paths = _m2_paths(args)
    m2_hashes = {name: bibtex_checksums(path) for name, path in m2_paths.items()}
    checksums = m2_hashes['bibtex']
    m2_manifest_digest = None
    if args.expected_m2_checksums is not None:
        original = args.expected_m2_checksums.read_bytes()
        expected_m2 = read_m2_checksums(json.loads(original))
        m2_manifest_digest = hashlib.sha256(original).hexdigest()
        for name in M2_TABLES:
            if not checksums_match(m2_hashes[name], expected_m2[name], single_file=m2_paths[name].is_file()):
                raise ValueError(f'{name} SHA256 mismatch; stop and confirm M2 snapshot with TV2')
    if args.expected_bibtex_sha256 is not None:
        if not args.bibtex_path.is_file() or next(iter(checksums.values())) != args.expected_bibtex_sha256.strip().lower():
            raise ValueError('BibTeX SHA256 mismatch; stop and confirm M2 snapshot with TV2')
    if args.expected_bibtex_checksums:
        expected_map = json.loads(args.expected_bibtex_checksums.read_text(encoding='utf-8'))
        if not isinstance(expected_map, dict) or checksums != {k: str(v).lower() for k,v in expected_map.items()}:
            raise ValueError('BibTeX shard checksums mismatch; stop and confirm M2 snapshot with TV2')
    if args.expected_m2_checksums is None:
        print('WARNING: provisional run; full TV2 M2 snapshot is not verified. '
              'Final export requires --m2-dir and --expected-m2-checksums for all three M2 tables.')
    catalog_hashes = {f'{n}.parquet': sha256(args.catalog_dir / f'{n}.parquet') for n in ('papers', 'references', 'crawl_status', 'queries')}
    ids_hash = sha256(args.ids_file)
    mask = MaskConfig(fraction=args.mask_fraction, seed=args.seed)
    output = prepare_pairs(catalog_dir=args.catalog_dir, bibtex_path=args.bibtex_path,
                           publication_ids=ids, output_dir=args.output_dir, mask=mask)
    with (output / 'pairing_report.csv').open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    errors = [r for r in rows if r['reason'].startswith('error:')]
    eligible = sum(r['eligible'] == 'True' for r in rows)
    total_pairs = sum(int(r['pair_count']) for r in rows)
    unchanged = (m2_hashes == {name: bibtex_checksums(path) for name, path in m2_paths.items()}
                 and (args.expected_m2_checksums is None
                      or sha256(args.expected_m2_checksums) == m2_manifest_digest)
                 and catalog_hashes == {k: sha256(args.catalog_dir/k) for k in catalog_hashes}
                 and ids_hash == sha256(args.ids_file))
    from .labels import AUTO_RULE_VERSION
    manifest = {'rule': AUTO_RULE_VERSION, 'run_id': output.name, 'member_id': args.member_id, 'seed': args.seed,
                **git_info(), 'mask_fraction': mask.fraction, 'mask_fields': list(mask.fields),
                'snapshot_verified_against_tv2': m2_manifest_digest is not None and unchanged,
                'inputs_unchanged_during_run': unchanged,
                'bibtex_path': str(args.bibtex_path.resolve()), 'bibtex_sha256': checksums,
                'm2_dir': str(args.m2_dir.resolve()) if args.m2_dir is not None else None,
                'elements_sha256': m2_hashes.get('elements'),
                'hierarchy_sha256': m2_hashes.get('hierarchy'),
                'm2_manifest_sha256': m2_manifest_digest,
                'm2_manifest_path': str(args.expected_m2_checksums.resolve()) if args.expected_m2_checksums else None,
                'catalog_dir': str(args.catalog_dir.resolve()), 'catalog_sha256': catalog_hashes,
                'ids_file': str(args.ids_file.resolve()), 'ids_sha256': ids_hash,
                'features': FEATURE_NAMES, 'selected_papers': len(ids),
                'eligible_papers': eligible, 'ineligible_papers': len(ids)-eligible,
                'total_pairs': total_pairs,
                'output_sha256': {n: sha256(output/n) for n in ('pairs.parquet', 'pairing_report.csv')}}
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if not unchanged:
        raise RuntimeError('Input changed during pairing; output is INVALID, do not hand off')
    print(json.dumps({k: manifest[k] for k in ('selected_papers','eligible_papers','ineligible_papers','total_pairs','snapshot_verified_against_tv2')}, indent=2))
    print(f'Output: {output}')
    if eligible != len(ids):
        print('WARNING: some selected papers cannot be labeled; review pairing_report.csv with TV2.')
    if errors:
        print(f'ERROR: {len(errors)} paper(s) failed during pairing; review pairing_report.csv before labeling.')
        for row in errors[:5]:
            print(f"  {row['arxiv_id']}: {row['reason']}")
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
