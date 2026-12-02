from pathlib import Path
import csv
import json

import pyarrow as pa

import pyarrow.parquet as pq
import pytest
from rapidfuzz import fuzz

from m3.src.contracts import MaskConfig, make_table, validate_pairs
from m3.src.features import (FEATURE_NAMES, PAIR_SCHEMA, _person_compatible, _rule_authors,
                             arxiv_submission_year, build_pair_batch, extract_entry_arxiv_ids, extract_year,
                             get_first_author_surname, is_masked, normalize_title,
                             prepare_pairs)
from m3.src.pairing import main as run_pairing, read_ids

P, R1, R2 = '2507.00001', '2301.00001', '2301.00002'


def test_author_pair_count_is_independent_of_order():
    from itertools import permutations
    from m3.src.features import _auto_author_pair_count, _auto_author_signal

    for entry in permutations(["J. Smith", "John Smith"]):
        for refs in permutations(["John Smith", "James Smith"]):
            assert _auto_author_pair_count(entry, refs) == 2
            # Unrelated leading author exercises the coauthor route instead of "first".
            assert _auto_author_signal(("Anna Brown", *entry), refs) == "coauthors"
    assert _auto_author_pair_count(["J. Smith", "John Smith"], ["John Smith"]) == 1


def test_compound_given_names_without_hyphen():
    assert _person_compatible('Guangchi Fang', 'Guang-Chi Fang')
    assert _person_compatible('Honghui Liu', 'Hong-Hui Liu')
    assert _person_compatible('Man-Di Zhao', 'Mandi Zhao')
    assert not _person_compatible('Yuqi Wang', 'Yu-Quan Wang')
    assert not _person_compatible('B. P. Abbott', 'T. Abbott')
    assert not _person_compatible('Paul A. Smith', 'Paula Smith')


def test_rule_author_fragments_and_collaboration_prefix():
    assert _rule_authors(['Morris', 'M. R. (2020)']) == ['M. R. Morris']
    assert _rule_authors(['Hagendorff', 'T. (2020)']) == ['T. Hagendorff']
    assert _rule_authors(['Smith', 'Jane Doe']) == ['Smith', 'Jane Doe']
    assert _person_compatible('M. Abdul Karim', 'Desi Collaboration M. Abdul-Karim')
    assert not _person_compatible('M. Abdul Karim', 'Desi Collaboration T. Abdul-Karim')
    assert not _person_compatible('B. P. Abbott', 'The Ligo Scientific Collaboration')


def test_arxiv_id_year_is_submission_year():
    assert arxiv_submission_year('2301.00001') == 2023
    assert arxiv_submission_year('1912.11929') == 2019
    assert arxiv_submission_year('0704.0001') == 2007
    assert arxiv_submission_year('hep-th/9901001') == 1999
    assert arxiv_submission_year('0703.0001') is None


def test_rule_year_preserves_valid_reference_date_despite_different_arxiv_year():
    bib = make_table('bibtex', [dict(arxiv_id=P, citation_key='k',
                                    title='GASOL: Gas Analysis and Optimization',
                                    authors=['Elvira Albert'], year=2020)])
    refs = make_table('references', [dict(arxiv_id=P, ref_arxiv_id='1912.11929',
                                          ref_title='GASOL: Gas Analysis and Optimization',
                                          ref_authors=['Elvira Albert'],
                                          ref_submission_date='2014-12-15')])
    row = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs).pairs.to_pylist()[0]
    assert row['year_diff'] == 6  # The baseline model feature is unchanged.
    assert row['auto_year_diff'] == 6
    assert row['auto_ref_year_from_id'] is False
    assert row['auto_author_signal'] is None


def test_rule_id_survives_model_feature_mask():
    bib, refs = tables()
    batch = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs,
                             mask=MaskConfig(fraction=1.0, seed=2026))
    row = batch.pairs.to_pylist()[0]
    assert row['arxiv_id_match'] is None and row['auto_id_match'] is True


def tables():
    bib = make_table('bibtex', [
        {'arxiv_id': P, 'citation_key': 'q1', 'title': r'{Deep} Learning for Images',
         'authors': ['Smith, John', 'Brown, Jane'], 'year': 2023,
         'url': 'https://arxiv.org/abs/2301.00001v2'},
        {'arxiv_id': P, 'citation_key': 'q2'}])
    refs = make_table('references', [
        {'arxiv_id': P, 'ref_arxiv_id': R1, 'ref_title': 'Deep learning for images.',
         'ref_authors': ['John Smith', 'Jane Brown'], 'ref_submission_date': '2023-01-01'},
        {'arxiv_id': P, 'ref_arxiv_id': R2, 'ref_title': 'Quantum computing',
         'ref_authors': ['Jane Doe'], 'ref_submission_date': '2021-01-01'}])
    return bib, refs


def test_cleaning():
    assert normalize_title(r'{Deep} \textbf{Learning}: an Introduction!') == 'deep learning an introduction'
    assert normalize_title(r"Garc\'{i}a") == 'garcia'
    assert get_first_author_surname(['Smith, John']) == 'smith'
    assert get_first_author_surname(['John Smith']) == 'smith'
    assert extract_entry_arxiv_ids({'arxiv_id': P, 'doi': '10.48550/arXiv.2301.00001'}) == {R1}
    assert extract_entry_arxiv_ids({'arxiv_id': P, 'doi': '10.1000/2301.00001'}) == set()
    assert extract_entry_arxiv_ids({'arxiv_id': P, 'journal': 'arXiv:hep-th/9901001v2'}) == {'hep-th/9901001'}


@pytest.mark.parametrize('entry,reference', [
    (r'Spinning and excited black holes in Einstein-scalar-Gauss\textendashBonnet theory',
     'Spinning and excited black holes in Einstein-scalar-Gauss–Bonnet theory'),
    (r'Spinning black holes in Einstein\textendashGauss-Bonnet\textendashdilaton theory: Nonperturbative solutions',
     'Spinning black holes in Einstein–Gauss-Bonnet–dilaton theory: Nonperturbative solutions'),
    (r'Post-Newtonian gravitational and scalar waves in scalar-Gauss\textendashBonnet gravity',
     'Post-Newtonian gravitational and scalar waves in scalar-Gauss–Bonnet gravity'),
    (r'Broad search for gravitational waves from subsolar-mass binaries through LIGO and Virgo\textquoterights third observing run',
     'Broad search for gravitational waves from subsolar-mass binaries through LIGO and Virgo’s third observing run'),
])
def test_manual_tex_title_variants_normalize_exactly(entry, reference):
    assert normalize_title(entry) == normalize_title(reference)


def test_manual_math_title_variant_passes_near_threshold():
    entry = r'Efficient magic state factories with a catalyzed $|\text{CC}{Z}\rangle$ to $2|{T}\rangle$ transformation'
    reference = 'Efficient magic state factories with a catalyzed|CCZ⟩to2|T⟩transformation'
    left, right = normalize_title(entry), normalize_title(reference)
    assert left != right
    assert left.replace(' ', '') == right.replace(' ', '')
    assert fuzz.ratio(left, right) / 100 >= .95


@pytest.mark.parametrize('full,initialled', [
    ('Rajeev Acharya', 'R. Acharya'),
    ('Deborah Ferguson', 'D. Ferguson'),
    ('David Reitze', 'D. Reitze'),
])
def test_id_author_conflict_respects_compatible_first_initial(full, initialled):
    title = 'A distinct paper title'
    bib = make_table('bibtex', [dict(arxiv_id=P, citation_key='k', title=title,
                                    authors=[full], year=2023,
                                    url=f'https://arxiv.org/abs/{R1}')])
    refs = make_table('references', [dict(arxiv_id=P, ref_arxiv_id=R1,
                                          ref_title=title,
                                          ref_authors=[initialled, 'Evelyn Allsup'],
                                          ref_submission_date='2023-01-01')])
    row = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs).pairs.to_pylist()[0]
    assert row['auto_id_match'] is True
    assert row['auto_author_signal'] == 'first'
    assert row['auto_id_full_author_conflict'] is False


def test_pairs_and_missing():
    bib, refs = tables()
    result = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs)
    validate_pairs(result.queries, refs, result.pairs)
    assert result.queries.num_rows == 2 and result.pairs.num_rows == 4
    rows = result.pairs.to_pylist()
    assert rows[0]['title_similarity'] == 1.0
    assert rows[0]['first_author_match'] is True
    assert rows[0]['year_diff'] == 0 and rows[0]['arxiv_id_match'] is True
    assert rows[0]['author_overlap'] == 1.0
    assert rows[1]['year_diff'] == 2 and rows[1]['arxiv_id_match'] is False
    assert rows[2]['title_similarity'] is None and rows[2]['title_missing'] is True
    assert rows[2]['arxiv_id_match'] is None
    empty = build_pair_batch(arxiv_id=P, bibtex=bib, references=make_table('references', []))
    assert empty.queries.num_rows == 2 and empty.pairs.num_rows == 0
    assert empty.pairs.schema.field("title_compact_similarity") == pa.field("title_compact_similarity", pa.float64())
    assert empty.pairs.schema.equals(PAIR_SCHEMA)
    assert build_pair_batch(arxiv_id=P, bibtex=bib, references=refs).pairs.equals(result.pairs)


def test_normalized_candidates_and_old_id():
    bib, refs = tables()
    duplicate = make_table('references', refs.to_pylist() + [{'arxiv_id': P, 'ref_arxiv_id': 'arXiv:2301.00001v2'}])
    result = build_pair_batch(arxiv_id=P, bibtex=bib, references=duplicate)
    assert result.pairs.num_rows == 4 and result.pairs.to_pylist()[0]['title_similarity'] == 1.0
    old = 'hep-th/9901001'
    result = build_pair_batch(arxiv_id=old, bibtex=make_table('bibtex',[{'arxiv_id':old,'citation_key':'k'}]),
                              references=make_table('references',[{'arxiv_id':old,'ref_arxiv_id':'hep-th/9901002v2'}]))
    assert result.pairs.to_pylist()[0]['ref_arxiv_id'] == 'hep-th/9901002'


def test_complementary_duplicate_metadata_populates_author_and_year_features():
    bib = make_table('bibtex', [dict(arxiv_id=P, citation_key='k', title='Paper A',
                                    authors=['Alice Smith'], year=2023)])
    rows = [dict(arxiv_id=P, ref_arxiv_id='arXiv:2301.00001v2', ref_title='Paper A',
                 ref_authors=['Alice Smith'], ref_s2_id='S2-123'),
            dict(arxiv_id=P, ref_arxiv_id=R1, ref_title='Paper A',
                 ref_submission_date='2023-01-15', ref_s2_id='S2-123')]
    before = make_table('references', rows)
    first = build_pair_batch(arxiv_id=P, bibtex=bib, references=before).pairs
    second = build_pair_batch(arxiv_id=P, bibtex=bib, references=make_table('references', rows[::-1])).pairs
    assert first.equals(second)
    assert first.num_rows == 1
    pair = first.to_pylist()[0]
    assert pair['ref_arxiv_id'] == R1
    assert pair['first_author_match'] is True and pair['author_overlap'] == 1.0
    assert pair['year_diff'] == 0 and pair['year_missing'] is False
    assert before.equals(make_table('references', rows))


def test_foreign_and_duplicate_query():
    bib, refs = tables()
    foreign = make_table('references', refs.to_pylist() + [{'arxiv_id':'2507.00002','ref_arxiv_id':R1}])
    with pytest.raises(ValueError, match='expected'):
        build_pair_batch(arxiv_id=P, bibtex=bib, references=foreign)
    with pytest.raises(ValueError, match='trùng'):
        build_pair_batch(arxiv_id=P, bibtex=make_table('bibtex', bib.to_pylist()*2), references=refs)


def test_mask():
    bib, refs = tables()
    before = bib.to_pylist()
    original = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs).pairs
    masked = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs, mask=MaskConfig(fraction=1)).pairs
    assert masked['arxiv_id_match'].null_count == 4
    for name in original.schema.names:
        if name != 'arxiv_id_match':
            assert original[name].equals(masked[name])
    assert bib.to_pylist() == before
    mask = MaskConfig(fraction=.5, seed=2026)
    selected = [is_masked(P, str(k), mask) for k in range(2000)]
    assert .45 < sum(selected)/len(selected) < .55
    assert selected == [is_masked(P, str(k), mask) for k in range(2000)]
    with pytest.raises(ValueError):
        build_pair_batch(arxiv_id=P, bibtex=bib, references=refs, mask=MaskConfig(fraction=2))


def test_prepare_pairs(tmp_path, capsys):
    bib, refs = tables()
    empty_paper = '2507.00002'
    bib = make_table('bibtex', bib.to_pylist() + [{'arxiv_id':empty_paper,'citation_key':'q3'}])
    catalog = tmp_path/'catalog'; catalog.mkdir()
    pq.write_table(bib, tmp_path/'bibtex.parquet')
    for name, table in {
        'papers': make_table('papers',[{'arxiv_id':a} for a in (P,empty_paper)]),
        'references': refs,
        'queries': make_table('queries',[{'arxiv_id':r['arxiv_id'],'citation_key':r['citation_key']} for r in bib.to_pylist()]),
        'crawl_status': make_table('crawl_status',[{'arxiv_id':P,'status':'ok','candidate_count':2},
                                                 {'arxiv_id':empty_paper,'status':'empty','candidate_count':0}])}.items():
        pq.write_table(table,catalog/f'{name}.parquet')
    kwargs = dict(catalog_dir=catalog,bibtex_path=tmp_path/'bibtex.parquet',publication_ids=[empty_paper,P])
    out = prepare_pairs(**kwargs,output_dir=tmp_path/'out')
    ids_file = tmp_path / 'ids.txt'
    ids_file.write_text(P + '\n')
    cli_out = tmp_path / 'cli-out'
    assert run_pairing(['--catalog-dir', str(catalog), '--bibtex-path', str(kwargs['bibtex_path']),
                        '--ids-file', str(ids_file), '--output-dir', str(cli_out),
                        '--allow-unverified-snapshot']) == 0
    with pytest.raises(ValueError, match="BibTeX SHA256 mismatch"):
        run_pairing(["--catalog-dir", str(catalog), "--bibtex-path", str(kwargs["bibtex_path"]),
                     "--ids-file", str(ids_file), "--output-dir", str(tmp_path / "unverified"),
                     "--expected-bibtex-sha256", ""])
    assert not (tmp_path / "unverified").exists()
    manifest = json.loads((cli_out / 'manifest.json').read_text())
    assert manifest['rule'] == 'auto_rule_v8'
    assert manifest['features'] == FEATURE_NAMES
    assert 'title_compact_similarity' in manifest['features']
    assert pq.read_table(out/'pairs.parquet').num_rows == 4
    with (out/'pairing_report.csv').open() as f:
        report = list(csv.DictReader(f))
    assert report[0]['eligible'] == 'True' and report[1]['reason'] == 'no_candidates'
    assert [int(row["rule_matched_entries"]) for row in report] == [1, 0]
    with pytest.raises(FileExistsError):
        prepare_pairs(**kwargs,output_dir=out)
    with pytest.raises(ValueError,match='absent'):
        prepare_pairs(**{**kwargs,'publication_ids':['2507.99999']},output_dir=tmp_path/'bad')
    # A duplicate BibTeX key is isolated; the other publication still emits its pairs.
    duplicate = pa.concat_tables([bib, bib.slice(len(bib) - 1)])
    pq.write_table(duplicate, kwargs['bibtex_path'])
    partial = prepare_pairs(**kwargs, output_dir=tmp_path/'duplicate')
    with (partial/'pairing_report.csv').open() as stream:
        good, bad = csv.DictReader(stream)
    assert good['eligible'] == 'True' and good['pair_count'] == '4'
    assert bad['eligible'] == 'False' and bad['reason'].startswith('error:')
    assert bad['pair_count'] == bad['rule_matched_entries'] == '0'
    assert pq.read_table(partial/'pairs.parquet').num_rows == 4
    # The CLI must fail even though diagnostic output and good pairs remain.
    ids_file.write_text(P + '\n' + empty_paper + '\n')
    error_out = tmp_path / 'cli-error'
    assert run_pairing(['--catalog-dir', str(catalog), '--bibtex-path', str(kwargs['bibtex_path']),
                        '--ids-file', str(ids_file), '--output-dir', str(error_out),
                        '--allow-unverified-snapshot']) == 1
    captured = capsys.readouterr().out
    assert 'ERROR: 1 paper(s) failed during pairing' in captured
    assert f'{empty_paper}: error:' in captured
    assert (error_out / 'manifest.json').is_file()
    assert pq.read_table(error_out / 'pairs.parquet').num_rows == 4
    with (error_out / 'pairing_report.csv').open(encoding='utf-8') as stream:
        assert sum(r['reason'].startswith('error:') for r in csv.DictReader(stream)) == 1
    pq.write_table(bib, kwargs['bibtex_path'])
    # Snapshot drift is also diagnosed per paper.
    pq.write_table(make_table('queries',[{'arxiv_id':P,'citation_key':'other'}]),catalog/'queries.parquet')
    drift = prepare_pairs(**kwargs,output_dir=tmp_path/'bad2')
    with (drift/'pairing_report.csv').open() as stream:
        assert all('snapshot' in row['reason'] for row in csv.DictReader(stream))


@pytest.mark.parametrize("error", [KeyError, TypeError])
def test_prepare_pairs_isolates_metadata_errors(tmp_path, monkeypatch, error):
    from m3.src import features

    bib, refs = tables()
    other = "2507.00002"
    bib = make_table("bibtex", bib.to_pylist() + [
        dict(arxiv_id=other, citation_key="q3", title="Another paper")])
    refs = make_table("references", refs.to_pylist() + [
        dict(arxiv_id=other, ref_arxiv_id=R1, ref_title="Another paper")])
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    bib_path = tmp_path / "bibtex.parquet"
    pq.write_table(bib, bib_path)
    for name, table in {
        "papers": make_table("papers", [dict(arxiv_id=a) for a in (P, other)]),
        "references": refs,
        "queries": make_table("queries", [
            dict(arxiv_id=r["arxiv_id"], citation_key=r["citation_key"]) for r in bib.to_pylist()]),
        "crawl_status": make_table("crawl_status", [
            dict(arxiv_id=P, status="ok", candidate_count=2),
            dict(arxiv_id=other, status="ok", candidate_count=1)]),
    }.items():
        pq.write_table(table, catalog / f"{name}.parquet")

    original = features._prepare_paper

    def fail_first(a, *args, **kwargs):
        if a == P:
            raise error("malformed metadata")
        return original(a, *args, **kwargs)

    monkeypatch.setattr(features, "_prepare_paper", fail_first)
    out = prepare_pairs(catalog_dir=catalog, bibtex_path=bib_path,
                        publication_ids=[P, other], output_dir=tmp_path / "out")
    with (out / "pairing_report.csv").open(encoding="utf-8", newline="") as stream:
        bad, good = list(csv.DictReader(stream))
    assert bad["arxiv_id"] == P and bad["eligible"] == "False"
    assert bad["reason"].startswith("error:") and "malformed metadata" in bad["reason"]
    assert bad["pair_count"] == bad["rule_matched_entries"] == "0"
    assert good["arxiv_id"] == other and good["eligible"] == "True"
    assert good["pair_count"] == "1"
    pairs = pq.read_table(out / "pairs.parquet")
    assert pairs.schema.equals(PAIR_SCHEMA)
    assert pairs["arxiv_id"].to_pylist() == [other]


def test_read_ids(tmp_path):
    p=tmp_path/'ids.txt'; p.write_text(P+'\n'+R1+'\n')
    assert read_ids(p)==[P,R1]
    p.write_text(P+'\n'+P+'v2\n')
    with pytest.raises(ValueError,match='duplicate'):
        read_ids(p)


def test_within_entry_relative_titles():
    from m3.src.model import fit_ranker

    bib = make_table('bibtex', [dict(arxiv_id=P, citation_key='k', title='ab')])
    refs = make_table('references', [dict(arxiv_id=P, ref_arxiv_id=f'2301.0000{i}', ref_title=t)
                                    for i, t in enumerate(['ab', 'ac', 'ad'], 1)])
    batch = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs)
    validate_pairs(batch.queries, refs, batch.pairs)
    cols = batch.pairs.to_pydict()
    assert cols['candidate_count'] == [3]*3
    assert cols['title_similarity_rank'] == [1, 2, 2]
    assert cols['title_similarity_gap_best'] == cols['title_compact_gap_best'] == [0, .5, .5]
    assert cols['title_similarity_margin'] == [.5, 0., 0.]
    assert cols['title_similarity_z'] == pytest.approx([2**.5, -2**-.5, -2**-.5])
    one = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs.slice(0, 1)).pairs.to_pylist()[0]
    assert one['title_similarity_z'] is one['title_similarity_margin'] is None
    labels = make_table('labels', [dict(arxiv_id=P, citation_key='k', groundtruth_arxiv_id=R1,
                                        member_id='m', label_source='manual')])
    model = fit_ranker(pairs=batch.pairs, labels=labels, splits=make_table('splits', [dict(arxiv_id=P, partition='train')]), seed=1)
    assert set(cols).intersection({'candidate_count'} | {k for k in cols if k.startswith('title_')}) <= set(model.features_used_)
    assert not any(k.startswith('auto_') for k in model.features_used_)


@pytest.mark.parametrize("value, expected", [
    ("2020-05-03", 2020), ("2020", 2020), ("2020-05", 2020),
    ("2020-05-03T10:00:00", 2020), ("2020-05-03 10:00:00", 2020),
    ("May 2020", None), ("2020-05-03Tbad", None), ("", None), (None, None),
])
def test_extract_year_precision(value, expected):
    assert extract_year(value) == expected


@pytest.mark.parametrize("field, context, expected", [
    ("url", "https://arxiv.org/html/", True),
    ("url", "https://ar5iv.labs.arxiv.org/html/", True),
    ("url", "https://ar5iv.org/abs/", True),
    ("url", "https://ar5iv.org/html/", True),
    ("journal", "CoRR abs/", True),
    ("url", "https://notarxiv.org/html/", False),
    ("url", "https://ar5iv.labs.arxiv.org.example/html/", False),
    ("url", "https://fake-ar5iv.org/abs/", False),
    ("url", "https://ar5iv.org.example/html/", False),
    ("journal", "Other abs/", False), ("url", "CoRR abs/", False),
    ("url", "https://openreview.net/forum?id=", False),
])
def test_explicit_id_contexts(field, context, expected):
    assert extract_entry_arxiv_ids({field: context + R1}) == ({R1} if expected else set())
