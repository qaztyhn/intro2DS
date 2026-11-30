"""Regression tests for LaTeX metadata cleanup and version-level citation resolving."""
from unittest.mock import patch

from m2.src.parsing import hierarchy
from m2.src.parsing.contracts import GatheredDocument


def _parse(latex, mapping=None):
    source = GatheredDocument(
        arxiv_id="2507.01659",
        version=1,
        root_file="main.tex",
        latex=latex,
        included_files=["main.tex"],
        bib_files={},
        status="ok",
    )
    return hierarchy.parse_hierarchy(source, mapping or {})


def _walk(root):
    yield root
    for child in root.children:
        yield from _walk(child)


def test_title_thanks_and_linebreak_are_cleaned_and_keywords_excluded():
    document = _parse(
        r"\title{First\\Second\thanks{Funded.}}"
        r"\begin{document}"
        r"\keywords{a, b}"
        r"\section{Introduction}Real content."
        r"\end{document}"
    )
    assert document.status == "ok"
    assert document.root.content == "First Second"
    nodes = list(_walk(document.root))
    assert any(node.kind == "sentence" and "Real content." in node.content for node in nodes)
    assert all(r"\keywords" not in node.content for node in nodes)
    assert all(r"\thanks" not in node.content for node in nodes)


def test_resolver_is_built_once_for_multiple_citation_nodes():
    latex = (
        r"\begin{document}\section{Intro}"
        r"See \cite{OLD}. Another \cite{old}."
        r"\end{document}"
    )
    original = hierarchy.build_key_resolver
    with patch.object(hierarchy, "build_key_resolver", wraps=original) as build:
        document = _parse(latex, {"OLD": "canonical"})
    build.assert_called_once()
    contents = [node.content for node in _walk(document.root)]
    assert any(r"\cite{canonical}" in content for content in contents)


def test_keywords_environments_and_ieee_command_are_excluded():
    document = _parse(
        r"\begin{document}"
        r"Before metadata."
        r"\begin{IEEEkeywords}deep learning, graphs\end{IEEEkeywords}"
        r"\begin{keywords}private keyword list\end{keywords}"
        r"\IEEEkeywords{another keyword}"
        r"\section{Introduction}After metadata."
        r"\end{document}"
    )
    assert document.status == "ok"
    contents = [node.content for node in _walk(document.root)]
    assert "Before metadata." in contents
    assert "After metadata." in contents
    for phrase in ("deep learning", "private keyword", "another keyword"):
        assert all(phrase not in content for content in contents)
