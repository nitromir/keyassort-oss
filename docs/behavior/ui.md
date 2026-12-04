# UI control-surface protocol (SET, PRJ, STR visibility)

Status: **implemented — full control surface wired; a few oracle-only options
are read-only or disabled with an explicit reason**. Owner: UI agent.
Oracle: KeyAssort 3.2.5 window; ours: `src/keyassort/web/**`.

Evidence for this revision: browser scenarios on
`http://127.0.0.1:8765/` against `D:/Temp/ka-ui-test/ui-check2.kap` on
2026-12-03, plus `tests/test_web.py` (67 tests). The reference project itself
gives 1,643 visible phrases / 203 visible clusters and 12,246/462 on the
right; the scratch copy used for the browser run had 976 visible clusters
after several clustering runs, so the group number differs there while the
phrase counters match the oracle.

## Visible-scope rule (falsification closed)

The original left pane is the *unassigned working set*, not the whole
`Phrases` table:

| Scope | SQL | Reference value |
| --- | --- | --- |
| Left pane rows | `Phrases.Visible = 1 AND Phrases.idTab = <left tab>` | 1,643 |
| Left pane clusters | `Clusters.Visible = 1 AND Clusters.idTab = <left tab>` | 203 |
| `НЕ СГРУППИРОВАНО` | `Phrases.Cluster = -1` within the visible set | 1,019 |
| Left collected | distinct `SprUrls.id_phrase` joined to visible phrases | 1,642 |
| Right pane | `ResTable` leaves/groups with `idTab = <right tab>` and `Disabled = 0` | 12,246 / 462 |
| Bottom bar | `Phrases` total / distinct phrases with SERP rows | 13,888 из 13,889 |

Implemented in `src/keyassort/web/app.py`:

- `_workspace_cluster_tree` counts only `Phrases.Visible = 1`; hidden
  clusters are omitted unless `hidden=1` is requested. The `-1` bucket is
  always kept.
- `_workspace_result_tree` builds the right tree from `ResTable` rows of the
  active results tab and applies `ResTable.Disabled`: disabled groups and
  their subtrees are omitted unless `hidden=1`; a disabled parent never
  promotes its children to roots.
- `_workspace_stats` returns the pane counters and the global
  `total`/`total_collected` for the bottom bar; the right-pane counters
  exclude `ResTable.Disabled = 1`.
- `_workspace_phrase_rows` returns only visible left-pane phrases and
  enabled `ResTable` leaves of the active tab; `hidden=1` adds
  `Phrases.Visible = 0` / `ResTable.Disabled = 1` rows marked
  `visible = false`.
- `POST /api/workspace/visibility` flips the pane-specific flag: the left
  pane uses `Phrases.Visible` / `Clusters.Visible`; the right pane uses
  `ResTable.Disabled` (the oracle's `ResTreeDisable`). The sentinel `-1`
  stays visible.
- `POST /api/workspace/cluster` clusters only `Phrases.Visible = 1` phrases
  and writes them with `apply_clusters(..., visible_scope=True)` (additive
  visible-scope run). The request carries `mode`, `strength`, `top_n`,
  `engine` and `migration`; the dialog's «Миграция запросов» checkbox is
  honoured instead of being decorative.

Moving a phrase from the left pane into a right-pane group goes through
`add_phrase`, which sets `Phrases.Visible = 0` (see `KapProject._ensure_phrase`);
the phrase therefore disappears from the left pane, matching the oracle. The
cross-pane drag is wired in `workspace.js`.

### Hidden rows and return

`Вид → Показывать скрытые` sets `hidden=1` for both panes. The tree and
phrase endpoints then include the hidden rows, dimmed (`hidden-row`), with
`visible = false`. Selecting a dimmed row and pressing the eye returns it:
`Phrases.Visible = 1` for a left phrase, `Clusters.Visible = 1` for a
cluster, `ResTable.Disabled = 0` for a right-pane row. The visibility action
reloads both panes without `keepSelection`, so a just-hidden row does not
linger in the DOM. Verified in the browser: left phrase 2749 hid
(1,643 → 1,642, absent from the default list), appeared dimmed with
`Показывать скрытые`, and returned; right row 9,837 hid
(12,245 → 12,244, absent from the API list) and appeared dimmed.

## Tab mapping (evidence)

`docs/dotnet-api.md` §349-356: `TypeTab` is `LeftTab = 0` (clusters),
`RightTab = 1` (results). `Tabs.Id` is the tab id used by
`Phrases.idTab`/`ResTable.idTab`; the reference project has tab 1 (left),
tab 2 (right) and a disabled tab 3. The workspace implements:

- `GET /api/workspace/tabs` — active tabs per pane;
- `POST /api/workspace/tabs` — `+`, names the new tab `ВкладкаN`;
- `POST /api/workspace/tabs/{id}/rename` and `/delete` — `Переименовать` /
  `Удалить` from the tab context menu; delete keeps the row with
  `Disabled = 1` like the oracle;
- every tree/phrase request carries `tab_id`, so a new tab starts empty
  (`Фраз/групп: 0/0`) exactly like the reference.

## Column manager and palette

`ColumnsSettingsByTabs` backs the checklist (`IdTab`, `NameIn`, `Visible`,
`Position`); `ColumnsSettings` supplies the labels. The workspace manager
shows the 14 catalogue columns, the pane `Σ▾` dropdown toggles the same rows,
and `POST /api/workspace/columns` persists the selection. Widths use the
vendor property names (`WidthLeft_Phrase`, `WidthRight_P_N1`, ...): each
header has a drag handle and `POST /api/workspace/column-width` stores the
value in `Properties`, so a reload restores it. The colour palette writes
`BackColor` 1..8 on `Clusters`, `Phrases` or `ResTable`
(`POST /api/workspace/color`), matching `GlobalParams.backColor1..8`.

### Per-column Σ and funnel (right pane)

The original draws a Σ button and a funnel on the four numeric metric
columns (`Min search volume`, `Max search volume`, `Competition index`,
`CPC`), a funnel only on the other metric columns, and neither on the left
pane or `кол-во`. The rule comes from `ColumnsSettings`: Σ iff
`ColumnType = 0` and `ParamType = 'числовое'`; funnel iff `ColumnType = 0`.

Σ opens `frmColumnGroupOperations` with the exact options `Сумма`,
`Среднее`, `Минимум`, `Максимум` and `OK`/`Cancel`; the choice is stored in
`ColumnsSettings.GrOper` and changes the group-row aggregate over the whole
subtree (observed oracle values for a 15-phrase group: blank → 185 → 12.3 →
0 → 100). `POST /api/workspace/column-operation` persists it, and the tree
payload carries the rolled-up `agg` values for every group.

The funnel popup could not be driven in the oracle session (clicking it only
selected the header cell). OSS implements a practical operator+value filter
(`содержит`, `равно`, `больше`, `больше или равно`, `меньше`, `меньше или
равно`) over the displayed cell value. The vendor does not persist this
session filter; ours stores it per project in browser `localStorage`
together with the text/word-count filter, so a page reload keeps the view.


## Control checklist

### Main window

- [x] Title bar with project path and window buttons.
- [x] Ribbon groups `Сбор данных`, `Кластеризация`, `Поиск и анализ` with all
      buttons; `Ключевые фразы`, `Статистика фраз`, `Поисковая выдача` are
      flyouts with the exact reference items. Collection calls XMLRiver and
      returns a readable error when no credentials are configured.
- [x] `Кластеризовать` with the strength spinner and `Настройки кластеризации`
      dialog (strength, Hard/Middle/Soft, TOP N, migration).
- [x] `Сравнить топы` with the 2-10 phrase rule and the exact error text;
      overlaps come from `ClusterEngine.compare_tops`.
- [x] `Найти/Заменить`, `Неявные дубли`, `Стоп-слова` dialogs backed by
      `CleaningTools`; `Топ тематики` opens the `frmTop`-style popup inside
      the workspace.
- [x] Undo/redo buttons present and disabled (no undo stack in the web app;
      the reference shows them disabled in the observed project).
- [x] Toolbar collapse/expand chevron.
- [x] Menu `Файл` mirrors the reference: `Создать новый проект`, `Открыть
      проект` (validates and switches the server onto an existing `.kap`),
      `Сохранить проект как…` (streams a consistent SQLite copy), import
      submenu (position history maps the dated file columns onto an existing
      `CPS_*` column; a new column is an explicit opt-in), export submenu
      (positions `.xlsx`), `Последние проекты`, `Выход`. Nested submenus open
      on hover only; the top-level list is scoped with a direct-child rule so
      they no longer overlap. `ka new` creates a vendor-schema project from
      the CLI. Items whose backend is CLI-only are disabled with a tooltip
      naming the reason. The separate `/overview` page is linked from the
      site navigation, not from this menu.
- [x] Menu `Сервис`: clear URLs, notifications, positions (prune with a
      "Будет удалено строк: N" preview), log, settings. `Проверка позиций`
      in the SERP flyout checks several columns in one run and takes each
      engine from the column settings.
- [x] Menu `Вид`: column manager, extended position columns (disabled: no
      position columns in the project), show hidden, expand/collapse, refresh.
- [x] Menu `Справка`: help, update check (disabled offline), about.
- [x] Menu bar `Файл / Сервис / Вид / Справка` above the ribbon, matching the
      original window order.
- [x] Status bar: Google/Yandex, `Собрано всего: N из M`, live XMLRiver
      balance (`GET /api/workspace/balance`), ready message.

### Pane controls

- [x] Tab strip: active tab, `+`, `<`/`>` scroll, context menu
      rename/delete, backed by `Tabs`.
- [x] Eye icon: left pane toggles `Phrases.Visible` / `Clusters.Visible`;
      right pane toggles `ResTable.Disabled` (oracle `ResTreeDisable`).
      Hidden rows reappear dimmed with `Вид → Показывать скрытые` and the eye
      returns them (see «Hidden rows and return»).
- [x] Filter operator combo (`Содержит`, `Не содержит`, `Состоит из`),
      filter text, `x`, word-count constraint (`слов и`), active-condition
      chip and reset funnel. Filtering is client-side over loaded rows;
      groups are filtered by name and loaded phrases by text.
- [x] Column settings (`Σ▾`) and `Управление столбцами`, persisted in
      `ColumnsSettingsByTabs`; per-column Σ/funnel buttons in the right pane
      with `GrOper` persistence and a per-project column filter kept in
      `localStorage`.
- [x] Colour palette dropdown and row context-menu swatches (`BackColor`).
- [x] Checkbox mark column in both panes (`data-select`); marks are
      independent of the focused row. Context menu: copy text, invert marks,
      clear all marks, create a group per marked phrase. Bulk delete, move,
      visibility, colour and add-to-export act on the marked set.
- [x] Group «кол-во» follows the oracle: a group with nested groups prints
      `children/phrases` (e.g. `214/6 930`); a leaf group prints only the
      phrase count (`23`). `_workspace_*_tree` attaches `child_count` from
      the visible group tree.
- [x] Export dropdown in each pane toolbar: `Excel (*.xlsx)`, `Key Collector`
      (`/export.kc4`, XML), `Поисковая выдача (*.csv)`, `Позиции (*.xlsx)`.
- [x] Add-to-export button (selection list + `Файл → Экспорт выделенного
      (*.csv)`) and trash/`−` delete.
- [x] Pane status: `Фраз/групп`, `Собрано данных`, progress percentage,
      refresh/stop round buttons and zoom.
- [x] Column headers, sorting (stored order), horizontal scroll (the header
      grid follows the body scroll so labels stay over their columns),
      drag-resize; widths persist under the vendor `WidthLeft_*`/`WidthRight_*`
      keys.
- [x] Row context menus: add, rename, delete, copy, move, colour,
      show/hide.
- [x] Drag between panes and rows: group→group, phrase→group within the
      right pane, left-pane phrase→right-pane group (hides it from the left),
      phrase→cluster within the left pane.

### Dialogs and tool windows

- [x] `Настройки программы` with five sections; clustering and
      autocheck values are written to `Properties`, UI options to
      `localStorage`; options with no backend are disabled with a tooltip.
      Autocheck writes the same values to the global `SettingsDB.Params`,
      stores the checked columns in the project `AutoCollect` table, and
      exposes them through `Проверить сейчас` (`autocheck.run_autocheck`).
      There is no background daemon: a browser cannot keep the vendor
      scheduler alive, so the explicit consumer is the ceiling (see
      `autocheck.py`).
- [x] `Настройки кластеризации`.
- [x] `Управление столбцами` (left/right tabs, tab selector, checklist,
      apply).
- [x] `Найти и заменить`: two tabs (`Найти`/`Заменить`) and one shared table
      `Область | Вкладка | Группа | Найденая фраза`. Controls per tab: query,
      replace (replace tab), case, area (`Слева и справа`/`Только слева`/
      `Только справа`), tabs (`Текущая вкладка`/`Все вкладки`), mode
      (`Обычный`/`Регулярное выражение`), words (`Часть фразы`/`Слово
      целиком`/`Фраза целиком`), counter `Найдено фраз: N`. `Заменить (F1)`
      replaces the current row, `Заменить всё` replaces the whole result and
      prints `Было произведено замен N`; closing after a rename offers the
      `frmReParsingDialog` engine choice (`Только Яндекс`/`Только Google`/
      `Обе поисковые системы`). .NET `$1` replacement syntax is accepted.
- [x] `Неявные дубли` (scope, exact word form, exclusion list).
- [x] `Стоп-слова` (list, scope, word-form dependency).
- [x] `Топ тематики` `frmTop` popup: Yandex/Google tabs, columns
      `№ / URL / Упоминаний в ТОП / Запросов в ТОП`; headers sort on click.
      The ribbon button always builds the project-wide list like the oracle
      (`CreateTreeForAll`: `Protocol || '://' || Host`, `Disabled = 0`,
      threshold `COUNT(*) >= 10`, no LIMIT) and reproduces
      `play.google.com 238/105`. A selected cluster or right-pane group is
      offered as an explicit `Область` option (extension: the oracle builds a
      separate URL-tree window for `UrlTreeKind` cluster/group via
      `CreateTreeTop`). Scoped mode keeps every site, because a subtree of
      2-15 phrases cannot reach 10 mentions; API parameters `cluster_id` /
      `group_id` include subtrees. The `Экспорт` button downloads the current
      tab as `.xlsx` (`/api/workspace/topics.xlsx`), like the oracle context
      menu.
- [x] `Сравнить топы`.
- [x] `О программе`.
- [x] Notifications: session cards plus the real archive from the global
      `SettingsDB.Notice` table (`notices.read_notices`), with `Viewed`
      updates and an explicit "no SettingsDB" hint (`Сервис → Уведомления`).
- [x] `Лог` reads the project `Log` table; `Проверка позиций` shows the
      position columns and row count.

## Parity wave fix-parity-tails (2026-12-05)

Сводка закрытых P0/P1-хвостов (change `openspec/changes/fix-parity-tails`):

- **Позиции**: диалог проверки — мультивыбор столбцов + область `left/right/both`,
  движок из `PositionColumnsSettings.ParsingType` (enum `Google=0, Yandex=1,
  YandexXML=2`); одна строка `Positions` на (фраза, столбец, дата); импорт
  пишет только `Positions` в существующий `NameIn` (`CPS_*`), `URLID NULL`,
  свободное имя отменено; новые колонки регистрируются в
  `ColumnsSettings`/`ColumnsSettingsByTabs` (`G()`/`Y()`, `ColumnType=3`);
  prune — GET-счётчик «будет удалено N строк» + `confirm=1`, граница строго `<`.
- **Find&Replace**: modeless-окно (фон пропускает клики), клик строки
  подсвечивает и скроллит строку в панели, «Текущая вкладка» фиксируется на
  старте поиска, `Visible=0` не участвуют; «удалить» — hard DELETE через
  `KapProject.delete_phrases` с перепаковкой `SortOrder` и чисткой ссылок
  (multi-leaf удаляется целиком, пустые группы сохраняются); замена по
  выделению, пустая замена — skip-and-continue с сообщением; regex исполняет
  Python `re` на сервере.
- **Сбор**: режимы `add`/`checked` включены; статус «Обработано N из M» при
  обрыве; пустой активный движок → 400 без записи; кластеры только активного
  движка; TOP/регион per-engine (`OSS.CollectTop/Region_*`); активный движок
  персистится в `Properties.OSS.ActiveEngine`; «Сравнить топы» — по явным
  источникам, не зависит от активного движка.
- **Групповые операции**: «Перенести влево» (зеркалирование в `Clusters`),
  «Сбросить целевой URL» (`TargetURLId` → NULL/-1 по схеме), cut/paste между
  группами и панелями, «Сбросить кластеризации» (фразы не теряются), «Искать
  фразу в Google» (Alt+Click), ручное добавление фразы в правую панель;
  CLI `import --clear` принимает только точное «Да».
- **Импорт выдачи/merge**: SERP-поля `ListUrls/nps/prSpectr/prNewRes`,
  схлопывание хостов, переимпорт заменяет `SprUrls`, merge-дедуп/mapping,
  clamp глубины `MAX_IMPORT_DEPTH=64`; реальная `.kc4`-фикстура
  `tests/data/oracle-export.kc4` (фрагмент экспорта оракула) валидирует
  `write_kc_xml`.
- **Параметры**: data-type override (`ColumnsSettings.ParamType`) и
  clear-append (очистка прежних значений перед добавлением).
- **Референсы тестов**: frozen `bozzone-ref.kap` предпочтительнее живого
  файла, тесты пишут только по копиям (`tests/test_reference_policy.py`);
  инцидент autosave оракула — `D:/Temp/ka-ui-test/specs/INCIDENT-autosave-bozzone.md`.

## Remaining divergences

1. **Filtering is client-side.** The reference filters the whole table; the
   web UI filters the groups that are loaded and the phrase pages already
   fetched (`Показать ещё` loads more). Reason: phrase texts are encrypted and
   the public `KapProject.phrases` has no `idTab` filter; the workspace SQL
   helper scans one group per request. The filter state itself is kept in
   browser `localStorage` per project; the vendor does not store it in `.kap`.
2. **Undo/redo are disabled.** The vendor has `UndoDAL`/`UndoRedoMain`, but the
   web layer has no command stack; the toolbar buttons are disabled and say so.
3. **Import is wired end-to-end** (`Файл → Импорт`): params, SERP, TXT,
   manual/buffer, KC4, merge, structure and positions.
4. **Export variants are separate endpoints**: Excel (`/export.xlsx`),
   Key Collector XML (`/export.kc4`), SERP CSV (`/export.csv`) and positions
   (`/api/workspace/positions/export.xlsx`); the pane toolbar mirrors the
   four-item oracle dropdown.
5. **Collection requires XMLRiver credentials** (`XMLRIVER_URL` /
   `XMLRIVER_USER` / `XMLRIVER_KEY` or `OSS.XmlRiverUrl`). Without them the
   flyout dialogs show the exact error instead of doing nothing. The proxy
   pool in `SettingsDB.ProxyList` is displayed for status but the web client
   still collects directly.
6. **Cluster write policy** is the additive visible-scope run
   (`apply_clusters(..., visible_scope=True)`); empty old cluster rows stay
   visible after a re-run, so the list can grow until the clustering agent
   changes the prune policy.
7. **Autocheck has no daemon.** `autocheck.run_autocheck` is the explicit
   consumer of the vendor `AutoCollect*` schedule; a browser cannot keep the
   original timer alive, so the UI exposes `Проверить сейчас` and the API
   accepts `force=1` for an out-of-schedule run.
8. **Regex dialect is Python `re`, not .NET.** Named groups `(?<name>…)`,
   `\p{…}` categories, atomic groups and `$`/`$'` replacement tokens return
   HTTP 400; `$1`, `${name}`, `$&`, `$$`, `$0` are converted. Documented in
   the find-replace change report.
9. **Active engine storage.** The oracle keeps the choice only in the static
   `GlobalParams.dataCollectionSettings.SearchSystem` (lost on exit); the web
   clone persists `OSS.ActiveEngine` in `Properties` so a browser session can
   restore it — deliberately more durable than the original.
10. **Single cluster tree.** `Clusters` has no `SearchSystem` column in the
    oracle schema, so a Yandex clustering run resets `Phrases.Cluster` for
    phrases that only belonged to Google clusters; Google `Clusters` rows
    themselves stay. Matches the vendor's one-tree model.
11. **Find-delete keeps emptied groups** (SortOrder/parentID untouched) —
    the oracle's group-prune behaviour is unproven ([O] in the change).

## Verification (browser run, 2026-12-03, 1536x864)

| Scenario | Result |
| --- | --- |
| Clustering dialog: Hard/Middle/Soft, strength, TOP 10/20, engine | payload `mode/strength/top_n/engine/migration`; hard run wrote 181 clusters / 451 phrases to the DB |
| Clustering «Миграция запросов» | sent as `migration=1/0`; `migration=0` accepted by the endpoint (regression test) |
| SERP flyout Google/Yandex/Проверка позиций | items open the collect dialog with `engine=google/yandex`; TOP/region/domain/device come from settings |
| XMLRiver not configured | 400 with the readable message in the dialog and the status bar |
| Suggestions/questions/Wordstat dialogs | titles, selection-based seed hidden, `ids` payload, start/cancel button, error path |
| Positions report | a project with a position column returns name/url/TOP/region and the row count (was an `AttributeError`) |
| Settings sections and persistence | 5 sections; `OSS.Clustering*` written to `Properties`, UI options to `localStorage`, reopen restores |
| Columns manager | compact checklist (CSS regression test), apply persists `ColumnsSettingsByTabs` |
| Tabs/eye/filter/context menu | create/rename/delete tab, eye hide/restore, contains/not-contains + chip + reset, menu closes after an item |
| Assets/console | no favicon 404; no JS errors during the scenarios |
| Layout 1536x864 / 1920x1080 | no overflow; ribbon and panes fit |

## Acceptance

- Browser scenarios exercised: visible-scope counters, filter
  contains/not-contains + chip + reset, eye toggle (cluster disappeared from
  the tree), tab create/switch/rename/delete, column dropdown toggle,
  column manager (14 checks), palette colour, row context menu, flyout items,
  settings sections, compare of two phrases, export list, log, delete/move
  dialogs, collect error path, collect cancel, positions report.
- `PYTHONPATH=src python -m pytest tests/test_web.py -o addopts="" -q` →
  67 passed.
- `node --check src/keyassort/web/static/workspace.js` and
  `node --check src/keyassort/web/static/workspace-tools.js` → clean.
- `ruff check src/keyassort/web/app.py tests/test_web.py` → clean.
