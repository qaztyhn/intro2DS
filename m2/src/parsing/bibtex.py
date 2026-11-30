"""Read BibTeX records and resolve cross-references within a bibliography."""

from __future__ import annotations

import re

from .contracts import BibEntry
from .diagnostics import duplicate_field_warning

_ENTRY_START = re.compile(r"@\s*([A-Za-z]+)\s*([{(])")
_KEY = re.compile(r"[^\s,{}]+")
_FIELD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_\-:.]*")
_TOKEN = re.compile(r"[^\s,{}#\"=()]+")
_RECOVERY_FIELD = re.compile(r'(?m)^[ \t]*([A-Za-z][A-Za-z0-9_\-:.]*)\s*=')
_RECOVERY_ENTRY = re.compile(r'(?m)^[ \t]*@\s*[A-Za-z]+\s*[{(]')
_SKIP_TYPES = {"comment", "preamble"}
_MONTHS = {
    "jan": "January", "feb": "February", "mar": "March", "apr": "April",
    "may": "May", "jun": "June", "jul": "July", "aug": "August",
    "sep": "September", "oct": "October", "nov": "November", "dec": "December",
}


def _skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n and s[i].isspace():
        i += 1
    return i


def _read_braced(s: str, i: int) -> tuple[str, int]:
    """s[i] == '{'. Return (inner content, index after the closing brace)."""
    depth, start, n = 0, i + 1, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    raise ValueError("unbalanced braces")


def _read_quoted(s: str, i: int) -> tuple[str, int]:
    """s[i] == '"'. Quotes inside braces do not terminate the value."""
    depth, start, n = 0, i + 1, len(s)
    i += 1
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == '"' and depth == 0:
            return s[start:i], i + 1
        i += 1
    raise ValueError("unterminated quoted value")


def _read_value(s: str, i: int, strings: dict[str, str]) -> tuple[str, int]:
    parts: list[str] = []
    while True:
        i = _skip_ws(s, i)
        if i >= len(s):
            raise ValueError("unexpected end of input in value")
        c = s[i]
        if c == "{":
            text, i = _read_braced(s, i)
        elif c == '"':
            text, i = _read_quoted(s, i)
        else:
            m = _TOKEN.match(s, i)
            if not m:
                raise ValueError(f"bad value at offset {i}")
            tok, i = m.group(0), m.end()
            text = tok if tok.isdigit() else strings.get(tok.lower(), tok)
        parts.append(text)
        i = _skip_ws(s, i)
        if i < len(s) and s[i] == "#":
            i += 1
            continue
        return "".join(parts), i


def _read_fields(
    s: str, i: int, close_ch: str, strings: dict[str, str],
    warnings: list[str], key: str,
) -> tuple[dict[str, str], int]:
    fields: dict[str, str] = {}
    n = len(s)
    while True:
        i = _skip_ws(s, i)
        while i < n and s[i] == ",":
            i = _skip_ws(s, i + 1)
        if i >= n:
            raise ValueError("unterminated entry")
        if s[i] == close_ch:
            return fields, i + 1
        m = _FIELD_NAME.match(s, i)
        if not m:
            raise ValueError(f"bad field name at offset {i}")
        name = m.group(0).lower()
        i = _skip_ws(s, m.end())
        if i >= n or s[i] != "=":
            raise ValueError(f"missing '=' after field '{name}'")
        value, i = _read_value(s, i + 1, strings)
        if name in fields:
            warnings.append(duplicate_field_warning(key, name, fields[name], value.strip()))
        else:
            fields[name] = value.strip()


def _recover_fields(text, start, strings, key, close_ch):
    """Quarantine malformed fields; keep only independently bounded valid values.

    Recovery requires a title and an author/year/DOI. It never fixes braces or
    invents field values. Line-anchored assignments are resynchronization points;
    A recovered value may not consume a later line's field assignment. Ambiguous
    multi-line values are quarantined rather than swallowing the rest of an entry.
    """
    boundary = _RECOVERY_ENTRY.search(text, start)
    end = boundary.start() if boundary else len(text)
    fragment = text[start:end]
    matches = list(_RECOVERY_FIELD.finditer(fragment))
    fields, warnings = {}, []
    for i, match in enumerate(matches):
        name = match[1].lower()
        next_field = matches[i + 1].start() if i + 1 < len(matches) else len(fragment)
        field_text = fragment[match.end():next_field]
        try:
            value, after = _read_value(field_text, 0, strings)
            tail = ''.join(field_text[after:].split())
            allowed = {'' , ','} if next_field < len(fragment) else {'', ',', close_ch, ',' + close_ch}
            if tail not in allowed:
                raise ValueError('unparsed tokens after value')
            if name not in fields:
                fields[name] = value.strip()
            else:
                warnings.append(duplicate_field_warning(key, name, fields[name], value.strip()))
        except ValueError:
            warnings.append(f'BIB_FIELD_QUARANTINED: {key}: quarantined malformed field {name!r}')
    if not fields.get('title') or not any(fields.get(n) for n in ('author', 'year', 'doi')):
        return None, [], end
    warnings.append(f'BIB_ENTRY_RECOVERED: {key}: recovered independently valid fields; entry remains partial')
    return fields, warnings, end


def _scan(text: str, strings: dict[str, str], warnings: list[str]) -> list[BibEntry]:
    """Scan entries while collecting string definitions and recovery diagnostics."""
    entries: list[BibEntry] = []
    pos = 0
    while True:
        m = _ENTRY_START.search(text, pos)
        if not m:
            break
        kind = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        i = m.end()
        pos = i  # on error, resume scanning right after this '@type{'
        line_start = text.rfind("\n", 0, m.start()) + 1
        if "%" in text[line_start:m.start()]:
            continue  # '@' on a %-commented line: ignored (biber semantics)
        key = ""
        try:
            if kind in _SKIP_TYPES:
                if open_ch == "{":
                    _, pos = _read_braced(text, i - 1)
                continue
            if kind == "string":
                fields, pos = _read_fields(text, i, close_ch, strings, warnings, "@string")
                for name, value in fields.items():
                    strings[name.lower()] = value
                continue
            i = _skip_ws(text, i)
            km = _KEY.match(text, i)
            key = km.group(0) if km else ""
            if km:
                i = km.end()
            fields, pos = _read_fields(text, i, close_ch, strings, warnings, key)
            entries.append(BibEntry(original_key=key, entry_type=kind, fields=fields))
        except ValueError as exc:
            warnings.append(f"BIB_ENTRY_MALFORMED: malformed @{kind} entry '{key}': {exc}")
            if key and kind not in _SKIP_TYPES and kind != 'string':
                recovered, details, resume = _recover_fields(text, km.end(), strings, key, close_ch)
                if recovered is not None:
                    entries.append(BibEntry(key, kind, recovered))
                    warnings.extend(details)
                    pos = resume
    return entries


def parse_bib(text: str) -> tuple[list[BibEntry], list[str]]:
    """Collect string definitions before parsing entries, including forward uses."""
    strings = dict(_MONTHS)
    _scan(text, strings, [])
    warnings: list[str] = []
    return _scan(text, dict(strings), warnings), warnings


_BOOKTITLE_TYPES = {"inproceedings", "incollection", "inbook", "conference"}


def resolve_crossrefs(entries: list[BibEntry]) -> tuple[list[BibEntry], list[str]]:
    """Fill missing fields from the entry named by `crossref` (case-insensitive).

    The parent's `title` is never copied into the child's `title`; for
    proceedings-like children it becomes `booktitle` when that is missing.
    """
    warnings: list[str] = []
    by_key: dict[str, BibEntry] = {}
    for e in entries:
        if e.original_key:
            by_key.setdefault(e.original_key.casefold(), e)

    resolved: list[BibEntry] = []
    for e in entries:
        fields = dict(e.fields)
        seen = {e.original_key.casefold()}
        cur = e
        for level in range(3):
            ref = str(cur.fields.get("crossref", "")).strip().casefold()
            if not ref:
                break
            parent = by_key.get(ref)
            if parent is None:
                warnings.append(f"BIB_CROSSREF_MISSING: {e.original_key}: crossref '{ref}' not found")
                break
            if ref in seen:
                warnings.append(f"BIB_CROSSREF_CYCLE: {e.original_key}: crossref cycle at '{ref}'")
                break
            seen.add(ref)
            for name, value in parent.fields.items():
                if name == "crossref":
                    continue
                if name == "title":
                    if (level == 0 and e.entry_type in _BOOKTITLE_TYPES
                            and not fields.get("booktitle")):
                        fields["booktitle"] = value
                    continue
                if not fields.get(name):
                    fields[name] = value
            cur = parent
        resolved.append(BibEntry(e.original_key, e.entry_type, fields))
    return resolved, warnings
