"""Preserve original text assets, derive M2 inputs and audit archive filtering.

The crawler and standalone recovery share asset extraction and derivation.
The crawler publishes the staged directories after creating its audit.
"""
import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from ..compilation import MAX_COMPILATION_BYTES, compilation_record
from ..schema import extraction_outcome, no_symlinks
from ..schema import SOURCE_ASSET_POLICY as POLICY
from ..utils.common import EMPTY, FAILED, OK, SKIPPED, read_json, write_json_atomic
from ..utils.errors import CrawlError, INVALID_RESPONSE
from .asset_conversion import (
    OPTIONAL_RECOVERY_SUFFIXES,
    PACKAGE_SUFFIXES,
    convert_assets,
    extra_asset_candidate,
    optional_text_asset,
    select_extra_assets,
)
from .extract import ExtractionLimits, _same_output, extract_source

@dataclass
class DerivedSourceAssets:
    records: list[dict]
    warnings: list[str]
    compilation: dict | None
    manifest_fields: dict


def extract_original_assets(archive: Path, original: Path, *, limits: ExtractionLimits | None = None):
    """Apply the same bounded preservation policy to fresh and recovered archives."""
    return extract_source(
        archive, original, limits=limits,
        source_names={'00README.json'},
        optional_suffixes=OPTIONAL_RECOVERY_SUFFIXES,
        preferred_optional_suffixes=PACKAGE_SUFFIXES & OPTIONAL_RECOVERY_SUFFIXES,
        select_extra=select_extra_assets,
        extra_candidate=extra_asset_candidate,
        optional_asset_valid=optional_text_asset,
    )


def archive_sha256(archive: Path) -> str:
    with archive.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def _publish_identical(stage, destination):
    no_symlinks(destination)
    files=sorted(p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file())
    if destination.exists() and any(destination.iterdir()):
        if not _same_output(destination,stage,files):
            raise CrawlError('existing source/assets differ from derivation; use a new run or recovery output',INVALID_RESPONSE)
    else:
        os.replace(stage,destination)


def build_m1_corpus(original, derived, records, destination):
    """Build the M1 TeX/BibTeX corpus with the BBL allowance from Q&A."""
    destination.mkdir()
    files = {}
    for record in records:
        name = record['original']
        suffix = Path(name).suffix.lower()
        if suffix in {'.tex', '.bib'}:
            files[name] = original / name
        elif suffix == '.bbl':
            converted = record.get('derived', '')
            if converted.lower().endswith('.bib'):
                files[converted] = derived / converted
            if not converted.lower().endswith('.bib') or record.get('conversion_warnings'):
                files[name] = original / name
    size = 0
    for name, origin in sorted(files.items()):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, target)
        size += target.stat().st_size
    return sorted(files), size


def derive_source_assets(directory: Path, arxiv_id: str, version: int, *, skipped_core=()) -> DerivedSourceAssets:
    """Build both corpus views and their shared manifest fields in a fresh directory."""
    original = directory / 'original_assets'
    source = directory / 'source'
    records, warnings = convert_assets(original, source)
    m1_files, m1_bytes = build_m1_corpus(original, source, records, directory / 'm1_source')
    readme = original / '00README.json'
    compilation = None
    if readme.is_file():
        try:
            with readme.open('rb') as handle:
                compilation = compilation_record(handle.read(MAX_COMPILATION_BYTES + 1), arxiv_id, version)
        except (ValueError, UnicodeError) as exc:
            warnings.append(f'00README.json: unusable compilation metadata: {exc}')

    files = sorted(path.relative_to(source).as_posix() for path in source.rglob('*') if path.is_file())
    status, code = extraction_outcome(files, skipped_core)
    fields = dict(
        extract_status=status,
        source_files=files,
        # The original unpacked size belongs to the archive audit.
        unpacked_total_bytes=None,
        kept_source_bytes=sum((source / name).stat().st_size for name in files),
        m1_source_files=m1_files,
        m1_source_bytes=m1_bytes,
        error_code=code,
        skipped_core_assets=list(skipped_core),
        recovery_bibliography_warnings=[
            warning for warning in warnings if '.bbl:' in warning.lower() or 'ambiguous root BBL' in warning
        ],
    )
    return DerivedSourceAssets(records, warnings, compilation, fields)


def extract_preserved_source(archive, directory, arxiv_id, version, *, limits):
    archive = Path(archive)
    directory = Path(directory)
    with tempfile.TemporaryDirectory(prefix='.preserve-', dir=directory) as temp:
        stage = Path(temp)
        original = stage / 'original_assets'
        result = extract_original_assets(archive, original, limits=limits)
        audit = dict(
            arxiv_id=arxiv_id, version=version, policy=POLICY,
            archive_scan_complete=result['archive_scan_complete'],
            inventory=result['asset_inventory'], extraction=dict(result),
            extraction_limits=asdict(limits), warnings=[],
        )
        audit_path = directory / 'source_assets_audit.json'
        result.update(source_asset_policy=POLICY, source_asset_audit=audit_path.name)
        if result['extract_status'] == FAILED:
            write_json_atomic(audit_path, audit)
            return result

        try:
            assets = derive_source_assets(stage, arxiv_id, version, skipped_core=result['skipped_core_assets'])
            archive_sha = archive_sha256(archive)
        except (CrawlError, OSError, ValueError):
            # Let the driver mark this attempt aborted using its own inventory.
            write_json_atomic(audit_path, audit)
            raise
        result.update(assets.manifest_fields)
        filtered = [row for row in audit['inventory'] if row['disposition'] == 'filtered']
        audit.update(
            archive_sha256=archive_sha, records=assets.records, warnings=assets.warnings,
            filtered_suffix_counts=dict(Counter(row['suffix'] for row in filtered)),
            filtered_source_candidates=[row['path'] for row in filtered if row['source_like']],
            derived_files=result['source_files'],
            m1_source_files=result['m1_source_files'], m1_source_bytes=result['m1_source_bytes'],
        )
        write_json_atomic(audit_path, audit)
        _publish_identical(original, directory / 'original_assets')
        _publish_identical(stage / 'm1_source', directory / 'm1_source')
        if assets.compilation is not None:
            write_json_atomic(directory / 'recovery_compilation.json', assets.compilation)
        write_json_atomic(directory / 'recovery_provenance.json', dict(
            arxiv_id=arxiv_id, version=version, archive=str(archive.resolve()),
            archive_sha256=archive_sha, policy=POLICY,
            extraction=audit['extraction'], records=assets.records, warnings=assets.warnings,
        ))
        _publish_identical(stage / 'source', directory / 'source')
        return result


def log_asset_summary(result, *, directory, arxiv_id, version, logger, cached):
    if result.get('source_asset_policy')!=POLICY:
        message='legacy cached extraction has no preserve/convert audit; use a new run or recovery tool'
        logger.log('source_assets',SKIPPED,arxiv_id=arxiv_id,version=version,
                   error_code='SOURCE_POLICY_NOT_APPLIED',message=message)
        print(f'[{arxiv_id}v{version}] SOURCE_POLICY_NOT_APPLIED: {message}',flush=True)
        return
    audit=read_json(Path(directory)/'source_assets_audit.json')
    if not audit:
        logger.log('source_assets',FAILED,arxiv_id=arxiv_id,version=version,
                   error_code='SOURCE_AUDIT_MISSING',message='source_assets_audit.json is missing')
        print(f'[{arxiv_id}v{version}] SOURCE_AUDIT_MISSING',flush=True)
        return
    counts=audit.get('filtered_suffix_counts',dict(Counter(
        r['suffix'] for r in audit.get('inventory',[]) if r['disposition']=='filtered')))
    candidates=audit.get('filtered_source_candidates',[])
    unconverted=[r['original'] for r in audit.get('records',[]) if r.get('error')]
    message=json.dumps(dict(filtered_suffixes=counts,filtered_source_candidates=candidates,
        unconverted_source_assets=unconverted,warnings=len(audit.get('warnings',[])),
        audit='source_assets_audit.json',cached=cached),ensure_ascii=True)
    logger.log('source_assets',OK if result['extract_status'] == EMPTY else result['extract_status'],
        arxiv_id=arxiv_id,version=version,error_code='SOURCE_ASSETS_REVIEW' if candidates or unconverted else None,
        message=message)
    print(f'[{arxiv_id}v{version}] source_assets: {message}',flush=True)
