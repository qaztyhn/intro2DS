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
import re
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from m1.src.downloader.http import make_manifest
from m1.src.schema import (
    PARTIAL_EXTRACTION, RECOVERED_PARTIAL, RECOVERED_VERSION_SCOPE, SOURCE_ASSET_POLICY,
    no_symlinks, require_arxiv_id, require_version,
)
from m1.src.stages.asset_conversion import (
    convert_assets,
    referenced_text_assets,
    text_bytes,
)
from m1.src.stages.source_assets import (
    archive_sha256, derive_source_assets, extract_original_assets,
)
from m1.src.stages.validation import validate_manifest, validate_metadata
from m1.src.utils.common import SKIPPED, paper_key, write_json_atomic
from m1.src.utils.errors import ARCHIVE_HASH_MISMATCH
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


def _revision_dates_for(versions, original):
    revisions = [version for version in versions if version > 1]
    if not revisions:
        return []
    discovered = original.get('versions')
    dates = original.get('revised_dates')
    if (not isinstance(discovered, list) or not all(type(v) is int for v in discovered)
            or not isinstance(dates, list)):
        return None
    ordered = sorted(discovered)
    if (len(dates) != len(ordered) - 1
            or any(number != index for index, number in enumerate(ordered, 1))):
        return None
    by_version = dict(zip(ordered[1:], dates))
    if any(not isinstance(by_version.get(version), str) for version in revisions):
        return None
    return [by_version[version] for version in revisions]


def _read_metadata(path, identity):
    record = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(record, dict) or record.get('arxiv_id') != identity:
        raise ValueError(f'metadata identity mismatch: {path}')
    return record


def _subset_metadata(identity, version, metadata_path, original):
    previous = _read_metadata(metadata_path, identity) if metadata_path.is_file() else {}
    recovered = {require_version(v) for v in previous.get('versions', [])}
    recovered.add(version)
    versions = sorted(recovered)
    # Retain any descriptive fields from older recovery runs as a fallback.
    fields = original if original is not None else previous
    return dict(
        fields,
        arxiv_id=identity, title=fields.get('title'), authors=fields.get('authors'),
        submission_date=fields.get('submission_date'), venue=fields.get('venue'),
        versions=versions, latest_version=versions[-1],
        revised_dates=_revision_dates_for(versions, original or {}),
        status=SKIPPED, error_code=None, version_scope=RECOVERED_VERSION_SCOPE,
    )


def recover_version(item, output, *, download=False):
    identity = require_arxiv_id(item['arxiv_id'])
    version = require_version(item['version'])
    paper = output / 'papers' / paper_key(identity)
    directory = paper / 'versions' / f'v{version}'
    if directory.exists():
        raise FileExistsError(directory)
    original_archive = item.get('archive')
    archive = Path(original_archive) if original_archive else None
    needs_download = archive is None or not archive.is_file()
    if needs_download and not download:
        return {**item, 'status': 'archive_missing'}
    expected_hash = item.get('archive_sha256')
    if expected_hash is not None:
        if not isinstance(expected_hash, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', expected_hash):
            raise ValueError('invalid archive_sha256 in recovery plan')
        expected_hash = expected_hash.lower()
    if not needs_download:
        archive = no_symlinks(archive)
        if expected_hash is not None and archive_sha256(archive) != expected_hash:
            return dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                        status=ARCHIVE_HASH_MISMATCH, archive=str(archive))

    old_paper = Path(item['paper_dir']) if item.get('paper_dir') else None
    metadata_path = paper / 'metadata.json'
    snapshot_path = paper / 'recovery_source_metadata.json'
    original_path = snapshot_path
    if not snapshot_path.is_file() and old_paper is not None:
        original_path = old_paper / 'metadata.json'
    original = (_read_metadata(original_path, identity)
                if original_path.is_file() else None)
    metadata = _subset_metadata(identity, version, metadata_path, original)
    metadata_issues = validate_metadata(metadata, arxiv_id=identity)
    if any(issue['severity'] == 'error' for issue in metadata_issues):
        raise ValueError(f'invalid recovery metadata: {metadata_issues}')

    attempt = paper / 'recovery_attempts' / directory.name
    attempt.mkdir(parents=True, exist_ok=False)
    download_info = None
    if needs_download:
        url = f'https://export.arxiv.org/src/{identity}v{version}'
        # The loop enforces pacing; stream and limit bytes instead of loading
        # an arbitrarily large response into memory.
        archive = attempt / 'source.archive'
        download_info = download_original_archive(url, archive)
    result = extract_original_assets(archive, attempt / 'original_assets')
    if result['extract_status'] == 'failed':
        return dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                    status='extract_failed', extraction=result)
    assets = derive_source_assets(attempt, identity, version, skipped_core=result['skipped_core_assets'])
    if assets.compilation is not None:
        write_json(attempt / 'recovery_compilation.json', assets.compilation)
    manifest = make_manifest(identity, version)
    manifest.update(download_status='ok', source_format=result['source_format'],
                    archive_bytes=archive.stat().st_size, **assets.manifest_fields)
    if needs_download:
        manifest['archive_path'] = (directory / 'source.archive').relative_to(output).as_posix()
    # The original archive remains in place; absolute location is provenance,
    # not an unsafe absolute archive_path in the canonical manifest schema.
    issues = metadata_issues + validate_manifest(
        manifest, arxiv_id=identity, version=version, source_dir=attempt / 'source',
    )
    archive_hash = archive_sha256(no_symlinks(archive))
    if not needs_download and expected_hash is not None and archive_hash != expected_hash:
        issues.append(dict(code=ARCHIVE_HASH_MISMATCH, path=str(archive),
                           message='archive changed during recovery', severity='error'))
    valid = not any(issue['severity'] == 'error' for issue in issues)
    extract_status = manifest['extract_status']
    if not valid:
        status = 'validation_failed'
    elif extract_status == PARTIAL_EXTRACTION:
        status = RECOVERED_PARTIAL
    elif extract_status == 'empty':
        status = 'no_tex'
    else:
        status = 'recovered_with_diagnostics' if assets.warnings or issues else 'recovered'
    manifest['recovery_status'] = status
    write_json(attempt / 'manifest.json', manifest)
    archive_location = directory / 'source.archive' if valid and needs_download else archive
    if valid:
        result['output_path'] = str(directory / 'original_assets')
    provenance = dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                      archive=str(archive_location.resolve()), archive_sha256=archive_hash,
                      policy=SOURCE_ASSET_POLICY, download=download_info, extraction=result,
                      records=assets.records, warnings=assets.warnings, validation=issues,
                      recovery_status=status)
    write_json(attempt / 'recovery_provenance.json', provenance)
    if not valid:
        return dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                    status=status, attempt_dir=str(attempt),
                    warnings=assets.warnings, validation=issues)
    if original is not None and not snapshot_path.exists():
        write_json_atomic(snapshot_path, original)
    references = paper / 'references.json'
    if old_paper is not None and not references.exists() and (old_paper / references.name).is_file():
        shutil.copyfile(old_paper / references.name, references)
    directory.parent.mkdir(parents=True, exist_ok=True)
    attempt.rename(directory)
    try:
        write_json_atomic(metadata_path, metadata)
    except OSError:
        directory.rename(attempt)
        raise
    return dict(arxiv_id=identity, version=version, member_id=item.get('member_id'),
                status=status, extract_status=extract_status, error_code=manifest['error_code'],
                files=len(manifest['source_files']),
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
