"""Select original text assets and derive TeX and BibTeX inputs for M2."""

from __future__ import annotations

import hashlib
import posixpath
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath

from m2.src.parsing.amsrefs_bbl import amsrefs_bbl_to_bibtex, is_amsrefs_bbl
from m2.src.parsing.biblatex_bbl import biblatex_bbl_to_bibtex, is_biblatex_bbl, is_empty_bibliography
from m2.src.parsing.bibtex import parse_bib
from m2.src.parsing.gathering import _top_level_roots, events, root_bbl_paths, root_count, strip_comments

from ..compilation import parse_compilation_readme
from .extract import _is_tex

OPTIONAL_RECOVERY_SUFFIXES = {'.bst', '.ltx', '.latex', '.sty', '.cls', '.def', '.inc',
                              '.tikz', '.pgf', '.pdf_tex', '.eps_tex', '.txt'}
DOCUMENT_SUFFIXES = {'.tex', '.ltx', '.latex'}
PACKAGE_SUFFIXES = {'.sty', '.cls', '.def', '.bst', '.cfg', '.clo', '.fd',
                    '.bbx', '.cbx', '.lbx', '.dbx', '.dtx', '.ins'}
# These are graphics, binaries, or generated output, not document text.
EXCLUDED_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.pdf', '.eps', '.ps', '.svg',
                     '.tif', '.tiff', '.webp', '.bmp', '.h5', '.zip', '.gz', '.tar',
                     '.aux', '.log', '.toc', '.lof', '.lot', '.blg', '.bcf', '.out',
                     '.fls', '.fdb_latexmk', '.synctex', '.pyc', '.exe', '.dll'}
BIB_SIGNATURE = re.compile(r'(?m)^[^\S\n]*@[A-Za-z]+\s*[{(]')


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def text_bytes(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16'), 'utf-16'
    if b'\0' in data:
        raise ValueError('binary/NUL content')
    try:
        return data.decode('utf-8-sig'), 'utf-8'
    except UnicodeDecodeError:
        return data.decode('latin-1'), 'latin-1'


def _candidate_text(data):
    """Reject binary/control-heavy or HTML payloads, including unknown suffixes."""
    text, _ = text_bytes(data)
    if any(ord(c) < 32 and c not in '\t\n\r\f' for c in text):
        raise ValueError('binary/control content')
    if re.search(r'<\s*(?:!doctype\s+html|html)\b', text, re.I):
        raise ValueError('HTML is not TeX source')
    return text


def _asset_paths(original, names=None):
    """Identify document roots and literal text dependencies without executing TeX."""
    names = set(names) if names is not None else {
        p.relative_to(original).as_posix() for p in original.rglob('*') if p.is_file()}
    @lru_cache(maxsize=4)
    def clean(name):
        return strip_comments(_candidate_text((original/name).read_bytes()))[0]
    def resolve(origin, raw, root, suffix):
        raw = raw.strip()
        if not raw or any(c in raw for c in '\\#$\x00{}') or ':' in raw or raw.startswith('/'):
            return None
        candidates = {posixpath.normpath(posixpath.join(base, raw))
                      for base in (posixpath.dirname(origin), posixpath.dirname(root), '')}
        candidates = {p for p in candidates if p != '..' and not p.startswith('../')}
        found = candidates & names
        if not found:
            found = {p + suffix for p in candidates} & names
        return next(iter(found)) if len(found) == 1 else None
    roots = []
    for name in sorted(names):
        suffix = Path(name).suffix.lower()
        if name == '00README.json' or suffix in PACKAGE_SUFFIXES | {'.bib', '.bbl'}:
            continue
        try:
            text = clean(name)
            if suffix not in DOCUMENT_SUFFIXES:
                # Nonstandard roots need a document envelope as well as an
                # active documentclass; a macro snippet is not a paper.
                if not (re.search(r'\\begin\s*\{document\}', text)
                        and re.search(r'\\end\s*\{document\}', text)):
                    continue
            if root_count(text):
                roots.append(name)
        except (ValueError, UnicodeError):
            continue
    readme = original/'00README.json'
    selected = roots
    if readme.is_file():
        try:
            hint = parse_compilation_readme(readme.read_bytes())
            selected = [n for n in roots if n not in hint['ignored']]
            declared = [n for n in hint['toplevels'] if n in selected]
            if declared:
                selected = declared
        except (ValueError, UnicodeError):
            pass
    if len(selected) > 1:
        from types import SimpleNamespace
        selected = _top_level_roots(SimpleNamespace(names=names, clean=clean), selected) or selected
    # Preserve dependencies of every plausible compilation in ambiguous cases;
    # M2 still decides whether the root is unambiguous.
    referenced = set()
    ordinary=set();flags=set();values={};scopes=[];calls=0
    def visit(name, stack, root):
        nonlocal calls
        calls += 1
        if calls > 10000 or len(stack) >= 128 or name in stack:
            return
        try:
            walk(clean(name), name, stack+(name,), root)
        except (ValueError, UnicodeError):
            return
    def walk(text, origin, stack, root, depth=0):
        if depth >= 128:
            return
        for _,_,kind,payload in events(text,ordinary,flags,values,scopes):
            if kind == 'conditional' and payload is not None:
                walk(payload,origin,stack,root,depth+1)
            elif kind in {'input','include','subfile','subfileinclude'}:
                target = resolve(origin,payload,root,'.tex')
                if target:
                    try:
                        clean(target)
                    except (ValueError, UnicodeError):
                        continue
                    referenced.add(target)
                    if Path(target).suffix.lower() not in {'.bib','.bbl','.bst'}:
                        visit(target,stack,root)
            elif kind in {'bibliography','addbibresource'}:
                for raw in payload.split(','):
                    target = resolve(origin,raw,root,'.bib')
                    if target:
                        referenced.add(target)
    for name in selected:
        ordinary.clear();flags.clear();values.clear();scopes.clear();visit(name,(),name)
    return set(roots), referenced


def referenced_text_assets(original):
    """Compatibility helper returning literal text dependencies."""
    return _asset_paths(original)[1]


def extra_asset_candidate(name, head):
    """Skip obvious non-source members before staging their entire payload."""
    path = Path(name)
    if path.suffix.lower() in EXCLUDED_SUFFIXES or path.name.startswith('.'):
        return False
    if b'\0' in head and not head.startswith((b'\xff\xfe', b'\xfe\xff')):
        return False
    return not head.startswith((b'%PDF-', b'\x89PNG', b'\xff\xd8\xff', b'PK\x03\x04'))


def optional_text_asset(path):
    try:
        _candidate_text(path.read_bytes())
        return True
    except (ValueError, UnicodeError):
        return False


def select_extra_assets(stage, candidates):
    """Select unknown-suffix text by syntax or reachable literal dependency.

    Do not publish arbitrary logs, images, binary files or unrelated prose.
    All staging is bounded by the low-level extractor's existing limits.
    """
    names = {p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()}
    textual = set()
    source_like = set()
    for name in sorted(candidates):
        path = Path(name)
        if (path.suffix.lower() in EXCLUDED_SUFFIXES or path.name.startswith('.env')
                or path.name.startswith('.')):
            continue
        try:
            text = _candidate_text((stage/name).read_bytes())
        except (ValueError, UnicodeError):
            continue
        textual.add(name)
        if _is_tex(text.encode('utf-8')) or BIB_SIGNATURE.search(text):
            source_like.add(name)
    roots, referenced = _asset_paths(stage, (names - candidates) | textual)
    return textual & (source_like | roots | referenced)


def convert_assets(original, source):
    """Convert bibliographies/text assets without inventing missing metadata."""
    source.mkdir()
    records, warnings, mapping = [], [], {}
    roots, active_text = _asset_paths(original)
    has_document_source = bool(roots) or any(
        p.is_file() and p.suffix.lower() in DOCUMENT_SUFFIXES for p in original.rglob('*'))
    for f in sorted(original.rglob('*')):
        if not f.is_file():
            continue
        name = f.relative_to(original).as_posix()
        data = f.read_bytes()
        suffix = f.suffix.lower()
        record = dict(original=name, original_sha256=_sha256(data), bytes=len(data))
        if name == '00README.json' or suffix == '.bst':
            record['conversion'] = ('compilation_metadata_sidecar_only' if name == '00README.json'
                                    else 'bibliography_style_source_only')
            records.append(record)
            continue
        try:
            text, encoding = text_bytes(data)
            record['encoding'] = encoding
            if suffix not in DOCUMENT_SUFFIXES | {'.bib', '.bbl'}:
                _candidate_text(data)
            if suffix in PACKAGE_SUFFIXES and name not in active_text:
                record.update(conversion='package_source_only', asset_role='support')
                records.append(record)
                continue
            if suffix in {'.tex', '.bib'}:
                target, converted, kind = name, data, 'unchanged'
            elif suffix == '.bbl':
                if is_biblatex_bbl(text):
                    bib, issues = biblatex_bbl_to_bibtex(text)
                    warnings.extend(f'{name}: {w}' for w in issues)
                    if issues:
                        record['conversion_warnings'] = issues
                    if not bib.strip():
                        raise ValueError('no convertible Biber entries')
                    target, converted, kind = name + '.bib', bib.encode('utf-8'), 'biber_to_bib'
                elif is_amsrefs_bbl(text):
                    bib, issues = amsrefs_bbl_to_bibtex(text)
                    warnings.extend(f'{name}: {w}' for w in issues)
                    if issues:
                        record['conversion_warnings'] = issues
                    if not bib.strip():
                        raise ValueError('no convertible AMSRefs entries')
                    target, converted, kind = name + '.bib', bib.encode('utf-8'), 'amsrefs_to_bib'
                else:
                    clean, _ = strip_comments(text)
                    if not re.search(r'\\bibitem(?![A-Za-z@])', clean) and not is_empty_bibliography(text):
                        raise ValueError('unsupported BBL syntax; original retained')
                    # Preserve all citation text, including metadata the heuristic
                    # BibTeX converter cannot recover confidently.
                    target, converted, kind = name + '.tex', data, (
                        'empty_bibliography_to_tex' if is_empty_bibliography(text) else 'bibitems_to_tex')
            else:
                if suffix not in DOCUMENT_SUFFIXES | PACKAGE_SUFFIXES and BIB_SIGNATURE.search(text):
                    entries, issues = parse_bib(text)
                    if not entries or issues:
                        raise ValueError('text bibliography is malformed; original retained')
                    target, converted, kind = name + '.bib', data, 'text_bibliography_to_bib'
                elif suffix in DOCUMENT_SUFFIXES or name in roots or name in active_text:
                    target, converted, kind = name + '.tex', data, 'text_asset_to_tex'
                elif suffix == '.txt' and not _is_tex(data[:65536]):
                    raise ValueError('plain txt not identified as TeX source')
                else:
                    record.update(conversion='unreferenced_source_only', asset_role='support')
                    records.append(record)
                    continue
            if target.endswith('.tex') and not has_document_source:
                raise ValueError('support asset without document TeX; retained only in original_assets')
            if target != name and (original / target).exists():
                raise ValueError(f'conversion target collides with original: {target}')
            dest = source / target
            if dest.exists():
                raise ValueError(f'conversion target collision: {target}')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(converted)
            record.update(derived=target, conversion=kind, derived_sha256=_sha256(converted))
            record['asset_role'] = (
                'bibliography' if target.lower().endswith('.bib') or suffix == '.bbl'
                else 'document' if suffix in DOCUMENT_SUFFIXES or name in roots
                else 'support' if suffix in PACKAGE_SUFFIXES else 'include')
            if name in active_text:
                record['referenced_on_compilation_path']=True
            mapping[name] = target
            if kind == 'text_bibliography_to_bib' and name.lower().endswith('.bib.txt'):
                alias = name[:-4]
                if not (original/alias).exists():
                    mapping[alias] = target
                    record['resource_alias'] = alias
        except ValueError as exc:
            record['error'] = str(exc)
            warnings.append(f'{name}: {exc}')
        records.append(record)

    _rewrite_source_directives(original, source, mapping, roots, records, warnings)
    return records, warnings


def _rewrite_source_directives(original, source, mapping, roots, records, warnings):
    """Point literal TeX directives at their derived files."""
    def resolve(origin, raw, suffix):
        raw = raw.strip()
        if not raw or any(c in raw for c in '\\#$\x00{}') or ':' in raw or raw.startswith('/'):
            return None
        exact = set()
        appended = set()
        for base in (posixpath.dirname(origin), ''):
            path = posixpath.normpath(posixpath.join(base, raw))
            if path.startswith('../') or path == '..':
                continue
            if path in mapping:
                exact.add(path)
            if path + suffix in mapping:
                appended.add(path + suffix)
        candidates = exact or appended
        if len(candidates) > 1 and all(n.lower().endswith('.bbl') for n in candidates):
            if len({(original/n).read_bytes() for n in candidates}) == 1:
                preferred = posixpath.normpath(posixpath.join(posixpath.dirname(origin), raw))
                return preferred if preferred in candidates else sorted(candidates)[0]
        return next(iter(candidates)) if len(candidates) == 1 else None

    # Rewrite only directives on paths understood by the gatherer. Unknown
    # conditions remain untouched and explicitly unresolved downstream.
    for record in records:
        target = record.get('derived', '')
        if not target.lower().endswith('.tex'):
            continue
        path = source / target
        raw = path.read_bytes()
        text, encoding = text_bytes(raw)
        clean, _ = strip_comments(text)
        patches = []
        for start, end, kind, payload in events(clean):
            if kind in {'input', 'include', 'subfile', 'subfileinclude'}:
                old = resolve(record['original'], payload, '.tex')
                if old and mapping[old] != old:
                    name = posixpath.relpath(mapping[old], posixpath.dirname(target) or '.')
                    replacement = (r'\bibliography{' + name + '}' if name.endswith('.bib')
                                   else '\\' + kind + '{' + name + '}')
                    patches.append((start, end, replacement))
            elif kind in {'bibliography', 'addbibresource'}:
                names = payload.split(',')
                resolved = [resolve(record['original'], name, '.bib') for name in names]
                # M2 can evaluate resources across the actual include path.
                # Keep BBL out of an explicit bibliography when any listed
                # database was found. Its eligible entries are reconciled in M2.
                bbl_found = (root_bbl_paths(record['original'], mapping)
                             if record['original'] in roots and not any(resolved) else [])
                if len(bbl_found) > 1:
                    if len({(original/n).read_bytes() for n in bbl_found}) == 1:
                        record['equivalent_bbl_resources'] = bbl_found
                        preferred = str(PurePosixPath(record['original']).with_suffix('.bbl'))
                        bbl_found = [preferred if preferred in bbl_found else bbl_found[0]]
                    else:
                        warnings.append(f'{record["original"]}: ambiguous root BBL: {bbl_found}')
                bbl = bbl_found[0] if len(bbl_found) == 1 else None
                supplement = None
                if bbl:
                    name = posixpath.relpath(mapping[bbl], posixpath.dirname(target) or '.')
                    supplement = (r'\bibliography{' + name + '}' if name.endswith('.bib')
                                  else r'\input{' + name + '}')
                if any(resolved):
                    replacements = [posixpath.relpath(mapping[old], posixpath.dirname(target) or '.')
                                    if old else name.strip() for name, old in zip(names, resolved)]
                    replacement = clean[start:end]
                    if any(old and mapping[old] != old for old in resolved):
                        if kind == 'addbibresource':
                            # Preserve options, e.g. location/label, exactly.
                            command_text = clean[start:end]
                            before = command_text.rfind('{')
                            replacement = command_text[:before+1] + ','.join(replacements) + '}'
                        else:
                            replacement = r'\bibliography{' + ','.join(replacements) + '}'
                    if replacement != clean[start:end]:
                        patches.append((start, end, replacement))
                    continue
                # Root/jobname BBL fallback only when all declared bibliography
                # resources are absent. Never override an available .bib.
                if not supplement:
                    continue
                patches.append((start, end, supplement))
        if patches:
            for start, end, replacement in reversed(patches):
                clean = clean[:start] + replacement + clean[end:]
            output = clean.encode('utf-8')
            path.write_bytes(output)
            record.update(directives_rewritten=len(patches), derived_sha256=_sha256(output),
                          derived_encoding='utf-8')
