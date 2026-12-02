# Feature traceability matrix: website features vs keyassort-oss

Status: audit artefact, generated 2026-12-02. No source changes.
Companion: `website-features.md` (claim catalog), `PLAN.md` (schema), `real-types.txt` (extracted .NET inventory).

> Current implementation status is tracked in [`WAVE1-STATUS.md`](WAVE1-STATUS.md).
> This matrix is the pre-implementation audit snapshot; its counts below are
> intentionally left as the audit found them.

## Method and limits

- The 174 feature rows are parsed verbatim from `docs/audit/website-features.md`; no claim was added or dropped.
- The .NET side comes from `docs/dotnet-types.json`, filtered by a Python script to 447 real `KeyAssort*` types (ILProtector thunks removed) and written to `real-types.txt`. The 24 MB JSON was never loaded into the model context.
- The OSS side was read from `src/keyassort` and `tests`; each `implemented`/`partial` row cites a symbol or a test.
- `not-applicable` means the feature depends on live network access, the Windows shell, the WinForms host or a vendor business process, not that it was skipped.
- Per-row `keyassort_types` are carried in `feature-matrix.json`; the md tables show the OSS side and the namespace mapping is in the last section.

### Status definitions

- `implemented` — the behaviour is available through the library/CLI/web API and is covered by a test.
- `partial` — data is preserved or a narrower behaviour exists; the user-facing feature is not equivalent.
- `missing` — no corresponding code path.
- `not-applicable` — out of scope for a local, cross-platform data toolkit.

### Confidence

- `high` — symbol plus test, or unambiguous absence.
- `medium` — symbol exists, behaviour inferred or only partially exercised.
- `low` — data pass-through only or no test.

## Summary

- Total website features: **174**
- Priority split: core **83**, nice **63**, out-of-scope **28**
- All features: implemented **16**, partial **43**, missing **67**, not-applicable **48**
- Core features only: implemented **12**, partial **26**, missing **35**, not-applicable **10** (applicable core: 73)
- Core coverage, weighted (implemented=1, partial=0.5, divided by applicable core): **34.2%**

Weighted coverage is deliberately harsh: a partial counts half, and network/Windows-only rows are removed from the denominator rather than counted as wins.

### Coverage by category

| Cat | Name | Total | Core | Impl | Part | Miss | N/A | Applicable | Weighted cov. | Core impl/part/miss | Core cov. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| COL | Collection of semantic core | 18 | 2 | 0 | 3 | 0 | 15 | 3 | 50.0% | 0/2/0 | 50.0% |
| CLN | Cleaning | 12 | 6 | 1 | 3 | 8 | 0 | 12 | 20.8% | 1/2/3 | 33.3% |
| CLU | Clustering | 19 | 15 | 0 | 3 | 16 | 0 | 19 | 7.9% | 0/2/13 | 6.7% |
| STR | Structuring / categories | 28 | 15 | 8 | 11 | 5 | 4 | 24 | 56.2% | 6/7/2 | 63.3% |
| POS | Position tracking | 14 | 5 | 0 | 4 | 9 | 1 | 13 | 15.4% | 0/3/1 | 37.5% |
| NIC | Niche leaders | 7 | 3 | 0 | 0 | 7 | 0 | 7 | 0.0% | 0/0/3 | 0.0% |
| IO | Import / export | 27 | 18 | 3 | 9 | 15 | 0 | 27 | 27.8% | 2/6/10 | 27.8% |
| PRJ | Project files / .kap | 12 | 7 | 4 | 3 | 2 | 3 | 9 | 61.1% | 3/1/1 | 70.0% |
| PRF | Performance claims | 15 | 4 | 0 | 5 | 1 | 9 | 6 | 41.7% | 0/2/1 | 33.3% |
| SET | Settings / runtime | 22 | 8 | 0 | 2 | 4 | 16 | 6 | 16.7% | 0/1/1 | 25.0% |

## Top 10 highest-impact missing features

| # | ID | Feature | Impact | Why it matters |
| ---: | --- | --- | ---: | --- |
| 1 | CLU-01 | Hard clustering | 100 | Hard clustering is the product's core algorithm; without it the tool cannot build groups from SERP overlap. |
| 2 | CLU-03 | Soft clustering | 98 | Soft clustering covers the informational-site use case and is the highest-recall mode. |
| 3 | CLU-02 | Middle clustering | 96 | Middle clustering is the default compromise mode; all three share one engine. |
| 4 | CLN-01 | Stop words | 92 | Stop words are the first cleaning step in every workflow and gate import quality. |
| 5 | CLN-02 | Implicit duplicates | 90 | Implicit duplicates are the second cleaning step; the site sells this as a headline feature. |
| 6 | CLN-05 | Multi-step text filter | 86 | Multi-step И/ИЛИ/+/- filtering is used on every large project; only substring search exists. |
| 7 | IO-05 | Import Key Collector 4 | 84 | Key Collector 4 .kc4 import is the main migration path for existing users. |
| 8 | IO-17 | Key Collector export | 82 | Key Collector XML export is the main hand-off to the rest of the SEO stack. |
| 9 | CLU-08 | Semantic expansion | 78 | Semantic expansion is the reviewer-called killer feature; requires a clustering engine first. |
| 10 | IO-16 | Excel export with three sheets | 72 | The three-sheet Excel export is the deliverable users actually send to clients. |

## Claims with no corresponding .NET type

These are the website statements that the metadata cannot corroborate. They are not necessarily false; they are either algorithm behaviour, third-party library behaviour or marketing.

| Claim | Statement | What the metadata shows | Verdict |
| --- | --- | --- | --- |
| CLU-17 | Clustering accounts for synonyms, transliteration and similar spellings (столетник/алоэ, иван-чай/кипрей). | No Synonym, Translit or Morph type exists in the 447-type inventory. ClusteringHard/Middle/Soft operate on HashSet<int> URL ids only; the only lemma helper is frmStopWords' _mystemTransform (external mystem service). | Marketing gloss over URL-overlap clustering; no in-assembly synonym dictionary. |
| PRF-01/PRF-02/PRF-09 | 500k-query core tested; 100k queries clustered in a couple of minutes; >1M-row Excel import. | No benchmark type, no timing fields, no hardware spec in metadata. Claims are unverifiable from the API; PRF-02 cannot be tested at all until a clustering engine exists. | Performance claim, not an API contract. |
| IO-26 | Improved compatibility with office suites other than Microsoft Office. | No type or test; it is a property of the EPPlus/OpenXML writer, not of the domain model. | Implementation detail stated as a feature. |
| COL-18 | Phrases can be imported from most known SEO services (bukvarix, keys.so, ...). | No per-service parser type. Only generic ImportMain/ParamsImport plus explicit ImportKeyCollector. Support is a consequence of generic xlsx/csv mapping. | True but generic; no service-specific integration exists. |

## What this proves / does not prove

**Proves:**

- The project can open, decrypt, edit and re-save real `.kap` files, and the crypto layer is byte-identical to `KeyAssort.Security.Encryptor`.
- The group/phrase tree model, import/export of keyword lists, language tooling and integrity validation exist at API level and are tested.
- The .NET surface that implements each website feature exists and is named; 447 real types were inventoried without reading the 24 MB JSON into context.
- Which feature IDs have no OSS code path at all.

**Does not prove:**

- Behavioural equivalence. No differential test runs the same operation in KeyAssort 3.2.5 and keyassort-oss and compares results.
- Clustering parity: the OSS has no clustering engine, so CLU-01..CLU-19 are judged by data model only.
- UI parity: the web UI is not the WinForms UI; drag-and-drop, hotkeys, column management and undo are absent by design.
- Performance parity: no 500k/100k benchmark was run for this matrix; PRF rows are claims, not measurements.
- That a `partial` row is good enough. It only says a narrower code path exists.

## Namespace-to-feature mapping used

| .NET namespace | Role | Feature families |
| --- | --- | --- |
| `KeyAssort.DAL`, `KeyAssort.Model` | data access and domain model | PRJ, STR, IO data model, POS storage |
| `KeyAssort.Import` | every import path | IO-01..IO-15 |
| `KeyAssort.Export` | xlsx / xml / txt export | IO-16..IO-27, NIC-05/06 |
| `KeyAssort.Clustering` | soft/middle/hard engine | CLU-01..CLU-19 |
| `KeyAssort` (MainForm, Tab, GlobalParams) | app shell and workflows | STR, SET, PRJ, PRF |
| `KeyAssort.View`, `KeyAssort.Controls` | WinForms presentation | UI surface for every family |
| `KeyAssort.Security` | AES-128-CBC encryptor | PRJ-10 |
| `KeyAssort.Parsing` | network collection | COL-01..COL-17 |

## Full matrix

### COL — Collection of semantic core

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| COL-01 | Wordstat phrase collection | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-02 | Wordstat frequency collection | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-03 | Wordstat paging, depth and frequency filter | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-04 | Search suggestions Google/Yandex | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-05 | Similar-question parsing | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-06 | Google SERP collection | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-07 | Yandex SERP collection | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-08 | Collection source constraint | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-09 | Both search engines in one project | core | partial | kap.KapProject.phrases; models.Phrase.params; per-engine _Y/_G columns preserved | tests/test_real_project.py::test_real_project_reads | Both engines' paired columns survive round-trip, but there is no engine selector or per-engine view | medium |
| COL-10 | Resume, restart, cancel, clear | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-11 | Re-collect selected phrases | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-12 | Geo-dependence analysis | out-of-scope | partial | kap._RESULT_GROUP_SQL (GeoMatches* columns preserved); no model field | no test | Geo-dependence percentage is stored but never surfaced | low |
| COL-13 | XMLRiver balance | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-14 | Concurrent collections | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-15 | Delayed Yandex API mode | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-16 | Captcha handling | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-17 | Wordstat grouping during collection | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| COL-18 | Import from SEO services | core | partial | importer.read_phrases; kap.KapProject.import_phrases | tests/test_import_export.py::test_import_csv | Generic CSV/XLSX only; no bukvarix/keys.so presets, but the generic path covers them | medium |

### CLN — Cleaning

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CLN-01 | Stop words | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-02 | Implicit duplicates | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-03 | Find and replace | core | partial | kap.KapProject.phrases(search=); kap.search_phrases; web /search; web group search | tests/test_kap_read.py::test_phrase_search; tests/test_web.py::test_global_search | Case-insensitive substring only; no regex, whole-word, whole-phrase modes and no replace | high |
| CLN-04 | Import-time de-duplication | core | implemented | kap.KapProject.add_phrases (skip existing); importer.normalize_phrases | tests/test_import_export.py::test_import_duplicates_are_skipped | Dedupe is scoped to the target group, not project-wide; empty lines are dropped | high |
| CLN-05 | Multi-step text filter | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-06 | Extended and parameter filters | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-07 | Phrases without SERP data | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-08 | Trash bin | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-09 | Row colouring | nice | partial | models.Group.back_color; kap._RESULT_GROUP_SQL; kap._insert_phrase (BackColor=-1) | tests/test_real_project.py::test_real_project_write_cycle | Colour is preserved on existing rows but there is no colour editor; new rows are forced to -1 | medium |
| CLN-10 | Search by headings | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLN-11 | Mark operations | core | partial | kap._insert_phrase (Marker=0); kap._phrase_select | no test | Marker column is preserved; no mark/unmark/invert operations | low |
| CLN-12 | Filter includes group names | nice | missing | — | no test | No implementation in src/keyassort | medium |

### CLU — Clustering

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CLU-01 | Hard clustering | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-02 | Middle clustering | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-03 | Soft clustering | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-04 | Query migration | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-05 | Grouping strength | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-06 | Marker phrases | core | partial | Clusters.Marker column preserved; kap._insert_phrase (Marker=0) | no test | Marker data survives but cannot be set or used as cluster tops | low |
| CLU-07 | Clustering by site | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-08 | Semantic expansion | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-09 | Cluster by TOP N | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-10 | URL exclusions | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-11 | Re-cluster a subset | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-12 | Strength preview | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-13 | Compare tops | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-14 | Hotkey type switch | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-15 | Pre-clustering dialog | nice | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-16 | Ungrouped bucket | core | partial | kap.KapProject.stats (unclustered_phrases); kap.KapProject.clusters | tests/test_kap_read.py::test_tree_clusters | The Clusters root sentinel is read, but no clustering run ever creates the bucket | medium |
| CLU-17 | Synonym and transliteration tolerance | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-18 | SERP-overlap basis | core | missing | — | no test | No implementation in src/keyassort | medium |
| CLU-19 | Per-group strength display | nice | partial | models.Cluster.strong_clustering; kap._CLUSTER_GROUP_SQL | tests/test_kap_read.py::test_tree_clusters | Applied strength is exposed as a field; no preview/re-cluster interaction | medium |

### STR — Structuring / categories

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| STR-01 | Two-pane draft/final workflow | core | partial | kap.KapProject.tree(tab='results'/'clusters'); web /tree | tests/test_kap_read.py::test_tree_results; tests/test_kap_read.py::test_tree_clusters | Both trees exist as separate views; no side-by-side draft/final pane | high |
| STR-02 | Unlimited nesting | core | implemented | kap.KapProject.create_group(parent_id=...); ResTable.parentID | tests/test_kap_write.py::test_create_group_invariants | No depth cap is enforced; Excel's 8-level limit is not checked | high |
| STR-03 | Group equals category | core | implemented | kap.KapProject.groups/create_group/delete_group on ResTable | tests/test_kap_read.py::test_tree_returns_hierarchy | Groups and categories are the same entity, as in the original | high |
| STR-04 | Create subcategory | core | implemented | kap.KapProject.create_group(parent_id=...); web POST /groups | tests/test_web.py::test_create_group | None | high |
| STR-05 | Drag and drop matrix | core | partial | kap.move_group; kap.move_phrase; web POST /groups/{id}/move and /phrases/{id}/move | tests/test_kap_write.py::test_move_group; tests/test_kap_write.py::test_move_phrase | Move semantics work; no drag-and-drop in the web UI | high |
| STR-06 | Cut and paste | core | partial | kap.move_group; kap.move_phrase | tests/test_kap_write.py::test_move_phrase | No clipboard cut/paste; move is the only transfer primitive | medium |
| STR-07 | Structure filter | core | partial | kap.phrases(search=, language=); web group phrase search | tests/test_web.py::test_group_search_within_group | Single substring plus language; no И/ИЛИ/+/- operators and no colour filter | high |
| STR-08 | Colour marking in structure | nice | partial | models.Group.back_color; kap._RESULT_GROUP_SQL | tests/test_real_project.py::test_real_project_write_cycle | Colour is preserved, not editable | medium |
| STR-09 | Group creation and deletion | core | implemented | kap.create_group; kap.delete_group; web POST /groups and /groups/{id}/delete | tests/test_kap_write.py::test_delete_group_recursive; tests/test_web.py::test_delete_empty_group | Deletion requires an explicit recursive flag for non-empty groups | high |
| STR-10 | Export from structure menu | core | partial | kap.export_csv; kap.export_xlsx; exporter.write_rows | tests/test_import_export.py::test_export_csv_full | CSV/XLSX only; no Key Collector or SERP CSV from the structure view | high |
| STR-11 | Zoom | nice | missing | — | no test | No implementation in src/keyassort | medium |
| STR-12 | Multi-tab workspaces | nice | partial | kap.KapProject.info (tabs list); db.normalize_tab | tests/test_kap_read.py::test_info_counts | Only the results/clusters logical tabs; no create/rename/move-tab operations | medium |
| STR-13 | Marked versus selected | core | partial | marker column preserved; no selection model in models/web | no test | No marked-vs-selected distinction | low |
| STR-14 | Group aggregates | core | partial | kap._direct_phrase_counts; models.Group.phrase_count | tests/test_kap_read.py::test_info_counts | Group counts are computed; no sum/avg/min/max over numeric parameter columns | medium |
| STR-15 | Manual group ordering | nice | partial | kap.move_group (SortOrder renumbering) | tests/test_kap_write.py::test_move_group_renumbers_siblings | Order is maintained but there is no explicit manual-ordering UI | medium |
| STR-16 | Auto-rename group headers | nice | missing | — | no test | No implementation in src/keyassort | medium |
| STR-17 | Comment column | nice | partial | kap._RESULT_GROUP_SQL (ResTable.Comment preserved) | no test | Comment column survives but is not exposed in models or the web UI | low |
| STR-18 | Column management | core | missing | — | no test | No implementation in src/keyassort | medium |
| STR-19 | Column width persistence | nice | not-applicable | column widths live in the project DB and are never rewritten | no test | Preserved by pass-through; no width UI | medium |
| STR-20 | Undo and redo | core | missing | — | no test | No implementation in src/keyassort | medium |
| STR-21 | Move and delete hotkeys | nice | not-applicable | CLI subcommands replace desktop hotkeys | tests/test_cli.py::test_parser_has_all_commands | No keyboard shortcuts in a browser/CLI context | high |
| STR-22 | Inline group rename | nice | implemented | kap.rename_group; web POST /groups/{id}/rename | tests/test_kap_write.py::test_rename_group | None | high |
| STR-23 | Keyboard cell selection | nice | not-applicable | browser table selection | no test | Host UI concern, not a data feature | high |
| STR-24 | Collapse top panel | nice | not-applicable | no top panel in the web UI | no test | Host UI concern | high |
| STR-25 | Return preserves right groups | nice | implemented | kap.move_phrase touches ResTable only; Clusters untouched | tests/test_kap_write.py::test_move_phrase | Left/right trees are independent by construction | medium |
| STR-26 | Invalid nesting blocked | core | implemented | kap.move_group cycle check | tests/test_kap_write.py::test_move_group_rejects_cycles | None | high |
| STR-27 | Drag selection count | nice | missing | no drag-and-drop | no test | No drag, so no drag-selection counter | high |
| STR-28 | Recalculation on move | core | implemented | kap.move_group/move_phrase/delete_* (SortOrder renumbering, count recompute) | tests/test_kap_write.py::test_group_sort_order_stays_contiguous; tests/test_kap_write.py::test_delete_phrase_renumbers | None | high |

### POS — Position tracking

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| POS-01 | Position collection | out-of-scope | missing | — | no test | No implementation in src/keyassort | medium |
| POS-02 | Position column setup | core | partial | ResTable/Clusters P_N1..P_N10 columns preserved; models.Phrase does not read them | no test | Position columns survive round-trip but are not displayed or configured | low |
| POS-03 | Duplicate position column | nice | missing | — | no test | No implementation in src/keyassort | medium |
| POS-04 | Import position history | core | missing | — | no test | No implementation in src/keyassort | medium |
| POS-05 | Competitor tracking | nice | missing | — | no test | No implementation in src/keyassort | medium |
| POS-06 | Target and relevant URL check | core | partial | ResTable.RelevantPage* columns preserved | no test | Target/relevant URL data is stored, never compared | low |
| POS-07 | Scheduled auto-check | out-of-scope | missing | — | no test | No implementation in src/keyassort | medium |
| POS-08 | Extended history view | nice | missing | — | no test | No implementation in src/keyassort | medium |
| POS-09 | Report export | nice | missing | — | no test | No implementation in src/keyassort | medium |
| POS-10 | Analysis by URL part | nice | missing | — | no test | No implementation in src/keyassort | medium |
| POS-11 | Relevant page column | nice | partial | ResTable.RelevantPage* preserved; no model field | no test | Column survives but is not surfaced | low |
| POS-12 | 100k keyword claim | nice | missing | — | no test | No implementation in src/keyassort | medium |
| POS-13 | Position import schema | core | partial | schema columns for Ключевое слово / Теги / Частотность / Целевой URL / Релевантный URL exist | no test | Schema is compatible; no position-history importer | medium |
| POS-14 | Display constraint | core | not-applicable | positions are not rendered at all | no test | No panes, so the constraint cannot be violated | high |

### NIC — Niche leaders

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| NIC-01 | Top thematic sites | core | missing | — | no test | No implementation in src/keyassort | medium |
| NIC-02 | Top URLs per phrase and group | core | missing | — | no test | No implementation in src/keyassort | medium |
| NIC-03 | Yandex and Google tabs | nice | missing | — | no test | No implementation in src/keyassort | medium |
| NIC-04 | Mark phrases in TOP window | nice | missing | — | no test | No implementation in src/keyassort | medium |
| NIC-05 | Export top thematic | core | missing | — | no test | No implementation in src/keyassort | medium |
| NIC-06 | Export TOP by group | nice | missing | — | no test | No implementation in src/keyassort | medium |
| NIC-07 | Top thematic entry point | nice | missing | — | no test | No implementation in src/keyassort | medium |

### IO — Import / export

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| IO-01 | Import with parameters | core | partial | importer.resolve_column; importer._looks_like_header; kap.import_phrases | tests/test_import_export.py::test_import_csv_column_name | Column index/name and header detection only; no type override, clear-vs-append choice or mapping presets | high |
| IO-02 | Import with SERP data | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-03 | Import phrase list | core | implemented | importer.iter_phrases_csv (txt alias); importer.read_phrases; kap.import_phrases | tests/test_import_export.py::test_import_csv | txt shares the CSV path (delimiter sniffed); a phrase containing the detected delimiter would be split into columns | high |
| IO-04 | Manual and clipboard import | core | partial | web POST /phrases (single text input) | tests/test_web.py::test_add_phrase | One phrase per submit; no multi-line clipboard dialog | medium |
| IO-05 | Import Key Collector 4 | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-06 | Merge KeyAssort projects | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-07 | Import site structure | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-08 | Import positions | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-09 | Import structure with parameters | nice | missing | — | no test | No implementation in src/keyassort | medium |
| IO-10 | Re-import and update parameters | core | partial | kap.add_phrases (skip existing); no parameter update path | tests/test_import_export.py::test_import_duplicates_are_skipped | Existing phrases are skipped, not updated with new parameters | high |
| IO-11 | Large Excel import | core | partial | importer.iter_phrases_xlsx (openpyxl read_only=True, streaming) | no test | Streaming reader exists but no million-row benchmark | medium |
| IO-12 | Encoding autodetection | core | partial | importer.read_csv_bytes(encoding=...); importer.iter_phrases_csv | tests/test_import_export.py::test_read_phrases_helpers | Default utf-8-sig plus explicit encoding; no chardet-style autodetection | high |
| IO-13 | Ignore invalid URLs | nice | missing | — | no test | No implementation in src/keyassort | medium |
| IO-14 | Import hotkeys | nice | missing | — | no test | No implementation in src/keyassort | medium |
| IO-15 | CSV sample encoding | nice | partial | importer.read_csv_bytes(encoding='utf-16') | no test | UTF-16LE needs an explicit encoding argument; BOM handling is not automatic for UTF-16 | medium |
| IO-16 | Excel export with three sheets | core | partial | exporter.write_xlsx (single worksheet) | tests/test_import_export.py::test_export_xlsx | One sheet only; no Структура / ТОП тематики sheets and no URL1..URL10 columns | high |
| IO-17 | Key Collector export | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-18 | SERP export | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-19 | Positions export | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-20 | Export only marked groups | nice | missing | — | no test | No implementation in src/keyassort | medium |
| IO-21 | Export group aggregates | nice | missing | — | no test | No implementation in src/keyassort | medium |
| IO-22 | Export full category path | core | implemented | kap.export_csv/export_xlsx group_path; exporter.EXPORT_COLUMNS | tests/test_import_export.py::test_export_csv_full | Path separator is '/' rather than KeyAssort's backslash | high |
| IO-23 | Export TOP URLs | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-24 | Export SERP data setting | core | missing | — | no test | No implementation in src/keyassort | medium |
| IO-25 | Auto filename | nice | implemented | web export_response filename from project stem; CLI -o | tests/test_web.py::test_export_csv | Web download is pre-named; the CLI still requires an explicit path | medium |
| IO-26 | Office-suite compatibility | nice | partial | exporter.write_xlsx via openpyxl | no test | Standard OOXML output; no compatibility matrix against LibreOffice/Excel | low |
| IO-27 | Export performance | nice | partial | exporter.write_rows (generator input, workbook held in memory) | no test | No large-project export benchmark | low |

### PRJ — Project files / .kap

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PRJ-01 | Project lifecycle | core | partial | kap.KapProject(path); cli.py; web create_app(path) | tests/test_real_project.py::test_real_project_reads | Open and edit in place; no new-project creation, save-as or recent-projects list | high |
| PRJ-02 | Autosave | core | implemented | every write runs in a transaction and commits immediately | tests/test_kap_write.py::test_failed_write_leaves_project_consistent | No periodic autosave timer; immediate commit gives the same durability | medium |
| PRJ-03 | Project logs | nice | missing | — | no test | No implementation in src/keyassort | medium |
| PRJ-04 | Database engine change | core | implemented | sqlite3 over the project file; db.open_connection | tests/test_kap_read.py::test_info_counts | None | high |
| PRJ-05 | Storage optimisation | nice | partial | kap.vacuum; CLI vacuum | tests/test_cli.py::test_split_and_vacuum | VACUUM only; no schema-level storage rewrite | high |
| PRJ-06 | Cleanup on close | core | not-applicable | deleted rows are purged immediately with their dependants | tests/test_kap_write.py::test_delete_phrase_renumbers | No deferred trash to purge on close | medium |
| PRJ-07 | Per-project regional settings | nice | partial | project settings tables preserved untouched | no test | Regional settings survive round-trip but are not used | low |
| PRJ-08 | 64-bit build | core | not-applicable | CPython process, 64-bit on the test host | no test | Bitness is a runtime property, not a project feature | high |
| PRJ-09 | No temporary file | nice | implemented | no .tmp files; backups are explicit .bak-<timestamp> copies | tests/test_kap_write.py::test_delete_phrase_creates_backup | None | medium |
| PRJ-10 | `.kap` SQLite with encrypted names | core | implemented | crypto.encrypt/decrypt (AES-128-CBC/PKCS7, fixed key+IV, Base64) | tests/test_crypto.py::test_known_vector_from_real_project | None; verified byte-for-byte against the real binary | high |
| PRJ-11 | Settings file location | nice | not-applicable | no settings file is written | no test | Host-level concern | high |
| PRJ-12 | Project merge | core | missing | — | no test | No implementation in src/keyassort | medium |

### PRF — Performance claims

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PRF-01 | 500k-query core tested | core | partial | kap.KapProject.info/stats on a real 48 MB project | tests/test_real_project.py::test_real_project_reads | Real project verified; no synthetic 500k benchmark | medium |
| PRF-02 | 100k queries clustered in minutes | core | missing | no clustering engine | no test | The 100k-in-minutes claim cannot be tested yet | high |
| PRF-03 | XMLRiver collection rate | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| PRF-04 | 100k positions | nice | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| PRF-05 | Historical 7x clustering speedup | nice | not-applicable | (no type; historical claim) | no test | Clustering engine absent | high |
| PRF-06 | Hard clustering speedup | nice | not-applicable | (no type; historical claim) | no test | Clustering engine absent | high |
| PRF-07 | Clustering optimisation | nice | not-applicable | (no type; historical claim) | no test | Clustering engine absent | high |
| PRF-08 | Large-project optimisation | nice | not-applicable | (no type; historical claim) | no test | No large-project benchmark | high |
| PRF-09 | Million-row Excel import | core | partial | importer.iter_phrases_xlsx streaming reader | no test | Streaming path exists; not exercised at 1M rows | medium |
| PRF-10 | Export optimisation for large projects | nice | partial | exporter.write_rows | no test | No large-export benchmark | low |
| PRF-11 | Delayed Yandex mode speedup | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| PRF-12 | TOP10 recommendation | core | not-applicable | (constraint, not code) | no test | TOP depth is not used by the reader | high |
| PRF-13 | Third-party no-freeze claim | nice | partial | SQL paging in kap.phrases; search decrypts in Python | tests/test_kap_read.py::test_phrase_pagination | Paged reads are bounded; free-text search is O(n) over decrypted rows | low |
| PRF-14 | Report generation speed | nice | not-applicable | (no type; report feature absent) | no test | No report generator | high |
| PRF-15 | Import and export speed work | nice | partial | importer/exporter row generators | tests/test_import_export.py::test_import_roundtrip | No timing benchmarks | low |

### SET — Settings / runtime

| ID | Feature | Pri | Status | OSS symbols / files | Evidence | Gap | Conf |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SET-01 | Supported OS | core | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-02 | Parallels file access | nice | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-03 | Installation requirements | nice | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-04 | XML limits | core | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-05 | Settings sections | nice | missing | no settings UI; CLI flags only | no test | Five-section settings screen absent | high |
| SET-06 | General settings list | core | partial | GlobalParams.GeneralSettings is read by KeyAssort; OSS ignores most of it | no test | Only BackColor and column data are pass-through; TOP-export, tray, tooltips absent | low |
| SET-07 | Clustering settings list | core | missing | GlobalParams.ClusteringSettings preserved but unused | no test | Clustering settings are stored, not applied | high |
| SET-08 | Google collection settings | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-09 | Yandex collection settings | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-10 | Wordstat settings | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-11 | Proxy management | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-12 | Thread limit | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-13 | Nesting limit for Excel | core | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-14 | Compare limit | core | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-15 | Top thematic threshold | core | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-16 | Documents-per-page options | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-17 | Colour count | nice | partial | BackColor values preserved | no test | Eight colours exist in data; no palette editor | medium |
| SET-18 | Sorting scopes | nice | missing | no sort-scope setting; fixed ordering | no test | Phrases/groups are always ordered by SortOrder | high |
| SET-19 | Notifications | nice | missing | NotificationsDAL/Notifications tables untouched | no test | No in-app notification archive | high |
| SET-20 | Feature voting | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-21 | Licence | out-of-scope | not-applicable | — | no test | Outside the local data-toolkit scope | high |
| SET-22 | No published runtime requirements | core | not-applicable | — | no test | Outside the local data-toolkit scope | high |
