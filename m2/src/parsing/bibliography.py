"""Extract, reconcile, and unify bibliographies for a publication."""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

from .amsrefs_bbl import is_amsrefs_bbl, parse_amsrefs_bbl
from .bibitem import _ARXIV, _NEWBLOCK, parse_bibitems
from .biblatex_bbl import is_biblatex_bbl, is_empty_bibliography, parse_biblatex_bbl
from .bibliography_fields import (
    _MATH_SPLIT, _bibitem_author_text, clean_text, normalize_entry,
)
from .bibtex import parse_bib, resolve_crossrefs
from .contracts import BibEntry, BibliographyResult, GatheredCompilation, GatheredDocument
from .normalization import build_key_resolver, cited_keys, normalize_formula

__all__ = [
    '_bibitem_author_text', 'build_key_resolver', 'cited_keys', 'clean_text',
    'extract_bibliography', 'extract_bibliography_detailed', 'normalize_entry',
    'parse_bib', 'parse_bibitems', 'resolve_crossrefs', 'unify_bibliography',
]

log = logging.getLogger(__name__)


def _compatible_bbl_authors(previous: BibEntry, fallback: BibEntry, *,
                            allow_omitted_middle_names: bool = False) -> bool:
    """Accept formatted initials only with independent strong work identity.

    This never replaces native authors with abbreviated names. Token count and
    order stay strict; only an explicitly truncated fallback may match a prefix.
    """
    left, right = previous.fields, fallback.fields
    same_doi = bool(_identity_doi(left) and _identity_doi(left) == _identity_doi(right))
    matching_title = _same_title(left.get('title'), right.get('title'))
    same_title_year = bool(matching_title and left.get('year') is not None
                           and left.get('year') == right.get('year'))
    long_title_missing_year = bool(matching_title and len(_title_tokens(left['title'])) >= 5
        and (left.get('year') is None or right.get('year') is None))
    a_id, b_id = _identity_arxiv(left), _identity_arxiv(right)
    same_arxiv = bool(a_id and a_id == b_id)
    if not (same_doi or same_arxiv or same_title_year or long_title_missing_year):
        return False
    native, printed = left.get('authors', []), right.get('authors', [])
    if not native or not printed:
        return False
    if len(native) != len(printed):
        if not right.get('authors_truncated') or len(printed) > len(native):
            return False
    for full, abbreviated in zip(native, printed):
        if _same_author_names([full], [abbreviated]):
            continue
        # Apostrophes inside a name are not an extra given-name component:
        # Shin'ichiro -> S., O'Sullivan stays one family-name token.
        token = r"[^\W_]+(?:['\u2019][^\W_]+)*"
        a = [_author_key(x) for x in re.findall(token, _fold(full), flags=re.UNICODE)]
        b = [_author_key(x) for x in re.findall(token, _fold(abbreviated), flags=re.UNICODE)]
        if not a or not b or a[-1] != b[-1]:
            return False
        native_given, printed_given = a[:-1], b[:-1]
        # Printed BBL often omits the middle initial. Keep surnames and the
        # first given-name token strict; never accept a different full name.
        if not native_given or not printed_given:
            return False
        shorter, longer = sorted((native_given, printed_given), key=len)
        for x, y in zip(shorter, longer):
            if x != y and not (len(x) == 1 and y.startswith(x)) and not (len(y) == 1 and x.startswith(y)):
                return False
        if (not allow_omitted_middle_names
                and any(len(part) != 1 for part in longer[len(shorter):])):
            return False
    return True


def _identifier_url(value: object) -> tuple[str, str] | None:
    """Recognize identifier links by their actual host, not a substring."""
    try:
        url = urlsplit(str(value or ''))
    except ValueError:
        return None
    if url.scheme.lower() not in {'http', 'https'}:
        return None
    path = unquote(url.path).strip('/')
    if url.hostname in {'doi.org', 'dx.doi.org', 'www.doi.org'} and path.startswith('10.'):
        return ('doi', path.casefold())
    if url.hostname in {'arxiv.org', 'www.arxiv.org', 'export.arxiv.org'}:
        match = re.fullmatch(r'(?:abs|pdf)/(.+?)(?:\.pdf)?', path, re.I)
        if match and _ARXIV_ID.fullmatch(match[1]):
            return ('arxiv', re.sub(r'v\d+$', '', match[1], flags=re.I).casefold())
    return None


def _identity_doi(fields: dict) -> str | None:
    return fields.get('doi') if fields.get('doi_source') != 'note' else None


def _identity_arxiv(fields: dict) -> str | None:
    explicit = re.sub(r'^arxiv\s*:\s*', '', str(fields.get('eprint') or '').strip(), flags=re.I)
    if _ARXIV_ID.fullmatch(explicit):
        return re.sub(r'v\d+$', '', explicit, flags=re.I).casefold()
    identifier = _identifier_url(fields.get('url'))
    if identifier and identifier[0] == 'arxiv':
        return identifier[1]
    # A literal arXiv: identifier in the journal metadata is explicit evidence,
    # unlike an arbitrary host containing the substring 'arxiv.org'.
    literal = _ARXIV.search(str(fields.get('journal') or ''))
    return literal[1].casefold() if literal else None


def _author_key(value: str) -> str:
    return ''.join(c for c in _fold(value) if c.isalnum())


_UMLAUT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})


def _author_forms(name: str) -> set[str]:
    name = unicodedata.normalize("NFC", name)
    return {_author_key(name), _author_key(name.translate(_UMLAUT))} - {""}


def _same_author_names(left: list[str], right: list[str]) -> bool:
    return (bool(left) and len(left) == len(right)
            and all(_author_forms(a) & _author_forms(b) for a, b in zip(left, right)))


def _entry_identity(left: BibEntry, right: BibEntry) -> str | None:
    a, b = left.fields, right.fields
    a_doi, b_doi = _identity_doi(a), _identity_doi(b)
    if a_doi and b_doi:
        if a_doi != b_doi:
            return None
        return 'doi'
    a_id, b_id = _identity_arxiv(a), _identity_arxiv(b)
    if a_id and b_id:
        return 'arxiv_id' if a_id == b_id else None
    same_title_year = bool(_same_title(a.get('title'), b.get('title'))
        and len(_title_tokens(a['title'])) >= 3
        and a.get('year') is not None and a['year'] == b.get('year'))
    authors_match = (same_title_year and (
        _same_author_names(a.get('authors') or [], b.get('authors') or [])
        or _compatible_bbl_authors(left, right)))
    return 'title_year_authors' if same_title_year and authors_match else None


_JOURNAL_ISSUE_ARTICLE = re.compile(
    r'^(?P<journal>.+?),\s*\((?:[1-9]\d{0,3}[A-Za-z]?)\)\s*:\s*'
    r'[A-Za-z0-9][A-Za-z0-9-]{1,29}$'
)


def _journal_core(value: str) -> str:
    """Strip a printed issue/article suffix for *comparison*, never for export."""
    match = _JOURNAL_ISSUE_ARTICLE.fullmatch(value.strip())
    return match['journal'] if match else value


def _compare_entries(previous: BibEntry, fallback: BibEntry) -> dict:
    """Field decisions for one source-local citation key; never overwrite native values."""
    identity = _entry_identity(previous, fallback)
    conflicts, equivalents, alternates = [], [], []
    a, b = previous.fields, fallback.fields
    for name in _CANON_FIELDS:
        left, right = a.get(name), b.get(name)
        if not left or not right:
            continue
        if name == 'title':
            same = _same_title(left, right)
        elif name == 'journal':
            same = _alnum(left) == _alnum(right)
            if not same and identity:
                same = _alnum(_journal_core(left)) == _alnum(_journal_core(right))
        elif name == 'authors':
            same = (_same_author_names(left, right)
                    or _compatible_bbl_authors(previous, fallback))
        elif name == 'url':
            same = left == right
            l_id, r_id = _identifier_url(left), _identifier_url(right)
            if not same and l_id and l_id == r_id:
                same = True
                if left != right:
                    alternates.append(right)
            # A DOI landing page and a publisher/repository page can both be
            # source-provided links for the same explicit DOI. Preserve both;
            # never generalize this to unrelated/contradictory identifier URLs.
            contradictory = bool(l_id and r_id and l_id[0] == r_id[0] and l_id != r_id)
            doi_link = ('doi', str(a.get('doi', '')).casefold())
            if not same and identity == 'doi' and not contradictory and doi_link in (l_id, r_id):
                try:
                    valid = all(urlsplit(v).scheme in {'http', 'https'} and urlsplit(v).hostname
                                for v in (left, right))
                except ValueError:
                    valid = False
                if valid:
                    same = True
                    alternates.append(right)
        else:
            same = left == right
        (equivalents if same else conflicts).append(name)
    # Printed bibitems have a synthetic type. Compare metadata types only
    # when both records declare one.
    if 'raw' not in a and 'raw' not in b and previous.entry_type != fallback.entry_type:
        conflicts.append('entry_type')
    # Conflicting explicit identifiers veto even otherwise plausible enrichment.
    a_doi, b_doi = _identity_doi(a), _identity_doi(b)
    identifiers_conflict = bool(a_doi and b_doi and a_doi != b_doi)
    a_id, b_id = _identity_arxiv(a), _identity_arxiv(b)
    identifiers_conflict |= bool(a_id and b_id and a_id != b_id)
    if a_id and b_id and a_id != b_id:
        conflicts.append('arxiv_id')
    if identifiers_conflict:
        identity = None
    allowed = not conflicts or bool(identity)
    if identifiers_conflict:
        allowed = False
    fills = [name for name in _CANON_FIELDS if not a.get(name) and b.get(name)] if allowed else []
    return dict(identity=identity, conflicting_fields=conflicts, equivalent_fields=equivalents,
                filled_fields=fills, alternative_urls=alternates, allow_enrichment=allowed,
                native_identifiers={'doi': a_doi, 'arxiv_id': a_id},
                fallback_identifiers={'doi': b_doi, 'arxiv_id': b_id})


def extract_bibliography_detailed(document: GatheredDocument, *,
                                  conflict_sink: list[dict] | None = None) -> tuple[list[BibEntry], list[str]]:
    """Extract raw entries of one version: .bib, then .bbl, then inline \\bibitem."""
    tag = f"[{document.arxiv_id} v{document.version}]"
    sources: list[tuple[str, list[BibEntry], list[str]]] = []
    # Native databases precede derived BBL conversions, regardless of basename.
    paths = sorted(document.bib_files, key=lambda p: (p.lower().endswith('.bbl.bib'), p))
    for path in [p for p in paths if not p.lower().endswith((".bbl", ".bbl.tex"))]:
        sources.append((path, *parse_bib(document.bib_files[path])))
    for path in [p for p in paths if p.lower().endswith((".bbl", ".bbl.tex"))]:
        raw = document.bib_files[path]
        if is_biblatex_bbl(raw):
            parsed, warns = parse_biblatex_bbl(raw)
        elif is_amsrefs_bbl(raw):
            parsed, warns = parse_amsrefs_bbl(raw)
        else:
            parsed, warns = parse_bibitems(raw)
        if not parsed and raw.strip() and not warns and not is_empty_bibliography(raw):
            warns.append("BBL_NO_BIBITEM: unsupported or empty bibliography format")
        sources.append((path, parsed, warns))
    latex = document.latex_for_parsing
    sources.append(("<latex>", *parse_bibitems(latex)))
    if is_amsrefs_bbl(latex):
        sources.append(("<latex>", *parse_amsrefs_bbl(latex)))

    if isinstance(document, GatheredCompilation) and document.supplemental_bib_files:
        active_keys = {key.casefold() for key in cited_keys(latex)}
        active_keys.update(entry.original_key.casefold() for path, parsed, _ in sources
                           if path not in document.supplemental_bib_files for entry in parsed
                           if entry.original_key)
        primary = []
        supplemental = []
        for path, parsed, warns in sources:
            if path not in document.supplemental_bib_files:
                primary.append((path, parsed, warns))
                continue
            relevant = [entry for entry in parsed if entry.original_key.casefold() in active_keys]
            if relevant:
                supplemental.append((path, relevant, warns))
        sources = primary + supplemental

    entries: list[BibEntry] = []
    diagnostics: list[str] = []
    seen: set[str] = set()
    by_key: dict[str, int] = {}
    origins: dict[str, str] = {}
    for path, parsed, warns in sources:
        for w in warns:
            log.warning("%s stage=bib_parse file=%s: %s", tag, path, w)
            diagnostics.append(f'{tag} stage=bib_parse file={path}: {w}')
        for e in parsed:
            fold = e.original_key.casefold()  # BibTeX keys are case-insensitive
            if fold and fold in seen:
                prior = entries[by_key[fold]]
                if (path.lower().endswith('.bib') and not path.lower().endswith('.bbl.bib')
                        and prior.entry_type == e.entry_type and prior.fields == e.fields):
                    diagnostics.append(
                        f'{tag} stage=bib_parse file={path}: BIB_DUPLICATE_ENTRY_IDENTICAL: '
                        f'duplicate key {e.original_key!r} ignored (first kept)')
                    continue
                previous = normalize_entry(prior)
                fallback = normalize_entry(e)
                decision = _compare_entries(previous, fallback)
                conflicts = decision['conflicting_fields']
                if conflict_sink is not None:
                    conflict_sink.append(dict(arxiv_id=document.arxiv_id, version=document.version,
                        citation_key=e.original_key, native_source=origins[fold],
                        fallback_source=path, **decision,
                        native={name: previous.fields.get(name) for name in _CANON_FIELDS}
                               | {'entry_type': previous.entry_type},
                        fallback={name: fallback.fields.get(name) for name in _CANON_FIELDS}
                                 | {'entry_type': fallback.entry_type},
                        fallback_parse_mode=fallback.fields.get('parse_mode'),
                        fallback_raw=fallback.fields.get('raw')))
                if decision['allow_enrichment']:
                    merged = dict(previous.fields)
                    for name, value in fallback.fields.items():
                        # Format-specific metadata must not change how
                        # the first record's author/title gets normalized.
                        if name in ('raw', 'label', 'parse_mode', 'author'):
                            continue
                        if name == 'authors_truncated' and previous.fields.get('authors'):
                            continue
                        if not merged.get(name) and value:
                            merged[name] = value
                    if 'authors' in decision['filled_fields']:
                        merged.pop('author', None)
                    if decision['alternative_urls']:
                        merged['alternative_urls'] = list(dict.fromkeys(
                            list(previous.fields.get('alternative_urls', [])) + decision['alternative_urls']))
                    entries[by_key[fold]] = BibEntry(previous.original_key, previous.entry_type, merged)
                    if not conflicts:
                        continue
                action = ('native values kept; missing fields enriched'
                          if decision['allow_enrichment'] else 'skipped (first kept)')
                log.warning("%s stage=bib_parse file=%s: duplicate key '%s' %s; conflicts=%s",
                            tag, path, e.original_key, action, ','.join(conflicts))
                code = 'BIB_SOURCE_CONFLICT' if conflicts else 'BIB_DUPLICATE_KEY'
                diagnostics.append(f'{tag} stage=bib_parse file={path}: {code}: duplicate key {e.original_key!r} {action}'
                                   + (f'; conflicting_fields={",".join(conflicts)}' if conflicts else ''))
                continue
            if fold:
                seen.add(fold)
                by_key[fold] = len(entries)
                origins[fold] = path
            entries.append(e)
    entries, crossref_warnings = resolve_crossrefs(entries)
    for warning in crossref_warnings:
        log.warning('%s stage=bib_parse: %s', tag, warning)
        diagnostics.append(f'{tag} stage=bib_parse: {warning}')
    return [normalize_entry(e) for e in entries], diagnostics


def extract_bibliography(document: GatheredDocument) -> list[BibEntry]:
    """Contract interface; diagnostics are available via the detailed helper."""
    return extract_bibliography_detailed(document)[0]

# --------------------------------------------------------------------------
# Cross-version unification
# --------------------------------------------------------------------------
_ARXIV_ID = re.compile(
    r"(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Za-z]{2})?/\d{7})(?:v\d+)?", re.I
)
_CANON_FIELDS = ("title", "authors", "year", "doi", "journal", "url")
_QUIET_FIELDS = {"raw", "label"}
_UNIFY_ISOTOPE = re.compile(r'\$\s*\^\{(\d{1,3})\}\s*\$(?=[A-Z])')


class _Sig(NamedTuple):
    doi: str | None
    eprint: str | None
    title: str
    isotope_title: str
    year: int | None
    raw: str
    authors: tuple[str, ...]
    words: int


def _fold(s: object) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def _alnum(s: object) -> str:
    return re.sub(r"[^0-9a-z]+", "", _fold(s))


def _title_signature(value: object) -> str:
    """Fold prose while keeping the case, grouping and symbols of formulas."""
    title = str(value or "")
    parts = _MATH_SPLIT.split(title)
    if len(parts) == 1 and ("\\" in title or "$" in title):
        return title  # Unrecognized notation needs exact evidence.
    for index, part in enumerate(parts):
        if index % 2 == 0:
            parts[index] = _alnum(part)
        else:
            width = 1 if part.startswith("$") else 2
            parts[index] = "$" + normalize_formula(part[width:-width]) + "$"
    return "".join(parts)


def _same_title(left: object, right: object) -> bool:
    signature = _title_signature(left)
    return bool(signature and signature == _title_signature(right))


def _isotope_title(title: str) -> str:
    """Alternate signature for a mass number followed by a chemical symbol."""
    unstyled, count = _UNIFY_ISOTOPE.subn(r'\1', title)
    return _title_signature(unstyled) if count else ""


def _title_tokens(title: object) -> set[str]:
    return set(re.findall(r"[0-9a-z]+", _fold(title)))


def _signature(f: dict) -> _Sig:
    authors = f.get("authors") or []
    title = f.get("title") or ""
    return _Sig(
        doi=_identity_doi(f) or None,
        eprint=_identity_arxiv(f),
        title=_title_signature(title),
        isotope_title=_isotope_title(title),
        year=f.get("year") if isinstance(f.get("year"), int) else None,
        raw=_title_signature(clean_text(_NEWBLOCK.sub(" ", str(f.get("raw") or "")))),
        authors=tuple(_author_key(a) for a in authors),
        words=len(_title_tokens(f.get("title"))),
    )


def _index_keys(sig: _Sig) -> list[tuple[str, object]]:
    keys: list[tuple[str, object]] = []
    if sig.doi:
        keys.append(("doi", sig.doi))
    if sig.eprint:
        keys.append(("eprint", sig.eprint))
    if sig.title:
        keys.append(("title", sig.title))
    if sig.isotope_title:
        keys.append(("title", sig.isotope_title))
    if sig.raw:
        keys.append(("raw", sig.raw))
    return keys


def _same_document_url(left: BibEntry, right: BibEntry) -> bool:
    url = left.fields.get('url')
    if not isinstance(url, str) or url != right.fields.get('url'):
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme in {'http', 'https'} and bool(parsed.hostname)
                and bool(parsed.path.strip('/') or parsed.query))
    except ValueError:
        return False


def _match(a: _Sig, b: _Sig, left: BibEntry, right: BibEntry) -> bool:
    if a.doi and b.doi:
        return a.doi == b.doi
    if a.eprint and b.eprint:
        return a.eprint == b.eprint
    if a.title and b.title:
        same_year = a.year is not None and a.year == b.year
        detailed_title = min(a.words, b.words) >= 3
        differing_types = (left.entry_type != right.entry_type
                           and 'raw' not in left.fields and 'raw' not in right.fields)
        if a.title != b.title:
            return (not differing_types and bool(a.isotope_title or b.isotope_title)
                    and (a.isotope_title or a.title) == (b.isotope_title or b.title)
                    and same_year
                    and bool(a.authors) and a.authors == b.authors)
        if a.year is not None and b.year is not None and not same_year:
            return False
        if a.raw and a.raw == b.raw:
            return True
        if not a.authors or not b.authors:
            return detailed_title and _same_document_url(left, right)
        if differing_types and not (same_year and detailed_title):
            return False
        if not (same_year or detailed_title):
            return False
        if a.authors == b.authors or _same_author_names(left.fields['authors'], right.fields['authors']):
            return True
        allow_omission = same_year and len(a.authors) > 1 and len(b.authors) > 1
        return detailed_title and (
            _compatible_bbl_authors(left, right, allow_omitted_middle_names=allow_omission)
            or _compatible_bbl_authors(right, left, allow_omitted_middle_names=allow_omission)
        )
    return bool(a.raw and b.raw and a.raw == b.raw)


def _is_empty(v: object) -> bool:
    return v is None or v == "" or v == []


def _fallback_key(fields: dict) -> str:
    authors = fields.get("authors") or []
    last = _alnum(authors[0].split()[-1]) if authors and authors[0].split() else ""
    year = str(fields["year"]) if fields.get("year") else ""
    m = re.search(r"[0-9a-z]+", _fold(fields.get("title")))
    return f"{last}{year}{m.group(0) if m else ''}" or "ref"


_UNIFY_JOURNAL_NAMES = {
    "chinphysc": "chinesephysicsc",
}


def _unify_equivalent(name: str, old: object, new: object,
                      old_entry: BibEntry, new_entry: BibEntry) -> bool:
    """Recognize only source-backed formatting differences within one work."""
    if name == "url":
        left, right = _identifier_url(old), _identifier_url(new)
        return bool(left and left == right)
    if name == "authors":
        if not isinstance(old, list) or not isinstance(new, list):
            return False
        return (_same_author_names(old, new)
                or _compatible_bbl_authors(old_entry, new_entry)
                or _compatible_bbl_authors(new_entry, old_entry))
    if name == "journal":
        a, b = _alnum(_journal_core(str(old))), _alnum(_journal_core(str(new)))
        if a == b:
            return True
        return (bool(_entry_identity(old_entry, new_entry))
                and _UNIFY_JOURNAL_NAMES.get(a, a) == _UNIFY_JOURNAL_NAMES.get(b, b))
    if name == "title":
        a, b = str(old), str(new)
        if _same_title(a, b):
            return True
        alt_a, alt_b = _isotope_title(a), _isotope_title(b)
        if not (alt_a or alt_b):
            return False
        if (alt_a or _title_signature(a)) != (alt_b or _title_signature(b)):
            return False
        same_year = (old_entry.fields.get("year") is not None
                     and old_entry.fields.get("year") == new_entry.fields.get("year"))
        left_authors = old_entry.fields.get("authors") or []
        right_authors = new_entry.fields.get("authors") or []
        same_authors = (bool(left_authors) and bool(right_authors)
                        and [_author_key(x) for x in left_authors]
                        == [_author_key(x) for x in right_authors])
        return bool(_entry_identity(old_entry, new_entry) or (same_year and same_authors))
    return False


def _unify_choose_equivalent(name: str, old: object, new: object,
                             old_version: int, new_version: int) -> bool:
    """True when the incoming value is more informative than the current one."""
    if name in {"authors", "journal"}:
        old_size = sum(len(_alnum(a)) for a in old) if name == "authors" else len(_alnum(old))
        new_size = sum(len(_alnum(a)) for a in new) if name == "authors" else len(_alnum(new))
        return new_size > old_size
    if name == "url":
        # For the same DOI resolver, prefer HTTPS over HTTP, otherwise first.
        return (str(new).lower().startswith("https://")
                and not str(old).lower().startswith("https://"))
    if name == "title":
        return new_version > old_version
    return False


def _merge_cluster(members: list, warnings: list[str], tag: str) -> tuple[str, dict]:
    """Merge one verified work without silently losing richer source metadata.

    True conflicting fields retain the earliest value *within the same
    version*, or the newer version's value across versions (historic policy).
    Unselected variants remain in an internal, non-Parquet provenance field.
    """
    fields: dict[str, object] = {}
    sources: dict[str, tuple[int, BibEntry]] = {}
    variants: dict[str, list[dict]] = {}
    etype = "misc"
    has_own_doi = any(e.fields.get("doi") and e.fields.get("doi_source") != "note"
                      for _, e, _ in members)
    for ver, entry, _ in members:
        if entry.entry_type and entry.entry_type != "misc":
            etype = entry.entry_type
        for name, value in entry.fields.items():
            if _is_empty(value):
                continue
            if (has_own_doi and name in ("doi", "doi_source")
                    and entry.fields.get("doi_source") == "note"):
                continue
            value = list(value) if isinstance(value, list) else value
            if name not in fields or _is_empty(fields[name]):
                fields[name] = value
                sources[name] = (ver, entry)
                continue
            old = fields[name]
            if old == value:
                continue
            # Keep the alternatives for audit even if both forms are equivalent.
            if name in _CANON_FIELDS:
                prev_ver, prev_entry = sources[name]
                bucket = variants.setdefault(name, [])
                # Record the original selected value BEFORE it can be replaced.
                # Deduplicate by the value, not by its occurrence/provenance.
                for source_ver, source_entry, candidate in (
                    (prev_ver, prev_entry, old),
                    (ver, entry, value),
                ):
                    if not any(existing["value"] == candidate for existing in bucket):
                        bucket.append({
                            "version": source_ver,
                            "citation_key": source_entry.original_key,
                            "value": candidate,
                        })
                prev_bib = BibEntry(prev_entry.original_key, prev_entry.entry_type,
                                    {**prev_entry.fields, name: old})
                next_bib = BibEntry(entry.original_key, entry.entry_type,
                                    {**entry.fields, name: value})
                if _unify_equivalent(name, old, value, prev_bib, next_bib):
                    if _unify_choose_equivalent(name, old, value, prev_ver, ver):
                        fields[name] = value
                        sources[name] = (ver, entry)
                    continue
                # A shorter, otherwise unverified author list is never used to
                # discard the more complete list. Keep a review warning.
                shorter_authors = (name == "authors" and isinstance(old, list)
                                   and isinstance(value, list) and len(value) < len(old))
                take_new = ver > prev_ver and not shorter_authors
                if take_new:
                    fields[name] = value
                    sources[name] = (ver, entry)
                action = ("kept value of the latest version" if take_new
                          else "kept first value within version" if ver == prev_ver
                          else "kept more complete authors; review required" if shorter_authors
                          else "kept previous value")
                warnings.append(
                    f"{tag} stage=bib_unify v{ver}: BIB_UNIFY_FIELD_CONFLICT: "
                    f"conflicting '{name}' for key '{entry.original_key}'; {action}")
                continue
            # Internal/auxiliary fields retain the existing latest-entry policy.
            fields[name] = value
            sources[name] = (ver, entry)
    if fields.get("year") is not None:
        fields.pop("year_raw", None)
    for name, default in (("title", None), ("authors", []), ("year", None),
                          ("doi", None), ("journal", None), ("url", None)):
        fields.setdefault(name, default)
    source_keys: dict[int, list[str]] = {}
    for ver, entry, _ in members:
        keys = source_keys.setdefault(ver, [])
        if entry.original_key and entry.original_key not in keys:
            keys.append(entry.original_key)
    fields["source_keys"] = source_keys
    if variants:
        fields["merge_variants"] = {
            name: [
                {**candidate, "selected": candidate["value"] == fields[name]}
                for candidate in candidates
            ]
            for name, candidates in variants.items() if len(candidates) >= 2
        }  # internal provenance; bibtex.parquet schema unchanged
    return etype, fields


def _possible_duplicates(tag: str, entries: list[BibEntry]) -> list[str]:
    """Report (never merge) entries that look like the same work."""
    buckets: dict[tuple[str, int], list[tuple[str, set[str]]]] = {}
    for e in entries:
        f = e.fields
        authors, year = f.get("authors") or [], f.get("year")
        tokens = _title_tokens(f.get("title"))
        if not authors or not isinstance(year, int) or len(tokens) < 2:
            continue
        parts = authors[0].split()
        surname = _alnum(parts[-1]) if parts else ""
        if surname:
            buckets.setdefault((surname, year), []).append((e.original_key, tokens))
    out: list[str] = []
    for _, items in sorted(buckets.items()):
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                (k1, t1), (k2, t2) = items[i], items[j]
                if len(t1 & t2) / min(len(t1), len(t2)) >= 0.8:
                    out.append(f"{tag} stage=bib_unify: BIB_UNIFY_POSSIBLE_DUPLICATE: possible duplicate "
                               f"(not merged): '{k1}' ~ '{k2}'")
    return out


def _compatible_with_cluster(sig: _Sig,
                             members: list[tuple[int, BibEntry, _Sig]]) -> bool:
    """Do not bridge distinct works through an entry with missing identifiers.

    Matching any one member is not sufficient: all known DOI/eprint identifiers
    across the cluster must remain pairwise compatible.
    """
    for _, _, other in members:
        if sig.doi and other.doi and sig.doi != other.doi:
            return False
        if sig.eprint and other.eprint and sig.eprint != other.eprint:
            return False
    return True


def unify_bibliography(
    arxiv_id: str, entries_by_version: dict[int, list[BibEntry]],
) -> BibliographyResult:
    """Merge the bibliographies of all versions of one publication."""
    tag = f"[{arxiv_id}]"
    warnings: list[str] = []
    versions = sorted(entries_by_version)

    clusters: list[list[tuple[int, BibEntry, _Sig]]] = []
    index: dict[tuple[str, object], list[int]] = {}

    # Build identifier-anchored clusters before assigning references that have
    # neither a DOI nor an arXiv ID. Otherwise an unanchored record encountered
    # first can silently bridge two genuinely distinct works.
    prepared: list[tuple[int, BibEntry, _Sig]] = []
    for ver in versions:
        for raw_entry in entries_by_version[ver]:
            entry = normalize_entry(raw_entry)
            prepared.append((ver, entry, _signature(entry.fields)))
    source_order = {id(entry): index for index, (_, entry, _) in enumerate(prepared)}
    anchored = [row for row in prepared if row[2].doi or row[2].eprint]
    unanchored = [row for row in prepared if not (row[2].doi or row[2].eprint)]

    for ver, entry, sig in anchored + unanchored:
        candidates = sorted({ci for k in _index_keys(sig) for ci in index.get(k, [])})
        matches = [
            ci for ci in candidates
            if _compatible_with_cluster(sig, clusters[ci])
            and any(_match(sig, member_sig, entry, member)
                    for _, member, member_sig in clusters[ci])
        ]
        if len(matches) > 1:
            # An exact normalized signature is stronger evidence than shared
            # title/author/year. In particular, reuse an earlier unanchored
            # cluster across versions instead of creating C, C_2, C_3.
            twins = [
                ci for ci in matches
                if any(member_sig == sig for _, _, member_sig in clusters[ci])
            ]
            if len(twins) == 1:
                matches = twins
            elif not twins and not (sig.doi or sig.eprint):
                # Bibitem text and metadata may change across versions. A
                # unique identifierless predecessor with the same citation key
                # supplies conservative cross-version lineage evidence. The
                # candidate must already satisfy _match and identifier
                # compatibility; equal keys alone never merge different works.
                source_key = (entry.original_key or "").casefold()
                lineage = [
                    ci for ci in matches if source_key and any(
                        (prior.original_key or "").casefold() == source_key
                        and not (prior_sig.doi or prior_sig.eprint)
                        and prior_version != ver
                        for prior_version, prior, prior_sig in clusters[ci]
                    )
                ]
                if len(lineage) == 1:
                    matches = lineage
        if len(matches) > 1:
            # Conservatively retain the original key and metadata. Choosing
            # one of multiple plausible works rewrites the citation without
            # supporting evidence and may corrupt downstream M3 labels.
            warnings.append(
                f"{tag} stage=bib_unify v{ver}: BIB_UNIFY_AMBIGUOUS_MATCH: "
                f"key '{entry.original_key}' matches {len(matches)} clusters; "
                "kept as a separate entry"
            )
            target = None
        else:
            target = matches[0] if matches else None
        if target is None:
            target = len(clusters)
            clusters.append([])
        clusters[target].append((ver, entry, sig))
        for key in _index_keys(sig):
            ids = index.setdefault(key, [])
            if target not in ids:
                ids.append(target)

    # The processing order must not change the established output order or
    # same-version conflict precedence. Restore original input ordering for
    # metadata merging, and order clusters by their earliest source occurrence.
    for members in clusters:
        members.sort(key=lambda member: source_order[id(member[1])])
    clusters.sort(key=lambda members: source_order[id(members[0][1])])
    merged = [_merge_cluster(c, warnings, tag) for c in clusters]

    used: set[str] = set()
    canon_keys: list[str] = []
    for members, (_, fields) in zip(clusters, merged):
        candidates: list[str] = []
        # Ambiguous entries stay in their own clusters; canonical keys retain
        # the original source-order precedence of each cluster.
        for _, e, _ in members:
            if e.original_key and e.original_key not in candidates:
                candidates.append(e.original_key)
        key = next((k for k in candidates if k.casefold() not in used), None)
        if key is None:
            base = candidates[0] if candidates else _fallback_key(fields)
            key, n = base, 2
            while key.casefold() in used:
                key = f"{base}_{n}"
                n += 1
        if candidates and key != candidates[0]:
            warnings.append(
                f"{tag} stage=bib_unify: BIB_UNIFY_KEY_COLLISION: key '{candidates[0]}' already used by a "
                f"different entry; canonical key '{key}' assigned")
        used.add(key.casefold())
        canon_keys.append(key)

    mapping: dict[int, dict[str, str]] = {v: {} for v in versions}
    for members, canon in zip(clusters, canon_keys):
        for ver, e, _ in members:
            old = e.original_key
            if not old:
                warnings.append(
                    f"{tag} stage=bib_unify v{ver}: BIB_UNIFY_MISSING_KEY: entry without citation key; "
                    f"canonical key '{canon}' generated (not citable)")
                continue
            prev = mapping[ver].get(old)
            if prev is None:
                mapping[ver][old] = canon
            elif prev != canon:
                warnings.append(
                    f"{tag} stage=bib_unify v{ver}: BIB_UNIFY_KEY_MAPPING_CONFLICT: key '{old}' defined twice with "
                    f"different content; mapping keeps '{prev}'")

    entries = [
        BibEntry(original_key=key, entry_type=etype, fields=fields)
        for key, (etype, fields) in zip(canon_keys, merged)
    ]
    warnings.extend(_possible_duplicates(tag, entries))
    return BibliographyResult(
        arxiv_id=arxiv_id, entries=entries, key_mapping=mapping, warnings=warnings,
    )
