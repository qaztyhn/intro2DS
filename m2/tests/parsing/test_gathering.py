from pathlib import Path
import shutil

import pytest

from m2.src.parsing.contracts import SourceVersion
from m2.src.parsing import gathering as module


def source(tmp_path, files):
    base = tmp_path / 'source'
    base.mkdir()
    for name, content in files.items():
        p = base / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
    return SourceVersion('2507.01659', 1, base, tuple(files), 'ok', 'ok')


@pytest.mark.parametrize('fixture,root,files', [
    ('single_file', 'paper.tex', ['paper.tex']),
    ('multi_file', 'article.tex', ['article.tex', 'chapters/introduction.tex', 'methods.tex']),
    ('nested_include', 'manuscript.tex', ['manuscript.tex', 'sections/first.tex', 'sections/second.tex']),
])
def test_fixture_gathering(tmp_path, fixture, root, files):
    base = tmp_path / 'source'
    shutil.copytree(Path(__file__).parent / 'fixtures' / fixture, base)
    names = tuple(p.relative_to(base).as_posix() for p in base.rglob('*') if p.is_file())
    result = module.gather_source(SourceVersion('2507.01659', 1, base, names, 'ok', 'ok'))
    assert result.status == 'ok', result.warnings
    assert result.root_file == root
    assert result.included_files == files
    assert 'UNUSED_SOURCE_MUST_NOT_ENTER' not in result.latex
    if fixture == 'multi_file':
        assert list(result.bib_files) == ['refs.bib']
        assert '\\bibliography{refs}' in result.latex
        assert '\\cite{example2025}' in result.latex


def test_comments_percent_literals_and_unused_bibliography(tmp_path):
    item = source(tmp_path, {
        'root.tex': '\\documentclass{article}\n% \\input{missing}\nA% comment\nB\\% C\n'
                    '\\verb|% \\input{missing}|\n\\begin{verbatim}\\input{missing}\\end{verbatim}',
        'unused.bib': '@article{x,title={Unused}}'})
    result = module.gather_source(item)
    assert result.status == 'ok'
    assert 'AB\\% C' in result.latex
    assert '% \\input{missing}' in result.latex  # Literal content is preserved.
    assert result.bib_files == {}


@pytest.mark.parametrize('root', ['main.tex', 'paper.tex', 'nested/document.tex'])
def test_root_name_is_not_hardcoded(tmp_path, root):
    result = module.gather_source(source(tmp_path, {root: '\\documentclass{article}X'}))
    assert result.status == 'ok' and result.root_file == root


@pytest.mark.parametrize('declaration', [r'\documentstyle{amsppt}',
                                          r'\documentstyle[12pt]{article}'])
def test_legacy_documentstyle_is_a_root(tmp_path, declaration):
    result = module.gather_source(source(tmp_path, {'paper.tex': declaration + ' BODY'}))
    assert result.status == 'ok'
    assert result.root_file == 'paper.tex'


def test_bare_input_stops_before_following_documentstyle(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'paper.tex': r'\input amstex\documentstyle{amsppt} BODY',
    }))
    assert result.status == 'partial'
    assert result.root_file == 'paper.tex'
    assert any('MISSING_DEPENDENCY' in warning for warning in result.warnings)


def test_repeated_include_expands_twice_but_inventory_is_unique(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}A\\input{part}B\\input{part}C', 'part.tex': 'X'}))
    assert result.status == 'ok'
    assert result.latex.endswith('AXBXC')
    assert result.included_files == ['r.tex', 'part.tex']


def test_missing_include_keeps_command_and_returns_partial(tmp_path):
    result = module.gather_source(source(tmp_path, {'r.tex': '\\documentclass{article}\\input{absent}'}))
    assert result.status == 'partial'
    assert '\\input{absent}' in result.latex
    assert any('MISSING_DEPENDENCY' in w and '2507.01659v1' in w for w in result.warnings)


def test_cycle_is_not_global_dedup_and_does_not_recurse_forever(tmp_path):
    result = module.gather_source(source(tmp_path, {'r.tex': '\\documentclass{article}\\input{a}',
        'a.tex': '\\input{b}', 'b.tex': '\\input{a}'}))
    assert result.status == 'partial'
    assert any('INCLUDE_CYCLE' in w for w in result.warnings)
    assert result.included_files == ['r.tex', 'a.tex', 'b.tex']


@pytest.mark.parametrize('files,code', [
    ({'a.tex': 'No class'}, 'NO_ROOT'),
    ({'a.tex': '\\documentclass{article}', 'main.tex': '\\documentclass{article}'}, 'AMBIGUOUS_ROOT'),
    ({'a.tex': '\\documentclass{article}\\documentclass{book}'}, 'MULTIPLE_ROOT_DECLARATIONS'),
])
def test_root_failures_are_explicit(tmp_path, files, code):
    result = module.gather_source(source(tmp_path, files))
    assert result.status == 'failed' and not result.latex
    assert any(code in w for w in result.warnings)


def test_included_standalone_root_is_not_an_independent_document(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'main.tex': r'\documentclass{article}\input{figure}\begin{document}MAIN\end{document}',
        'figure.tex': r'\documentclass{standalone}\begin{document}FIGURE\end{document}',
    }))
    assert result.status == 'partial'
    assert result.root_file == 'main.tex'
    assert result.included_files == ['main.tex', 'figure.tex']
    assert 'MAIN' in result.latex and 'FIGURE' in result.latex
    assert any('ROOT_SELECTED_BY_DEPENDENCY_GRAPH' in w for w in result.warnings)


def test_independent_roots_remain_ambiguous(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'article.tex': r'\documentclass{article}\begin{document}ARTICLE\end{document}',
        'supplement.tex': r'\documentclass{article}\begin{document}SUPPLEMENT\end{document}',
    }))
    assert result.status == 'failed'
    assert any('AMBIGUOUS_ROOT' in w for w in result.warnings)


def test_end_document_stops_root_scan_and_discards_trailing_template(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'article.tex': (r'\documentclass{article}\begin{document}ARTICLE\end{document}'
                        r'\documentclass{book}\begin{document}TEMPLATE\end{document}'),
    }))
    assert result.status == 'ok'
    assert result.root_file == 'article.tex'
    assert 'ARTICLE' in result.latex and 'TEMPLATE' not in result.latex


@pytest.mark.parametrize('environment', ['vquote', 'filecontents', 'filecontents*'])
def test_documentclass_inside_code_sample_is_not_a_root(tmp_path, environment):
    result = module.gather_source(source(tmp_path, {
        'article.tex': (r'\documentclass{article}'
                        + f'\\begin{{{environment}}}\\documentclass{{book}}'
                        + f'\\end{{{environment}}}'
                        + r'\begin{document}ARTICLE\end{document}'),
    }))
    assert result.status == 'ok'
    assert result.root_file == 'article.tex'


def test_relative_parent_include_inside_source_and_ambiguity(tmp_path):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}\\input{section/a}',
        'section/a.tex': '\\input{../shared}', 'shared.tex': 'SHARED'})
    result = module.gather_source(item)
    assert result.status == 'ok' and 'SHARED' in result.latex
    # Both file-relative and root-relative matches must not be chosen silently.
    (item.source_dir / 'section/part.tex').write_text('LOCAL')
    (item.source_dir / 'part.tex').write_text('GLOBAL')
    (item.source_dir / 'section/a.tex').write_text('\\input{part}')
    item = SourceVersion(item.arxiv_id, 1, item.source_dir,
        (*item.source_files, 'section/part.tex', 'part.tex'), 'ok', 'ok')
    result = module.gather_source(item)
    assert result.status == 'partial' and any('AMBIGUOUS_PATH' in w for w in result.warnings)
    assert 'LOCAL' not in result.latex and 'GLOBAL' not in result.latex


@pytest.mark.parametrize('target', ['../outside.tex', '/etc/passwd', 'C:/secret.tex', '\\filename'])
def test_unsafe_or_dynamic_include_is_never_opened(tmp_path, target):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}\\input{' + target + '}'})
    result = module.gather_source(item)
    assert result.status == 'partial'
    assert len(result.included_files) == 1
    assert any('UNSAFE_PATH' in w or 'DYNAMIC_PATH' in w for w in result.warnings)


def test_unlisted_existing_file_is_not_gathered(tmp_path):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}\\input{extra}'})
    (item.source_dir / 'extra.tex').write_text('UNDECLARED')
    result = module.gather_source(item)
    assert result.status == 'partial' and 'UNDECLARED' not in result.latex


def test_includeonly_and_known_conditionals(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}\\includeonly{a}\\include{a}\\include{b}'
                 '\\iffalse\\input{missing}\\else YES\\fi\\iftrue TRUE\\else FALSE\\fi',
        'a.tex': 'ALLOWED', 'b.tex': 'EXCLUDED'}))
    assert result.status == 'ok', result.warnings
    assert 'ALLOWED' in result.latex and 'EXCLUDED' not in result.latex
    assert 'YES' in result.latex and 'TRUE' in result.latex and 'FALSE' not in result.latex
    assert result.included_files == ['r.tex', 'a.tex']


def test_unknown_condition_and_macro_directive_not_followed(tmp_path):
    result = module.gather_source(source(tmp_path, {'r.tex': '\\documentclass{article}'
        '\\newcommand{\\load}{\\input{missing}}'
        '\\iffoo\\input{missing}\\else\\input{also_missing}\\fi'}))
    assert result.status == 'partial'
    assert any('DEFERRED_MACRO_DIRECTIVE' in w for w in result.warnings)
    assert any('UNRESOLVED_CONDITIONAL' in w for w in result.warnings)
    assert not any('MISSING_DEPENDENCY' in w for w in result.warnings)


def test_macro_and_literal_documentclass_are_not_roots(tmp_path):
    result = module.gather_source(source(tmp_path, {'r.tex': '\\newcommand{\\demo}{\\documentclass{article}}'
        '\\begin{verbatim}\\documentclass{book}\\end{verbatim}'}))
    assert result.status == 'failed' and any('NO_ROOT' in w for w in result.warnings)


def test_bib_resources_only_from_active_tex_and_preserve_figures(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}\\addbibresource[location=local]{refs.bib}'
                 '\\begin{figure}\\includegraphics{not-retained.png}\\caption{Text}\\end{figure}',
        'refs.bib': '@article{x,title={T}}', 'unused.tex': '\\bibliography{missing}'}))
    assert result.status == 'ok', result.warnings
    assert result.bib_files == {'refs.bib': '@article{x,title={T}}'}
    assert '\\includegraphics{not-retained.png}' in result.latex


def test_no_tex_and_source_failure_states(tmp_path):
    no_tex = SourceVersion('2507.01659', 2, tmp_path / 'absent', (), 'ok', 'empty', 'NO_TEX_SOURCE')
    assert module.gather_source(no_tex).status == 'no_tex'
    missing = SourceVersion('2507.01659', 3, tmp_path, (), 'failed', 'pending', 'NOT_FOUND')
    result = module.gather_source(missing)
    assert result.status == 'no_tex' and any('SOURCE_404' in w for w in result.warnings)

    failed = SourceVersion('2507.01659', 4, tmp_path, (), 'failed', 'pending', 'HTTP_403')
    result = module.gather_source(failed)
    assert result.status == 'failed' and any('HTTP_403' in w for w in result.warnings)


def test_declared_missing_file_blocks_root_certainty(tmp_path):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}'})
    item = SourceVersion(item.arxiv_id, 1, item.source_dir, (*item.source_files, 'missing.tex'), 'ok', 'ok')
    result = module.gather_source(item)
    assert result.status == 'failed' and any('ROOT_SCAN_INCOMPLETE' in w for w in result.warnings)


def test_encoding_fallback_reported_only_for_used_file(tmp_path):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}Body', 'unused.tex': b'\xff unused'})
    assert module.gather_source(item).status == 'ok'
    (item.source_dir / 'r.tex').write_bytes(b'\\documentclass{article}\n\xff')
    result = module.gather_source(item)
    assert result.status == 'partial' and any('ENCODING_LATIN1_FALLBACK' in w for w in result.warnings)


def test_limits_are_explicit_and_input_is_unchanged(tmp_path, monkeypatch):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}\\input{part}\\input{part}', 'part.tex': 'X' * 100})
    before = {p: p.read_bytes() for p in item.source_dir.rglob('*') if p.is_file()}
    monkeypatch.setattr(module, 'MAX_OUTPUT_CHARS', 120)
    result = module.gather_source(item)
    assert result.status == 'failed' and any('OUTPUT_SIZE_LIMIT' in w for w in result.warnings)
    assert all(p.read_bytes() == value for p, value in before.items())


def test_symlink_source_refused_before_content_read(tmp_path, monkeypatch):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}'})
    target = item.source_dir / 'r.tex'
    original = Path.is_symlink
    monkeypatch.setattr(Path, 'is_symlink', lambda path: path == target or original(path))
    result = module.gather_source(item)
    assert result.status == 'failed' and any('symlink' in w for w in result.warnings)


def test_literal_import_and_nested_subimport(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}\\import{parts/}{first}',
        'parts/first.tex': 'FIRST\\subimport{more/}{second.tex}',
        'parts/more/second.tex': 'SECOND'}))
    assert result.status == 'ok'
    assert 'FIRSTSECOND' in result.latex


def test_includeonly_normalizes_dot_paths_and_does_not_hide_dynamic_target(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}\\includeonly{./a.tex}\\include{a}\\include{\\target}',
        'a.tex': 'ALLOWED'}))
    assert 'ALLOWED' in result.latex
    assert result.status == 'partial' and any('DYNAMIC_PATH' in w for w in result.warnings)


def test_inactive_root_and_comment_environment_do_not_create_ambiguity(tmp_path):
    result = module.gather_source(source(tmp_path, {'r.tex': '\\documentclass{article}REAL',
        'unused.tex': '\\iffalse\\documentclass{book}\\fi\\begin{comment}\\documentclass{report}\\end{comment}'}))
    assert result.status == 'ok' and result.root_file == 'r.tex'


def test_inline_bibliography_kept_for_tv3_and_endinput_stops_tail(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}\\input{b}',
        'b.tex': '\\begin{thebibliography}{1}\\bibitem{k}Entry\\end{thebibliography}\n\\endinput\n\\input{missing}'}))
    assert result.status == 'ok'
    assert '\\bibitem{k}' in result.latex and 'missing' not in result.latex


def test_file_and_include_depth_limits_are_reported(tmp_path, monkeypatch):
    item = source(tmp_path, {'r.tex': '\\documentclass{article}\\input{a}', 'a.tex': '\\input{b}', 'b.tex': 'B'})
    monkeypatch.setattr(module, 'MAX_DEPTH', 2)
    result = module.gather_source(item)
    assert result.status == 'failed' and any('INCLUDE_DEPTH_LIMIT' in w for w in result.warnings)
    monkeypatch.setattr(module, 'MAX_FILE_BYTES', 2)
    result = module.gather_source(item)
    assert result.status == 'failed' and any('SOURCE_SIZE_LIMIT' in w for w in result.warnings)


def test_math_iff_does_not_hide_later_includes(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}$a\\iff b$\\input{part}', 'part.tex': 'REACHED'}))
    assert result.status == 'ok', result.warnings
    assert 'REACHED' in result.latex


def test_conditional_macro_with_unbraced_control_token_does_not_follow_branches(tmp_path):
    result = module.gather_source(source(tmp_path, {
        'r.tex': '\\documentclass{article}\\ifdef\\somecmd{\\input{absent}}{\\input{also_absent}}'}))
    assert result.status == 'partial'
    assert any('UNRESOLVED_CONDITIONAL' in w for w in result.warnings)
    assert not any('MISSING_DEPENDENCY' in w for w in result.warnings)


def test_compilation_root_bbl_included_unused_bbl_ignored(tmp_path):
    item = source(tmp_path, {
        "main.tex": r"\documentclass{article}\begin{document}Text \cite{x}.\end{document}",
        "main.bbl": r"\bibitem{x} Smith 2020.",
        "unused.bbl": r"\bibitem{unused} Jones 2020.",
    })
    result = module.gather_source(item)
    assert result.status == "ok", result.warnings
    assert list(result.bib_files) == ["main.bbl"]
    assert "unused" not in result.latex


def test_explicit_bbl_input_does_not_enter_hierarchy(tmp_path):
    item = source(tmp_path, {
        "main.tex": (r"\documentclass{article}\begin{document}"
                     r"Text \cite{x}.\input{bib/refs.bbl}\end{document}"),
        "bib/refs.bbl": r"\bibitem{x} Smith 2020.",
    })
    result = module.gather_source(item)
    assert result.status == "ok", result.warnings
    assert list(result.bib_files) == ["bib/refs.bbl"]
    assert r"\bibitem" not in result.latex


def test_two_root_bbl_paths_are_ambiguous(tmp_path):
    item = source(tmp_path, {
        "nested/main.tex": r"\documentclass{article}\begin{document}X\end{document}",
        "nested/main.bbl": r"\bibitem{x} A.",
        "main.bbl": r"\bibitem{y} B.",
    })
    result = module.gather_source(item)
    assert result.status == "partial"
    assert not result.bib_files
    assert any("AMBIGUOUS_BBL_RESOURCE" in w for w in result.warnings)


def write_asset_audit(item, pairs):
    import json
    from m1.src.stages.source_assets import POLICY

    records = [dict(original=original, derived=derived, conversion=conversion)
               for original, derived, conversion in pairs]
    path = item.source_dir.parent / 'source_assets_audit.json'
    path.write_text(json.dumps(dict(policy=POLICY, arxiv_id=item.arxiv_id, version=item.version,
                                    records=records)), encoding='utf-8')
    return path


@pytest.mark.parametrize('extension', ['ltx', 'latex'])
def test_document_suffix_in_audit_determines_eligibility(tmp_path, extension):
    original = 'paper.' + extension
    name = original + '.tex'
    item = source(tmp_path, {name: r'\documentclass{article}\input{rogue}',
                             'rogue.tex': r'\documentclass{article}Support body.'})
    write_asset_audit(item, [(original, name, 'text_asset_to_tex'),
                             ('rogue.sty', 'rogue.tex', 'text_asset_to_tex')])
    doc = module.gather_source(item)
    assert (doc.root_file, doc.status, doc.warnings) == (name, 'ok', [])
    assert 'Support body.' in doc.latex


@pytest.mark.parametrize('name', ['macros.tex', 'genuine.sty.tex'])
def test_native_documentclass_remains_a_root_with_or_without_audit(tmp_path, name):
    item = source(tmp_path, {n: r'\documentclass{article}' for n in ('main.tex', name)})
    for audited in (False, True):
        if audited:
            write_asset_audit(item, [(n, n, 'unchanged') for n in item.source_files])
        doc = module.gather_source(item)
        assert doc.status == 'failed' and any('AMBIGUOUS_ROOT' in w for w in doc.warnings)


def test_derived_document_fallback_requires_an_active_root(tmp_path):
    item = source(tmp_path, {'snippet.tex': 'Just a fragment.',
                             'paper.inc.tex': r'\documentclass{article}\begin{document}Body.\end{document}'})
    legacy = module.gather_source(item)
    assert (legacy.root_file, legacy.status) == ('paper.inc.tex', 'ok')
    write_asset_audit(item, [('snippet.tex', 'snippet.tex', 'unchanged'),
                             ('paper.inc', 'paper.inc.tex', 'text_asset_to_tex')])
    doc = module.gather_source(item)
    assert (doc.root_file, doc.status) == ('paper.inc.tex', 'partial')
    assert any('stage=gather ROOT_FROM_DERIVED_ASSET:' in w for w in doc.warnings)
    (item.source_dir / 'paper.inc.tex').write_text('Another fragment.')
    doc = module.gather_source(item)
    assert doc.status == 'failed' and any('NO_ROOT' in w for w in doc.warnings)


def test_derived_fallback_keeps_independent_roots_ambiguous(tmp_path):
    files = {'one.inc.tex': r'\documentclass{article}', 'two.txt.tex': r'\documentclass{book}'}
    item = source(tmp_path, files)
    write_asset_audit(item, [(n.removesuffix('.tex'), n, 'text_asset_to_tex') for n in files])
    doc = module.gather_source(item)
    assert (doc.status, doc.root_file) == ('failed', None)
    assert any('AMBIGUOUS_ROOT:' in w for w in doc.warnings)
    assert any('ROOT_FROM_DERIVED_ASSET:' in w for w in doc.warnings)


def test_incomplete_preserve_audit_reports_version_error(tmp_path):
    item = source(tmp_path, {'main.tex': r'\documentclass{article}'})
    write_asset_audit(item, [])
    doc = module.gather_source(item)
    assert doc.status == 'failed'
    assert any(f'{item.arxiv_id}v1 stage=gather INVALID_SOURCE_ASSET_AUDIT:' in w for w in doc.warnings)


def test_legacy_audit_never_promotes_package_to_root(tmp_path):
    item = source(tmp_path, {'snippet.tex': 'Just a fragment.',
                             'style.sty.tex': r'\documentclass{article}\begin{document}Style.\end{document}'})
    write_asset_audit(item, [('snippet.tex', 'snippet.tex', 'unchanged'),
                             ('style.sty', 'style.sty.tex', 'text_asset_to_tex')])
    doc = module.gather_source(item)
    assert doc.status == 'failed' and doc.root_file is None
    assert any('NO_ROOT' in warning for warning in doc.warnings)
