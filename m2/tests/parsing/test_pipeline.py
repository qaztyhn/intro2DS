"""Offline integration of all four M2 branches, using synthetic M1 artifacts."""
import json

import pyarrow.parquet as pq
import pytest
from m1.src.downloader.http import make_manifest

from m2.src.parsing import pipeline
from m2.src.parsing.cli import run
from m2.src.parsing.cli import main
from m2.src.parsing.export import export_tables
from m2.src.parsing.validation import validate_tables

ID = '2507.01659'


def test_cli_all_failed_versions_are_not_success(tmp_path):
    directory = tmp_path / 'input'
    paper = directory / 'papers' / ID.replace('.', '-')
    paper.mkdir(parents=True)
    (paper / 'metadata.json').write_text(json.dumps({'arxiv_id': ID, 'versions': [1]}))
    ids = tmp_path / 'ids.txt'
    ids.write_text(ID + '\n')
    output = tmp_path / 'output'
    code = main(['--run-dir', str(directory), '--ids-file', str(ids),
                 '--output-dir', str(output), '--label', 'failed'])
    assert code == 1
    benchmark = json.loads((output / 'benchmark_failed.json').read_text())
    assert benchmark['counts']['publications_ok'] == 0
    assert benchmark['counts']['publications_failed'] == 1
    report = json.loads((output / 'failed/processing_report.json').read_text())
    assert report['publications'][0]['version_status'][0]['status'] == 'failed'


def test_cli_mixed_failed_versions_returns_failure_but_keeps_output(multiversion, tmp_path):
    ids = tmp_path / 'ids.txt'
    ids.write_text(ID + '\n')
    output = tmp_path / 'output'
    assert main(['--run-dir', str(multiversion), '--ids-file', str(ids),
                 '--output-dir', str(output), '--label', 'mixed']) == 1
    assert pq.read_table(output / 'mixed/tables/bibtex.parquet').num_rows == 1


def test_cli_no_tex_is_not_a_processing_failure(tmp_path):
    directory = tmp_path / 'input'
    version = directory / 'papers' / ID.replace('.', '-') / 'versions/v1'
    version.mkdir(parents=True)
    (version.parent.parent / 'metadata.json').write_text(json.dumps({'arxiv_id': ID, 'versions': [1]}))
    manifest = make_manifest(ID, 1)
    manifest.update(download_status='ok', extract_status='empty', source_format='pdf',
                    source_files=[], error_code='NO_TEX_SOURCE')
    (version / 'manifest.json').write_text(json.dumps(manifest))
    ids = tmp_path / 'ids.txt'
    ids.write_text(ID + '\n')
    assert main(['--run-dir', str(directory), '--ids-file', str(ids),
                 '--output-dir', str(tmp_path / 'output'), '--label', 'empty']) == 0


def test_qa_and_export_agree_for_a_case_variant_without_a_version_local_mapping(
    multiversion, tmp_path,
):
    source = multiversion / "papers" / ID.replace(".", "-") / "versions/v2/source"
    (source / "body.tex").write_text(
        r"Known \citep[see [Appendix]]{RENAMED}. Unknown here \cite{FIRST}.",
        encoding="utf-8",
    )
    result = pipeline.process_publication_detailed(multiversion, ID)
    row = result.version_status[1]
    assert row["status"] == "partial"
    assert row["missing_citation_keys"] == ["FIRST"]
    assert any(r"\citep[see [Appendix]]{first}" in r["content"] for r in result.elements)
    out = tmp_path / "tables"
    export_tables(result.elements, result.hierarchy, result.bibtex, out)
    validation = validate_tables(out)
    misses = [issue["message"] for issue in validation["warnings"]
              if issue["check"] == "cite_key_missing"]
    assert len(misses) == 1 and "'FIRST'" in misses[0]


def test_citation_mapping_does_not_chain_through_another_works_old_key(multiversion, tmp_path):
    paper = multiversion / "papers" / ID.replace(".", "-")
    first = paper / "versions/v1/source"
    later = paper / "versions/v2/source"
    (first / "refs.bib").write_text('@article{first,title={Primary Work},doi={10.1000/primary}}')
    (later / "refs.bib").write_text(
        '@article{renamed,title={Primary Work},doi={10.1000/primary}}\n'
        '@article{first,title={A different work},doi={10.1000/other}}'
    )
    (later / "body.tex").write_text(
        r"Primary lookup \cite{renamed}. Distinct lookup \cite{first}. "
        r"\begin{itemize}\item[Ref \cite{renamed}] A repeat \cite{renamed}.\end{itemize}"
    )
    result = pipeline.process_publication_detailed(multiversion, ID)
    out = tmp_path / "tables"
    export_tables(result.elements, result.hierarchy, result.bibtex, out)
    exported_bibliography = {row["citation_key"]: row["doi"] for row in
                             pq.read_table(out / "bibtex.parquet").to_pylist()}
    expected = {"Primary lookup": "10.1000/primary", "Distinct lookup": "10.1000/other",
                "A repeat": "10.1000/primary"}
    for row in pq.read_table(out / "elements.parquet").to_pylist():
        if row["kind"] == "sentence" and row["content"].partition(r" \cite{")[0] in expected:
            prefix, _, tail = row["content"].partition(r" \cite{")
            assert exported_bibliography[tail.partition("}")[0]] == expected.pop(prefix)
        if row["kind"] in {"list", "list_item"}:
            assert r"\cite{first_2}" not in row["content"]
    assert not expected
    assert not result.version_status[1]["missing_citation_keys"]


def test_uncertain_included_assignment_is_audited_and_excluded_from_output(multiversion, tmp_path):
    source = multiversion / "papers" / ID.replace(".", "-") / "versions/v2/source"
    (source / "article.tex").write_text(
        r"\documentclass{article}\newif\ifdraft\begin{document}\input{body}"
        r"\bibliography{refs}\end{document}"
    )
    (source / "body.tex").write_text(
        r"\begin{quote}\ifx\unknown\mode\input{unused} Secret branch A."
        r"\else Secret branch B.\fi\end{quote}"
        r"\ifdraft Speculative draft.\else Speculative final.\fi Visible prose."
    )
    (source / "unused.tex").write_text(r"\global\drafttrue")
    ids = tmp_path / "ids.txt"
    ids.write_text(ID + "\n")
    output = tmp_path / "output"
    run(multiversion, ids, output, "review")
    report = json.loads((output / "review/processing_report.json").read_text())
    publication = report["publications"][0]
    assert publication["version_status"][1]["status"] == "partial"
    review = json.loads((output / "review" / publication["conditional_review"]).read_text())
    assert len(review["versions"]["2"]) == 2
    assert "Secret branch A." in review["versions"]["2"][0]["latex"]
    contents = pq.read_table(output / "review/tables/elements.parquet")["content"].to_pylist()
    assert any("Visible prose." in content for content in contents)
    assert not any("Secret branch" in content or "Speculative" in content for content in contents)


@pytest.fixture
def multiversion(tmp_path):
    directory = tmp_path / 'm1_run'
    paper = directory / 'papers' / ID.replace('.', '-')
    paper.mkdir(parents=True)
    (paper / 'metadata.json').write_text(json.dumps({'arxiv_id': ID, 'versions': [1, 2, 3, 4]}))
    # Malformed S2 must not affect source parsing or bibliography extraction.
    (paper / 'references.json').write_text('not JSON')
    for version, key in [(1, 'first'), (2, 'renamed')]:
        source = paper / f'versions/v{version}/source'
        source.mkdir(parents=True)
        files = {
            'article.tex': r'\documentclass{article}\begin{document}\section{Intro}'
                           r'\input{body}\bibliography{refs}\end{document}',
            'body.tex': r'Identical sentence. A citation \cite{' + key + '}.',
            'unused.tex': 'UNUSED SENTINEL',
            'refs.bib': '@article{' + key + ',title={Shared reference},author={Doe, Jane},year={2020}}',
        }
        for name, text in files.items():
            (source / name).write_text(text, encoding='utf-8')
        manifest = make_manifest(ID, version)
        manifest.update(
                        download_status='ok', extract_status='ok', source_format='tex',
                        source_files=list(files), error_code=None)
        (source.parent / 'manifest.json').write_text(json.dumps(manifest))
    empty = paper / 'versions/v3'
    empty.mkdir()
    manifest = make_manifest(ID, 3)
    manifest.update(download_status='ok', extract_status='empty', source_format='pdf',
                    source_files=[], error_code='NO_TEX_SOURCE')
    (empty / 'manifest.json').write_text(json.dumps(manifest))
    # v4 is recorded but has no manifest: must stay visible as a failed version.
    return directory


def test_real_interfaces_citation_mapping_dedup_no_tex_and_immutable_input(multiversion, tmp_path):
    before = {p: p.read_bytes() for p in multiversion.rglob('*') if p.is_file()}
    result = pipeline.process_publication_detailed(multiversion, ID)
    assert [row['status'] for row in result.version_status] == ['ok', 'ok', 'no_tex', 'failed']
    assert len(result.bibtex) == 1 and result.bib_entries_before == 2
    assert result.bibtex[0]['citation_key'] == 'first'
    assert all('renamed' not in row['content'] and 'UNUSED' not in row['content']
               for row in result.elements)
    assert any(r'\cite{first}' in row['content'] for row in result.elements)
    sentence = [row for row in result.elements if row['kind'] == 'sentence'
                and row['content'] == 'Identical sentence.']
    assert len(sentence) == 1
    assert {row['version'] for row in result.hierarchy if row['element_id'] == sentence[0]['element_id']} == {1, 2}
    assert not any(row['element_id'].endswith(('#root3', '#root4')) for row in result.elements)
    export_tables(result.elements, result.hierarchy, result.bibtex, tmp_path / 'tables')
    assert validate_tables(tmp_path / 'tables')['passed']
    assert all(p.read_bytes() == value for p, value in before.items())
    assert set(before) == {p for p in multiversion.rglob('*') if p.is_file()}


def test_cli_continues_after_publication_failure_and_refuses_reuse(multiversion, tmp_path):
    ids = tmp_path / 'ids.txt'
    ids.write_text('2507.09999\n' + ID + '\n')
    output = tmp_path / 'output'
    benchmark, qa = run(multiversion, ids, output, 'trial')
    assert benchmark['counts']['publications_attempted'] == 2
    assert benchmark['counts']['publications_failed'] == 1
    assert qa['validation']['passed']
    assert qa['versions']['counts']['versions'] == 4
    assert qa['versions']['counts']['by_status']['no_tex'] == 1
    assert pq.read_table(output / 'trial/tables/bibtex.parquet').num_rows == 1
    report = json.loads((output / 'trial/processing_report.json').read_text(encoding='utf-8'))
    assert report['publications'][0]['arxiv_id'] == '2507.09999'
    assert 'error' in report['publications'][0]
    with pytest.raises(FileExistsError):
        run(multiversion, ids, output, 'trial')
    with pytest.raises(ValueError, match='outside'):
        run(multiversion, ids, multiversion / 'm2_output', 'other')


def test_version_failure_does_not_drop_sibling_versions(multiversion, monkeypatch):
    original = pipeline.parse_hierarchy

    def parse(document, mapping):
        if document.version == 1:
            raise ValueError('synthetic parser failure')
        return original(document, mapping)

    monkeypatch.setattr(pipeline, 'parse_hierarchy', parse)
    result = pipeline.process_publication_detailed(multiversion, ID)
    assert [row['status'] for row in result.version_status] == ['failed', 'ok', 'no_tex', 'failed']
    assert {row['version'] for row in result.hierarchy} == {2}
    assert result.version_status[0]['stage'] == 'hierarchy'


def test_partial_gathering_keeps_recoverable_bibliography_and_reports_warning(multiversion):
    body = multiversion / 'papers' / ID.replace('.', '-') / 'versions/v1/source/body.tex'
    body.write_text(body.read_text() + r'\input{missing}')
    result = pipeline.process_publication_detailed(multiversion, ID)
    assert result.version_status[0]['status'] == 'partial'
    assert result.version_status[0]['include_problems'] == 1
    assert result.bib_entries_before == 2 and len(result.bibtex) == 1


def test_unexpected_gather_exception_is_logged_and_isolated(multiversion, monkeypatch, caplog):
    original = pipeline.gather_source_for_review

    def gather(source, reviews):
        if source.version == 1:
            raise RuntimeError('synthetic gather failure')
        return original(source, reviews)

    monkeypatch.setattr(pipeline, 'gather_source_for_review', gather)
    result = pipeline.process_publication_detailed(multiversion, ID)
    assert [row['status'] for row in result.version_status] == ['failed', 'ok', 'no_tex', 'failed']
    assert 'synthetic gather failure' in caplog.text
    assert {row['version'] for row in result.hierarchy} == {2}


def test_m1_manifest_bbl_to_m2_bibtex_schema(tmp_path):
    from m1.src.utils.common import paper_key
    from m2.src.parsing.export import BIBTEX_SCHEMA

    base = tmp_path / "run"
    paper = base / "papers" / paper_key(ID)
    source = paper / "versions/v1/source"
    source.mkdir(parents=True)
    (paper / "metadata.json").write_text(json.dumps({"arxiv_id": ID, "versions": [1]}))
    (source / "main.tex").write_text(
        r"\documentclass{article}\begin{document}\section{Intro}"
        r"A citation \cite{x}.\end{document}")
    (source / "main.bbl").write_text(
        r"\begin{thebibliography}{1}" "\n"
        r"\bibitem{x} A. Smith." "\n"
        r"\newblock A Study in Parsing." "\n"
        r"\newblock \emph{Nature}, 2020." "\n"
        r"\end{thebibliography}")
    manifest = make_manifest(ID, 1)
    manifest.update(download_status="ok", extract_status="ok", source_format="tar",
                    source_files=["main.tex", "main.bbl"], error_code=None)
    (source.parent / "manifest.json").write_text(json.dumps(manifest))
    result = pipeline.process_publication_detailed(base, ID)
    assert result.version_status[0]["status"] == "ok", result.version_status
    assert len(result.bibtex) == 1
    assert result.bibtex[0]["citation_key"] == "x"
    assert result.bibtex[0]["title"] == "A Study in Parsing"
    export_tables(result.elements, result.hierarchy, result.bibtex, tmp_path / "tables")
    assert pq.read_schema(tmp_path / "tables/bibtex.parquet").equals(BIBTEX_SCHEMA)
    assert validate_tables(tmp_path / "tables")["passed"]


def test_m1_bib_and_equivalent_bbl_remain_ok(tmp_path):
    """Loading the compilation root's BBL must not demote a healthy .bib."""
    from m1.src.utils.common import paper_key

    base = tmp_path / "run"
    paper = base / "papers" / paper_key(ID)
    source = paper / "versions/v1/source"
    source.mkdir(parents=True)
    (paper / "metadata.json").write_text(
        json.dumps({"arxiv_id": ID, "versions": [1]}))
    files = {
        "main.tex": (r"\documentclass{article}\begin{document}"
                     r"\section{Intro} Cites \cite{x}.\bibliography{refs}"
                     r"\end{document}"),
        "refs.bib": "@article{x,title={Shared Title},year={2020}}",
        "main.bbl": (r"\entry{x}{article}{}"
                     r"\field{title}{Shared Title}"
                     r"\field{year}{2020}"
                     r"\endentry"),
    }
    for name, content in files.items():
        (source / name).write_text(content, encoding="utf-8")
    manifest = make_manifest(ID, 1)
    manifest.update(download_status="ok", extract_status="ok",
                    source_format="tar", source_files=list(files),
                    error_code=None)
    (source.parent / "manifest.json").write_text(json.dumps(manifest))

    result = pipeline.process_publication_detailed(base, ID)
    assert result.version_status[0]["status"] == "ok", result.version_status
    assert result.version_status[0]["bibliography_parse_warnings"] == 0
    assert len(result.bibtex) == 1
    assert result.bibtex[0]["citation_key"] == "x"
    assert result.bibtex[0]["title"] == "Shared Title"
    export_tables(result.elements, result.hierarchy, result.bibtex,
                  tmp_path / "tables")
    assert validate_tables(tmp_path / "tables")["passed"]


def test_m1_bib_and_conflicting_bbl_are_partial(tmp_path):
    from m1.src.utils.common import paper_key

    base = tmp_path / "run"
    paper = base / "papers" / paper_key(ID)
    source = paper / "versions/v1/source"
    source.mkdir(parents=True)
    (paper / "metadata.json").write_text(
        json.dumps({"arxiv_id": ID, "versions": [1]}))
    files = {
        "main.tex": (r"\documentclass{article}\begin{document}"
                     r"\section{Intro} Cites \cite{x}.\bibliography{refs}"
                     r"\end{document}"),
        "refs.bib": "@article{x,title={Original},year={2020}}",
        "main.bbl": (r"\entry{x}{article}{}"
                     r"\field{title}{Conflicting}"
                     r"\field{year}{2020}"
                     r"\endentry"),
    }
    for name, content in files.items():
        (source / name).write_text(content, encoding="utf-8")
    manifest = make_manifest(ID, 1)
    manifest.update(download_status="ok", extract_status="ok",
                    source_format="tar", source_files=list(files),
                    error_code=None)
    (source.parent / "manifest.json").write_text(json.dumps(manifest))
    result = pipeline.process_publication_detailed(base, ID)
    assert result.version_status[0]["status"] == "partial", result.version_status
    assert result.version_status[0]["bibliography_parse_warnings"] == 1
    assert len(result.bibtex) == 1
    assert result.bibtex[0]["title"] == "Original"


@pytest.mark.parametrize(("message", "missing", "code", "impact"), [
    ("MISSING_BIB_RESOURCE: refs", False, "MISSING_BIB_RESOURCE", "info"),
    ("MISSING_BIB_RESOURCE: refs", True, "MISSING_BIB_RESOURCE", "affects_output"),
    ("AMSREFS_UNSUPPORTED_FIELD key=x field=conference", False, "AMSREFS_UNSUPPORTED_FIELD", "info"),
    ("AMSREFS_UNSUPPORTED_FIELD key=x field=title", False, "AMSREFS_UNSUPPORTED_FIELD", "affects_output"),
    ("NEW_WARNING: unknown", False, "NEW_WARNING", "affects_output"),
])
def test_diagnostic_impact(message, missing, code, impact):
    from m2.src.parsing.diagnostics import classify

    assert classify(message, missing_keys=missing) == (code, impact)


@pytest.mark.parametrize(("second_year", "citation", "reasons", "info"), [
    ("2020", "first", [], ["BIB_DUPLICATE_FIELD_IDENTICAL", "MISSING_BIB_RESOURCE"]),
    ("2021", "first", ["BIB_DUPLICATE_FIELD_DIFFERENT"], ["MISSING_BIB_RESOURCE"]),
    ("2020", "absent", ["MISSING_BIB_RESOURCE", "MISSING_CITATION_KEYS"],
     ["BIB_DUPLICATE_FIELD_IDENTICAL"]),
])
def test_output_impact_in_processing_report(multiversion, tmp_path, second_year, citation, reasons, info):
    source = multiversion / "papers" / ID.replace(".", "-") / "versions/v1/source"
    (source / "refs.bib").write_text(
        "@article{first,title={Shared reference},author={Doe, Jane},year={2020},year={" + second_year + "}}")
    (source / "article.tex").write_text(
        r"\documentclass{article}\begin{document}See \cite{" + citation +
        r"}.\bibliography{refs,unavailable}\end{document}")
    ids = tmp_path / "ids.txt"
    ids.write_text(ID)
    output = tmp_path / "out"
    run(multiversion, ids, output, "impact")
    report = json.loads((output / "impact/processing_report.json").read_text())
    rows = report["publications"][0]["version_status"]
    assert [r["status"] for r in rows] == ["partial" if reasons else "ok", "ok", "no_tex", "failed"]
    assert rows[0]["partial_reasons"] == reasons
    assert rows[0]["info_diagnostics"] == info
    assert all(isinstance(row[key], list) for row in rows for key in ("partial_reasons", "info_diagnostics"))


def test_info_missing_resource_does_not_erase_hierarchy_reason(multiversion):
    source = multiversion / "papers" / ID.replace(".", "-") / "versions/v1/source"
    (source / "article.tex").write_text(
        r"\documentclass{article}\begin{document}Text.\bibliography{unavailable}")
    row = pipeline.process_publication_detailed(multiversion, ID).version_status[0]
    assert row["status"] == "partial"
    assert "DOCUMENT_END_MISSING" in row["partial_reasons"]
    assert row["info_diagnostics"] == ["MISSING_BIB_RESOURCE"]


def test_cli_writes_ambiguous_root_review_beside_qa(multiversion, tmp_path):
    directory = multiversion / "papers" / ID.replace(".", "-") / "versions/v1/source"
    (directory / "unused.tex").write_text(
        r"\documentclass{article}\title{" + "x" * 170 + r"}\verb|\begin{thebibliography}|")
    ids = tmp_path / "ids.txt"
    ids.write_text(ID)
    run(multiversion, ids, tmp_path / "out", "ambiguous")
    tables = tmp_path / "out/ambiguous/tables"
    assert (tables / "qa_report.json").is_file()
    review, = json.loads((tables / "root_review.json").read_text())
    assert (review["arxiv_id"], review["version"]) == (ID, 1)
    assert [r["root_file"] for r in review["candidates"]] == ["article.tex", "unused.tex"]
    candidate = review["candidates"][1]
    assert candidate["title"] == "x" * 160
    assert candidate["readme_role"] is None
    assert not candidate["has_thebibliography"]


def test_direct_root_choice_requires_reason(multiversion):
    with pytest.raises(ValueError, match=rf"{ID}v1 stage=root_selection INVALID_ROOT_SELECTION"):
        pipeline.process_publication_detailed(multiversion, ID, root_choices={
            1: {"root_file": "article.tex", "reason": " "}})


def test_unify_field_conflict_flags_publication_not_version(multiversion, monkeypatch):
    original = pipeline.unify_bibliography

    def unify(*args):
        result = original(*args)
        result.warnings.append(
            "[2507.01659] stage=bib_unify v2: BIB_UNIFY_FIELD_CONFLICT: "
            "conflicting 'journal' for key 'renamed'; kept latest value"
        )
        return result

    monkeypatch.setattr(pipeline, "unify_bibliography", unify)
    parsed = pipeline.process_publication_detailed(multiversion, ID)
    assert [r["status"] for r in parsed.version_status] == [
        "ok", "ok", "no_tex", "failed"
    ]
    assert parsed.bib_review is True
    assert "BIB_UNIFY_FIELD_CONFLICT" in parsed.publication_diagnostics["reasons"]


def test_unify_mapping_conflict_marks_only_affected_version_partial(multiversion, monkeypatch):
    original = pipeline.unify_bibliography

    def unify(*args):
        result = original(*args)
        result.warnings.append(
            "[2507.01659] stage=bib_unify v2: BIB_UNIFY_KEY_MAPPING_CONFLICT: "
            "key 'renamed' defined twice with different content; mapping keeps 'first'"
        )
        return result

    monkeypatch.setattr(pipeline, "unify_bibliography", unify)
    parsed = pipeline.process_publication_detailed(multiversion, ID)
    assert [r["status"] for r in parsed.version_status] == [
        "ok", "partial", "no_tex", "failed"
    ]
    assert parsed.bib_review is True
    assert "BIB_UNIFY_KEY_MAPPING_CONFLICT" in parsed.version_status[1]["partial_reasons"]
    assert not parsed.version_status[0]["partial_reasons"]


def test_unknown_kind_dedup_marks_only_affected_version_partial(multiversion, monkeypatch):
    original = pipeline.deduplicate_with_stats

    def dedup(*args):
        elements, hierarchy, stats = original(*args)
        stats["warnings"].append(
            "v2: DEDUP_UNKNOWN_KIND: unknown kind 'unrecognized' given prefix 'x'"
        )
        return elements, hierarchy, stats

    monkeypatch.setattr(pipeline, "deduplicate_with_stats", dedup)
    parsed = pipeline.process_publication_detailed(multiversion, ID)
    assert [r["status"] for r in parsed.version_status] == [
        "ok", "partial", "no_tex", "failed"
    ]
    assert parsed.version_status[1]["reason"] == "DEDUP_UNKNOWN_KIND"
    assert parsed.bib_review is False  # Dedup diagnostics are not bibliography conflicts.
    assert "DEDUP_UNKNOWN_KIND" in parsed.publication_diagnostics["reasons"]


def test_eprint_bridge_does_not_rewrite_citation_to_wrong_work(multiversion):
    source = multiversion / "papers" / ID.replace(".", "-") / "versions/v1/source"
    source.joinpath("refs.bib").write_text(
        "@article{A,title={A Study of Linked References},author={Doe, Jane},"
        "year={2020},eprint={1512.03385}}\n"
        "@article{C,title={A Study of Linked References},author={Doe, Jane},"
        "year={2020}}\n"
        "@article{D,title={A Study of Linked References},author={Doe, Jane},"
        "year={2020},eprint={9999.99999}}\n",
        encoding="utf-8",
    )
    source.joinpath("body.tex").write_text(
        r"See \cite{A} and \cite{D}.", encoding="utf-8"
    )
    result = pipeline.process_publication_detailed(multiversion, ID)
    keys = {entry["citation_key"] for entry in result.bibtex}
    assert {"A", "D"} <= keys, keys
    contents = " ".join(row["content"] for row in result.elements)
    assert r"\cite{A}" in contents
    assert r"\cite{D}" in contents
    assert r"\cite{A} and \cite{A}" not in contents


@pytest.mark.parametrize("message,expected", [
    ("[2507.01659] stage=bib_unify v2: BIB_UNIFY_KEY_MAPPING_CONFLICT: key X", 2),
    ("[2507.01659] stage=bib_unify v14: BIB_UNIFY_AMBIGUOUS_MATCH: key C", 14),
    ("v3: DEDUP_UNKNOWN_KIND: unknown kind 'x'", 3),
    ("v3: DEDUP_CYCLE_AVOIDED: cycle prevented", 3),
    ("[2507.01659] stage=bib_unify: BIB_UNIFY_FIELD_CONFLICT: field", None),
    ("[2507.01659] stage=bib_unify v3: BIB_UNIFY_FIELD_CONFLICT: field", 3),
])
def test_message_version_helper(message, expected):
    assert pipeline._message_version(message) == expected


def test_bibliography_warning_is_not_duplicated_in_publication_audit(multiversion, monkeypatch):
    original = pipeline.unify_bibliography

    def unify(*args):
        result = original(*args)
        result.warnings.append(
            "[2507.01659] stage=bib_unify v2: BIB_UNIFY_MISSING_KEY: synthetic"
        )
        return result

    monkeypatch.setattr(pipeline, "unify_bibliography", unify)
    parsed = pipeline.process_publication_detailed(multiversion, ID)
    matching = [w for w in parsed.warnings if "BIB_UNIFY_MISSING_KEY" in w]
    assert len(matching) == 1
    assert parsed.version_status[1]["status"] == "partial"
    assert parsed.version_status[0]["status"] == "ok"


def test_ambiguous_reference_marks_correct_version_and_keeps_ids_separate(multiversion):
    base = multiversion / "papers" / ID.replace(".", "-") / "versions/v1/source"
    base.joinpath("refs.bib").write_text(
        "@article{C,title={Same Study of Particle Decays},author={Doe, Jane},year={2020}}\n"
        "@article{A,title={Same Study of Particle Decays},author={Doe, Jane},"
        "year={2020},eprint={1512.03385}}\n"
        "@article{D,title={Same Study of Particle Decays},author={Doe, Jane},"
        "year={2020},eprint={9999.99999}}\n",
        encoding="utf-8"
    )
    parsed = pipeline.process_publication_detailed(multiversion, ID)
    assert parsed.bib_review is True
    assert "BIB_UNIFY_AMBIGUOUS_MATCH" in parsed.publication_diagnostics["reasons"]
    assert "BIB_UNIFY_AMBIGUOUS_MATCH" in parsed.version_status[0]["partial_reasons"]
    assert parsed.version_status[0]["status"] == "partial"
    assert parsed.version_status[1]["status"] == "ok"
    keys = {row["citation_key"] for row in parsed.bibtex}
    assert "A" in keys and "D" in keys


def test_cli_writes_bibitem_parse_stats_artifact(multiversion, tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_text(ID + "\n", encoding="utf-8")
    output = tmp_path / "output"
    run(multiversion, ids, output, "stats")
    stats_path = output / "stats/tables/bibitem_parse_stats.json"
    assert stats_path.is_file()
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    assert isinstance(stats, dict)
    assert "raw_only_no_title" not in stats or isinstance(
        stats["raw_only_no_title"], int
    )


def test_bibitem_parse_mode_missing_title_counts_every_mode(multiversion, monkeypatch):
    from m2.src.parsing.contracts import BibEntry
    original = pipeline.extract_bibliography_detailed

    def extract(doc, *, conflict_sink=None):
        if doc.version == 1:
            return [
                BibEntry("raw", "misc", {"parse_mode": "raw_only",
                                        "raw": "Author, journal, 2020"}),
                BibEntry("heuristic", "misc", {"parse_mode": "heuristic",
                                              "raw": "Author, 2020"}),
                BibEntry("parsed", "misc", {"parse_mode": "structured",
                                           "title": "A known title"}),
            ], []
        return original(doc, conflict_sink=conflict_sink)

    monkeypatch.setattr(pipeline, "extract_bibliography_detailed", extract)
    result = pipeline.process_publication_detailed(multiversion, ID)
    stats = result.bibitem_stats
    assert stats["total"] == 3
    assert stats["mode:raw_only"] == 1
    assert stats["mode:raw_only:no_title"] == 1
    assert stats["raw_only_no_title"] == 1
    assert stats["mode:heuristic:no_title"] == 1
    assert stats["mode:structured"] == 1
    assert stats["mode:structured:no_title"] == 0


def test_repeated_dedup_events_are_preserved_in_warning_audit(multiversion, monkeypatch):
    original = pipeline.deduplicate_with_stats
    occurrence = ("v1: DEDUP_STRUCTURAL_OCCURRENCE: sentence "
                  "distinct structural occurrence in this version; created a separate element")
    cycle = ("v2: DEDUP_CYCLE_AVOIDED: paragraph "
             "appears inside itself or reuse would create a cycle; created a separate element")

    def dedup(*args):
        elements, hierarchy, stats = original(*args)
        stats["warnings"].extend([occurrence] * 5 + [cycle] * 3)
        return elements, hierarchy, stats

    monkeypatch.setattr(pipeline, "deduplicate_with_stats", dedup)
    result = pipeline.process_publication_detailed(multiversion, ID)
    assert result.warnings.count(occurrence) == 5
    assert result.warnings.count(cycle) == 3
    counts = result.publication_diagnostics["dedup_warning_counts"]
    assert counts["DEDUP_STRUCTURAL_OCCURRENCE"] >= 5
    assert counts["DEDUP_CYCLE_AVOIDED"] >= 3


@pytest.mark.parametrize("code", [
    "BIB_UNIFY_KEY_MAPPING_CONFLICT",
    "BIB_UNIFY_MISSING_KEY",
    "BIB_UNIFY_AMBIGUOUS_MATCH",
])
def test_merge_warning_sets_specific_stage_and_reason(multiversion, monkeypatch, code):
    original = pipeline.unify_bibliography

    def unify(*args):
        result = original(*args)
        result.warnings.append(
            f"[2507.01659] stage=bib_unify v2: {code}: synthetic"
        )
        return result

    monkeypatch.setattr(pipeline, "unify_bibliography", unify)
    result = pipeline.process_publication_detailed(multiversion, ID)
    status = result.version_status
    assert status[0]["status"] == "ok"
    assert status[1]["status"] == "partial"
    assert status[1]["stage"] == "bibliography_merge"
    assert status[1]["reason"] == code
    assert code in status[1]["partial_reasons"]


def test_qa_counts_repeated_dedup_events_and_ambiguous_bibliography(tmp_path):
    from m2.src.parsing import qa_report
    from m2.src.parsing import export
    tables = tmp_path / "tables"
    export.export_tables([], [], [], tables)
    records = [
        {"arxiv_id": "x", "bib_review": True,
         "bibliography_warning_counts": {"BIB_UNIFY_AMBIGUOUS_MATCH": 2},
         "dedup_warning_counts": {"DEDUP_STRUCTURAL_OCCURRENCE": 5,
                                  "DEDUP_CYCLE_AVOIDED": 3}},
        {"arxiv_id": "y", "bib_review": False,
         "bibliography_warning_counts": {},
         "dedup_warning_counts": {"DEDUP_STRUCTURAL_OCCURRENCE": 4}},
    ]
    report = qa_report.build_qa_report(tables, [], publication_diagnostics=records)
    bib = report["publication_bibliography"]
    assert bib["counts"]["ambiguous_match_occurrences"] == 2
    assert bib["counts"]["publications_with_ambiguous_match"] == 1
    assert bib["rates"]["ambiguous_match_among_processed"]["denominator"] == 2
    dedup = report["publication_deduplication"]["warning_occurrences"]
    assert dedup["DEDUP_STRUCTURAL_OCCURRENCE"] == 9
    assert dedup["DEDUP_CYCLE_AVOIDED"] == 3


def test_merge_reason_priority_when_multiple_codes_coexist(multiversion, monkeypatch):
    original = pipeline.unify_bibliography

    def unify(*args):
        result = original(*args)
        for code in ("BIB_UNIFY_AMBIGUOUS_MATCH",
                     "BIB_UNIFY_MISSING_KEY",
                     "BIB_UNIFY_KEY_MAPPING_CONFLICT"):
            result.warnings.append(f"[{ID}] stage=bib_unify v2: {code}: probe")
        return result

    monkeypatch.setattr(pipeline, "unify_bibliography", unify)
    result = pipeline.process_publication_detailed(multiversion, ID)
    row = result.version_status[1]
    assert row["status"] == "partial"
    assert row["stage"] == "bibliography_merge"
    assert row["reason"] == "BIB_UNIFY_KEY_MAPPING_CONFLICT"
    assert set(pipeline.MERGE_PRIORITY) <= set(row["partial_reasons"])


def test_hierarchy_partial_has_reason_and_version_scoped_warnings(multiversion):
    for version in (1, 2):
        base = (multiversion / "papers" / ID.replace(".", "-")
                / f"versions/v{version}/source/article.tex")
        base.write_text(
            r"\documentclass{article}\begin{document}"
            r"\section{Methods}\begin{itemize}\end{itemize}"
            r"\end{document}", encoding="utf-8"
        )
    result = pipeline.process_publication_detailed(multiversion, ID)
    for version in (1, 2):
        row = result.version_status[version - 1]
        assert row["status"] == "partial"
        assert row["reason"] == "LIST_WITHOUT_ITEMS"
        assert row["stage"] == "hierarchy"
        assert "LIST_WITHOUT_ITEMS" in row["partial_reasons"]
        assert any(f"{ID}v{version} stage=hierarchy LIST_WITHOUT_ITEMS" == w
                   for w in result.warnings)
    assert sum("LIST_WITHOUT_ITEMS" in w for w in result.warnings) == 2


def test_bounded_report_warning_samples_keep_event_counts():
    from m2.src.parsing.cli import _warning_audit
    repeated = "v1: DEDUP_STRUCTURAL_OCCURRENCE: same text"
    events = [repeated] * 31 + ["v2: DEDUP_CYCLE_AVOIDED: same text"] * 4
    audit = _warning_audit(events, samples_per_code=20)
    assert audit["warning_total"] == 35
    assert audit["warning_counts"]["DEDUP_STRUCTURAL_OCCURRENCE"] == 31
    assert audit["warning_counts"]["DEDUP_CYCLE_AVOIDED"] == 4
    assert len(audit["warning_samples"]["DEDUP_STRUCTURAL_OCCURRENCE"]) == 20
    assert audit["warning_samples"]["DEDUP_STRUCTURAL_OCCURRENCE"].count(repeated) == 20


def test_pipeline_rewrites_case_variant_citation_to_canonical_bibtex_key(multiversion):
    source = (multiversion / "papers" / ID.replace(".", "-")
              / "versions/v2/source/body.tex")
    source.write_text(
        r"See \cite[p.~3]{RENAMED}.", encoding="utf-8"
    )
    parsed = pipeline.process_publication_detailed(multiversion, ID)
    assert [row["citation_key"] for row in parsed.bibtex] == ["first"]
    contents = " ".join(row["content"] for row in parsed.elements)
    assert r"\cite[p.~3]{first}" in contents
    assert r"\cite[p.~3]{RENAMED}" not in contents
    assert not parsed.version_status[1]["missing_citation_keys"]


def test_dedup_failed_root_overrides_successful_parser_status(multiversion, monkeypatch):
    from m2.src.parsing.contracts import ParsedDocument
    original = pipeline.parse_hierarchy

    def parse(doc, mapping):
        if doc.version == 1:
            return ParsedDocument(ID, 1, None, "ok", [])
        return original(doc, mapping)

    monkeypatch.setattr(pipeline, "parse_hierarchy", parse)
    result = pipeline.process_publication_detailed(multiversion, ID)
    row = result.version_status[0]
    assert row["status"] == "failed"
    assert row["stage"] == "deduplication"
    assert row["reason"] == "DEDUP_INVALID_ROOT"
    assert result.version_status[1]["status"] == "ok"
    assert result.publication_diagnostics["dedup_warning_counts"]["DEDUP_INVALID_ROOT"] >= 1


def test_source_http_404_kept_as_empty_version_not_failed(tmp_path):
    directory = tmp_path / "input"
    version = directory / "papers" / ID.replace(".", "-") / "versions/v1"
    version.mkdir(parents=True)
    (version.parent.parent / "metadata.json").write_text(json.dumps({
        "arxiv_id": ID, "versions": [1]}))
    manifest = make_manifest(ID, 1)
    manifest.update(download_status="failed", extract_status="pending",
                    source_files=[], error_code="NOT_FOUND")
    (version / "manifest.json").write_text(json.dumps(manifest))
    result = pipeline.process_publication_detailed(directory, ID)
    row = result.version_status[0]
    assert row["status"] == "no_tex"
    assert row["reason"] == "SOURCE_404"
    assert row["has_tex"] is False
    assert not result.elements and not result.bibtex
    ids = tmp_path / "ids.txt"
    ids.write_text(ID + "\n", encoding="utf-8")
    assert main(["--run-dir", str(directory), "--ids-file", str(ids),
                 "--output-dir", str(tmp_path / "out"), "--label", "only-404"]) == 0
