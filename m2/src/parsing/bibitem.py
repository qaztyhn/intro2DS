r"""Parse classic LaTeX bibliographies written as \bibitem blocks."""

from __future__ import annotations

import re
from datetime import date as calendar_date

from .bibliography_fields import (
    _BIB_SPACING, _COMMA, _DOI, _EMPH, _INITIALS, _REPEATED_AUTHOR,
    _authors_from_bibitem, _bibitem_author_text, _single_macro_block,
    _split_depth0, _unwrap_links, clean_text,
)
from .bibtex import _read_braced, _skip_ws
from .contracts import BibEntry

_COMMENT = re.compile(r"(?<!\\)%[^\n]*")
_URL_ARG = re.compile(r"\\(?:url|href)\s*\{[^{}]*\}")
_BIBITEM_CMD = re.compile(r"\\bibitem(?![A-Za-z])")
_END_BIB = re.compile(r"\\end\s*\{thebibliography\}")
_BIB_CONTEXT = re.compile(r"\\(?:begin|end)\s*\{thebibliography\}")
_REPEATED_PREFIX = re.compile(r"^\s*(?:-{3,}|[\u2013\u2014]{1,3}|\\(?:bysame|BIBdash)(?![A-Za-z@])(?:\s*\{\s*\})?)")
_NEWBLOCK = re.compile(r"\\newblock\b")
_URL = re.compile(r"\\(?:url|href)\s*\{([^{}]*)\}|(https?://[^\s{}\\]+)")
_ARXIV = re.compile(
    r"arXiv\s*:\s*(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})", re.I
)
_YEAR = re.compile(r"(?<![\d.])(?:19|20)\d{2}(?!\d|\.\d)")
_PAGES = re.compile(
    r"\b(?:pp?\.\s*|pp?\s+|pages?\s+)~?\s*\d+(?:\s*(?:-{1,3}|\u2013|\u2014)\s*\d+)?"
    r"|(?<![\d.])\d{1,6}\s*(?:-{1,3}|\u2013|\u2014)\s*\d{1,6}"
    r"(?!\d|\s*[-\u2013\u2014]\s*\d)",
    re.I,
)
_VENUE_HINT = re.compile(
    r"^\s*in\b|\b(?:conference|workshop|symposium|congress|meeting|colloquium)\b",
    re.I,
)


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _strip_comments(text: str) -> str:
    """Remove LaTeX comments but keep '%' inside \\url{...} / \\href{...}."""
    saved: list[str] = []

    def protect(m: re.Match) -> str:
        saved.append(m.group(0))
        return f"\x00{len(saved) - 1}\x00"

    text = _COMMENT.sub("", _URL_ARG.sub(protect, text))
    return re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m.group(1))], text)


def _venue_text(block: str) -> str:
    m = _EMPH.search(block)
    text = m.group(1) if m else block
    return re.sub(r"^\s*in\b\s*:?\s*", "", text, flags=re.I).strip()


def _bibitem_venue(block: str) -> str:
    """Keep a venue name, excluding recognizable volume/pages/year suffixes."""
    grouped = re.match(r'\s*(?:in\s+)?\{\s*\\em\s+', block, re.I)
    if grouped:
        try:
            inner, end = _read_braced(block, block.index('{'))
            tail = block[end:]
            if re.match(r'\s*(?:,\s*\d+\s*)?\((?:19|20)\d{2}\)', tail):
                name = clean_text(re.sub(r'^\s*\\em\s+', '', inner)).replace(r'\/', '').strip()
                name = re.sub(r'\s+abs/\d{4}\.\d{4,5}(?:v\d+)?$', '', name)
                if not _VENUE_HINT.search(name):
                    name = re.sub(r'\s+\d+$', '', name)
                return name.rstrip(' ,;')
        except ValueError:
            pass
    text = clean_text(_venue_text(block))
    if re.fullmatch(r'https?://\S+\.?', text, flags=re.I):
        return ''  # A repository link is not a journal name.
    suffix = re.search(r',\s*(?:(?:vol(?:ume)?|no|pp?|pages?)\.?\s|'
                       r'\d+\s*(?:\([^)]{0,40}\))?\s*[:;,]|(?:19|20)\d{2}\b)', text, re.I)
    if suffix:
        text = text[:suffix.start()]
    if (re.match(r'\s*\{\\em\s', block)
            and re.search(r'\}\s*,\s*\d+\s*\(((?:19|20)\d{2})\)', block)):
        # The explicit outer issue/date identifies the trailing number inside
        # this old-style journal group as its volume, not part of the name.
        text = re.sub(r'\s+\d+$', '', text)
    return text.rstrip(' ,;')


_QUOTED_TITLE = re.compile(
    r"(?:``|\u201c|(?<!\\)\")(.+?)(?:''|\u201d|(?<!\\)\")", re.S)


def _quoted_title_fields(body: str) -> dict[str, str] | None:
    """High-precision split for 'Authors, ``Title,'' \\emph{Venue}, year' styles."""
    m = _QUOTED_TITLE.search(body)
    if not m:
        return None
    title = _collapse(m.group(1)).strip(" ,.;")
    author = _collapse(body[:m.start()]).strip(" ,;:")
    if len(title) < 5 or len(title) > 300 or len(author) < 2:
        return None
    out = {"title": title, "author": author}
    after = body[m.end():]
    em = _EMPH.search(after)
    if em:
        venue = _collapse(em.group(1))
        if re.search(r"\bin\s*:?\s*$", after[:em.start()], re.I) or _VENUE_HINT.search(venue):
            out["booktitle"] = _bibitem_venue(venue)
        else:
            out["journal"] = _bibitem_venue(venue)
    return out


def _emphasized_title_fields(body: str) -> dict[str, str] | None:
    """Read the narrow 'initialled authors, emph{{title}}, emph{venue}' style.

    Double braces, comma separation and recognizable personal-name initials are
    required so an emphasized journal after prose is not reclassified as title.
    """
    match = re.search(r'\\emph\s*(?=\{)', body)
    if match is None:
        return None
    prefix = body[:match.start()].strip()
    if not prefix.endswith(','):
        return None
    author = prefix[:-1].strip()
    if not _usable_explicit_bibitem_author(author):
        return None
    names = _authors_from_bibitem(author)
    if not all(re.search(r'(?<![A-Za-z])[A-Z]\.', name) and len(name.split()) >= 2 for name in names):
        return None
    try:
        inner, end = _read_braced(body, match.end())
        inner = inner.strip()
        if not inner.startswith('{'):
            return None
        title, title_end = _read_braced(inner, 0)
        if inner[title_end:].strip() or not 5 <= len(title) <= 1000:
            return None
    except ValueError:
        return None
    after = _unwrap_links(body[end:])
    if not after.lstrip().startswith(','):
        return None
    venue = _EMPH.search(after)
    if venue is None:
        return None
    out = {'author': author, 'title': _collapse(title)}
    venue_name = _bibitem_venue(venue.group())
    if not venue_name:
        return None
    if re.search(r'\bin\s*:?\s*$', after[:venue.start()], re.I) or _VENUE_HINT.search(venue_name):
        out['booktitle'] = venue_name
    else:
        out['journal'] = venue_name
    return out


def _emphasized_venue_year(body: str) -> str | None:
    """Read the explicit venue date even when the author is a collaboration.

    The format must contain a balanced double-braced title, a separate
    emphasized venue, then optional bold volume followed by (publication year).
    No person/corporation name is inferred from the prefix.
    """
    first = re.search(r'\\emph\s*(?=\{)', body)
    if first is None:
        return None
    try:
        title, end = _read_braced(body, first.end())
        title = title.strip()
        if not title.startswith('{'):
            return None
        _, title_end = _read_braced(title, 0)
        if title[title_end:].strip():
            return None
    except ValueError:
        return None
    after = _unwrap_links(body[end:])
    venue = _EMPH.search(after)
    if venue is None:
        return None
    date = re.match(r'\s*(?:\{\\bfseries\s+\d+\}\s*)?\(((?:19|20)\d{2})\)', after[venue.end():])
    return date[1] if date else None


def _emphasized_first_block_fields(block: str) -> dict[str, str] | None:
    """Read initialled authors plus an emphasized title before continuation.

    The suffix must contain only punctuation/numbers (book publication details),
    so a journal embedded after unknown prose is not mistaken for a title.
    """
    match = re.search(r'\\emph\s*(?=\{)', block)
    if match is None:
        return None
    prefix = block[:match.start()].strip()
    if not prefix.endswith(','):
        return None
    author = prefix[:-1].strip()
    if not _usable_explicit_bibitem_author(author):
        return None
    names = _authors_from_bibitem(author)
    if not all(re.search(r'(?<![A-Za-z])[A-Z]\.', name) and len(name.split()) >= 2 for name in names):
        return None
    try:
        title, end = _read_braced(block, match.end())
    except ValueError:
        return None
    if not title.strip() or len(title) > 1000 or not re.fullmatch(r'[\s\d,.;]*', block[end:]):
        return None
    return {'title': _collapse(title), 'author': author}


_DATE_SUFFIX = (r'(?:[a-z]|\{?\\natexlab\s*(?:\{[a-z]\}|[a-z])\}?)?')
_AUTHOR_BLOCK_DATE = re.compile(r'\.\s*(?P<year>(?:19|20)\d{2})' + _DATE_SUFFIX + r'[.,]?\s*$', re.I)
_TITLE_BLOCK_DATE = re.compile(
    r',\s*(?:(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|'
    r'Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s*)?'
    r'(?P<year>(?:19|20)\d{2})' + _DATE_SUFFIX + r'[.,]?\s*$', re.I)
_NUMERIC_TITLE_DATE = re.compile(r',\s*(?:0?[1-9]|1[0-2])\s+(?P<year>(?:19|20)\d{2})'
                                  + _DATE_SUFFIX + r'[.,]?\s*$', re.I)
_TITLE_VOLUME = re.compile(r',\s*(?:volume|vol\.)\s*~?\s*(?P<volume>\d+)'
                           r'(?:\s+of\s+(?P<series>.+?))?[.]?\s*$', re.I)
_TITLE_PAGES = re.compile(r',\s*(?:pages?|pp?\.)\s+(?P<pages>\d{1,6}\s*(?:-{1,3}|[\u2013\u2014])\s*\d{1,6})[.]?\s*$', re.I)


def _label_publication_year(label: str | None) -> str | None:
    """Read author-year label syntax, never an arbitrary number in a label."""
    if not label:
        return None
    marker = re.search(r'\\citeauthoryear(?![A-Za-z@])', label)
    if marker:
        values, pos = [], marker.end()
        for _ in range(3):
            pos = _skip_ws(label, pos)
            if pos >= len(label) or label[pos] != '{':
                break
            try:
                value, pos = _read_braced(label, pos)
            except ValueError:
                return None
            values.append(value)
        if len(values) in (2, 3):
            date = re.fullmatch(r'((?:19|20)\d{2})' + _DATE_SUFFIX, values[-1].strip(), re.I)
            if date:
                return date[1]
    years = []
    pattern = re.compile(r'\(((?:19|20)\d{2})' + _DATE_SUFFIX + r'\)', re.I)
    for match in pattern.finditer(label):
        if any(c.isalpha() for c in clean_text(label[:match.start()])):
            years.append(match[1])
    return years[0] if years and len(set(years)) == 1 else None


def _explicit_bibinfo_fields(body: str) -> tuple[dict[str, str], list[str]] | None:
    """Read REVTeX's labeled fields without inferring absent title or dates.

    A note is consumed as one bounded group, so nested values or erratum years
    inside it cannot override the reference's explicit publication year.
    """
    marker = re.compile(r'\\bibinfo(?![A-Za-z@])')
    if marker.search(body) is None:
        return None
    fields, warnings, authors, pos = {}, [], [], 0
    author_spans = []
    for container in re.finditer(r'\\bibfield(?![A-Za-z@])', body):
        try:
            kind, end = _read_braced(body, _skip_ws(body, container.end()))
            start = _skip_ws(body, end)
            _, end = _read_braced(body, start)
            if kind.strip().lower() == 'author':
                author_spans.append((start, end))
        except ValueError:
            continue
    supported = {'title', 'year', 'journal', 'booktitle', 'doi', 'url', 'note',
                 'pages', 'volume', 'number', 'publisher', 'edition', 'eprint', 'collaboration',
                 'organization', 'date', 'howpublished', 'address', 'series', 'type',
                 'institution', 'school', 'isbn', 'issn', 'chapter', 'editor', 'numpages', 'eid'}
    while match := marker.search(body, pos):
        try:
            start = _skip_ws(body, match.end())
            if start >= len(body) or body[start] != '{':
                raise ValueError('missing field group')
            name, end = _read_braced(body, start)
            start = _skip_ws(body, end)
            if start >= len(body) or body[start] != '{':
                raise ValueError('missing value group')
            value, pos = _read_braced(body, start)
        except ValueError as exc:
            warnings.append(f'BIBITEM_BIBINFO_MALFORMED: {exc}')
            pos = match.end()
            continue
        name = name.strip().lower()
        if name == 'articleno':
            name = 'eid'  # REVTeX article number; do not discard it.
        if name == 'author' or (name == 'person' and any(start <= match.start() < end for start, end in author_spans)):
            authors.append(value)
            continue
        if name not in supported:
            warnings.append(f'BIBITEM_BIBINFO_UNSUPPORTED_FIELD: {name}')
            continue
        if name in fields and fields[name] != value:
            warnings.append(f'BIBITEM_BIBINFO_CONFLICT field={name}: first kept')
            continue
        fields[name] = value
    if authors:
        fields['author'] = ' and '.join(authors)
    if fields.get('date'):
        source_date = fields.pop('date').strip()
        fields['date_raw'] = source_date
        date_year = None
        if re.fullmatch(r'\d{4}', source_date) and int(source_date) > 0:
            date_year = int(source_date)
        elif re.fullmatch(r'\d{4}-\d{2}-\d{2}', source_date):
            try:
                date_year = calendar_date.fromisoformat(source_date).year
            except ValueError:
                warnings.append('BIBITEM_BIBINFO_DATE_UNRESOLVED: invalid ISO date')
        elif re.search(r'\d{4}', source_date):
            warnings.append('BIBITEM_BIBINFO_DATE_UNRESOLVED: unsupported date syntax')
        if date_year is not None:
            fields['date'] = source_date
            if not fields.get('year'):
                fields['year'] = date_year
    fields['parse_mode'] = 'bibinfo_fields'
    if fields.get('year'):
        fields['year_source'] = 'explicit_bibinfo'
    return fields, warnings


def _validated_author_year_prefix(body: str, year: str) -> tuple[str, str] | None:
    """Read an explicit surname/initial-pair list ending at its label date.

    Every pair must validate; this does not recover full names from initials or
    interpret a free-form prose prefix as people.
    """
    date = re.search(r'(?<![\d.])' + re.escape(year) + _DATE_SUFFIX + r'(?=\s*[,.;])', body)
    if date is None:
        return None
    raw = body[:date.start()].strip()
    cleaned, unknown = _bibitem_author_text(raw)
    if unknown:
        return None
    parts = _split_depth0(cleaned, _COMMA)
    truncated = bool(parts and re.fullmatch(r'et\s*al\.?', clean_text(parts[-1]), re.I))
    if truncated:
        parts.pop()
    if not parts or len(parts) % 2:
        return None
    people = []
    for idx in range(0, len(parts), 2):
        family = re.sub(r'^(?:and\s+|&\s*)', '', clean_text(parts[idx]), flags=re.I)
        initials = clean_text(parts[idx + 1])
        if (not family or any(c.isdigit() for c in family)
                or not any(c.isalpha() for c in family) or not _INITIALS.fullmatch(initials)):
            return None
        people.append(initials + ' ' + family)
    if truncated:
        people.append('et al.')
    return ' and '.join(people), raw


def _bibitem_fields(body: str, label: str | None) -> dict[str, str]:
    fields: dict[str, str] = {"raw": _collapse(body)}
    # These style switches change spacing, not author/reference identity. Keep
    # the untouched body above for provenance; parse only the cleaned copy.
    body = _BIB_SPACING.sub('', body)
    if label is not None:
        fields["label"] = _collapse(label)

    m = _DOI.search(body)
    if m:
        fields["doi"] = m.group(0).rstrip(".)")
    m = _URL.search(body)
    if m:
        url = m.group(1) or m.group(2)
        if url:
            fields["url"] = url.rstrip(".,;)")
    m = _ARXIV.search(body)
    if m:
        fields["eprint"] = m.group(1)

    # Year: last 4-digit year outside URLs / DOIs / arXiv ids / page ranges.
    cleaned = _ARXIV.sub(" ", _DOI.sub(" ", _URL.sub(" ", body)))
    cleaned = _PAGES.sub(" ", cleaned)
    years = _YEAR.findall(cleaned)
    if years:
        fields["year"] = years[-1]
    label_year = _label_publication_year(label)
    if label_year:
        fields['year'] = label_year
        fields['year_source'] = 'author_year_label'

    explicit = _explicit_bibinfo_fields(body)
    if explicit is not None:
        parsed, issues = explicit
        if not label_year:
            fields.pop('year', None)  # an absent explicit year is not the note's year
        fields.update(parsed)
        if issues:
            fields['bibinfo_parse_warnings'] = issues
        return fields

    blocks = [_collapse(b) for b in _NEWBLOCK.split(body)]
    blocks = [b for b in blocks if b]
    if len(blocks) >= 2:
        quote_only = _QUOTED_TITLE.match(blocks[0])
        if quote_only and re.fullmatch(r'\s*,?\s*((?:19|20)\d{2})[.,]?\s*', blocks[0][quote_only.end():]):
            fields['title'] = _collapse(quote_only[1]).strip(' ,.;')
            fields['parse_mode'] = 'quoted_title_only_first_block'
            first_years = _YEAR.findall(blocks[0][quote_only.end():])
            fields['year'] = first_years[-1]
            fields['year_source'] = 'first_block_bibliography_date'
            fields['continuation_raw'] = ' '.join(blocks[1:])
            return fields
        quoted_first = _quoted_title_fields(blocks[0])
        if quoted_first and _usable_explicit_bibitem_author(quoted_first['author']):
            fields.update(quoted_first)
            fields['parse_mode'] = 'quoted_first_block'
            # Received/accepted years and notes in subsequent newblocks are
            # not publication dates of this already complete reference block.
            first = _ARXIV.sub(' ', _DOI.sub(' ', _URL.sub(' ', blocks[0])))
            first_years = _YEAR.findall(_PAGES.sub(' ', first))
            if first_years:
                fields['year'] = first_years[-1]
                fields['year_source'] = 'first_block_bibliography_date'
            elif not label_year:
                fields.pop('year', None)
            fields['continuation_raw'] = ' '.join(blocks[1:])
            return fields
        emphasized_first = _emphasized_first_block_fields(blocks[0])
        if emphasized_first:
            fields.update(emphasized_first)
            fields['parse_mode'] = 'emphasized_first_block'
            fields['continuation_raw'] = ' '.join(blocks[1:])
            return fields
        if len(blocks) == 2 and re.match(r'In\s*\\(?:emph|textit)(?![A-Za-z@])', blocks[1], re.I):
            # No separate title/author block can be identified in this layout;
            # do not mistake the whole work title for a list of people.
            fields['parse_mode'] = 'raw_only'
            return fields
        macro = _single_macro_block(_unwrap_links(blocks[1]))
        if macro and macro[0] not in ('emph', 'textit', 'textbf'):
            fields['parse_mode'] = 'raw_only'
            fields['omitted_title_identifier'] = macro[0]
            if macro[0].casefold() == 'doarxiv' and re.fullmatch(r'\d{4}\.\d{4,5}(?:v\d+)?', macro[1]):
                fields['eprint'] = macro[1]
            elif macro[0] == 'path' and _DOI.search(macro[1]):
                pass  # DOI was already extracted from the literal source above
            elif macro[0] not in ('url', 'dodoi'):
                fields['bibinfo_parse_warnings'] = [f'BIBITEM_TITLE_MACRO_UNSUPPORTED: {macro[0]}']
            return fields
        fields["parse_mode"] = "newblock"
        author_date = _AUTHOR_BLOCK_DATE.search(blocks[0])
        if author_date:
            fields['year'] = author_date['year']
            fields['year_source'] = 'newblock_author_date'
        elif len(blocks) >= 3:
            # Prefer a bibliographic venue date to a year in the title or an
            # arXiv display identifier elsewhere in the entry.
            venue_block = _ARXIV.sub(' ', _DOI.sub(' ', _URL.sub(' ', blocks[2])))
            venue_block = _PAGES.sub(' ', venue_block)
            parenthesized = re.search(r'\(((?:19|20)\d{2})\)', venue_block)
            venue_years = _YEAR.findall(venue_block)
            if parenthesized or venue_years:
                fields['year'] = parenthesized[1] if parenthesized else venue_years[-1]
                fields['year_source'] = 'newblock_venue_date'
        fields["author"] = blocks[0]
        if fields.get('year'):
            author_without_year, removed_year = re.subn(r'(?<=[\s.])' + re.escape(fields['year'])
                                                        + _DATE_SUFFIX + r'[.,]?\s*$', '', fields['author'])
            author_without_year = author_without_year.rstrip()
            if removed_year and author_without_year:
                fields['author_raw'] = fields['author']
                fields['author'] = author_without_year
        fields["title"] = blocks[1]
        title_pages = _TITLE_PAGES.search(fields['title'])
        if title_pages and fields['title'][:title_pages.start()].strip():
            fields['title_raw'] = fields['title']
            fields['title_pages_raw'] = fields['title'][title_pages.start():]
            fields['pages'] = title_pages['pages']
            fields['title'] = fields['title'][:title_pages.start()].rstrip()
        title_volume = _TITLE_VOLUME.search(fields['title'])
        if title_volume and fields['title'][:title_volume.start()].strip():
            fields['title_raw'] = fields['title']
            fields['title_volume_raw'] = fields['title'][title_volume.start():]
            fields['volume'] = title_volume['volume']
            if title_volume['series']:
                fields['series'] = title_volume['series'].rstrip(' .')
            fields['title'] = fields['title'][:title_volume.start()].rstrip()
        title_date = _TITLE_BLOCK_DATE.search(fields['title']) or _NUMERIC_TITLE_DATE.search(fields['title'])
        if title_date and title_date['year'] == fields.get('year'):
            title_without_date = fields['title'][:title_date.start()].rstrip()
            if title_without_date:
                fields.setdefault('title_raw', fields['title'])
                fields['title_date_raw'] = fields['title'][title_date.start():]
                fields['title'] = title_without_date
        if len(blocks) >= 3:
            if _VENUE_HINT.search(blocks[2]):
                fields["booktitle"] = _bibitem_venue(blocks[2])
            else:
                fields["journal"] = _bibitem_venue(blocks[2])
    else:
        quoted = _quoted_title_fields(body)
        if quoted:
            fields.update(quoted)
            fields["parse_mode"] = "quoted"
        else:
            emphasized = _emphasized_title_fields(body)
            if emphasized:
                fields.update(emphasized)
                fields['parse_mode'] = 'emphasized_title'
            else:
                fields["parse_mode"] = "raw_only"
    if fields['parse_mode'] == 'raw_only' and label_year:
        explicit_authors = _validated_author_year_prefix(body, label_year)
        if explicit_authors:
            fields['author'], fields['author_raw'] = explicit_authors
            fields['author_source'] = 'validated_author_year_prefix'
    if fields['parse_mode'] == 'raw_only' and not fields.get('year_source'):
        venue_year = _emphasized_venue_year(body)
        if venue_year:
            fields['year'] = venue_year
            fields['year_source'] = 'emphasized_venue_date'
        elif len(set(years)) > 1:
            fields.pop('year', None)
            fields['year_raw'] = ' | '.join(dict.fromkeys(years))
            fields['bibinfo_parse_warnings'] = ['BIBITEM_YEAR_UNRESOLVED: multiple unscoped year-like numbers']
    return fields


def _usable_explicit_bibitem_author(author: str) -> bool:
    """Exclude unresolved macros, broken groups and non-name placeholders."""
    author, unknown = _bibitem_author_text(author)
    if unknown or _REPEATED_AUTHOR.fullmatch(author):
        return False
    try:
        _, end = _read_braced('{' + author + '}', 0)
        if end != len(author) + 2:
            return False
    except ValueError:
        return False
    names = _authors_from_bibitem(author)
    return bool(names) and all(any(c.isalpha() for c in name) for name in names)


def _read_label(text: str, i: int) -> tuple[str, int] | None:
    """text[i] == '['. Label ends at the first ']' outside any braces."""
    depth, j, n = 0, i + 1, len(text)
    while j < n:
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                return None
        elif c == "]" and depth == 0:
            return text[i + 1:j], j + 1
        j += 1
    return None


def _bibitem_head(text: str, m: re.Match) -> tuple[str | None, str, int] | None:
    """Parse the optional [label] and the {key} after \\bibitem."""
    i = _skip_ws(text, m.end())
    label = None
    if i < len(text) and text[i] == "[":
        got = _read_label(text, i)
        if got is None:
            return None
        label, i = got
        i = _skip_ws(text, i)
    if i >= len(text) or text[i] != "{":
        return None
    try:
        key, i = _read_braced(text, i)
    except ValueError:
        return None
    return label, key.strip(), i


def parse_bibitems(text: str) -> tuple[list[BibEntry], list[str]]:
    """Parse \\bibitem entries from thebibliography / .bbl text."""
    text = _strip_comments(text)
    heads: list[tuple[int, int, str | None, str]] = []
    warnings: list[str] = []
    malformed_heads = []
    for m in _BIBITEM_CMD.finditer(text):
        head = _bibitem_head(text, m)
        if head is None:
            warnings.append(f"BIBITEM_MALFORMED: malformed \\bibitem at offset {m.start()}; skipped")
            malformed_heads.append(m.start())
            continue
        label, key, body_start = head
        heads.append((m.start(), body_start, label, key))

    entries: list[BibEntry] = []
    previous_author = None
    previous_explicit_key = None
    previous_start = 0
    for idx, (head_start, body_start, label, key) in enumerate(heads):
        if (_BIB_CONTEXT.search(text[previous_start:head_start])
                or any(previous_start <= offset < head_start for offset in malformed_heads)):
            previous_author = previous_explicit_key = None
        end = heads[idx + 1][0] if idx + 1 < len(heads) else len(text)
        body = text[body_start:end]
        stop = _END_BIB.search(body)
        if stop:
            body = body[:stop.start()]
        if not key:
            warnings.append(f"BIBITEM_KEY_EMPTY: \\bibitem #{idx + 1} has an empty key; skipped")
            previous_author = previous_explicit_key = None
            previous_start = body_start
            continue
        fields = _bibitem_fields(body, label)
        warnings.extend(f'{message} key={key}' for message in fields.pop('bibinfo_parse_warnings', []))
        author = fields.get('author', '')
        if not author:
            repeated = _REPEATED_PREFIX.match(_BIB_SPACING.sub('', body))
            if repeated:
                author = repeated.group()
        if _REPEATED_AUTHOR.fullmatch(author):
            if previous_author:
                fields['author'] = previous_author
                fields['author_repeated_from'] = previous_explicit_key
            else:
                fields.pop('author', None)
                warnings.append(f'BIBITEM_REPEATED_AUTHOR_UNRESOLVED key={key}: no preceding explicit author in bibliography')
        else:
            cleaned_author, unknown = _bibitem_author_text(author)
            if unknown:
                warnings.append(f'BIBITEM_AUTHOR_MACRO_UNSUPPORTED key={key}: ' + ', '.join(unknown))
            elif len(_split_depth0(cleaned_author, re.compile(';'))) > 1 and not _authors_from_bibitem(cleaned_author):
                warnings.append(f'BIBITEM_AUTHOR_STYLE_UNSUPPORTED key={key}: malformed semicolon name list')
            if author:
                fields['author'] = cleaned_author
            if _usable_explicit_bibitem_author(cleaned_author):
                previous_author, previous_explicit_key = cleaned_author, key
            else:
                previous_author = previous_explicit_key = None
        entries.append(BibEntry(original_key=key, entry_type="misc",
                                fields=fields))
        previous_start = body_start
    return entries, warnings
