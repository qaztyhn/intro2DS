"""Read the inventory shared by crawler audits and recovery provenance."""

import json

from m1.src.schema import SOURCE_ASSET_POLICY, safe_path


def load_source_audit(directory, identity, version):
    """Read and validate the version identity and report fields before counting."""
    try:
        path = safe_path(directory, 'source_assets_audit.json')
        audit = json.loads(path.read_text(encoding='utf-8'))
        recovered = False
    except FileNotFoundError:
        path = safe_path(directory, 'recovery_provenance.json')
        audit = json.loads(path.read_text(encoding='utf-8'))
        recovered = True
    if (not isinstance(audit, dict) or audit.get('arxiv_id') != identity
            or type(audit.get('version')) is not int or audit['version'] != version
            or audit.get('policy') != SOURCE_ASSET_POLICY):
        raise ValueError(f'audit identity or policy mismatch: {path}')
    extraction = audit.get('extraction')
    if not isinstance(extraction, dict):
        raise ValueError(f'invalid audit extraction: {path}')
    if recovered:
        audit.update(
            inventory=extraction.get('asset_inventory'),
            archive_scan_complete=extraction.get('archive_scan_complete'),
        )
    if type(audit.get('archive_scan_complete')) is not bool:
        raise ValueError(f'invalid audit scan state: {path}')

    inventory = audit.get('inventory')
    if not isinstance(inventory, list) or any(not _inventory_row(row) for row in inventory):
        raise ValueError(f'invalid audit inventory: {path}')
    records = audit.get('records', [])
    if not isinstance(records, list) or any(
        not isinstance(row, dict) or not isinstance(row.get('original'), str)
        or (row.get('error') is not None and not isinstance(row['error'], str))
        for row in records
    ):
        raise ValueError(f'invalid audit conversion records: {path}')
    warnings = audit.get('warnings', [])
    if not isinstance(warnings, list) or any(not isinstance(message, str) for message in warnings):
        raise ValueError(f'invalid audit warnings: {path}')
    return audit


def _inventory_row(row):
    return (
        isinstance(row, dict)
        and isinstance(row.get('path'), str)
        and isinstance(row.get('suffix'), str)
        and row.get('disposition') in ('retained', 'filtered', 'aborted')
        and (row.get('bytes') is None and row['disposition'] != 'retained'
             or type(row.get('bytes')) is int and row['bytes'] >= 0)
        and (row.get('reason') is None or isinstance(row['reason'], str))
        and type(row.get('source_like', False)) is bool
    )
