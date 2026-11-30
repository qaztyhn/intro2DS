"""Recover source assets into a NEW run; originals and derivations stay separate.

Usage: python -m m1.src.tools.recover_sources --plan plan.json --output NEW_DIR
Plan: [{"arxiv_id": "2507.01659", "version": 1, "archive": "...",
        "member_id": "24120058", "paper_dir": "..."}]
With --download, missing archives are fetched from the versioned arXiv source
endpoint, sequentially at >=3 second intervals. No existing corpus is changed.
"""
from __future__ import annotations

import argparse
import http.client
import json
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from m1.src.downloader.http import make_manifest
from m1.src.schema import SOURCE_ASSET_POLICY, require_arxiv_id, require_version
from m1.src.stages.asset_conversion import (
    convert_assets,
    referenced_text_assets,
    text_bytes,
)
from m1.src.stages.source_assets import (
    archive_sha256, derive_source_assets, extract_original_assets,
)
from m1.src.stages.validation import validate_manifest
from m1.src.utils.common import paper_key
from m1.src.utils.http import Throttle, get_retry_delay

__all__ = [
    'convert_assets', 'download_original_archive', 'recover_version',
    'referenced_text_assets', 'text_bytes',
]

DOWNLOAD_THROTTLE = Throttle(3.1)


def download_original_archive(url, destination, *, attempts=3):
    """Sequential, capped downloads. Failed payloads never become source input."""
    destination = Path(destination)
    if type(attempts) is not int or attempts < 1:
        raise ValueError('attempts must be a positive integer')
    if destination.exists():
        raise FileExistsError(destination)
    request = urllib.request.Request(url, headers={'User-Agent':
        'intro2DS-source-recovery/1.0 (academic project; https://github.com/qaztyhn/intro2DS)'})
    for attempt in range(attempts):
        partial = destination.with_name(destination.name + f'.partial-{attempt+1}')
        DOWNLOAD_THROTTLE.wait()
        try:
            size = 0
            with urllib.request.urlopen(request, timeout=90) as response, partial.open('xb') as dest:
                declared = response.headers.get('Content-Length')
                expected = int(declared) if declared and declared.isdecimal() else None
                if expected is not None and expected > 256 * 1024 * 1024:
                    raise ValueError('download exceeds 256 MiB')
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > 256 * 1024 * 1024:
                        raise ValueError('download exceeds 256 MiB')
                    dest.write(chunk)
            if expected is not None and size != expected:
                raise urllib.error.URLError(f'truncated source response: expected {expected}, got {size}')
            if size == 0:
                raise ValueError('empty source response')
            if destination.exists():
                raise FileExistsError(destination)
            partial.replace(destination)
            return dict(attempts=attempt+1, bytes=size, url=url)
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
            status = getattr(exc, 'code', None)
            transient = status is None or status in {408, 429, 500, 502, 503, 504}
            if not transient or attempt + 1 == attempts:
                raise
            # Retry-After is capped by the shared crawler helper. Failed
            # .partial-N files stay separate from source.archive for audit.
            time.sleep(get_retry_delay(exc if isinstance(exc, urllib.error.HTTPError) else None,
                                       attempt, base_delay=3.1))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def recover_version(item, output, *, download=False):
    identity = require_arxiv_id(item['arxiv_id'])
    version = require_version(item['version'])
    paper = output / 'papers' / paper_key(identity)
    directory = paper / 'versions' / f'v{version}'
    directory.mkdir(parents=True, exist_ok=False)
    original_archive = item.get('archive')
    archive = Path(original_archive) if original_archive else directory / 'source.archive'
    download_info = None
    if not archive.is_file():
        if not download:
            return dict(**item, status='archive_missing')
        url = f'https://export.arxiv.org/src/{identity}v{version}'
        # The loop enforces pacing; stream and limit bytes instead of loading
        # an arbitrarily large response into memory.
        archive = directory / 'source.archive'
        download_info = download_original_archive(url, archive)
    result = extract_original_assets(archive, directory / 'original_assets')
    if result['extract_status'] == 'failed':
        return dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                    status='extract_failed', extraction=result)
    assets = derive_source_assets(directory, identity, version)
    if assets.compilation is not None:
        write_json(directory / 'recovery_compilation.json', assets.compilation)
    manifest = make_manifest(identity, version)
    manifest.update(download_status='ok', source_format=result['source_format'],
                    archive_bytes=archive.stat().st_size, **assets.manifest_fields)
    # The original archive remains in place; absolute location is provenance,
    # not an unsafe absolute archive_path in the canonical manifest schema.
    write_json(directory / 'manifest.json', manifest)
    issues = validate_manifest(manifest, arxiv_id=identity, version=version,
                               source_dir=directory / 'source')
    provenance = dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                      archive=str(archive.resolve()), archive_sha256=archive_sha256(archive),
                      policy=SOURCE_ASSET_POLICY, download=download_info, extraction=result,
                      records=assets.records, warnings=assets.warnings, validation=issues)
    write_json(directory / 'recovery_provenance.json', provenance)
    old_paper = Path(item['paper_dir']) if item.get('paper_dir') else None
    metadata = paper/'metadata.json'
    if not metadata.exists():
        if old_paper and (old_paper/'metadata.json').is_file():
            old_meta = json.loads((old_paper/'metadata.json').read_text(encoding='utf-8'))
            old_meta['versions'] = [version]
            write_json(metadata, old_meta)
        else:
            write_json(metadata, {'arxiv_id': identity, 'versions': [version]})
        if old_paper and (old_paper/'references.json').is_file():
            shutil.copyfile(old_paper/'references.json', paper/'references.json')
    else:
        meta = json.loads(metadata.read_text(encoding='utf-8'))
        meta['versions'] = sorted(set(meta['versions']) | {version})
        write_json(metadata, meta)
    status = 'recovered_with_diagnostics' if assets.warnings or issues else 'recovered'
    if manifest['extract_status'] == 'empty':
        status = 'no_tex'
    return dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                status=status, files=len(manifest['source_files']),
                conversions=[record for record in assets.records if record.get('conversion') != 'unchanged'],
                warnings=assets.warnings, validation=issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--download', action='store_true')
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    keys = [(require_arxiv_id(x['arxiv_id']), require_version(x['version'])) for x in plan]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate paper/version in recovery plan')
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for item in plan:
        started = time.monotonic()
        try:
            row = recover_version(item, args.output, download=args.download)
        except Exception as exc:
            row = dict(arxiv_id=item['arxiv_id'], version=item['version'],
                       member_id=item.get('member_id'), status='failed', error=str(exc))
        rows.append(row)
        write_json(args.output/'recovery_report.json', rows)
        print(json.dumps({k:v for k,v in row.items() if k not in {'conversions','validation'}},ensure_ascii=True),flush=True)
        if args.download:
            time.sleep(max(0, 3.1 - (time.monotonic()-started)))


if __name__ == '__main__':
    main()
