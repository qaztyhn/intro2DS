import json
import shutil
from pathlib import Path

import pytest

from m1.src.downloader.http import make_manifest
from m1.src.schema import SOURCE_ASSET_POLICY
from m1.src.stages.source_assets import archive_sha256
from m1.src.tools.audit_sources import _retry_archive, audit_run
from m1.src.tools.overlay_recovery import build_overlay
from m1.src.tools.recover_sources import recover_version
from m1.src.tools.size_report import summarize
from m1.tests.test_extract import tar_bytes
from m2.src.parsing.cli import run as parse_run
from m2.src.parsing.pipeline import process_publication_detailed
from m2.src.parsing.profiling import profile_paper, summarize as summarize_profile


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
    (recovered / 'source.archive').write_bytes(br'\documentclass{article}')
    manifest=make_manifest(identity,1)
    manifest.update(download_status='ok',extract_status='ok',source_format='tex',source_files=['main.tex'],
                    archive_path='papers/2507-00001/versions/v1/source.archive')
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


def test_overlay_keeps_run_relative_original_archive_and_redownload(tmp_path, monkeypatch):
    original, plan = fixture(tmp_path)
    identity = plan[0]["arxiv_id"]
    original_run = original.parent.parent
    raw = original_run / "tmp/2507-00001/v2/source.archive"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(br"\documentclass{article}\begin{document}Retained.\end{document}")
    manifest_path = original / "versions/v2/manifest.json"
    manifest = make_manifest(identity, 2)
    manifest.update(download_status="ok", source_format="tex", extract_status="ok",
                    archive_path=raw.relative_to(original_run).as_posix(), archive_bytes=raw.stat().st_size,
                    source_files=["main.tex"])
    manifest_path.write_text(json.dumps(manifest))

    download = br"\documentclass{article}\begin{document}Redownloaded.\end{document}"

    def download_archive(_url, path):
        path.write_bytes(download)
        return {"attempts": 1, "bytes": len(download)}

    monkeypatch.setattr("m1.src.tools.recover_sources.download_original_archive", download_archive)
    recovered_run = tmp_path / "new-recovery"
    result = recover_version({"arxiv_id": identity, "version": 1, "paper_dir": str(original)},
                             recovered_run, download=True)
    assert result["status"] == "recovered"
    recovered_manifest = recovered_run / "papers/2507-00001/versions/v1/manifest.json"
    prior_manifests = {1: recovered_manifest.read_bytes(), 2: manifest_path.read_bytes()}
    overlay = tmp_path / "overlay"
    (provenance,) = build_overlay([dict(plan[0], recovered_run=str(recovered_run))], overlay)
    for version, payload in ((1, download), (2, raw.read_bytes())):
        manifest = overlay / "papers/2507-00001/versions" / f"v{version}" / "manifest.json"
        assert manifest.read_bytes() == prior_manifests[version]
        path = json.loads(manifest.read_bytes())["archive_path"]
        assert (overlay / path).read_bytes() == payload
        assert provenance["archives"][str(version)]["archive_path"] == path
    assert manifest_path.read_bytes() == prior_manifests[2]
    assert recovered_manifest.read_bytes() == prior_manifests[1]
    assert all(row["archive_available"] for row in audit_run(overlay)["versions"] if row["version"] != 3)
    recovered_archive = recovered_run / json.loads(prior_manifests[1])["archive_path"]
    recovered_archive.write_bytes(download.replace(b"Redownloaded.", b"Not the same."))
    rejected = tmp_path / "rejected"
    with pytest.raises(ValueError, match="archive unavailable.*archive_hash_mismatch"):
        build_overlay([dict(plan[0], recovered_run=str(recovered_run))], rejected)
    assert not rejected.exists()


def test_overlay_rejects_unavailable_declared_sibling_archive(tmp_path):
    original, plan = fixture(tmp_path)
    manifest = make_manifest(plan[0]["arxiv_id"], 2)
    manifest.update(download_status="ok", archive_path="tmp/absent.archive")
    (original / "versions/v2/manifest.json").write_text(json.dumps(manifest))
    output = tmp_path / "overlay"
    with pytest.raises(ValueError, match="archive unavailable.*v2"):
        build_overlay(plan, output)
    assert not output.exists()


@pytest.fixture
def provenance_only_recovery(tmp_path):
    original, plan = fixture(tmp_path)
    original_run = original.parent.parent
    recovered_run = Path(plan[0]["recovered_run"])
    version_path = Path("papers/2507-00001/versions/v1")
    recovered = recovered_run / version_path
    archive = original_run / "tmp/2507-00001/v1/source.archive"
    archive.parent.mkdir(parents=True)
    (recovered / "source.archive").rename(archive)

    manifest_path = recovered / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["archive_path"] = None
    manifest["archive_bytes"] = archive.stat().st_size
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    provenance = dict(
        arxiv_id=plan[0]["arxiv_id"], version=1, policy=SOURCE_ASSET_POLICY,
        archive=str(archive), archive_sha256=archive_sha256(archive),
    )
    (recovered / "recovery_provenance.json").write_text(
        json.dumps(provenance, indent=4) + "\n", encoding="utf-8"
    )
    return plan, archive, recovered


def test_overlay_provenance_only_archive_survives_relocation(tmp_path, provenance_only_recovery):
    plan, archive, recovered = provenance_only_recovery
    recovered_run = Path(plan[0]["recovered_run"])
    version_path = recovered.relative_to(recovered_run)
    archive_path = version_path / "source.archive"
    digest = archive_sha256(archive)
    overlay = tmp_path / "overlay"
    (evidence,) = build_overlay(plan, overlay)

    assert archive_sha256(overlay / archive_path) == digest
    for filename in ("manifest.json", "recovery_provenance.json"):
        assert (overlay / version_path / filename).read_bytes() == (recovered / filename).read_bytes()
    assert evidence["archives"]["1"] == dict(
        archive_sha256=digest, provenance="recovery_provenance.json",
        archive_path=archive_path.as_posix(),
    )
    assert evidence["file_sha256"]["versions/v1/source.archive"] == digest
    assert json.loads((overlay / "overlay_manifest.json").read_bytes()) == [evidence]

    relocated = tmp_path / "other-machine" / "overlay"
    relocated.parent.mkdir()
    shutil.move(overlay, relocated)
    shutil.rmtree(tmp_path / "original")
    shutil.rmtree(recovered_run)
    assert not archive.exists()
    version = relocated / version_path
    reasons = []
    found = _retry_archive(
        relocated, version, json.loads((version / "manifest.json").read_bytes()),
        json.loads((version / "recovery_provenance.json").read_bytes()), reasons,
    )
    assert found == str(relocated / archive_path)
    assert not reasons


def test_overlay_rejects_changed_provenance_only_archive(tmp_path, provenance_only_recovery):
    plan, archive, _ = provenance_only_recovery
    archive.write_bytes(b"x" * archive.stat().st_size)
    overlay = tmp_path / "overlay"
    with pytest.raises(ValueError, match="archive unavailable.*archive_hash_mismatch"):
        build_overlay(plan, overlay)
    assert not overlay.exists()


@pytest.mark.parametrize("matches", [True, False], ids=["matching", "mismatched"])
def test_overlay_verifies_existing_provenance_only_archive(tmp_path, provenance_only_recovery, matches):
    plan, archive, recovered = provenance_only_recovery
    existing = recovered / "source.archive"
    payload = archive.read_bytes() if matches else b"x" * archive.stat().st_size
    existing.write_bytes(payload)
    overlay = tmp_path / "overlay"
    if matches:
        (evidence,) = build_overlay(plan, overlay)
        assert (overlay / evidence["archives"]["1"]["archive_path"]).read_bytes() == payload
    else:
        with pytest.raises(ValueError, match="overlay archive verification failed"):
            build_overlay(plan, overlay)
        assert not overlay.exists()
    assert existing.read_bytes() == payload


def test_overlay_checks_provenance_only_archive_size(tmp_path, provenance_only_recovery):
    plan, archive, recovered = provenance_only_recovery
    manifest_path = recovered / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["archive_bytes"] = archive.stat().st_size + 1
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    overlay = tmp_path / "overlay"
    with pytest.raises(ValueError, match="archive size mismatch"):
        build_overlay(plan, overlay)
    assert not overlay.exists()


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
    assert recovered["status"] == "recovered_partial"
    assert recovered["extract_status"] == "partial"
    assert recovered["error_code"] == "CORE_ASSETS_SKIPPED"
    assert [(issue["severity"], issue["code"]) for issue in recovered["validation"]] == [
        ("warning", "CORE_ASSETS_SKIPPED"),
    ]

    overlay = tmp_path / "overlay"
    (evidence,) = build_overlay([dict(plan[0], recovered_run=str(output))], overlay)
    assert evidence["archives"]["1"]["provenance"] == "recovery_provenance.json"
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
    audit = audit_run(overlay)
    assert audit["summary"]["recovery_status"] == {"recovered_partial": 1}
    assert audit["versions"][0]["archive_available"]
    paper, versions = profile_paper(output, identity)
    assert summarize_profile([paper], versions)["counts"]["recovery_status"] == {"recovered_partial": 1}
    subset = summarize(output)["recovery_subset"]
    assert subset["coverage"]["partial_recovered_versions"] == 1
    assert subset["papers_measured"] == 0

    # An older report may have called this a recovery with diagnostics.
    (output / "recovery_report.json").write_text(json.dumps([
        dict(recovered, status="recovered_with_diagnostics"),
    ]))
    ids = tmp_path / "ids.txt"
    ids.write_text(identity + "\n")
    _, qa = parse_run(output, ids, tmp_path / "parsed", "partial", allow_recovered_subset=True)
    scope = qa["recovered_subsets"][0]
    assert scope["recovered_versions"] == [1]
    assert scope["partial_recovered_versions"] == [1]
    assert scope["complete_recovered_versions"] == []
    assert scope["attempt_status_by_version"] == {"1": "recovered_partial"}
