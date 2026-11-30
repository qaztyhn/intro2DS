import json
import shutil
from pathlib import Path

import pytest

from m1.src.downloader.http import make_manifest
from m1.src.tools.overlay_recovery import build_overlay
from m1.src.tools.recover_sources import recover_version
from m1.tests.test_extract import tar_bytes
from m2.src.parsing.pipeline import process_publication_detailed


def fixture(tmp_path):
    identity='2507.00001'
    original=tmp_path/'original/papers/2507-00001'
    original.mkdir(parents=True)
    metadata={'arxiv_id':identity,'versions':[1,2,3],'title':'Original publication'}
    (original/'metadata.json').write_text(json.dumps(metadata),encoding='utf-8')
    (original/'references.json').write_text('[{"source":"unchanged"}]',encoding='utf-8')
    for number in [1,2]:
        version=original/'versions'/f'v{number}';(version/'source').mkdir(parents=True)
        (version/'source/main.tex').write_text(f'old version {number}',encoding='utf-8')
        (version/'manifest.json').write_text('{}',encoding='utf-8')
    recovered=tmp_path/'recovered/papers/2507-00001/versions/v1'
    (recovered/'source').mkdir(parents=True)
    (recovered/'source/main.tex').write_text('recovered body',encoding='utf-8')
    manifest=make_manifest(identity,1)
    manifest.update(download_status='ok',extract_status='ok',source_format='tex',source_files=['main.tex'])
    (recovered/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    return original,[dict(arxiv_id=identity,version=1,paper_dir=str(original),recovered_run=str(tmp_path/'recovered'))]


def test_overlay_preserves_sibling_versions_metadata_and_missing_version_declaration(tmp_path):
    original,plan=fixture(tmp_path)
    report=build_overlay(plan,tmp_path/'overlay')
    paper=tmp_path/'overlay/papers/2507-00001'
    assert (paper/'metadata.json').read_bytes()==(original/'metadata.json').read_bytes()
    assert (paper/'references.json').read_bytes()==(original/'references.json').read_bytes()
    assert (paper/'versions/v2/source/main.tex').read_text()=='old version 2'
    assert (paper/'versions/v1/source/main.tex').read_text()=='recovered body'
    assert (original/'versions/v1/source/main.tex').read_text()=='old version 1'
    assert report[0]['versions']==[1,2,3]
    assert not (paper/'versions/v3').exists()


def test_invalid_recovery_is_rejected_before_creating_output(tmp_path):
    _,plan=fixture(tmp_path)
    (tmp_path/'recovered/papers/2507-00001/versions/v1/source/main.tex').unlink()
    with pytest.raises(ValueError,match='invalid recovered manifest'):
        build_overlay(plan,tmp_path/'overlay')
    assert not (tmp_path/'overlay').exists()


def test_overlay_rejects_duplicates_and_existing_destination(tmp_path):
    _,plan=fixture(tmp_path)
    with pytest.raises(ValueError,match='duplicate replacement'):
        build_overlay(plan*2,tmp_path/'overlay')
    with pytest.raises(FileExistsError):
        build_overlay(plan,tmp_path/'original')


def test_overlay_detects_same_size_change_in_copied_replacement(tmp_path, monkeypatch):
    original, plan = fixture(tmp_path)
    recovered = Path(plan[0]["recovered_run"]) / "papers/2507-00001/versions/v1"
    copytree = shutil.copytree

    def copy_with_corruption(source, destination, *args, **kwargs):
        result = copytree(source, destination, *args, **kwargs)
        if Path(source) == recovered:
            (Path(destination) / "source/main.tex").write_bytes(b"corrupted body")
        return result

    monkeypatch.setattr("m1.src.tools.overlay_recovery.shutil.copytree", copy_with_corruption)
    output = tmp_path / "overlay"
    with pytest.raises(RuntimeError, match="overlay byte verification failed"):
        build_overlay(plan, output)
    assert not output.exists()
    assert not list(tmp_path.glob(".overlay-*"))
    assert (recovered / "source/main.tex").read_bytes() == b"recovered body"
    assert (original / "versions/v1/source/main.tex").read_text() == "old version 1"


def test_overlay_accepts_recovery_warning_and_preserves_bbl_and_dependencies(tmp_path):
    original, plan = fixture(tmp_path)
    identity = plan[0]["arxiv_id"]
    output = tmp_path / "new-recovery"
    archive = tmp_path / "source.archive"
    bbl = (br"\entry{x}{article}{}\field{title}{A Recovered Reference}"
           br"\field{year}{2025}\endentry")
    child = b"A retained dependency."
    archive.write_bytes(tar_bytes({
        "main.tex": (br"\documentclass{article}\begin{document}\input{section.inc}"
                     br"See \cite{x}.\bibliography{absent}\end{document}"),
        "section.inc": child,
        "main.bbl": bbl,
        "../unsafe.bib": b"@article{unsafe,title={Excluded}}",
    }))
    item = {"arxiv_id": identity, "version": 1, "archive": str(archive), "paper_dir": str(original)}
    recovered = recover_version(item, output)
    assert recovered["status"] == "recovered_with_diagnostics"
    assert [(issue["severity"], issue["code"]) for issue in recovered["validation"]] == [
        ("warning", "CORE_ASSETS_SKIPPED"),
    ]

    overlay = tmp_path / "overlay"
    build_overlay([dict(plan[0], recovered_run=str(output))], overlay)
    version = overlay / "papers/2507-00001/versions/v1"
    assert (version / "original_assets/main.bbl").read_bytes() == bbl
    assert (version / "original_assets/section.inc").read_bytes() == child
    assert (version / "recovery_provenance.json").read_bytes() == (
        output / "papers/2507-00001/versions/v1/recovery_provenance.json"
    ).read_bytes()
    assert (version.parent.parent / "metadata.json").read_bytes() == (original / "metadata.json").read_bytes()
    result = process_publication_detailed(overlay, identity)
    assert result.version_status[0]["status"] == "partial"
    assert [row["version"] for row in result.version_status] == [1, 2, 3]
    assert any("A retained dependency" in row["content"] for row in result.elements)
    assert [(row["citation_key"], row["title"]) for row in result.bibtex] == [("x", "A Recovered Reference")]
