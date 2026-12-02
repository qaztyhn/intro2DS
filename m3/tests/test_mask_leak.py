"""Tái hiện rò rỉ nhãn qua cột auto_* khi che 100% URL/DOI/arXiv ID."""
from __future__ import annotations

import random

import pyarrow as pa

from m3.src.contracts import make_table
from m3.src.evaluate import evaluate_mrr_at_5
from m3.src.features import MaskConfig, build_pair_batch
from m3.src.model import fit_ranker, predict_top5


def _synthetic_masked_dataset(seed: int = 2026):
    rng = random.Random(seed)
    pair_batches = []
    query_batches = []
    label_rows = []
    split_rows = []
    for p_idx in range(24):
        arxiv_id = f"2507.{p_idx + 1:05d}"
        if p_idx < 12:
            partition = "train"
        elif p_idx < 18:
            partition = "valid"
        else:
            partition = "test"
        split_rows.append({"arxiv_id": arxiv_id, "partition": partition})

        refs = []
        bibs = []
        for i in range(15):
            ref_id = f"2401.{p_idx * 100 + i + 1:05d}"
            refs.append({
                "arxiv_id": arxiv_id,
                "ref_arxiv_id": ref_id,
                "ref_title": f"Reference Paper Alpha {p_idx} {i}",
                "ref_authors": ["Smith, John"],
                "ref_submission_date": "2024-01-15",
            })
            # Tiêu đề entry sinh ngẫu nhiên và KHÔNG liên quan tiêu đề reference
            rand_words = " ".join(rng.choices(["quantum", "nebula", "lattice", "photon", "tensor", "matrix", "graph"], k=4))
            ckey = f"k{i:02d}"
            bibs.append({
                "arxiv_id": arxiv_id,
                "citation_key": ckey,
                "title": rand_words,
                "authors": ["Smith, John"],
                "year": 2024,
                "url": f"https://arxiv.org/abs/{ref_id}",
                "doi": None,
                "journal": None,
                "booktitle": None,
                "raw_bibtex": "@article{k,}",
            })
            label_rows.append({
                "arxiv_id": arxiv_id,
                "citation_key": ckey,
                "groundtruth_arxiv_id": ref_id,
                "label_source": "auto",
                "member_id": "m1",
            })

        batch = build_pair_batch(
            arxiv_id=arxiv_id,
            bibtex=make_table("bibtex", bibs),
            references=make_table("references", refs),
            mask=MaskConfig(fraction=1.0),
        )
        pair_batches.append(batch.pairs)
        query_batches.append(batch.queries)

    pairs = pa.concat_tables(pair_batches)
    queries = pa.concat_tables(query_batches)
    labels = make_table("labels", label_rows)
    splits = make_table("splits", split_rows)
    return pairs, queries, labels, splits


def test_mask_100_does_not_leak_via_auto_columns():
    pairs, queries, labels, splits = _synthetic_masked_dataset()
    arxiv_match = pairs.column("arxiv_id_match")
    assert arxiv_match.null_count == pairs.num_rows

    model = fit_ranker(pairs=pairs, labels=labels, splits=splits, seed=2026)
    preds = predict_top5(model=model, pairs=pairs, queries=queries, labels=labels, splits=splits)
    res = evaluate_mrr_at_5(predictions=preds, labels=labels, splits=splits)
    assert res.evaluated_entries == 6 * 15
    print(f"MRR@5 = {res.mrr_at_5:.6f}")
    assert res.mrr_at_5 < 0.4, f"MRR@5 quá cao ({res.mrr_at_5:.3f}), nghi ngờ rò rỉ tín hiệu ID chưa che"


def test_full_mask_is_invariant_to_url_and_doi_changes():
    paper, ref = "2507.00001", "2401.00001"
    entry = dict(arxiv_id=paper, citation_key="q", title="Same title", authors=["Smith, John"])
    refs = make_table("references", [dict(arxiv_id=paper, ref_arxiv_id=ref, ref_title="Same title",
                                          ref_authors=["Smith, John"])])
    def batch(url, doi):
        return build_pair_batch(arxiv_id=paper, references=refs, mask=MaskConfig(fraction=1.0),
                                bibtex=make_table("bibtex", [dict(entry, url=url, doi=doi)])).pairs
    a = batch("https://arxiv.org/abs/" + ref, "10.48550/arXiv." + ref)
    b = batch("https://arxiv.org/abs/2401.99999", "10.48550/arXiv.2401.99999")
    from m3.src.features import FEATURE_NAMES
    assert a.select(FEATURE_NAMES).equals(b.select(FEATURE_NAMES))
    assert a["auto_id_match"].to_pylist() == [True]
    assert b["auto_id_match"].to_pylist() == [False]
