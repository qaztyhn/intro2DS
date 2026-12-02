import csv

import pyarrow as pa
import pytest

from m3.src.contracts import make_table as _make_table, toy_design


def make_table(name, rows):
    if name != "pairs":
        return _make_table(name, rows)
    from m3.src.features import PAIR_SCHEMA
    enriched = []
    for row in rows:
        record = dict(row)
        if record.get("arxiv_id_match") is True and record.get("title_similarity") is None:
            record["title_similarity"] = 1.0
        record.update(title_missing=False, author_missing=False, year_missing=False,
                      auto_id_match=record.get("arxiv_id_match") is True,
                      auto_id_conflict=False, auto_multiple_ids=False,
                      auto_id_metadata_conflict=False, auto_id_full_author_conflict=False,
                      auto_title_exact_match=record.get("title_similarity") == 1.0,
                      auto_ref_year_from_id=False, auto_entry_year_missing=False)
        enriched.append(record)
    return pa.Table.from_pylist(enriched, schema=PAIR_SCHEMA)


def expand_auto(rows):
    return [{**r, "citation_key": f"k{i}"} for r in rows if r["label_source"] == "auto" for i in range(10)]
from m3.src.labels import (
    AUTO_RULE_VERSION,
    title_fingerprint,
    write_labeling_packet,
    load_manual_labels,
    check_manual_quota,
    choose_auto_publications,
    label_automatically,
    evaluate_auto_rule_on_manual,
    coverage_by_paper,
)
from m3.src.splits import split_publications

P, R, S = "2507.00001", "2301.00001", "2301.00002"


def context():
    return dict(
        queries=make_table("queries", [dict(arxiv_id=P, citation_key="k")]),
        pairs=make_table(
            "pairs",
            [dict(arxiv_id=P, citation_key="k", ref_arxiv_id=R, arxiv_id_match=True)],
        ),
        crawl_status=make_table(
            "crawl_status", [dict(arxiv_id=P, status="ok", candidate_count=1)]
        ),
    )


def test_packet_and_blank_labels(tmp_path):
    packet = write_labeling_packet(
        bibtex=make_table("bibtex", [dict(arxiv_id=P, citation_key="k")]),
        references=make_table("references", [dict(arxiv_id=P, ref_arxiv_id=R)]),
        publication_ids=[P],
        output_dir=tmp_path / "packet",
    )
    rows = list(csv.DictReader(packet.entries_path.open()))
    assert rows[0]["groundtruth_arxiv_id"] == rows[0]["member_id"] == ""
    assert {"arxiv_id", "ref_arxiv_id", "ref_title", "ref_submission_date"} <= set(
        next(csv.DictReader(packet.candidates_path.open()))
    )
    assert len(load_manual_labels([packet.entries_path], **context(),
                                  bibtex=make_table("bibtex", [dict(arxiv_id=P, citation_key="k")]))) == 0


def test_manual_import(tmp_path):
    path = tmp_path / "manual.csv"
    bibtex = make_table("bibtex", [dict(arxiv_id=P, citation_key="k")])
    fingerprint = title_fingerprint(None)
    header = "arxiv_id,citation_key,groundtruth_arxiv_id,member_id,title_fingerprint\n"
    row = f"{P},k,arXiv:{R}v2,m1,{fingerprint}\n"
    path.write_text(header + row + row)
    assert len(load_manual_labels([path], bibtex=bibtex, **context())) == 1
    path.write_text(header + row + f"{P},k,{R},m2,{fingerprint}\n")
    with pytest.raises(ValueError, match="conflicting"):
        load_manual_labels([path], bibtex=bibtex, **context())
    path.write_text(header + f"{P},k,{S},m1,{fingerprint}\n")
    with pytest.raises(ValueError, match=P):
        load_manual_labels([path], bibtex=bibtex, **context())
    path.write_text(header + row)
    data = context()
    data["crawl_status"] = make_table(
        "crawl_status", [dict(arxiv_id=P, status="missing", candidate_count=0)]
    )
    with pytest.raises(ValueError, match="crawl"):
        load_manual_labels([path], bibtex=bibtex, **data)


def test_quota():
    owners = make_table(
        "assignments", [dict(arxiv_id=f"2507.{i:05}", member_id="m") for i in range(5)]
    )
    manual = make_table("manual_publications", owners.to_pylist())
    labels = make_table(
        "labels",
        [
            dict(
                **r, citation_key=f"k{j}", groundtruth_arxiv_id=R, label_source="manual"
            )
            for r in owners.to_pylist()
            for j in range(20)
        ],
    )
    assert check_manual_quota(labels, manual, owners)["m"]["total_pairs"] == 100
    with pytest.raises(ValueError, match="2507.00000"):
        check_manual_quota(labels.slice(1), manual, owners)
    with pytest.raises(ValueError, match="trùng"):
        check_manual_quota(
            pa.concat_tables([labels, labels.slice(0, 1)]), manual, owners
        )


def test_selection_registry_and_order():
    ids = [f"2507.{i:05}" for i in range(5000)]
    manual = make_table(
        "manual_publications", [dict(arxiv_id=a, member_id="m") for a in ids[:5]]
    )
    args = dict(
        manual_labels=make_table("labels", []),
        manual_publications=manual,
        queries=make_table(
            "queries", [dict(arxiv_id=a, citation_key="k") for a in ids]
        ),
        pairs=make_table(
            "pairs", [dict(arxiv_id=a, citation_key="k", ref_arxiv_id=R) for a in ids]
        ),
        crawl_status=make_table(
            "crawl_status",
            [dict(arxiv_id=a, status="ok", candidate_count=1) for a in ids],
        ),
        fraction=0.1,
        seed=2026,
    )
    selected = choose_auto_publications(assigned_publication_ids=ids, **args)
    assert len(selected) == 500 and not set(selected) & set(ids[:5])
    assert selected == choose_auto_publications(
        assigned_publication_ids=ids[::-1], **args
    )
    args["pairs"] = args["pairs"].slice(0, 20)
    with pytest.raises(ValueError, match="missing"):
        choose_auto_publications(assigned_publication_ids=ids, **args)


def auto_args():
    return dict(
        **context(),
        publication_ids=[P],
        assignments=make_table("assignments", [dict(arxiv_id=P, member_id="m")]),
        manual_publications=make_table("manual_publications", []),
    )


@pytest.mark.parametrize("matches,expected", [(0, 0), (1, 1), (2, 0)])
def test_rule_id_ambiguity(matches, expected):
    args = auto_args()
    args["pairs"] = make_table(
        "pairs",
            [
                dict(arxiv_id=P, citation_key="k", ref_arxiv_id=r,
                     arxiv_id_match=True, title_similarity=1.0)
            for r in [R, S][:matches]
        ],
    )
    args["crawl_status"] = make_table("crawl_status", [dict(arxiv_id=P, status="ok", candidate_count=matches)])
    assert len(label_automatically(**args)) == expected


def test_rule_fallback_and_manual_guard():
    args = auto_args()
    args["pairs"] = make_table(
        "pairs",
        [
            dict(
                arxiv_id=P,
                citation_key="k",
                ref_arxiv_id=R,
                title_similarity=0.95,
                first_author_match=True,
                year_diff=None,
            )
        ],
    )
    assert len(label_automatically(**args)) == 0  # near title + missing year is insufficient
    args["manual_publications"] = make_table(
        "manual_publications", [dict(arxiv_id=P, member_id="m")]
    )
    with pytest.raises(ValueError, match="gán tay"):
        label_automatically(**args)


def test_auto_rule_v8_title_author_year_and_id_guard():
    from m3.src.features import build_pair_batch, normalize_auto_title

    assert normalize_auto_title(r'KIC: \ensuremath\delta Sct') == normalize_auto_title('KIC: \u03b4 Sct')

    def predict(entry, references):
        bib = make_table('bibtex', [dict(arxiv_id=P, citation_key='k',
            entry_type='article', title=entry['title'], authors=entry['authors'],
            year=entry['year'], url=entry.get('url'))])
        refs = make_table('references', [dict(arxiv_id=P, ref_arxiv_id=rid,
            ref_title=title, ref_authors=authors,
            ref_submission_date=f'{year}-01-01' if year is not None else None)
            for rid, title, authors, year in references])
        batch = build_pair_batch(arxiv_id=P, bibtex=bib, references=refs)
        args = auto_args()
        args['queries'], args['pairs'] = batch.queries, batch.pairs
        args['crawl_status'] = make_table('crawl_status', [dict(arxiv_id=P, status='ok', candidate_count=len(refs))])
        return [r['groundtruth_arxiv_id'] for r in label_automatically(**args).to_pylist()]

    title = 'A distinct paper title'
    ref = (R, title, ['John Chuang', 'Jane Doe'], 2023)
    assert predict(dict(title=title, authors=['John Chuang'], year=2024), [ref]) == [R]
    assert predict(dict(title=title, authors=['John Chuang'], year=2023), [ref]) == [R]
    assert predict(dict(title=title, authors=['John Chuang'], year=2024), [(R, title, ['John Chuang'], None)]) == [R]
    assert predict(dict(title=title, authors=['John Chuang'], year=2020), [ref]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=2025), [ref]) == [R]
    assert predict(dict(title=title, authors=['John Chuang'], year=2026), [ref]) == []
    assert predict(dict(title=title, authors=['David Chuang'], year=2024), [ref]) == []
    assert predict(dict(title=title, authors=['Chuang et al.'], year=2024), [ref]) == [R]
    assert predict(dict(title=title, authors=['Jane Doe', 'John Chuang'], year=2024), [ref]) == [R]
    assert predict(dict(title=title, authors=['BAAI RoboBrain Team'], year=2023), [ref]) == [R]
    assert predict(dict(title=title, authors=['BAAI RoboBrain Team'], year=2025), [ref]) == [R]
    assert predict(dict(title=title, authors=['BAAI RoboBrain Team'], year=2026), [ref]) == []
    ref_2019, ref_2025 = '1908.00001', '2503.00001'
    assert predict(dict(title=title, authors=['Morris', 'M. R. (2020)'], year=2020),
                   [(ref_2019, title, ['M. R. Morris'], 2019)]) == [ref_2019]
    assert predict(dict(title=title, authors=['Hagendorff', 'T. (2020)'], year=2020),
                   [(ref_2019, title, ['Thilo Hagendorff'], 2019)]) == [ref_2019]
    assert predict(dict(title=title, authors=['M. Abdul Karim'], year=2025),
                   [(ref_2025, title, ['Desi Collaboration M. Abdul-Karim'], 2025)]) == [ref_2025]
    assert predict(dict(title=title, authors=['M. Abdul Karim'], year=2025),
                   [(ref_2025, title, ['Desi Collaboration T. Abdul-Karim'], 2025)]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=2024),
                   [(R, title, ['John Chuang', 'Jane Doe'], None)]) == [R]
    assert predict(dict(title=title, authors=['John Chuang'], year=2026),
                   [(R, title, ['John Chuang', 'Jane Doe'], None)]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=None), [ref]) == []
    assert predict(dict(title=title, authors=['John Chuang', 'Jane Doe'], year=None), [ref]) == [R]
    assert predict(dict(title=title, authors=['BAAI RoboBrain Team'], year=None), [ref]) == []
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang', 'Jane Doe'], year=2024), [ref]) == [R]
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang'], year=2024), [ref]) == [R]
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang'], year=2023), [ref]) == [R]
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang'], year=2025), [ref]) == [R]
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang'], year=2026), [ref]) == []
    assert predict(dict(title='A distinct paper titles',
                        authors=['Chuang et al.'], year=2023), [ref]) == []
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang', 'Jane Doe'], year=None), [ref]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=2024),
                   [ref, (S, title, ['John Chuang'], 2023)]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=2024),
                   [(R, 'A distinct paper title extended', ['John Chuang'], 2024),
                    (S, title, ['David Chuang'], 2024)]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=2024,
                        url='https://arxiv.org/abs/2506.22790'), [ref]) == [R]
    assert predict(dict(title='A distinct paper titles', authors=['John Chuang'], year=2024,
                        url='https://arxiv.org/abs/2506.22790'), [ref]) == []
    assert predict(dict(title='A distinct paper titles', authors=['John Chuang'], year=2024,
                        url=f'https://arxiv.org/abs/{R}'), [ref]) == [R]
    assert predict(dict(title='A distinct paper titles', authors=['John Chuang'], year=2024,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, 'An unrelated paper', ['John Chuang'], 2024),
                    (S, title, ['John Chuang', 'Jane Doe'], 2023)]) == []
    assert predict(dict(title=title, authors=['John Chuang'], year=2024,
                        url=f'https://arxiv.org/abs/{R} and https://arxiv.org/abs/{S}'),
                   [ref]) == []
    assert predict(dict(title='A distinct paper titles',
                        authors=['John Chuang'], year=2026,
                        url=f'https://arxiv.org/abs/{R}'), [ref]) == [R]
    assert predict(dict(title='A different spelling of the same title',
                        authors=['John Chuang'], year=2026,
                        url=f'https://arxiv.org/abs/{R}'), [ref]) == []
    assert predict(dict(title=title, authors=['Wei Sun'], year=2025,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, 'ICME 2025 Generalizable HDR and SDR Video Quality Measurement Grand Challenge',
                     ['Wei Sun'], 2025),
                    (S, title, ['Wei Sun'], 2025)]) == [S]
    assert predict(dict(title='Deepseek-r1: Incentivizing reasoning capability in llms via reinforcement learning',
                        authors=['Daya Guo', 'Dejian Yang'], year=2025,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, 'DeepSeek-R1 incentivizes reasoning in LLMs through reinforcement learning',
                     ['DeepSeek-AI', 'Daya Guo', 'De-Jian Yang'], 2025)]) == [R]
    assert predict(dict(title=title, authors=['Alice Alpha'], year=2024,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, title, ['Bob Beta'], 2023)]) == []
    assert predict(dict(title=title, authors=['Alice Alpha'], year=2024,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, title, ['Bob Beta'], 2023),
                    (S, title, ['Alice Alpha'], 2023)]) == [S]
    assert predict(dict(title=title, authors=['Alice Alpha'], year=2024,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, title, ['A. Alpha'], 2023)]) == [R]
    for full, initialled in [('Rajeev Acharya', 'R. Acharya'),
                             ('Deborah Ferguson', 'D. Ferguson'),
                             ('David Reitze', 'D. Reitze')]:
        assert predict(dict(title=title, authors=[full], year=2024,
                            url=f'https://arxiv.org/abs/{R}'),
                       [(R, title, [initialled, 'Evelyn Allsup'], 2023)]) == [R]
    assert predict(dict(title=title, authors=['John Smith', 'J. Doe'], year=2024,
                        url=f'https://arxiv.org/abs/{R}'),
                   [(R, title, ['Jane Brown', 'J. Doe'], 2023)]) == []
    assert predict(dict(title=title, authors=['J. Smith', 'John Smith'], year=None),
                   [(R, title, ['John Smith', 'James Smith'], 2023)]) == [R]
    assert predict(dict(title='Quantum gravity in an unrelated field',
                        authors=['David Smith'], year=2026,
                        url=f'https://arxiv.org/abs/{R}'), [ref]) == []


def test_splits_and_audit():
    f = toy_design()
    labels = f["labels"].to_pylist()
    manual = make_table("labels", [r for r in labels if r["label_source"] == "manual"])
    auto = make_table("labels", expand_auto(labels))
    args = dict(
        manual_labels=manual,
        auto_labels=auto,
        owners=f["assignments"],
        manual_publications=f["manual_publications"],
        auto_publications=f["auto_publications"],
        seed=2026,
    )
    splits = split_publications(**args)
    counts = {
        p: splits["partition"].to_pylist().count(p) for p in ["test", "valid", "train"]
    }
    assert counts["test"] == counts["valid"] == 8
    args["manual_labels"] = make_table("labels", list(reversed(manual.to_pylist())))
    assert splits.equals(split_publications(**args))
    args["manual_labels"] = make_table("labels", [])
    with pytest.raises(ValueError, match="labeled papers"):
        split_publications(**args)
    report = evaluate_auto_rule_on_manual(
        auto_labels=manual.slice(0, 2), manual_labels=manual
    )
    assert report["accuracy"] == 1 and report["coverage"] == 2 / len(manual)
    queries = make_table(
        "queries", [{k: r[k] for k in ("arxiv_id", "citation_key")} for r in labels]
    )
    coverage = coverage_by_paper(
        queries=queries,
        labels=f["labels"],
        publication_ids=f["assignments"]["arxiv_id"].to_pylist(),
    )
    assert all(r["coverage"] == 1 for r in coverage)


def write_runner_inputs(tmp_path):
    import pyarrow.parquet as pq
    from m3.src.features import PAIR_SCHEMA

    data = toy_design(n_members=1, n_manual=5, n_auto=3)
    manual_rows = []
    for row in data["labels"].to_pylist():
        if row["label_source"] == "manual":
            manual_rows.extend({**row, "citation_key": f"k{i}",
                                "title_fingerprint": title_fingerprint("Matched paper")} for i in range(20))
    all_labels = manual_rows + expand_auto(data["labels"].to_pylist())
    inputs = tmp_path / "input"
    inputs.mkdir()
    tables = {
        n: data[n] for n in ("assignments", "manual_publications", "auto_publications")
    }
    tables["queries"] = make_table(
        "queries", [{k: r[k] for k in ("arxiv_id", "citation_key")} for r in all_labels]
    )
    tables["bibtex"] = make_table("bibtex", [dict(arxiv_id=r["arxiv_id"], citation_key=r["citation_key"],
                                                   title="Matched paper") for r in all_labels])
    tables["pairs"] = pa.Table.from_pylist(
        [
            dict(
                arxiv_id=r["arxiv_id"],
                citation_key=r["citation_key"],
                ref_arxiv_id=r["groundtruth_arxiv_id"],
                arxiv_id_match=True,
                title_similarity=1.0,
                title_missing=False, author_missing=False, year_missing=False,
                auto_id_match=True, auto_id_metadata_conflict=False,
                auto_id_full_author_conflict=False, auto_multiple_ids=False,
                auto_id_conflict=False, auto_title_exact_match=True,
                auto_ref_year_from_id=False,
            )
            for r in all_labels
        ], schema=PAIR_SCHEMA,
    )
    tables["crawl_status"] = make_table(
        "crawl_status",
        [
            dict(arxiv_id=r["arxiv_id"], status="ok", candidate_count=1)
            for r in data["assignments"].to_pylist()
        ],
    )
    for name, table in tables.items():
        pq.write_table(table, inputs / f"{name}.parquet")
    from m3.src.pairing import sha256
    from m3.tests.provenance_helpers import m2_pairing_fields
    import json
    (inputs / "manifest.json").write_text(json.dumps({"rule": AUTO_RULE_VERSION,
        "mask_fraction": 0.0, "snapshot_verified_against_tv2": True,
        **m2_pairing_fields(tmp_path / "m2-snapshot", bibtex_path=inputs / "bibtex.parquet"),
        "catalog_sha256": {name: sha256(inputs / name) for name in ("queries.parquet", "crawl_status.parquet")},
        "output_sha256": {
        "pairs.parquet": sha256(inputs / "pairs.parquet")}}))
    path = tmp_path / "gold.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=manual_rows[0])
        writer.writeheader()
        writer.writerows(manual_rows)
    return inputs, path


def test_runner_complete_and_pending(tmp_path):
    import json
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling

    inputs, path = write_runner_inputs(tmp_path)
    empty_output = tmp_path / "existing-empty"
    empty_output.mkdir()
    with pytest.raises(FileExistsError):
        run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[path], output_dir=empty_output)
    assert list(empty_output.iterdir()) == []
    result = run_labeling(
        input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[path], output_dir=tmp_path / "complete"
    )
    audit = list(csv.DictReader((tmp_path / "complete" / "auto_entry_audit.csv").open()))
    assert len(audit) == result["auto_entry_audit"]["entries"]
    assert all(row["status"] in {"matched", "abstained", "no_candidates"} for row in audit)
    assert result["complete"] is True and result["labels"] == 130
    assert result["bibtex_snapshot_verified"] is True
    assert result["manual_fingerprints_verified"] is True
    assert len(pq.read_table(tmp_path / "complete/splits.parquet")) == 8
    assert (
        json.loads((tmp_path / "complete/auto_rule_report.json").read_text())[
            "accuracy"
        ]
        == 1
    )
    with pytest.raises(FileExistsError):
        run_labeling(
            input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[path], output_dir=tmp_path / "complete"
        )
    result = run_labeling(
        input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[], output_dir=tmp_path / "pending"
    )
    assert result["complete"] is False
    assert result["bibtex_snapshot_verified"] is True
    assert result["manual_fingerprints_verified"] is True
    assert not (tmp_path / "pending/splits.parquet").exists()


def test_split_zero_label_registry_and_overlap():
    f = toy_design(n_members=1)
    rows = f["labels"].to_pylist()
    args = dict(
        manual_labels=make_table(
            "labels", [r for r in rows if r["label_source"] == "manual"]
        ),
        auto_labels=make_table(
            "labels", expand_auto(rows)
        ),
        owners=f["assignments"],
        manual_publications=f["manual_publications"],
        auto_publications=f["auto_publications"],
    )
    missing = args["auto_labels"].to_pylist()[-1]["arxiv_id"]
    args["auto_labels"] = make_table("labels", [r for r in args["auto_labels"].to_pylist() if r["arxiv_id"] != missing])
    splits = split_publications(**args)
    assert (
        next(r["partition"] for r in splits.to_pylist() if r["arxiv_id"] == missing)
        == "train"
    )
    args["auto_publications"] = make_table(
        "auto_publications",
        f["auto_publications"].to_pylist() + f["manual_publications"].to_pylist()[:1],
    )
    with pytest.raises(ValueError, match="gán tay"):
        split_publications(**args)


def test_normalization_collision_and_wrong_owner():
    from m3.src.labels import canonical_table

    with pytest.raises(ValueError, match="trùng"):
        canonical_table(
            "queries",
            make_table(
                "queries",
                [
                    dict(arxiv_id=P, citation_key="k"),
                    dict(arxiv_id=P + "v2", citation_key="k"),
                ],
            ),
        )
    args = auto_args()
    args["assignments"] = make_table("assignments", [])
    with pytest.raises(ValueError):
        label_automatically(**args)


def test_fixed_rule_accuracy_denominator():
    manual = make_table(
        "labels",
        [
            dict(
                arxiv_id=P,
                citation_key=k,
                groundtruth_arxiv_id=R,
                label_source="manual",
                member_id="m",
            )
            for k in ["a", "b", "c"]
        ],
    )
    auto = make_table(
        "labels",
        [
            dict(
                arxiv_id=P,
                citation_key=k,
                groundtruth_arxiv_id=r,
                label_source="auto",
                member_id="m",
            )
            for k, r in [("a", R), ("b", S), ("unreviewed", R)]
        ],
    )
    report = evaluate_auto_rule_on_manual(auto_labels=auto, manual_labels=manual)
    assert report["accuracy"] == 0.5 and report["coverage"] == 2 / 3


def test_fingerprint_metadata_and_diff(tmp_path):
    import hashlib
    import json
    import pyarrow.parquet as pq
    from m3.src.labels import title_fingerprint
    from m3.src.tools.bibtex_key_diff import compare

    bib = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="Hello!")])
    old, new = tmp_path / "old.parquet", tmp_path / "new.parquet"
    pq.write_table(bib, old)
    changed = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="World")])
    pq.write_table(changed, new)
    assert compare(old, new)["changes"] == {P: {"changed": ["k"]}}
    path = tmp_path / "manual.csv"
    header = "arxiv_id,citation_key,groundtruth_arxiv_id,member_id,title_fingerprint,difficulty\n"
    row = f"{P},k,{R},m1,{title_fingerprint('hello')},"
    path.write_text(header + row + "hard\n")
    assert len(load_manual_labels([path], bibtex=bib, **context())) == 1
    with pytest.raises(ValueError, match="BibTeX.*required"):
        load_manual_labels([path], **context())
    with pytest.raises(ValueError, match=P):
        load_manual_labels([path], bibtex=changed, **context())
    path.write_text(header + row + "other\n")
    with pytest.raises(ValueError, match="difficulty"):
        load_manual_labels([path], bibtex=bib, **context())
    from m3.src.labeling import run_labeling
    inputs, gold = write_runner_inputs(tmp_path)
    output = tmp_path / "output"
    manifest = run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=output)
    assert manifest["output_sha256"]["label_meta.csv"] == hashlib.sha256((output / "label_meta.csv").read_bytes()).hexdigest()
    quota = json.loads((output / "quota_report.json").read_text())
    assert sum(q["by_difficulty"]["unspecified"] for q in quota.values()) == 100


def test_match_rate_selection_and_ties():
    papers = ["2507.00001", "2507.00002", "2507.00003", "2507.00004"]
    queries, pairs = [], []
    for paper, hits, total in zip(papers, [1, 2, 1, 0], [2, 2, 2, 1]):
        for i in range(total):
            queries.append(dict(arxiv_id=paper, citation_key=str(i)))
            pairs.append(dict(**queries[-1], ref_arxiv_id=R, arxiv_id_match=i < hits))
    options = dict(assigned_publication_ids=papers, manual_publications=make_table("manual_publications", []),
                   manual_labels=make_table("labels", []), queries=make_table("queries", queries),
                   pairs=make_table("pairs", pairs), fraction=.5, strategy="match_rate",
                   crawl_status=make_table("crawl_status", [dict(arxiv_id=a, status="ok", candidate_count=1) for a in papers]))
    for seed in (1, 99):
        assert choose_auto_publications(**options, seed=seed) == [papers[1], papers[0]]


def test_runner_selects_auto_registry(tmp_path):
    from m3.src.labeling import run_labeling

    inputs, gold = write_runner_inputs(tmp_path)
    (inputs / "auto_publications.parquet").unlink()
    result = run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "selected", auto_strategy="match_rate")
    assert result["complete"] and result["auto_strategy"] == "match_rate"
    assert len(result["auto_publications"]) == 2


def test_fingerprint_versions_and_missing_reviewed_fingerprint(tmp_path):
    from m3.src.fingerprint import title_fingerprint, legacy_title_fingerprint
    title = r"$\mathbb{R}^n$"
    bib = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title=title)])
    path = tmp_path / "manual.csv"
    header = "arxiv_id,citation_key,groundtruth_arxiv_id,member_id,title_fingerprint\n"
    for fingerprint in (title_fingerprint(title), legacy_title_fingerprint(title)):
        path.write_text(header + f"{P},k,{R},m1,{fingerprint}\n")
        assert len(load_manual_labels([path], bibtex=bib, **context())) == 1
    path.write_text(header + f"{P},k,{R},m1,\n")
    with pytest.raises(ValueError, match="required"):
        load_manual_labels([path], bibtex=bib, **context())


def test_rule_ids_are_independent_of_mask_and_manifest_rejects_mask(tmp_path):
    import json
    from m3.src.labels import _rule_matches
    from m3.src.labeling import run_labeling
    p = context()["pairs"]
    p = p.set_column(p.schema.get_field_index("arxiv_id_match"), "arxiv_id_match", pa.array([None], type=pa.bool_()))
    assert p["auto_id_match"].to_pylist() == [True]
    assert list(_rule_matches(p, {P}, .95)) == [(P, "k", R)]
    inputs, gold = write_runner_inputs(tmp_path)
    (inputs / "manifest.json").write_text(json.dumps({"mask_fraction": 0.5}))
    with pytest.raises(ValueError, match="mask_fraction"):
        run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_unreviewed_stale_fingerprint_ignored_but_reviewed_is_checked(tmp_path):
    bib = make_table("bibtex", [dict(arxiv_id=P, citation_key="k", title="Changed")])
    path = tmp_path / "manual.csv"
    header = "arxiv_id,citation_key,groundtruth_arxiv_id,member_id,title_fingerprint\n"
    path.write_text(header + f"{P},k,,,da39a3ee5e6b\n")
    assert len(load_manual_labels([path], bibtex=bib, **context())) == 0
    path.write_text(header + f"{P},k,{R},m1,da39a3ee5e6b\n")
    with pytest.raises(ValueError, match="mismatched"):
        load_manual_labels([path], bibtex=bib, **context())


def test_manifest_required_and_legacy_pairs_rejected_even_with_override(tmp_path):
    import json
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling
    from m3.src.labels import _rule_matches
    inputs, gold = write_runner_inputs(tmp_path)
    (inputs / "manifest.json").unlink()
    kw = dict(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold])
    with pytest.raises(FileNotFoundError, match="pairing manifest"):
        run_labeling(**kw, output_dir=tmp_path / "missing")
    report = run_labeling(**kw, output_dir=tmp_path / "unverified", allow_no_manifest=True)
    assert report["allow_no_manifest"] and report["pairing_manifest_override_used"]
    assert not report["pairing_manifest_verified"]
    assert report["bibtex_snapshot_verified"] is False
    assert report["manual_fingerprints_verified"] is True
    pairs = pq.read_table(inputs / "pairs.parquet").drop(["auto_id_match"])
    with pytest.raises(ValueError, match="auto_id_match"):
        list(_rule_matches(pairs, {P}, .95))
    pq.write_table(pairs, inputs / "pairs.parquet")
    with pytest.raises(ValueError, match="auto_id_match"):
        run_labeling(**kw, output_dir=tmp_path / "legacy", allow_no_manifest=True)
    assert not (tmp_path / "legacy").exists()


def test_labeling_rejects_pairs_missing_v5_diagnostic(tmp_path):
    import hashlib
    import json
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling

    inputs, gold = write_runner_inputs(tmp_path)
    pairs_path = inputs / "pairs.parquet"
    pairs = pq.read_table(pairs_path).drop(["auto_id_full_author_conflict"])
    pq.write_table(pairs, pairs_path)
    manifest_path = inputs / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["output_sha256"]["pairs.parquet"] = hashlib.sha256(pairs_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="auto_id_full_author_conflict"):
        run_labeling(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()


def test_match_rate_prefers_eval_quality_and_penalizes_tiny_samples():
    from m3.src.labels import select_auto_from_counts
    papers = ["a", "b", "c", "d", "e"]
    totals = dict(zip(papers, [3, 60, 40, 8, 20]))
    hits = dict(zip(papers, [3, 50, 30, 8, 1]))
    assert select_auto_from_counts(papers, totals, hits, 2, min_eval_papers=2) == ["b", "c"]
    hits["c"] = 9
    with pytest.raises(ValueError, match="missing 1"):
        select_auto_from_counts(papers, totals, hits, 2, min_eval_papers=2)
    assert select_auto_from_counts(papers, totals, hits, 2, min_eval_papers=2, min_auto_labels=8) == ["b", "d"]


def test_configurable_auto_evaluation_floor(tmp_path):
    from m3.src.labeling import run_labeling

    inputs, gold = write_runner_inputs(tmp_path)
    args = dict(input_dir=inputs, bibtex=inputs / "bibtex.parquet", manual_csvs=[gold], auto_strategy="match_rate")
    with pytest.raises(ValueError, match="need 2 papers"):
        run_labeling(**args, output_dir=tmp_path / "short", min_auto_eval_labels=11)
    for invalid in [0, True, 1.5]:
        with pytest.raises(ValueError, match=">= 1"):
            run_labeling(**args, output_dir=tmp_path / "invalid", min_auto_eval_labels=invalid)
    result = run_labeling(**args, output_dir=tmp_path / "ok", min_auto_eval_labels=2)
    assert result["complete"] and result["min_auto_eval_labels"] == 2


@pytest.mark.parametrize("case,error", [
    ("verified", None), ("failed_paper", None), ("tampered", "mismatched pairing_report.csv checksum"),
    ("wrong_hits", "rule count mismatch"), ("missing", "missing .* assigned publications"),
    ("old_rule", "expected rule=.*rerun pairing"),
])
def test_match_rate_pairing_report(tmp_path, case, error):
    import json
    from collections import Counter
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling
    from m3.src.labels import AUTO_RULE_VERSION
    from m3.src.pairing import sha256

    source, gold = write_runner_inputs(tmp_path)
    counts = Counter(pq.read_table(source / "queries.parquet")["arxiv_id"].to_pylist())
    auto = sorted(pq.read_table(source / "auto_publications.parquet")["arxiv_id"].to_pylist())
    rows = [dict(arxiv_id=a, bibtex_count=n, candidate_count=1, rule_matched_entries=n,
                 pair_count=n, eligible=True, crawl_status="ok") for a, n in counts.items()]
    if case == "failed_paper":
        for row in rows:
            row["reason"] = ""
            if row["arxiv_id"] == auto[0]:
                row.update(eligible=False, reason="error:duplicate key", bibtex_count=99,
                           rule_matched_entries=0, pair_count=0)
    if case == "missing":
        rows = [r for r in rows if r["arxiv_id"] != auto[0]]
    if case == "wrong_hits":
        for row in rows:
            if row["arxiv_id"] in auto:
                row["rule_matched_entries"] -= 1
    report = source / "pairing_report.csv"
    with report.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    manifest_path = source / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["rule"] = "old_rule" if case == "old_rule" else AUTO_RULE_VERSION
    manifest["output_sha256"][report.name] = sha256(report)
    manifest_path.write_text(json.dumps(manifest))
    if case in {"tampered", "old_rule"}:
        report.write_text("modified")
    args = dict(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "out",
                auto_strategy="match_rate", min_auto_eval_labels=9)
    if error:
        with pytest.raises(ValueError, match=error):
            run_labeling(**args)
        assert not args["output_dir"].exists()
    else:
        result = run_labeling(**args)
        assert result["complete"]
        assert result["match_rate_selection_from_verified_report"] == (case != "old_rule")
        if case == "failed_paper":
            assert auto[0] not in {r["arxiv_id"] for r in result["auto_publications"]}


def test_rule_match_decisions_on_pair_features():
    from m3.src.features import PAIR_SCHEMA
    from m3.src.labels import _rule_matches

    exact = dict(arxiv_id=P, citation_key="k", ref_arxiv_id=R, auto_title_exact_match=True,
                 auto_author_signal="first", auto_year_diff=2, title_similarity=1.)
    org = dict(exact, auto_author_signal="organization")

    def matches(*rows):
        pairs = pa.Table.from_pylist(list(rows), schema=PAIR_SCHEMA)
        return [ref for _, _, ref in _rule_matches(pairs, {P}, .95)]

    assert matches(org) == [R]
    assert matches(dict(org, auto_entry_year_missing=True, auto_year_diff=None)) == []
    assert matches(dict(exact, auto_year_diff=3)) == []
    weak = dict(exact, ref_arxiv_id=S, auto_id_match=True, auto_title_exact_match=False, title_similarity=.5)
    assert matches(weak, exact) == [R]
    assert matches(dict(exact, auto_id_match=True, auto_id_full_author_conflict=True)) == []
    assert matches(exact, dict(exact, ref_arxiv_id=S)) == []
    assert matches(dict(exact, auto_id_match=True, auto_multiple_ids=True)) == []


@pytest.mark.parametrize("verified", [True, False, None])
def test_pairing_snapshot_verification(tmp_path, verified):
    import json
    from m3.src.labeling import run_labeling

    source, gold = write_runner_inputs(tmp_path)
    path = source / "manifest.json"
    manifest = json.loads(path.read_text())
    if verified is None:
        manifest.pop("snapshot_verified_against_tv2", None)
    else:
        manifest["snapshot_verified_against_tv2"] = verified
    path.write_text(json.dumps(manifest))
    args = dict(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[gold], output_dir=tmp_path / "out")
    if verified is not True:
        with pytest.raises(ValueError, match="snapshot_verified_against_tv2"):
            run_labeling(**args, allow_no_manifest=True)
    report = run_labeling(**args, allow_unverified_snapshot=verified is not True)
    assert report["pairs_checksum_verified"] is True
    assert report["bibtex_snapshot_verified"] is True
    assert report["manual_fingerprints_verified"] is True
    assert report["snapshot_verified_against_tv2"] is verified
    assert report["snapshot_verification_override_used"] is (verified is not True)
    manifest["output_sha256"]["pairs.parquet"] = "bad"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="pairs.parquet checksum"):
        run_labeling(**{**args, "output_dir": tmp_path / "bad"}, allow_unverified_snapshot=True)


@pytest.mark.parametrize("strategy", [None, "random", "match_rate"])
@pytest.mark.parametrize("table", ["queries", "crawl_status"])
def test_labeling_verifies_local_catalog_snapshot(tmp_path, strategy, table):
    import shutil
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling

    original, gold = write_runner_inputs(tmp_path)
    source = tmp_path / "copied"
    shutil.copytree(original, source)
    args = dict(input_dir=source, bibtex=source / "bibtex.parquet", pairing_manifest=original / "manifest.json",
                manual_csvs=[gold], auto_strategy=strategy)
    assert run_labeling(**args, output_dir=tmp_path / "ok")["complete"]
    path = source / f"{table}.parquet"
    rows = pq.read_table(path).to_pylist()
    if table == "queries":
        rows.append(dict(rows[0], citation_key="new-entry"))
    else:
        rows[0]["candidate_count"] += 1
    pq.write_table(make_table(table, rows), path)
    with pytest.raises(ValueError, match=f"{table}.parquet checksum"):
        run_labeling(**args, output_dir=tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()


def test_labeling_verifies_review_bibtex_and_uses_one_shot_csv_paths(tmp_path):
    import json
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling
    from m3.src.pairing import sha256

    source, gold = write_runner_inputs(tmp_path)
    snapshot = source / "bibtex.parquet"
    bib = pq.read_table(snapshot)
    path = source / "manifest.json"
    manifest = json.loads(path.read_text())

    renamed = tmp_path / "copy.parquet"
    renamed.write_bytes(snapshot.read_bytes())
    copied = run_labeling(input_dir=source, manual_csvs=[gold], bibtex=renamed, output_dir=tmp_path / "copied")
    assert copied["bibtex_snapshot_verified"] is True and copied["manual_fingerprints_verified"] is True
    changed = bib.to_pylist()
    changed[0]["year"] = 2021
    pq.write_table(make_table("bibtex", changed), renamed)
    with pytest.raises(ValueError, match="BibTeX snapshot"):
        run_labeling(input_dir=source, manual_csvs=[gold], bibtex=renamed, output_dir=tmp_path / "changed")
    assert not (tmp_path / "changed").exists()
    report = run_labeling(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=iter([gold]), output_dir=tmp_path / "once")
    assert report["complete"]
    assert report["matching_snapshot"]["pairing_manifest_sha256"] == sha256(path)
    assert report["matching_snapshot"]["bibtex_sha256"] == manifest["bibtex_sha256"]


def test_empty_assignments_cannot_publish_complete_split(tmp_path):
    import pyarrow.parquet as pq
    from m3.src.labeling import run_labeling

    source, _ = write_runner_inputs(tmp_path)
    for name in ("assignments", "manual_publications", "auto_publications"):
        pq.write_table(make_table(name, []), source / f"{name}.parquet")
    with pytest.raises(ValueError, match="assignments"):
        run_labeling(input_dir=source, bibtex=source / "bibtex.parquet", manual_csvs=[], output_dir=tmp_path / "empty")
    assert not (tmp_path / "empty").exists()


def test_contract_quota_requires_distinct_owned_manual_labels():
    from m3.src.contracts import check_manual_quota as quota
    data = toy_design(n_members=1)
    row = data["labels"].to_pylist()[0]
    registry = make_table("manual_publications", [dict(arxiv_id=row["arxiv_id"], member_id=row["member_id"])])
    for rows in ([row, row], [dict(row, member_id="other")]):
        with pytest.raises(ValueError, match=r"\[labels\]"):
            quota(make_table("labels", rows), registry, data["assignments"], manual_papers=1,
                  min_pairs=len(rows), min_total=len(rows))


def test_split_contracts_verify_registry_before_counting():
    from m3.src.contracts import validate_splits, validate_split_design

    d = toy_design(n_members=1)
    manual, auto = d["manual_publications"], d["auto_publications"]
    labels = d["labels"].to_pylist()
    labels[0]["label_source"] = "auto"
    with pytest.raises(ValueError, match=labels[0]["arxiv_id"]):
        validate_splits(d["splits"], make_table("labels", labels), manual, auto, min_auto_labels=1)
    wrong = make_table("manual_publications", [dict(r, member_id="other") for r in manual.to_pylist()])
    with pytest.raises(ValueError, match=labels[0]["arxiv_id"]):
        validate_split_design(d["splits"], wrong, auto, d["assignments"])
