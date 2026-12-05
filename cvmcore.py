"""cvmcore.py - archive one disclosure document from Brazil's CVM
(Comissao de Valores Mobiliarios, the securities regulator) IPE system.

Publicly listed Brazilian companies are legally required to file disclosure
documents (fatos relevantes, comunicados ao mercado, atas de assembleia,
and more) with CVM. These are served through the RAD/ENET system at
`rad.cvm.gov.br`. The normal viewer page
(`ENET/frmExibirArquivoIPEExterno.aspx?NumeroProtocoloEntrega=<id>`) renders
the real document via client-side JavaScript (a `buscarPDF(dataValue,
token, ...)` call that POSTs and base64-decodes the response) -- nothing a
plain, non-JS crawler like ArchiveBot's wget-lua can ever follow, and the
document is never linked as a plain `<a href>` anywhere in that page's
static HTML.

But CVM's own download endpoint behind that JS call is reachable directly:

    https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx
        ?Tela=ext&descTipo=IPE&CodigoInstituicao=1
        &numProtocolo=<protocolo>&numSequencia=<sequencia>&numVersao=<versao>

Confirmed live: a plain, unauthenticated GET on this URL returns the real
file (PDF or other format) with `Access-Control-Allow-Origin: *` -- no
Referer, no cookie, no token needed at all (simpler than this warrior
family's kci-grab, which at least needed a Referer header).

The one piece that could not be derived from the viewer page is
`numSequencia` -- but CVM's OWN Portal de Dados Abertos
(dados.cvm.gov.br) already publishes it, pre-computed, as part of the
`Link_Download` column of its yearly "CIA_ABERTA/DOC/IPE" open dataset
(confirmed live, a real CSV row's `Link_Download` value is exactly this
URL template with real numbers filled in) -- see cvm_items.py, the
companion seeder, which parses that dataset directly rather than
reverse-engineering anything. This project's job is just to fetch the
URLs that dataset already names; no bypass of anything is needed anywhere
in this chain.
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request

DOWNLOAD_URL_FMT = (
    "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx"
    "?Tela=ext&descTipo=IPE&CodigoInstituicao=1"
    "&numProtocolo=%s&numSequencia=%s&numVersao=%s"
)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
     "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 cvm-grab/0.1")
LINK_RE = re.compile(
    r"numProtocolo=(\d+)&numSequencia=(\d+)&numVersao=(\d+)")

# Outlinks: CVM filings are PDFs (any other format the open dataset lists is
# vanishingly rare), with no HTML page in this project's chain at all --
# everything else in this file goes straight from a download URL to a raw
# document. Most of a PDF's own content is FlateDecode-compressed and
# unreadable by a plain byte scan, but a hyperlink's actual target lives in
# its `/URI (...)` annotation object, which PDF writers virtually always
# leave as a plain, uncompressed dictionary entry even when the page content
# stream around it is compressed -- confirmed live: sampling 16 real
# documents pulled from CVM's own open dataset (one of them a real, random
# 2026 filing, not a hand-picked example) found one with two real `/URI`
# annotations (an investor-relations site and CVM's own web portal) and
# zero in the other 15, i.e. a real, if modest, hit rate, with zero false
# positives -- unlike a naive "scan the whole file for an http:// looking
# string", which this project's first attempt at this tried and which
# surfaces nothing but PDF XMP metadata boilerplate (ns.adobe.com,
# purl.org/dc/elements, w3.org's RDF namespace -- present in literally every
# PDF ever produced by common tools) instead of a single real link, even on
# a document that otherwise had two.
PDF_URI_RE = re.compile(rb"/URI\s*\(((?:\\.|[^()])*)\)")


def extract_outlinks(body):
    """Real hyperlink targets from a PDF's own `/URI` annotations -- see
    the comment above PDF_URI_RE. Only `http(s)://` targets are kept
    (`/URI` can also hold `mailto:`/other schemes, which aren't a web
    outlink); each PDF string literal's own `\\(`/`\\)`/`\\\\` escapes are
    unescaped first so a URL containing a literal parenthesis isn't cut
    short at the PDF syntax's own unrelated escape character."""
    if not body:
        return []
    out = set()
    for raw in PDF_URI_RE.findall(body):
        try:
            text = raw.replace(rb"\(", b"(").replace(rb"\)", b")") \
                .replace(rb"\\", b"\\").decode("utf-8", "replace")
        except Exception:
            continue
        if text.startswith("http://") or text.startswith("https://"):
            out.add(text)
    return sorted(out)


def parse_link_download(url):
    """Pull (protocolo, sequencia, versao) out of a real `Link_Download`
    value from CVM's own open dataset. Returns None if the URL doesn't
    match the expected template (so a caller can skip/flag it rather than
    silently mis-seeding)."""
    m = LINK_RE.search(url)
    if not m:
        return None
    return m.group(1), m.group(2), m.group(3)


def http_get(url, warc=None, timeout=30, log=print, max_retries=4):
    import urllib.parse
    headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    request_line = "GET %s HTTP/1.1" % path
    request_headers = (
        [("Host", parsed.netloc)]
        + list(headers.items())
        + [("Connection", "close")]
    )
    tries = 0
    ip = None
    while True:
        tries += 1
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                resp_headers = dict(resp.getheaders())
                body = resp.read()
                try:
                    ip = resp.fp.raw._sock.getpeername()[0]
                except Exception:
                    ip = None
        except urllib.error.HTTPError as exc:
            status = exc.code
            resp_headers = dict(exc.headers or {})
            body = exc.read()
        except (OSError, TimeoutError) as exc:
            if tries >= max_retries:
                raise
            log("  retrying %s after %r (%d/%d)" % (url, exc, tries, max_retries))
            time.sleep(min(2 ** tries, 30))
            continue

        if (status == 429 or status >= 500) and tries < max_retries:
            wait = min(2 ** tries, 30)
            ra = resp_headers.get("Retry-After") or resp_headers.get("retry-after")
            if ra and str(ra).isdigit():
                wait = min(int(ra), 60)
            log("  retrying %s after HTTP %d (%d/%d)" % (url, status, tries, max_retries))
            time.sleep(wait)
            continue
        break

    if warc is not None:
        status_line = "HTTP/1.1 %d %s" % (status, "OK" if status == 200 else "")
        head_lines = [status_line] + ["%s: %s" % (k, v) for k, v in
                                      resp_headers.items()]
        http_head = ("\r\n".join(head_lines) + "\r\n\r\n").encode("utf-8", "replace")
        ctype = resp_headers.get("Content-Type") or \
            resp_headers.get("content-type") or "application/octet-stream"
        warc.write_record("response", url, body, ctype, http_head=http_head,
                          ip=ip, request_line=request_line,
                          request_headers=request_headers)
    return status, resp_headers, body


def archive_document(protocolo, sequencia, versao, warc=None, delay=0.0,
                     log=print, outlinks_path=None):
    """Archive one IPE document, identified by the three numeric fields
    CVM's own open dataset provides in its `Link_Download` column.

    Returns a dict with `status` one of:
      archived    -- a real, non-empty file was fetched (any content type
                     -- most are PDF, but CVM's own dataset also lists
                     some other formats for this document category)
      not_found   -- CVM returned an error/empty response for this
                     protocolo/sequencia/versao combination
      failed      -- a transient issue (non-200, non-404-like status)
    """
    url = DOWNLOAD_URL_FMT % (protocolo, sequencia, versao)
    status, headers, body = http_get(url, warc=warc, log=log)
    time.sleep(delay)

    if status == 200 and body:
        ctype = headers.get("Content-Type") or headers.get("content-type") or ""
        disposition = headers.get("Content-disposition") or \
            headers.get("Content-Disposition") or ""
        outlinks = extract_outlinks(body)
        if outlinks_path and outlinks:
            with open(outlinks_path, "a", encoding="utf-8") as fh:
                for link in outlinks:
                    fh.write(link + "\n")
        return {"protocolo": protocolo, "sequencia": sequencia, "versao": versao,
                "status": "archived", "bytes": len(body), "content_type": ctype,
                "filename": _filename_from_disposition(disposition), "url": url,
                "outlinks": outlinks}
    if status == 404 or (status == 200 and not body):
        # A real "this protocolo/sequencia/versao doesn't exist" signal --
        # 404 from the endpoint itself, or a 200 with an empty body (seen
        # for a handful of combinations during manual testing, behaving
        # like a soft not-found rather than a real error).
        return {"protocolo": protocolo, "sequencia": sequencia, "versao": versao,
                "status": "not_found", "http_status": status}
    # Anything else (500, 503, ...) is treated as transient/failed, not a
    # confirmed absence -- a real CVM server hiccup must not be recorded
    # the same as "this document doesn't exist", since the latter would
    # wrongly stop a retry that could otherwise succeed.
    return {"protocolo": protocolo, "sequencia": sequencia, "versao": versao,
            "status": "failed", "http_status": status}


def _filename_from_disposition(disposition):
    m = re.search(r'filename=([^;]+)', disposition or "")
    return m.group(1).strip().strip('"') if m else None
