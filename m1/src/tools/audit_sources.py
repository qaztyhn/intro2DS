"""Summarize M1 source decisions and write a versioned archive-retry plan."""
import argparse
import json
from collections import Counter
from pathlib import Path

from m1.src.schema import (
    EXTRACTION_STATUSES, PARTIAL_EXTRACTION, RECOVERED_PARTIAL, STATUSES, no_symlinks,
    require_arxiv_id, require_version, safe_path, skipped_core_assets,
)
from m1.src.schema import SOURCE_ASSET_POLICY as POLICY
from m1.src.stages.source_assets import archive_sha256
from m1.src.tools.source_audit import load_source_audit
from m1.src.utils.errors import ARCHIVE_HASH_MISMATCH


def _retry_archive(run, version_dir, manifest, audit, reasons):
    expected = audit.get('archive_sha256')
    if isinstance(expected, str):
        expected = expected.lower()
    candidates = []
    if manifest.get('archive_path') is not None:
        candidates.append((run, manifest['archive_path']))
    if isinstance(audit.get('archive'), str) and expected is not None:
        candidates.extend(((version_dir, 'source.archive'), (None, audit['archive'])))
    seen = set()
    for root, path in candidates:
        try:
            candidate = (safe_path(root, path) if root is not None else no_symlinks(path)).resolve()
            if candidate in seen or not candidate.is_file():
                continue
            seen.add(candidate)
            if expected is not None and archive_sha256(candidate) != expected:
                reasons.append(ARCHIVE_HASH_MISMATCH)
                continue
            return str(candidate)
        except (OSError, ValueError):
            reasons.append('unsafe_archive_path')
    return None


def audit_run(run_dir, *, member_id=None):
    run=no_symlinks(run_dir);rows=[];errors=[];retry=[];suffixes=Counter()
    for paper in sorted((run/'papers').iterdir()):
        if not paper.is_dir():
            continue
        try:
            metadata=json.loads(safe_path(paper,'metadata.json').read_text(encoding='utf-8'))
            identity=require_arxiv_id(metadata['arxiv_id'])
            versions=metadata['versions']
            if not isinstance(versions,list) or not versions or len(versions)!=len(set(versions)):
                raise ValueError('metadata has no valid unique version list')
            for v in versions:require_version(v)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            errors.append(dict(paper_dir=str(paper),error=str(exc)))
            continue
        for version in versions:
            reasons=[];audit={};manifest={}
            directory = None
            try:
                directory=safe_path(paper,f'versions/v{version}')
                record=json.loads(safe_path(directory,'manifest.json').read_text(encoding='utf-8'))
                if not isinstance(record,dict):raise ValueError('manifest must be an object')
                if (record.get('arxiv_id') != identity or type(record.get('version')) is not int
                        or record['version'] != version):
                    raise ValueError('manifest identity mismatch')
                for field, allowed in (
                    ('download_status', STATUSES), ('extract_status', EXTRACTION_STATUSES),
                ):
                    status = record.get(field)
                    if not isinstance(status, str) or status not in allowed:
                        raise ValueError(f'invalid manifest {field}')
                manifest=record
                if manifest.get('download_status')!='ok':reasons.append('download_not_ok')
                if manifest.get('extract_status') not in {'ok','empty'}:reasons.append('extract_not_complete')
                try:
                    audit = load_source_audit(directory, identity, version)
                except FileNotFoundError:
                    if manifest.get('source_asset_policy') == POLICY:
                        raise
                    reasons.append('source_policy_not_applied')
                if audit:
                    measurement_limited = (audit.get('extraction') or {}).get('size_measurement_limited')
                    if not audit.get('archive_scan_complete') and not measurement_limited:
                        reasons.append('archive_scan_incomplete')
                    for record in audit.get('records',[]):
                        if record.get('error') and (record['error']!='plain txt not identified as TeX source'
                                                  or record['original'].lower().endswith('.bib.txt')):
                            reasons.append('unconverted_source_assets');break
            except (OSError,ValueError,KeyError,TypeError) as exc:
                reasons.append('missing_or_invalid_source_audit')
                audit_error=str(exc)
            else:
                audit_error=None
            filtered = [row for row in audit.get('inventory', []) if row['disposition'] == 'filtered']
            status = manifest.get('extract_status')
            if status in ('ok', 'empty') and skipped_core_assets(filtered):
                status = PARTIAL_EXTRACTION
                reasons.append('extract_not_complete')
            candidates = [row['path'] for row in filtered if row.get('source_like')]
            if candidates:
                reasons.append('filtered_source_candidates')
            counts = dict(Counter(row['suffix'] for row in filtered))
            suffixes.update(counts)
            archive = (_retry_archive(run, directory, manifest, audit, reasons)
                       if directory is not None and audit_error is None else None)
            reasons=sorted(set(reasons))
            row=dict(arxiv_id=identity,version=version,extract_status=status,
                policy=audit.get('policy', manifest.get('source_asset_policy')),archive_available=archive is not None,
                filtered_suffix_counts=counts,filtered_source_candidates=candidates,
                unconverted_assets=[r for r in audit.get('records',[]) if r.get('error')],
                warnings=audit.get('warnings',[]),review_reasons=reasons)
            recovery_status = manifest.get('recovery_status') or audit.get('recovery_status')
            if status == PARTIAL_EXTRACTION and ('validation' in audit or recovery_status):
                recovery_status = RECOVERED_PARTIAL
            if isinstance(recovery_status, str):
                row['recovery_status'] = recovery_status
            if audit_error:row['audit_error']=audit_error
            rows.append(row)
            if reasons:
                item=dict(arxiv_id=identity,version=version,paper_dir=str(paper.resolve()),review_reasons=reasons)
                if archive:
                    item['archive'] = archive
                    if audit.get('archive_sha256') is not None:
                        item['archive_sha256'] = audit['archive_sha256'].lower()
                if member_id:item['member_id']=member_id
                retry.append(item)
    return dict(summary=dict(publications=len({r['arxiv_id'] for r in rows}),versions=len(rows),
        extract_status=dict(Counter(r['extract_status'] for r in rows)),
        recovery_status=dict(Counter(r['recovery_status'] for r in rows if 'recovery_status' in r)),
        filtered_suffix_counts=dict(suffixes),review_versions=len(retry),
        retry_archive_available=sum('archive' in r for r in retry),publication_errors=len(errors),
        note='Review candidates, not proof that another extraction can repair every case; PDF-only source is not a parser failure.'),
        versions=rows,publication_errors=errors,retry_plan=retry)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--member-id')
    args=parser.parse_args()
    result=audit_run(args.run_dir,member_id=args.member_id)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.output/'retry_plan.json').write_text(json.dumps(result['retry_plan'],indent=2),encoding='utf-8')
    print(json.dumps(result['summary'],ensure_ascii=True))


if __name__=='__main__':main()
