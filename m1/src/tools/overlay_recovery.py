"""Build a separate M1 snapshot with recovered versions and all siblings intact.

Each plan row supplies arxiv_id, version, paper_dir and recovered_run. Originals
are read only; the destination must not already exist. Reparse whole publications
from this snapshot because M2 deduplicates elements and bibliography across versions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from m1.src.schema import SOURCE_ASSET_POLICY, no_symlinks, require_arxiv_id, require_version, safe_path
from m1.src.utils.common import paper_key
from m1.src.stages.source_assets import archive_sha256
from m1.src.stages.validation import validate_manifest
from m1.src.tools.audit_sources import _retry_archive


def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _hashes(directory):
    result = {}
    for path in sorted(directory.rglob('*')):
        no_symlinks(path)
        if path.is_file():
            with path.open('rb') as handle:
                result[path.relative_to(directory).as_posix()] = hashlib.file_digest(handle, 'sha256').hexdigest()
    return result


def _copy_paper(original, paper, replacements):
    paper.mkdir(parents=True)
    versions = paper / 'versions'
    versions.mkdir()
    replaced_names = {f'v{number}' for number in replacements}
    for source, destination, excluded in (
        (original, paper, {'versions'}),
        (original / 'versions', versions, replaced_names),
    ):
        for child in sorted(no_symlinks(source).iterdir()):
            if child.name in excluded:
                continue
            target = destination / child.name
            if no_symlinks(child).is_dir():
                shutil.copytree(child, target, symlinks=True)
            else:
                shutil.copyfile(child, target)
    for number, recovered in sorted(replacements.items()):
        shutil.copytree(no_symlinks(recovered), versions / f'v{number}', symlinks=True)


def _archive_metadata(directory, identity, version):
    """Read the archive digest and any alternate location for this version."""
    evidence = {}
    for name in ('source_assets_audit.json', 'recovery_provenance.json'):
        try:
            record = _read(safe_path(directory, name))
        except FileNotFoundError:
            continue
        if (not isinstance(record, dict) or record.get('arxiv_id') != identity
                or type(record.get('version')) is not int or record['version'] != version
                or record.get('policy') != SOURCE_ASSET_POLICY):
            raise ValueError(f'invalid archive provenance identity: {identity}v{version} ({name})')
        digest = record.get('archive_sha256')
        if digest is None:
            continue
        if not isinstance(digest, str) or re.fullmatch(r'[0-9a-fA-F]{64}', digest) is None:
            raise ValueError(f'invalid archive digest: {identity}v{version} ({name})')
        digest = digest.lower()
        if evidence.setdefault('archive_sha256', digest) != digest:
            raise ValueError(f'conflicting archive digests: {identity}v{version}')
        if name == 'recovery_provenance.json':
            location = record.get('archive')
            if isinstance(location, str) and Path(location).is_absolute():
                evidence['archive'] = location
    return evidence


def _overlay_archives(stage, paper, original, replacements, identity, file_hashes):
    archives = {}
    for directory in sorted((paper / 'versions').iterdir()):
        manifest_path = directory / 'manifest.json'
        if not manifest_path.is_file():
            continue
        manifest = _read(manifest_path)
        if not isinstance(manifest, dict):
            raise ValueError(f'invalid overlay manifest: {manifest_path}')
        declared = manifest.get('archive_path')
        if declared is None and manifest.get('download_status') != 'ok':
            continue
        number = require_version(int(directory.name.removeprefix('v')))
        source = replacements.get(number, original / 'versions' / directory.name)
        evidence = _archive_metadata(directory, identity, number)
        reasons = []
        if declared is None:
            # Keep provenance-only archives usable after the overlay moves.
            archive = _retry_archive(stage, directory, manifest, evidence, reasons)
            if archive is None:
                raise ValueError(f'archive unavailable: {identity}v{number} {reasons}')
            archive = no_symlinks(archive)
            digest = evidence['archive_sha256']
            archive_bytes = manifest.get('archive_bytes')
            if type(archive_bytes) is int and archive.stat().st_size != archive_bytes:
                raise ValueError(f'archive size mismatch: {identity}v{number}')
            destination = safe_path(directory, 'source.archive')
            if not destination.exists():
                with archive.open('rb') as reader, destination.open('xb') as writer:
                    shutil.copyfileobj(reader, writer)
            if not destination.is_file() or archive_sha256(destination) != digest:
                raise ValueError(f'overlay archive verification failed: {identity}v{number}')
            file_hashes[destination.relative_to(paper).as_posix()] = digest
            archives[str(number)] = dict(archive_sha256=digest, provenance='recovery_provenance.json',
                                         archive_path=destination.relative_to(stage).as_posix())
            continue

        destination = safe_path(stage, declared)
        if destination == stage / 'overlay_manifest.json':
            raise ValueError(f'archive path conflicts with overlay manifest: {identity}v{number}')
        run = source.parents[3]
        archive = _retry_archive(run, source, manifest, evidence, reasons)
        if archive is None:
            raise ValueError(f'archive unavailable: {identity}v{number} {reasons}')
        archive = Path(archive)
        digest = evidence.get('archive_sha256') or archive_sha256(archive)
        archive_bytes = manifest.get('archive_bytes')
        if type(archive_bytes) is int and archive.stat().st_size != archive_bytes:
            raise ValueError(f'archive size mismatch: {identity}v{number}')
        if not destination.exists():
            if destination.is_relative_to(stage / 'papers') and not destination.is_relative_to(paper):
                raise ValueError(f'archive path points into another paper: {identity}v{number}')
            if destination.is_relative_to(paper / 'versions') and not destination.is_relative_to(directory):
                raise ValueError(f'archive path points into another version: {identity}v{number}')
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open('rb') as reader, destination.open('xb') as writer:
                shutil.copyfileobj(reader, writer)
        if not destination.is_file() or archive_sha256(destination) != digest:
            raise ValueError(f'overlay archive verification failed: {identity}v{number}')
        if destination.is_relative_to(paper):
            file_hashes[destination.relative_to(paper).as_posix()] = digest
        archives[str(number)] = dict(archive_path=destination.relative_to(stage).as_posix(),
                                     archive_sha256=digest)
    return archives


def build_overlay(plan, output):
    output=no_symlinks(output)
    if output.exists():
        raise FileExistsError(output)
    groups=defaultdict(dict)
    originals={}
    original_hashes = {}
    recovery_hashes = {}
    # Validate the complete plan before copying any inputs.
    for item in plan:
        identity=require_arxiv_id(item['arxiv_id']);number=require_version(item['version'])
        original=no_symlinks(item['paper_dir'])
        recovered=no_symlinks(Path(item['recovered_run'])/'papers'/paper_key(identity)/'versions'/f'v{number}')
        if identity in originals and originals[identity]!=original:
            raise ValueError(f'inconsistent original paper directory: {identity}')
        if number in groups[identity]:
            raise ValueError(f'duplicate replacement: {identity}v{number}')
        for source in [original,recovered]:
            if not source.is_dir():
                raise FileNotFoundError(source)
            if output.is_relative_to(source) or source.is_relative_to(output):
                raise ValueError('output and input directories must not overlap')
        metadata=_read(safe_path(original, 'metadata.json'))
        if metadata.get('arxiv_id')!=identity or number not in metadata.get('versions',[]):
            raise ValueError(f'replacement not declared in original metadata: {identity}v{number}')
        manifest=_read(safe_path(recovered, 'manifest.json'))
        issues=validate_manifest(manifest,arxiv_id=identity,version=number,source_dir=recovered/'source')
        if any(issue['severity'] == 'error' for issue in issues):
            raise ValueError(f'invalid recovered manifest: {identity}v{number}: {issues}')
        if identity not in original_hashes:
            original_hashes[identity] = _hashes(original)
        recovery_hashes[identity, number] = _hashes(recovered)
        originals[identity]=original;groups[identity][number]=recovered
    if not groups:
        raise ValueError('empty overlay plan')
    output.parent.mkdir(parents=True, exist_ok=True)
    provenance = []
    with TemporaryDirectory(prefix='.overlay-', dir=output.parent) as temp:
        stage = Path(temp) / 'snapshot'
        for identity, replacements in sorted(groups.items()):
            original = originals[identity]
            paper = stage / 'papers' / paper_key(identity)
            _copy_paper(original, paper, replacements)
            prefixes = tuple(f'versions/v{number}/' for number in replacements)
            expected = {name: digest for name, digest in original_hashes[identity].items()
                        if not name.startswith(prefixes)}
            for number in replacements:
                expected.update({f'versions/v{number}/{name}': digest
                                 for name, digest in recovery_hashes[identity, number].items()})
            actual = _hashes(paper)
            if actual != expected:
                raise RuntimeError(f'overlay byte verification failed: {identity}')
            archives = _overlay_archives(stage, paper, original, replacements, identity, actual)
            provenance.append(dict(arxiv_id=identity, original_paper=str(original),
                replacements={str(v): str(p) for v, p in replacements.items()},
                versions=_read(paper / 'metadata.json')['versions'], file_sha256=actual,
                archives=archives))
        (stage / 'overlay_manifest.json').write_text(json.dumps(provenance, indent=2), encoding='utf-8')
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        stage.rename(output)
    return provenance


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=build_overlay(_read(args.plan),args.output)
    print(json.dumps(dict(publications=len(result),versions=sum(len(r['versions']) for r in result))))


if __name__=='__main__':
    main()
