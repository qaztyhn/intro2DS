import gzip
import io
import tarfile

import pytest

from m1.tests.test_extract import seed_version,tar_bytes
from m1.src.stages.extract import ExtractionLimits,extract_paper,extract_version
from m1.src.stages.validation import validate_manifest
from m1.src.tools.audit_sources import audit_run
from m1.src.tools import recover_sources
from m1.src.tools.size_report import summarize
from m1.src.utils.common import EventLogger,read_json,write_json_atomic
from m2.src.parsing.pipeline import process_publication_detailed

IDENTITY='2507.01659'
MAIN=r'\documentclass{article}\begin{document}\section{Intro}Hello \cite{x}.\input{sections/body.inc}\bibliography{refs}\end{document}'
BBL=r'\begin{thebibliography}{1}\bibitem{x}John Smith.\newblock A Real Work Title.\newblock A Journal, 2020.\end{thebibliography}'


def setup(tmp_path,files):
    cfg,paper,archive=seed_version(tmp_path,content=tar_bytes(files))
    write_json_atomic(paper/'metadata.json',dict(arxiv_id=IDENTITY,status='ok',versions=[1]))
    return cfg,paper,archive


def test_fresh_normal_extract_preserves_converts_audits_and_feeds_m2(tmp_path,capsys):
    cfg,paper,archive=setup(tmp_path,{'main.tex':MAIN.encode(),'main.bbl':BBL.encode(),
        'sections/body.inc':b'Second paragraph. \\input{../passage.txt}',
        'passage.txt':b'Plain text reached by an active input.',
        'custom.weird':b'\\section{Potential source}',
        'figure.png':b'\0binary figure','style.bst':b'ENTRY{title}{}{}'})
    logger=EventLogger(tmp_path/'events.jsonl','offline')
    extract_paper(cfg,IDENTITY,logger)
    version=paper/'versions/v1';manifest=read_json(version/'manifest.json')
    assert archive.is_file()
    assert manifest['source_asset_policy']=='preserve-convert-v1'
    assert not validate_manifest(manifest,arxiv_id=IDENTITY,version=1,source_dir=version/'source')
    for name in ['main.bbl.tex','sections/body.inc.tex','passage.txt.tex']:
        assert name in manifest['source_files']
    assert (version/'original_assets/style.bst').is_file()
    assert not (version/'source/style.bst.tex').exists()
    assert not (version/'source/custom.weird').exists()
    audit=read_json(version/'source_assets_audit.json')
    assert (version/'original_assets/custom.weird').is_file()
    assert not (version/'source/custom.weird.tex').exists()
    assert audit['filtered_suffix_counts']=={'.png':1}
    assert audit['filtered_source_candidates']==[]
    assert 'source_assets:' in capsys.readouterr().out
    result=process_publication_detailed(tmp_path/'offline',IDENTITY)
    assert result.version_status[0]['status']=='ok'
    assert not result.version_status[0]['missing_citation_keys']
    assert any('Plain text reached' in r['content'] for r in result.elements)
    report=audit_run(tmp_path/'offline',member_id='24120058')
    assert report['summary']['review_versions']==0
    assert report['retry_plan']==[]


@pytest.mark.parametrize('bbl,conversion',[
    (r'\entry{x}{article}{}\field{title}{A Real Title}\field{year}{2020}\endentry','biber_to_bib'),
    (r'\bib{x}{article}{title={A Real Title},date={2020},review={MR123456},}','amsrefs_to_bib'),
])
def test_normal_crawler_converts_structured_bbl_to_bib(tmp_path,bbl,conversion):
    cfg,paper,_=setup(tmp_path,{'main.tex':MAIN.replace(r'\input{sections/body.inc}','').encode(),'main.bbl':bbl.encode()})
    manifest=extract_version(cfg,IDENTITY,1)
    assert 'main.bbl.bib' in manifest['source_files']
    audit=read_json(paper/'versions/v1/source_assets_audit.json')
    assert next(r for r in audit['records'] if r['original']=='main.bbl')['conversion']==conversion
    result=process_publication_detailed(tmp_path/'offline',IDENTITY)
    assert result.version_status[0]['status']=='ok'
    assert result.bibtex[0]['title']=='A Real Title'


def test_unknown_bbl_is_retained_and_warns_m2_instead_of_silently_disappearing(tmp_path):
    cfg,paper,_=setup(tmp_path,{'main.tex':MAIN.replace(r'\input{sections/body.inc}','').encode(),
                               'main.bbl':b'unknown bibliography syntax'})
    manifest=extract_version(cfg,IDENTITY,1)
    assert manifest['recovery_bibliography_warnings']
    assert (paper/'versions/v1/original_assets/main.bbl').read_bytes()==b'unknown bibliography syntax'
    result=process_publication_detailed(tmp_path/'offline',IDENTITY)
    assert result.version_status[0]['status']=='partial'
    report=audit_run(tmp_path/'offline')
    assert 'unconverted_source_assets' in report['retry_plan'][0]['review_reasons']


def test_unclosed_biber_record_recovers_next_entry_and_preserves_partial_status(tmp_path):
    main=r'\documentclass{article}\begin{document}\section{Intro}Cites \cite{good}.\bibliography{refs}\end{document}'
    bbl=(r'\entry{bad}{article}{}\field{title}{Broken'+ '\n'+
         r'\entry{good}{article}{}\field{title}{Good Title}\field{year}{2024}\endentry')
    cfg,paper,_=setup(tmp_path,{'main.tex':main.encode(),'main.bbl':bbl.encode()})
    manifest=extract_version(cfg,IDENTITY,1)
    assert any('BBL_TRUNCATED_ENTRY' in w for w in manifest['recovery_bibliography_warnings'])
    assert (paper/'versions/v1/original_assets/main.bbl').read_text(encoding='utf-8')==bbl
    result=process_publication_detailed(tmp_path/'offline',IDENTITY)
    assert result.version_status[0]['status']=='partial'
    assert result.version_status[0]['missing_citation_keys']==[]
    assert len(result.bibtex)==1 and result.bibtex[0]['title']=='Good Title'


def test_pdf_only_archive_is_empty_audited_and_not_a_retry_candidate(tmp_path):
    cfg,paper,archive=seed_version(tmp_path,content=b'%PDF-1.4\nfixture')
    write_json_atomic(paper/'metadata.json',dict(arxiv_id=IDENTITY,status='ok',versions=[1]))
    manifest=extract_version(cfg,IDENTITY,1)
    assert manifest['extract_status']=='empty' and archive.is_file()
    report=audit_run(tmp_path/'offline')
    assert report['summary']['filtered_suffix_counts']=={'.pdf':1}
    assert report['retry_plan']==[]


def test_completed_legacy_source_is_not_rewritten_or_reported_as_preserved(tmp_path,capsys):
    cfg,paper,_=setup(tmp_path,{'main.tex':MAIN.encode()})
    cfg['preserve_source_assets']=False
    manifest=extract_version(cfg,IDENTITY,1)
    cfg['preserve_source_assets']=True
    extract_paper(cfg,IDENTITY,EventLogger(tmp_path/'events.jsonl','offline'))
    assert read_json(paper/'versions/v1/manifest.json')==manifest
    assert 'SOURCE_POLICY_NOT_APPLIED' in capsys.readouterr().out
    assert audit_run(tmp_path/'offline')['retry_plan'][0]['review_reasons']==['source_policy_not_applied']


def test_source_audit_partial_scan_marks_staged_sources_aborted(tmp_path):
    cfg,paper,_=setup(tmp_path,{'main.tex': MAIN.encode(), 'large.tex': b'x' * 2048})
    cfg['extraction_limits'] = {'max_file_bytes': 1024}
    manifest=extract_version(cfg,IDENTITY,1)
    assert manifest['extract_status']=='failed'
    assert manifest['error_code'] == 'CORE_FILE_TOO_LARGE'
    audit=read_json(paper/'versions/v1/source_assets_audit.json')
    assert not audit['archive_scan_complete']
    assert [row['disposition'] for row in audit['inventory']] == ['aborted', 'aborted']
    assert not (paper/'versions/v1/source').exists()


def test_conversion_failure_is_audited_as_unpublished(tmp_path, monkeypatch):
    cfg, paper, _ = setup(tmp_path, {"main.tex": MAIN.encode()})

    def fail_conversion(*_args, **_kwargs):
        raise ValueError("conversion failed")

    monkeypatch.setattr("m1.src.stages.source_assets.derive_source_assets", fail_conversion)
    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper / "versions/v1"
    assert manifest["extract_status"] == "failed"
    audit = read_json(version / "source_assets_audit.json")
    assert audit["archive_scan_complete"]
    assert audit["extraction"]["extract_status"] == "failed"
    assert audit["inventory"][0]["disposition"] == "aborted"
    assert not (version / "source").exists()


@pytest.mark.parametrize("compressed", [False, True], ids=["tar", "tar.gz"])
@pytest.mark.parametrize("case", ["safe_and_unsafe_tex", "only_unsafe_tex", "unsafe_bib_and_bbl", "no_tex"])
def test_preservation_and_m2_distinguish_skipped_core_from_no_tex(tmp_path, compressed, case):
    main = br"\documentclass{article}\begin{document}A sentence.\end{document}"
    files = {"figure.png": b"figure"}
    if case in {"safe_and_unsafe_tex", "unsafe_bib_and_bbl"}:
        files["main.tex"] = main
    if case in {"safe_and_unsafe_tex", "only_unsafe_tex"}:
        files["../lost.tex"] = main
    if case == "unsafe_bib_and_bbl":
        files.update({"../lost.bib": b"@article{x,title={A title}}", "/lost.bbl": BBL.encode()})
    cfg, paper, archive = setup(tmp_path, files)
    if compressed:
        archive.write_bytes(gzip.compress(archive.read_bytes()))
    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper / "versions/v1"
    audit = read_json(version / "source_assets_audit.json")
    skipped = sorted(name for name in files if name.startswith(("../", "/")))
    assert manifest["skipped_core_assets"] == skipped
    assert manifest["extract_status"] == ("partial" if skipped else "empty")
    assert manifest["error_code"] == ("CORE_ASSETS_SKIPPED" if skipped else "NO_TEX_SOURCE")
    for view in ["original_assets", "m1_source", "source"]:
        assert [path.name for path in (version / view).iterdir()] == (
            ["main.tex"] if "main.tex" in files else []
        )
    assert sorted(row["path"] for row in audit["inventory"] if row["source_like"]
                  and row["reason"] == "unsafe_entry_skipped") == skipped
    assert extract_version(cfg, IDENTITY, 1) == manifest
    qa = process_publication_detailed(tmp_path / "offline", IDENTITY).version_status[0]
    if skipped:
        assert qa["status"] == ("partial" if "main.tex" in files else "failed")
        assert qa["reason"] == "CORE_ASSETS_SKIPPED"
    else:
        assert qa["status"] == "no_tex"


def test_old_completed_manifest_uses_audit_without_mutating_crawl(tmp_path):
    main = br"\documentclass{article}\begin{document}A sentence.\end{document}"
    cfg, paper, _ = setup(tmp_path, {"main.tex": main, "../refs.bib": b"@article{x,title={A title}}"})
    manifest = extract_version(cfg, IDENTITY, 1)
    path = paper / "versions/v1/manifest.json"
    manifest.pop("skipped_core_assets")
    manifest.update(extract_status="ok", error_code=None)
    write_json_atomic(path, manifest)
    saved = path.read_bytes()
    assert extract_version(cfg, IDENTITY, 1)["extract_status"] == "partial"
    qa = process_publication_detailed(tmp_path / "offline", IDENTITY).version_status[0]
    assert qa["status"] == "partial" and qa["reason"] == "CORE_ASSETS_SKIPPED"
    assert path.read_bytes() == saved


def test_audit_rejects_manifest_archive_changed_since_extraction(tmp_path):
    cfg, _, archive = setup(tmp_path, {"main.tex": MAIN.encode()})
    extract_version(cfg, IDENTITY, 1)
    assert audit_run(tmp_path / "offline")["versions"][0]["archive_available"]
    original = archive.read_bytes()
    archive.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    report = audit_run(tmp_path / "offline")
    assert not report["versions"][0]["archive_available"]
    assert "archive_hash_mismatch" in report["versions"][0]["review_reasons"]
    assert "archive" not in report["retry_plan"][0]


@pytest.mark.parametrize("when", ["before_recovery", "during_recovery"])
def test_recovery_rechecks_archive_hash_from_retry_plan(tmp_path, monkeypatch, when):
    main = br"\documentclass{article}\begin{document}Before.\end{document}"
    cfg, paper, archive = setup(tmp_path, {"main.tex": main, "../lost.bib": b"@misc{x,title={Lost}}"})
    extract_version(cfg, IDENTITY, 1)
    item = audit_run(tmp_path / "offline")["retry_plan"][0]
    assert item["archive_sha256"] == recover_sources.archive_sha256(archive)
    changed = tar_bytes({"main.tex": main.replace(b"Before.", b"Edited.")})
    if when == "before_recovery":
        archive.write_bytes(changed)
    else:
        derive = recover_sources.derive_source_assets

        def change_archive(*args, **kwargs):
            assets = derive(*args, **kwargs)
            archive.write_bytes(changed)
            return assets

        monkeypatch.setattr(recover_sources, "derive_source_assets", change_archive)
    output = tmp_path / "recovery"
    result = recover_sources.recover_version(item, output)
    recovered = output / "papers" / paper.name
    assert not (recovered / "versions/v1").exists()
    assert not (recovered / "metadata.json").exists()
    if when == "before_recovery":
        assert result["status"] == "archive_hash_mismatch"
    else:
        assert result["status"] == "validation_failed"
        assert any(issue["code"] == "archive_hash_mismatch" for issue in result["validation"])
        assert (recovered / "recovery_attempts/v1/source/main.tex").is_file()


def test_audit_reports_non_string_manifest_status_as_invalid(tmp_path):
    cfg, paper, _ = setup(tmp_path, {"main.tex": MAIN.encode()})
    manifest = extract_version(cfg, IDENTITY, 1)
    manifest["extract_status"] = []
    write_json_atomic(paper / "versions/v1/manifest.json", manifest)
    report = audit_run(tmp_path / "offline")
    row = report["versions"][0]
    assert row["extract_status"] is None
    assert row["review_reasons"] == ["missing_or_invalid_source_audit"]
    assert "invalid manifest extract_status" in row["audit_error"]
    assert "archive" not in report["retry_plan"][0]


@pytest.mark.parametrize("bbl,derived", [
    (BBL, "main.bbl.tex"),
    (r'\entry{x}{article}{}\field{title}{A Real Work Title}\endentry', "main.bbl.bib"),
])
@pytest.mark.parametrize("suffix", [".bbl", ".BBL"])
def test_preserved_root_bbl_resolves_bibliography_declared_in_child(tmp_path, bbl, derived, suffix):
    cfg, _, _ = setup(tmp_path, {
        "main.tex": br'\documentclass{article}\begin{document}Text \cite{x}.\input{child}\end{document}',
        "child.tex": br'\bibliography{refs}',
        "main" + suffix: bbl.encode(),
    })
    manifest = extract_version(cfg, IDENTITY, 1)
    assert derived.replace(".bbl", suffix) in manifest["source_files"]
    result = process_publication_detailed(tmp_path / "offline", IDENTITY)
    assert [row["citation_key"] for row in result.bibtex] == ["x"]
    assert result.version_status[0]["missing_citation_keys"] == []
    assert result.version_status[0]["status"] == "ok", result.warnings


@pytest.mark.parametrize("nested", [True, False])
def test_native_bibliography_does_not_gain_unrelated_root_bbl_entries(tmp_path, nested):
    directive = br'\bibliography{refs}'
    main = br'\documentclass{article}\begin{document}Text \cite{x}.' + (
        br'\input{child}' if nested else directive
    ) + br'\end{document}'
    files = {
        "main.tex": main,
        "refs.bib": b"@article{x,title={A relevant work}}",
        "main.bbl": b"\\bibitem{stale} An unrelated work.",
    }
    if nested:
        files["child.tex"] = directive
    cfg, _, _ = setup(tmp_path, files)
    extract_version(cfg, IDENTITY, 1)
    result = process_publication_detailed(tmp_path / "offline", IDENTITY)
    assert [row["citation_key"] for row in result.bibtex] == ["x"]


def test_strict_m1_source_preserves_original_tex_and_excludes_support_binary(tmp_path):
    tex = MAIN.encode()
    cfg, paper, _ = setup(tmp_path, {
        "main.tex": tex,
        "main.bbl": BBL.encode(),
        "sections/body.inc": b"Supporting text.",
        "fake.txt": b"\x89PNG\r\n\x1a\n\0",
        "late-binary.sty": b"x" * 65536 + b"\0",
    })
    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper / "versions/v1"
    assert manifest["m1_source_files"] == ["main.bbl", "main.tex"]
    assert manifest["m1_source_bytes"] == len(tex) + len(BBL.encode())
    assert (version / "m1_source/main.tex").read_bytes() == tex
    assert (version / "m1_source/main.bbl").read_text() == BBL
    assert (version / "original_assets/sections/body.inc").is_file()
    assert not (version / "m1_source/sections/body.inc").exists()
    audit = read_json(version / "source_assets_audit.json")
    for name in ("fake.txt", "late-binary.sty"):
        assert not (version / "original_assets" / name).exists()
        assert any(row["path"] == name and row["reason"] == "non_text_optional_asset"
                   for row in audit["inventory"])
    assert extract_version(cfg, IDENTITY, 1) == manifest


def test_extensionless_document_and_include_feed_m2_from_the_derived_view(tmp_path):
    files = {
        "paper": br"\documentclass{article}\begin{document}\input{sections/body.inc}\end{document}",
        "sections/body.inc": b"A sentence from a retained dependency.",
    }
    cfg, paper, _ = setup(tmp_path, files)
    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper / "versions/v1"
    assert manifest["m1_source_files"] == []
    assert manifest["source_files"] == ["paper.tex", "sections/body.inc.tex"]
    for name, content in files.items():
        assert (version / "original_assets" / name).read_bytes() == content
    result = process_publication_detailed(tmp_path / "offline", IDENTITY)
    assert result.version_status[0]["status"] == "ok"
    assert any(row["content"] == "A sentence from a retained dependency." for row in result.elements)


@pytest.mark.parametrize("native_bib", [False, True])
def test_m2_finds_bib_txt_alias_from_an_include_relative_to_root(tmp_path, native_bib):
    files = {
        "paper/main.tex": br"\documentclass{article}\begin{document}\input{chap/part}\end{document}",
        "paper/chap/part.tex": br"See \cite{target}.\bibliography{refs.bib}",
        "paper/refs.bib.txt": b"@article{target,title={Converted Citation},year={2025}}",
    }
    if native_bib:
        files["paper/refs.bib"] = b"@article{target,title={Native Citation},year={2025}}"
    cfg, _, _ = setup(tmp_path, files)
    extract_version(cfg, IDENTITY, 1)
    result = process_publication_detailed(tmp_path / "offline", IDENTITY)
    assert result.version_status[0]["missing_citation_keys"] == []
    assert result.version_status[0]["status"] == "ok"
    assert [row["title"] for row in result.bibtex] == [
        "Native Citation" if native_bib else "Converted Citation",
    ]


@pytest.mark.parametrize("damage", [{"arxiv_id": "2507.01660"}, {"inventory": [None]}])
def test_malformed_audit_is_excluded_from_measurements_and_retry_counts(tmp_path, damage):
    cfg, paper, _ = setup(tmp_path, {"main.tex": MAIN.encode()})
    extract_version(cfg, IDENTITY, 1)
    path = paper / "versions/v1/source_assets_audit.json"
    audit = read_json(path)
    audit.update(damage)
    write_json_atomic(path, audit)
    run = tmp_path / "offline"
    sizes = summarize(run)
    assert sizes["archive_scan_versions"]["missing_or_invalid_audit"] == 1
    assert sizes["papers_unmeasured"] == 1
    report = audit_run(run)
    assert report["versions"][0]["review_reasons"] == ["missing_or_invalid_source_audit"]
    assert report["versions"][0]["filtered_suffix_counts"] == {}


def test_stale_preserve_stage_stays_outside_cached_source_validation(tmp_path):
    cfg, paper, _ = setup(tmp_path, {"main.tex": MAIN.encode()})
    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper / "versions/v1"
    staging = version / ".preserve-interrupted"
    staging.mkdir()
    (staging / "unpublished.tex").write_bytes(b"incomplete work")
    assert not validate_manifest(manifest, source_dir=version / "source")
    assert extract_version(cfg, IDENTITY, 1) == manifest


@pytest.mark.parametrize("assets,size_mib", [
    (["results.txt"], 70),
    (["custom.sty"], 70),
    (["data.csv"], 70),
    ([f"results{i}.dat" for i in range(10)], 60),
])
def test_default_preserve_limits_skip_large_text_assets(tmp_path, assets, size_mib):
    class RepeatedText:
        def read(self, size):
            return b"x" * size

    main = br'\documentclass{article}\begin{document}Hello.\end{document}'
    payload = io.BytesIO()
    asset_size = size_mib * 1024 * 1024
    with tarfile.open(fileobj=payload, mode="w:gz", compresslevel=1) as tar:
        for name in assets:
            member = tarfile.TarInfo(name)
            member.size = asset_size
            tar.addfile(member, RepeatedText())
        member = tarfile.TarInfo("main.tex")
        member.size = len(main)
        tar.addfile(member, io.BytesIO(main))
    cfg, paper, archive = seed_version(tmp_path, content=payload.getvalue())

    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper / "versions/v1"
    assert manifest["extract_status"] == "ok"
    assert manifest["source_files"] == ["main.tex"]
    assert (version / "source/main.tex").read_bytes() == main
    assert (version / "original_assets/main.tex").read_bytes() == main
    assert sorted(p.name for p in (version / "original_assets").iterdir()) == ["main.tex"]
    assert archive.is_file()
    audit = read_json(version / "source_assets_audit.json")
    assert audit["archive_scan_complete"]
    assert audit["extraction_limits"]["max_optional_file_bytes"] == ExtractionLimits().max_optional_file_bytes
    assert audit["extraction"]["unpacked_total_bytes"] == len(main) + len(assets) * asset_size
    skipped = [r for r in audit["inventory"] if r["reason"] == "oversize_optional_asset"]
    assert [(r["path"], r["bytes"], r["size_limit"]) for r in skipped] == [
        (name, asset_size, "per_file") for name in assets
    ]


def test_preserve_configured_optional_limit_leaves_missing_input_visible_to_m2(tmp_path):
    cfg, paper, _ = setup(tmp_path, {
        "main.tex": br'\documentclass{article}\begin{document}\section{Intro}Hello.\input{results.txt}\end{document}',
        "results.txt": b"long optional text",
        "local.sty": b"12345678",
    })
    cfg["extraction_limits"] = {"max_optional_file_bytes": 8}
    manifest = extract_version(cfg, IDENTITY, 1)
    assert manifest["extract_status"] == "ok"
    version = paper / "versions/v1"
    audit = read_json(version / "source_assets_audit.json")
    assert [(r["path"], r["reason"]) for r in audit["inventory"]] == [
        ("main.tex", "selected_source_asset"),
        ("results.txt", "oversize_optional_asset"),
        ("local.sty", "selected_source_asset"),
    ]
    assert not (version / "original_assets/results.txt").exists()
    result = process_publication_detailed(tmp_path / "offline", IDENTITY)
    assert result.version_status[0]["status"] == "partial"
    assert any("results.txt" in message for message in result.warnings)
    assert any("Hello." in row["content"] for row in result.elements)


def test_source_preservation_config_rejects_non_boolean(tmp_path):
    import yaml
    from m1.src.config import ConfigError,load_config
    cfg=dict(run_id='fresh',config_name='B',schema_version=1,ids_file='configs/ids.txt',
        output_root='experiments',arxiv_delay_seconds=3,user_agent='fixture',timeout=30,max_retries=3,
        preserve_source_assets='false')
    path=tmp_path/'config.yaml';path.write_text(yaml.safe_dump(cfg),encoding='utf-8')
    with pytest.raises(ConfigError,match='must be a boolean'):load_config(path)


def test_preserved_cache_requires_its_audit_and_keeps_existing_source(tmp_path):
    from m1.src.utils.errors import CrawlError
    cfg,paper,_=setup(tmp_path,{'main.tex':MAIN.encode()})
    extract_version(cfg,IDENTITY,1)
    source=paper/'versions/v1/source/main.tex';old=source.read_bytes()
    (paper/'versions/v1/source_assets_audit.json').unlink()
    with pytest.raises(CrawlError,match='cached source is inconsistent'):
        extract_version(cfg,IDENTITY,1)
    assert source.read_bytes()==old


def test_member_recrawl_configs_are_fresh_and_cover_original_ids():
    from pathlib import Path
    from m1.src.config import load_config
    from m1.src.utils.common import load_ids
    for member in ['24120027','24120046','24120058','24120085']:
        cfg=load_config(Path(f'm1/configs/team/preserve_{member}.yaml'))
        assert cfg['preserve_source_assets'] is True
        assert cfg['run_id'].startswith(f'M1_preserve_{member}_')
        assert len(load_ids(cfg['ids_file']))==5000
        assert cfg['output_root'].name=='recrawl_20261128'


def test_pilot20_preserve_config_uses_pilot_ids_and_separate_output():
    from m1.src.config import PROJECT_ROOT, load_config
    from m1.src.utils.common import load_ids

    cfg = load_config(PROJECT_ROOT / "configs/pilot20_preserve.yaml")
    assert cfg["preserve_source_assets"] is True
    assert cfg["ids_file"] == PROJECT_ROOT / "configs/ids.txt"
    assert load_ids(cfg["ids_file"]) == [f"2507.{number:05d}" for number in range(1659, 1679)]
    assert cfg["output_root"] == PROJECT_ROOT.parent / "experiments/pilot20_preserve"
    assert cfg["run_id"].startswith("M1_preserve_pilot20_")


def test_inventory_records_malformed_manifest_without_losing_other_versions(tmp_path):
    cfg,paper,_=setup(tmp_path,{'main.tex':MAIN.encode()})
    (paper/'versions/v1/manifest.json').write_text('[]',encoding='utf-8')
    report=audit_run(tmp_path/'offline')
    assert report['summary']['versions']==1
    assert 'missing_or_invalid_source_audit' in report['retry_plan'][0]['review_reasons']
    assert report['versions'][0]['audit_error']=='manifest must be an object'


@pytest.mark.parametrize(('directive', 'status', 'included'), [
    (r'\input{rogue.sty}', 'ok', True),
    (r'\input{rogue}', 'partial', False),
    ('', 'ok', False),
])
def test_support_documentclass_is_only_read_as_an_input(tmp_path, directive, status, included):
    from m2.src.parsing.gathering import gather_source
    from m2.src.parsing.m1_adapter import load_versions

    main = r'\documentclass{article}\begin{document}Main. ' + directive + r'\end{document}'
    cfg, _, _ = setup(tmp_path, {'main.tex': main.encode(),
                                 'rogue.sty': br'\documentclass{article}Support marker.'})
    extract_version(cfg, IDENTITY, 1)
    run = tmp_path / 'offline'
    version, = load_versions(run, IDENTITY)
    doc = gather_source(version)
    assert doc.root_file == 'main.tex'
    assert ('rogue.sty.tex' in doc.included_files) == included
    result = process_publication_detailed(run, IDENTITY)
    row, = result.version_status
    assert row['status'] == status
    assert ('MISSING_DEPENDENCY' in row['partial_reasons']) == (directive == r'\input{rogue}')
    assert any('Support marker' in r['content'] for r in result.elements) == included


@pytest.mark.parametrize('root', ['main.txt', 'paper', 'paper.custom'])
def test_nonstandard_document_root_and_literal_inputs(tmp_path, root):
    main = r'\documentclass{article}\begin{document}\section{Intro}\input{body}\input{part.custom}\end{document}'
    cfg, paper, _ = setup(tmp_path, {root: main.encode(),
        'body': b'Extensionless narrative.',
        'part.custom': br'\section{Results}Custom narrative.',
        'unused.sty': br'\documentclass{article}Not a root.',
        'unused.cls': br'\ProvidesClass{unused}',
        'unrelated': b'Unrelated prose.',
        'binary.custom': b'\x00\x01binary',
        'fake.svg': br'\section{Image}'})
    manifest = extract_version(cfg, IDENTITY, 1)
    version = paper/'versions/v1'
    assert manifest['extract_status'] == 'ok'
    assert set(manifest['source_files']) == {root+'.tex', 'body.tex', 'part.custom.tex'}
    for name in (root, 'body', 'part.custom', 'unused.sty', 'unused.cls'):
        assert (version/'original_assets'/name).is_file()
    for name in ('unrelated', 'binary.custom', 'fake.svg'):
        assert not (version/'original_assets'/name).exists()
    result = process_publication_detailed(tmp_path/'offline', IDENTITY)
    assert result.version_status[0]['status'] == 'ok'
    assert any('Extensionless narrative' in row['content'] for row in result.elements)
    assert any('Custom narrative' in row['content'] for row in result.elements)
    assert not any('Not a root' in row['content'] for row in result.elements)


def test_package_only_is_not_a_document(tmp_path):
    cfg, paper, _ = setup(tmp_path, {'fake.sty':
        br'\documentclass{article}\begin{document}Package\end{document}'})
    manifest = extract_version(cfg, IDENTITY, 1)
    assert manifest['extract_status'] == 'empty'
    assert not manifest['source_files']
    assert (paper/'versions/v1/original_assets/fake.sty').is_file()


def test_renamed_root_readme_and_conditional_custom_input(tmp_path):
    from m2.src.parsing.gathering import gather_source
    from m2.src.parsing.m1_adapter import load_versions

    main = br'\documentclass{article}\begin{document}\iftrue\input{nested/passage.custom}\fi\end{document}'
    cfg, _, _ = setup(tmp_path, {'main.txt': main, 'other.tex':
        br'\documentclass{article}\begin{document}Other\end{document}',
        'nested/passage.custom': b'Conditional narrative.',
        '00README.json': b'{"sources":[{"filename":"main.txt","usage":"toplevel"}]}'})
    extract_version(cfg, IDENTITY, 1)
    version, = load_versions(tmp_path/'offline', IDENTITY)
    doc = gather_source(version)
    assert doc.root_file == 'main.txt.tex'
    assert 'Conditional narrative' in doc.latex
