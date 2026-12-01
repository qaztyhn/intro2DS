import pytest

from m3.src.contracts import make_table
from m3.src.features import build_pair_batch, normalize_auto_title, normalize_title


def mathml(symbol):
    return ('<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML" display="inline">\n'
            f'<mml:mi>{symbol}</mml:mi>\n</mml:math>')


ENTRY = 'Challenging CDM: 5 Evidence for a Dynamical Dark Energy Late-Time Transition'
REFERENCE = (f'Challenging the {mathml("Λ")} CDM model: 5 {mathml("σ")} evidence for '
             'a dynamical dark energy late-time transition')


def pair(entry, reference):
    paper = '2507.00001'
    bib = make_table('bibtex', [dict(arxiv_id=paper, citation_key='q', title=entry)])
    refs = make_table('references', [dict(arxiv_id=paper, ref_arxiv_id='2301.00001', ref_title=reference)])
    return build_pair_batch(arxiv_id=paper, bibtex=bib, references=refs).pairs.to_pylist()[0]


def test_mathml_similarity():
    for fragment in ('mml', 'xmlns', 'http', 'math'):
        assert fragment not in normalize_title(REFERENCE)
    row = pair(ENTRY, REFERENCE)
    assert max(row['title_similarity'], row['title_compact_similarity']) >= 0.85
    assert pair('ΛCDM', mathml('Λ') + ' CDM')['title_compact_similarity'] == 1


@pytest.mark.parametrize(('raw', 'expected'), [
    (r'$\Lambda$CDM', 'lambdacdm'), (r'\Lambda CDM', 'lambdacdm'), ('ΛCDM', 'lambdacdm'),
    (r'$H_0$', 'h0'), (r'$H_{0}$', 'h0'), (r'$\mathrm{H}_{0}$', 'h0'), ('H0', 'h0'), ('H_0', 'h 0'),
    (r'$5\sigma$', '5sigma'), ('5σ', '5sigma'), (r'$H ^ { 2 }$', 'h2'),
    ('Planck 2018 results. VI.', 'planck 2018 results vi'), ('a < b', 'a b'),
    ('A&lt;i&gt;B&lt;/i&gt;', 'ab'), (r"\c c\'e", 'ce'),
    (r'$\varepsilon\vartheta\varphi\varpi\varrho\varsigma$', 'epsilonthetaphipirhosigma'),
    ('ϵϑϕϖϱς', 'epsilonthetaphipirhosigma'),
    (r'\documentclass[11pt]{article}\usepackage{amsmath}\begin{document}\end{document}', ''),
])
def test_shared_normalization(raw, expected):
    assert normalize_title(raw) == normalize_auto_title(raw) == expected
    assert normalize_title(expected) == expected


def test_placeholder_features_are_missing():
    assert normalize_title('OUP accepted manuscript') == ''
    row = pair('A paper', '<b>OUP accepted manuscript</b>')
    assert row['title_missing']
    assert all(value is None for key, value in row.items() if key.startswith('title_') and key != 'title_missing')


def test_noise_report(tmp_path, capsys):
    import json
    import pyarrow as pa
    import pyarrow.parquet as pq
    from m3.src.tools.title_noise_report import main, title_noise_stats

    titles = [REFERENCE, '&lt;b&gt;OUP accepted manuscript&lt;/b&gt;', None,
              r'\documentclass{article}', r'\usepackage{amsmath} A result', 'a < b']
    expected = dict(total=6, markup=2, html_entity=1, latex_preamble=2,
                    placeholder=1, empty_after_normalization=3)
    assert title_noise_stats(iter(titles)) == expected
    path = tmp_path / 'references.parquet'
    pq.write_table(pa.table({'ref_title': titles}), path)
    main(['--references', str(path)])
    assert json.loads(capsys.readouterr().out) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    ("Bounds for x<y and z>w", "bounds for x y and z w"),
    (r"$\mathcal{N}=4$", "n 4"),
    (r"$\mathbb{R}^n$", "rn"),
    (r"$\text{SU}(2)$", "su 2"),
])
def test_inequalities_and_math_formatting(raw, expected):
    assert normalize_title(raw) == expected
