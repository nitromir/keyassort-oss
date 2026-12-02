# External sources for the KeyAssort audit

Status: evidence archive, fetched 2026-12-02.
Companion documents: `../PLAN.md`, `../website-features.md`.
Fetcher: `../../../tools/fetch_sources.py` (re-runnable, skips existing
outputs unless `--force` is passed).

This folder holds the raw external evidence behind the audit: the vendor site,
third-party reviews, the six fast-start videos, and the vendor sample files.
`../website-features.md` already catalogues every claim on the site page by
page. This index therefore records only what the fetched copies add: exact
workflows, UI paths, quotas, data shapes, historical pricing, and user pain
points.

## Method and caveats

- Website pages were fetched with `curl` using a desktop Chrome User-Agent and
  converted to Markdown with BeautifulSoup/lxml. Raw HTML is kept only for
  `fast-start.html`, because the iframe order is the chapter mapping.
- Reviews were fetched the same way. Two old `searchengines.guru` posts now
  return HTTP 404 and the `maultalk.com` host times out; those three files are
  Wayback Machine snapshots from 2017-07-22 and 2018-10-12. The front matter of
  each file records the original URL, the fallback, and the original status.
- Video transcripts come from `youtube_transcript_api`; all six had Russian
  auto-generated captions. They are ASR output, not manual subtitles, so names
  are mangled (`K sort`, `кейт сорт`, `kort`, `кластестилизация`). Timestamps
  are segment start times, not chapter markers.
- Forum pages are old (2016-2017). They describe the product before the current
  3.2.x feature set and before it became free. Treat them as history and
  independent user evidence, not current documentation.

## Source inventory

### Website

All fetched 2026-12-02, HTTP 200.

| URL | Type | Covers | Local file |
|---|---|---|---|
| https://keyassort.com/ | marketing | Top-level claims: three algorithms, 500k test, 100k in "a couple of minutes", markers, TOP 5-50, structure, filters | `website/index.md` |
| https://keyassort.com/overview.html | index | Case/review cards; no feature specification | `website/overview.md` |
| https://keyassort.com/manual.html | manual | Purpose, clustering and structuring definitions, unlimited nesting | `website/manual.md` |
| https://keyassort.com/instructions.html | manual | Full operational manual: project/import, five settings tabs, collection, clustering, search, columns, structure, positions, export, notifications | `website/instructions.md` |
| https://keyassort.com/fast-start.html | video index | Six embedded videos; warning that videos age and the text manual is current | `website/fast-start.md`, `website/fast-start.html` |
| https://keyassort.com/history.html | changelog | Releases 1.0.1 to 3.2.5, dated; feature introductions and performance claims | `website/history.md` |
| https://keyassort.com/page_faq.html | FAQ | OS support, XML limits, clustering definitions, install/antivirus problems, feature voting | `website/page_faq.md` |
| https://keyassort.com/download.html | marketing/licence | Free full version, perpetual licence, free updates, "as is" | `website/download.md` |
| https://keyassort.com/reviews.html | testimonials | Sixteen user quotes, including the two-pane draft/final workflow and semantic expansion | `website/reviews.md` |
| https://keyassort.com/programma-proverki-poziciy-saita.html | marketing | Position tracking: sources, competitors, reports, 100k keyword claim | `website/programma-proverki-poziciy-saita.md` |

### Reviews and forum threads

Fetched 2026-12-02. Publication dates are from the page text.

| URL | Published | Covers | Local file |
|---|---|---|---|
| https://devaka.info/articles/keyassort | 2017-02-22 | Independent review: speed (3,000 queries in 30 s), re-clustering without re-collection, TOP leaders, manual structure pane, price 2,000 RUB, Windows-only | `reviews/devaka-info-keyassort.md` |
| http://actualtraffic.ru/site/keyassort/otzyvy/ | 2016-04-16 | One review: switched from Semparser, quality/support, minor defects fixed quickly | `reviews/actualtraffic-otzyvy.md` |
| https://searchengines.guru/showpost.php?p=14540752&postcount=176 | 2016-06-20 | One post: "works like clockwork", thanks for ongoing support | `reviews/searchengines-14540752.md` |
| https://searchengines.guru/showpost.php?p=14805224&postcount=252 | 2016-12-01 | One post: licence paid back on first clustering; loaded up to 10 million queries without slowdown; compares to 15-20k RUB online services | `reviews/searchengines-14805224.md` |
| http://webmasters.ru/forum/f26/keyassort-programma-dlya-klasterizacii-gruppirovki-poiskovyh-zaprosov-73475/index2.html | 2016 thread, page 2 | Demo scope, soft/hard, small-core limits, purchase, 9x faster Excel export update | `reviews/webmasters-thread-73475-p2.md` |
| http://www.maultalk.com/topic195704.html | 2016-03-26 onward (Wayback 2018-10-12) | Launch thread: beta feedback, KEI import from KeyCollector, xmlproxy 100 free/day, region selection, nested subcategories, Qiwi payment complaint | `reviews/maultalk-topic195704.md` |
| http://www.sbup.com/seo-forum/.../keyassort___programma_dlya_klasterizacii_gruppirovki_poiskovyh_zaprosov/ | 2016-03-21/22 | Launch thread: pre-demo skepticism; full-featured demo announced 2016-03-22, all functions except export | `reviews/sbup-keyassort.md` |
| https://skladchik.com/threads/...113992/ | 2016-04-19 onward | Group-buy thread with real user reviews and three concrete pain points: network project files, installer/admin behaviour, "parsing finished" modal | `reviews/skladchik-113992.md` |

### Video

Chapter order and titles were parsed from the iframes in `fast-start.html`.
All six transcripts are Russian ASR, fetched 2026-12-02.

| # | Chapter (vendor title) | YouTube ID | Local transcript |
|---|---|---|---|
| 1 | 1. Импорт. | `dS8uCJESA9o` | `video/01-dS8uCJESA9o.md` |
| 2 | 2. Настройки программы. | `PTZBAPpp6vU` | `video/02-PTZBAPpp6vU.md` |
| 3 | 3. Кластеризация. | `J9j0CptM-ic` | `video/03-J9j0CptM-ic.md` |
| 4 | 4. Структурирование и экспорт. | `trOK-jFXKl0` | `video/04-trOK-jFXKl0.md` |
| 5 | 5. Чистка семантического ядра. | `Z92JXIxe4kY` | `video/05-Z92JXIxe4kY.md` |
| 6 | 6. Проверка позиций сайтов в поисковых системах. | `_ZVGEkUqu8Q` | `video/06-_ZVGEkUqu8Q.md` |

The mapping is also in `video/chapters.md`. Note that the site lists chapter 1
as import, 2 as settings, 3 as clustering, 4 as structure/export, 5 as cleaning,
6 as positions. The task's ID list was unordered; the page order above is the
authoritative one.

### Samples

Fetched 2026-12-02, HTTP 200. Machine-readable inspection:
`samples/inspection.json`.

| URL | File | Size | What it is |
|---|---|---:|---|
| https://keyassort.com/files/export.xlsx | `samples/export.xlsx` | 421,009 B | Three-sheet structure export: phrases, structure, top thematic domains |
| https://keyassort.com/files/2.xlsx | `samples/2.xlsx` | 24,740 B | Position-history import sample, single sheet |
| https://keyassort.com/files/1.csv | `samples/1.csv` | 82,204 B | Same position-history dataset as `2.xlsx`, CSV form |

## Sample data formats in detail

These are stronger evidence than the prose because they are the actual files
the vendor distributes.

### `export.xlsx`

All three sheets are visible; the workbook has no default style (openpyxl
warns on load).

| Sheet | Non-empty rows | Columns |
|---|---:|---|
| `Ключевые фразы` | 1,809 data rows | `№`, `Фраза`, `Категория`, `кол-во фраз в группе`, `(WS)`, `"_WS"`, `CPCYD` |
| `Структура` | 1,970 data rows | `Фраза`, `кол-во`, `(WS)`, `"_WS"`, `CPCYD`, `URL1` ... `URL10` |
| `ТОП тематики` | 311 data rows | `№`, `Домен`, `Запросов в ТОП` |

Observed details:

- `Ключевые фразы` contains 154 distinct category paths. Category values are
  full paths such as `Финансы/кредит для ип`; the `№` column repeats the group
  number for every phrase in that group. `кол-во фраз в группе` is repeated on
  each phrase row (for example `8`).
- `Структура` is a mixed sheet. Six rows are top-level group rows
  (`Финансы`, `Разное`, `Договора, бланки`, `Бухгалтерия`, `Налоги`,
  `Правовые аспекты`); their `кол-во` values are `groups/phrases` totals such
  as `3/61`, `4/28`, `26/248`, `26/302`, `51/600`, `44/570`. The other 1,964
  rows are phrase rows with `URL1` ... `URL10` SERP lists. This confirms that
  the structure export is not a flat phrase table: group totals and phrase
  rows share one sheet and are distinguished by the `кол-во` pattern.
- `ТОП тематики` lists 311 domains with an absolute URL in `Домен` (mixed
  `http://` and `https://`), ordered by `Запросов в ТОП`.
- The `(WS)` and `"_WS"` columns carry two Wordstat frequency variants;
  `CPCYD` is a numeric column.

### `2.xlsx` and `1.csv`

- `2.xlsx`: one sheet `История позиций`, 390 non-empty rows including the
  header, so 389 data rows; 9 columns: `Ключевое слово`, `Теги`,
  `Частотность`, `05.05.2023`, `04.05.2023`, `03.05.2023`, `28.04.2023`,
  `Целевой URL`, `Релевантный URL`. In the sample the target URL is empty and
  the relevant URL points at `sportmaster.ru`.
- `1.csv`: UTF-16LE with BOM (`ff fe`), semicolon delimiter, every field
  quoted, 390 lines including the header, 9 columns. Its header and all 389
  data rows are identical to `2.xlsx`; the two files are the same dataset in
  two formats.
- The dated columns are in descending date order (newest first). This is the
  position-history schema referenced by `POS-13` in `../website-features.md`.
- The sample proves the import path accepts both XLSX and CSV with the same
  logical schema; the video adds that the import dialog can also create a new
  position column and offers "replace on match" and "delete all positions
  before import" options.

## Feature-relevant findings not already in `website-features.md`

The site pages are already catalogued there. The items below are explicit in
the videos, reviews, or sample files but not stated on the site pages.

### Project lifecycle and import

- **Autosave is unconditional and there is no Save button.** The import video
  says the program has autosave, so "there is simply no save button"; the
  collection video says the program can be closed during collection and the
  collection resumes from the phrase where it stopped. This is stronger than
  the manual's "autosave" note and matters for the file-write model.
  Evidence: `video/01-dS8uCJESA9o.md` 00:00:38; `video/03-J9j0CptM-ic.md`
  00:00:53-00:01:05.
- **Import modes have different append semantics.** Manual add and TXT import
  can append to an existing project; SERP-data import clears the phrase base
  before loading and cannot append; parameter import can append and detects
  numeric versus string columns. The wizard shows a header row, lets the user
  map the phrase column and URL columns, and reports "collected 237 of 237".
  Evidence: `video/01-dS8uCJESA9o.md` 00:01:00-00:04:00.
- **SERP-data import accepts a KeyCollector export layout** with a phrase
  column and up to ten URL columns; the URL column is not mandatory but the
  phrase column is. Evidence: `video/01-dS8uCJESA9o.md` 00:01:32.
- **Last projects are a first-class menu item**, not only File -> Recent.
  Evidence: `video/01-dS8uCJESA9o.md` 00:00:42.

### Collection quotas, proxies and rate limits

- **Yandex XML quota mechanics.** The settings video states that daytime
  allows about 10% of the daily limit, night up to 60%, and the request rate is
  approximately hourly limit / 2,000; for 6,000 limits that is about one
  request every three seconds. This explains the scheduler behaviour and is
  not in the site audit. Evidence: `video/02-PTZBAPpp6vU.md` 00:07:39-00:08:10.
- **xmlproxy.ru economics.** The default xmlproxy URL gives 100 free requests
  per day per IP; 1,000 requests cost about 5 RUB in the video and 10-20 RUB
  in the current FAQ. Evidence: `video/02-PTZBAPpp6vU.md` 00:08:36;
  `website/page_faq.md`.
- **Google thread recommendation is proxy count + 1.** For five proxies the
  recommended thread count is six. The site only says "number of threads".
  Evidence: `video/02-PTZBAPpp6vU.md` 00:09:27.
- **Proxy manager state machine.** Paste from clipboard, per-proxy protocol
  selection, check against Google with a 60-second timeout, disable/delete
  selected proxies, automatically exclude a proxy after a captcha, and return
  it to service after a configurable number of minutes; `0` means never
  exclude. Evidence: `video/02-PTZBAPpp6vU.md` 00:10:37-00:12:10.
- **Collection throughput is about 6-7 thousand phrases per hour** in
  continuous collection, and collection can be stopped and resumed without
  losing data. Evidence: `video/03-J9j0CptM-ic.md` 00:01:14.
- **"Show phrases without URL" and "Clear loaded URLs" are separate toolbar
  commands.** The latter is the supported way to change TOP depth (for example
  from TOP 10 to TOP 20/50) and re-collect. Evidence:
  `video/03-J9j0CptM-ic.md` 00:01:22-00:01:41.

### Clustering

- **Grouping strength 1 is allowed**, although the recommended clean values
  are hard 2 / middle 3 / soft 4. Strength 1 exists for experiments on
  low-quality SERPs or niches with very few competitors. The site audit lists
  only the recommended values. Evidence: `video/02-PTZBAPpp6vU.md` 00:02:41.
- **Marker phrases carry a cannibalisation warning.** The video recommends
  using them only when the marker phrases are semantically distinct and do not
  overlap; otherwise the resulting site structure cannibalises queries. The
  site audit describes the feature but not the warning. Evidence:
  `video/03-J9j0CptM-ic.md` 00:04:15; marker setup is shown at
  `video/02-PTZBAPpp6vU.md` 00:04:52.
- **Re-clustering a selected group at higher strength is the recommended
  repair path** when a group is too broad; re-clustering the whole core is the
  alternative but groups fewer phrases. Evidence:
  `video/03-J9j0CptM-ic.md` 00:02:42.

### Cleaning

- **Numeric-column cleaning uses multiple conditions with AND/OR.** Example:
  remove phrases with frequency `< 10` OR `> 2000`, then Ctrl+A, Space, Delete.
  The site audit mentions parameter filters but not the OR workflow.
  Evidence: `video/05-Z92JXIxe4kY.md` 00:00:34.
- **Phrase-filter presets include repeats, Cyrillic, Latin, digits and
  symbols**, with `contains`, `does not contain` and `consists of` modes, and
  filters can be combined. Evidence: `video/05-Z92JXIxe4kY.md` 00:01:10.
- **Stop-word tool specifics.** Multiple named lists; search area left, right,
  both, current tab or all tabs; wordform dependency has partial, full and none
  modes; results go into a special tab; marked phrases can be added to a list;
  a "palm" button lemmatises words to base form. Most of this is in the site
  audit, but the exact left/right/all-tabs and partial/full/none combination is
  clearer in the video. Evidence: `video/05-Z92JXIxe4kY.md` 00:02:58.
- **Implicit-duplicate modes are exact (same words reordered) and general
  (same words in different inflections).** "Smart mark" marks every phrase
  except the first; sorting before marking changes which phrase survives.
  Evidence: `video/05-Z92JXIxe4kY.md` 00:05:20-00:06:32.
- **Find/replace supports regular expressions and offers to re-collect SERP
  data for a replaced phrase**, and warns when a replacement would duplicate an
  existing phrase. Evidence: `video/05-Z92JXIxe4kY.md` 00:07:46-00:08:29.

### Structure and export

- **The structure pane has two independent filter inputs with an AND/OR
  operator and an eraser**, not just one filter box. Evidence:
  `video/04-trOK-jFXKl0.md` 00:00:22.
- **Space marks selected rows**, and `+ group` either creates an empty group
  or merges all marked phrases into one group. The site audit covers both
  behaviours but not the Space key in this context. Evidence:
  `video/04-trOK-jFXKl0.md` 00:01:23; group creation at 00:00:47.
- **Export sheet 1 is deliberately "all groups without blank lines"** so the
  user can apply Excel filters and analytics; sheet 2 is the nested structure
  with collapsible categories up to eight levels. This is the intended
  difference between the two sheets, not just two views of the same data.
  Evidence: `video/04-trOK-jFXKl0.md` 00:05:20-00:05:47.

### Position tracking

- **Position columns are added through `Вид -> Управление столбцами -> Добавить
  столбец для сбора позиций`.** Parameters: promoted domain, include
  subdomains, TOP depth, region, device, language, Google domain. Evidence:
  `video/06-_ZVGEkUqu8Q.md` 00:00:20-00:01:00.
- **Live Yandex TOP-50 costs five XMLRiver requests** because Yandex returns
  at most ten results per page; Yandex Search API TOP-100 is one request.
  This is a concrete cost model absent from the site audit. Evidence:
  `video/06-_ZVGEkUqu8Q.md` 00:01:26-00:01:33.
- **Position checks run only in the right pane**, and the column header tooltip
  shows all collection parameters. Evidence: `video/06-_ZVGEkUqu8Q.md`
  00:03:39.
- **Position import dialog supports CSV and XLSX**, lets the user choose the
  phrase column and which columns are positions, create a position column from
  the dialog, and offers "replace positions on match" and "delete all
  positions before import". Evidence: `video/06-_ZVGEkUqu8Q.md`
  00:02:32-00:03:20.
- **Status-bar analytics for positions**: counts in TOP 1-3, TOP 4-10 and TOP
  11-30, plus improved/worsened counts; the info icon explains each metric.
  Evidence: `video/06-_ZVGEkUqu8Q.md` 00:04:29-00:04:34.
- **Target/relevant URL mismatch is highlighted pink**, and the check can be
  applied to one phrase or to a whole group; the relevant URL can be copied to
  the clipboard. Evidence: `video/06-_ZVGEkUqu8Q.md` 00:05:16.
- **Extended column mode** (`Вид -> Расширенный режим столбцов`) shows
  per-search-engine collection history with the latest collection leftmost;
  double-clicking a cell opens a history table and graph. Evidence:
  `video/06-_ZVGEkUqu8Q.md` 00:05:31.
- **Scheduled position checks are configured per tab**, with column selection,
  weekdays and time; the program must be running, and tray minimisation keeps
  it available and notifies when positions are collected. Evidence:
  `video/06-_ZVGEkUqu8Q.md` 00:06:17.
- **Position export has three sheets, one per position column**, with a
  percentage distribution by TOP at the top of each sheet, then phrase,
  category, frequency, positions and relevant URL. This is a concrete export
  contract absent from the site audit. Evidence:
  `video/06-_ZVGEkUqu8Q.md` 00:07:05-00:07:55.
- **Yandex Search API versus live SERP differ by up to three positions** on the
  video's sample; the author recommends the API for rough visibility estimates
  and live SERP for exact positions. Evidence:
  `video/06-_ZVGEkUqu8Q.md` 00:08:11.

### Independent performance and scale evidence

- **Devaka (2017):** 3,000 queries cluster in no more than 30 seconds;
  re-clustering with different settings does not require re-collecting SERP
  data. Evidence: `reviews/devaka-info-keyassort.md`.
- **Maultalk (2016):** a 900-query core was clustered "almost perfectly" in
  about 1.5 minutes. Evidence: `reviews/maultalk-topic195704.md`.
- **Searchengines.guru (2016):** one user loaded up to 10 million queries and
  reports no slowdown, contrasting with desktop SEO tools that hang at 3,000
  rows. Evidence: `reviews/searchengines-14805224.md`.
- These are user claims, not controlled benchmarks. They are consistent with
  the vendor's 100k-in-minutes claim but do not prove the 500k ceiling.

### Historical licensing, demo and pricing

- **2016-2017 commercial model:** licence 1,900-2,000 RUB, one copy,
  machine-bound, transfer allowed once per 30 days, free updates within the
  purchased version, demo full-featured except export. The current site says
  the full version is free, so these are historical facts, not current terms.
  Evidence: `reviews/skladchik-113992.md`,
  `reviews/devaka-info-keyassort.md`, `reviews/sbup-keyassort.md`,
  `reviews/webmasters-thread-73475-p2.md`.
- **Group-buy price:** 1,589 RUB with a 25% discount, minimum 10 copies.
  Evidence: `reviews/skladchik-113992.md`.
- **Payment friction:** a 2016 user complains that Qiwi payment is awkward.
  Evidence: `reviews/maultalk-topic195704.md`.

### User pain points

These are the only concrete negative reports in the fetched corpus; they are
from 2016 and may be fixed in 3.2.x, but they are useful compatibility and UX
risks.

- **Projects on network shares do not work.** A user could not save projects to
  another computer over the network or open project files from a network
  share. This matches the FAQ's Parallels warning about exclusive file access
  and is a real constraint of the file-locking model. Evidence:
  `reviews/skladchik-113992.md`; `website/page_faq.md`.
- **Installer behaviour is unclear.** The program installs to an unspecified
  location and can only be launched as administrator from the installer.
  Evidence: `reviews/skladchik-113992.md`.
- **"Parsing finished" modal ignores the notification setting.** The modal
  appears even when notifications are disabled and forces a click; the user
  suggests a status-bar "ready" line instead. Evidence:
  `reviews/skladchik-113992.md`.
- **Small cores are not worth it.** A 2016 user says below ~100 queries manual
  work is faster; above 100, and especially above 1,000, the program saves
  real time. Evidence: `reviews/webmasters-thread-73475-p2.md`.

### Early feature history visible only in reviews

- KEI import from KeyCollector, xmlproxy support, Yandex region selection,
  nested subcategories and "last projects" were all added in the first months
  of 2016, before the current manual was written. Evidence:
  `reviews/maultalk-topic195704.md`.
- The first public demo was released on 2016-03-22 after forum pressure; it
  kept all functions except export. Evidence: `reviews/sbup-keyassort.md`.
- A 2016 update replaced the Excel export and claimed a 9x speedup. Evidence:
  `reviews/webmasters-thread-73475-p2.md`.

## What the videos add

The videos are the only source that shows the actual order of operations and
the UI paths. In summary they add:

1. The exact settings tree and five tabs (general, clustering, data collection,
   auto position check, proxy), including the log-file toggle, tooltip toggle,
   eight fill colours, filter-by-group-name toggle, and the clustering
   strength/migration/marker controls.
2. The real collection loop: start, stop, close the program, reopen, resume;
   status-bar progress; "show phrases without URL"; "clear loaded URLs" to
   change TOP depth; 6-7k phrases/hour.
3. The quota and proxy model: Yandex daytime/night percentages, one request per
   three seconds at 6k limits, Google threads = proxies + 1, proxy check
   timeout, captcha exclusion and return delay.
4. The full cleaning toolchain as a sequence, not a feature list: numeric
   column filters, phrase presets, stop-word lists, implicit duplicates with
   smart marking, regex find/replace, and the re-collect prompt after a
   replacement.
5. The structure/export split: two filters with AND/OR, Space marking, group
   creation/merge, category nesting, and the two-sheet export designed for
   filtering versus collapsible structure.
6. The position workflow: column creation, TOP-50 request cost, import
   options, status-bar TOP buckets, pink mismatch highlighting, extended
   history mode, scheduled checks, three-sheet export, and the API-versus-live
   accuracy comparison.

## What the reviews add

The reviews are weak on current features but strong on independent evidence
and history:

1. Independent speed reports: 3,000 queries in 30 seconds, 900 in 1.5 minutes,
   and a 10-million-query load claim. These support the performance section but
   are not controlled measurements.
2. The commercial history: 1,900-2,000 RUB licences, machine binding, one
   transfer per 30 days, full-featured demo except export, group-buy pricing,
   and the later move to a free full version.
3. Competitive positioning by practitioners: better than Key Collector for
   SERP-based grouping, comparable to Rush Analytics/Megaindex, far cheaper
   than online clustering at 15-20k RUB per large core.
4. Concrete pain points that the marketing site never mentions: network project
   files, installer/admin behaviour, and the "parsing finished" modal.
5. Early feature history: KEI import, xmlproxy, region selection, nested
   subcategories and last-projects were shipped in 2016, which helps date the
   feature set and judge which manual sections are old.

## Failed, degraded or partial sources

- `https://searchengines.guru/showpost.php?p=14540752&postcount=176` and
  `...p=14805224...` return HTTP 404 today (redirect to
  `/ru/forum/comment/<id>`). Both were recovered from Wayback snapshots dated
  2017-07-22. The saved copies are complete posts, but surrounding thread
  context is lost.
- `http://www.maultalk.com/topic195704.html` times out or returns an empty
  reply from this network. The saved copy is a Wayback snapshot dated
  2018-10-12. The page is table-based, so the Markdown conversion is readable
  but noisy; the post texts are intact.
- `actualtraffic.ru` has only one review (2016). `sbup.com` page 1 has only the
  launch post and two replies; later pages were not fetched. `webmasters.ru`
  page 2 has ten posts; pages 1 and 3+ were not fetched.
- The `export.xlsx` workbook has no default style; openpyxl emits a warning but
  reads all values correctly.
- No source was skipped for time. The only network failures were the live
  maultalk host and the two dead searchengines URLs, all covered by Wayback.

## Re-running the fetcher

```bash
python -X utf8 tools/fetch_sources.py all
python -X utf8 tools/fetch_sources.py website reviews
python -X utf8 tools/fetch_sources.py video --force
python -X utf8 tools/fetch_sources.py samples
```

Existing files are skipped unless `--force` is passed. `--raw` keeps raw HTML
for every website page; `fast-start.html` is always kept because it carries the
video chapter mapping. The script writes `manifest.json` with URL, status,
content type, byte count, local path and fetch time for every source.
