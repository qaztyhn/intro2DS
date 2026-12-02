"""Snapshot checksums and Git metadata shared by the M3 stages."""

import hashlib
import json
import logging
from pathlib import Path
import re
import subprocess


M2_TABLES = ("bibtex", "elements", "hierarchy")


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def _checksum_map(value):
    return (isinstance(value, dict) and bool(value)
            and all(isinstance(name, str) and name and _digest(digest)
                    for name, digest in value.items()))


def sha256(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def bibtex_checksums(path):
    """Hash a Parquet table (one file or all recursively discovered shards)."""
    path = Path(path)
    if path.is_file():
        return {path.name: sha256(path)}
    files = sorted(path.rglob('*.parquet'))
    if not files:
        raise FileNotFoundError(f'No Parquet under {path}')
    return {p.relative_to(path).as_posix(): sha256(p) for p in files}


def checksums_match(actual, expected, *, single_file):
    """A copied single file may be renamed; shard relative names must stay exact."""
    if not _checksum_map(expected):
        return False
    normalized = {name: digest.lower() for name, digest in expected.items()}
    return (len(normalized) == 1 and list(actual.values()) == list(normalized.values())
            if single_file else actual == normalized)


def read_m2_checksums(payload):
    """Read TV2's table->shard->SHA256 handoff or an M2 benchmark report.

    This reads expected checksums from an existing upstream artifact; it never
    creates an expected snapshot from whatever files happen to exist locally.
    """
    if not isinstance(payload, dict):
        raise ValueError("[M2 snapshot] expected a checksum mapping or M2 benchmark report")
    if "output" in payload:
        output = payload.get("output")
        files = output.get("files", {}) if isinstance(output, dict) else {}
        if not isinstance(files, dict):
            raise ValueError("[M2 snapshot] invalid M2 benchmark output.files")
        payload = {}
        for name in M2_TABLES:
            record = files.get(f"{name}.parquet")
            payload[name] = {f"{name}.parquet": record.get("sha256") if isinstance(record, dict) else None}
    for name in M2_TABLES:
        if not _checksum_map(payload.get(name)):
            raise ValueError(f"[M2 snapshot] missing or invalid {name} checksums in TV2 handoff")
    return {name: {path: digest.lower() for path, digest in payload[name].items()}
            for name in M2_TABLES}


def verify_m2_snapshot(snapshot):
    """Require complete M2 provenance recorded before pairing, not at export."""
    if not isinstance(snapshot, dict):
        raise ValueError("[M2 snapshot] missing snapshot mapping; rerun pairing against the verified TV2 snapshot")
    for name in M2_TABLES:
        if not _checksum_map(snapshot.get(f"{name}_sha256")):
            raise ValueError(f"[M2 snapshot] missing or invalid {name} checksum; rerun pairing and downstream "
                             "stages against the original verified TV2 snapshot")
    if not _digest(snapshot.get("m2_manifest_sha256")):
        raise ValueError("[M2 snapshot] missing or invalid original M2 manifest checksum; rerun pairing "
                         "and downstream stages with --expected-m2-checksums from TV2")


def matching_snapshot(pairing, digest):
    """The matching inputs needed to verify a final member export."""
    return {"pairing_manifest_sha256": digest,
            "bibtex_sha256": pairing.get("bibtex_sha256"),
            "elements_sha256": pairing.get("elements_sha256"),
            "hierarchy_sha256": pairing.get("hierarchy_sha256"),
            "m2_manifest_sha256": pairing.get("m2_manifest_sha256"),
            "references_sha256": pairing.get("catalog_sha256", {}).get("references.parquet"),
            "papers_sha256": pairing.get("catalog_sha256", {}).get("papers.parquet")}


def verify_prepared_manifest(prepared, digest, *, raw_json=None):
    """Verify the exact prepared manifest bytes and their embedded parsed value.

    Older model runs saved only the parsed manifest and its raw digest. The
    official prepare_model_input writer used sorted, indented ASCII JSON with
    a trailing newline; try its LF and Windows CRLF encodings, never a digest
    derived from a different serialization. New runs retain the exact text.
    """
    if not isinstance(prepared, dict) or not isinstance(digest, str):
        raise ValueError("[export] missing prepared_input_manifest_sha256 or manifest")
    if raw_json is not None:
        if not isinstance(raw_json, str):
            raise ValueError("[export] invalid prepared input manifest text")
        try:
            parsed = json.loads(raw_json)
        except (ValueError, TypeError) as exc:
            raise ValueError("[export] invalid prepared input manifest JSON") from exc
        if parsed != prepared:
            raise ValueError("[export] prepared input manifest content differs from embedded manifest")
        candidates = (raw_json.encode("utf-8"),)
    else:
        canonical = json.dumps(prepared, indent=2, sort_keys=True) + "\n"
        candidates = (canonical.encode("utf-8"), canonical.replace("\n", "\r\n").encode("utf-8"))
    if not any(hashlib.sha256(raw).hexdigest() == digest for raw in candidates):
        raise ValueError("[export] prepared_input_manifest_sha256 checksum differs from prepared manifest")


def _git_output(*args: str) -> bytes | None:
    try:
        return subprocess.check_output(
            ["git", *args], cwd=Path(__file__).resolve().parent,
            stderr=subprocess.PIPE, timeout=10,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        logging.getLogger(__name__).debug("Git metadata unavailable for %s: %s", args, exc)
        return None


def git_commit() -> str | None:
    head = _git_output("rev-parse", "HEAD")
    return head.strip().decode("ascii") if head else None


def git_dirty() -> bool | None:
    status = _git_output("status", "--porcelain")
    return bool(status) if status is not None else None
