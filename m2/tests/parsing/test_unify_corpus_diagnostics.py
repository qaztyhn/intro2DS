"""Full-corpus M2 audit regressions: bibliography unification and diagnostics."""
from m2.src.parsing.bibliography import unify_bibliography
from m2.src.parsing.contracts import BibEntry
from m2.src.parsing.diagnostics import classify


def item(key, *, title, authors, year, journal=None, doi=None, url=None, eprint=None):
    return BibEntry(key, "article", {
        "title": title, "authors": authors, "year": year,
        "journal": journal, "doi": doi, "url": url, "eprint": eprint,
    })


def single(fields):
    assert len(fields.entries) == 1
    return fields.entries[0].fields


def test_same_version_initials_keep_full_names():
    doi = "10.1143/jpsj.52.394"
    r = unify_bibliography("2507.21660", {1: [
        item("68", title="Gauge Transformations in Soliton Theory",
             authors=["Miki Wadati", "Kiyoshi Sogo"], year=1983, doi=doi),
        item("151", title="Gauge Transformations in Soliton Theory",
             authors=["M. Wadati", "K Sogo"], year=1983, doi=doi),
    ]})
    assert single(r)["authors"] == ["Miki Wadati", "Kiyoshi Sogo"]
    assert r.key_mapping[1] == {"68": "68", "151": "68"}
    assert not any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)
    variants = single(r)["merge_variants"]["authors"]
    assert len(variants) == 2
    assert sum(row["selected"] for row in variants) == 1


def test_url_doi_resolvers_are_equivalent_and_https_preferred():
    doi = "10.18255/1818-1015-2015-6-795-817"
    r = unify_bibliography("2507.21660", {1: [
        item("81", title="Formal Diagonalisation of Lax-Darboux Schemes",
             authors=["A. V. Mikhailov"], year=2016, doi=doi,
             url="http://dx.doi.org/" + doi),
        item("133b", title="Formal Diagonalisation of Lax-Darboux Schemes",
             authors=["A. V. Mikhailov"], year=2016, doi=doi,
             url="https://doi.org/10.18255%2F1818-1015-2015-6-795-817"),
    ]})
    assert single(r)["url"].startswith("https://")
    assert not any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)


def test_verified_journal_abbreviation_is_equivalent():
    r = unify_bibliography("2507.21663", {1: [
        item("25a", title="Bulk-boundary and RPS Thermodynamics from Topology perspective",
             authors=["Jafar Sadeghi"], year=2024, journal="Chin. Phys. C"),
        item("43a", title="Bulk-boundary and RPS Thermodynamicsfrom Topology perspective",
             authors=["Jafar Sadeghi"], year=2024, journal="Chinese Physics C"),
    ]})
    assert len(r.entries) == 1
    assert r.entries[0].fields["journal"] == "Chinese Physics C"
    assert not any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)


def test_journal_alias_with_same_doi_prefers_expanded_name():
    r = unify_bibliography("x", {1: [
        item("a", title="Real Topic with Metadata", authors=["Jafar Sadeghi"],
             year=2024, journal="Chin. Phys. C", doi="10.1000/xyz"),
        item("b", title="Real Topic with Metadata", authors=["Jafar Sadeghi"],
             year=2024, journal="Chinese Physics C", doi="10.1000/xyz"),
    ]})
    assert single(r)["journal"] == "Chinese Physics C"
    assert not any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)


def test_same_arxiv_preprint_year_difference_remains_reviewable():
    r = unify_bibliography("2507.21695", {1: [
        item("rein2024gpqa", title="GPQA: A Graduate-Level Google-Proof Q&A Benchmark",
             authors=["David Rein", "Betty Li Hou", "Samuel R. Bowman"],
             year=2024, eprint="2311.12022"),
        item("rein2023gpqa", title="GPQA: A Graduate-level Google-proof Q&A Benchmark",
             authors=["D. Rein", "B. L. Hou"], year=2023,
             journal="arXiv preprint arXiv:2311.12022"),
    ]})
    f = single(r)
    assert f["year"] == 2024  # first encountered within the same version
    assert len(f["authors"]) == 3
    assert any("BIB_UNIFY_FIELD_CONFLICT" in w and "'year'" in w for w in r.warnings)
    assert {row["value"] for row in f["merge_variants"]["year"]} == {2023, 2024}
    assert next(row["value"] for row in f["merge_variants"]["year"] if row["selected"]) == 2024


def test_later_version_true_conflict_keeps_latest_with_warning():
    r = unify_bibliography("x", {1: [
        item("a", title="A Study", authors=["Jane Smith"], year=2020,
             journal="Nature", doi="10.1000/abc"),
    ], 2: [
        item("a", title="A Study", authors=["Jane Smith"], year=2020,
             journal="Science", doi="10.1000/abc"),
    ]})
    assert single(r)["journal"] == "Science"
    assert any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)


def test_isotope_presentation_preserves_source_not_warn():
    a = "Carvel experiment with $^{48}$CaWO$_4$ crystal scintillators"
    b = "Carvel experiment with 48CaWO$_4$ crystal scintillators"
    r = unify_bibliography("x", {1: [
        item("a", title=a, authors=["Yu.G. Zdesenko"], year=2005,
             doi="10.1000/test"),
    ], 2: [
        item("a", title=b, authors=["Yu.G. Zdesenko"], year=2005,
             doi="10.1000/test"),
    ]})
    assert len(r.entries) == 1
    assert not any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)


def test_isotope_without_doi_requires_same_author_and_year():
    one = item("a", title="Experimental $^{48}$Ca study", authors=["Yu.G. Zdesenko"],
               year=2005)
    two = item("a", title="Experimental 48Ca study", authors=["Yu.G. Zdesenko"],
               year=2005)
    r = unify_bibliography("x", {1: [one], 2: [two]})
    assert len(r.entries) == 1
    assert not any("BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)
    assert len(unify_bibliography("x", {1: [one], 2: [
        item("a", title="Experimental 48Ca study", authors=["Another Author"], year=2005),
    ]}).entries) == 2


def test_unverified_author_change_still_warns():
    r = unify_bibliography("x", {1: [
        item("a", title="Study", authors=["Anna Smith"], year=2024, doi="10.1000/x"),
        item("b", title="Study", authors=["John Smith"], year=2024, doi="10.1000/x"),
    ]})
    assert single(r)["authors"] == ["Anna Smith"]
    assert any("'authors'" in w and "BIB_UNIFY_FIELD_CONFLICT" in w for w in r.warnings)


def test_diagnostics_old_and_new_messages():
    samples = {
        "[2508.00075] stage=bib_unify v1: conflicting 'title' for key 'Dirac'; kept value of the latest version":
            ("BIB_UNIFY_FIELD_CONFLICT", "affects_output"),
        "[2508.00075] stage=bib_unify v1: BIB_UNIFY_FIELD_CONFLICT: conflicting 'title' for key 'Dirac'; kept first value within version":
            ("BIB_UNIFY_FIELD_CONFLICT", "affects_output"),
        "[2508.00076] stage=bib_unify: possible duplicate (not merged): 'a' ~ 'b'":
            ("BIB_UNIFY_POSSIBLE_DUPLICATE", "info"),
        "[2508.00076] stage=bib_unify: BIB_UNIFY_POSSIBLE_DUPLICATE: possible duplicate (not merged): 'a' ~ 'b'":
            ("BIB_UNIFY_POSSIBLE_DUPLICATE", "info"),
        "[2508.00076] stage=bib_unify: key 'a' already used by a different entry; canonical key 'a_2' assigned":
            ("BIB_UNIFY_KEY_COLLISION", "affects_output"),
        "[2508.00076] stage=bib_unify v1: entry without citation key; canonical key 'ref' generated (not citable)":
            ("BIB_UNIFY_MISSING_KEY", "affects_output"),
        "v1: subsection distinct structural occurrence in this version; created a separate element":
            ("DEDUP_STRUCTURAL_OCCURRENCE", "info"),
        "v1: DEDUP_STRUCTURAL_OCCURRENCE: subsection distinct structural occurrence in this version; created a separate element":
            ("DEDUP_STRUCTURAL_OCCURRENCE", "info"),
    }
    for message, expected in samples.items():
        assert classify(message) == expected


def test_warning_codes_dont_change_cluster_key_mapping():
    r = unify_bibliography("x", {1: [
        item("foo", title="Alpha Paper Title", authors=["Jane Smith"], year=2020),
    ], 2: [
        item("foo", title="Beta Different Work", authors=["Ann Jones"], year=2021),
    ]})
    assert r.key_mapping == {1: {"foo": "foo"}, 2: {"foo": "foo_2"}}
    assert any("BIB_UNIFY_KEY_COLLISION" in w for w in r.warnings)


def test_eprint_bridge_never_merges_conflicting_identifiers():
    """A<->C and C<->D must not transitively join A and D."""
    a = item("A", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, eprint="1512.03385")
    c = item("C", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020)
    d = item("D", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, eprint="9999.99999")
    result = unify_bibliography("x", {1: [a, c, d]})
    assert len(result.entries) == 3
    assert result.key_mapping[1]["A"] != result.key_mapping[1]["C"]
    assert result.key_mapping[1]["A"] != result.key_mapping[1]["D"]
    assert any("BIB_UNIFY_AMBIGUOUS_MATCH" in w for w in result.warnings)
    assert {entry.fields.get("eprint") for entry in result.entries} == {
        "1512.03385", "9999.99999", None,
    }


def test_distinct_dois_never_join_even_via_identifierless_bridge():
    a = item("A", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, doi="10.1000/first")
    c = item("C", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020)
    d = item("D", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, doi="10.1000/second")
    result = unify_bibliography("x", {1: [a, c, d]})
    assert len(result.entries) == 3
    assert result.key_mapping[1]["A"] != result.key_mapping[1]["D"]


def test_merged_cluster_identifier_invariant_in_both_orders():
    values = [
        item("A", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, doi="10.1000/first", eprint="1512.03385"),
        item("C", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020),
        item("D", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, doi="10.1000/second", eprint="9999.99999"),
    ]
    for entries in (values, list(reversed(values))):
        result = unify_bibliography("x", {1: entries})
        assert len(result.entries) == 3
        for merged in result.entries:
            keys = merged.fields["source_keys"][1]
            chosen = [item for item in entries if item.original_key in keys]
            assert len({e.fields.get("doi") for e in chosen if e.fields.get("doi")}) <= 1
            assert len({e.fields.get("eprint") for e in chosen if e.fields.get("eprint")}) <= 1


def test_merge_variants_preserve_selected_and_unselected_provenance_without_duplicates():
    same = item("a", title="A Study", authors=["Jane Smith"], year=2020,
                journal="Nature", doi="10.1000/abc")
    later = item("b", title="A Study", authors=["Jane Smith"], year=2020,
                 journal="Science", doi="10.1000/abc")
    repeat = item("c", title="A Study", authors=["Jane Smith"], year=2020,
                  journal="Science", doi="10.1000/abc")
    result = unify_bibliography("x", {1: [same], 2: [later, repeat]})
    variants = single(result)["merge_variants"]["journal"]
    assert len(variants) == 2
    assert {v["value"] for v in variants} == {"Nature", "Science"}
    assert sum(v["selected"] for v in variants) == 1
    assert next(v["value"] for v in variants if v["selected"]) == "Science"
    assert {(v["version"], v["citation_key"]) for v in variants} == {(1, "a"), (2, "b")}


def test_unanchored_reference_is_stably_ambiguous_in_all_input_orders():
    import itertools

    a = item("A", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, eprint="1512.03385")
    c = item("C", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020)
    d = item("D", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, eprint="9999.99999")
    for order in itertools.permutations([a, c, d]):
        result = unify_bibliography("x", {1: list(order)})
        assert len(result.entries) == 3
        assert result.key_mapping[1]["A"] != result.key_mapping[1]["D"]
        assert result.key_mapping[1]["C"] not in {
            result.key_mapping[1]["A"], result.key_mapping[1]["D"]
        }
        assert any("BIB_UNIFY_AMBIGUOUS_MATCH" in message
                   and "key 'C'" in message for message in result.warnings)


def test_ambiguous_unanchored_reference_stable_across_multiple_versions():
    c = item("C", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020)
    a = item("A", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, eprint="1512.03385")
    d = item("D", title="Same Study of Particle Decays", authors=["Jane Doe"],
             year=2020, eprint="9999.99999")
    r = unify_bibliography("x", {1: [c], 2: [d, a]})
    assert len(r.entries) == 3
    assert r.key_mapping[1]["C"] not in {
        r.key_mapping[2]["A"], r.key_mapping[2]["D"]
    }
    assert r.key_mapping[2]["A"] != r.key_mapping[2]["D"]
    assert any("stage=bib_unify v1: BIB_UNIFY_AMBIGUOUS_MATCH" in m
               for m in r.warnings)


def test_unanchored_ambiguous_entry_keeps_original_citation_key_and_metadata():
    from itertools import permutations
    items = [
        item("C", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020),
        item("A", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="1512.03385"),
        item("D", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="9999.99999"),
    ]
    for permutation in permutations(items):
        result = unify_bibliography("x", {1: list(permutation)})
        assert {entry.original_key for entry in result.entries} == {"A", "C", "D"}
        assert result.key_mapping[1] == {"A": "A", "C": "C", "D": "D"}
        assert sum("BIB_UNIFY_AMBIGUOUS_MATCH" in w for w in result.warnings) == 1


def test_ambiguous_identifierless_twin_reused_over_three_versions():
    a = item("A", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="1512.03385")
    d = item("D", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="9999.99999")
    c1 = item("C", title="Same Study of Particle Decays",
              authors=["Jane Doe"], year=2020)
    c2 = item("C", title="Same Study of Particle Decays",
              authors=["Jane Doe"], year=2020)
    c3 = item("C", title="Same Study of Particle Decays",
              authors=["Jane Doe"], year=2020)
    result = unify_bibliography("x", {1: [a, d, c1], 2: [c2], 3: [c3]})
    assert len(result.entries) == 3
    assert [result.key_mapping[v]["C"] for v in (1, 2, 3)] == ["C"] * 3
    assert sum("BIB_UNIFY_AMBIGUOUS_MATCH" in warning
               for warning in result.warnings) == 1
    assert not any("BIB_UNIFY_KEY_COLLISION" in w for w in result.warnings)


def test_ambiguous_identifierless_twin_key_renamed_across_versions():
    a = item("A", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="1512.03385")
    d = item("D", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="9999.99999")
    c = item("C", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020)
    renamed = item("C2", title="Same Study of Particle Decays",
                   authors=["Jane Doe"], year=2020)
    result = unify_bibliography("x", {1: [a, d, c], 2: [renamed]})
    assert len(result.entries) == 3
    assert result.key_mapping[1]["C"] == result.key_mapping[2]["C2"] == "C"
    assert sum("BIB_UNIFY_AMBIGUOUS_MATCH" in warning
               for warning in result.warnings) == 1


def test_dedup_invalid_root_warnings_are_not_mislabeled_as_bibliography():
    for message in (
        "v2: status 'ok' but root is None; treated as failed",
        "v3: status 'no_tex' but a root was given; treated as failed",
        "v2: root kind is 'part', exported as 'document'",
        "v2: DEDUP_INVALID_ROOT: wrong root",
    ):
        assert classify(message) == ("DEDUP_INVALID_ROOT", "affects_output")


def test_lineage_reuses_same_unanchored_key_with_raw_or_year_changes():
    a = item("A", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="1512.03385")
    d = item("D", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="9999.99999")
    base = item("C", title="Same Study of Particle Decays",
                authors=["Jane Doe"], year=None)
    changed = item("C", title="Same Study of Particle Decays",
                   authors=["Jane Doe"], year=2020)
    dropped = item("C", title="Same Study of Particle Decays",
                   authors=["Jane Doe"], year=None)
    base.fields["raw"] = "Jane Doe: Same Study (preprint)"
    changed.fields["raw"] = "Jane Doe, Same Study (journal text revised)"
    dropped.fields["raw"] = "Jane Doe. Same Study."
    result = unify_bibliography("x", {
        1: [a, d, base], 2: [changed], 3: [dropped],
    })
    assert len(result.entries) == 3
    assert [result.key_mapping[v]["C"] for v in (1, 2, 3)] == ["C"] * 3
    assert sum("BIB_UNIFY_AMBIGUOUS_MATCH" in w for w in result.warnings) == 1
    assert not any("BIB_UNIFY_KEY_COLLISION" in w for w in result.warnings)


def test_lineage_never_merges_different_titles_solely_because_key_is_same():
    a = item("A", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="1512.03385")
    d = item("D", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="9999.99999")
    c1 = item("C", title="Same Study of Particle Decays",
              authors=["Jane Doe"], year=2020)
    c2 = item("C", title="Unrelated Study of Space Weather",
              authors=["Jane Doe"], year=2020)
    result = unify_bibliography("x", {1: [a, d, c1], 2: [c2]})
    assert len(result.entries) == 4
    assert result.key_mapping[1]["C"] != result.key_mapping[2]["C"]


def test_renamed_unanchored_key_with_changed_raw_remains_reviewable():
    a = item("A", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="1512.03385")
    d = item("D", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020, eprint="9999.99999")
    c = item("C", title="Same Study of Particle Decays",
             authors=["Jane Doe"], year=2020)
    c.fields["raw"] = "original item form"
    renamed = item("C2", title="Same Study of Particle Decays",
                   authors=["Jane Doe"], year=2020)
    renamed.fields["raw"] = "edited item form"
    r = unify_bibliography("x", {1: [a, d, c], 2: [renamed]})
    assert len(r.entries) == 4
    assert r.key_mapping[1]["C"] != r.key_mapping[2]["C2"]
    assert sum("BIB_UNIFY_AMBIGUOUS_MATCH" in w for w in r.warnings) == 2
