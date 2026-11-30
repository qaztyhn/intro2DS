import io
import json
import urllib.error
from pathlib import Path

import pytest

from m1.src.tools import recover_sources as module
from m1.src.tools.audit_sources import audit_run


class Response(io.BytesIO):
    def __init__(self, body, length=None):
        super().__init__(body)
        self.headers={'Content-Length':str(len(body) if length is None else length)}


def setup_network(monkeypatch, responses):
    pending=iter(responses);calls=[]
    def open_request(request,timeout):
        calls.append(request.full_url)
        result=next(pending)
        if isinstance(result,Exception):raise result
        return result
    monkeypatch.setattr(module.urllib.request,'urlopen',open_request)
    monkeypatch.setattr(module.DOWNLOAD_THROTTLE,'wait',lambda:None)
    monkeypatch.setattr(module.time,'sleep',lambda _:None)
    return calls


def test_transient_and_truncated_downloads_do_not_publish_partial_archive(tmp_path,monkeypatch):
    calls=setup_network(monkeypatch,[urllib.error.URLError('transient'),Response(b'bad',20),Response(b'complete')])
    dest=tmp_path/'source.archive'
    record=module.download_original_archive('https://export.arxiv.org/src/2507.00001v1',dest)
    assert len(calls)==3 and record['attempts']==3
    assert dest.read_bytes()==b'complete'
    assert (tmp_path/'source.archive.partial-2').read_bytes()==b'bad'


def test_existing_archive_is_never_overwritten(tmp_path,monkeypatch):
    calls=setup_network(monkeypatch,[])
    dest=tmp_path/'source.archive';dest.write_bytes(b'original')
    with pytest.raises(FileExistsError):module.download_original_archive('https://example.org',dest)
    assert not calls and dest.read_bytes()==b'original'


def test_permanent_http_failure_does_not_retry(tmp_path,monkeypatch):
    error=urllib.error.HTTPError('https://example.org',404,'not found',{},None)
    calls=setup_network(monkeypatch,[error])
    with pytest.raises(urllib.error.HTTPError):module.download_original_archive('https://example.org',tmp_path/'source.archive')
    assert len(calls)==1 and not (tmp_path/'source.archive').exists()


def test_http_error_retry_after_is_honored_before_success(tmp_path, monkeypatch):
    url = "https://example.org/source"
    error = urllib.error.HTTPError(url, 503, "busy", {"Retry-After": "42"}, None)
    calls = setup_network(monkeypatch, [error, Response(b"complete")])
    delays = []
    monkeypatch.setattr(module.time, "sleep", delays.append)
    destination = tmp_path / "source.archive"
    record = module.download_original_archive(url, destination)
    assert calls == [url, url]
    assert delays == [42] and record["attempts"] == 2
    assert destination.read_bytes() == b"complete"


def test_oversized_response_is_not_published(tmp_path,monkeypatch):
    setup_network(monkeypatch,[Response(b'x',257*1024*1024)])
    with pytest.raises(ValueError,match='256 MiB'):
        module.download_original_archive('https://example.org',tmp_path/'source.archive')
    assert not (tmp_path/'source.archive').exists()


def test_recovery_provenance_uses_published_download_path(tmp_path, monkeypatch):
    payload = br'\documentclass{article}\begin{document}Example.\end{document}'
    setup_network(monkeypatch, [Response(payload)])
    output = tmp_path / 'recovered'
    result = module.recover_version({'arxiv_id': '2507.00001', 'version': 2}, output, download=True)
    paper = output / 'papers/2507-00001'
    version = paper / 'versions/v2'
    assert result['status'] == 'recovered' and not result['validation']
    provenance = json.loads((version / 'recovery_provenance.json').read_text())
    assert Path(provenance['archive']) == (version / 'source.archive').resolve()
    assert (version / 'source.archive').read_bytes() == payload
    assert Path(provenance['extraction']['output_path']) == version / 'original_assets'
    metadata = json.loads((paper / 'metadata.json').read_text())
    assert (metadata['versions'], metadata['latest_version'], metadata['revised_dates']) == ([2], 2, None)
    manifest_path = version / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    assert output / manifest['archive_path'] == version / 'source.archive'
    # Older recovered versions only record the archive in their provenance.
    manifest['archive_path'] = None
    manifest_path.write_text(json.dumps(manifest))
    report = audit_run(output)
    assert report['versions'][0]['archive_available']
    assert report['versions'][0]['policy'] == module.SOURCE_ASSET_POLICY
    assert report['retry_plan'] == []


@pytest.mark.parametrize("location", ["manifest_path", "recovery_local", "provenance_path"])
def test_changed_recovery_archive_is_never_in_retry_plan(tmp_path, monkeypatch, location):
    payload = br'\documentclass{article}\begin{document}Example.\end{document}'
    output = tmp_path / 'recovered'
    version = output / 'papers/2507-00001/versions/v1'
    item = {'arxiv_id': '2507.00001', 'version': 1}
    if location == 'provenance_path':
        archive = tmp_path / 'original.archive'
        archive.write_bytes(payload)
        item['archive'] = str(archive)
    else:
        setup_network(monkeypatch, [Response(payload)])
        archive = version / 'source.archive'
    row = module.recover_version(item, output, download=location != 'provenance_path')
    assert row['status'] == 'recovered'
    if location == 'recovery_local':
        path = version / 'manifest.json'
        manifest = json.loads(path.read_text())
        manifest['archive_path'] = None
        path.write_text(json.dumps(manifest))
    assert audit_run(output)['versions'][0]['archive_available']

    archive.write_bytes(payload.replace(b'Example.', b'Changed.'))
    report = audit_run(output)
    assert report['versions'][0]['review_reasons'] == ['archive_hash_mismatch']
    assert not report['versions'][0]['archive_available']
    assert 'archive' not in report['retry_plan'][0]
