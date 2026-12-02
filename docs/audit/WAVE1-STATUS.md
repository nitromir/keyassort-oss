# Wave 1/2 implementation status

Date: 2026-12-02. This supersedes the implementation-status counts in
`feature-matrix.md`; the matrix remains the pre-implementation audit snapshot
(174 vendor features, .NET mapping, evidence).

## Verification

- Full suite: **252 passed, 1 skipped** (`PYTHONPATH=src python -m pytest -o addopts="" -q`).
- KeyAssort 3.2.5 opened a project written by our clustering path
  (`cluster-test3.kap`): 1,614 visible clusters, strength 3, no error dialog,
  no repair prompt. The file was opened after our P0 indexes were added.
- Live engine tabs: Yandex empty, Google shows the reference numbers
  (`play.google.com` 7,272 mentions / 2,765 phrases), so `SearchSystem`
  1=Yandex, 2=Google is confirmed.
- `.kap` write compatibility from the earlier audit still holds; the new
  `ka_*` indexes are additive and KeyAssort accepted them.

## Implemented modules

| Module | Files | Tests | What is covered |
| --- | --- | --- | --- |
| SERP data | `serp.py` | `test_serp.py` | `SprUrls`/`UrlsAll` import/export, top URLs, replacement write path, URL GC |
| Cleaning | `cleaning.py` | `test_cleaning.py` | stop words, implicit duplicates, find/replace, boolean filter, colours, trash/restore |
| Formats | `formats.py` | `test_formats.py` | KC4 read/import, Key Collector XML, three-sheet XLSX, structure TXT, positions import, merge, SERP CSV |
| Positions/niche | `positions.py`, `niche.py` | `test_positions.py` | position columns/history/competitors/report, top thematic (mentions + phrases), group/cluster top URLs |
| Clustering | `clustering.py` | `test_clustering.py` | soft/middle/hard, strength, migration, markers, TOP-N, exclusions, expansion, compare tops, DB writer |
| Collection | `collect.py` | `test_collect.py` | XMLRiver SERP/Wordstat/suggestions, proxy transport, captcha detection, stop/skip |
| Performance | `db.py`, `kap.py`, `exporter.py` | `test_perf.py` | indexes, read cache, FTS5 sidecar, streaming CSV/XLSX; 500k targets met |
| CLI | `cli.py` | `test_cli.py` | commands for all modules above |
| Web | `web/app.py`, templates | `test_web.py` | cluster tree, niche top page, existing editor |

## Vendor feature IDs now backed by code and tests

- Cleaning: CLN-01, CLN-02, CLN-03, CLN-05, CLN-08, CLN-09, CLN-12; partial
  CLN-06, CLN-07, CLN-10, CLN-11.
- Clustering: CLU-01, CLU-02, CLU-03, CLU-04, CLU-05, CLU-06, CLU-09, CLU-10,
  CLU-11, CLU-13, CLU-16, CLU-18; partial CLU-08, CLU-14, CLU-15, CLU-19.
- Positions: POS-02, POS-04, POS-05, POS-06, POS-09, POS-11, POS-13; partial
  POS-03, POS-08, POS-12.
- Niche: NIC-01, NIC-02, NIC-03, NIC-05, NIC-07; partial NIC-04, NIC-06.
- Import/export: IO-02, IO-05, IO-06, IO-07, IO-08, IO-13, IO-15, IO-16,
  IO-17, IO-18, IO-19, IO-21, IO-27; partial IO-01, IO-09, IO-10, IO-12,
  IO-14, IO-20, IO-23, IO-24.
- Collection: COL-01, COL-02, COL-04, COL-06, COL-07, COL-11; partial
  COL-03, COL-08, COL-10, COL-12, COL-14, COL-16, COL-18.
- Performance: PRF-02, PRF-15; PRF-01/PRF-09/PRF-10 remain partial.

## Remaining gaps

- Clustering by site (CLU-07), strength preview (CLU-12), synonym/transliteration
  tolerance (CLU-17).
- Extended/numeric filters (CLN-06), explicit no-SERP filter (CLN-07), heading
  search (CLN-10), mark operations (CLN-11).
- Position column duplication (POS-03), extended history UI (POS-08), URL-part
  analysis (POS-10).
- Marking phrases in the TOP window (NIC-04), dedicated TOP-by-group export
  (NIC-06).
- Structure import with parameters (IO-09), re-import/update workflow (IO-10),
  hotkeys (IO-14), marked-only export (IO-20), TOP URLs export (IO-23), SERP
  export setting (IO-24).
- Collection: frequency filter (COL-03), balance (COL-13), delayed Yandex mode
  (COL-15), Wordstat grouping (COL-17), similar questions (COL-05).
- Settings UI (SET-05..SET-07), sorting scopes (SET-18), notifications
  (SET-19), and full dual-pane WinForms-like workflow parity.

## Divergences that remain explicit

- Hard clustering is a pairwise clique; the vendor wording could mean a common
  intersection. This is the first golden-corpus calibration target.
- Clustering is pure URL overlap; CLU-17 is not implemented.
- `StrongClustering` stores the applied numeric strength; the vendor's 2..3
  mapping is still inferred.
- KC4 schema is heuristic because no real `.kc4` sample was available; XML
  Key Collector names are inferred from metadata.
- Collection endpoints are XMLRiver-compatible but the exact account URL is
  caller-provided; no live network tests are in the suite.
