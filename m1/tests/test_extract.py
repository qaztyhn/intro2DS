"""Small offline source fixtures; no arXiv requests."""

import gzip
import io
import random
import tarfile
import zipfile

import pytest

from m1.src.utils.common import EventLogger, read_json, write_json_atomic
from m1.src.downloader.http import make_manifest
from m1.src.stages.extract import ExtractionLimits, extract_paper, extract_source, extract_version
from m1.src.schema import paper_directory
from m1.src.utils.errors import CrawlError
from m1.src import metrics

TEX = b"\\documentclass{article}\r\n% original bytes \xff\r\n\\includegraphics{a}\n"


def tar_bytes(files, *, fmt=tarfile.PAX_FORMAT):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=fmt) as archive:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return stream.getvalue()


def extract(tmp_path, content, **kwargs):
    archive = tmp_path / "source.archive"
    archive.write_bytes(content)
    output = tmp_path / "source"
    return extract_source(archive, output, **kwargs), output


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("fmt", [tarfile.PAX_FORMAT, tarfile.USTAR_FORMAT, tarfile.GNU_FORMAT])
def test_tar_preserves_bytes_paths_and_measures_all_files(tmp_path, compressed, fmt):
    files = {"main.tex": TEX, "sections/a.tex": b"a", "bib/refs.bib": b"@article{x}",
             "fig/a.png": b"image", "style.sty": b"style"}
    payload = tar_bytes(files, fmt=fmt)
    if compressed:
        payload = gzip.compress(payload)
    result, output = extract(tmp_path, payload)
    assert result["extract_status"] == "ok"
    assert result["source_format"] == ("tar.gz" if compressed else "tar")
    assert result["archive_bytes"] == len(payload)
    assert result["unpacked_total_bytes"] == sum(map(len, files.values()))
    assert result["kept_source_bytes"] == len(TEX) + 1 + len(b"@article{x}")
    assert result["source_files"] == ["bib/refs.bib", "main.tex", "sections/a.tex"]
    for name in result["source_files"]:
        assert (output / name).read_bytes() == files[name]
    assert not (output / "fig").exists()


@pytest.mark.parametrize("compressed", [False, True])
def test_single_tex_detected_by_content(tmp_path, compressed):
    result, output = extract(tmp_path, gzip.compress(TEX) if compressed else TEX)
    assert result["extract_status"] == "ok"
    assert result["source_format"] == ("gz" if compressed else "tex")
    assert (output / "main.tex").read_bytes() == TEX


@pytest.mark.parametrize(
    "content",
    [
        tar_bytes({"x.png": b"abc"}),
        tar_bytes({"ref.bib": b"@article{x}"}),
        tar_bytes({}),
        b"%PDF-1.4\nfixture",
        gzip.compress(b"%PDF-1.4\nfixture")
    ],
    ids=["tar_png", "tar_bib", "tar_empty", "pdf", "gzip_pdf"]
)
def test_valid_without_tex_is_empty(tmp_path, content):
    result, output = extract(tmp_path, content)
    assert result["extract_status"] == "empty"
    assert result["error_code"] == "NO_TEX_SOURCE"
    assert output.is_dir()


@pytest.mark.parametrize(
    "content,code",
    [
        (b"\x1f\x8bbroken", "CORRUPT_SOURCE"),
        (gzip.compress(TEX)[:-5], "CORRUPT_SOURCE"),
        (tar_bytes({"main.tex": TEX})[:520], "CORRUPT_SOURCE"),
        (b"PK\x03\x04zip", "UNSUPPORTED_FORMAT"),
        (b"<html>\\begin{document}error</html>", "UNSUPPORTED_FORMAT"),
        (b"arbitrary text", "UNSUPPORTED_FORMAT"),
    ],
    ids=[
        "bad_gzip",
        "truncated_gzip",
        "truncated_tar",
        "zip",
        "html",
        "plain_text",
    ],
)
def test_bad_input_never_publishes_partial_source(tmp_path, content, code):
    result, output = extract(tmp_path, content)
    assert result["extract_status"] == "failed"
    assert result["error_code"] == code
    assert result["kept_source_bytes"] is None
    assert not output.exists()
    assert not list(tmp_path.glob(".extract-*"))


@pytest.mark.parametrize("name", ["../escape.tex", "/escape.tex", "a/../../x.tex",
                                 "C:/x.tex", "a\\..\\x.tex", "\\x.tex", "../x.tex\t"])
def test_skips_unsafe_regular_core_paths(tmp_path, name):
    result, output = extract(tmp_path, tar_bytes({"main.tex": TEX, name: b"bad"}))
    assert result["extract_status"] == "partial"
    assert result["error_code"] == "CORE_ASSETS_SKIPPED"
    assert result["skipped_core_assets"] == [name]
    assert result["source_files"] == ["main.tex"]
    assert [path.name for path in output.iterdir()] == ["main.tex"]
    row = next(r for r in result["asset_inventory"] if r["path"] == name)
    assert row["disposition"] == "filtered"
    assert row["reason"] == "unsafe_entry_skipped" and row["source_like"]


@pytest.mark.parametrize("name", ["a\\b.tex", "x\r.tex", "notes.txt\t"])
def test_nonportable_regular_name_is_audited_without_rewriting(tmp_path, name):
    result, output = extract(tmp_path, tar_bytes({"main.tex": TEX, name: b"bad"}))
    assert result["extract_status"] == ("partial" if name.endswith(".tex") else "ok"), result
    assert result["source_files"] == ["main.tex"]
    assert [path.name for path in output.iterdir()] == ["main.tex"]
    row = next(r for r in result["asset_inventory"] if r["path"] == name)
    assert row["reason"] == "unsafe_entry_skipped"
    assert row["source_like"] == name.endswith(".tex")


@pytest.mark.parametrize("entry_type", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE,
                                       tarfile.CHRTYPE, tarfile.BLKTYPE])
def test_rejects_links_and_special_entries(tmp_path, entry_type):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        entry = tarfile.TarInfo("unsafe.tex")
        entry.type, entry.linkname = entry_type, "../../outside"
        archive.addfile(entry)
    result, output = extract(tmp_path, stream.getvalue())
    assert result["extract_status"] == "failed"
    assert not output.exists()


@pytest.mark.parametrize("limits", [ExtractionLimits(max_archive_bytes=5),
                                   ExtractionLimits(max_file_bytes=5),
                                   ExtractionLimits(max_unpacked_bytes=5),
                                   ExtractionLimits(max_members=1)])
def test_resource_limits(tmp_path, limits):
    result, output = extract(tmp_path, tar_bytes({"main.tex": TEX, "x.bib": b"x"}), limits=limits)
    expected = "CORE_FILE_TOO_LARGE" if limits.max_file_bytes == 5 else "CORRUPT_SOURCE"
    assert result["error_code"] == expected
    assert not output.exists()


BIG_PDF = b"%PDF-1.4\n" + random.Random(0).randbytes(4096)
TINY_LIMITS = ExtractionLimits(max_archive_bytes=100, max_unpacked_bytes=100,
                               max_file_bytes=100, max_members=10)


@pytest.mark.parametrize("compressed", [False, True], ids=["pdf", "gzip_pdf"])
def test_pdf_over_every_limit_is_empty_not_failed(tmp_path, compressed):
    content = gzip.compress(BIG_PDF) if compressed else BIG_PDF
    assert len(content) > TINY_LIMITS.max_archive_bytes
    result, output = extract(tmp_path, content, limits=TINY_LIMITS)
    assert result["extract_status"] == "empty"
    assert result["error_code"] == "NO_TEX_SOURCE"
    assert result["source_format"] == ("gz" if compressed else "pdf")
    assert result["source_files"] == []
    if compressed:
        assert result["unpacked_total_bytes"] is None
        assert not result["archive_scan_complete"]
        assert result["asset_inventory"][0]["reason"] == "pdf_measurement_limit"
    else:
        assert result["unpacked_total_bytes"] == len(BIG_PDF)
    assert result["kept_source_bytes"] == 0
    assert output.is_dir() and not any(output.iterdir())


def test_truncated_gzip_pdf_still_fails(tmp_path):
    result, output = extract(tmp_path, gzip.compress(BIG_PDF)[:-5])
    assert result["extract_status"] == "failed"
    assert result["archive_integrity_failed"]
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


def test_recognized_docx_has_an_empty_record(tmp_path):
    stream = io.BytesIO()
    content_types = (b'<Types><Override PartName="/word/document.xml" ContentType='
                     b'"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                     b'</Types>')
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        for name in ("_rels/.rels", "word/document.xml"):
            archive.writestr(name, "<doc/>")
    result, output = extract(tmp_path, stream.getvalue())
    assert (result["extract_status"], result["source_format"]) == ("empty", "docx")
    assert result["error_code"] == "NO_TEX_SOURCE"
    assert result["unpacked_total_bytes"] == len(content_types) + 12
    assert output.is_dir() and not list(output.iterdir())


def test_corrupt_tar_header_marks_cached_archive_for_redownload(tmp_path):
    contents = bytearray(tar_bytes({"main.tex": TEX}))
    contents[0] ^= 1  # Keep the format marker and invalidate the header checksum.
    cfg, _, _ = seed_version(tmp_path, content=bytes(contents))
    manifest = extract_version(cfg, "2507.01659", 1)
    assert manifest["error_code"] == "CORRUPT_SOURCE"
    assert manifest["archive_integrity_failed"]


def test_gzip_expansion_limit(tmp_path):
    limits = ExtractionLimits(max_unpacked_bytes=10, max_members=1)
    result, output = extract(tmp_path, gzip.compress(b"x" * (2 * 1024 * 1024)), limits=limits)
    assert result["extract_status"] == "failed"
    assert not output.exists()


def test_v7_tar_without_ustar_magic(tmp_path):
    # V7 uses the same basic header/checksum but has no ustar marker.
    data = bytearray(tar_bytes({"main.tex": TEX}))
    data[257:512] = b"\0" * 255
    data[148:156] = b" " * 8
    data[148:156] = f"{sum(data[:512]):06o}\0 ".encode("ascii")
    result, output = extract(tmp_path, bytes(data))
    assert result["extract_status"] == "ok"
    assert (output / "main.tex").read_bytes() == TEX


def test_duplicate_normalized_tar_paths(tmp_path):
    result, output = extract(tmp_path, tar_bytes({"main.tex": TEX, "./main.tex": TEX}))
    assert result["extract_status"] == "failed"
    assert not output.exists()


def test_large_pax_header_is_bounded_before_member_is_loaded(tmp_path):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        member = tarfile.TarInfo("main.tex")
        member.size = len(TEX)
        member.pax_headers = {"comment": "x" * (1024 * 1024 + 1)}
        archive.addfile(member, io.BytesIO(TEX))
    result, output = extract(tmp_path, stream.getvalue())
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


def test_existing_output_and_symlink_are_preserved(tmp_path):
    output = tmp_path / "source"
    output.mkdir()
    (output / "old.tex").write_bytes(TEX)
    result, _ = extract(tmp_path, TEX)
    assert result["extract_status"] == "failed"
    assert (output / "old.tex").read_bytes() == TEX
    (tmp_path / "link").symlink_to(output, target_is_directory=True)
    assert extract_source(tmp_path / "source.archive", tmp_path / "link")["extract_status"] == "failed"


def seed_version(tmp_path, arxiv_id="2507.01659", version=1, content=TEX):
    cfg = {"output_root": tmp_path, "run_id": "offline"}
    paper = paper_directory(cfg, arxiv_id)
    archive = tmp_path / "offline" / "tmp" / f"v{version}" / "source.archive"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(content)
    manifest = make_manifest(arxiv_id, version)
    manifest.update(download_status="ok", archive_path=archive.relative_to(tmp_path / "offline").as_posix(),
                    archive_bytes=len(content), source_format="unknown")
    write_json_atomic(paper / "versions" / f"v{version}" / "manifest.json", manifest)
    return cfg, paper, archive


def test_manifest_resume_without_archive_and_old_id(tmp_path):
    cfg, paper, archive = seed_version(tmp_path, "hep-th/9901001")
    result = extract_version(cfg, "hep-th/9901001", 1)
    assert result["arxiv_id"] == "hep-th/9901001"
    assert result["parse_status"] == "pending"
    archive.unlink()
    assert extract_version(cfg, "hep-th/9901001", 1) == result
    path = paper / "versions/v1/manifest.json"
    before = path.read_bytes()
    (paper / "versions/v1/source/main.tex").unlink()
    with pytest.raises(CrawlError):
        extract_version(cfg, "hep-th/9901001", 1)
    assert path.read_bytes() == before


def test_resume_after_source_published_but_manifest_write_interrupted(tmp_path, monkeypatch):
    cfg, paper, _ = seed_version(tmp_path)
    import m1.src.stages.extract as module
    original = module.write_json_atomic
    def interrupted(*args):
        raise OSError("interrupted manifest write")
    monkeypatch.setattr(module, "write_json_atomic", interrupted)
    with pytest.raises(OSError):
        extract_version(cfg, "2507.01659", 1)
    source = paper / "versions/v1/source/main.tex"
    inode = source.stat().st_ino
    monkeypatch.setattr(module, "write_json_atomic", original)
    assert extract_version(cfg, "2507.01659", 1)["extract_status"] == "ok"
    assert source.stat().st_ino == inode
    assert source.read_bytes() == TEX


def test_retry_never_overwrites_different_existing_source(tmp_path):
    cfg, paper, _ = seed_version(tmp_path)
    source = paper / "versions/v1/source/main.tex"
    source.parent.mkdir()
    source.write_bytes(b"existing different data")
    result = extract_version(cfg, "2507.01659", 1)
    assert result["extract_status"] == "failed"
    assert source.read_bytes() == b"existing different data"


def test_missing_archive_keeps_previously_measured_size(tmp_path):
    cfg, _, archive = seed_version(tmp_path)
    archive.unlink()
    result = extract_version(cfg, "2507.01659", 1)
    assert result["extract_status"] == "failed"
    assert result["archive_bytes"] == len(TEX)


def test_hook_finishes_other_versions_before_reporting_failure(tmp_path):
    cfg, paper, _ = seed_version(tmp_path, version=1, content=b"bad")
    seed_version(tmp_path, version=2)
    write_json_atomic(paper / "metadata.json", {"status": "ok", "versions": [1, 2]})
    logger = EventLogger(tmp_path / "events.jsonl", "offline")
    with pytest.raises(CrawlError):
        extract_paper(cfg, "2507.01659", logger)
    assert read_json(paper / "versions/v1/manifest.json")["extract_status"] == "failed"
    assert read_json(paper / "versions/v2/manifest.json")["extract_status"] == "ok"

def test_hook_measures_each_version_when_metrics_logger_is_given(tmp_path):
    cfg, paper, _ = seed_version(tmp_path, version=1)
    seed_version(tmp_path, version=2)
    write_json_atomic(paper / "metadata.json", {"status": "ok", "versions": [1, 2]})
    logger = EventLogger(tmp_path / "events.jsonl", "offline")
    metrics_logger = metrics.EventLogger(tmp_path / "metrics_events.jsonl", "offline")
    extract_paper(cfg, "2507.01659", logger, metrics_logger=metrics_logger)
    events = metrics.read_events(tmp_path / "metrics_events.jsonl")
    finished = [e for e in events if e["stage"] == "extract" and e["event"] == "finished"]
    assert [e["version"] for e in finished] == [1, 2]
    assert {e["status"] for e in finished} == {"ok"}
    assert {e["arxiv_id"] for e in finished} == {"2507.01659"}

def test_header_budget_is_per_member_not_per_archive(tmp_path):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for index in range(6):
            data = bytes([index]) * (300 * 1024)  # 6 members x 300 KiB, well over 1 MiB in total
            member = tarfile.TarInfo(f"figure{index}.pdf")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        archive.addfile(tarfile.TarInfo("main.tex"), io.BytesIO(b""))
        tex = tarfile.TarInfo("paper.tex")
        tex.size = len(TEX)
        archive.addfile(tex, io.BytesIO(TEX))
    result, output = extract(tmp_path, stream.getvalue())
    assert result["error_code"] is None
    assert result["extract_status"] == "ok"

def test_bbl_retained_and_validated(tmp_path):
    from m1.src.stages.validation import validate_manifest
    bbl = b"\\begin{thebibliography}{1}\n\\bibitem{k} A Author.\n\\end{thebibliography}"
    data = tar_bytes({"main.tex": TEX, "main.bbl": bbl, "figure.png": b"picture"})
    result, output = extract(tmp_path, data)
    assert result["extract_status"] == "ok"
    assert result["source_files"] == ["main.bbl", "main.tex"]
    assert (output / "main.bbl").read_bytes() == bbl
    assert result["kept_source_bytes"] == len(TEX) + len(bbl)
    manifest = make_manifest("2507.01659", 1)
    manifest.update(download_status="ok", extract_status="ok", source_format="tar",
                    source_files=result["source_files"], archive_bytes=len(data),
                    unpacked_total_bytes=result["unpacked_total_bytes"],
                    kept_source_bytes=result["kept_source_bytes"], error_code=None)
    assert not [i for i in validate_manifest(manifest, arxiv_id="2507.01659",
              version=1, source_dir=output) if i["severity"] == "error"]


def test_bbl_only_is_still_no_tex(tmp_path):
    result, output = extract(tmp_path, tar_bytes({"refs.bbl": b"\\bibitem{k} x"}))
    assert result["extract_status"] == "empty"
    assert result["error_code"] == "NO_TEX_SOURCE"
    assert result["source_files"] == ["refs.bbl"]
    assert (output / "refs.bbl").is_file()


def _tar_entries(entries):
    """Build a tar with repeated paths, directories and special entries."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, content, kind in entries:
            member = tarfile.TarInfo(name)
            if kind == tarfile.REGTYPE:
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
            else:
                member.type = kind
                member.linkname = "../outside"
                archive.addfile(member)
    return stream.getvalue()


@pytest.mark.parametrize("directory", ["sub.tex/", "figs.bib/"])
def test_directory_with_source_suffix_is_not_a_source_file(tmp_path, directory):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        (directory, None, tarfile.DIRTYPE),
        (directory + "a.png", b"figure", tarfile.REGTYPE),
    ])
    result, output = extract(tmp_path, data)
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["main.tex"]
    assert (output / "main.tex").read_bytes() == TEX
    assert not (output / directory).exists()


def test_unsafe_directory_and_its_file_have_separate_reasons(tmp_path):
    result, _ = extract(tmp_path, _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("../figs/", None, tarfile.DIRTYPE),
        ("../figs/figure.png", b"figure", tarfile.REGTYPE),
    ]))
    assert result["extract_status"] == "ok", result
    assert {r["path"]: r["reason"] for r in result["asset_inventory"]} == {
        "main.tex": "selected_source_asset",
        "../figs": "unsafe_directory_skipped",
        "../figs/figure.png": "unsafe_entry_skipped",
    }


@pytest.mark.parametrize("kind", [
    tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE,
    tarfile.CHRTYPE, tarfile.BLKTYPE,
])
def test_unsafe_non_source_member_is_skipped_with_inventory(tmp_path, kind):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("figure.png", None, kind),
    ])
    result, output = extract(tmp_path, data)
    assert result["extract_status"] == "ok", result
    assert (output / "main.tex").read_bytes() == TEX
    assert not (output / "figure.png").exists()
    assert any(row["path"] == "figure.png" and
               row["reason"] == "unsafe_entry_skipped"
               for row in result["asset_inventory"])


def test_duplicate_filtered_figure_is_skipped_not_published(tmp_path):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("figure.png", b"first", tarfile.REGTYPE),
        ("figure.png", b"second", tarfile.REGTYPE),
    ])
    result, output = extract(tmp_path, data)
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["main.tex"]
    assert (output / "main.tex").read_bytes() == TEX
    assert not (output / "figure.png").exists()
    rows = [r for r in result["asset_inventory"] if r["path"] == "figure.png"]
    assert len(rows) == 2
    assert all(r["reason"] == "unsafe_entry_skipped" for r in rows)


def test_traversal_filtered_figure_is_audited_and_never_written(tmp_path):
    result, output = extract(
        tmp_path,
        _tar_entries([
            ("main.tex", TEX, tarfile.REGTYPE),
            ("../figure.png", b"do-not-write", tarfile.REGTYPE),
        ]),
    )
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["main.tex"]
    assert not (tmp_path / "figure.png").exists()
    assert any(row["path"] == "../figure.png" and
               row["reason"] == "unsafe_entry_skipped"
               for row in result["asset_inventory"])
    assert (output / "main.tex").read_bytes() == TEX


def test_duplicate_preserve_candidate_is_removed_before_selection(tmp_path):
    candidates_seen = []

    def select(stage, candidates):
        candidates_seen.append(set(candidates))
        return candidates

    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("unknown.dat", b"first content", tarfile.REGTYPE),
        ("unknown.dat", b"second content", tarfile.REGTYPE),
        ("other.dat", b"valid text", tarfile.REGTYPE),
    ])
    result, output = extract(
        tmp_path, data, select_extra=select,
        extra_candidate=lambda name, head: name.endswith(".dat"),
    )
    assert result["extract_status"] == "ok", result
    assert candidates_seen == [{"other.dat"}]
    assert result["source_files"] == ["main.tex", "other.dat"]
    assert not (output / "unknown.dat").exists()
    assert (output / "other.dat").read_bytes() == b"valid text"
    rows = [r for r in result["asset_inventory"] if r["path"] == "unknown.dat"]
    assert len(rows) == 2
    assert all(r["reason"] == "unsafe_entry_skipped" for r in rows)


@pytest.mark.parametrize("entry_type", [
    tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE,
])
def test_unsafe_selected_source_remains_fail_closed(tmp_path, entry_type):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("refs.bib", None, entry_type),
    ])
    result, output = extract(tmp_path, data)
    assert result["extract_status"] == "failed"
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


@pytest.mark.parametrize("bad_path", ["../refs.bib", "a/../../oops.tex"])
def test_traversal_selected_special_source_remains_fail_closed(tmp_path, bad_path):
    result, output = extract(tmp_path, _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        (bad_path, None, tarfile.SYMTYPE),
    ]))
    assert result["extract_status"] == "failed"
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


def test_duplicate_selected_source_remains_fail_closed(tmp_path):
    result, output = extract(tmp_path, _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("refs.bib", b"@article{first}", tarfile.REGTYPE),
        ("./refs.bib", b"@article{second}", tarfile.REGTYPE),
    ]))
    assert result["extract_status"] == "failed"
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


def _scaled_limits(**overrides):
    settings = dict(
        max_archive_bytes=100_000,
        max_unpacked_bytes=2048,
        max_file_bytes=128,
        max_members=32,
        max_staged_bytes=256,
    )
    settings.update(overrides)
    return ExtractionLimits(**settings)


@pytest.mark.parametrize("compressed", [False, True], ids=["tar", "tar-gz"])
def test_single_filtered_image_over_per_file_limit_is_safe(tmp_path, compressed):
    # Scaled analogue of 1 x 70 MB image with 64 MB source-file limit.
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("figure.png", b"x" * 150, tarfile.REGTYPE),
    ])
    if compressed:
        data = gzip.compress(data)
    result, output = extract(tmp_path, data, limits=_scaled_limits())
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["main.tex"]
    assert result["unpacked_total_bytes"] == len(TEX) + 150
    assert result["kept_source_bytes"] == len(TEX)
    assert (output / "main.tex").read_bytes() == TEX


@pytest.mark.parametrize("compressed", [False, True], ids=["tar", "tar-gz"])
def test_many_filtered_figures_over_staging_limit_still_succeed(tmp_path, compressed):
    # Scaled analogue of 10 x 60 MB figures: aggregate > staging budget,
    # but filtered image payloads never enter staging.
    items = [("main.tex", TEX, tarfile.REGTYPE)]
    items += [(f"fig{i}.png", b"x" * 110, tarfile.REGTYPE) for i in range(10)]
    data = _tar_entries(items)
    if compressed:
        data = gzip.compress(data)
    result, output = extract(tmp_path, data, limits=_scaled_limits())
    assert result["extract_status"] == "ok", result
    assert result["unpacked_total_bytes"] == len(TEX) + 1100
    assert result["kept_source_bytes"] == len(TEX)
    assert (output / "main.tex").read_bytes() == TEX
    assert len(result["asset_inventory"]) == 11


def test_archive_wide_member_budget_still_rejects_filtered_figures(tmp_path):
    data = _tar_entries([("main.tex", TEX, tarfile.REGTYPE)] +
                        [(f"fig{i}.png", b"x" * 110, tarfile.REGTYPE)
                         for i in range(10)])
    result, output = extract(tmp_path, data, limits=_scaled_limits(max_unpacked_bytes=400))
    assert result["extract_status"] == "failed"
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


@pytest.mark.parametrize("name", ["appendix.tex", "refs.bib", "refs.bbl", "00README.json"])
def test_large_core_file_still_fails_per_file_limit(tmp_path, name):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        (name, b"x" * 150, tarfile.REGTYPE),
    ])
    result, output = extract(tmp_path, data, limits=_scaled_limits(),
                             source_names={"00README.json"})
    assert result["extract_status"] == "failed"
    assert result["error_code"] == "CORE_FILE_TOO_LARGE"
    assert [(row["path"], row["disposition"], row["reason"])
            for row in result["asset_inventory"]] == [
        ("main.tex", "aborted", "extraction_aborted"),
        (name, "aborted", "core_file_too_large"),
    ]
    assert not output.exists()


def test_staging_budget_rejects_selected_sources(tmp_path):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("extra.tex", b"x" * 120, tarfile.REGTYPE),
    ])
    result, output = extract(tmp_path, data, limits=_scaled_limits(max_staged_bytes=len(TEX) + 119))
    assert result["extract_status"] == "failed"
    assert result["error_code"] == "CORRUPT_SOURCE"
    assert not output.exists()


def test_large_preserve_candidate_is_skipped_with_inventory(tmp_path):
    data = _tar_entries([
        ("main.tex", TEX, tarfile.REGTYPE),
        ("unknown.dat", b"candidate" * 20, tarfile.REGTYPE),
    ])
    result, output = extract(
        tmp_path, data, limits=_scaled_limits(),
        select_extra=lambda stage, candidates: candidates,
        extra_candidate=lambda name, head: name == "unknown.dat",
    )
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["main.tex"]
    assert result["unpacked_total_bytes"] == len(TEX) + 180
    assert result["kept_source_bytes"] == len(TEX)
    assert (output / "main.tex").read_bytes() == TEX
    candidate = result["asset_inventory"][1]
    assert candidate["reason"] == "oversize_optional_asset"
    assert candidate["size_limit"] == "per_file"


@pytest.mark.parametrize("core_first", [True, False])
@pytest.mark.parametrize("overflow_name", ["results.txt", "unknown.dat"])
@pytest.mark.parametrize("style_first", [True, False])
@pytest.mark.parametrize("compressed", [True, False])
def test_optional_staging_overflow_never_blocks_core(tmp_path, core_first, overflow_name,
                                                    style_first, compressed):
    core = ("main.tex", TEX, tarfile.REGTYPE)
    optional = [("local.sty", b"x" * 40, tarfile.REGTYPE),
                (overflow_name, b"x" * 40, tarfile.REGTYPE)]
    if not style_first:
        optional.reverse()
    data = _tar_entries([core, *optional] if core_first else [*optional, core])
    if compressed:
        data = gzip.compress(data)
    result, output = extract(
        tmp_path, data, limits=_scaled_limits(max_staged_bytes=len(TEX) + 40),
        optional_suffixes={".txt", ".sty"}, preferred_optional_suffixes={".sty"},
        select_extra=lambda stage, candidates: candidates,
    )
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["local.sty", "main.tex"]
    assert result["kept_source_bytes"] == len(TEX) + 40
    assert result["unpacked_total_bytes"] == len(TEX) + 80
    assert (output / "main.tex").read_bytes() == TEX
    assert not (output / overflow_name).exists()
    row = next(r for r in result["asset_inventory"] if r["path"] == overflow_name)
    assert row["reason"] == "oversize_optional_asset"
    assert row["size_limit"] == "staging"


def test_optional_name_conflict_cannot_block_a_core_path(tmp_path):
    result, output = extract(tmp_path, tar_bytes({"local.sty": b"style", "local.sty/main.tex": TEX}),
                             optional_suffixes={".sty"})
    assert result["extract_status"] == "ok", result
    assert result["source_files"] == ["local.sty/main.tex"]
    assert (output / "local.sty/main.tex").read_bytes() == TEX
    assert result["asset_inventory"][0]["reason"] == "unsafe_entry_skipped"


def test_case_distinct_core_files_follow_filesystem_case_sensitivity(tmp_path):
    (tmp_path / "CaseProbe").touch()
    ignores_case = (tmp_path / "caseprobe").exists()
    result, output = extract(tmp_path, tar_bytes({"Main.tex": TEX, "main.tex": TEX}))
    if ignores_case:
        assert result["error_code"] == "CORRUPT_SOURCE"
        assert not output.exists()
    else:
        assert result["extract_status"] == "ok", result
        assert result["source_files"] == ["Main.tex", "main.tex"]
