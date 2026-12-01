import json
from pathlib import Path
import subprocess

import pytest

from m3.src import provenance
from m3.src.labeling import run_labeling
from m3.tests.test_labels import write_runner_inputs


@pytest.mark.parametrize("error", [
    subprocess.CalledProcessError(128, "git"),
    FileNotFoundError("git"),
    subprocess.TimeoutExpired("git", 10),
])
def test_git_errors_return_none(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "check_output", fail)
    assert provenance.git_commit() is None
    assert provenance.git_dirty() is None


def test_git_uses_source_directory_from_nonrepo_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(provenance.__file__).resolve().parent)
    head, dirty = provenance.git_commit(), provenance.git_dirty()
    monkeypatch.chdir(tmp_path)
    assert provenance.git_commit() == head
    assert provenance.git_dirty() == dirty


def test_labeling_completes_without_git(tmp_path, monkeypatch):
    inputs, gold = write_runner_inputs(tmp_path)
    output = tmp_path / "complete"

    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "check_output", missing_git)
    result = run_labeling(input_dir=inputs, manual_csvs=[gold], output_dir=output)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert result["complete"] is True and result["labels"] == 103
    assert manifest == result
    assert manifest["commit"] is None and manifest["git_dirty"] is None
