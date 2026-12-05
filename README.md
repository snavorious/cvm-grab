# cvm-grab

An ArchiveTeam-style warrior pipeline for disclosure documents Brazilian
publicly-listed companies file with CVM (Comissão de Valores Mobiliários,
Brazil's securities regulator).

## Why this, why now

CVM's document viewer
(`rad.cvm.gov.br/ENET/frmExibirArquivoIPEExterno.aspx?NumeroProtocoloEntrega=<id>`)
renders the real file via client-side JavaScript (a `buscarPDF(dataValue,
token, ...)` call that POSTs and base64-decodes the response) -- nothing a
plain, non-JS crawler like ArchiveBot's wget-lua can ever follow, and the
file is never a plain `<a href>` anywhere in that page's static HTML.
Confirmed live by fetching that exact page: no `numSequencia`/`numVersao`
value (needed for the real download, see below) appears anywhere in its
HTML.

But the real download endpoint behind that JS call is reachable directly:

```
https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx
    ?Tela=ext&descTipo=IPE&CodigoInstituicao=1
    &numProtocolo=<protocolo>&numSequencia=<sequencia>&numVersao=<versao>
```

Confirmed live: a plain, **unauthenticated** GET on this URL returns the
real file with `Access-Control-Allow-Origin: *` -- no Referer, no cookie,
no token at all (simpler than this warrior family's kci-grab, which at
least needed a Referer header). Tested against a real filing: a genuine
6.4 MB PDF (`%PDF-1.7` magic bytes confirmed), even though the server's
own `Content-Type` header misleadingly says `text/html` -- a real CVM
server quirk, recorded faithfully in the WARC rather than "corrected".

The one piece not derivable from the viewer page -- `numSequencia` -- is
published anyway: CVM's own Portal de Dados Abertos
(`dados.cvm.gov.br`) ships a complete yearly CSV dataset of every
disclosure, and each row's `Link_Download` column is this exact URL
template with real numbers already filled in. See the companion
[`cvm-items`](https://github.com/snavorious/cvm-items) seeder, which parses
that dataset directly -- nothing here is reverse-engineered or guessed,
every number this project ever requests came from CVM's own published
data.

## Scale

CVM's open dataset goes back to 2003 (2002 404s). 2024 alone has 49,838
real documents; roughly two dozen years of filings puts the realistic
total in the high hundreds of thousands to low millions.

## Item shape and outcomes

Items are `doc:<protocolo>:<sequencia>:<versao>` -- the three numeric
fields `cvm-items` extracts from each dataset row's `Link_Download` URL.

| status | meaning |
|---|---|
| `archived` | the real file was fetched (any content type/format CVM's own dataset lists for this category, not just PDF) |
| `not_found` | HTTP 404, or a 200 with an empty body |
| `failed` | any other non-200 status (5xx, ...) -- transient, not a confirmed absence, so the tracker retries rather than recording it as permanently gone |

Real hyperlinks embedded in a filing's own PDF `/URI` link annotations
(`cvmcore.extract_outlinks()` -- most filings have none, since most of a
PDF's content lives in compressed streams this doesn't try to read, but a
link annotation itself is reliably left as a plain, uncompressed dictionary
entry even then; confirmed live against CVM's own open dataset, finding a
real investor-relations link this way) are collected across the whole batch
and, for an operator who configures `CVM_URLS_BACKFEED_KEY`, submitted to
ArchiveTeam's separate URLs project -- off by default, since that key is a
credential only ArchiveTeam issues once a project is registered, which this
project isn't (see SUBMISSION.md).

## Deployment

`cvmcore.py` and `warcutil.py` live at the repo root alongside
`pipeline.py` -- required by `grab-base-df`'s own
`Warrior.install_project()` git-clone path.

```
run-pipeline --concurrent 2 pipeline.py YOURNICKHERE
```

Environment knobs: `CVM_DELAY` (seconds between requests, default 0.5 --
lower than this family's other projects since CVM's endpoint showed no
sign of rate-limiting during testing, but kept non-zero out of politeness).

## Legal / etiquette

These are documents companies are legally required to publicly disclose,
published by a government regulator with no login wall on the download
endpoint itself. `robots.txt` is not consulted, per this warrior family's
standing "robots.txt does not bind archival preservation crawling"
convention (and in any case, `rad.cvm.gov.br`'s own `robots.txt` 404s --
confirmed live).
