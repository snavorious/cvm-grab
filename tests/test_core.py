import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))
import cvmcore as C


class _FakeResp:
    def __init__(self, body, status=200, headers=None):
        self._body = body
        self.status = status
        self._headers = headers or {"Content-Type": "application/pdf"}

    def read(self):
        return self._body

    def getheaders(self):
        return list(self._headers.items())

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_parse_link_download_extracts_three_fields():
    url = ("https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx"
          "?Tela=ext&descTipo=IPE&CodigoInstituicao=1"
          "&numProtocolo=1473614&numSequencia=998320&numVersao=1")
    assert C.parse_link_download(url) == ("1473614", "998320", "1")


def test_parse_link_download_returns_none_for_unrecognized_url():
    assert C.parse_link_download("https://example.com/not-a-cvm-link") is None


def test_archive_document_success(monkeypatch):
    body = b"%PDF-1.7 fake pdf bytes"

    def fake_urlopen(req, timeout=None):
        return _FakeResp(body, headers={
            "Content-Type": "application/pdf",
            "Content-disposition": "attachment; filename=001023000101011.pdf"})

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    result = C.archive_document("1473614", "998320", "1", delay=0)
    assert result["status"] == "archived"
    assert result["bytes"] == len(body)
    assert result["content_type"] == "application/pdf"
    assert result["filename"] == "001023000101011.pdf"
    assert "numProtocolo=1473614" in result["url"]
    assert result["outlinks"] == []


def test_archive_document_writes_outlinks_sidecar(monkeypatch, tmp_path):
    # A real shape: a PDF with two genuine /URI link annotations, matching
    # what live sampling of CVM's own open dataset found (see
    # cvmcore.PDF_URI_RE's own comment) -- an investor-relations site and
    # CVM's own web portal, both real.
    body = (b"%PDF-1.7\n1 0 obj<</Annots[2 0 R]>>endobj\n"
           b"2 0 obj<</Subtype/Link/A<</URI(https://ri.cobasi.com.br/)>>>>endobj\n"
           b"3 0 obj<</Subtype/Link/A<</URI(https://cvmweb.cvm.gov.br/)>>>>endobj\n")

    def fake_urlopen(req, timeout=None):
        return _FakeResp(body, headers={"Content-Type": "application/pdf"})

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    outlinks_path = str(tmp_path / "outlinks.txt")
    result = C.archive_document("1", "2", "3", delay=0,
                                outlinks_path=outlinks_path)
    assert result["outlinks"] == [
        "https://cvmweb.cvm.gov.br/", "https://ri.cobasi.com.br/"]
    written = open(outlinks_path).read().splitlines()
    assert sorted(written) == result["outlinks"]


def test_extract_outlinks_pdf_uri_annotations():
    """Real shape confirmed by live-sampling CVM's own open dataset (see
    cvmcore.PDF_URI_RE): most real filings have zero /URI annotations at
    all (their content lives in compressed streams this can't and doesn't
    try to read), but when a link annotation exists it is reliably a plain,
    uncompressed dictionary entry. mailto: and other non-web schemes are not
    a web outlink and must not be extracted; a PDF string literal's own
    backslash-escaped parenthesis must not truncate a real URL early."""
    body = (b"/URI (https://ri.cobasi.com.br/)\n"
           b"/URI(https://cvmweb.cvm.gov.br/)\n"
           b"/URI (mailto:ri@example.com.br)\n"
           b"/URI (https://example.com/path\\(escaped\\)/page)\n")
    assert C.extract_outlinks(body) == [
        "https://cvmweb.cvm.gov.br/",
        "https://example.com/path(escaped)/page",
        "https://ri.cobasi.com.br/",
    ]
    assert C.extract_outlinks(b"") == []
    assert C.extract_outlinks(b"%PDF-1.7 no links here at all") == []


def test_archive_document_not_found_on_404(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise C.urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    result = C.archive_document("999999", "999999", "1", delay=0)
    assert result["status"] == "not_found"
    assert result["http_status"] == 404


def test_archive_document_not_found_on_empty_200_body(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeResp(b"", status=200)

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    result = C.archive_document("1", "1", "1", delay=0)
    assert result["status"] == "not_found"


def test_archive_document_failed_on_server_error(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise C.urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    result = C.archive_document("1", "1", "1", delay=0)
    assert result["status"] == "failed"
    assert result["http_status"] == 503


def test_http_get_retries_on_network_error(monkeypatch):
    attempts = {"n": 0}

    def fake_urlopen(req, timeout=None):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise OSError("connection reset")
        return _FakeResp(b"ok")

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    status, headers, body = C.http_get("https://example.com/x")
    assert status == 200
    assert body == b"ok"
    assert attempts["n"] == 3


def test_http_get_records_warc(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeResp(b"content", headers={"Content-Type": "application/pdf"})

    monkeypatch.setattr(C.urllib.request, "urlopen", fake_urlopen)

    class FakeWarc:
        def __init__(self):
            self.records = []

        def write_record(self, rtype, target, payload, ctype, **kw):
            self.records.append((rtype, target, ctype))

    warc = FakeWarc()
    url = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?x=1"
    C.http_get(url, warc=warc)
    assert warc.records == [("response", url, "application/pdf")]


def test_filename_from_disposition():
    assert C._filename_from_disposition(
        'attachment; filename=foo.pdf') == "foo.pdf"
    assert C._filename_from_disposition('attachment; filename="bar.pdf"') == "bar.pdf"
    assert C._filename_from_disposition(None) is None
    assert C._filename_from_disposition("") is None
