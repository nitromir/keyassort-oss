# KeyAssort website feature audit

Status: evidence catalog for the open-source reimplementation.
Fetched: 2026-12-02. All pages below returned HTTP 200.
Companion documents: `PLAN.md`, `feature-matrix.md`, `keyassort-ui-map.md`,
`stack-fit.md`, `compatibility.md`, `approach.md`.

## Method and reading rules

- Pages were fetched with `curl` and converted to text with BeautifulSoup. The
  site is marketing copy plus an operational manual, not a specification.
- `history.html` is the most precise feature changelog on the site. Feature
  introductions are cited by version and date. Routine "мелкие правки" releases
  are omitted.
- The site never names the project file extension, the database engine or the
  encryption scheme. The `.kap` / SQLite / AES facts come from the OSS
  reverse-engineering in `docs/kap-format.md`, not from the website. This is
  recorded explicitly wherever it matters.
- `overview.html` is a case/review index, not a feature overview. Its only
  useful content is the list of third-party case studies.
- The review page is used only for feature mentions that corroborate the manual
  (semantic expansion, clustering by site, two-pane draft/final workflow,
  Key Collector round-trip).

### Priority values

Priority is reimplementation priority for a local, format-compatible toolkit,
not marketing importance:

- `core` - required for credible parity: project model, editing, cleaning,
  clustering math, structure building, import/export, format compatibility.
- `nice` - valuable parity work that can ship after the core.
- `out-of-scope` - depends on live network access, the Windows shell, or a
  vendor service. The data can usually be imported instead of fetched.

### Visibility values

- `UV` - user-visible feature, setting, workflow or dialog.
- `ID` - implementation detail, data-model constraint or format behaviour.

## Source inventory

| URL | Contribution |
| --- | --- |
| https://keyassort.com/ | Top-level feature list, three clustering algorithms, migration, markers, TOP 5-50, 500k/100k claims, structure, filters |
| https://keyassort.com/manual.html | Purpose, clustering definition, structuring definition, unlimited nesting |
| https://keyassort.com/instructions.html | Primary operational manual: imports, settings, collection, clustering, cleaning, structure, positions, export |
| https://keyassort.com/fast-start.html | Video chapter list only: import, settings, clustering, structure/export, cleaning, positions |
| https://keyassort.com/history.html | Dated changelog 1.0.1 to 3.2.5; feature introductions and relative performance claims |
| https://keyassort.com/page_faq.html | OS support, XML limits, clustering definitions, grouping strength |
| https://keyassort.com/download.html | Free full version, perpetual licence, free updates |
| https://keyassort.com/programma-proverki-poziciy-saita.html | Position-tracking capabilities and scale claims |
| https://keyassort.com/reviews.html | Third-party feature mentions that corroborate the manual |
| https://keyassort.com/overview.html | Case/review index; no feature claims despite the name |
| https://keyassort.com/files/export.xlsx | Real sample of the three-sheet export |
| https://keyassort.com/files/2.xlsx | Real sample of the position-history import |
| https://keyassort.com/files/1.csv | Real sample of the position-history CSV (UTF-16LE) |

## Top-level feature set

The site claims a single desktop product covering the whole keyword-research
cycle:

1. Semantic core collection: Wordstat phrases and frequencies, Google/Yandex
   search suggestions, Google/Yandex SERP data, geo-dependence analysis.
2. Cleaning: stop words, implicit duplicates, find/replace, filters, row
   colours, import-time de-duplication.
3. Clustering: soft, middle and hard algorithms; grouping strength; query
   migration; marker phrases; semantic expansion; clustering by site; TOP-N
   selection; URL exclusions; TOP comparison.
4. Project structuring: two-pane draft/final workflow, categories, unlimited
   nesting, drag and drop, group aggregates, multi-tab workspaces.
5. Position tracking: position columns, import of position history, competitor
   tracking, target/relevant URL checks, scheduled checks, history view,
   report export.
6. Niche leaders: top thematic sites, top URLs per phrase and per group.
7. Import/export: xlsx, csv, txt, Key Collector 4 `.kc4`, Key Collector XML.
8. Project files: new/open/save, autosave, recent projects, logs, per-project
   settings.
9. Performance and scale: 500k-query core, 100k queries clustered in minutes,
   100k positions, million-row Excel import.
10. Settings and runtime: Windows 7-11, proxies, threads, XML limits.

---

## 1. Collection of semantic core (COL)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| COL-01 | Wordstat phrase collection | «Программа позволяет через сервис XMLRiver собирать семантическое ядро и частоты к уже собранным с сервиса Яндекса Wordstat или импортированным фразам.» Choose one or more left tabs, define masks per tab, choose «Область сбора» (left or right Wordstat column). | https://keyassort.com/instructions.html#instr3_1 | out-of-scope (network) | UV |
| COL-02 | Wordstat frequency collection | «Частоты WS»: choose which frequency to collect and map base, phrase, exact and refined frequencies to program columns; missing columns are created automatically. Two more Wordstat frequency types were added in 2.1.22. | https://keyassort.com/instructions.html#instr3_1 and https://keyassort.com/history.html (2.1.0, 2.1.22) | out-of-scope (network) | UV |
| COL-03 | Wordstat paging, depth and frequency filter | Settings «Парсить страниц», «Парсить с частотами», «Глубина парсинга». Depth example from the manual: depth 0 collects 40 pages of 50 phrases (2000 phrases); depth 1 first collects all refinements, then 40 pages for each of those 2000 refinements. | https://keyassort.com/instructions.html#instr2_3 | out-of-scope (network) | UV |
| COL-04 | Search suggestions Google/Yandex | «Сбор подсказок -> Google или Яндекс» through XMLRiver. Options: target tab, region, browser language, brute-force variants «Перебор с пробелом в конце» and «Кириллица». | https://keyassort.com/instructions.html#instr3_11 and https://keyassort.com/history.html (3.1.5) | out-of-scope (network) | UV |
| COL-05 | Similar-question parsing | Parses «Другие также ищут» in Google and «Люди ищут» in Yandex. | https://keyassort.com/history.html (3.1.18, 03.03.2026) | out-of-scope (network) | UV |
| COL-06 | Google SERP collection | Google data is collected through XMLRiver only. Direct Google parsing was disabled in 3.1.1; paged Google parsing was added in 3.1.2. Settings: request URL, proxy, domain/country/language/location, thread count, documents per page 5/10/15/20/30/50, Google domain, device desktop/tablet/mobile. | https://keyassort.com/instructions.html#instr2_3 and https://keyassort.com/history.html (3.1.1, 3.1.2) | out-of-scope (network) | UV |
| COL-07 | Yandex SERP collection | Yandex data through XMLRiver or Yandex Search API (ex Yandex.XML), XML output. Segments: Russian, world and Turkish internet. Settings: request URL, proxy, search region, documents per page 5-50, retry count, retry pause, threads (recommended 10; up to 30 historically), device. | https://keyassort.com/instructions.html#instr2_3 and https://keyassort.com/history.html (1.2.88) | out-of-scope (network) | UV |
| COL-08 | Collection source constraint | Google only via XMLRiver; Yandex via XMLRiver or Yandex Search API. No direct Google scraping in current versions. | https://keyassort.com/history.html (3.1.1) | out-of-scope (network) | ID |
| COL-09 | Both search engines in one project | The manual explicitly allows collecting SERP data for one project from both Yandex and Google and switching between them in the interface. | https://keyassort.com/instructions.html#instr3_2 | out-of-scope (network); data model is core | UV |
| COL-10 | Resume, restart, cancel, clear | If collection was interrupted, the program offers to collect again or continue. Progress is shown in the status bar; the cancel button appears during collection; collected data survives because of autosave; «Очистить загруженные URL» clears results. | https://keyassort.com/instructions.html#instr3_2 | out-of-scope (network) | UV |
| COL-11 | Re-collect selected phrases | Re-collect SERP data or Wordstat frequencies only for selected phrases. | https://keyassort.com/history.html (2.2.11, 30.11.2023) | out-of-scope (network) | UV |
| COL-12 | Geo-dependence analysis | Compares SERPs across regions and adds a column: «100% - топ полностью отличается, фраза геозависимая, 0% - топы совпадают, фраза геонезависимая.» Preset regions can be edited. | https://keyassort.com/instructions.html#instr3_3 and https://keyassort.com/history.html (2.2.24) | out-of-scope (network); the column is nice | UV |
| COL-13 | XMLRiver balance | Displays the XMLRiver account balance in the program. | https://keyassort.com/history.html (2.0.69, 24.12.2021) | out-of-scope (network) | UV |
| COL-14 | Concurrent collections | Several collection types can run at the same time. | https://keyassort.com/history.html (3.1.24, 08.05.2026) | out-of-scope (network) | UV |
| COL-15 | Delayed Yandex API mode | Switched XMLRiver Yandex Search API to delayed mode; «Скорость сбора выросла в несколько раз по сравнению с гибридным режимом.» xmlproxy.ru does not support delayed mode. | https://keyassort.com/history.html (3.1.15, 30.12.2025) | out-of-scope (network) | ID |
| COL-16 | Captcha handling | AntiCaptcha and RuCaptcha services or manual solving; there is an «антикапча» settings section. | https://keyassort.com/history.html (1.2.16, 1.2.87) and https://keyassort.com/instructions.html#instr2 | out-of-scope (network) | UV |
| COL-17 | Wordstat grouping during collection | Grouping option when collecting Wordstat phrases. | https://keyassort.com/history.html (3.0.19, 10.06.2025) | out-of-scope (network) | UV |
| COL-18 | Import from SEO services | Phrases can be imported from bukvarix, keys.so and similar services through the generic xlsx/csv import; the home page claims «Очень гибкий импорт. Можно импортировать фразы из большинства известных SEO-сервисов.» | https://keyassort.com/manual.html and https://keyassort.com/ | core (through import) | UV |

## 2. Cleaning (CLN)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| CLN-01 | Stop words | Multiple named stop-word lists; search area left/right/current tab/all tabs; wordform dependency «Да (частичное вхождение)», «Да (Полное вхождение)», «Нет»; results in a special tab; deletion there removes phrases from their source tabs; «Расположение» jumps to the source; copy stop-word list to clipboard; simple filter and sorting in the stop-word tool; quick add to lists; lemmatisation of all words to base form via the «ладонь» button. | https://keyassort.com/instructions.html#instr5_3 and https://keyassort.com/history.html (2.2.0, 2.2.12, 2.2.22, 3.0.9, 3.1.17) | core | UV |
| CLN-02 | Implicit duplicates | Search area right/left and current/all tabs; wordform exact or general (general finds all inflections); exclusion words for conjunctions and prepositions; special «Неявные дубли» tab; «Расположение» column; «Умная отметка» marks every phrase in a group except the top one; sorting before marking; deletions and colour marks propagate to source tabs; phrases can be moved to other tabs; tab closes by right-click. | https://keyassort.com/instructions.html#instr5_2 and https://keyassort.com/history.html (2.2.5, 2.2.16) | core | UV |
| CLN-03 | Find and replace | Search options: case sensitivity; area left/right/both; current tab or all tabs; normal or regular-expression mode; match part of phrase, whole word or whole phrase. «Найти всё» lists results and highlights them in the main UI. Replace tab adds the replacement string; «Заменить (F1)» and «Заменить всё». Example use: replace last year with current year. | https://keyassort.com/instructions.html#instr5_1 and https://keyassort.com/history.html (2.1.19) | core | UV |
| CLN-04 | Import-time de-duplication | After phrase import (except SERP-data import) the program removes duplicate and empty lines. | https://keyassort.com/history.html (1.0.9, 12.04.2016) | core | UV |
| CLN-05 | Multi-step text filter | Filter over phrases and groups with clickable «И», «ИЛИ», «+», «-» operators; the «Глаз» toggle hides phrases that do not match; «Отмена всех фильтров» clears text and colour filters; a colour filter is also present. | https://keyassort.com/instructions.html#instr7_1 | core | UV |
| CLN-06 | Extended and parameter filters | Expanded filter capabilities (2.2.15); filtering by numeric parameter columns (2.0.36); filter on the «релевантный url» column (2.0.77). | https://keyassort.com/history.html | nice | UV |
| CLN-07 | Phrases without SERP data | Context-menu command selects phrases for which no SERP data was collected. | https://keyassort.com/history.html (1.0.14, 21.04.2016) | nice | UV |
| CLN-08 | Trash bin | Deleted phrases are moved to a trash bin instead of being lost immediately. | https://keyassort.com/history.html (2.1.11, 17.11.2022) | nice | UV |
| CLN-09 | Row colouring | Eight configurable fill colours; rows and groups can be coloured; colour filter and «Выбор по цвету строки»; colour marks propagate from the implicit-duplicates tab. | https://keyassort.com/instructions.html#instr2_1 and https://keyassort.com/instructions.html#instr7_1 and https://keyassort.com/history.html (1.1.16, 1.2.23) | nice | UV |
| CLN-10 | Search by headings | Search by column headings. | https://keyassort.com/history.html (1.2.16, 18.08.2017) | nice | UV |
| CLN-11 | Mark operations | Unmark all phrases; invert marks within a group; mark phrases as marker phrases through the context menu. | https://keyassort.com/history.html (2.0.20, 2.0.69, 1.1.18) | core | UV |
| CLN-12 | Filter includes group names | Setting «При фильтрации учитывать названия групп и категорий»: when on, the filter also matches group and category names. | https://keyassort.com/instructions.html#instr2_1 | nice | UV |

## 3. Clustering (CLU)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| CLU-01 | Hard clustering | «При hard кластеризации запросы объединяются только если есть общий для всех запросов набор урлов, тоже больший или равен силе кластеризации.» High precision; recommended for commercial sites with high competition. | https://keyassort.com/instructions.html#instr2_2 | core | UV |
| CLU-02 | Middle clustering | «При middle методе мы берем один центральный запрос и сравниваем с ним другие на предмет совпадения урлов.» If the overlap reaches the strength threshold, the phrase is added. Positioned as a compromise between precision and recall. | https://keyassort.com/instructions.html#instr2_2 | core | UV |
| CLU-03 | Soft clustering | «...у запроса А есть общий набор URL с запросом Б, у запроса Б есть общий набор URL с запросом В. При этом запросы А и В будут объединены в одну группу, не смотря на то, что они могут не иметь общего набора URL.» High recall; recommended for informational sites. | https://keyassort.com/instructions.html#instr2_2 | core | UV |
| CLU-04 | Query migration | «Миграция запросов - Также называется перегруппировкой "на лету".» With migration enabled the program also checks maximum similarity, so a phrase can move to a stronger group instead of staying at the threshold. «В большинстве случаев, эта опция сильно повышает качество кластеризации, однако и увеличивает время кластеризации.» | https://keyassort.com/instructions.html#instr2_2 | core | UV |
| CLU-05 | Grouping strength | «сила группировки - это минимальное количество общих URL для образования группы.» Recommended clean values: hard 2, middle 3, soft 4. Editable in settings and inline in the main UI. | https://keyassort.com/instructions.html#instr2_2 and https://keyassort.com/page_faq.html | core | UV |
| CLU-06 | Marker phrases | Checkbox column appears when enabled; marked phrases become cluster tops. Context menu «Отметить выделенные фразы как маркерные». Intended for sites whose pages are already mapped to queries. | https://keyassort.com/instructions.html#instr2_2 and https://keyassort.com/instructions.html#instr4_1 | core | UV |
| CLU-07 | Clustering by site | Clustering that takes into account existing pages of a specified site that already rank for phrases from the core. Video walkthrough is linked from the manual. | https://keyassort.com/instructions.html#instr2_2 and https://keyassort.com/history.html (1.2.80) | core | UV |
| CLU-08 | Semantic expansion | «Автоматическое добавление новых фраз в имеющиеся группы справа с учётом интента этих групп.» Reviewers call this the killer feature: newly collected phrases automatically fall into existing clusters. | https://keyassort.com/instructions.html#instr2_2 and https://keyassort.com/history.html (1.2.62) and https://keyassort.com/reviews.html | core | UV |
| CLU-09 | Cluster by TOP N | TOP 3/5/10/15/20/30/50. Default is TOP 10. You can collect TOP 20 and then test clustering at 5/10/15/20. Warning: on large projects collecting more than TOP 10 may slow the program down. | https://keyassort.com/instructions.html#instr2_2 and https://keyassort.com/history.html (2.1.3) | core | UV |
| CLU-10 | URL exclusions | Ignore a URL list during clustering; ignore Yandex services, main pages, «найденные по ссылке», spectral primitives and fresh results; exclude domains, subdomains and sections such as `site.ru/shop`. | https://keyassort.com/instructions.html#instr2_2 and https://keyassort.com/history.html (1.1.2, 1.1.4, 1.2.16, 1.2.46) | core | UV |
| CLU-11 | Re-cluster a subset | Mark groups or phrases and press «Кластеризовать» to regroup only the marked items. | https://keyassort.com/instructions.html#instr4_1 and https://keyassort.com/history.html (1.0.11) | core | UV |
| CLU-12 | Strength preview | Each group shows the strength that was applied. Clicking the number previews re-clustering at a higher strength; «Сохранить» appends the new groups to the end of the list; «Отмена» keeps the original clustering. | https://keyassort.com/instructions.html#instr4_1 | nice | UV |
| CLU-13 | Compare tops | Select 2 to 10 phrases and press «Сравнить топы»; a window shows each phrase's top with colour-coded overlaps; available for Google and Yandex if data was collected; TOP depth can be chosen. | https://keyassort.com/instructions.html#instr4_2 and https://keyassort.com/history.html (2.0.9, 2.1.3) | core | UV |
| CLU-14 | Hotkey type switch | Switch clustering type with Ctrl+Tab or Ctrl+Shift+Tab. | https://keyassort.com/instructions.html#instr4_1 and https://keyassort.com/history.html (1.2.16) | nice | UV |
| CLU-15 | Pre-clustering dialog | Preliminary clustering settings window (3.1.27); it can be disabled in general settings (3.1.29). | https://keyassort.com/history.html | nice | UV |
| CLU-16 | Ungrouped bucket | After clustering, phrases that found no links are placed in a folder named «НЕ СГРУППИРОВАНО». | https://keyassort.com/instructions.html#instr4_1 and https://keyassort.com/history.html (1.0.17) | core | UV |
| CLU-17 | Synonym and transliteration tolerance | The home page claims grouping accounts for «синонимы, транслитерация и другие близкие написания слов и фраз», with examples «столетник» and «алоэ», «иван-чай» and «кипрей». This is a quality claim about the matching layer, not a separate UI feature. | https://keyassort.com/ and https://keyassort.com/manual.html | core | UV (algorithm claim) |
| CLU-18 | SERP-overlap basis | Clustering is defined as comparing common URLs from search results; one query consumes one XML limit. | https://keyassort.com/manual.html and https://keyassort.com/page_faq.html | core | UV |
| CLU-19 | Per-group strength display | The applied strength is shown next to each resulting group and is clickable for preview. | https://keyassort.com/instructions.html#instr4_1 | nice | UV |

## 4. Project structuring, categories and site structure (STR)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| STR-01 | Two-pane draft/final workflow | Left pane receives imported phrases and can be clustered automatically; right pane is for the final site structure. Reviewers describe it as «черновик и чистовик». | https://keyassort.com/instructions.html#instr7 and https://keyassort.com/reviews.html | core | UV |
| STR-02 | Unlimited nesting | «В правой же части есть возможность создавать неограниченную вложенность групп.» Warning: do not exceed 8 levels because Excel supports at most 8 levels on export. | https://keyassort.com/instructions.html#instr7_2 | core | UV |
| STR-03 | Group equals category | «группа и категория – это одна сущность, которая может содержать как вложенные группы, так и фразы.» | https://keyassort.com/instructions.html#instr7_2 | core | ID |
| STR-04 | Create subcategory | Right-click a group and choose «Создать группу/подкатегорию». | https://keyassort.com/instructions.html#instr7_2 | core | UV |
| STR-05 | Drag and drop matrix | Move phrases between groups in the left pane, in the right pane, and across panes; move groups from the left into a right-side category; move groups between right-side categories; dropping one group onto another in the left pane merges them; dropping onto a right tab header is supported since 3.2.5. | https://keyassort.com/instructions.html#instr7_2 and https://keyassort.com/history.html (3.2.5) | core | UV |
| STR-06 | Cut and paste | Phrases and groups can be cut and pasted through the context menu instead of dragging. | https://keyassort.com/instructions.html#instr7_2 | core | UV |
| STR-07 | Structure filter | Multi-step text filter with «И», «ИЛИ», «+», «-»; matches phrases, groups and categories; «Глаз» hides non-matching phrases; colour filter; clear-all button. | https://keyassort.com/instructions.html#instr7_1 | core | UV |
| STR-08 | Colour marking in structure | Eight configurable colours; rows can be coloured through the context menu; colour filter shows only used colours. | https://keyassort.com/instructions.html#instr7_1 | nice | UV |
| STR-09 | Group creation and deletion | «Плюс группа» creates an empty group at the bottom or merges selected groups and phrases; the trash button deletes marked groups. | https://keyassort.com/instructions.html#instr7_1 | core | UV |
| STR-10 | Export from structure menu | Export the right-side structure to Excel, Key Collector, or search-results CSV. | https://keyassort.com/instructions.html#instr7_1 | core | UV |
| STR-11 | Zoom | Changes the font size of the work area. | https://keyassort.com/instructions.html#instr7_1 | nice | UV |
| STR-12 | Multi-tab workspaces | New tabs on both sides for separate clustering or structuring; tabs can be moved (3.1.25); per-tab columns (3.1.9); Tab switches between panes. | https://keyassort.com/instructions.html#instr7_1 and https://keyassort.com/history.html | nice | UV |
| STR-13 | Marked versus selected | Explicit distinction between a marked phrase and a selected phrase; Ctrl/Shift multi-select; Space marks selected items. | https://keyassort.com/instructions.html#instr7_2 | core | UV |
| STR-14 | Group aggregates | Numeric parameter columns can be aggregated as sum, average, minimum or maximum; the result is shown above the group name. | https://keyassort.com/instructions.html#instr7_2 and https://keyassort.com/history.html (1.1.0) | core | UV |
| STR-15 | Manual group ordering | Groups in the right pane can be ordered manually; set sorting to «Только фразы» so automatic sorting does not destroy the order. | https://keyassort.com/instructions.html#instr7_2 | nice | UV |
| STR-16 | Auto-rename group headers | Setting «Автопереименование заголовков групп по верхней фразе при сортировке» renames groups when sorting by columns. | https://keyassort.com/instructions.html#instr2_1 | nice | UV |
| STR-17 | Comment column | Comment column in the right pane, enabled in settings. | https://keyassort.com/history.html (2.0.24, 09.12.2020) | nice | UV |
| STR-18 | Column management | «Вид -> Управление столбцами»: hide/show a column (hidden columns turn pink, data is retained); delete a column permanently; duplicate a position column; add a position column; rename or move columns. | https://keyassort.com/instructions.html#instr6 and https://keyassort.com/history.html (3.0.8) | core | UV |
| STR-19 | Column width persistence | Column widths are saved inside the project. | https://keyassort.com/history.html (2.0.31, 01.02.2021) | nice | ID |
| STR-20 | Undo and redo | Ctrl+Z and Ctrl+Y for recent actions. | https://keyassort.com/history.html (1.2.26, 19.10.2017) | core | UV |
| STR-21 | Move and delete hotkeys | F6 moves groups, F8 deletes them; hotkeys exist for group/category creation and for all import types. | https://keyassort.com/history.html (3.1.10, 2.0.13, 2.0.52) | nice | UV |
| STR-22 | Inline group rename | Groups are renamed without an extra dialog. | https://keyassort.com/history.html (1.2.22, 19.09.2017) | nice | UV |
| STR-23 | Keyboard cell selection | Cells can be selected from the keyboard. | https://keyassort.com/history.html (1.2.22) | nice | UV |
| STR-24 | Collapse top panel | The top panel can be collapsed. | https://keyassort.com/history.html (1.0.17, 06.05.2016) | nice | UV |
| STR-25 | Return preserves right groups | Returning phrases to the left pane preserves the groups already built on the right. | https://keyassort.com/history.html (1.2.24, 27.09.2017) | nice | UV |
| STR-26 | Invalid nesting blocked | A group cannot be moved inside its own child group. | https://keyassort.com/history.html (1.2.7, 29.03.2017) | core | ID |
| STR-27 | Drag selection count | While dragging, the number of selected groups and phrases is displayed. | https://keyassort.com/history.html (2.0.55, 25.08.2021) | nice | UV |
| STR-28 | Recalculation on move | Group operations are recalculated automatically when phrases or groups are moved. | https://keyassort.com/history.html (1.2.27, 22.10.2017) | core | ID |

## 5. Position tracking (POS)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| POS-01 | Position collection | Collect positions from Google, Yandex Live and Yandex Search API. | https://keyassort.com/instructions.html#instr6 and https://keyassort.com/instructions.html#instr8 | out-of-scope (live network) | UV |
| POS-02 | Position column setup | Add a position column: data source, promoted site URL, TOP depth, region, device, language. | https://keyassort.com/instructions.html#instr6 | core (data model) | UV |
| POS-03 | Duplicate position column | Duplicate an existing position column and edit the copy. | https://keyassort.com/instructions.html#instr6 | nice | UV |
| POS-04 | Import position history | Import xlsx or csv position history. Positions are displayed only in the right pane; if phrases are still on the left, history is stored and shown after the move. | https://keyassort.com/instructions.html#instr1 | core | UV |
| POS-05 | Competitor tracking | Add competitor sites and track their current positions for the same queries; compare positions in one table. | https://keyassort.com/programma-proverki-poziciy-saita.html and https://keyassort.com/instructions.html#instr8 | nice | UV |
| POS-06 | Target and relevant URL check | Shows the target URL being promoted, the actual page chosen by the search engine, and discrepancies / query cannibalisation. | https://keyassort.com/programma-proverki-poziciy-saita.html and https://keyassort.com/instructions.html#instr8 | core (data model) | UV |
| POS-07 | Scheduled auto-check | Enable auto-check, select tabs and position columns, weekdays and time, then save. Tray minimisation keeps the program available for scheduled checks. | https://keyassort.com/instructions.html#instr2_4 and https://keyassort.com/programma-proverki-poziciy-saita.html | out-of-scope (live network) | UV |
| POS-08 | Extended history view | Detailed history per query, period comparison, quick search for drops and growth, visual graphs. | https://keyassort.com/programma-proverki-poziciy-saita.html | nice | UV |
| POS-09 | Report export | Report includes positions and dynamics, period comparison, competitors, project visibility and structure; «Сформировать отчёт можно за несколько секунд.» | https://keyassort.com/programma-proverki-poziciy-saita.html | nice | UV |
| POS-10 | Analysis by URL part | Position analysis accepts a domain, a full page URL, or a part of a URL. | https://keyassort.com/history.html (3.1.17, 27.01.2026) | nice | UV |
| POS-11 | Relevant page column | Setting «Релевантная страница» adds a column showing pages of the specified site that rank for the query, if the column is enabled in «Вид -> Управление столбцами». | https://keyassort.com/instructions.html#instr2_1 | nice | UV |
| POS-12 | 100k keyword claim | «Проверяйте без ограничений, хоть 100 000 ключевых слов.» | https://keyassort.com/programma-proverki-poziciy-saita.html | nice | UV (claim) |
| POS-13 | Position import schema | Observed sample sheet «История позиций»: «Ключевое слово», «Теги», «Частотность», dated position columns, «Целевой URL», «Релевантный URL». | https://keyassort.com/files/2.xlsx and https://keyassort.com/instructions.html#instr1 | core | UV |
| POS-14 | Display constraint | Position history is only rendered in the right pane. | https://keyassort.com/instructions.html#instr1 | core | ID |

## 6. Niche leaders (NIC)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| NIC-01 | Top thematic sites | «Топ тематики» shows sites encountered in collected SERPs ordered by occurrence; only sites encountered 10 or more times are shown. | https://keyassort.com/instructions.html#instr5_4 | core | UV |
| NIC-02 | Top URLs per phrase and group | View top URLs for each phrase and for each group; in the group window, see which phrases a URL ranks for and its position in parentheses. | https://keyassort.com/instructions.html#instr5_4 | core | UV |
| NIC-03 | Yandex and Google tabs | Top thematic and SERP windows have separate Yandex and Google tabs. | https://keyassort.com/history.html (1.2.37, 20.02.2018) | nice | UV |
| NIC-04 | Mark phrases in TOP window | Phrases can be marked directly in the «ТОП выдачи по группе» window. | https://keyassort.com/history.html (2.2.13, 28.12.2023) | nice | UV |
| NIC-05 | Export top thematic | The xlsx export contains a «ТОП тематики» sheet; export of this form was added in 1.2.21. | https://keyassort.com/instructions.html#instr9 and https://keyassort.com/history.html (1.2.21) | core | UV |
| NIC-06 | Export TOP by group | Export the «ТОП по группе» form to Excel. | https://keyassort.com/history.html (2.0.11, 02.10.2020) | nice | UV |
| NIC-07 | Top thematic entry point | UI button that opens top thematic. | https://keyassort.com/history.html (1.1.5, 15.07.2016) | nice | UV |

## 7. Import, export and supported formats (IO)

### 7.1 Import

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| IO-01 | Import with parameters | Import xlsx or csv with several columns; choose the phrase column; verify or override the detected data type (numeric or string); choose whether to clear the project or append; map new columns to existing ones. Double-click edits type or mapping. | https://keyassort.com/instructions.html#instr1 | core | UV |
| IO-02 | Import with SERP data | Import xlsx or csv containing phrases and search-result data, choose the phrase column and the SERP column, then cluster immediately. Status bar reports how many phrases have clustering data. | https://keyassort.com/instructions.html#instr1 | core | UV |
| IO-03 | Import phrase list | Import a txt file with one phrase per line. | https://keyassort.com/instructions.html#instr1 | core | UV |
| IO-04 | Manual and clipboard import | Paste phrases from the clipboard into a dialog, one phrase per line. | https://keyassort.com/instructions.html#instr1 | core | UV |
| IO-05 | Import Key Collector 4 | Import a `.kc4` project with or without structure; choose which groups to load; import phrases, parameters and SERP data. | https://keyassort.com/instructions.html#instr1 | core | UV |
| IO-06 | Merge KeyAssort projects | Merge two program projects: all tabs of one project move into the other; the program asks how to map parameters such as frequency. | https://keyassort.com/instructions.html#instr1 and https://keyassort.com/history.html (2.0.35) | core | UV |
| IO-07 | Import site structure | Import a category structure from a txt file into the right pane; indentation must use tabs. | https://keyassort.com/instructions.html#instr1 and https://keyassort.com/history.html (1.2.46) | core | UV |
| IO-08 | Import positions | Import xlsx or csv position history. | https://keyassort.com/instructions.html#instr1 | core | UV |
| IO-09 | Import structure with parameters | When importing with parameters, the group structure can be imported as well. | https://keyassort.com/history.html (3.1.21, 03.04.2026) | nice | UV |
| IO-10 | Re-import and update parameters | Re-import parameters or update parameters for phrases already in the project. | https://keyassort.com/history.html (1.2.29, 11.11.2017) | core | UV |
| IO-11 | Large Excel import | «Теперь импортировать можно достаточно большие Excel-файлы (свыше миллиона ключей с параметрами).» | https://keyassort.com/history.html (1.2.31, 03.12.2017) | core | UV (claim) |
| IO-12 | Encoding autodetection | Text-file encoding is detected automatically on import. | https://keyassort.com/history.html (1.1.7, 21.08.2016) | core | ID |
| IO-13 | Ignore invalid URLs | Erroneous URLs can be skipped when importing SERP data. | https://keyassort.com/history.html (1.2.18, 24.08.2017) | nice | UV |
| IO-14 | Import hotkeys | Hotkeys for all import types. | https://keyassort.com/history.html (2.0.52, 05.08.2021) | nice | UV |
| IO-15 | CSV sample encoding | The published position-import example `1.csv` is UTF-16LE with BOM, semicolon-delimited and quoted. Columns match the position-history schema. | https://keyassort.com/files/1.csv | nice | ID |

### 7.2 Export

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| IO-16 | Excel export with three sheets | Export xlsx with sheets «Ключевые фразы», «Структура» and «ТОП тематики». The published sample confirms the sheet names; «Структура» contains URL1 to URL10 columns. | https://keyassort.com/instructions.html#instr9 and https://keyassort.com/files/export.xlsx | core | UV |
| IO-17 | Key Collector export | Export XML that can be imported into Key Collector 4 and later. | https://keyassort.com/instructions.html#instr9 and https://keyassort.com/history.html (1.2.73) | core | UV |
| IO-18 | SERP export | Export collected search results as csv. | https://keyassort.com/instructions.html#instr9 and https://keyassort.com/history.html (2.0.72) | core | UV |
| IO-19 | Positions export | Export positions as xlsx. | https://keyassort.com/instructions.html#instr9 | core | UV |
| IO-20 | Export only marked groups | Export can be limited to marked groups. | https://keyassort.com/history.html (1.2.21, 12.09.2017) | nice | UV |
| IO-21 | Export group aggregates | Group-operation values are written to export columns. | https://keyassort.com/history.html (1.2.20, 08.09.2017) | nice | UV |
| IO-22 | Export full category path | The category column contains the full path `категория\подкатегория\...`. | https://keyassort.com/history.html (1.0.17 and 1.2.5) | core | UV |
| IO-23 | Export TOP URLs | Export TOP URLs per phrase and per group; the setting «Топ для экспорта поисковой выдачи» controls how many URLs are written; TOP10 export can be toggled. | https://keyassort.com/instructions.html#instr2_1 and https://keyassort.com/history.html (1.2.33, 1.2.34) | core | UV |
| IO-24 | Export SERP data setting | «Добавить в файл экспорта данные о выдаче» writes collected URLs next to each phrase and 10 reference URLs next to each group name. | https://keyassort.com/instructions.html#instr2_1 | core | UV |
| IO-25 | Auto filename | Export filename is pre-filled from the project name. | https://keyassort.com/history.html (1.2.27, 22.10.2017) | nice | UV |
| IO-26 | Office-suite compatibility | Improved compatibility with office suites other than Microsoft Office. | https://keyassort.com/history.html (2.0.80, 15.05.2022) | nice | ID |
| IO-27 | Export performance | Excel export was rewritten and later optimised for large projects. | https://keyassort.com/history.html (1.0.5, 1.2.36) | nice | ID |

## 8. Project files, `.kap`, SQLite (PRJ)

| ID | Feature | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| PRJ-01 | Project lifecycle | File menu: create project, open project, save project as, import, and «Последние проекты» for recently opened projects. | https://keyassort.com/instructions.html#instr1 | core | UV |
| PRJ-02 | Autosave | An open project autosaves, so accidental closing does not lose data. | https://keyassort.com/instructions.html#instr1 | core | UV |
| PRJ-03 | Project logs | Optional log file next to the project; separate in-app log under «Сервис -> Лог». | https://keyassort.com/instructions.html#instr2_1 and https://keyassort.com/history.html (2.2.10) | nice | UV |
| PRJ-04 | Database engine change | Version 3.0.0 moved the project to a different DBMS. The site does not say which one. | https://keyassort.com/history.html (3.0.0, 30.09.2024) | core | ID |
| PRJ-05 | Storage optimisation | Data storage inside the project file was optimised. | https://keyassort.com/history.html (1.2.52, 22.10.2018) | nice | ID |
| PRJ-06 | Cleanup on close | Deleted phrases are purged when the project closes. | https://keyassort.com/history.html (2.0.34, 21.02.2021) | core | ID |
| PRJ-07 | Per-project regional settings | Collection regionality is saved separately for each project. | https://keyassort.com/history.html (2.0.6, 16.09.2020) | nice | ID |
| PRJ-08 | 64-bit build | A 64-bit version exists since 2.0.21. | https://keyassort.com/history.html (2.0.21, 18.11.2020) | core | ID |
| PRJ-09 | No temporary file | The program stopped creating a `*.tmp` file while working with a project. | https://keyassort.com/history.html (2.0.71, 20.01.2022) | nice | ID |
| PRJ-10 | `.kap` SQLite with encrypted names | The site never names the extension or engine. The OSS reverse engineering establishes a SQLite 3 database with AES-128-CBC encrypted group and phrase names. This row is a compatibility requirement, not a website claim. | `docs/kap-format.md` (not a website source) | core | ID |
| PRJ-11 | Settings file location | The settings file was moved to another directory in 2.1.27. | https://keyassort.com/history.html (2.1.27, 14.08.2023) | nice | ID |
| PRJ-12 | Project merge | Two KeyAssort projects can be merged; see IO-06. | https://keyassort.com/instructions.html#instr1 | core | UV |

## 9. Performance and scale claims (PRF)

| ID | Claim | Exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| PRF-01 | 500k-query core tested | «Программа тестировалась на ядре в 500 тысяч поисковых запросов. И это не предел.» | https://keyassort.com/ | core | UV (claim) |
| PRF-02 | 100k queries clustered in minutes | «Среднее ядро в 100 тысяч запросов кластеризуется всего за пару минут.» | https://keyassort.com/ | core | UV (claim) |
| PRF-03 | XMLRiver collection rate | «Скорость сбора в XMLRiver - от 10 тысяч запросов в час.» | https://keyassort.com/instructions.html#instr2_3 | out-of-scope (network) | UV (claim) |
| PRF-04 | 100k positions | «Проверяйте без ограничений, хоть 100 000 ключевых слов.» | https://keyassort.com/programma-proverki-poziciy-saita.html | nice | UV (claim) |
| PRF-05 | Historical 7x clustering speedup | «Примерно в 7 раз ускорен процесс кластеризации.» | https://keyassort.com/history.html (1.0.13, 21.04.2016) | nice | ID (claim) |
| PRF-06 | Hard clustering speedup | Speed of HARD clustering with and without migration was increased. | https://keyassort.com/history.html (1.2.9, 09.04.2017) | nice | ID (claim) |
| PRF-07 | Clustering optimisation | Clustering optimisation release. | https://keyassort.com/history.html (2.0.60, 22.09.2021) | nice | ID (claim) |
| PRF-08 | Large-project optimisation | Optimisation for large projects. | https://keyassort.com/history.html (2.0.28, 18.01.2021) | nice | ID (claim) |
| PRF-09 | Million-row Excel import | «...свыше миллиона ключей с параметрами.» | https://keyassort.com/history.html (1.2.31, 03.12.2017) | core | UV (claim) |
| PRF-10 | Export optimisation for large projects | Export optimised for large projects. | https://keyassort.com/history.html (1.2.36, 25.01.2018) | nice | ID (claim) |
| PRF-11 | Delayed Yandex mode speedup | «Скорость сбора выросла в несколько раз по сравнению с гибридным режимом.» | https://keyassort.com/history.html (3.1.15, 30.12.2025) | out-of-scope (network) | ID (claim) |
| PRF-12 | TOP10 recommendation | Collecting more than TOP 10 is not recommended on large projects because it may slow the program down. | https://keyassort.com/instructions.html#instr2_2 | core | UV (constraint) |
| PRF-13 | Third-party no-freeze claim | «...сервис не подвисает даже при работе с большими проектами, где семантика может достигать нескольких десятков тысяч запросов.» | https://keyassort.com/reviews.html (review 12) | nice | UV (claim) |
| PRF-14 | Report generation speed | «Сформировать отчёт можно за несколько секунд.» | https://keyassort.com/programma-proverki-poziciy-saita.html | nice | UV (claim) |
| PRF-15 | Import and export speed work | Import-with-parameters speedup and export rewrite are listed in the changelog. | https://keyassort.com/history.html (2.0.52, 1.0.5) | nice | ID (claim) |

## 10. Settings, limits, OS and runtime requirements (SET)

| ID | Feature or constraint | Description and exact wording | Source | Priority | Visibility |
| --- | --- | --- | --- | --- | --- |
| SET-01 | Supported OS | «Программа тестировалась под Windows 7, 8, 10, 11.» Windows 8 problems can be worked around with Windows 7 compatibility mode. macOS runs through a virtual machine. | https://keyassort.com/page_faq.html | core | UV (constraint) |
| SET-02 | Parallels file access | «Для работы в программе на виртуальной Windows - необходимо сохранять проекты в каталог, который доступен только одной операционной системе(Windows).» Parallels does not allow exclusive access to a shared folder. | https://keyassort.com/page_faq.html | nice | UV (constraint) |
| SET-03 | Installation requirements | Installer needs access to its directories; run as administrator; disable antivirus/firewall or add an exception. | https://keyassort.com/page_faq.html | nice | UV (constraint) |
| SET-04 | XML limits | One query consumes one limit: «Вам нужно 1000 лимитов, столько же, сколько и запросов.» XMLRiver price example: 1000 limits cost 10 to 20 roubles. | https://keyassort.com/page_faq.html | core | UV (constraint) |
| SET-05 | Settings sections | Five sections: general settings, clustering, data collection, anticaptcha, proxy. | https://keyassort.com/instructions.html#instr2 | nice | UV |
| SET-06 | General settings list | Tooltips; save log to file; include group and category names in filtering; add SERP data to export; auto-rename group headers by top phrase when sorting; minimise to tray; «Релевантная страница» column; eight configurable fill colours; sorting scope (phrases, groups, both); TOP depth for SERP export. | https://keyassort.com/instructions.html#instr2_1 | core | UV |
| SET-07 | Clustering settings list | Default grouping strength; clustering type; query migration; marker phrases; semantic expansion; clustering by site; cluster-by TOP; ignore rules. | https://keyassort.com/instructions.html#instr2_2 | core | UV |
| SET-08 | Google collection settings | XMLRiver request URL; proxy; domain, country, language, location; thread count; documents per page 5-50; Google domain; device desktop/tablet/mobile. | https://keyassort.com/instructions.html#instr2_3 | out-of-scope (network) | UV |
| SET-09 | Yandex collection settings | XMLRiver or Yandex Search API URL; proxy; search region; documents per page 5-50; retry count; retry pause; thread count; device; region. | https://keyassort.com/instructions.html#instr2_3 | out-of-scope (network) | UV |
| SET-10 | Wordstat settings | Pages to parse; frequency range filter; parsing depth. | https://keyassort.com/instructions.html#instr2_3 | out-of-scope (network) | UV |
| SET-11 | Proxy management | Add proxies from clipboard, one per line, as `host:port:login:password` or `host:port`; double-click a parameter to edit it. Proxies are only needed when XMLRiver or Yandex Search API is unavailable directly. | https://keyassort.com/instructions.html#instr2_5 | out-of-scope (network) | UV |
| SET-12 | Thread limit | Thread count cannot exceed the number of proxies plus the main IP address. Yandex recommendation is 10 threads; up to 30 threads were supported historically. | https://keyassort.com/instructions.html#instr2_3 and https://keyassort.com/history.html (1.2.88) | out-of-scope (network) | UV (constraint) |
| SET-13 | Nesting limit for Excel | More than 8 nesting levels is not recommended because Excel supports at most 8 levels on export. | https://keyassort.com/instructions.html#instr7_2 | core | UV (constraint) |
| SET-14 | Compare limit | TOP comparison works on 2 to 10 selected phrases. | https://keyassort.com/instructions.html#instr4_2 | core | UV (constraint) |
| SET-15 | Top thematic threshold | Only sites encountered 10 or more times are shown. | https://keyassort.com/instructions.html#instr5_4 | core | UV (constraint) |
| SET-16 | Documents-per-page options | 5, 10, 15, 20, 30, 50. | https://keyassort.com/instructions.html#instr2_3 | out-of-scope (network) | UV (constraint) |
| SET-17 | Colour count | Eight configurable fill colours. | https://keyassort.com/instructions.html#instr2_1 | nice | UV (constraint) |
| SET-18 | Sorting scopes | Sort only phrases, only groups, or both; separate sort settings for the left pane. | https://keyassort.com/instructions.html#instr2_1 and https://keyassort.com/history.html (2.2.7) | nice | UV |
| SET-19 | Notifications | In-program archive of important news and notifications. | https://keyassort.com/instructions.html#instr10 and https://keyassort.com/history.html (2.1.24) | nice | UV |
| SET-20 | Feature voting | Users can propose features and vote on existing ideas; work is prioritised by importance to the majority. | https://keyassort.com/page_faq.html | out-of-scope (process) | UV |
| SET-21 | Licence | Full version is free; licence is perpetual; updates are free; software is provided "as is". | https://keyassort.com/download.html | out-of-scope (business) | UV |
| SET-22 | No published runtime requirements | The site states no RAM, CPU, disk or .NET version requirements. Only the OS list exists. | https://keyassort.com/page_faq.html and https://keyassort.com/download.html | core | ID (gap) |

---

## What the site does NOT claim

This section exists to stop the reimplementation from over-scoping. None of the
following is claimed anywhere on the audited pages.

- No file-format contract. The site never names `.kap`, SQLite, the table
  schema, or the encryption scheme. Compatibility work must rely on the
  binaries and reverse engineering, not on vendor documentation.
- No API, CLI, headless mode or scripting interface. The product is a Windows
  desktop GUI only.
- No native macOS or Linux build. macOS is explicitly a virtual-machine
  workaround.
- No cloud service, sync, multi-user collaboration or account system. The
  position-tracking page explicitly advertises «Без облачных ограничений, без
  подписок, без потери данных.»
- No own search index or crawler. SERP data comes from Google through
  XMLRiver, and from Yandex through XMLRiver or Yandex Search API. Direct
  Google parsing was removed in 3.1.1.
- No machine learning, embeddings, LLM or semantic vector model. Clustering is
  defined strictly as URL-overlap analysis of collected SERPs.
- No published precision/recall numbers, benchmark methodology or hardware
  specification behind the 500k and 100k claims.
- No RAM, CPU, disk or .NET runtime requirement.
- No hard maximum number of phrases. The largest tested core is 500k, with
  «И это не предел».
- No CTR, traffic, conversion or revenue forecasting. Position reports show
  positions, dynamics, competitors and visibility, not traffic value.
- No content generation, brief generation or competitor page-content analysis.
  The niche-leader feature is a domain-frequency list, not a content tool.
- No automatic report delivery by email or schedule. Reports are exported
  files; only position checks are scheduled.
- No proxy rotation or proxy-pool health management. Proxies are a static list
  used to raise the thread ceiling.
- No plugin system, extension API or custom scripting.
- No guarantee of recovery or repair. The licence is "as is".
- No claim that the left pane supports nested groups. Nesting is a right-pane
  feature only.
- No claim that all SEO services are supported by name. The site says
  «большинство известных SEO-сервисов» through generic xlsx/csv import, plus
  explicit Key Collector 4 integration.
- No documented encoding policy. The only evidence is the published UTF-16LE
  CSV sample and the changelog note about encoding autodetection.

## Appendix A. Exact performance and scale claims

Quoted verbatim, with source:

1. «Программа тестировалась на ядре в 500 тысяч поисковых запросов. И это не
   предел.» - https://keyassort.com/
2. «Среднее ядро в 100 тысяч запросов кластеризуется всего за пару минут.» -
   https://keyassort.com/
3. «Скорость сбора в XMLRiver - от 10 тысяч запросов в час.» -
   https://keyassort.com/instructions.html#instr2_3
4. «Проверяйте без ограничений, хоть 100 000 ключевых слов.» -
   https://keyassort.com/programma-proverki-poziciy-saita.html
5. «Теперь импортировать можно достаточно большие Excel-файлы (свыше
   миллиона ключей с параметрами).» - https://keyassort.com/history.html
   (1.2.31)
6. «Примерно в 7 раз ускорен процесс кластеризации.» -
   https://keyassort.com/history.html (1.0.13)
7. «Скорость сбора выросла в несколько раз по сравнению с гибридным режимом.»
   - https://keyassort.com/history.html (3.1.15)
8. «Сформировать отчёт можно за несколько секунд.» -
   https://keyassort.com/programma-proverki-poziciy-saita.html
9. «...сервис не подвисает даже при работе с большими проектами, где
   семантика может достигать нескольких десятков тысяч запросов.» -
   https://keyassort.com/reviews.html (review 12)

Scale-related limits that are stated as product rules, not benchmarks:

- 500k queries tested; no stated upper bound.
- 100k positions supported "without restrictions".
- More than 1,000,000 Excel rows with parameters importable.
- TOP 3/5/10/15/20/30/50 for collection and clustering; TOP 10 is the
  recommended default and the manual warns that larger TOP values slow down
  large projects.
- 5/10/15/20/30/50 documents per page.
- 2 to 10 phrases in TOP comparison.
- 8 nesting levels maximum for Excel export.
- Sites must appear at least 10 times to enter top thematic.
- Up to 30 Yandex threads historically; 10 recommended; thread count is capped
  by proxies plus the main IP.
- One XML limit per query.

## Appendix B. Observed sample-file formats

These were inspected directly; they are stronger evidence than the prose.

### B.1 `export.xlsx` (https://keyassort.com/files/export.xlsx)

Sheets, in order:

1. `Ключевые фразы` - columns observed: `№`, `Фраза`, `Категория`,
   `кол-во фраз в группе`, `(WS)`, `"_WS"`, `CPCYD`. The category value is a
   full path such as `Финансы/кредит для ип`.
2. `Структура` - columns observed: `Фраза`, `кол-во`, `(WS)`, `"_WS"`,
   `CPCYD`, `URL1` through `URL10`. Group rows carry a value such as `3/61` in
   the `кол-во` column.
3. `ТОП тематики` - columns observed: `№`, `Домен`, `Запросов в ТОП`.

### B.2 `2.xlsx` (https://keyassort.com/files/2.xlsx)

Single sheet `История позиций`. Columns observed: `Ключевое слово`, `Теги`,
`Частотность`, then dated position columns (`05.05.2023`, `04.05.2023`, ...),
then `Целевой URL` and `Релевантный URL`. This is the position-import schema
referenced by POS-13.

### B.3 `1.csv` (https://keyassort.com/files/1.csv)

UTF-16LE with BOM, semicolon delimiter, every field quoted. Header matches the
position-import schema: `Ключевое слово`; `Теги`; `Частотность`; dated
position columns; `Целевой URL`; `Релевантный URL`.

## Appendix C. Feature-bearing releases

Only releases that introduce or materially change a feature are listed. Pure
"мелкие правки" releases are omitted. Dates are as published.

| Version | Date | Feature introduced or changed |
| --- | --- | --- |
| 3.2.5 | 2026-11-25 | Move phrases and groups onto the right tab header |
| 3.1.29 | 2026-08-27 | Disable preliminary clustering settings |
| 3.1.27 | 2026-08-12 | Preliminary clustering settings dialog |
| 3.1.25 | 2026-07-08 | Move tabs |
| 3.1.24 | 2026-05-08 | Run several collection types concurrently |
| 3.1.21 | 2026-04-03 | Import group structure together with parameters |
| 3.1.18 | 2026-03-03 | Parse similar questions in Google and Yandex |
| 3.1.17 | 2026-01-27 | Position analysis by full URL or URL part; lemmatise stop words |
| 3.1.15 | 2025-12-30 | Delayed Yandex Search API mode via XMLRiver |
| 3.1.10 | 2025-11-17 | F6 move groups, F8 delete groups |
| 3.1.9 | 2025-11-07 | Per-tab columns |
| 3.1.5 | 2025-10-01 | Google and Yandex search-suggestion collection |
| 3.1.2 | 2025-09-16 | Paged Google parsing |
| 3.1.1 | 2025-09-08 | Direct Google collection disabled |
| 3.1.0 | 2025-09-04 | Position checking added |
| 3.0.19 | 2025-06-10 | Grouping during Wordstat phrase collection |
| 3.0.18 | 2025-06-04 | New Wordstat collection through XMLRiver |
| 3.0.9 | 2024-11-29 | Simple filter and sorting in stop words |
| 3.0.8 | 2024-11-19 | View -> Column management |
| 3.0.0 | 2024-09-30 | Third major version; project moved to another DBMS |
| 2.2.24 | 2024-04-29 | Geo-dependence analysis |
| 2.2.22 | 2024-04-04 | Copy stop words to clipboard |
| 2.2.16 | 2024-01-19 | Transfer checkmarks from implicit duplicates to source tabs |
| 2.2.15 | 2024-01-18 | Expanded filters |
| 2.2.13 | 2023-12-28 | Mark phrases in the TOP-by-group window |
| 2.2.12 | 2023-12-12 | Quick add to stop-word lists |
| 2.2.11 | 2023-11-30 | Re-collect SERP or frequencies for selected phrases |
| 2.2.10 | 2023-11-22 | In-app project log |
| 2.2.7 | 2023-11-01 | Separate sort settings for the left pane |
| 2.2.5 | 2023-10-20 | Implicit duplicates |
| 2.2.0 | 2023-08-22 | Stop words |
| 2.1.24 | 2023-07-04 | Notifications |
| 2.1.22 | 2023-06-27 | Two more Wordstat frequency types; TOP50 Yandex via XMLRiver |
| 2.1.19 | 2023-05-01 | Find and replace |
| 2.1.15 | 2023-02-03 | Delete and clear columns |
| 2.1.11 | 2022-11-17 | Trash bin for deleted phrases |
| 2.1.7 | 2022-10-03 | Wordstat phrase parsing through XMLRiver |
| 2.1.3 | 2022-08-14 | Cluster by TOP 3; TOP selection in TOP comparison |
| 2.1.0 | 2022-07-17 | Wordstat frequency parsing through XMLRiver |
| 2.0.80 | 2022-05-15 | Compatibility with non-Microsoft office suites |
| 2.0.77 | 2022-03-23 | Filter on the relevant-URL column |
| 2.0.76 | 2022-03-14 | XMLRiver through a proxy |
| 2.0.72 | 2022-01-21 | SERP export; TOP depth for export |
| 2.0.69 | 2021-12-24 | XMLRiver balance; unmark all phrases |
| 2.0.41 | 2021-06-01 | Relevant page display |
| 2.0.38 | 2021-04-20 | Import parameters from csv |
| 2.0.36 | 2021-04-07 | Filter by loaded parameter columns |
| 2.0.35 | 2021-03-17 | Merge KeyAssort projects |
| 2.0.34 | 2021-02-21 | Purge deleted phrases on close; groups from marked phrases |
| 2.0.31 | 2021-02-01 | Save column widths in the project |
| 2.0.24 | 2020-12-09 | Comment column in the right pane |
| 2.0.23 | 2020-11-30 | Edit phrases and their parameters |
| 2.0.21 | 2020-11-18 | 64-bit build |
| 2.0.20 | 2020-11-18 | Invert marks within a group |
| 2.0.13 | 2020-10-09 | Hotkeys for moves, groups and categories |
| 2.0.12 | 2020-10-05 | Show or hide phrases that do not match the filter |
| 2.0.11 | 2020-10-02 | Export TOP-by-group form to Excel |
| 2.0.10 | 2020-09-28 | Clustering on the fly |
| 2.0.9 | 2020-09-21 | TOP comparison |
| 2.0.6 | 2020-09-16 | Per-project regional collection settings |
| 1.2.80 | 2019-12-28 | Clustering by site |
| 1.2.73 | 2019-05-28 | Key Collector 4 export |
| 1.2.68 | 2019-04-13 | Manual group ordering in the right pane |
| 1.2.62 | 2019-01-20 | Semantic expansion |
| 1.2.57 | 2018-12-03 | Google collection through XMLRiver |
| 1.2.46 | 2018-07-01 | Exclude site sections; structure import |
| 1.2.37 | 2018-02-20 | Yandex and Google tabs in TOP windows |
| 1.2.33 | 2017-12-19 | Export TOP10 per phrase and group |
| 1.2.31 | 2017-12-03 | Excel import above one million keys |
| 1.2.29 | 2017-11-11 | Re-import and update parameters |
| 1.2.26 | 2017-10-19 | Undo and redo |
| 1.2.23 | 2017-09-25 | Colour filters |
| 1.2.21 | 2017-09-12 | Export top thematic; export only marked groups |
| 1.2.20 | 2017-09-08 | Extended filters; export group operations |
| 1.2.16 | 2017-08-18 | Google parsing; captcha services; log; search by headings; Ctrl+Tab; URL ignore list |
| 1.2.13 | 2017-05-24 | Proxy support |
| 1.2.8 | 2017-04-03 | Multithreaded Yandex collection |
| 1.2.1 | 2017-02-10 | SOFT, MIDDLE and HARD clustering with and without migration |
| 1.1.19 | 2017-02-08 | Alt+Click opens the SERP in a browser |
| 1.1.18 | 2017-01-26 | Mark phrases as marker phrases via context menu |
| 1.1.16 | 2017-01-12 | Row colouring |
| 1.1.7 | 2016-08-21 | Text encoding autodetection |
| 1.1.5 | 2016-07-15 | Show URLs per phrase and per union; top thematic button |
| 1.1.4 | 2016-07-04 | Ignore "found by link", spectral primitives and fresh results |
| 1.1.3 | 2016-06-24 | Add SERP data to existing phrases |
| 1.1.2 | 2016-06-22 | Choose TOP depth for clustering; ignore Yandex services and main pages |
| 1.1.0 | 2016-05-31 | Group operations on numeric columns; count column; manual column reorder |
| 1.0.17 | 2016-05-06 | Full category path in export; "НЕ СГРУППИРОВАНО" group |
| 1.0.16 | 2016-04-26 | Two-sheet export: phrases and structure |
| 1.0.14 | 2016-04-21 | Select phrases without collected data |
| 1.0.11 | 2016-04-14 | Merge marked phrases into a group; cluster only marked items |
| 1.0.9 | 2016-04-12 | Clipboard and manual import; marker phrases; import-time dedupe |
| 1.0.8 | 2016-04-08 | Nested subcategories; export groups; recent projects |
| 1.0.7 | 2016-03-30 | SERP-data import; xmlproxy.ru support |
| 1.0.6 | 2016-03-30 | Excel import rewrite; tooltips |
| 1.0.4 | 2016-03-27 | Search-region selection |
| 1.0.1 | 2016-03-20 | First public release |
