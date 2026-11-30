"""Offline, bounded source extraction and the driver's per-paper hook.

By default only regular .tex/.bib/.bbl files enter source/. Preservation can
also stage optional assets. Files are copied by hand into a private directory.
"""

import contextlib
import gzip
import os
import pathlib
import re
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass

from ..utils.common import (EMPTY, FAILED, OK, SKIPPED, Stopwatch, read_json, write_json_atomic)
from ..schema import (
    PARTIAL_EXTRACTION, PUBLISHED_EXTRACTION_STATUSES, SOURCE_ASSET_POLICY,
    extraction_outcome, no_symlinks, paper_directory, relative_path,
    require_version, safe_path, skipped_core_assets,
)
from ..utils.errors import (
    CORE_FILE_TOO_LARGE, CORRUPT_SOURCE, INVALID_RESPONSE, NOT_FOUND,
    UNSUPPORTED_FORMAT, CrawlError,
)
from ..metrics import measure_stage

@dataclass(frozen=True)
class ExtractionLimits:
    max_archive_bytes: int = 1024 * 1024 * 1024
    max_unpacked_bytes: int = 2 * 1024 * 1024 * 1024
    max_file_bytes: int = 64 * 1024 * 1024
    max_members: int = 10000
    max_staged_bytes: int = 512 * 1024 * 1024
    max_optional_file_bytes: int = 8 * 1024 * 1024

    def __post_init__(self):
        if any(type(v) is not int or v < 1 for v in vars(self).values()):
            raise ValueError("extraction limits must be positive integers")


_TEX = re.compile(rb"\\(?:documentclass|documentstyle|begin|input|include|"
                  rb"def|newcommand|section|chapter|bye|end)\b")
_BIB = re.compile(rb"(?m)^[^\S\n]*@[A-Za-z]+\s*[{(]")


def _copy(source, destination, limit, error_code=CORRUPT_SOURCE):
    size = 0
    while chunk := source.read(min(1024 * 1024, limit - size + 1)):
        size += len(chunk)
        if size > limit:
            raise CrawlError("source exceeds extraction byte limit", error_code)
        if destination is not None:
            destination.write(chunk)
    return size


def _is_tex(head):
    # A suffix alone cannot turn an HTML error page or arbitrary bytes into TeX.
    if b"\0" in head or re.search(rb"<\s*(?:!doctype\s+html|html)\b", head, re.I):
        return False
    # Ignore comment-only commands when recognizing an otherwise unknown file.
    text = b"\n".join(line.split(b"%", 1)[0] for line in head.splitlines())
    return _TEX.search(text) is not None


class _TarReader:
    """Bound the bytes tarfile reads for the headers of one member."""

    def __init__(self, handle):
        self.handle = handle
        self.header_bytes = 0
        self.in_data = False

    def start_header(self):
        self.header_bytes = 0
        self.in_data = False

    def read(self, size=-1):
        if size < 0 or size > 1024 * 1024:
            raise CrawlError("tar header/read exceeds size limit", CORRUPT_SOURCE)
        if not self.in_data:
            self.header_bytes += size
            if self.header_bytes > 1024 * 1024:
                raise CrawlError("tar header/read exceeds size limit", CORRUPT_SOURCE)
        return self.handle.read(size)

    def seek(self, *args):
        return self.handle.seek(*args)

    def tell(self):
        return self.handle.tell()


class _BoundedPayload:
    """Cap decompressed reads/seeks, including tar headers, padding and trailing data."""

    def __init__(self, handle, limit):
        self.handle = handle
        self.limit = limit

    def tell(self):
        return self.handle.tell()

    def read(self, size):
        if size < 0:
            raise ValueError("unbounded payload read")
        remaining = self.limit - self.tell()
        data = self.handle.read(min(size, remaining + 1))
        if len(data) > remaining:
            raise CrawlError("archive exceeds decompression limit", CORRUPT_SOURCE)
        return data

    def seek(self, offset, whence=0):
        if whence == 1:
            offset += self.tell()
        elif whence != 0:
            raise ValueError("unsupported payload seek")
        if not 0 <= offset <= self.limit:
            raise CrawlError("archive exceeds decompression limit", CORRUPT_SOURCE)
        return self.handle.seek(offset)


def _is_tar(payload):
    try:
        with tarfile.open(fileobj=_TarReader(payload), mode="r:"):
            return True
    except tarfile.TarError:
        return False
    finally:
        payload.seek(0)

def _members(archive, reader):
    """Yield members one by one, giving each member's headers a fresh byte budget."""
    while True:
        reader.start_header()
        member = archive.next()
        if member is None:
            return
        reader.in_data = True  # from here until the next start_header, only data is read
        yield member

def _stage_target(stage, name, directories):
    """Create parents for a validated path, detecting aliases on the host filesystem."""
    target = stage / name
    if target.exists():
        return None
    missing = []
    for parent in target.parents:
        if str(parent) in directories:
            break
        if parent.exists():
            return None  # a file or a directory with a different spelling
        missing.append(parent)
    for parent in reversed(missing):
        parent.mkdir()
        directories.add(str(parent))
    return target


def _extract_tar(payload, stage, limits, *, inventory, source_suffixes, source_names,
                 optional_suffixes, preferred_optional_suffixes, select_extra,
                 extra_candidate, optional_asset_valid):
    total = core_bytes = staged_bytes = 0
    files, seen, optional = set(), {}, {}
    directories = {str(stage)}
    optional_stage = stage.with_name("optional")
    eligible_optional = {}
    budget_contended = False
    optional_limit = min(limits.max_file_bytes, limits.max_optional_file_bytes)
    core_suffixes = source_suffixes if source_suffixes is not None else {".tex", ".bib", ".bbl"}

    def record(member, name, reason, *, source_like=False):
        row = dict(path=name, bytes=member.size,
                   suffix=pathlib.PurePosixPath(name.replace("\\", "/")).suffix.lower() or '<none>',
                   disposition='filtered', reason=reason, source_like=source_like)
        inventory.append(row)
        return row

    with tarfile.open(fileobj=(reader := _TarReader(payload)), mode="r:") as archive:
        for count, member in enumerate(_members(archive, reader), 1):
            if count > limits.max_members:
                raise CrawlError("too many archive members", CORRUPT_SOURCE)
            # Sparse members contribute their declared logical size.
            if member.size < 0:
                raise CrawlError(f"negative member size: {member.name}", CORRUPT_SOURCE)
            total += member.size
            if total > limits.max_unpacked_bytes:
                raise CrawlError("archive exceeds unpacked size limit", CORRUPT_SOURCE)
            if member.isdir():
                if member.name not in {".", "./"}:
                    try:
                        relative_path(member.name)
                    except ValueError:
                        record(member, member.name, 'unsafe_directory_skipped')
                continue
            try:
                name = relative_path(member.name)
            except ValueError:
                # An unsafe spelling is never used as a filesystem path.
                spelling = re.sub(r'[\x00-\x1f]', '', member.name.replace("\\", "/"))
                path = pathlib.PurePosixPath(spelling)
                core = path.name in source_names or path.suffix.lower() in core_suffixes
                regular = member.isfile() and member.sparse is None
                if core and not regular:
                    raise CrawlError(f"unsafe archive entry: {member.name}", CORRUPT_SOURCE)
                record(member, member.name, 'unsafe_entry_skipped', source_like=core)
                if regular:
                    with archive.extractfile(member) as source:
                        if _copy(source, None, member.size) != member.size:
                            raise tarfile.ReadError(f"truncated archive entry: {member.name}")
                continue
            suffix = pathlib.PurePosixPath(name).suffix.lower()
            core = name in source_names or suffix in core_suffixes
            if name in seen:
                if core:
                    raise CrawlError(f"duplicate archive path: {name}", CORRUPT_SOURCE)
                if name in optional:
                    scratch, row = optional.pop(name)
                    scratch.unlink()
                    staged_bytes -= row['bytes']
                eligible_optional.pop(name, None)
                seen[name].update(reason='unsafe_entry_skipped', source_like=False)
                seen[name].pop('size_limit', None)
                record(member, name, 'unsafe_entry_skipped')
                continue
            if not member.isfile() or member.sparse is not None:
                if core:
                    raise CrawlError(f"unsafe archive entry: {name}", CORRUPT_SOURCE)
                seen[name] = record(member, name, 'unsafe_entry_skipped')
                continue
            target = None
            if core:
                if member.size > limits.max_file_bytes:
                    row = record(member, name, 'core_file_too_large', source_like=True)
                    row.update(disposition='aborted', size_limit='per_file')
                    raise CrawlError(f"core file exceeds size limit: {name}", CORE_FILE_TOO_LARGE)
                if core_bytes + member.size > limits.max_staged_bytes:
                    raise CrawlError("core source staging exceeds size limit", CORRUPT_SOURCE)
                # Reserve room for core files during the streaming scan.
                while staged_bytes + member.size > limits.max_staged_bytes:
                    budget_contended = True
                    _, (scratch, row) = optional.popitem()
                    scratch.unlink()
                    staged_bytes -= row['bytes']
                    row.update(reason='oversize_optional_asset', size_limit='staging')
                target = _stage_target(stage, name, directories)
                if target is None:
                    raise CrawlError(f"conflicting core archive path: {name}", CORRUPT_SOURCE)
            row = seen[name] = record(member, name, 'suffix_not_selected')
            if core:
                row.update(disposition='aborted', reason='extraction_aborted', source_like=True)
            with archive.extractfile(member) as source:
                head = source.read(min(65536, member.size))
                if not core:
                    row['source_like'] = bool(_is_tex(head) or (
                        b'\0' not in head and _BIB.search(head)))
                    supported_suffix = suffix in optional_suffixes
                    wanted = supported_suffix or select_extra is not None
                    eligible = wanted and (extra_candidate is None or extra_candidate(name, head))
                    if supported_suffix and not eligible:
                        row.update(reason='non_text_optional_asset', source_like=False)
                    if eligible:
                        if member.size > optional_limit:
                            row.update(reason='oversize_optional_asset', size_limit='per_file')
                        else:
                            eligible_optional[name] = (count, row)
                            if staged_bytes + member.size > limits.max_staged_bytes:
                                budget_contended = True
                                row.update(reason='oversize_optional_asset', size_limit='staging')
                            else:
                                optional_stage.mkdir(exist_ok=True)
                                target = optional_stage / str(count)
                                optional[name] = (target, row)
                remaining = member.size - len(head)
                if target is None:
                    actual = len(head) + _copy(source, None, remaining)
                else:
                    with target.open("xb") as dest:
                        dest.write(head)
                        actual = len(head) + _copy(source, dest, remaining)
                    staged_bytes += actual
            if actual != member.size:
                raise tarfile.ReadError(f"truncated archive entry: {name}")
            if core:
                core_bytes += actual
                files.add(name)
                row.update(disposition='retained', reason='selected_source_asset')

    def optional_order(name):
        suffix = eligible_optional[name][1]['suffix']
        tier = (0 if suffix in preferred_optional_suffixes else
                1 if suffix in optional_suffixes and suffix != '.txt' else 2)
        return tier, name

    if budget_contended:
        optional = _restage_optional(
            payload, optional_stage, optional, eligible_optional,
            sorted(eligible_optional, key=optional_order), limits.max_staged_bytes - core_bytes,
        )
    candidates = set()
    for name in sorted(optional, key=optional_order):
        scratch, row = optional[name]
        supported_suffix = row['suffix'] in optional_suffixes
        if supported_suffix and optional_asset_valid and not optional_asset_valid(scratch):
            row.update(reason='non_text_optional_asset', source_like=False)
            continue
        target = _stage_target(stage, name, directories)
        if target is None:
            row.update(reason='unsafe_entry_skipped', source_like=False)
            continue
        scratch.rename(target)
        if supported_suffix:
            files.add(name)
            row.update(disposition='retained', reason='selected_source_asset')
        else:
            candidates.add(name)
    if candidates:
        selected = set(select_extra(stage, candidates))
        if not selected <= candidates:
            raise ValueError("source selector returned undeclared archive members")
        for name in candidates - selected:
            safe_path(stage, name).unlink()
        files.update(selected)
        for name in selected:
            seen[name].update(disposition='retained', reason='content_or_dependency_selected')
    kept = sum(seen[name]['bytes'] for name in files)
    return sorted(files), total, kept


def _restage_optional(payload, directory, staged, eligible, ranked, budget):
    """Apply a stable priority order after the final core size is known."""
    selected = {}
    missing = {}
    for name in ranked:
        index, row = eligible[name]
        if row['bytes'] > budget:
            row.update(reason='oversize_optional_asset', size_limit='staging')
            continue
        budget -= row['bytes']
        row.update(reason='suffix_not_selected')
        row.pop('size_limit', None)
        target = directory / str(index)
        selected[name] = (target, row)
        if name not in staged:
            missing[index] = (target, row)
    for name in staged.keys() - selected.keys():
        staged[name][0].unlink()
    if missing:
        directory.mkdir(exist_ok=True)
        payload.seek(0)
        with tarfile.open(fileobj=(reader := _TarReader(payload)), mode="r:") as archive:
            for index, member in enumerate(_members(archive, reader), 1):
                entry = missing.pop(index, None)
                if entry is None:
                    continue
                target, row = entry
                if relative_path(member.name) != row['path'] or member.size != row['bytes']:
                    raise tarfile.ReadError("optional archive entry changed during extraction")
                with archive.extractfile(member) as source, target.open("xb") as destination:
                    if _copy(source, destination, member.size) != member.size:
                        raise tarfile.ReadError(f"truncated archive entry: {member.name}")
                if not missing:
                    break
        if missing:
            raise tarfile.ReadError("optional archive entries missing during extraction")
    return selected


def mark_inventory_aborted(inventory):
    if not isinstance(inventory, list):
        return
    for row in inventory:
        if isinstance(row, dict) and row.get('disposition') == 'retained':
            row.update(disposition='aborted', reason='extraction_aborted')


def _is_pdf_archive(path):
    """True for a PDF or a gzip-wrapped PDF. Reads only the first bytes."""
    try:
        with path.open("rb") as raw:
            head = raw.read(5)
            if head == b"%PDF-":
                return True
            if head[:2] != b"\x1f\x8b":
                return False
            raw.seek(0)
            with gzip.GzipFile(fileobj=raw) as gz:
                return gz.read(5) == b"%PDF-"
    except (OSError, EOFError):
        return False


def _gzip_size(path, limit):
    """Count decompressed bytes up to the run's measurement limit."""
    with gzip.open(path, "rb") as source:
        return _copy(source, None, limit)


class _ZipDirectoryReader:
    """Cap ZIP central-directory reads while identifying an Office document."""

    def __init__(self, handle, size, limit):
        self.handle, self.size, self.limit = handle, size, limit

    def read(self, size=-1):
        if size < 0:
            size = self.size - self.tell()
        if size > self.limit:
            raise CrawlError("ZIP directory exceeds inspection limit", UNSUPPORTED_FORMAT)
        return self.handle.read(size)

    def seek(self, *args):
        return self.handle.seek(*args)

    def tell(self):
        return self.handle.tell()

    def seekable(self):
        return True


def _docx_size(path, size, limits):
    """Measure a recognized DOCX from directory metadata without unzipping it."""
    with path.open("rb") as raw:
        reader = _ZipDirectoryReader(raw, size, min(8 * 2**20, (limits.max_members + 64) * 1024))
        try:
            with zipfile.ZipFile(reader) as archive:
                entries = archive.infolist()
                if len(entries) > limits.max_members:
                    raise CrawlError("ZIP has too many members to inspect", UNSUPPORTED_FORMAT)
                names = {entry.filename for entry in entries}
                required = {"[Content_Types].xml", "_rels/.rels", "word/document.xml"}
                if not required <= names or any(name.lower().endswith(('.tex', '.bib', '.bbl')) for name in names):
                    return None
                content_types = archive.getinfo("[Content_Types].xml")
                if content_types.file_size > 65536:
                    return None
                marker = b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                if marker in archive.read(content_types):
                    return sum(entry.file_size for entry in entries)
        except (zipfile.BadZipFile, RuntimeError):
            return None
    return None


def _same_output(existing, staged, files):
    existing_files = set()
    for path in existing.rglob("*"):
        if path.is_symlink():
            return False
        if path.is_file():
            existing_files.add(path.relative_to(existing).as_posix())
        elif not path.is_dir():
            return False
    if existing_files != set(files):
        return False
    for name in files:
        left, right = safe_path(existing, name), safe_path(staged, name)
        if left.stat().st_size != right.stat().st_size:
            return False
        with left.open("rb") as a, right.open("rb") as b:
            while chunk := a.read(1024 * 1024):
                if chunk != b.read(len(chunk)):
                    return False
    return True


def extract_source(archive_path, output_dir, *, limits=None, reuse_existing=False,
                   source_suffixes=None, source_names=(), optional_suffixes=(),
                   preferred_optional_suffixes=(), select_extra=None, extra_candidate=None,
                   optional_asset_valid=None):
    """Return extraction fields plus output_path/message, without writing a manifest.

    Existing nonempty output is never replaced. reuse_existing permits recovery
    only when re-extraction proves every existing file byte-identical. Unknown sizes remain None on
    failure; no partial files are published. Single-file TeX is named main.tex.
    Configured source suffixes and exact source names are core assets. Optional
    suffixes and selector candidates share the smaller per-file budget.
    """
    limits = limits or ExtractionLimits()
    result = dict(extract_status=FAILED, source_format=None, source_files=[],
                  archive_bytes=None, unpacked_total_bytes=None,
                  kept_source_bytes=None, error_code=None,
                  output_path=str(output_dir), message=None,
                  asset_inventory=[], archive_scan_complete=False)
    try:
        archive_path = no_symlinks(archive_path)
        output_dir = no_symlinks(output_dir)
        size = archive_path.stat().st_size
        result["archive_bytes"] = size
        # A PDF-only source is never copied or kept, so size limits do not apply to it.
        pdf_only = _is_pdf_archive(archive_path)
        if size > limits.max_archive_bytes and not pdf_only:
            raise CrawlError("archive exceeds download size limit", CORRUPT_SOURCE)
        if output_dir.exists() and (not output_dir.is_dir()
                                    or (any(output_dir.iterdir()) and not reuse_existing)):
            raise CrawlError("existing source output must be validated before reuse",
                             INVALID_RESPONSE)
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".extract-", dir=output_dir.parent) as tmp:
            tmp = pathlib.Path(tmp)
            stage = tmp / "source"
            stage.mkdir()
            with archive_path.open("rb") as source:
                head = source.read(65536)
            compressed = head.startswith(b"\x1f\x8b")
            docx_size = _docx_size(archive_path, size, limits) if head.startswith(b"PK\x03\x04") else None
            if pdf_only:
                result["source_format"] = "gz" if compressed else "pdf"
                files, kept = [], 0
                try:
                    total = _gzip_size(archive_path, limits.max_unpacked_bytes) if compressed else size
                except CrawlError:
                    # The PDF prefix was recognized. Stop measuring rather
                    # than spending unbounded time on a filtered payload.
                    total = None
                    result['size_measurement_limited'] = True
                result['asset_inventory'].append(dict(path='<pdf-only-source>', bytes=total,
                    suffix='.pdf', disposition='filtered',
                    reason='pdf_measurement_limit' if total is None else 'pdf_only_source',
                    source_like=False))
            elif docx_size is not None:
                result["source_format"] = "docx"
                files, total, kept = [], docx_size, 0
                result['asset_inventory'].append(dict(path='<docx-source>', bytes=total,
                    suffix='.docx', disposition='filtered', reason='docx_only_source', source_like=False))
            else:
                if compressed:
                    result["source_format"] = "gz"
                # Seekable gzip reads decompress on demand without writing a
                # full unpacked archive to disk. Enforce the physical stream
                # limit in addition to the sum of declared member sizes.
                stream_limit = limits.max_unpacked_bytes + limits.max_members * 1024 + 1024 * 1024
                opener = gzip.open if compressed else pathlib.Path.open
                with opener(archive_path, "rb") as handle:
                    payload = _BoundedPayload(handle, stream_limit)
                    head = payload.read(65536)
                    payload.seek(0)
                    if _is_tar(payload):
                        result["source_format"] = "tar.gz" if compressed else "tar"
                        files, total, kept = _extract_tar(
                            payload, stage, limits, inventory=result['asset_inventory'],
                            source_suffixes=source_suffixes, source_names=source_names,
                            optional_suffixes=optional_suffixes,
                            preferred_optional_suffixes=preferred_optional_suffixes, select_extra=select_extra,
                            extra_candidate=extra_candidate, optional_asset_valid=optional_asset_valid)
                    elif head[257:262] == b"ustar":
                        raise tarfile.ReadError("corrupt tar header")
                    elif _is_tex(head):
                        result["source_format"] = "gz" if compressed else "tex"
                        cap = min(limits.max_file_bytes, limits.max_unpacked_bytes, limits.max_staged_bytes)
                        code = CORE_FILE_TOO_LARGE if cap == limits.max_file_bytes else CORRUPT_SOURCE
                        try:
                            with (stage / "main.tex").open("wb") as dest:
                                total = _copy(payload, dest, cap, code)
                        except CrawlError as exc:
                            if exc.error_code == CORE_FILE_TOO_LARGE:
                                result['asset_inventory'].append(dict(
                                    path='main.tex', bytes=None if compressed else size, suffix='.tex',
                                    disposition='aborted', reason='core_file_too_large',
                                    size_limit='per_file', source_like=True,
                                ))
                            raise
                        files, kept = ["main.tex"], total
                        result['asset_inventory'].append(dict(path='main.tex', bytes=total, suffix='.tex',
                            disposition='retained', reason='single_tex_source', source_like=True))
                    else:
                        result["source_format"] = "gz" if compressed else "unknown"
                        raise CrawlError("source format is unsupported", UNSUPPORTED_FORMAT)
                    # Tar parsing can stop at its end marker before gzip's CRC
                    # and footer. Drain the rest under the same stream limit.
                    if compressed:
                        while payload.read(1024 * 1024):
                            pass

            result['archive_scan_complete'] = total is not None
            skipped = skipped_core_assets(result['asset_inventory'])
            status, code = extraction_outcome(files, skipped)
            if output_dir.exists() and any(output_dir.iterdir()):
                if not _same_output(output_dir, stage, files):
                    raise CrawlError("existing source differs from re-extracted source; inspect before retrying",
                                     INVALID_RESPONSE)
            else:
                os.replace(stage, output_dir)
            result.update(extract_status=status, source_files=files, skipped_core_assets=skipped,
                          unpacked_total_bytes=total, kept_source_bytes=kept,
                          error_code=code)
    except (OSError, EOFError, tarfile.TarError, ValueError, RecursionError, CrawlError) as exc:
        mark_inventory_aborted(result['asset_inventory'])
        result["error_code"] = (exc.error_code if isinstance(exc, CrawlError)
                                else NOT_FOUND if isinstance(exc, FileNotFoundError)
                                else CORRUPT_SOURCE)
        result["message"] = str(exc)[:300]
        if isinstance(exc, (EOFError, gzip.BadGzipFile, tarfile.ReadError)):
            result['archive_integrity_failed'] = True
    return result


def _completed_source(manifest, source_dir):
    """Check cached output, including byte totals; never downgrade a terminal record."""
    try:
        if manifest.get('source_asset_policy') == SOURCE_ASSET_POLICY:
            audit=read_json(safe_path(source_dir.parent,'source_assets_audit.json'))
            limited_pdf = (isinstance(audit, dict) and manifest.get('extract_status') == EMPTY
                           and manifest.get('source_format') == 'gz'
                           and (audit.get('extraction') or {}).get('size_measurement_limited') is True)
            if (not isinstance(audit,dict) or (not audit.get('archive_scan_complete') and not limited_pdf)
                    or audit.get('arxiv_id')!=manifest.get('arxiv_id')
                    or audit.get('version')!=manifest.get('version')
                    or audit.get('policy')!=manifest['source_asset_policy']
                    or not safe_path(source_dir.parent,'original_assets').is_dir()
                    or not safe_path(source_dir.parent,'recovery_provenance.json').is_file()):
                return False
        files = manifest["source_files"]
        if not isinstance(files, list) or len(files) != len(set(files)):
            return False
        paths = [safe_path(source_dir, f) for f in files]
        if any(not p.is_file() or p.suffix.lower() not in {".tex", ".bib", ".bbl"} for p in paths):
            return False
        status, code = extraction_outcome(files, manifest.get("skipped_core_assets"))
        if (manifest["extract_status"], manifest.get("error_code")) != (status, code):
            return False
        if 'm1_source_files' in manifest:
            m1_dir = safe_path(source_dir.parent, 'm1_source')
            m1_files = manifest['m1_source_files']
            if not isinstance(m1_files, list) or len(m1_files) != len(set(m1_files)):
                return False
            m1_paths = [safe_path(m1_dir, name) for name in m1_files]
            if (not m1_dir.is_dir()
                    or any(not p.is_file() or p.suffix.lower() not in {'.tex', '.bib', '.bbl'}
                           for p in m1_paths)
                    or sum(p.stat().st_size for p in m1_paths) != manifest.get('m1_source_bytes')):
                return False
        return (source_dir.is_dir() and manifest.get("kept_source_bytes") ==
                sum(p.stat().st_size for p in paths))
    except (KeyError, TypeError, ValueError, OSError):
        return False


def _delete_archive_if_done(cfg, manifest, source_dir):
    """Delete the raw archive only after the manifest is on disk and the cached output verifies."""
    if manifest.get("extract_status") != OK or not _completed_source(manifest, source_dir):
        return
    try:
        archive = safe_path(pathlib.Path(cfg["output_root"]) / cfg["run_id"],
                            manifest.get("archive_path"))
        archive.unlink(missing_ok=True)
    except (ValueError, TypeError, OSError):
        pass  # keeping the archive is always safe


def extract_version(cfg, arxiv_id, version):
    """Update the downloader's manifest, retaining its fields and parse status."""
    require_version(version)
    paper = paper_directory(cfg, arxiv_id)
    directory = safe_path(paper, f"versions/v{version}")
    path = safe_path(directory, "manifest.json")
    manifest = read_json(path)
    if not isinstance(manifest, dict):
        raise CrawlError("download manifest missing or invalid", INVALID_RESPONSE)
    if (manifest.get("arxiv_id") != arxiv_id or manifest.get("version") != version
            or manifest.get("versioned_id") != f"{arxiv_id}v{version}"):
        raise CrawlError("download manifest identity mismatch", INVALID_RESPONSE)
    from .validation import validate_manifest
    if any(issue["severity"] == "error" for issue in validate_manifest(manifest)):
        raise CrawlError("download manifest violates the shared schema", INVALID_RESPONSE)
    source = safe_path(directory, "source")
    if manifest.get("extract_status") in PUBLISHED_EXTRACTION_STATUSES:
        if not _completed_source(manifest, source):
            raise CrawlError("cached source is inconsistent; inspect before retrying", CORRUPT_SOURCE)
        from .validation import extraction_with_audit
        manifest = extraction_with_audit(directory, manifest)
        return manifest
    if manifest.get("download_status") != OK:
        return manifest
    try:
        archive = safe_path(pathlib.Path(cfg["output_root"]) / cfg["run_id"],
                            manifest.get("archive_path"))
    except ValueError as exc:
        raise CrawlError(str(exc), CORRUPT_SOURCE) from exc
    limits = ExtractionLimits(**cfg.get("extraction_limits", {}))
    if cfg.get('preserve_source_assets', True):
        from .source_assets import extract_preserved_source
        try:
            result = extract_preserved_source(archive, directory, arxiv_id, version, limits=limits)
        except (CrawlError, OSError, ValueError) as exc:
            result = dict(extract_status=FAILED,source_format=None,source_files=[],
                archive_bytes=None,unpacked_total_bytes=None,kept_source_bytes=None,
                error_code=exc.error_code if isinstance(exc,CrawlError) else CORRUPT_SOURCE,
                source_asset_policy=SOURCE_ASSET_POLICY, source_asset_audit='source_assets_audit.json')
            audit = read_json(directory / 'source_assets_audit.json')
            if not isinstance(audit, dict):
                audit = {}
            audit.update(arxiv_id=arxiv_id,version=version,publication_error=str(exc)[:300])
            mark_inventory_aborted(audit.get('inventory', []))
            if isinstance(audit.get('extraction'), dict):
                audit['extraction'].update(
                    extract_status=FAILED, error_code=result['error_code'],
                    source_files=[], kept_source_bytes=None,
                )
            write_json_atomic(directory/'source_assets_audit.json',audit)
    else:
        result = extract_source(archive, source, limits=limits, reuse_existing=True)
    for key in ("extract_status", "source_format", "source_files", "archive_bytes",
                "unpacked_total_bytes", "kept_source_bytes", "error_code"):
        if key not in {"source_format", "archive_bytes"} or result[key] is not None:
            manifest[key] = result[key]
    for key in ('source_asset_policy', 'source_asset_audit', 'recovery_bibliography_warnings',
                'archive_integrity_failed', 'm1_source_files', 'm1_source_bytes', 'skipped_core_assets'):
        if key in result:
            manifest[key] = result[key]
    write_json_atomic(path, manifest)
    if cfg.get("delete_archive_after_extract", False):
        _delete_archive_if_done(cfg, manifest, source)
    return manifest


def extract_paper(cfg, arxiv_id, logger, metrics_logger=None):
    """Driver hook: process all discovered versions, then propagate any failures."""
    paper = paper_directory(cfg, arxiv_id)
    metadata = read_json(safe_path(paper, "metadata.json"))
    if not metadata or metadata.get("status") != OK or not metadata.get("versions"):
        logger.log("extract", SKIPPED, arxiv_id=arxiv_id, message="no discovered versions")
        return {}
    results, errors = {}, []
    for version in metadata["versions"]:
        watch = Stopwatch()
        try:
            require_version(version)
            previous = read_json(safe_path(paper, f"versions/v{version}/manifest.json"))
            cached = (isinstance(previous, dict)
                      and previous.get("extract_status") in PUBLISHED_EXTRACTION_STATUSES)
            timing = (measure_stage(metrics_logger, "extract", arxiv_id=arxiv_id, version=version)
                    if metrics_logger is not None else contextlib.nullcontext())
            with timing:
                result = extract_version(cfg, arxiv_id, version)
            results[version] = result
            status = result["extract_status"]
            if result["download_status"] != OK:
                status = SKIPPED
            if status in {FAILED, PARTIAL_EXTRACTION}:
                errors.append(result.get("error_code"))
            if cached and status != PARTIAL_EXTRACTION:
                status = SKIPPED
            logger.log("extract", status, arxiv_id=arxiv_id, version=version,
                       error_code=result.get("error_code"), elapsed_seconds=watch.elapsed,
                       message="using completed source" if cached else None)
            if cfg.get('preserve_source_assets', True):
                from .source_assets import log_asset_summary
                log_asset_summary(result, directory=safe_path(paper, f'versions/v{version}'),
                                  arxiv_id=arxiv_id, version=version, logger=logger, cached=cached)
        except (CrawlError, ValueError, OSError) as exc:
            code = exc.error_code if isinstance(exc, CrawlError) else INVALID_RESPONSE
            errors.append(code)
            logger.log("extract", FAILED, arxiv_id=arxiv_id, version=version,
                       error_code=code, message=str(exc)[:300], elapsed_seconds=watch.elapsed)
    if errors:
        raise CrawlError("one or more versions have incomplete extraction", errors[0])
    return results
