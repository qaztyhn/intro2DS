"""Regressions found in batch 001 of the 5,000-paper M2 export.

These fixtures are synthetic reductions of source-backed diagnostic patterns.
They must never silence genuine identity or source disagreements.
"""
from m2.src.parsing.bibliography import extract_bibliography_detailed, parse_bibitems, _bibitem_author_text
from m2.src.parsing.contracts import GatheredDocument
from m2.src.parsing.diagnostics import diagnostic_codes


def compare(native, fallback, *, fallback_name="refs.bbl.bib"):
    doc = GatheredDocument('2507.21660', 1, 'main.tex', '', [],
                           {'refs.bib': native, fallback_name: fallback}, 'ok')
    reconciliation = []
    entries, warnings = extract_bibliography_detailed(doc, conflict_sink=reconciliation)
    return entries, warnings, reconciliation


def test_multicomponent_initials_170_are_compatible_but_native_kept():
    entries, warnings, rows = compare(
        '@article{170,title={Multi-component Volterra and Toda type integrable equations},'
        'author={Adler, V.E. and Svinolupov, S.I. and Yamilov, R.I.},'
        'year={1999},journal={Physics Letters A},doi={10.1016/s0375-9601(99)00087-0}}',
        '@article{170,title={Multi-component Volterra and Toda type integrable equations},'
        'author={Adler, V. and Svinolupov, S. and Yamilov, R.},'
        'year={1999},journal={Physics Letters A}}')
    assert not warnings
    assert entries[0].fields['authors'] == ['V.E. Adler', 'S.I. Svinolupov', 'R.I. Yamilov']
    assert rows[0]['conflicting_fields'] == []


def test_initials_cannot_hide_changed_surname_or_first_given_initial():
    _, warnings, _ = compare(
        '@article{x,title={A real paper about autonomous agents},year={2024},'
        'author={Adler, V.E. and Svinolupov, S.I.}}',
        '@article{x,title={A real paper about autonomous agents},year={2024},'
        'author={Adler, Q. and Svinolupov, S.}}')
    assert any('conflicting_fields=authors' in w for w in warnings)


def test_issue_and_article_suffix_journal_34a_are_equivalent():
    entries, warnings, rows = compare(
        '@article{34a,title={Thermodynamic topology of black holes in f (R) gravity},'
        'author={Hazarika, Bidyut and Phukon, Prabwal},year={2024},'
        'journal={Progress of Theoretical and Experimental Physics}}',
        '@article{34a,title={Thermodynamic topology of black holes in f (r) gravity},'
        'author={Hazarika, Bidyut and Phukon, Prabwal},year={2024},'
        'journal={Progress of Theoretical and Experimental Physics, (4):043E01}}')
    assert not warnings
    assert entries[0].fields['journal'] == 'Progress of Theoretical and Experimental Physics'
    assert rows[0]['conflicting_fields'] == []


def test_unrelated_venue_or_absent_identity_must_still_warn():
    _, warnings, _ = compare(
        '@article{x,title={A real study},author={Smith, John},year={2024},journal={Physics Letters A}}',
        '@article{x,title={Another real study},author={Jones, James},year={2024},'
        'journal={Physics Letters A, (4):043E01}}')
    assert any('conflicting_fields=' in w for w in warnings)


def test_identical_native_bibtex_repeat_is_informational_only():
    native = ('@article{same,title={A title},author={Smith, John},year={2024}}\n'
              '@article{same,title={A title},author={Smith, John},year={2024}}')
    entries, warnings, _ = compare(native, '', fallback_name='main.bbl')
    assert len(entries) == 1
    assert any('BIB_DUPLICATE_ENTRY_IDENTICAL' in w for w in warnings)
    reasons, info = diagnostic_codes(warnings)
    assert reasons == []
    assert 'BIB_DUPLICATE_ENTRY_IDENTICAL' in info


def test_changed_native_bibtex_repeat_is_not_suppressed():
    native = ('@article{same,title={A title},author={Smith, John},year={2024}}\n'
              '@article{same,title={A DIFFERENT title},author={Smith, John},year={2024}}')
    _, warnings, _ = compare(native, '', fallback_name='main.bbl')
    assert any('BIB_SOURCE_CONFLICT' in w and 'conflicting_fields=title' in w for w in warnings)
    assert diagnostic_codes(warnings)[0]


def test_revtex_articleno_is_retained_as_eid():
    entries, warnings = parse_bibitems(
        r'\bibitem{x}\bibinfo{title}{Study on a topic} '
        r'\bibinfo{year}{2024}\bibinfo{articleno}{043E01}')
    assert not any('UNSUPPORTED_FIELD: articleno' in warning for warning in warnings)
    assert entries and entries[0].fields.get('eid') == '043E01'


def test_bold_font_declaration_does_not_corrupt_author():
    clean, unknown = _bibitem_author_text(r'{\bfseries V. Adler}')
    assert unknown == []
    assert 'V. Adler' in clean
    entries, warnings = parse_bibitems(
        r'\bibitem{x} {\bfseries V. Adler}.\newblock A real study.'
        r'\newblock \emph{Physics Letters A}, 1999.')
    assert entries
    assert not any('BIBITEM_AUTHOR_MACRO_UNSUPPORTED' in warning for warning in warnings)
