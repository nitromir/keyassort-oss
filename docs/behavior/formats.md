# Formats and import/export behavior protocol (IO-01 .. IO-27)

Status: **export schemas verified against KeyAssort 3.2.5 artifacts**; import
paths partially verified. Owner: formats agent.
Oracle: KeyAssort 3.2.5 `Файл → Импорт` and `Файл → Экспорт (из правой части)`.
Ours: `src/keyassort/formats.py`, `importer.py`, `serp.py`, `cli.py`.

Golden parity tests: `tests/test_formats_parity.py`. Fixtures:
`tests/fixtures/golden/`.

## Oracle artifacts and what they prove

| Artifact | Operation | Evidence |
| --- | --- | --- |
| `D:/Temp/ka-ui-test/marked.xlsx` | Excel export, checked-phrase filter on | 939-row structure sheet, 462 groups, 1 phrase |
| `D:/Temp/ka-ui-test/top-4479.xlsx` | `ТОП по группе` for cluster 4479 | 90 rows, 9 phrases, 52 URLs |
| `D:/Temp/ka-ui-test/serp-top5.csv` | SERP export, setting TOP=5 | 69,476 rows, 13,889 phrases |
| `docs/audit/sources/samples/export.xlsx` | published sample (older build) | 1,809 phrases, 6 roots, outline rows |
| `docs/audit/sources/samples/1.csv`, `2.xlsx` | position-import samples | 389 phrases, 4 dates |
| `docs/audit/screenshots/02-menu-file.png`, `03-menu-file-import.png` | menu labels | exact item names |

The export source is always the right pane: the menu item is
`Экспорт ( из правой части )` and the manual says «экспорт созданной структуры
в правой части». The left pane (`Phrases` rows without a `ResTable` row) is
never exported by the three-sheet or TOP writers.

### Checked-row filter (IO-20)

`marked.xlsx` contains all seven roots, all 462 groups and exactly one phrase
row: `field service software` (`Phrases.Marker` was 1 at export time). Groups
with zero exported phrases are still written, and the group counters count
exported phrases only (`АНГЛИЙСКИЙ` = `214/1`, the group itself = `1` while it
holds 17 phrases). The filter therefore applies to phrases, not to the tree.

The .NET metadata shows the same option in every exporter:
`KeyAssort.Export.ExportToExcel` and `ExportXmlFormatKC` both carry
`ExportOnlyChecked`; `ExportXmlFormatKC` additionally carries
`checkedIds` (`docs/dotnet-dump.txt`). `formats.export_three_sheet` exposes
this as `marked_only=True` plus an OSS-only `group_ids` subset (the KC export
has group-level checked ids; the Excel export only exposes the phrase filter).

## Three-sheet XLSX export (IO-16, IO-21, IO-22, IO-24)

Verified cell-for-cell against `marked.xlsx`; the parity test compares every
cell, sheet name, column width, auto-filter and header style.

### Sheet `Ключевые фразы`

Header: `№`, `Фраза`, `Категория`, `кол-во фраз в группе`, `(WS)`, `"_WS"`,
`CPCYD`. Header style: bold, solid fill `C0C0C0`, no borders, `General`
number format. Widths `A=5, B=60, C=30, D=10`; auto-filter `A1:G1`.

Rows: one per exported phrase, grouped by group in tree order. `№` is the
1-based group ordinal (repeated for every phrase of the group), `Категория`
is the full path joined with `/` (`АНГЛИЙСКИЙ/field service software`),
`кол-во фраз в группе` is the number of exported phrases in that group.
`(WS)` = `ParValueImp.P_N2` (max search volume), `"_WS"` = `P_N1` (min),
`CPCYD` = `P_N4` (CPC); integral values are written as integers.

### Sheet `Структура`

Header: `Фраза`, `кол-во`, `(WS)`, `"_WS"`, `CPCYD`, `URL1` … `URL10`;
width `A=60`; no auto-filter. Layout (byte-exact, rows 1-939 of the oracle):

1. header row;
2. two blank rows;
3. for every root: root row `[name, "groups/phrases", None, subtree P_N1]`,
   one blank row, direct phrase rows, one block per child group, one blank
   row;
4. child block: `[name, str(exported direct phrases), None, subtree P_N1,
   None, up to 10 group URLs]`, then its phrase rows
   `[text, None, P_N2, P_N1, P_N4, URL1..URL10]`, then one blank row;
5. after the last root: three blank rows and the footer
   `Отчёт сгенерирован в программе KeyAssort © 2019`.

`groups/phrases` counts descendant groups and exported phrases of the
subtree; `subtree P_N1` sums `P_N1` over the exported phrases. Group URLs are
the most frequent URLs across the subtree phrases (ties: first occurrence).
Deep nesting repeats the same block pattern; the oracle only shows two
levels.

The published sample (older build) additionally writes outline levels and
hides rows; 3.2.5 does not, so neither do we.

### Sheet `ТОП тематики`

Header `№`, `Домен`, `Запросов в ТОП`; widths `A=5, B=40, C=20`. Rows are
domains mentioned by at least 10 exported phrases, sorted by mention count
descending then domain ascending. Mentions are counted across every stored
SERP position of the exported phrases, not only the ten URL columns: the
published sample reports 527 mentions for `http://tbis.ru` while its
`URL1..URL10` columns account for 509. With one exported phrase the sheet is
header-only, which is what `marked.xlsx` shows.

## SERP CSV export (IO-18)

`serp-top5.csv`: UTF-8 with BOM, comma delimiter, CRLF, header
`phrase,position,url,engine`, one row per phrase/position, the phrase repeated
on every row, engine lower-case (`google`), rows ordered by phrase id, engine,
position. The TOP depth comes from «ТОП для экспорта поисковой выдачи»
(5 in the oracle file; the setting default is 100).

`keyassort.serp.SerpRepository.export_csv` reproduced the 69,476-row oracle
byte for byte on `bozzone.kap` with `top_n=5`. `formats.export_serp_csv`
delegates to it and keeps a local fallback with the same SQL and layout;
`tests/test_formats_parity.py` pins the first phrase block byte for byte.

## TOP-by-group XLSX export (IO-23)

`top-4479.xlsx`: single sheet `ТОП по группе`, header `URL`, `Кол-во фраз`,
`Фраза`, `Позиция`, bold `C0C0C0` header, widths `A=60, C=60`. One row per
URL/phrase pair; `Кол-во фраз` is the number of distinct phrases of the
subtree that rank for the URL. URL blocks are ordered by phrase count
descending then URL ascending; phrases inside a block by position then phrase
id. `formats.export_top_urls` reproduces all 90 rows of the oracle exactly.

## Positions XLSX export (IO-19)

Two live vendor workbooks were captured from `pos-oracle.kap` on 2026-12-04
and are now reproduced cell-for-cell:

- `tests/fixtures/positions/oracle-cps1-report.xlsx` — the toolbar/history
  report (`Ключевое слово`, `Теги`, `Частотность`, one dated `CPS_1` column,
  `Целевой URL`, `Релевантный URL`, `Динамика`), served by
  `PositionStore.report()` and web `GET /api/workspace/positions/history.xlsx`
  (CLI `positions-report`);
- `tests/fixtures/positions/oracle-file-menu-export.xlsx`,
  `oracle-file-menu-export-2dates.xlsx`,
  `oracle-file-menu-export-1to16.xlsx` and
  `oracle-file-menu-export-two-columns.xlsx` — the File-menu
  `Файл → Экспорт (из правой части) → Позиций (*.xlsx)` variant, served by
  `PositionStore.site_report()` and web
  `GET /api/workspace/positions/export.xlsx`.  Sheets are engine-named
  (`G()`/`Y()`, a second column `G() 1`), followed by eight TOP/summary rows
  and the `Фраза / Категория / Min search volume … Vertical / <date>` header
  with a `' '` spacer after every date.

`formats.export_positions` (the round-trip import schema) is unchanged: it
still writes `Ключевое слово`, `Теги`, `Частотность`, one `dd.mm.yyyy` column
per stored date, `Целевой URL`, `Релевантный URL` so the file re-imports
through `import_positions`.  The vendor `KeyAssort.Export.ExportPositions`
also evaluates `GetK(position)`/`GetSiteVisibility(...)`; because every
captured `Positions` row has `URLID <= 0`, «Видимость сайта» is `'-'` in all
samples and its numeric rule remains a documented gap (`positions-niche.md`
§6).

## Key Collector XML export (IO-17)

No oracle XML file exists. The shape is pinned from the assembly metadata
(`KeyAssort.Export.ExportXmlFormatKC.GetGroups` and the nested
`PhraseParamsXML {Name, Label, DataType}` struct):
`XMLFieldsKC → groups → group[@name] → phrases → phrase[@text] →
params/param[@Name,@Label,@DataType]` and `urls/url[@engine,@position]`.
`write_kc_xml` emits exactly this and `read_kc4` reads it back; the layout is
asserted in `test_kc_xml_element_layout`. A real Key Collector import is still
the missing confirmation.

## Import paths

| Path | Behavior | Status |
| --- | --- | --- |
| `Файл с параметрами (*.xlsx,*.csv)` | `importer.inspect_param_file`/`read_param_rows` + `KapProject.import_param_rows`; explicit header, `;`/XLSX first sheet, STR/NUM detection, `P_S*`/`P_N*`, new `ColumnsSettings`/`ByTabs`, optional structure/update-on-duplicate | core implemented (T-01/T-02/T-03); web wizard pending |
| `С данными о поисковой выдаче` | `serp.inspect_serp_file`/`read_serp_rows`/`import_serp_urls`; phrase+URL columns, `SprUrls`/`UrlsAll`, per-engine replace | core implemented (T-08); web dialog pending |
| `Список фраз (*.txt)` | line-based, explicit UTF-8/Win-1251, commas stay inside a phrase; pre-import replace/append | web + core implemented (`import-mode`, `add_left_phrases(clear=...)`) |
| `Ручное добавление фраз` | multiline «Импорт списка из буфера обмена»; left-pane `Phrases`+`ParValueImp` | web implemented |
| `Импорт проекта Key Collector 4 (*.kc4)` | `formats.import_kc4(mode=one_list/left/right, group_ids, engine_map, update_params/update_serp)`; SQLite/ZIP/XML probing | core implemented (T-09); web dialog pending |
| `Cтруктура сайта` | tab indentation, explicit encoding, `parent_id`, `groups_created/groups_reused` | core implemented (T-11); web dialog pending |
| `Импорт позиций` | `1.csv`/`2.xlsx`; `create_column`, `Date YYYY-MM-DD`, new phrases `Cluster=-1`, re-import updates `Value` and keeps `URLID` | core implemented (T-12); URL fields deferred to replay |
| `Объединение проектов KeyAssort 3.0` | `merge_projects(tabs=[...])` preserves selected `Tabs`/`TypeTab`/`Position` and remaps ids; `tabs=None` keeps legacy flatten | core implemented (T-10); web dialog pending |

`import_positions` ignores `Теги` and `Частотность`, maps `Целевой URL` to
`Phrases.TargetURLId` and `Релевантный URL` to `RelevantURL`, and skips empty
cells. `import_structure_txt` creates groups under `parent_id` and clamps
depth jumps so malformed files still import.

## Golden fixtures

`tests/fixtures/golden/` (small extracts, not the 52 MB project):

- `marked_project.kap` (426 KB) — all 462 `ResTable` groups of
  `bozzone.kap`, the single phrase `field service software` with
  `Marker=1`, its 20 `SprUrls` rows and the referenced `UrlsAll` rows;
- `marked.xlsx` (19 KB) — oracle copy;
- `top4479_project.kap` (209 KB) — the nine phrases of `top-4479.xlsx` moved
  to `Clusters.Id=4479` with their 180 `SprUrls` rows;
- `top-4479.xlsx` (8 KB) — oracle copy;
- `serp-top5-slice.csv` (526 B) — header plus the five
  `field service software` rows of `serp-top5.csv`.

Extraction SQL (run on a read-only backup of `bozzone.kap`):

```sql
-- marked_project.kap: keep every group, one marked phrase
UPDATE Phrases SET Marker = 1 WHERE Id = 1;
DELETE FROM ParValueImp WHERE ID <> 1;
DELETE FROM Phrases WHERE Id <> 1;
DELETE FROM ResTable WHERE isGroup = 0 AND PhraseID <> 1;
DELETE FROM SprUrls WHERE id_phrase <> 1;
DELETE FROM UrlsAll WHERE id NOT IN (SELECT id_url FROM SprUrls WHERE id_url IS NOT NULL);
-- top4479_project.kap: nine phrases, one cluster
UPDATE Phrases SET Cluster = 4479;
DELETE FROM ResTable; DELETE FROM Clusters;
INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, Disabled,
  idUrlSite, idTab, StrongClustering, SortOrder)
  VALUES (4479, 0, <encrypted 'crm'>, 1, -1, 0, 0, -1, 1, 3, 1);
```

## Remaining gaps

- Key Collector XML: shape from metadata only; confirm with a real KC4 import.
- KC4 reader: no real `.kc4` project on disk; table/column discovery is
  heuristic.
- Positions export: vendor report columns (`GetK`, visibility) not captured.
- Parameter import: no data-type override, clear-vs-append choice or column
  mapping presets (IO-01/IO-09/IO-10).
- Group reference URLs and the `ТОП тематики` tie-break for equal counts:
  the published sample cannot be reproduced exactly without its project; the
  current rule is frequency + first occurrence (ties only).
- Multi-tab projects: merge flattens tabs into the two OSS trees (IO-06).

## Acceptance

- Golden files from the oracle are stored under `tests/fixtures/golden/`.
- `tests/test_formats_parity.py` compares cell values and sheet structure.
- This document records the exact schema and scope for each path.
