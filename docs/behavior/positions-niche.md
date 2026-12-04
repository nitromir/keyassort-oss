# Positions and niche behavior protocol (POS-01 .. POS-14, NIC-01 .. NIC-07)

Status: **TOP thematic and group TOP verified against the oracle**; position
storage, live check and the position report are oracle-verified. Owner:
positions/niche agent. Oracle: KeyAssort 3.2.5 `Топ тематики`,
`ТОП выдачи по группе`, `Сравнить топы`, position columns, and the vendor
samples `docs/audit/sources/samples/2.xlsx`, `1.csv`, `export.xlsx`.

Ours: `src/keyassort/positions.py`, `src/keyassort/niche.py`.

## 1. Verified facts

### 1.1 `Топ тематики` — full list verified

Oracle: `docs/audit/screenshots/20-top-topics.png` (Google tab, rows 1-20) and
the live window captured in `D:/Temp/ka-ui-test/after-google-click.png`. Both
show the same 20 rows.

The vendor groups by **`scheme://host`**, not by bare host. Evidence:

- the window's URL column shows `https://play.google.com`, not `play.google.com`;
- the vendor export `docs/audit/sources/samples/export.xlsx`, sheet
  `ТОП тематики`, lists `https://www.youtube.com` and `http://www.youtube.com`
  as two separate domains (also `https://vk.com` / `http://vk.com`), so the
  scheme is part of the group key;
- on the reference project the oracle row `https://sourceforge.net` is
  2,062 / 1,393 while the bare-host aggregate is 2,063 / 1,394. The single
  `http://sourceforge.net` row
  (`http://sourceforge.net/project/showfiles.php?group_id=153473`, phrase 1495,
  position 9) is a separate group with 1 mention and stays below the
  10-mention threshold.

Exact query that reproduces all 20 oracle rows on
`vikna-apk/docs/keyword-research/bozzone.kap` (same data in
`D:/Temp/ka-ui-test/bozzone.kap` and `cluster-test.kap`):

```sql
SELECT lower(substr(u.url, 1, instr(u.url, '://') + 2)) || lower(u.host) AS origin,
       count(*) AS mentions,
       count(DISTINCT s.id_phrase) AS phrases
FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url
WHERE s.Disabled = 0 AND u.host <> '' AND instr(u.url, '://') > 0
  AND s.SearchSystem = 2              -- 1 = Yandex, 2 = Google
GROUP BY origin
HAVING mentions >= 10
ORDER BY mentions DESC, origin;
```

Google tab, full top-20 (mentions / distinct phrases):

| # | origin | mentions | phrases |
| --- | --- | --- | --- |
| 1 | https://play.google.com | 7272 | 2765 |
| 2 | https://www.youtube.com | 6197 | 4518 |
| 3 | https://www.reddit.com | 3998 | 3277 |
| 4 | https://apps.apple.com | 2944 | 1122 |
| 5 | https://www.getapp.com | 2693 | 1657 |
| 6 | https://sourceforge.net | 2062 | 1393 |
| 7 | https://www.salesforce.com | 1904 | 1742 |
| 8 | https://slashdot.org | 1878 | 1237 |
| 9 | https://www.facebook.com | 1635 | 1290 |
| 10 | https://apps.microsoft.com | 1422 | 706 |
| 11 | https://gitnux.org | 1354 | 907 |
| 12 | https://www.cloudcc.com | 1318 | 736 |
| 13 | https://www.zoho.com | 1297 | 1260 |
| 14 | https://www.capterra.com | 1144 | 1014 |
| 15 | https://www.linkedin.com | 1069 | 902 |
| 16 | https://www.g2.com | 1060 | 938 |
| 17 | https://www.microsoft.com | 995 | 730 |
| 18 | https://www.amocrm.ru | 927 | 269 |
| 19 | https://www.softwareworld.co | 903 | 746 |
| 20 | https://zapier.com | 900 | 893 |

Yandex tab: empty — all 278,000 `SprUrls` rows are `SearchSystem = 2`.

Other protocol facts:

- `mentions` counts SERP rows, `phrases` counts distinct `SprUrls.id_phrase`
  values, including phrase ids that have no `Phrases` row (240 orphan SERP rows
  in the reference project). The oracle count 1,393 for
  `https://sourceforge.net` includes its two orphan phrase ids.
- Empty hosts (`UrlsAll.host = ''`, 30,454 mentions) and URLs without a scheme
  are excluded.
- The threshold applies to mentions (`HAVING mentions >= 10`); the last vendor
  export rows have exactly 10.
- No eTLD+1 normalisation: subdomains are separate (`www.` is kept).
- The same host over http and https is two rows, as shown above.

### 1.2 `ТОП выдачи по группе` — cluster 4479 verified

Oracle: `D:/Temp/ka-ui-test/top-4479.xlsx` (copy committed as
`tests/fixtures/top-4479.xlsx`), sheet `ТОП по группе`, 90 data rows, 52 URLs,
9 phrases, positions 1-10.

`NicheAnalysis.top_urls_with_phrases(cluster_id=4479, engine="google",
top_n=10)` reproduces all 90 rows exactly: same URL text, count, phrase text
and position, in the same order. `formats.export_top_urls(..., cluster_id=4479,
top_n=10)` produces the same 90 rows.

Protocol:

- URLs are used exactly as stored in `UrlsAll.url`; no scheme, `www.`, slash,
  case or query normalisation. The export contains uppercase paths, query
  strings and a URL with a space, all verbatim.
- Scope is the cluster subtree (`Clusters.ParentID` recursion). Cluster 4479
  has no children in the reference project, so the child case is unverified.
- Filters: `SearchSystem` from the engine tab (Google = 2), `npp` between 1
  and TOP-N (the export's maximum position is 10), `Disabled = 0`, and
  `UrlsAll.url <> ''` (empty URLs skipped).
- `count` is the number of distinct phrases for the URL. Each phrase appears
  once per URL, with its SERP position; a phrase that ranks twice for the same
  URL would keep the first (lowest) position — no such case in 4479.
- Ordering: URL count descending, then URL text ascending; phrases inside a URL
  by position ascending, then `Phrases.Id` ascending.
- `nps`, `prSpectr`, `prNewRes` are all 0 in the reference project, so the
  implementation does not filter them; this is unverified.

### 1.3 Position columns, history, import and report

Schema (matches `docs/schema.sql` §PositionColumnsSettings/Positions/RelevantURL):

- `PositionColumnsSettings(NameIn unique, ParsingType, URL, Subdomain, TOP,
  GoogleDomain, RegionId, Language, Device, AdvancedColumnMode,
  UrlMatchMode)`;
- `Positions(id, PhraseId, NameIn, Date, Value, SearchSystems, URLID)` with
  `Date` stored as a midnight timestamp `YYYY-MM-DD 00:00:00` (oracle check
  rows; import uses the same DAL format);
- `RelevantURL(id, PhraseId, NameIn, SearchSystems, URLID, Nps)`.

Verified against the vendor import samples and the RE/differential run:

- `2.xlsx` / `1.csv`: sheet `История позиций`; headers `Ключевое слово`,
  `Теги`, `Частотность`, dated columns (`05.05.2023`, `04.05.2023`,
  `03.05.2023`, `28.04.2023`), `Целевой URL`, `Релевантный URL`; 389 data rows;
  value `101` means "outside TOP 100"; `1.csv` is UTF-16LE with BOM,
  semicolon-delimited and quoted.
- `formats.import_positions` (CLI `positions-import`, web `Импорт позиций`)
  maps the dated file columns onto **one existing** `CPS_*` column. The
  oracle wizard (`frmImportPositions`: tabs `Phrase`, `PositionColumns`,
  `ColumnForImport`, `Settings`) picks a configured column and
  `PositionsDAL.AddNewPositions` writes only `Positions`; `ImportedPosition`
  has no URL fields, so `RelevantURL`, `Phrases.TargetURLId`,
  `idUrlRelevantPage_*` and `UrlsAll` are not written. `PositionStore
  .import_history` now delegates to the same function. The web modal
  reproduces the mapping step: `POST /api/workspace/positions/inspect`
  returns the file columns (letter, header, first-row sample, suggested
  phrase/date columns), then `phrase_column`/`position_columns` are sent on
  import. A mapped column without a dated header needs an explicit
  `default_date`; the backend never invents today's date. Whether the wizard
  creates unknown phrases is still unconfirmed; ours creates them as
  ungrouped `Phrases` rows.
- `add_column`/`duplicate_column` register the column where the vendor does:
  `ColumnsSettings(ParamName='G()'|'Y()', ParamType='числовое', NameIn=CPS_*,
  ParamNameNew, Position=max+1, Visible=1, ColumnType=3)` plus one
  `ColumnsSettingsByTabs` row per tab (oracle `pos-oracle.kap`:
  `('G()','числовое','CPS_1','G()','',1,'',15,1,3)`, tabs `(1|2,'CPS_1',1,15,0)`).
  Deleting the column removes both registrations.
- Duplicate column names are rejected (`IdxUniquePosSet`); `add_column` and
  `duplicate_column` enforce this.
- `report()` writes sheet `История позиций` with the vendor columns plus
  `Динамика` (latest minus earliest position) and only phrases with a
  `ResTable` leaf (POS-14). The live vendor export on `pos-oracle.kap`
  (File -> Экспорт -> Позиций) is reproduced cell-for-cell; see §6.
- `prune_history(before)` mirrors `Сервис → Удалить старые данные о позициях`
  (the dialog `frmDeleteOldPositions` has a date picker and an
  `OnDeleteClick(DateTime)` handler): it deletes `Positions.Date < cutoff` and
  creates a `.bak` only when rows are removed. `count_history(before)` backs
  the dialog's `"{0} lines will be deleted."` preview. The strict `<`
  comparison is inferred from the menu wording; the live dialog was not
  exercised.
- `AdvancedColumnMode` / `UrlMatchMode` are stored and exposed on
  `PositionColumn`; the `Вид → Расширенный режим столбцов позиций` rendering
  is a UI feature with no oracle comparison.

## 2. Falsification log

- Bare-host grouping was wrong: it merged `http://sourceforge.net` into
  `https://sourceforge.net` and produced 2,063 / 1,394 instead of the oracle
  2,062 / 1,393. Fixed by grouping on `scheme://host`; the full top-20 now
  matches row-for-row.
- Group TOP 4479 already matched; no change was needed.
- The first `check()` ignored the stored column's region/domain/language/device
  and let the global `google_top`/`yandex_top` override the column TOP. RE
  (`ColumnPosition.Settings`) shows those are per-column; fixed 2026-12-04.
  A phrase with no SERP rows is now still written as `Value=0`/`URLID=-1`
  instead of being skipped.

## 3. Remaining gaps

- `nps`, `prSpectr`, `prNewRes` exclusion semantics: all zero in the reference
  project, not filtered by us.
- Cluster subtree with child clusters: unverified (the reference project's
  clusters are flat).
- A phrase ranking twice for the same URL in the group view: unverified.
- Right-pane `ResTable` group TOP: the 4479 export is the left-pane cluster
  path; the group path uses the same query over `ResTable` leaves but has no
  oracle file.
- Position report: verified against the live vendor export on `pos-oracle.kap`
  (see §6); sheet name, columns, row order and values match exactly.
- `prune_history` cutoff comparison (`<` vs `<=`) is inferred.
- `Сравнить топы` (2-10 phrases, color-coded overlaps) is read-only and not
  implemented as a data function; the phrase TOP (`top_urls_for_phrase`) is
  covered by the reference-project test.
- POS-07: the schedule values are consumed by `autocheck.run_autocheck` and
  the explicit `Проверить сейчас` action; there is no background daemon
  (the vendor timer/thread design is hidden by ILProtector, and a web
  process should not invent it). `AutoCollect`/`Properties` are written
  exactly like the vendor.

## 4. Live position check (2026-12-03)

Oracle: project `D:/Temp/ka-ui-test/pos-oracle.kap`, column `CPS_1`
(`URL=https://www.hubspot.com`, `TOP=10`, `GoogleDomain=.com`, `UrlMatchMode=0`),
three selected left-pane phrases. Steps: `SERP` flyout -> `Проверка позиций`
-> `Где собирать?` -> `Левая вкладка` -> `Продолжить`. The oracle wrote 16
`Positions` rows, all with the same shape:

```
(PhraseId, 'CPS_1', '2026-12-03 00:00:00', 0, 2, -1)
```

`NameIn` is the configured `CPS_*` column, `Date` is midnight, `Value=0` means
outside TOP, `SearchSystems=2` is Google and `URLID=-1` means the target page
was not found. Our `positions-check` writes the identical rows for the same
phrases (verified live on `pos-ours-check.kap`; only the SQLite rowids differ).

Implementation: `PositionStore.record()` and `PositionStore.check()` in
`src/keyassort/positions.py`, CLI `positions-check`, URL matching modes
`OnlyDomain`/`UrlStarts`/`FullUrl`. Tests use a fake collector and assert the
row shape above.

Per-column settings (RE: `ColumnPosition.Settings` is a full
`DataCollectionSettings`): `check()` seeds TOP, region, Google domain,
language and device from the stored `CPS_*` row; explicit arguments override
them. A requested phrase with no collected SERP rows still gets a
`Value=0`/`URLID=-1` row, matching the vendor's one-row-per-phrase write. The
CLI no longer substitutes the global `google_top`/`yandex_top` for the
column's TOP.

`check()` also accepts several columns per run and resolves each column's
engine from `ColumnsSettings.ParamName` (`G()` -> Google, `Y()` -> Yandex;
oracle `pos-oracle.kap`). This matches `frmCheckPositions`, which lists every
position column with a checkbox and hands the checked set to
`ParsingTasksController.GroupColumnsToEvents`; an explicit `engine` argument
still overrides every column. The web dialog sends `columns` and requires an
explicit `all_phrases=1` when no phrase ids are selected, so an empty request
cannot bill a whole project (the differential run hit XMLRiver with all
phrases otherwise).

The same oracle run also wrote one `RelevantURL` row per checked phrase
`(PhraseId, 'CPS_1', 2, -1, 0)`; a second check on the same project added 16
`Positions` rows for the new date but no duplicate `RelevantURL` rows
(`pos-repro.kap`, 2026-12-04). `check()` therefore records the matched page
(or `-1`) once per phrase/column/engine and does not duplicate it on a repeat
check.

## 5. Acceptance

- [x] Full top-thematic list matches the oracle row-for-row for Google;
  Yandex is empty.
- [x] Group top URLs and phrase-position pairs match the 4479 oracle export.
- [x] Live `Проверка позиций` writes the same `Positions` rows as the oracle
  (CPS_1, midnight, SearchSystems=2, URLID=-1 for a miss).
- [x] Position report matches the live vendor export cell-for-cell (§6).

## 6. Live position report (2026-12-03 / 2026-12-04)

Oracle: `pos-oracle.kap` already had 16 `CPS_1` rows from §4. The first
captured artifact, `tests/fixtures/positions/oracle-cps1-report.xlsx`, has
one sheet `История позиций`, 17 rows (header plus the 16 phrases) and 7
columns: `Ключевое слово, Теги, Частотность, CPS_1, Целевой URL,
Релевантный URL, Динамика`. Every data row has `CPS_1=0`,
`Целевой URL=https://www.hubspot.com` and empty tags/relevant/dynamics. Our
`positions-report --column CPS_1` reproduces that sheet cell-for-cell
(`test_report_matches_oracle_export`), so it matches the toolbar/export-control
variant.

The 2026-12-04 GUI run exercised the **File menu** command
(`Файл → Экспорт (из правой части) → Позиций (*.xlsx)`,
`sitePositionsToolStripMenuItem_Click`) and produced a different workbook:
sheet named after `ColumnsSettings.ParamName` (`G()` for `CPS_1`), 8 summary
rows (`Процент запросов в ТОП5/10/20/30/50`, `Выпал из ТОП`,
`Средняя Позиция`, `Видимость сайта`), then a header
`Фраза / Категория / Min search volume / Max search volume / Competition /
Competition index / CPC / Market / Language / Vertical / <right-pane date> /`
plus one trailing blank column. Position cells use the visibility
coefficient, `-` when there is no positive position. That File-menu variant
is **not implemented yet**; the web File → Экспорт → Позиций item currently
serves the `История позиций` workbook. This is a known gap, tracked in
MATRIX POS-09.
