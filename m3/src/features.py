"""Offline M3 feature engineering and per-publication candidate pairing."""
from __future__ import annotations

import csv
import hashlib
import html
import json
import logging
import math
import re
import tempfile
import unicodedata
from functools import lru_cache
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
from rapidfuzz import fuzz

from .contracts import (MaskConfig, SCHEMAS, make_table, normalize_arxiv_id,
                        validate_pairs, validate_table)

LOG = logging.getLogger(__name__)
EXTRA_FEATURES = [
    pa.field('title_token_set_similarity', pa.float64()),
    pa.field('title_partial_similarity', pa.float64()),
    pa.field('title_similarity_rank', pa.int32()),
    pa.field('title_similarity_gap_best', pa.float64()),
    pa.field('title_similarity_margin', pa.float64()),
    pa.field('title_similarity_z', pa.float64()),
    pa.field('title_compact_gap_best', pa.float64()),
    pa.field('candidate_count', pa.int32()),
    pa.field('title_compact_similarity', pa.float64()),
    pa.field('title_exact_match', pa.bool_()),
    pa.field('title_token_jaccard', pa.float64()),
    pa.field('title_char_ngram_similarity', pa.float64()),
    pa.field('author_overlap', pa.float64()),
    pa.field('last_author_match', pa.bool_()),
    pa.field('author_count_diff', pa.int32()),
    pa.field('title_length_ratio', pa.float64()),
    pa.field('title_missing', pa.bool_(), nullable=False),
    pa.field('author_missing', pa.bool_(), nullable=False),
    pa.field('year_missing', pa.bool_(), nullable=False),
]
RULE_FEATURES = [pa.field('auto_author_signal', pa.string()),
                 pa.field('auto_title_exact_match', pa.bool_()),
                 pa.field('auto_id_conflict', pa.bool_()),
                 pa.field('auto_multiple_ids', pa.bool_()),
                 pa.field('auto_id_match', pa.bool_()),
                 pa.field('auto_id_metadata_conflict', pa.bool_()),
                 pa.field('auto_id_full_author_conflict', pa.bool_()),
                 pa.field('auto_year_diff', pa.int32()),
                 pa.field('auto_ref_year_from_id', pa.bool_()),
                 pa.field('auto_entry_year_missing', pa.bool_()),
                 pa.field('auto_author_pair_count', pa.int32()),
                 pa.field('auto_first_author_compatible', pa.bool_())]
PAIR_SCHEMA = pa.schema(list(SCHEMAS['pairs']) + EXTRA_FEATURES + RULE_FEATURES)
# Rule diagnostics are for labeling only and must not enter the ranker.
FEATURE_NAMES = [field.name for field in list(SCHEMAS['pairs'])[3:] + EXTRA_FEATURES]


@dataclass(frozen=True)
class PairBatch:
    queries: pa.Table
    pairs: pa.Table


# Handle common TeX accents before removing grouping and formatting syntax.
_ACCENTS = {'\'': '\u0301', '`': '\u0300', '"': '\u0308', '^': '\u0302',
            '~': '\u0303', '=': '\u0304', '.': '\u0307', 'c': '\u0327',
            'v': '\u030c', 'u': '\u0306', 'H': '\u030b', 'r': '\u030a',
            'k': '\u0328', 'b': '\u0331', 'd': '\u0323'}
_ACCENT_RE = re.compile(r"\\(['`\"^~=.]|[cvuHrkbd](?![A-Za-z]))\s*\{?([A-Za-z])\}?")
_LATEX_LETTERS = {'ae': 'ae', 'AE': 'AE', 'oe': 'oe', 'OE': 'OE', 'ss': 'ss',
                  'o': 'o', 'O': 'O', 'l': 'l', 'L': 'L', 'i': 'i', 'j': 'j'}
_FORMAT_RE = re.compile(r'\\(?:textbf|textit|texttt|textsc|emph|mathrm|mathbf|mathit|operatorname|protect|bfseries|itshape|mathcal|mathbb|mathsf|mathfrak|mathscr|boldsymbol|textrm|textsf|textnormal|text|rm|bf|it|cal)\b')
MARKUP_TAG = re.compile(r'</?(?:mml:[\w.-]+|math|i|b|em|strong|sub|sup|sc|scp|span|inf|italic|bold|tex-math)(?:\s[^>]*)?/?>', re.I)
PREAMBLE_COMMAND = re.compile(r'\\(?:documentclass|usepackage)\b')
_PREAMBLE = re.compile(PREAMBLE_COMMAND.pattern + r'\s*(?:\[[^\]]*\]\s*)?\{[^{}]*\}'
                       r'|\\(?:begin|end)\s*\{document\}')
_MATH = re.compile(r'(?<!\\)\$((?:\\.|[^$\\])*)(?<!\\)\$', re.DOTALL)
# Extend with verified publisher placeholders in normalized form.
PLACEHOLDER_TITLES = frozenset({'oup accepted manuscript'})

# Unicode forms and TeX control words share a canonical spelling.
_GREEK = {}
for _forms, _name, *_aliases in (
    ('α', 'alpha'), ('β', 'beta'), ('γ', 'gamma'), ('δ', 'delta'),
    ('εϵ', 'epsilon', 'varepsilon'), ('ζ', 'zeta'), ('η', 'eta'),
    ('θϑ', 'theta', 'vartheta'), ('ι', 'iota'), ('κϰ', 'kappa', 'varkappa'),
    ('λ', 'lambda'), ('μ', 'mu'), ('ν', 'nu'), ('ξ', 'xi'), ('ο', 'omicron'),
    ('πϖ', 'pi', 'varpi'), ('ρϱ', 'rho', 'varrho'), ('σς', 'sigma', 'varsigma'),
    ('τ', 'tau'), ('υ', 'upsilon'), ('φϕ', 'phi', 'varphi'), ('χ', 'chi'),
    ('ψ', 'psi'), ('ω', 'omega'),
):
    _GREEK.update(dict.fromkeys((*_forms, _name, *_aliases), _name))

_TEX_COMMAND = re.compile(r'(\\ensuremath\s*)?\\([A-Za-z]+)(\s*)')


def _greek_command(match):
    name = _GREEK.get(match[2].lower())
    if name is None:
        return match[0]
    # A bare control word consumes its delimiter. For an unbraced
    # \ensuremath argument the following space belongs to the outer title.
    return name + (match[3] if match[1] else '')



def _plain(value: str | None) -> str:
    if not value:
        return ''
    s = _ACCENT_RE.sub(lambda m: m[2] + _ACCENTS[m[1]], value)
    s = re.sub(r'\\([A-Za-z]+)\b', lambda m: _LATEX_LETTERS.get(m[1], m[0]), s)
    s = _FORMAT_RE.sub('', s)
    s = re.sub(r'\\([&%_#$])', r'\1', s)
    s = s.replace('~', ' ')
    s = unicodedata.normalize('NFKD', s.casefold())
    return ''.join(c for c in s if not unicodedata.combining(c))


def _words(s: str) -> str:
    s = s.replace('{', '').replace('}', '')
    return ' '.join(''.join(c if c.isalnum() else ' ' for c in s).split())


def _title_words(title: str | None) -> str:
    """Normalized title before publisher placeholders are treated as missing."""
    s = MARKUP_TAG.sub('', html.unescape(title or ''))
    s = _PREAMBLE.sub('', s)
    s = _TEX_COMMAND.sub(_greek_command, s)
    s = re.sub(r'\\ensuremath\b', '', s)
    s = _MATH.sub(lambda m: re.sub(r'[_^{}\s]', '', _plain(m[1])), s)
    # Fold again after compatibility decomposition (e.g. mathematical capitals).
    s = _plain(s).casefold()
    return _words(''.join(_GREEK.get(c, c) for c in s))


def normalize_title(title: str | None) -> str:
    """Normalize model and labeling titles, treating placeholders as missing."""
    words = _title_words(title)
    return '' if words in PLACEHOLDER_TITLES else words


def normalize_auto_title(title: str | None) -> str:
    """Compatibility alias for the shared title normalizer."""
    return normalize_title(title)


def normalize_author(name: str | None) -> str:
    return _words(_plain(name))


def _rule_authors(authors):
    """Repair a narrow M2 citation fragment without changing model features."""
    names = list(authors or [])
    if len(names) == 2 and re.fullmatch(r"[A-Za-z][A-Za-z'-]+", names[0].strip()):
        initials = re.fullmatch(r'\s*((?:[A-Za-z]\.\s*){1,4})\(\s*(?:19|20)\d{2}\s*\)\s*', names[1])
        if initials:
            return [f'{initials[1].strip()} {names[0].strip()}']
    return names


@lru_cache(maxsize=16384)
def _person_parts(name):
    """Return surname and available given-name tokens; never infer a full name from a surname."""
    raw = re.sub(r'\bet\s*al\.?\b|\betal\.?\b', '', name or '', flags=re.I).strip(' ,.')
    # Some reference lists attach a collaboration name before a personal author.
    raw = re.sub(r'^(?:the\s+)?(?:[A-Za-z][\w-]*\s+){1,5}collaboration\s+(?=[A-Za-z]\.)',
                 '', raw, flags=re.I)
    shortened = bool(re.search(r'\bet\s*al\b|\betal\b', name or '', re.I))
    if ',' in raw:
        family, given = raw.split(',', 1)
        surname = normalize_author(family).split()
        given = normalize_author(given).split()
    else:
        tokens = normalize_author(raw).split()
        if not tokens:
            return None
        if shortened and len(tokens) == 1:
            return tokens[0], (), True
        # Support both "First Last" and "Last First" only when the full
        # candidate name disambiguates the orientation.
        surname, given = [tokens[-1]], tokens[:-1]
    return (surname[-1], tuple(given), shortened) if surname else None


@lru_cache(maxsize=65536)
def _person_compatible(left, right):
    a, b = _person_parts(left), _person_parts(right)
    if not a or not b:
        return False
    for surname, given, _ in (a, (a[1][0], (a[0], *a[1][1:]), a[2]) if a[1] else a):
        if surname != b[0]:
            continue
        if not given:
            return a[2]  # surname alone is evidence only with explicit et al.
        if not b[1]:
            return b[2]
        joined_compound = (
            ((len(given) == 1 and len(b[1]) > 1)
             or (len(b[1]) == 1 and len(given) > 1))
            and all(len(token) > 1 for token in (*given, *b[1]))
            and ''.join(given) == ''.join(b[1])
        )
        if (given[0] == b[1][0] or joined_compound
                or (given[0][0] == b[1][0][0]
                    and (len(given[0]) == 1 or len(b[1][0]) == 1))):
            return True
    return False


def _auto_author_signal(left, right):
    left, right = left or [], right or []
    if not left or not right:
        return None
    if any(re.search(r'\b(?:collaboration|consortium|team|working group)\b',
                     name, re.I) for name in left[:2]):
        return 'organization'
    if _person_compatible(left[0], right[0]):
        return 'first'
    if any(re.search(r'\bet\s*al\b', name, re.I) for name in left):
        if any(_person_compatible(name, ref) for name in left for ref in right):
            return 'etal'
    return 'coauthors' if _compatible_pair_count(left, right, limit=2) >= 2 else None


def _compatible_pair_count(left, right, *, limit=None):
    """Maximum one-to-one matching, optionally stopping once a threshold is met."""
    left_match, right_match = {}, {}
    for start in range(len(left)):
        queue = deque([start])
        parent = {}
        free = None
        while queue and free is None:
            i = queue.popleft()
            for j, ref in enumerate(right):
                if j in parent or not _person_compatible(left[i], ref):
                    continue
                parent[j] = i
                if j not in right_match:
                    free = j
                    break
                queue.append(right_match[j])

        # Flip the alternating path backwards from the free reference.
        while free is not None:
            i = parent[free]
            previous = left_match.get(i)
            left_match[i] = free
            right_match[free] = i
            free = previous
        if len(left_match) == limit or len(left_match) == len(right):
            break
    return len(left_match)


def _auto_author_pair_count(left, right):
    """Count compatible personal names with given names on both sides."""
    def personal_names(authors):
        names = []
        for name in authors or []:
            parts = _person_parts(name)
            if (parts and parts[1] and not parts[2]
                    and not re.search(r'\b(?:collaboration|consortium|team|working group)\b', name, re.I)):
                names.append(name)
        return names

    return _compatible_pair_count(personal_names(left), personal_names(right))


def _strong_first_author_match(left, right):
    if not left or not right:
        return False
    a, b = left[0], right[0]
    if (re.search(r'\b(?:collaboration|consortium|team|working group)\b', a, re.I)
            or re.search(r'\b(?:collaboration|consortium|team|working group)\b', b, re.I)):
        return False
    pa, pb = _person_parts(a), _person_parts(b)
    return bool(pa and pb and pa[1] and pb[1] and not pa[2] and not pb[2]
                and _person_compatible(a, b))


def arxiv_submission_year(ref_id: str) -> int | None:
    """Year encoded in an arXiv ID; this is not necessarily publication year."""
    modern = re.fullmatch(r'(\d{2})(0[1-9]|1[0-2])\.\d{4,5}', ref_id)
    if modern:
        yy = int(modern[1])
        return 2000 + yy if yy > 7 or (yy == 7 and int(modern[2]) >= 4) else None
    legacy = re.fullmatch(r'[^/]+/(\d{2})(0[1-9]|1[0-2])\d{3,4}', ref_id)
    if legacy:
        yy = int(legacy[1])
        return 1900 + yy if yy >= 91 else 2000 + yy
    return None


def _id_metadata_conflict(e, r):
    """Flag only an unrelated title together with incompatible full personal names."""
    title_a, title_b = e['auto_title'], r['auto_title']
    if not title_a or not title_b or fuzz.ratio(title_a, title_b) >= 50:
        return False
    organization = re.compile(r'\b(?:collaboration|consortium|team|working group)\b', re.I)
    left = [name for name in e['raw_authors']
            if not organization.search(name) and (_person_parts(name) or (None, ()))[1]]
    right = [name for name in r['raw_authors']
             if not organization.search(name) and (_person_parts(name) or (None, ()))[1]]
    return bool(left and right and not any(
        _person_compatible(a, b) for a in left for b in right
    ))


def _id_full_author_conflict(e, r):
    """Veto a direct ID only when both sides give incompatible full personal names."""
    organization = re.compile(r'\b(?:collaboration|consortium|team|working group|institute|university|research|laboratory|lab)\b|\-AI$', re.I)

    def full_names(authors):
        result = []
        for name in authors:
            person = _person_parts(name)
            if (person and not person[2] and person[1]
                    and len(person[1][0]) > 1 and len(person[0]) > 1
                    and not organization.search(name)):
                result.append(name)
        return result

    left = full_names(e['raw_authors'])
    right = full_names(r['raw_authors'])
    return bool(left and right and not any(
        _person_compatible(a, b) for a in left for b in right
    ))


def _surname(name: str | None) -> str | None:
    if not name:
        return None
    # BibTeX "von Last, First" / "von Last, Jr, First" vs natural order.
    if ',' in name:
        tokens = normalize_author(name.split(',', 1)[0]).split()
    else:
        tokens = normalize_author(name).split()
        if len(tokens) > 1 and tokens[-1] in {'jr', 'sr', 'ii', 'iii', 'iv'}:
            tokens.pop()
    if not tokens or tokens[-1] in {'others', 'etal', 'al'}:
        return None
    # Last lexical token is a conservative heuristic, not a full name parser.
    return tokens[-1]


def get_first_author_surname(authors: list[str] | None) -> str | None:
    return _surname(authors[0]) if authors else None


def extract_year(date: str | None) -> int | None:
    if not date:
        return None
    value = date.strip()
    if re.fullmatch(r'\d{4}', value):
        return _valid_year(int(value))
    if re.fullmatch(r'\d{4}-\d{2}', value):
        value += '-01'
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:[T ].+)?', value):
        return None
    try:
        return _valid_year(datetime.fromisoformat(value).year)
    except ValueError:
        return None


def _valid_year(year):
    return year if isinstance(year, int) and 1000 <= year <= 9999 else None


# Only explicit arXiv contexts are accepted; no guessing from arbitrary numbers.
_ID = r'(?:\d{4}\.\d{4,5}|[a-z]+(?:-[a-z]+)*(?:\.[A-Za-z]{2})?/\d{7})(?:v\d+)?'
_ID_RE = re.compile(
    r'(?:(?<![\w-])arxiv\s*:\s*|(?<![\w./-])(?:https?://)?(?:(?:[\w-]+\.)*arxiv\.org/(?:abs|pdf|html)|ar5iv\.org/(?:abs|html))/'
    r'|(?<![\w.])10\.48550/arxiv\.)(' + _ID + r')(?![\w/])', re.I)


_CORR_RE = re.compile(r'\bCoRR\s+abs/(' + _ID + r')(?![\w/])', re.I)


def extract_entry_arxiv_ids(entry: dict, *, masked_fields=()) -> set[str]:
    """Extract cited IDs, NEVER entry['arxiv_id'] (the citing-paper key)."""
    blocked = set(masked_fields)
    if 'arxiv_id' in blocked:
        return set()
    result = set()
    for field in ('url', 'doi', 'journal'):
        if field in blocked:
            continue
        text = entry.get(field) or ''
        # The URL can also contain a bare identifier in exported metadata.
        direct = normalize_arxiv_id(text) if field == 'url' else None
        if direct:
            result.add(direct)
        patterns = (_ID_RE, _CORR_RE) if field == 'journal' else (_ID_RE,)
        for pattern in patterns:
            for match in pattern.finditer(text):
                candidate = normalize_arxiv_id(match[1])
                if candidate:
                    result.add(candidate)
    return result


def _check_mask(mask):
    if mask is None:
        return
    if not isinstance(mask, MaskConfig):
        raise TypeError('mask must be contracts.MaskConfig or None')
    if not math.isfinite(mask.fraction) or not 0 <= mask.fraction <= 1:
        raise ValueError('mask.fraction must be within [0, 1]')
    if set(mask.fields) - {'url', 'doi', 'arxiv_id'}:
        raise ValueError('unsupported mask fields')


def is_masked(arxiv_id: str, citation_key: str, mask: MaskConfig | None) -> bool:
    if mask is None:
        return False
    _check_mask(mask)
    # JSON encoding avoids ambiguous concatenations of key components.
    payload = json.dumps([arxiv_id, citation_key, mask.seed], ensure_ascii=False,
                         separators=(',', ':')).encode('utf-8')
    value = int.from_bytes(hashlib.sha256(payload).digest()[:8], 'big')
    return value < int(mask.fraction * (1 << 64))


def _trigrams(text):
    return frozenset(text[i:i+3] for i in range(len(text)-2)) if len(text) >= 3 else frozenset([text]) if text else frozenset()


def _jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else None


def _same(a, b):
    return a == b if a is not None and b is not None else None


def _prepared(title, authors, year):
    t = normalize_title(title)
    names = [_surname(a) for a in (authors or [])]
    return {'title': t, 'compact': t.replace(' ', ''), 'auto_title': normalize_auto_title(title),
            'raw_authors': _rule_authors(authors), 'tokens': frozenset(t.split()), 'grams': _trigrams(t),
            'first': names[0] if names else None, 'last': names[-1] if names else None,
            'authors': frozenset(n for n in names if n),
            'count': len(names) if names and all(names) else None, 'year': year}


def _features(e, r, ids, ref_id, rule_ids=None):
    a, b = e['title'], r['title']
    ya, yb = e['year'], r['year']
    id_year = arxiv_submission_year(ref_id)
    use_id_year = id_year is not None and (yb is None or abs(yb-id_year) > 1)
    rule_year = id_year if use_id_year else yb
    ca, cb = e['count'], r['count']
    return {
        'title_token_set_similarity': fuzz.token_set_ratio(a, b) / 100 if a and b else None,
        'title_partial_similarity': fuzz.partial_ratio(a, b) / 100 if a and b else None,
        'title_compact_similarity': fuzz.ratio(e['compact'], r['compact']) / 100 if a and b else None,
        'title_similarity': fuzz.ratio(a, b) / 100 if a and b else None,
        'first_author_match': _same(e['first'], r['first']),
        'year_diff': abs(ya-yb) if ya is not None and yb is not None else None,
        'arxiv_id_match': ref_id in ids if ids else None,
        'title_exact_match': a == b if a and b else None,
        'title_token_jaccard': _jaccard(e['tokens'], r['tokens']),
        'title_char_ngram_similarity': _jaccard(e['grams'], r['grams']),
        'author_overlap': _jaccard(e['authors'], r['authors']),
        'last_author_match': _same(e['last'], r['last']),
        'author_count_diff': abs(ca-cb) if ca is not None and cb is not None else None,
        'title_length_ratio': min(len(a), len(b))/max(len(a), len(b)) if a and b else None,
        'title_missing': not (a and b),
        'author_missing': not (e['authors'] and r['authors']),
        'year_missing': ya is None or yb is None,
        'auto_author_signal': _auto_author_signal(e['raw_authors'], r['raw_authors'])
                              if e['auto_title'] and e['auto_title'] == r['auto_title']
                              and (ya is None or rule_year is None or abs(ya-rule_year) <= 2)
                              else None,
        'auto_title_exact_match': a == b if a and b else None,
        'auto_id_conflict': bool(rule_ids and ref_id not in rule_ids),
        'auto_multiple_ids': len(rule_ids or ()) > 1,
        'auto_id_match': ref_id in (rule_ids or ()),
        'auto_id_metadata_conflict': _id_metadata_conflict(e, r),
        'auto_id_full_author_conflict': (_id_full_author_conflict(e, r)
                                         if ref_id in (rule_ids or ()) else False),
        'auto_year_diff': abs(ya-rule_year) if ya is not None and rule_year is not None else None,
        'auto_ref_year_from_id': use_id_year,
        'auto_entry_year_missing': ya is None,
        'auto_author_pair_count': _auto_author_pair_count(e['raw_authors'], r['raw_authors']),
        'auto_first_author_compatible': _strong_first_author_match(
            e['raw_authors'], r['raw_authors']),
    }


def _relative_titles(rows):
    scores = sorted((r['title_similarity'] for r in rows if r['title_similarity'] is not None), reverse=True)
    ranks = {}
    for index, score in enumerate(scores, 1):
        ranks.setdefault(score, index)
    compact_best = max((r['title_compact_similarity'] for r in rows
                        if r['title_compact_similarity'] is not None), default=None)
    if len(ranks) > 1:
        mean = math.fsum(scores) / len(scores)
        std = math.sqrt(math.fsum((v - mean) ** 2 for v in scores) / len(scores))
    for row in rows:
        score, compact = row['title_similarity'], row['title_compact_similarity']
        row['candidate_count'] = len(rows)
        row['title_similarity_rank'] = ranks.get(score)
        row['title_similarity_gap_best'] = scores[0] - score if score is not None else None
        row['title_compact_gap_best'] = compact_best - compact if compact is not None else None
        row['title_similarity_margin'] = None
        if score is not None and len(scores) > 1:
            # Only the leader margin adds information beyond gap_best.
            row['title_similarity_margin'] = max(0.0, score - scores[1]) if score == scores[0] else 0.0
        row['title_similarity_z'] = (score - mean) / std if score is not None and len(ranks) > 1 else None


def _id(raw, where):
    result = normalize_arxiv_id(raw) if isinstance(raw, str) else None
    if result is None:
        raise ValueError(f'{where}: invalid arXiv ID {raw!r}')
    return result


def _check_schema(table, name):
    if not isinstance(table, pa.Table):
        raise TypeError(f'[{name}] expected pyarrow.Table')
    # Ignore metadata, but require the exact columns and Arrow types.
    expected = SCHEMAS[name]
    if table.schema.names != expected.names or any(table.schema.field(f.name).type != f.type for f in expected):
        raise ValueError(f'[{name}] incompatible schema: {table.schema}')


def _canonical_rows(table, name, paper):
    _check_schema(table, name)
    result = []
    for row in table.to_pylist():
        row['arxiv_id'] = _id(row['arxiv_id'], f'[{name}]')
        if row['arxiv_id'] != paper:
            raise ValueError(f'[{name}] expected {paper}, got {row["arxiv_id"]}')
        if name == 'references':
            row['ref_arxiv_id'] = _id(row['ref_arxiv_id'], '[references] candidate')
        result.append(row)
    return result


def _dedup_refs(rows):
    def present(v):
        if isinstance(v, str):
            return bool(v.strip())
        if isinstance(v, list):
            return any(present(x) for x in v)
        return v is not None
    fields = SCHEMAS['references'].names[2:]
    kept = {}
    for row in rows:
        key = row['ref_arxiv_id']
        old = kept.get(key)
        if old is not None:
            if any(present(old[f]) and present(row[f]) and old[f] != row[f] for f in fields):
                LOG.warning('[references] conflicting metadata: %s/%s', row['arxiv_id'], key)
            if sum(present(row[f]) for f in fields) <= sum(present(old[f]) for f in fields):
                continue
        kept[key] = row
    return [kept[k] for k in sorted(kept)]


def build_pair_batch(*, arxiv_id, bibtex, references, mask: MaskConfig | None = None) -> PairBatch:
    """For one publication: all m*n candidates, no labels, no mutation."""
    paper = _id(arxiv_id, '[arxiv_id]')
    _check_mask(mask)
    entries = _canonical_rows(bibtex, 'bibtex', paper)
    refs = _dedup_refs(_canonical_rows(references, 'references', paper))
    entries_table = make_table('bibtex', entries)
    validate_table('bibtex', entries_table)
    refs_table = make_table('references', refs)
    validate_table('references', refs_table)
    entries.sort(key=lambda e: e['citation_key'])
    queries = make_table('queries', [{'arxiv_id': paper, 'citation_key': e['citation_key']} for e in entries])
    prepared_refs = [(r['ref_arxiv_id'], _prepared(r['ref_title'], r['ref_authors'], extract_year(r['ref_submission_date']))) for r in refs]
    rows = []
    for e in entries:
        blocked = mask.fields if is_masked(paper, e['citation_key'], mask) else ()
        ids = extract_entry_arxiv_ids(e, masked_fields=blocked)
        rule_ids = extract_entry_arxiv_ids(e)
        prepared = _prepared(e['title'], e['authors'], _valid_year(e['year']))
        entry_rows = []
        for ref_id, r in prepared_refs:
            entry_rows.append({'arxiv_id': paper, 'citation_key': e['citation_key'], 'ref_arxiv_id': ref_id,
                         **_features(prepared, r, ids, ref_id, rule_ids)})
        _relative_titles(entry_rows)
        rows.extend(entry_rows)
    pairs = pa.Table.from_pylist(rows, schema=PAIR_SCHEMA) if rows else PAIR_SCHEMA.empty_table()
    validate_pairs(queries, refs_table, pairs)
    return PairBatch(queries, pairs)


def _read_bibtex(path, wanted):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    if path.is_file():
        parquet = pq.ParquetFile(path)
        schema = parquet.schema_arrow
        batches = parquet.iter_batches(batch_size=32768)
    else:
        files = sorted(path.rglob('*.parquet'))
        if not files:
            raise FileNotFoundError(f'No Parquet under {path}')
        dataset = ds.dataset([str(p) for p in files], format='parquet')
        for fragment in dataset.get_fragments():
            if not fragment.physical_schema.equals(SCHEMAS['bibtex'], check_metadata=False):
                raise ValueError(f'[bibtex] incompatible schema: {fragment.path}')
        schema = dataset.schema
        batches = dataset.to_batches(batch_size=32768)
    _check_schema(schema.empty_table(), 'bibtex')
    grouped = defaultdict(list)
    for batch in batches:
        for row in batch.to_pylist():
            a = _id(row['arxiv_id'], '[bibtex]')
            if a in wanted:
                row['arxiv_id'] = a
                grouped[a].append(row)
    return grouped


def _group(table, wanted, name):
    grouped = defaultdict(list)
    # Normalize the citing ID before selecting so versioned IDs cannot be lost.
    for batch in table.to_batches(max_chunksize=32768):
        for row in batch.to_pylist():
            a = _id(row['arxiv_id'], f'[{name}]')
            if a != row['arxiv_id']:
                raise ValueError(f'[{name}] noncanonical catalog ID: {row["arxiv_id"]}')
            if a in wanted:
                grouped[a].append(row)
    return grouped


def _prepare_paper(a, bib, grouped, status, mask):
    from .labels import _rule_matches

    entries = make_table('bibtex', bib[a])
    refs = make_table('references', grouped['references'][a])
    validate_table('references', refs)
    if any(_id(r['ref_arxiv_id'], '[references]') != r['ref_arxiv_id'] for r in grouped['references'][a]):
        raise ValueError(f'[references] {a}: noncanonical candidate ID in catalog')
    if status['candidate_count'] != refs.num_rows:
        raise ValueError(f'[crawl_status] {a}: candidate_count differs from references')
    batch = build_pair_batch(arxiv_id=a, bibtex=entries, references=refs, mask=mask)
    keys = {r['citation_key'] for r in grouped['queries'][a]}
    actual = set(batch.queries['citation_key'].to_pylist())
    if keys != actual:
        raise ValueError(f'[queries] {a}: catalog/BibTeX mismatch; check M2 snapshot')
    if batch.pairs.num_rows != entries.num_rows * refs.num_rows:
        raise ValueError(f'[pairs] {a}: incorrect m*n')
    matched = sum(1 for _ in _rule_matches(batch.pairs, {a}, 0.95))
    return batch.pairs, matched


def prepare_pairs(*, catalog_dir, bibtex_path, publication_ids, output_dir, mask=None) -> Path:
    """Write pairs.parquet + pairing_report.csv to a new directory.

    Per-paper validation enforces the complete m*n product. Failed/empty papers
    remain visible in the report; only eligible rows may be used for labeling.
    """
    _check_mask(mask)
    if isinstance(publication_ids, (str, bytes, Path)):
        raise TypeError('publication_ids must be an iterable of IDs, not a filename')
    ids = [_id(a, '[publication_ids]') for a in publication_ids]
    if len(ids) != len(set(ids)):
        raise ValueError('[publication_ids] duplicate normalized IDs')
    ids.sort()
    wanted = set(ids)
    catalog = Path(catalog_dir).resolve()
    out = Path(output_dir).resolve()
    for source in (catalog, Path(bibtex_path).resolve()):
        if out == source or source in out.parents or out in source.parents:
            raise ValueError(f'output_dir overlaps input: {source}')
    if out.exists():
        raise FileExistsError(out)
    grouped = {}
    for name in ('papers', 'references', 'queries', 'crawl_status'):
        table = pq.read_table(catalog / f'{name}.parquet')
        validate_table(name, table)
        grouped[name] = _group(table, wanted, name)
    for name in ('papers', 'crawl_status'):
        missing = wanted - grouped[name].keys()
        if missing:
            raise ValueError(f'[{name}] selected IDs absent: {sorted(missing)[:20]}')
    bib = _read_bibtex(bibtex_path, wanted)
    report = []
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.pairs-', dir=out.parent) as tmp:
        stage = Path(tmp) / 'output'
        stage.mkdir()
        with pq.ParquetWriter(stage / 'pairs.parquet', PAIR_SCHEMA, compression='zstd') as writer:
            for a in ids:
                status = grouped['crawl_status'][a][0]
                row = dict(arxiv_id=a, crawl_status=status['status'], bibtex_count=len(bib[a]),
                           candidate_count=len(grouped['references'][a]), pair_count=0,
                           rule_matched_entries=0, eligible=False)
                try:
                    pairs, matched = _prepare_paper(a, bib, grouped, status, mask)
                except ValueError as exc:
                    report.append(dict(row, reason=f"error:{str(exc)[:200]}"))
                    continue
                if len(pairs):
                    writer.write_table(pairs)
                reasons = []
                if status['status'] not in {'ok', 'empty'}:
                    reasons.append('unusable_crawl')
                if not row['bibtex_count']:
                    reasons.append('no_bibtex')
                if not row['candidate_count']:
                    reasons.append('no_candidates')
                report.append(dict(row, pair_count=len(pairs), rule_matched_entries=matched,
                                   eligible=not reasons, reason=';'.join(reasons)))
        columns = ['arxiv_id', 'crawl_status', 'bibtex_count', 'candidate_count', 'pair_count', 'rule_matched_entries', 'eligible', 'reason']
        with (stage / 'pairing_report.csv').open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=columns)
            w.writeheader()
            w.writerows(report)
        if out.exists():
            raise FileExistsError(out)
        stage.rename(out)
    return out
