# Submission notes: cvm-grab

## 0. Why this, why now

Found while continuing this session's open-ended search for sites
sharing KCI's profile: a government-run database where the real content
is hidden behind client-side JavaScript with no plain link a non-JS
crawler can see, but which turns out to be reachable directly once the
real chain is traced by hand. A Stack Overflow answer about CVM's viewer
page (`frmExibirArquivoIPEExterno.aspx`) led to a third-party API
provider's own documentation, which revealed a second, much simpler
direct-download endpoint (`frmDownloadDocumento.aspx`) -- confirmed live
to work with a plain unauthenticated GET. The one missing piece
(`numSequencia`) turned out to already be published by CVM itself, in its
own open-data CSV dataset -- confirmed live by downloading a real year's
file and finding the exact URL template, fully filled in, in its
`Link_Download` column.

## 1. What this project is, in brief

Two repositories, the same two-stage shape every project in this warrior
family uses:

* `cvm-items` (seeder): downloads CVM's own yearly CSV datasets
  (`dados.cvm.gov.br/.../ipe_cia_aberta_<year>.zip`, 2003-present,
  confirmed live) and extracts the three numeric fields from each row's
  `Link_Download` URL -- no ID-space sweep or frontier detection needed
  at all, unlike every other seeder in this warrior family, since CVM's
  own dataset already IS the complete, authoritative item list.
* `cvm-grab` (this repo): consumes `doc:<protocolo>:<sequencia>:<versao>`
  items and fetches the real file directly from
  `frmDownloadDocumento.aspx`.

## 2. Test status

```
$ python3 -m pytest tests/   # cvm-grab: 16 tests, all pass
                             #   (9 cvmcore, 7 pipeline)
$ python3 -m pytest tests/   # cvm-items: 8 tests, all pass
```

All offline (mocked HTTP responses); pass on a fresh clone.

**Live-verified against the real site, not just unit-tested**:
`archive_document()` was run directly against a real, current filing
(protocolo 1473614, sequencia 998320, versao 1, pulled from a real 2026
CSV row) -- correctly archived a genuine 6,435,986-byte PDF (`%PDF-1.7`
magic bytes confirmed in the raw bytes, despite the server's own
`Content-Type` header misleadingly saying `text/html`). The resulting
WARC (3 records: warcinfo, response, request) was confirmed readable via
`warcio`'s own `ArchiveIterator`, with the response record's byte length
matching the real PDF exactly.

`cvm_items.py`'s dataset parsing was run live against the real 2024
dataset: 49,838 real items extracted from a genuine 17.3 MB CSV, zero
rows with an unparseable `Link_Download` (the dataset's own URL template
has been stable).

A real design bug was caught and fixed during this live testing, not
just left to a mock: the first version of `archive_document()` classified
HTTP 500 the same as 404 (`not_found`). Live testing showed CVM's
endpoint can plausibly return non-404 error statuses for reasons that
have nothing to do with a document genuinely not existing (a transient
server issue, a rate-limit response, ...), so treating any non-404,
non-200 status as a confirmed absence would have permanently mis-recorded
retryable failures as "this document doesn't exist" -- fixed by only
treating 404 (or a 200 with an empty body) as `not_found`, everything
else as `failed` and eligible for retry.

**`run-warrior3`-equivalent validation: done.** The actual, unmodified
`run-pipeline3` (seesaw-kit 0.10.3) was run against this project, live,
end to end, against the real live site -- only the tracker (a local mock
HTTP server) and the upload target (a local `rsync --daemon`) were
mocked. One real item (`doc:1473614:998320:1`, the same real filing used
above) went through the complete pipeline: fetched the real 6.4MB PDF
from the live site, archived correctly, produced a real 5,283,754-byte
WARC (confirmed readable via `warcio`'s own `ArchiveIterator` afterward:
3 records, warcinfo + response + request), uploaded it via a real rsync
transfer under the correct `<prefix>-<hash>-<timestamp>.<project>.
<dict_id>.warc.gz` naming convention, and got a real tracker `done`
confirmation.

## 3. A genuine nuance worth stating plainly

Unlike KCI, CVM's broader open-data ecosystem is not pure neglect: CVM
*does* offer an official bulk-access tool ("Download Múltiplo de Cias
Abertas") for this same document category, gated behind free account
registration with CVM. This project does not use that tool or need an
account -- the path used here (CVM's own already-public CSV dataset, plus
the download endpoint it already names) requires no registration and no
credential of any kind, and was confirmed independently of that official
tool. It's included here for honesty: this is not a case of "CVM offers
no way to get this data at all", it's "CVM happens to also publish an
even more directly usable path than their own official bulk tool,
requiring no sign-up."

## 4. Still open

* **No real tracker, channel, or project id.**
* **Scale**: ~50,000 documents/year across roughly two dozen years of
  data puts the realistic total in the high hundreds of thousands to low
  millions -- not surveyed exhaustively in this pass (only the single
  2024 CSV was actually downloaded and parsed in full).
* **Other CVM document categories** (DFP financial statements, ITR
  quarterly reports, FRE reference forms) are mentioned in CVM's own open
  data portal and likely follow a similar `frmDownloadDocumento.aspx`
  pattern, but were not verified live in this pass -- this project is
  scoped specifically to the IPE ("Periódicos e Eventuais") category,
  which was the one fully confirmed end-to-end.
