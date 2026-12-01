"""Read Git metadata for the source tree when it is available."""

import logging
from pathlib import Path
import subprocess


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
