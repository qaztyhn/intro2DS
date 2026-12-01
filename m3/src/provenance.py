"""Read Git metadata for the source tree when it is available."""

import hashlib
import json
import logging
from pathlib import Path
import subprocess


def sha256(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def bibtex_checksums(path):
    path = Path(path)
    if path.is_file():
        return {path.name: sha256(path)}
    files = sorted(path.rglob('*.parquet'))
    if not files:
        raise FileNotFoundError(f'No Parquet under {path}')
    return {p.relative_to(path).as_posix(): sha256(p) for p in files}


def matching_snapshot(pairing, digest):
    """The matching inputs needed to verify a final member export."""
    return {"pairing_manifest_sha256": digest,
            "bibtex_sha256": pairing.get("bibtex_sha256"),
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
