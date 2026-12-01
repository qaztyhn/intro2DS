"""Read Git metadata for the source tree when it is available."""

import hashlib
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
            "references_sha256": pairing.get("catalog_sha256", {}).get("references.parquet")}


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
