# Behavior protocol matrix

Status legend: `todo` — no protocol yet; `probe` — protocol written, not verified;
`impl` — implementation changed, differential test pending; `verified` — oracle and ours match
on the controlled fixture; `browser` — exercised in the local browser against a reference
project copy, oracle differential still open; `n/a` — not observable in the local toolkit.

Generated from `docs/audit/feature-matrix.json`. Update the last three columns by hand.

## CLN

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| CLN-01 | Stop words | core | implemented | probe | `apply_stop_words` partial/full/none | wordform rules documented; result tab not diffed |
| CLN-02 | Implicit duplicates | core | implemented | probe | `find_duplicates`, `mark_duplicates` (Marker) | exact/general documented; smart mark inferred |
| CLN-03 | Find and replace | core | implemented | verified | `find`, `replace` (part/word/phrase, regex) | columns + duplicate guard verified 2026-12-02 |
| CLN-04 | Import-time de-duplication | core | implemented | impl | importer dedupe | existing tests |
| CLN-05 | Multi-step text filter | core | implemented | probe | `filter_phrases`, `inline_filter` | operators documented; counts pending |
| CLN-06 | Extended and parameter filters | nice | implemented | probe | `filter_by_parameters` | ours syntax, scope verified |
| CLN-07 | Phrases without SERP data | nice | implemented | probe | `phrases_without_serp` | scope verified |
| CLN-08 | Trash bin | nice | implemented | probe | `trash`/`restore` (Disabled) | trash table absent; delete not diffed |
| CLN-09 | Row colouring | nice | implemented | probe | `set_color`/`clear_color` | BackColor verified in unit tests |
| CLN-10 | Search by headings | nice | implemented | probe | `find_groups`, `include_groups` | group-name matching implemented |
| CLN-11 | Mark operations | core | implemented | probe | `set_marker`, `mark_duplicates` | Marker=1 smart mark |
| CLN-12 | Filter includes group names | nice | implemented | probe | `include_groups` | CLN-12 flag implemented |

## CLU

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| CLU-01 | Hard clustering | core | implemented | clustering.md §5.3 | `_hard_groups` (id-order seed + common intersection) | verified s3 TOP20 fixture |
| CLU-02 | Middle clustering | core | implemented | clustering.md §5.2 | `_middle_groups` (id-order star, singleton seeds retained) | verified full clean 2149/2156 exact, Jaccard 0.9987 |
| CLU-03 | Soft clustering | core | implemented | clustering.md §5.1 | `_soft_groups` (components, min-id top) | verified s3 TOP20 fixture |
| CLU-04 | Query migration | core | implemented | clustering.md §5.2, §5.3 | `_migrate` (existing-top moves / component rebuild) | verified full clean + fx300 |
| CLU-05 | Grouping strength | core | implemented | clustering.md §5 | `_load_url_sets`, `_edges_at_strength` | verified s2/s3/s4 matrix |
| CLU-06 | Marker phrases | core | implemented | clustering.md §6.3 | `cluster(markers=...)`, `POST /api/workspace/marker` | default off verified; marker seed inferred |
| CLU-07 | Clustering by site | core | implemented | clustering.md §6.1 | `ClusterEngine.cluster_by_site` → `Clusters.idUrlSite` | unit + API run; target-site source inferred |
| CLU-08 | Semantic expansion | core | implemented | clustering.md §6.2 | `ClusterEngine.expand`, `_expand_semantics` | live 301 phrases; no oracle run |
| CLU-09 | Cluster by TOP N | core | implemented | clustering.md §5 | `_load_url_sets(top_n)` | verified TOP 10/20 |
| CLU-10 | URL exclusions | core | partial | clustering.md §6.4 | `_parse_exclusions`, `_is_excluded`, settings checkboxes | empty URL verified; flag predicates unit-tested |
| CLU-11 | Re-cluster a subset | core | partial | clustering.md §1.2 | `apply_clusters(visible_scope=True)` | partial run (cluster-test.kap) |
| CLU-12 | Strength preview | nice | missing | todo | — | — |
| CLU-13 | Compare tops | core | partial | clustering.md §3 | `compare_tops` | spec (no oracle run) |
| CLU-14 | Hotkey type switch | nice | missing | todo | — | — |
| CLU-15 | Pre-clustering dialog | nice | missing | todo | — | — |
| CLU-16 | Ungrouped bucket | core | implemented | clustering.md §5 | `apply_clusters` sentinel -1 | verified fixture |
| CLU-17 | Synonym and transliteration tolerance | core | missing | clustering.md §3.10 | — | — |
| CLU-18 | SERP-overlap basis | core | implemented | clustering.md §5 | `_pair_counts` (non-empty TOP-N URL ids) | verified fixture |
| CLU-19 | Per-group strength display | nice | partial | clustering.md §5 | `ClusterResult.strength`, `StrongClustering` | verified write |

## COL

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| COL-01 | Wordstat phrase collection | out-of-scope | implemented | impl | `collect_wordstat`; live `/wordstat/new/json` popular/associations | live 2026-12-03 |
| COL-02 | Wordstat frequency collection | out-of-scope | implemented | impl | `collect_wordstat_frequencies`; `write_frequencies` P_N1..P_N4, midnight date | fixture |
| COL-03 | Wordstat paging, depth and frequency filter | out-of-scope | implemented | impl | `pages`, `depth`, `freq_min`/`freq_max` | live 2026-12-03 |
| COL-04 | Search suggestions Google/Yandex | out-of-scope | implemented | impl | POST `setab=tips`, brute-force alphabets, Cyrillic filter | live 2026-12-03 |
| COL-05 | Similar-question parsing | out-of-scope | implemented | impl | `collect_questions`; Google live, Yandex inferred | live 2026-12-03 |
| COL-06 | Google SERP collection | out-of-scope | implemented | impl | `collect_serp`; TOP 20 = 2 pages, `loc`/`country`/`lr`/`domain`/`device` | live 2026-12-03; oracle skips existing rows |
| COL-07 | Yandex SERP collection | out-of-scope | implemented | impl | `collect_serp`; TOP 10 live, `lr`/`lang`/`domain`/`device`, delayed | live 2026-12-03 |
| COL-08 | Collection source constraint | out-of-scope | implemented | impl | XMLRiver only; no direct scraping | fixture |
| COL-09 | Both search engines in one project | core | implemented | impl | `SearchSystem` 1/2 rows are independent | `test_serp.py` |
| COL-10 | Resume, restart, cancel, clear | out-of-scope | partial | impl | `skip`, `stop()`, `reset()`, `SerpRepository.clear`; no UI prompt | fixture |
| COL-11 | Re-collect selected phrases | out-of-scope | implemented | impl | per-phrase replace in `set_phrase_urls` | `test_serp.py` |
| COL-12 | Geo-dependence analysis | out-of-scope | partial | probe | `GeoMatches*` preserved; percentage not computed | — |
| COL-13 | XMLRiver balance | out-of-scope | implemented | impl | `balance()` → `/api/get_balance/` | fixture |
| COL-14 | Concurrent collections | out-of-scope | implemented | impl | `threads=` on SERP/Wordstat | fixture |
| COL-15 | Delayed Yandex API mode | out-of-scope | implemented | impl | `/yandex/xml` submit + `req_id` poll + base64 | fixture |
| COL-16 | Captcha handling | out-of-scope | partial | impl | `<captcha>` raises retryable `CollectError`; no solver service | fixture |
| COL-17 | Wordstat grouping during collection | out-of-scope | implemented | impl | `collect_wordstat_with_edges` + `write_wordstat_edges`; CLI/web wiring | oracle depth-0 shape verified 2026-12-03 |
| COL-18 | Import from SEO services | core | partial | todo | generic CSV/XLSX import, no per-service presets | `test_import_export.py` |

## IO

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| IO-01 | Import with parameters | core | implemented | probe | `importer.inspect_param_file`/`read_param_rows` + `KapProject.import_param_rows` (types, mapping, structure, update-on-duplicate) | web wizard pending |
| IO-02 | Import with SERP data | core | implemented | probe | `serp.inspect_serp_file`/`import_serp_urls` (phrase+URL columns, per-engine replace) | web dialog pending |
| IO-03 | Import phrase list | core | implemented | probe | `importer.read_phrases` line-based TXT, explicit UTF-8/Win-1251 | `test_formats.py` |
| IO-04 | Manual and clipboard import | core | implemented | probe | multiline `POST /api/workspace/import/text` → `add_left_phrases`; right-pane paste pending | `test_web.py` |
| IO-05 | Import Key Collector 4 | core | implemented | probe | `formats.import_kc4(mode=one_list/left/right, group_ids, engine_map, update_*)` | `test_kc4_import_modes.py` |
| IO-06 | Merge KeyAssort projects | core | implemented | probe | `formats.merge_projects(tabs=[...])` preserves selected tabs; legacy flatten explicit | `test_merge_tabs.py` |
| IO-07 | Import site structure | core | implemented | probe | `import_structure_txt(encoding=...)`, parent, groups_created/reused | `test_web_structure_import.py` |
| IO-08 | Import positions | core | implemented | probe | `create_column`, `Date YYYY-MM-DD`, new phrases `Cluster=-1`, `URLID` kept | `test_positions_import_oracle.py` |
| IO-09 | Import structure with parameters | nice | partial | probe | `import_param_rows(structure=..., update_structure_on_duplicate=...)`; wizard column mapping pending | — |
| IO-10 | Re-import and update parameters | core | implemented | probe | `pr_update_params` updates only empty/default `P_*` | `test_import_params_db.py` |
| IO-11 | Large Excel import | core | partial | probe | streaming `iter_phrases_xlsx` (read_only) | — |
| IO-12 | Encoding autodetection | core | implemented | probe | TXT/CSV explicit encoding (UTF-8/CP1251/UTF-16); XLSX native | `test_importer_header.py` |
| IO-13 | Ignore invalid URLs | nice | missing | probe | `serp.import_serp_urls` skips invalid URLs (no toggle) | `test_web_serp_import.py` |
| IO-14 | Import hotkeys | nice | missing | probe | no CLI hotkeys (web/CLI only) | — |
| IO-15 | CSV sample encoding | nice | implemented | probe | `import_positions` accepts the UTF-16LE `1.csv` sample | `test_positions_import_oracle.py` |
| IO-16 | Excel export with three sheets | core | implemented | verified | `formats.export_three_sheet`; cell parity with `marked.xlsx` | `test_formats_parity.py` |
| IO-17 | Key Collector export | core | implemented | probe | `formats.write_kc_xml`; metadata shape, no KC4 confirmation | `test_formats_parity.py` |
| IO-18 | SERP export | core | implemented | verified | `serp.export_csv`; byte parity with `serp-top5.csv` | `test_formats_parity.py` |
| IO-19 | Positions export | core | partial | impl | `formats.export_positions`; import-schema round-trip | `test_formats.py` |
| IO-20 | Export only marked groups | nice | implemented | verified | `export_three_sheet(marked_only=True)`; oracle has all groups, 1 phrase | `test_formats_parity.py` |
| IO-21 | Export group aggregates | nice | implemented | verified | structure-sheet group `_WS` sums exported phrases | `test_formats_parity.py` |
| IO-22 | Export full category path | core | implemented | verified | `Категория` = `root/sub/leaf` with `/` in the oracle | `test_formats_parity.py` |
| IO-23 | Export TOP URLs | core | implemented | verified | `formats.export_top_urls`; cell parity with `top-4479.xlsx` | `test_formats_parity.py` |
| IO-24 | Export SERP data setting | core | implemented | verified | URL1..URL10 and 10 group reference URLs in the oracle | `test_formats_parity.py` |
| IO-25 | Auto filename | nice | implemented | probe | web download filename from project stem; CLI needs `-o` | `test_web.py` |
| IO-26 | Office-suite compatibility | nice | partial | probe | openpyxl OOXML output; no LibreOffice matrix | — |
| IO-27 | Export performance | nice | partial | probe | in-memory workbook; no large-project benchmark | — |

## NIC

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| NIC-01 | Top thematic sites | core | missing | positions-niche.md §1.1 | `NicheAnalysis.top_thematic` (scheme://host) | verified (full top-20 row-for-row) |
| NIC-02 | Top URLs per phrase and group | core | missing | positions-niche.md §1.2 | `top_urls`, `top_urls_for_cluster`, `top_urls_with_phrases` | verified (cluster 4479, 90/90) |
| NIC-03 | Yandex and Google tabs | nice | missing | positions-niche.md §1.1 | engine 1/2 filter | verified (Google data, Yandex empty) |
| NIC-04 | Mark phrases in TOP window | nice | missing | positions-niche.md §1.2 | `top_urls_with_phrases` phrase ids/text | partial (data verified, UI marking N/A) |
| NIC-05 | Export top thematic | core | missing | positions-niche.md §1.1 | `formats.export_three_sheet` ТОП тематики | partial (scheme://host key matches vendor sample) |
| NIC-06 | Export TOP by group | nice | missing | positions-niche.md §1.2 | `formats.export_top_urls` | verified (4479 export 90/90) |
| NIC-07 | Top thematic entry point | nice | missing | positions-niche.md §1.1 | `cli niche-top`; web workspace | partial (CLI entry point) |

## POS

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| POS-01 | Position collection | out-of-scope | implemented | positions-niche.md §4 | `PositionStore.check`, `positions-check` CLI | verified live 2026-12-03 (CPS_1 rows) |
| POS-02 | Position column setup | core | implemented | positions-niche.md §1.3 | `PositionStore.columns/add_column/update_column/delete_column` | verified (schema + oracle ColumnsSettings registration) |
| POS-03 | Duplicate position column | nice | missing | positions-niche.md §1.3 | `PositionStore.duplicate_column` | partial (synthetic test only) |
| POS-04 | Import position history | core | implemented | positions-niche.md §1.3 | `PositionStore.import_history`, `formats.import_positions` | RE + samples: existing CPS column, Positions only, midnight dates; oracle import completion pending |
| POS-05 | Competitor tracking | nice | missing | positions-niche.md §1.3 | `PositionStore.competitors` | partial (derived from Positions.URLID) |
| POS-06 | Target and relevant URL check | core | implemented | positions-niche.md §4 | `PositionStore.check`, `target_url`, `relevant_url` | verified live 2026-12-03 |
| POS-07 | Scheduled auto-check | out-of-scope | implemented | positions-niche.md §3 | `autocheck.run_autocheck` + `/api/workspace/autocheck/run` (explicit consumer, no daemon) | unit + web tests |
| POS-08 | Extended history view | nice | partial | positions-niche.md §1.3 | `history_matrix`, `prune_history`, `count_history` | prune preview implemented; cutoff `<` inferred |
| POS-09 | Report export | nice | implemented | positions-niche.md §6 | `PositionStore.report` (`История позиций`) + `PositionStore.site_report` (File-menu engine-named sheets); `/api/workspace/positions/history.xlsx` / `export.xlsx` | all four oracle workbooks reproduced cell-for-cell 2026-12-04; «Видимость сайта» stays `'-'` (no matched-URL sample) |
| POS-10 | Analysis by URL part | nice | missing | positions-niche.md §1.3 | `url_part_analysis` | partial |
| POS-11 | Relevant page column | nice | partial | positions-niche.md §1.3 | `relevant_url` | partial |
| POS-12 | 100k keyword claim | nice | missing | positions-niche.md §3 | — | n/a (performance claim) |
| POS-13 | Position import schema | core | implemented | positions-niche.md §1.3 | `import_positions` | verified (vendor samples 2.xlsx/1.csv; only Positions written) |
| POS-14 | Display constraint | core | not-applicable | positions-niche.md §1.3 | `report` right-pane filter | verified (protocol) |

## PRF

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| PRF-01 | 500k-query core tested | core | partial | todo | — | — |
| PRF-02 | 100k queries clustered in minutes | core | missing | todo | — | — |
| PRF-03 | XMLRiver collection rate | out-of-scope | not-applicable | todo | — | — |
| PRF-04 | 100k positions | nice | not-applicable | todo | — | — |
| PRF-05 | Historical 7x clustering speedup | nice | not-applicable | todo | — | — |
| PRF-06 | Hard clustering speedup | nice | not-applicable | todo | — | — |
| PRF-07 | Clustering optimisation | nice | not-applicable | todo | — | — |
| PRF-08 | Large-project optimisation | nice | not-applicable | todo | — | — |
| PRF-09 | Million-row Excel import | core | partial | todo | — | — |
| PRF-10 | Export optimisation for large projects | nice | partial | todo | — | — |
| PRF-11 | Delayed Yandex mode speedup | out-of-scope | not-applicable | todo | — | — |
| PRF-12 | TOP10 recommendation | core | not-applicable | todo | — | — |
| PRF-13 | Third-party no-freeze claim | nice | partial | todo | — | — |
| PRF-14 | Report generation speed | nice | not-applicable | todo | — | — |
| PRF-15 | Import and export speed work | nice | partial | todo | — | — |

## PRJ

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| PRJ-01 | Project lifecycle | core | partial | ui.md §menus | `KapProject.create` seed byte-identical to `oracle-empty.kap` (24 Properties, 7 columns, root group); GUI open pending | DB diff |
| PRJ-02 | Autosave | core | implemented | todo | — | — |
| PRJ-03 | Project logs | nice | partial | ui.md §dialogs | `Сервис → Лог` reads the project `Log` table | browser |
| PRJ-04 | Database engine change | core | implemented | kap-format.md §1 | sqlite3 over the project file | verified |
| PRJ-05 | Storage optimisation | nice | partial | todo | — | — |
| PRJ-06 | Cleanup on close | core | not-applicable | todo | — | — |
| PRJ-07 | Per-project regional settings | nice | partial | todo | — | — |
| PRJ-08 | 64-bit build | core | not-applicable | todo | — | — |
| PRJ-09 | No temporary file | nice | implemented | todo | — | — |
| PRJ-10 | `.kap` SQLite with encrypted names | core | implemented | kap-format.md §2 | `crypto.encrypt/decrypt` | verified |
| PRJ-11 | Settings file location | nice | not-applicable | todo | — | — |
| PRJ-12 | Project merge | core | partial | todo | `formats.merge_projects` (id remap, parameter mapping) | synthetic test |

## SET

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| SET-01 | Supported OS | core | not-applicable | todo | — | — |
| SET-02 | Parallels file access | nice | not-applicable | todo | — | — |
| SET-03 | Installation requirements | nice | not-applicable | todo | — | — |
| SET-04 | XML limits | core | not-applicable | todo | — | — |
| SET-05 | Settings sections | nice | implemented | ui.md §dialogs | workspace settings dialog, five sections | browser |
| SET-06 | General settings list | core | partial | ui.md §dialogs | real options wired; backendless options disabled with a reason | browser |
| SET-07 | Clustering settings list | core | implemented | ui.md §dialogs | `Настройки кластеризации` → `Properties` (OSS.Clustering*) | browser |
| SET-08 | Google collection settings | out-of-scope | not-applicable | todo | — | — |
| SET-09 | Yandex collection settings | out-of-scope | not-applicable | todo | — | — |
| SET-10 | Wordstat settings | out-of-scope | not-applicable | todo | — | — |
| SET-11 | Proxy management | out-of-scope | not-applicable | todo | — | — |
| SET-12 | Thread limit | out-of-scope | not-applicable | todo | — | — |
| SET-13 | Nesting limit for Excel | core | not-applicable | todo | — | — |
| SET-14 | Compare limit | core | not-applicable | todo | — | — |
| SET-15 | Top thematic threshold | core | not-applicable | todo | — | — |
| SET-16 | Documents-per-page options | out-of-scope | not-applicable | todo | — | — |
| SET-17 | Colour count | nice | implemented | ui.md §columns | 8-slot palette, `BackColor` 1..8 | browser |
| SET-18 | Sorting scopes | nice | partial | structure.md §5 | web `SORT_KEYS` / `_sort_nodes`; UI scope selects disabled | server sort API; no column sorting in workspace |
| SET-19 | Notifications | nice | implemented | ui.md §dialogs | `SettingsDB.Notice` archive + `notices.read_notices/mark_viewed`, session stack | unit + web tests |
| SET-20 | Feature voting | out-of-scope | not-applicable | todo | — | — |
| SET-21 | Licence | out-of-scope | not-applicable | todo | — | — |
| SET-22 | No published runtime requirements | core | not-applicable | todo | — | — |

## UI

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| UI-01 | Dual-pane workspace | core | implemented | ui.md §visible-scope | left `Phrases.Visible=1` 1,643/203, right `ResTable` 12,246/462 | browser |
| UI-02 | Visible-scope rule | core | implemented | ui.md §visible-scope | left `Phrases.Visible`/`Clusters.Visible`, right `ResTable.Disabled`; hidden rows return via «Показывать скрытые» | browser + test |
| UI-03 | Tab strip | core | implemented | ui.md §tabs | `Tabs` CRUD, new tab starts empty, rename/delete | browser |
| UI-04 | Column manager | core | implemented | ui.md §columns | `ColumnsSettingsByTabs` checklist + `Σ▾` quick toggle + per-column Σ/funnel (`GrOper`) | browser + oracle |
| UI-05 | Colour palette | nice | implemented | ui.md §columns | `BackColor` 1..8 on clusters/phrases/rows | browser |
| UI-06 | Filter operators | core | partial | ui.md §checklist | `Содержит`/`Не содержит`/`Состоит из`, word count, chip, reset; client-side over loaded rows; state persisted per project in `localStorage` | browser + static test |
| UI-07 | Ribbon flyouts and collection | core | implemented | ui.md §checklist | suggestions/questions/Wordstat/SERP via XMLRiver; clear error offline | browser |
| UI-08 | Row context menus | core | implemented | ui.md §checklist | add, rename, delete, copy, move, colour, show/hide | browser |
| UI-09 | Settings dialog | nice | implemented | ui.md §dialogs | five sections; `Properties` + `localStorage` | browser |
| UI-10 | Notifications and log | nice | implemented | ui.md §dialogs | session cards + `SettingsDB.Notice` archive with viewed state; `Log` table viewer; positions view | unit + web tests |
| UI-11 | Compare tops | core | implemented | ui.md §checklist | 2-10 phrases, exact error text, overlap table | browser |
| UI-12 | Export and trash | core | implemented | ui.md §checklist | CSV/XLSX, selection export, delete flows | browser |

## STR

| ID | Feature | Priority | OSS status | Protocol | Ours | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| STR-01 | Two-pane draft/final workflow | core | partial | structure.md §1 | `pane_counts`, `tree(visible_only=True)` | scope |
| STR-02 | Unlimited nesting | core | implemented | structure.md §3.3 | `create_group(parent_id=...)` | verified |
| STR-03 | Group equals category | core | implemented | structure.md §3 | `create_group`; language differential | verified |
| STR-04 | Create subcategory | core | implemented | structure.md §3.3 | `create_group(parent_id=...)` | verified |
| STR-05 | Drag and drop matrix | core | partial | structure.md §1.4, §5 | `move_group`, `move_phrase` | partial (UI drag open) |
| STR-06 | Cut and paste | core | partial | structure.md §5 | `move_group`, `move_phrase` | partial (no clipboard) |
| STR-07 | Structure filter | core | partial | todo | — | — |
| STR-08 | Colour marking in structure | nice | partial | todo | — | — |
| STR-09 | Group creation and deletion | core | implemented | structure.md §5 | `create_group`, `delete_group` | partial (UI `-` open) |
| STR-10 | Export from structure menu | core | partial | todo | — | — |
| STR-11 | Zoom | nice | missing | todo | — | — |
| STR-12 | Multi-tab workspaces | nice | partial | structure.md §4 | `tabs`, `create_tab`, `rename_tab`, `delete_tab` | partial (TypeTab/rows verified) |
| STR-13 | Marked versus selected | core | partial | todo | — | — |
| STR-14 | Group aggregates | core | partial | todo | — | — |
| STR-15 | Manual group ordering | nice | partial | structure.md §5 | `move_group` | verified |
| STR-16 | Auto-rename group headers | nice | missing | structure.md §5 | — | open UI experiment |
| STR-17 | Comment column | nice | partial | todo | — | — |
| STR-18 | Column management | core | missing | structure.md §4 | `create_tab` copies `ColumnsSettingsByTabs` | partial |
| STR-19 | Column width persistence | nice | implemented | ui.md §columns | `WidthLeft_*`/`WidthRight_*` via `POST /api/workspace/column-width`; header drag handle | unit + web tests |
| STR-20 | Undo and redo | core | missing | todo | — | — |
| STR-21 | Move and delete hotkeys | nice | not-applicable | todo | — | — |
| STR-22 | Inline group rename | nice | implemented | structure.md §5 | `rename_group` | verified |
| STR-23 | Keyboard cell selection | nice | not-applicable | todo | — | — |
| STR-24 | Collapse top panel | nice | not-applicable | todo | — | — |
| STR-25 | Return preserves right groups | nice | implemented | structure.md §1.4 | `move_phrase` | verified |
| STR-26 | Invalid nesting blocked | core | implemented | structure.md §5 | `move_group` cycle check | verified |
| STR-27 | Drag selection count | nice | missing | todo | — | — |
| STR-28 | Recalculation on move | core | implemented | structure.md §5 | `move_group`/`move_phrase`/`delete_*` | verified |
