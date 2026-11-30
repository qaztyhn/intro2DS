"""Offline, bounded source extraction and the driver's per-paper hook.

Only regular .tex/.bib/.bbl files enter source/. Bytes and relative paths are kept.
No tarfile.extract/all calls: unsafe selected assets fail closed; unsafe filtered
members are audited and never extracted.
"""

import contextlib
import gzip
import os
import pathlib
import re
import sys
import tarfile
import tempfile
from dataclasses import dataclass

from ..utils.common import (EMPTY, FAILED, OK, SKIPPED, Stopwatch, read_json, write_json_atomic)
from ..schema import (NO_TEX_SOURCE, no_symlinks, paper_directory, relative_path, require_version, safe_path)
from ..utils.errors import (CORRUPT_SOURCE, INVALID_RESPONSE, NOT_FOUND, UNSUPPORTED_FORMAT, CrawlError)
from ..metrics import measure_stage

@dataclass(frozen=True)
class ExtractionLimits:
    max_archive_bytes: int = 1024 * 1024 * 1024
    max_unpacked_bytes: int = 2 * 1024 * 1024 * 1024
    max_file_bytes: int = 64 * 1024 * 1024
    max_members: int = 10000
    max_staged_bytes: int = 512 * 1024 * 1024

    def __post_init__(self):
        if any(type(v) is not int or v < 1 for v in vars(self).values()):
            raise ValueError("extraction limits must be positive integers")


_TEX = re.compile(rb"\\(?:documentclass|documentstyle|begin|input|include|"
                  rb"def|newcommand|section|chapter|bye|end)\b")


def _copy(source, destination, limit):
    size = 0
    while chunk := source.read(min(1024 * 1024, limit - size + 1)):
        size += len(chunk)
        if size > limit:
            raise CrawlError("source exceeds extraction byte limit", CORRUPT_SOURCE)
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
        
def _extract_tar(payload, stage, limits, source_suffixes=None, source_names=(), inventory=None, select_extra=None, extra_candidate=None):
    total, kept, files, seen = 0, 0, [], set()
    staged_bytes = 0
    candidates = set()
    selected_suffixes = source_suffixes if source_suffixes is not None else {".tex", ".bib", ".bbl"}

    def required(name):
        # Inspect the lexical name only; never resolve or open an unsafe path.
        portable = name.replace("\\", "/")
        return (portable in source_names
                or pathlib.PurePosixPath(portable).name in source_names
                or pathlib.PurePosixPath(portable).suffix.lower() in selected_suffixes)

    def skip(member, name):
        if inventory is not None:
            inventory.append(dict(path=name, bytes=member.size,
                suffix=pathlib.PurePosixPath(name.replace("\\", "/")).suffix.lower() or '<none>',
                disposition='filtered', reason='unsafe_entry_skipped', source_like=False))

    with tarfile.open(fileobj=(reader := _TarReader(payload)), mode="r:") as archive:
        for count, member in enumerate(_members(archive, reader), 1):
            if count > limits.max_members:
                raise CrawlError("too many archive members", CORRUPT_SOURCE)
            # All declared member bytes count toward the archive-wide budget.
            # The per-file budget applies only to assets that enter staging.
            if member.size < 0:
                raise CrawlError(f"negative member size: {member.name}", CORRUPT_SOURCE)
            total += member.size
            if total > limits.max_unpacked_bytes:
                raise CrawlError("archive exceeds unpacked size limit", CORRUPT_SOURCE)
            # Directories are never published as files, regardless of suffix.
            # An unsafe directory name is audited, not created or followed.
            if member.isdir():
                if member.name not in {".", "./"}:
                    try:
                        relative_path(member.name)
                    except ValueError:
                        skip(member, member.name)
                continue
            try:
                name = relative_path(member.name)
            except ValueError:
                if required(member.name):
                    raise
                skip(member, member.name)
                continue
            keep = (name in source_names or pathlib.PurePosixPath(name).suffix.lower() in selected_suffixes)
            if name in seen:
                if keep or name in files:
                    raise CrawlError(f"duplicate archive path: {name}", CORRUPT_SOURCE)
                # An ambiguous optional asset must never reach the selector.
                if name in candidates:
                    target = safe_path(stage, name)
                    staged_bytes -= target.stat().st_size
                    target.unlink()
                    candidates.remove(name)
                if inventory is not None:
                    for row in inventory:
                        if row['path'] == name:
                            row.update(disposition='filtered', reason='unsafe_entry_skipped', source_like=False)
                skip(member, name)
                continue
            seen.add(name)
            if not (member.isfile() or member.isdir()) or member.sparse is not None:
                if keep:
                    raise CrawlError(f"unsafe archive entry: {name}", CORRUPT_SOURCE)
                skip(member, name)
                continue
            if keep and member.size > limits.max_file_bytes:
                raise CrawlError(f"file exceeds size limit: {name}", CORRUPT_SOURCE)
            # Classify optional assets using a bounded prefix. Filtered data
            # is read and discarded in chunks, never copied to staging.
            with archive.extractfile(member) as source:
                head = source.read(min(65536, member.size))
                extra = (not keep and select_extra is not None and
                         (extra_candidate is None or extra_candidate(name, head)))
                if keep or extra:
                    if member.size > limits.max_file_bytes:
                        raise CrawlError(f"file exceeds size limit: {name}", CORRUPT_SOURCE)
                    if staged_bytes + member.size > limits.max_staged_bytes:
                        raise CrawlError("source staging exceeds size limit", CORRUPT_SOURCE)
                    staged_bytes += member.size
                    target = safe_path(stage, name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as dest:
                        dest.write(head)
                        actual = len(head) + _copy(source, dest, limits.max_file_bytes - len(head))
                    if keep:
                        files.append(name)
                        kept += actual
                    else:
                        candidates.add(name)
                else:
                    actual = len(head) + _copy(source, None, member.size - len(head))
            if actual != member.size:
                raise CrawlError(f"truncated archive entry: {name}", CORRUPT_SOURCE)
            if inventory is not None:
                inventory.append(dict(path=name, bytes=actual,
                    suffix=pathlib.PurePosixPath(name).suffix.lower() or '<none>',
                    disposition='retained' if keep else 'filtered',
                    reason='selected_source_asset' if keep else 'suffix_not_selected',
                    source_like=False if keep else bool(_is_tex(head) or (
                        b'\0' not in head and re.search(rb'(?mi)^\s*@[A-Za-z]+\s*[{(]', head)))))
    if select_extra is not None and candidates:
        selected = set(select_extra(stage, candidates))
        if not selected <= candidates:
            raise ValueError("source selector returned undeclared archive members")
        for name in candidates - selected:
            safe_path(stage, name).unlink()
        files.extend(selected)
        for row in inventory or ():
            if row['path'] in selected:
                row.update(disposition='retained', reason='content_or_dependency_selected')
                kept += row['bytes']
        if inventory is None:
            kept += sum(safe_path(stage, name).stat().st_size for name in selected)
    return sorted(files), total, kept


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


def _gzip_size(path):
    """Decompressed size, counted in chunks without storing anything."""
    with gzip.open(path, "rb") as source:
        return _copy(source, None, sys.maxsize)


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
                   source_suffixes=None, source_names=(), select_extra=None, extra_candidate=None):
    """Return extraction fields plus output_path/message, without writing a manifest.

    Existing nonempty output is never replaced. reuse_existing permits recovery
    only when re-extraction proves every existing file byte-identical. Unknown sizes remain None on
    failure; no partial files are published. Single-file TeX is named main.tex.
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
            if pdf_only:
                result["source_format"] = "gz" if compressed else "pdf"
                files, kept = [], 0
                total = _gzip_size(archive_path) if compressed else size
                result['asset_inventory'].append(dict(path='<pdf-only-source>', bytes=total,
                    suffix='.pdf', disposition='filtered', reason='pdf_only_source', source_like=False))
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
                        files, total, kept = _extract_tar(payload, stage, limits, source_suffixes, source_names,
                                                        result['asset_inventory'], select_extra, extra_candidate)
                    elif head[257:262] == b"ustar":
                        raise CrawlError("corrupt tar header", CORRUPT_SOURCE)
                    elif _is_tex(head):
                        result["source_format"] = "gz" if compressed else "tex"
                        with (stage / "main.tex").open("wb") as dest:
                            total = _copy(payload, dest, min(limits.max_file_bytes, limits.max_unpacked_bytes,
                                                            limits.max_staged_bytes))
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

            result['archive_scan_complete'] = True
            has_tex = any(pathlib.PurePosixPath(f).suffix.lower() == ".tex" for f in files)
            if output_dir.exists() and any(output_dir.iterdir()):
                if not _same_output(output_dir, stage, files):
                    raise CrawlError("existing source differs from re-extracted source; inspect before retrying",
                                     INVALID_RESPONSE)
            else:
                os.replace(stage, output_dir)
            result.update(extract_status=OK if has_tex else EMPTY, source_files=files,
                          unpacked_total_bytes=total, kept_source_bytes=kept,
                          error_code=None if has_tex else NO_TEX_SOURCE)
    except (OSError, EOFError, tarfile.TarError, ValueError, RecursionError, CrawlError) as exc:
        result["error_code"] = (exc.error_code if isinstance(exc, CrawlError)
                                else NOT_FOUND if isinstance(exc, FileNotFoundError)
                                else CORRUPT_SOURCE)
        result["message"] = str(exc)[:300]
    return result


def _completed_source(manifest, source_dir):
    """Check cached output, including byte totals; never downgrade a terminal record."""
    try:
        if manifest.get('source_asset_policy')=='preserve-convert-v1':
            audit=read_json(safe_path(source_dir.parent,'source_assets_audit.json'))
            if (not isinstance(audit,dict) or not audit.get('archive_scan_complete')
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
        has_tex = any(p.suffix.lower() == ".tex" for p in paths)
        if (manifest["extract_status"] == OK) != has_tex:
            return False
        if manifest["extract_status"] == EMPTY and manifest.get("error_code") != NO_TEX_SOURCE:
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
    if manifest.get("extract_status") in {OK, EMPTY}:
        if not _completed_source(manifest, source):
            raise CrawlError("cached source is inconsistent; inspect before retrying", CORRUPT_SOURCE)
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
                source_asset_policy='preserve-convert-v1',source_asset_audit='source_assets_audit.json')
            audit=read_json(directory/'source_assets_audit.json') or {}
            audit.update(arxiv_id=arxiv_id,version=version,publication_error=str(exc)[:300])
            write_json_atomic(directory/'source_assets_audit.json',audit)
    else:
        result = extract_source(archive, source, limits=limits, reuse_existing=True)
    for key in ("extract_status", "source_format", "source_files", "archive_bytes",
                "unpacked_total_bytes", "kept_source_bytes", "error_code"):
        if key not in {"source_format", "archive_bytes"} or result[key] is not None:
            manifest[key] = result[key]
    for key in ('source_asset_policy', 'source_asset_audit', 'recovery_bibliography_warnings'):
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
                      and previous.get("extract_status") in (OK, EMPTY))
            timing = (measure_stage(metrics_logger, "extract", arxiv_id=arxiv_id, version=version)
                    if metrics_logger is not None else contextlib.nullcontext())
            with timing:
                result = extract_version(cfg, arxiv_id, version)
            results[version] = result
            status = result["extract_status"]
            if result["download_status"] != OK:
                status = SKIPPED
            if status == FAILED:
                errors.append(result.get("error_code"))
            if cached:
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
        raise CrawlError("one or more versions failed extraction", errors[0])
    return results
