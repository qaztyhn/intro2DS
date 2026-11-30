"""Normalize bibliography fields and the LaTeX text used to construct them."""

from __future__ import annotations

import re
import unicodedata

from .bibtex import _read_braced, _skip_ws
from .contracts import BibEntry

_BIB_SPACING = re.compile(r"\\(?:BIBentryALTinterwordspacing|BIBentrySTDinterwordspacing|BIBdecl)(?![A-Za-z@])")
_AUTHOR_WRAPPER = re.compile(r"\\(?:bibfnamefont|bibnamefont|citenamefont)(?![A-Za-z@])")
_REPEATED_AUTHOR = re.compile(r"^\s*(?:-{3,}|[\u2013\u2014]{1,3}|\\(?:bysame|BIBdash)(?![A-Za-z@])(?:\s*\{\s*\})?)\s*[.,;:]*\s*$")
_DOI = re.compile(r"10\.\d{4,9}/[^\s,;{}\]\"<>]+")


def _unwrap_links(text: str) -> str:
    """Render visible href/hyperlink labels without interpreting arbitrary TeX."""
    if '\\href' not in text and '\\hyperlink' not in text:
        return text
    output, pos = [], 0
    for match in re.finditer(r'\\(?:href|hyperlink)(?![A-Za-z@])', text):
        if match.start() < pos:
            continue
        start = _skip_ws(text, match.end())
        if start >= len(text) or text[start] != '{':
            continue
        try:
            _, end = _read_braced(text, start)
            label_start = _skip_ws(text, end)
            if label_start >= len(text) or text[label_start] != '{':
                continue
            label, end = _read_braced(text, label_start)
        except ValueError:
            continue
        output.extend((text[pos:match.start()], label))
        pos = end
    output.append(text[pos:])
    return ''.join(output)


def _single_macro_block(block: str) -> tuple[str, str] | None:
    """Recognize a whole one-argument macro block, not prose containing one."""
    match = re.match(r'\s*\\([A-Za-z@]+)\s*(?=\{)', block)
    if match is None:
        return None
    try:
        value, end = _read_braced(block, match.end())
    except ValueError:
        return None
    if block[end:].strip(' \t\r\n.,;'):
        return None
    return match[1], value


def _bibitem_author_text(author: str) -> tuple[str, list[str]]:
    """Unwrap only known author formatting, preserving unknown macro literals."""
    author = _BIB_SPACING.sub('', author)
    smallcaps = re.match(r'\s*\{\s*\\(?:sc|scshape)\s+', author)
    if smallcaps:
        try:
            wrapped, end = _read_braced(author, author.index('{'))
            if not author[end:].strip(' .\t\r\n'):
                unwrapped = re.sub(r'^\s*\\(?:sc|scshape)\s+', '', wrapped)
                pieces = _split_depth0(unwrapped, _COMMA)
                valid = bool(pieces) and len(pieces) % 2 == 0
                for idx in range(0, len(pieces) - 1, 2):
                    family = re.sub(r'^and\s+', '', clean_text(pieces[idx]), flags=re.I)
                    valid = valid and any(c.isalpha() for c in family) and bool(_INITIALS.fullmatch(clean_text(pieces[idx + 1])))
                if valid:
                    author = unwrapped
        except ValueError:
            pass
    author = _AUTHOR_WRAPPER.sub('', author)
    author = re.sub(r'\\bfseries(?![A-Za-z@])\s*', '', author)
    author = re.sub(r'\\textquoteright(?![A-Za-z@])(?:\{\})?', "'", author)
    def same_literal_letter(match):
        math, text = match['math'].strip(), match['text'].strip().lstrip('~').strip()
        if math == r'\imath' and re.fullmatch(r'\\i(?:\{\})?', text):
            return r'\i{}'
        boxed = _single_macro_block(math)
        if boxed and boxed[0] == 'mbox' and re.fullmatch(r'\\c\s*\{[A-Za-z]\}', text):
            if clean_text(boxed[1]) == clean_text(text):
                return text
        breve = re.fullmatch(r'\\breve\s*\{([A-Za-z])\}', math)
        if breve and (len(text) == 1 or re.fullmatch(r'\\u\s*\{[A-Za-z]\}', text)):
            literal = unicodedata.normalize('NFC', breve[1] + '\u0306')
            if literal == clean_text(text):
                return text
        return match.group()
    author = re.sub(r'\\ifmmode(?P<math>.*?)\\else(?P<text>.*?)\\fi(?:\{\})?',
                    same_literal_letter, author, flags=re.S)
    author = re.sub(r'\\(?:\s|[,;!])', ' ', author)
    author = re.sub(r'\\biband(?![A-Za-z@])', ' and ', author)
    pos = 0
    marker = re.compile(r'\\bibinfo(?![A-Za-z@])')
    while match := marker.search(author, pos):
        try:
            field_start = _skip_ws(author, match.end())
            if field_start >= len(author) or author[field_start] != '{':
                break
            field, end = _read_braced(author, field_start)
            payload_start = _skip_ws(author, end)
            if payload_start >= len(author) or author[payload_start] != '{':
                break
            payload, end = _read_braced(author, payload_start)
            if field.strip().lower() not in ('author', 'editor'):
                pos = end
                continue
            author = author[:match.start()] + payload + author[end:]
            pos = match.start()
        except ValueError:
            break
    plain = clean_text(author)
    unknown = sorted(set(re.findall(r'\\[A-Za-z@]+', plain)))
    return author, unknown

_ACCENTS = {
    "`": "\u0300", "'": "\u0301", "^": "\u0302", "~": "\u0303", "=": "\u0304",
    "u": "\u0306", ".": "\u0307", '"': "\u0308", "r": "\u030A", "H": "\u030B",
    "v": "\u030C", "c": "\u0327", "k": "\u0328",
}
_SPECIAL = {
    "ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "oe": "œ",
    "OE": "Œ", "l": "ł", "L": "Ł", "aa": "å", "AA": "Å", "i": "i", "j": "j",
}
_ACC_SYM = re.compile(r"""\\(['`^~=."])\s*(?:\{\\?([A-Za-z])\}|\\?([A-Za-z]))""")
_ACC_LET = re.compile(r"\\([urHvck])(?:\s*\{\\?([A-Za-z])\}|\s+([A-Za-z]))")
_SPECIAL_RE = re.compile(
    r"\\(ss|oe|OE|ae|AE|aa|AA|o|O|l|L|i|j)(?![A-Za-z])(?:\{\}|\s)?"
)
_FMT_CMD = re.compile(
    r"\\(?:emph|textit|textbf|textrm|textsc|textsf|texttt|textsl|mbox|text|"
    r"url|bf|it|em|sc|rm|tt)(?![A-Za-z])"
)
_MATH_SPLIT = re.compile(r"((?<!\\)\$[^$]*(?<!\\)\$|(?<!\\)\\\(.*?(?<!\\)\\\))", re.S)
_EMPH = re.compile(r"\\(?:emph|textit|textsl)\s*\{([^{}]*)\}")
_YEAR_ANY = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")
_AND = re.compile(r"\s+and\s+", re.I)
_INITIALS = re.compile(r"^(?:[A-Z]\.?[\s\-]*)+$")
_TYPE_ALIAS = {"conference": "inproceedings"}


def _accent_sub(m: re.Match) -> str:
    base = m.group(2) or m.group(3)
    return unicodedata.normalize("NFC", base + _ACCENTS[m.group(1)])


def clean_text(s: object) -> str:
    """LaTeX markup -> plain text. Inline math ($...$) is preserved."""
    if s is None:
        return ""
    out = []
    for idx, part in enumerate(_MATH_SPLIT.split(_unwrap_links(str(s)))):
        if idx % 2 == 1:
            out.append(part)
            continue
        part = _unwrap_links(part)
        part = re.sub(r'\\penalty\s*-?\d+\s*', '', part)
        part = _ACC_SYM.sub(_accent_sub, part)
        part = _ACC_LET.sub(_accent_sub, part)
        part = _SPECIAL_RE.sub(lambda m: _SPECIAL[m.group(1)], part)
        part = _FMT_CMD.sub("", part)
        for esc, ch in ((r"\&", "&"), (r"\%", "%"), (r"\_", "_"),
                        (r"\#", "#"), (r"\$", "$")):
            part = part.replace(esc, ch)
        part = (part.replace("---", "\u2014").replace("--", "\u2013")
                .replace("~", " ").replace("``", "\u201c").replace("''", "\u201d"))
        out.append(re.sub(r"[{}]", "", part))
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _split_depth0(s: str, sep: re.Pattern) -> list[str]:
    parts, depth, start, i = [], 0, 0, 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            m = sep.match(s, i)
            if m:
                parts.append(s[start:i])
                i = start = m.end()
                continue
        i += 1
    parts.append(s[start:])
    return [p.strip() for p in parts if p.strip()]


_COMMA = re.compile(r",")


def _format_name(name: str) -> str | None:
    pieces = _split_depth0(name, _COMMA)
    if len(pieces) == 2:
        text = f"{pieces[1]} {pieces[0]}"
    elif len(pieces) == 3:
        text = f"{pieces[2]} {pieces[0]} {pieces[1]}"
    else:
        text = name
    return clean_text(text) or None


def _authors_from_bibtex(s: str) -> list[str]:
    # Apply only proven literal formatting before generic brace cleanup would
    # collapse command boundaries (textquoteright{}Sullivan -> ...Sullivan).
    # Unknown/differing conditional branches remain literal, never guessed.
    if r'\ifmmode' in s or r'\textquoteright' in s:
        s, _ = _bibitem_author_text(s)
    names = (_format_name(p) for p in _split_depth0(s, _AND))
    return [n for n in names if n]


_VANCOUVER = re.compile(r"^(\S.*?)\s+([A-Z]{1,3})\.?$")
_ET_AL = re.compile(r"(?:^|[\s,])et\s*al\.?$", re.I)


def _strip_et_al(authors: list[str]) -> tuple[list[str], bool]:
    """Drop 'others' / 'et al.' markers. Returns (authors, was_truncated)."""
    out: list[str] = []
    truncated = False
    for a in authors:
        a = a.strip()
        if a.casefold().rstrip(".") in {"others", "et al", "etal"} or re.fullmatch(r'\d+\s+others\.?', a, re.I):
            truncated = True
            continue
        m = _ET_AL.search(a)
        if m is None:
            m = re.search(r'[\s,]+\d+\s+others\.?$', a, re.I)
        if m:
            a = a[:m.start()].rstrip(" ,")
            truncated = True
        if a:
            out.append(a)
    return out, truncated


def _authors_from_bibitem(s: str) -> list[str]:
    s, unknown = _bibitem_author_text(s)
    if unknown or _REPEATED_AUTHOR.fullmatch(s):
        return []
    s = re.sub(r"(?<![A-Z])\.\s*$", "", s.strip())
    s = re.sub(r",\s+and\s+", " and ", s)
    semicolon_parts = _split_depth0(s, re.compile(';'))
    if len(semicolon_parts) > 1:
        # AAAI-style lists explicitly separate family/initial pairs by ';'.
        # Validate every pair before accepting the list; do not feed fragments
        # containing semicolons through the generic comma splitter.
        people = []
        for segment in semicolon_parts:
            segment = re.sub(r'^\s*and\s+', '', segment, flags=re.I)
            if re.fullmatch(r'et\s*al\.?', clean_text(segment), re.I):
                people.append('et al.')
                continue
            parts = _split_depth0(segment, _COMMA)
            if len(parts) != 2 or not _INITIALS.fullmatch(clean_text(parts[1])):
                return []
            family = clean_text(parts[0])
            if not any(c.isalpha() for c in family):
                return []
            people.append(clean_text(parts[1]) + ' ' + family)
        return people
    result: list[str] = []
    for chunk in _split_depth0(s, _AND):
        plains = [clean_text(t) for t in _split_depth0(chunk, _COMMA)]
        plains = [p for p in plains if p]
        # Vancouver style "Smith J, Doe AB": only when every author matches.
        if len(plains) >= 2 and all(_VANCOUVER.match(p) for p in plains):
            for p in plains:
                m = _VANCOUVER.match(p)
                initials = " ".join(f"{c}." for c in m.group(2))
                result.append(f"{initials} {m.group(1)}")
            continue
        merged: list[str] = []
        for plain in plains:
            et_al = _ET_AL.search(plain)
            if merged and et_al and _INITIALS.fullmatch(plain[:et_al.start()].rstrip(' ,')):
                merged[-1] = plain[:et_al.start()].rstrip(' ,') + ' ' + merged[-1]
                merged.append('et al.')
                continue
            if merged and _INITIALS.match(plain):
                merged[-1] = f"{plain} {merged[-1]}"
            else:
                merged.append(plain)
        result.extend(merged)
    return result


def _year(fields: dict) -> int | None:
    for key in ("year", "date"):
        v = fields.get(key)
        if isinstance(v, int):
            return v
        m = _YEAR_ANY.search(clean_text(v))
        if m:
            return int(m.group(1))
    return None


def _doi(fields: dict) -> str | None:
    for src in (fields.get("doi"), fields.get("url")):
        if not src:
            continue
        m = _DOI.search(str(src).replace(r"\_", "_").replace(r"\%", "%"))
        if m:
            return m.group(0).rstrip(".,;)").lower()
    return None


def _url(fields: dict) -> str | None:
    v = fields.get("url") or ""
    if not v:
        hp = fields.get("howpublished") or ""
        if re.search(r"\\url|https?://", hp):
            v = hp
    if not v:
        return None
    m = re.search(r"\\(?:url|href)\s*\{([^{}]*)\}", v)
    u = m.group(1) if m else v
    for esc, ch in ((r"\_", "_"), (r"\%", "%"), (r"\#", "#"), (r"\&", "&")):
        u = u.replace(esc, ch)
    m2 = re.search(r"(?:https?|ftp)://[^\s{}]+", u)
    if not m2:
        return None
    result = m2.group(0).rstrip(".,;)")
    return re.sub(r'^https?://(?:dx\.)?doi\.org/(?:https?://(?:dx\.)?doi\.org/)+(?=10\.)',
                  'https://doi.org/', result, flags=re.I)


_JOURNAL_MACROS = {
    "aj": "The Astronomical Journal", "actaa": "Acta Astronomica",
    "araa": "Annual Review of Astronomy and Astrophysics",
    "apj": "The Astrophysical Journal", "apjl": "The Astrophysical Journal Letters",
    "apjs": "The Astrophysical Journal Supplement Series", "ao": "Applied Optics",
    "apss": "Astrophysics and Space Science", "aap": "Astronomy and Astrophysics",
    "aapr": "The Astronomy and Astrophysics Review",
    "aaps": "Astronomy and Astrophysics Supplement Series",
    "azh": "Astronomicheskii Zhurnal",
    "baas": "Bulletin of the American Astronomical Society",
    "caa": "Chinese Astronomy and Astrophysics",
    "cjaa": "Chinese Journal of Astronomy and Astrophysics", "icarus": "Icarus",
    "jcap": "Journal of Cosmology and Astroparticle Physics",
    "jrasc": "Journal of the Royal Astronomical Society of Canada",
    "memras": "Memoirs of the Royal Astronomical Society",
    "mnras": "Monthly Notices of the Royal Astronomical Society",
    "na": "New Astronomy", "nar": "New Astronomy Review",
    "pra": "Physical Review A", "prb": "Physical Review B",
    "prc": "Physical Review C", "prd": "Physical Review D",
    "pre": "Physical Review E", "prl": "Physical Review Letters",
    "pasa": "Publications of the Astronomical Society of Australia",
    "pasp": "Publications of the Astronomical Society of the Pacific",
    "pasj": "Publications of the Astronomical Society of Japan",
    "qjras": "Quarterly Journal of the Royal Astronomical Society",
    "rmxaa": "Revista Mexicana de Astronomia y Astrofisica",
    "skytel": "Sky and Telescope", "solphys": "Solar Physics",
    "sovast": "Soviet Astronomy", "ssr": "Space Science Reviews",
    "zap": "Zeitschrift fuer Astrophysik", "nat": "Nature",
    "iaucirc": "International Astronomical Union Circular",
    "aplett": "Astrophysics Letters", "apspr": "Astrophysics Space Physics Research",
    "bain": "Bulletin Astronomical Institute of the Netherlands",
    "fcp": "Fundamental Cosmic Physics", "gca": "Geochimica Cosmochimica Acta",
    "grl": "Geophysical Research Letters", "jcp": "Journal of Chemical Physics",
    "jgr": "Journal of Geophysical Research",
    "jqsrt": "Journal of Quantitative Spectroscopy and Radiative Transfer",
    "memsai": "Memorie della Societa Astronomica Italiana",
    "nphysa": "Nuclear Physics A", "physrep": "Physics Reports",
    "physscr": "Physica Scripta", "planss": "Planetary and Space Science",
    "procspie": "Proceedings of the SPIE",
    "aas": "American Astronomical Society Meeting Abstracts",
    "psj": "The Planetary Science Journal",
    "maps": "Meteoritics and Planetary Science",
    "jaavso": "Journal of the American Association of Variable Star Observers",
    # aliases of macros above
    "apjlett": "The Astrophysical Journal Letters",
    "apjsupp": "The Astrophysical Journal Supplement Series",
    "astap": "Astronomy and Astrophysics",
    "applopt": "Applied Optics",
}
_JOURNAL_MACRO = re.compile(r"^\\([A-Za-z]+)\.?$")
_NOTE_DOI = re.compile(
    r"(?:\bdoi\s*:\s*|doi\.org/|\\doi\s*\{)\s*(10\.\d{4,9}/[^\s,;{}\]\"<>]+)", re.I)


def _expand_journal(journal: str) -> str:
    m = _JOURNAL_MACRO.match(journal.strip())
    return _JOURNAL_MACROS.get(m.group(1).lower(), journal) if m else journal


def _doi_from_note(fields: dict) -> str | None:
    """DOI mentioned in note/howpublished; only with an explicit DOI prefix."""
    for key in ("note", "howpublished"):
        m = _NOTE_DOI.search(str(fields.get(key) or ""))
        if m:
            return m.group(1).rstrip(".,;)").lower()
    return None


def normalize_entry(entry: BibEntry) -> BibEntry:
    """Return a new BibEntry whose fields carry canonical title/authors/year/
    doi/journal/url. All original fields are kept."""
    f = dict(entry.fields)
    from_bibitem = "raw" in f

    title = clean_text(f.get("title"))
    if from_bibitem:
        title = title.rstrip(".").strip()

    raw_auth = f.get("author") or ""
    if isinstance(f.get("authors"), list) and not raw_auth:
        authors = list(f["authors"])
    elif from_bibitem:
        authors = _authors_from_bibitem(raw_auth)
    else:
        authors = _authors_from_bibtex(raw_auth)
    authors, truncated = _strip_et_al(authors)

    jr = f.get("journal") or f.get("journaltitle") or ""
    if from_bibitem:
        m = _EMPH.search(jr)
        jr = m.group(1) if m else jr
    journal_text = clean_text(jr)
    journal = _expand_journal(journal_text) or None
    macro = _JOURNAL_MACRO.match(journal_text.strip())
    if macro:
        f["journal_macro"] = macro.group(1).lower()  # expanded or unknown

    year = _year(f)
    if year is None:
        raw_year = clean_text(f.get("year") or f.get("date"))
        if raw_year:
            f["year_raw"] = raw_year  # present in the source but not a year
    doi = _doi(f)
    if doi is None:
        doi = _doi_from_note(f)
        if doi:
            f["doi_source"] = "note"

    f.update(
        title=title or None,
        authors=authors,
        year=year,
        doi=doi,
        journal=journal,
        url=_url(f),
    )
    if truncated:
        f["authors_truncated"] = True
    if isinstance(f.get("booktitle"), str):
        f["booktitle"] = clean_text(f["booktitle"]) or None
    etype = entry.entry_type.strip().lower()
    return BibEntry(
        original_key=entry.original_key,
        entry_type=_TYPE_ALIAS.get(etype, etype),
        fields=f,
    )
