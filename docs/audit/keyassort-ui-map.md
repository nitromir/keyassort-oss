# KeyAssort 3.2.5 — UI map and open test

Status: observation only. Nothing in `src/` was changed for this document.

Method: the running application was inspected live through UI Automation
(`System.Windows.Automation`), Win32 window enumeration, and window captures
(`PrintWindow`). All Russian labels below are copied verbatim from the UI.
Screenshots are in `docs/audit/screenshots/` and are referenced by filename.

Environment observed:

| Item | Value |
| --- | --- |
| Process | `KeyAssort.exe`, PID 26812, started 2026-12-02 04:02 |
| Window title | `KeyAssort v 3.2.5  C:\Users\Admin\...\vikna-apk\docs\keyword-research\bozzone.kap` |
| Executable | `C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe` (ClickOnce) |
| Project shown | `bozzone.kap`, 51,019,776 bytes, 462 groups, 12,246 result phrases, 13,889 `Phrases` rows, 565 clusters, 132,301 URLs |
| About box | `KeyAssort 3.2.5`, `Copyright © 2016 - 2025`, `https://keyassort.com/`, `Программа бесплатна` (screenshot 21) |

The window was minimized when the audit started; it was restored to its normal
size (not closed, not resized, not maximized) and left showing its original
project.

## 1. Window map

Main window layout, top to bottom (screenshot 01):

```
title bar        KeyAssort v 3.2.5  <full path to .kap>
menu bar         Файл  Сервис  Вид  Справка
action toolbar   [undo][redo] | Сбор данных | Кластеризация | Поиск и анализ | [collapse]
workspace        left pane (clusters)            | right pane (groups)
                 tab strip: Вкладка + "+" < >     | tab strip: Вкладка + "+" < >
                 pane toolbar                     | pane toolbar
                 SysListView32 list               | SysListView32 list
                 pane status bar                  | pane status bar
status bar       Google | Yandex | Собрано всего: 13888 из 13889 | progress |
                 Баланс XMLRiver: 167.75р. | Готово.
```

### 1.1 Action toolbar

Three captioned button groups plus edge controls, left to right:

| Group caption | Buttons (exact labels) |
| --- | --- |
| `Сбор данных` | `Ключевые фразы`, `Статистика фраз`, `Поисковая выдача` (SERP) |
| `Кластеризация` | `Кластеризовать` (with a numeric spinner, value `2`; this is the SERP grouping strength, the same value the settings tab calls `Сила группировки по SERP по умолчанию`), `Сравнить топы` |
| `Поиск и анализ` | `Найти/Заменить`, `Неявные дубли`, `Стоп-слова`, `Топ тематики` |
| (left edge) | undo / redo arrow buttons, both greyed out (disabled) in the observed project |
| (right edge) | small collapse/expand chevron for the toolbar |

`Ключевые фразы`, `Статистика фраз` and `Поисковая выдача` open dropdown
flyouts (screenshots 07, 08, 09):

- `Ключевые фразы` → `Сбор подсказок`, `Сбор похожих вопросов`, `Сбор фраз WS`
- `Статистика фраз` → `Частотность WS`, `Геозависимость`
- `Поисковая выдача` → `Google`, `Yandex`, `Проверка позиций`

`Найти/Заменить`, `Неявные дубли`, `Стоп-слова`, `Топ тематики` open separate
tool windows (screenshots 17-20), not flyouts.

`Сравнить топы` is disabled until at least two phrases are selected; clicking it
with nothing selected raises a modal `Внимание!` with the text
`Фраз для сравнения должно быть минимум 2 и максимум 10.`

`Кластеризовать` opens the modal `Настройки кластеризации` (screenshot 15)
before it starts work.

### 1.2 Workspace panes

Both panes are the same control with different data sources.

Left pane list columns (screenshot 01):
`Сила`, `Кластер/Фраза`, `кол-во`, `Σ`, `Min search volume`, `Σ M`, `C...`,
`Σ C`, `Σ CPC`, `Σ M`, `Language`, `Vertical`.
The first row is the virtual bucket `НЕ СГРУППИРОВАНО` (1,019 phrases in the
observed project). Rows are expandable: a cluster expands to its phrases, which
then show the aggregate/position columns.

Right pane list columns:
`Группа/Фраза`, `кол-во`, `Σ`, `Min se...`, `Σ M`, `Σ C`, `Σ C`, `Σ C`,
`Σ M`, `L...`, `V...`.
Its root rows are language categories (`АНГЛИЙСКИЙ`, `ЯПОНСКИЙ`, `РУССКИЙ`,
`НЕМЕЦКИЙ`, `ИСПАНСКИЙ`, `КОРЕЙСКИЙ`, `УКРАИНСКИЙ`) and then ordinary project
groups (`облик деревини`, `програма для запису клі...`, `crm битрикс 24`).
The `кол-во` column shows `own/total` counts, e.g. `214/6930`.

Pane toolbar (identical in both panes, screenshot 01):

| Control | Observed behaviour |
| --- | --- |
| `+` | add group / add row in this pane's current tab |
| `-` | delete selected |
| eye icon | show/hide |
| `1` chip + `Содержит` combo | filter operator; the combo offers `Не содержит`, `Содержит`, `Состоит из` |
| `Фильтр` edit + `x` | free-text filter and clear button |
| `слов и` numeric spinner | word-count constraint on the filter (label is clipped in the UI) |
| table/Σ icon + `▾` | column settings (aggregate columns) for this pane |
| palette icon + `▾` | fill colour for selected rows |
| funnel-with-slash icon | reset filter |
| page-with-plus icon | add selection to export |
| trash icon | delete selected |

Pane status bar (left pane): `Фраз/групп:1643/203`, `Собрано данных: 1642 из 1643`,
`100%` and two round buttons (refresh/stop). Right pane:
`Фраз/групп:12246/462`, `Собрано данных: 12246 из 12246`, `100%`.

### 1.3 Status bar

`Google` and `Yandex` toggle buttons (active search engine for collection),
`Собрано всего:` + `13888 из 13889` + progress bar, `Баланс XMLRiver:` +
`167.75р.`, a status message area (`Готово.`) and a round status icon.

## 2. Tab map

Tabs are per-pane document views, not application sections.

- Tab strip: `Вкладка` (active tab title), `+` (new tab), `<` / `>` scroll
  buttons. Right-clicking a tab opens a context menu with `Переименовать` and
  `Удалить`.
- `+` creates a new empty tab (`Вкладка2`) bound to the same project with an
  empty list and `Фраз/групп:0/0`; it does not create a new project.
- The observed project stores three tab rows: `Вкладка` (type 0), `Вкладка`
  (type 1), `Вкладка2` (type 0). One pane shows the clusters view
  (`Кластер/Фраза` + `Сила`) and the other the groups view (`Группа/Фраза`);
  our tooling addresses the two trees as `clusters` and `results`
  (`src/keyassort/db.py`), but the mapping between the `Tabs.Type` value and
  those two names was not confirmed from the UI.
- There is no application-level tab for settings, logs or reports: those are
  dialogs and tool windows.

## 3. Menu map

### 3.1 `Файл` (screenshot 02, import submenu 03)

| Item | Submenu | Shortcut |
| --- | --- | --- |
| `Создать новый проект` | — | — |
| `Открыть проект` | — | — |
| `Сохранить проект как...` | — | — |
| `Импорт` | see below | — |
| `Экспорт ( из правой части )` | see below | — |
| `Последние проекты` | 5 recent paths, e.g. `...\bozzone.kap`, `...\bozzone — копия.kap`, `...\bozz.one`, `Проект4`, `Проект5` | — |
| `Выход` | — | — |

`Импорт` submenu (screenshot 03):

| Item | Shortcut |
| --- | --- |
| `Файл с параметрами (*.xlsx,*.csv)` | `Ctrl+1` |
| `С данными о поисковой выдаче (*.xlsx,*.csv)` | `Ctrl+2` |
| `Список фраз (*.txt)` | `Ctrl+3` |
| `Ручное добавление фраз` | `Ctrl+4` |
| `Импорт проекта Key Collector 4 (*.kc4)` | `Ctrl+5` |
| `Объединение проектов KeyAssort 3.0 (*.kap)` | `Ctrl+6` |
| `Cтруктура сайта` (sic, Latin `C`) | `Ctrl+7` |
| `Импорт позиций` | — |

`Экспорт ( из правой части )` submenu:

| Item |
| --- |
| `Excel (*.xlsx)` |
| `Key Collector` |
| `Поисковая выдача(*.csv)` |
| `Позиций (*.xlsx)` |

Note: there is **no plain `Сохранить`** command. The only explicit write command
is `Сохранить проект как...`; ordinary saves are automatic (section 7).

### 3.2 `Сервис` (screenshot 04)

| Item | Purpose |
| --- | --- |
| `Очистить загруженные URL` | drop cached SERP URLs from the project |
| `Уведомления` | in-app notification feed (the stacked cards on the right edge) |
| `Удалить старые данные о позициях` | purge old position history |
| `Лог` | application log |
| `Настройки программы` | settings dialog (section 4.1) |

### 3.3 `Вид` (screenshot 05)

| Item | State |
| --- | --- |
| `Управление столбцами` | enabled, opens the column manager (screenshot 16) |
| `Расширенный режим столбцов позиций` | disabled in the observed project (no position columns configured) |

### 3.4 `Справка` (screenshot 06)

`Просмотр справки`, `Проверить обновления`, `О программе`.

## 4. Dialog and tool-window map

### 4.1 `Настройки программы` (screenshots 10-14)

Modal, left navigation with five sections and `Сохранить` / `Отмена`:

- `Общие настройки` (10): `Показывать всплывающие подсказки`,
  `Сохранять лог в файл`, `При фильтрации учитывать названия групп и категорий`,
  `Добавить в файл экспорта данные о выдаче (Top 10)`,
  `Автопереименование заголовков групп по верхней фразе при сортировке`,
  `Сворачивать программу в трей`, `Запрашивать параметры кластеризации`,
  `Релевантная страница`, `Настройка цвета заливки` (colour swatches),
  `Настройка сортировки: слева [группы и фразы] справа [группы и фразы]`,
  `ТОП для экспорта поисковой выдачи: 100`.
- `Сбор данных` (11): sub-tabs `Google`, `Yandex`, `Wordstat`; provider radio
  `XMLRiver.com`; `URL для запросов` (contains the XMLRiver API key);
  `Использовать прокси: Без прокси`; `Собирать: TOP 20`; `Домен
  www.google.com`; `ID региона`; `Регион`; `Устройство: desktop`.
- `Кластеризация` (12): `Сила группировки по SERP по умолчанию: 2`;
  `Вид кластеризации: Hard / Middle / Soft`; `Кластеризация по сайту`;
  `Миграция запросов`; `Расширение семантики`; `Использовать маркерные фразы`;
  `Кластеризовать по: TOP 20`; `Не учитывать:` `Сервисы Яндекса`,
  `Спектральная примесь`, `Свежие результаты`, `Главные страницы`, `НПС`,
  `Свой список URL`.
- `Автопроверка позиций` (13): enable checkbox, `Частота проверок`
  (`Пн`-`Вс`), `Время проверки` (`00:00`).
- `Proxy` (14): `Использовать прокси`, table `Тип / Сервер / Порт / Логин /
  Пароль / Причина отключения`, buttons `Добавить из буфера`, `Удалить`,
  `Отключить`, `Включить`.

### 4.2 `Настройки кластеризации` (screenshot 15)

`Сила группировки по SERP по умолчанию: 2`, `Вид кластеризации: Hard /
Middle / Soft`, `Кластеризовать по: TOP 20`, `Миграция запросов`
(checkbox), `Сохранить` / `Отмена`.

### 4.3 `Управление столбцами` (screenshot 16)

`Скрыть/показать столбец` action combo, `Левыe вкладки` / `Правые вкладки`
radio, per-tab page (`Вкладка`), column checklist (`кол-во`, `Я - Geo`,
`G - Geo`, `Гл-х Страниц Яндекс`, `Релевантная страница`, `Комментарий`,
`Min search volume`, `Max search volume`, `Competition`,
`Competition index`, `CPC`, `Market`, `Language`, `Vertical`), `Применить`.

### 4.4 Tool windows opened from `Поиск и анализ`

- `Найти и заменить` (17): tabs `Найти` / `Заменить`; `Найти` text field;
  `Учитывать регистр`; `Область поиска` (`Слева и справа`, `Текущая вкладка`);
  `Режим поиска` (`Обычный`, `Часть фразы`); `Найти всё (Ent)`; result grid
  `Область / Вкладка / Группа / Найденная фраза`.
- `Неявные дубли` (18): `Область поиска`, `Словоформа` (`Точная`),
  `Слова исключения` + `Добавить списком`, `Найти`.
- `Стоп-слова` (19): `Глобальные` / `Локальные`, list tabs with `+`,
  `Область поиска`, `Зависимость от словоформы` (`Да (частичное вхождение)`,
  `Да (полное вхождение)`, `Нет`), `Добавить новое стоп-слово и нажмите Enter`,
  `Добавить списком`, `Фильтр. Введите текст.`, stop-word checklist
  (`zoho`, `hubspot`, `salesforce`, `bitrix`, `bitrix24`, `битрикс`, ...),
  `Искать все стоп-слова в этой группе` / `Искать только отмеченные`, `Найти`.
- `Топ тематики` (20): `Yandex` / `Google` tabs, table
  `№ / URL / Упоминания в ТОП / Запросов в ТОП`.

### 4.5 Other windows

- `О программе` (21): logo, `3.2.5`, `Copyright © 2016 - 2025`,
  `Домашняя страница: https://keyassort.com/`, `Программа бесплатна`, `OK`.
- `Уведомления`: a stack of dismissible cards on the right edge of the window
  (XMLProxy price change, Wordstat via XMLRiver, "Добавили возможность
  группировать фразы", "Внимание! Новый функционал. Проверка позиций.",
  "Добавили сбор поисковых подсказок…", "Создали телеграм-чат…",
  "KeyAssort теперь БЕСПЛАТНЫЙ!").
- `Открыть проект` file dialog: standard Windows dialog, filter
  `Файлы проектов KeyAssort (*.kap)`.

## 5. Workflow map

### 5.1 Import

Six import paths plus manual entry, all under `Файл → Импорт` (section 3.1).
`Файл с параметрами` and `С данными о поисковой выдаче` accept xlsx/csv;
`Список фраз` accepts a plain txt list; `Объединение проектов KeyAssort 3.0`
merges another `.kap`; `Cтруктура сайта` imports a site structure;
`Импорт позиций` imports a position table. `Ручное добавление фраз` opens a
manual entry dialog.

### 5.2 Cleaning

`Стоп-слова` (global or local lists, word-form sensitivity, per-group search),
`Неявные дубли` (exact word form + exclusion list), `Найти/Заменить`
(project-wide find, replace tab), `Топ тематики` (top domains by mentions).
Filtering is also available inline in both panes (`Содержит` / `Не содержит` /
`Состоит из` + text + word-count constraint).

### 5.3 Clustering

`Кластеризовать` reads the spinner value (strength, default 2), asks for
confirmation parameters (`Настройки кластеризации`: strength, Hard/Middle/Soft,
TOP N, query migration), then clusters the left-pane set. `Сравнить топы`
compares SERPs of 2-10 selected phrases. Cluster strength is shown per row in
the `Сила` column; `НЕ СГРУППИРОВАНО` is the residual bucket.

### 5.4 Project structure

The right pane is the group tree of the project: language categories at the
root, then project groups with `own/total` counts. Group operations are the
pane toolbar (`+`, `-`), drag between panes is not confirmed here, and the tab
context menu renames/deletes views. Groups can be nested (the observed project
is depth 1).

### 5.5 Position tracking

Position columns are configured through `Вид → Управление столбцами`
(`Я - Geo`, `G - Geo`, `Гл-х Страниц Яндекс`, `Релевантная страница`,
`Комментарий`), filled via `Поисковая выдача → Проверка позиций` or
`Файл → Импорт → Импорт позиций`, exported via
`Файл → Экспорт → Позиций (*.xlsx)`, pruned via
`Сервис → Удалить старые данные о позициях`, and scheduled in
`Настройки программы → Автопроверка позиций` (weekday + time, backed by the
`AutoCollect*` properties in the project file). `Вид → Расширенный режим
столбцов позиций` is available only once position columns exist.

### 5.6 Export

`Файл → Экспорт ( из правой части )` offers `Excel (*.xlsx)`,
`Key Collector`, `Поисковая выдача(*.csv)`, `Позиций (*.xlsx)`. Export always
takes the right pane (the groups tree) as its source; the menu label says so
explicitly.

### 5.7 Settings

`Сервис → Настройки программы`, five sections (section 4.1). Several options
change what gets written into the project or the export files
(`Добавить в файл экспорта данные о выдаче (Top 10)`, `ТОП для экспорта
поисковой выдачи`, `При фильтрации учитывать названия групп и категорий`,
`Автопереименование заголовков групп по верхней фразе при сортировке`).

## 6. Open test: a file written by keyassort-oss in KeyAssort 3.2.5

### 6.1 Procedure

1. Copied the user's project to a scratch path:
   `C:\Users\Admin\...\vikna-apk\docs\keyword-research\bozzone.kap`
   (51,019,776 bytes) → `D:\Temp\ka-ui-test\compat.kap`.
2. Edited only the copy with our CLI:
   `PYTHONPATH=src python -m keyassort.cli add-group D:\Temp\ka-ui-test\compat.kap --name "OSS COMPAT TEST"`
   → `created group 14347: OSS COMPAT TEST` (root level, `sort=8`).
   `ka tree` confirmed the new root group after `УКРАИНСКИЙ`.
3. Started a second instance:
   `Start-Process <KeyAssort.exe> -ArgumentList "D:\Temp\ka-ui-test\compat.kap"`.
   The process started and stayed alive, but it opened an **empty** project
   (title `KeyAssort v 3.0   `) instead of the file from the command line, so
   the file was opened with `Файл → Открыть проект` and the path typed into the
   dialog. Launching through the `KeyAssort.appref-ms` shortcut while another
   instance was running produced no new window at all, so the direct-exe launch
   plus the in-app open was used.
4. Verified the loaded project, then closed that instance with
   `WindowPattern.Close` (no save prompt appeared).

Instances started directly from `KeyAssort.exe` show `KeyAssort v 3.0` in the
title bar, while the shortcut-launched instance shows `KeyAssort v 3.2.5` and
reports `3.2.5` in `О программе`. This is a launcher/version-string artifact, not
a different build: both use the same executable path and the same file format.

### 6.2 Result: the file opens, the tree is visible, our group is present

- Title bar after opening: `KeyAssort v 3.0   D:\Temp\ka-ui-test\compat.kap`
  (screenshot 23).
- Right pane after loading: `АНГЛИЙСКИЙ 214/6930`, `ЯПОНСКИЙ 63/2014`,
  `РУССКИЙ 76/1641`, `НЕМЕЦКИЙ 56/979`, `ИСПАНСКИЙ 30/451`,
  `КОРЕЙСКИЙ 13/160`, `УКРАИНСКИЙ 3/71`, and **`OSS COMPAT TEST`** as the
  eighth root row with an empty count (screenshot 24, full window 22).
- Project status bar in that instance: `Фраз/групп:12246/463` (462 original
  groups + our group), `Собрано всего: 13888 из 13889`.
- No error dialog, no repair prompt, no "unknown format" message.

### 6.3 What the application did to the file

The application rewrote the copy while it was open
(`compat.kap` mtime 05:50:23 → 06:04:11, size unchanged at 51,019,776 bytes).
Re-validating the rewritten file with our tooling:

```
integrity_check: ok
foreign_key_check: 0 violation(s)
dangling parents: 0
invalid PhraseID: 0
counts: groups=463, phrases=12246, clusters=564, phrases_table=13889,
        par_value_imp=13889, urls=132301, orphan_phrases=1643
```

- Our group survived the rewrite unchanged: `OSS COMPAT TEST`, `id=14347`,
  `sort=8`, still a root-level group.
- One cluster row disappeared: `Clusters.Id=4452`, `ParentID=0`,
  `PhraseID=0`, `Disabled=1` (an empty, disabled cluster). Cluster count went
  565 → 564; phrase, URL and group counts are identical to the source apart from
  our added group.
- All other differences are the application's own bookkeeping (it re-saves the
  whole database on load).

The user's original `bozzone.kap` was **not** touched by the open test
(mtime `2026-12-02 05:14:35`, 51,019,776 bytes, unchanged before and after).

## 7. UI behaviour that changes the `.kap` file

Observed directly in this session:

1. **The project is saved automatically.** There is no `Сохранить` menu item,
   only `Сохранить проект как...`. Adding and then deleting a view tab changed
   the mtime of the user's project (05:10:04 → 05:14:35) with no explicit save.
2. **Opening a project rewrites it.** Loading `compat.kap` changed its mtime
   within seconds and dropped one disabled empty cluster row. A file opened
   read-only in another tool is re-saved by KeyAssort on load.
3. **View state is part of the project.** Tab rows live in the `Tabs` table
   (a deleted tab remains as a row with flags `1,1`), and column widths live in
   `Properties` (`WidthLeft_Phrase`, `WidthLeft_StrongClustering`,
   `WidthRight_Phrase`, `WidthRight_P_S1..S4`, `WidthRight_P_N1..N2`, ...).
   Resizing columns or adding tabs therefore dirties the project and is
   persisted on the next automatic save.
4. **The project file is written while the application has it open.** Our
   `info`/`validate` commands open read-only by design, so `readonly: True` in
   their output is not evidence of a lock; the evidence is the mtime change on
   the copy (05:50:23 → 06:04:11) while KeyAssort displayed it.
5. **No dirty indicator.** The title bar shows only
   `KeyAssort v 3.2.5  <path>`; there is no asterisk, no "modified" flag and no
   timestamp anywhere in the UI. A user cannot tell from the UI whether the
   file on disk is current.
6. **No visible sort-order or timestamp rewrite** was observed beyond the
   cluster prune above; group `SortOrder` values and phrase ids were preserved
   (our group kept `sort=8` and `id=14347`).

## 8. Features the OSS web UI does not have

Compared with what is visible in the running application and with the routes in
`src/keyassort/web/app.py` (tree, group create/rename/move/delete, phrase
add/delete/move, search, CSV/XLSX export; import is CLI-only). Missing from the
web UI:

1. **SERP clustering engine** — `Кластеризовать` with strength, Hard/Middle/Soft,
   TOP N, query migration, semantic expansion, marker phrases, site clustering,
   exclusion lists (Yandex services, spectral noise, fresh results, main pages,
   НПС, custom URL list), and the `Сила` column per cluster.
2. **Cluster vs. group dual-pane workspace** — left clusters with
   `НЕ СГРУППИРОВАНО`, right group tree, both editable, with per-pane tabs.
3. **Data collection through XMLRiver** — `Ключевые фразы` (suggestions, similar
   questions, Wordstat), `Статистика фраз` (Wordstat frequency, geo-dependence),
   `Поисковая выдача` (Google/Yandex SERP, position check).
4. **Position tracking** — position columns, `Проверка позиций`, position import
   (`Импорт позиций`), position export, `Удалить старые данные о позициях`,
   scheduled `Автопроверка позиций` (weekday/time), `Расширенный режим столбцов
   позиций`.
5. **Cleaning tools** — `Стоп-слова` (global/local, word forms, per-group
   search), `Неявные дубли` (word form + exclusion list), `Топ тематики`
   (top domains by TOP mentions).
6. **`Найти/Заменить`** — project-wide search with scope, case sensitivity,
   phrase-part mode, and a replace tab.
7. **Column management** — `Управление столбцами` per side and per tab, with
   aggregate columns (`Σ`, `Σ CPC`, `Min/Max search volume`, `Competition`,
   `Competition index`, `CPC`, `Market`, `Language`, `Vertical`) and position
   columns.
8. **Import formats** — XLSX/CSV with parameters, XLSX/CSV with SERP data, TXT
   phrase lists, manual entry, Key Collector 4 (`.kc4`), project merge
   (`.kap`), site structure, positions.
9. **Export formats** — Excel, Key Collector, SERP CSV, positions XLSX (the web
   UI has generic CSV/XLSX only).
10. **Settings surface** — collection provider/region/device/TOP, proxy pool with
    rotation, clustering defaults, autocheck schedule, UI options (tooltips,
    tray, fill colours, sort order left/right, export TOP size).
11. **In-app notifications, log viewer, update check, About** — `Сервис →
    Уведомления / Лог`, `Справка → Проверить обновления / О программе`.
12. **Status/progress telemetry** — `Собрано всего: N из M`, per-pane
    `Собрано данных`, `Баланс XMLRiver`, search-engine toggle in the status bar.
13. **View tabs with rename/delete** and multi-view editing of the same project.
14. **Autosave with no explicit save command** (our web UI writes on each
    request and has no notion of a dirty project).

## 9. Caveats

- `Сравнить топы`, `Проверка позиций`, `Частотность WS`, `Геозависимость` and
  the import dialogs were opened only far enough to record their entry points;
  no collection job was started, so no network or data change occurred.
- The `Кластеризация` dialog was opened and cancelled, so the user's clusters
  were not recomputed.
- The only change made to the user's project during this session was the
  add-tab/delete-tab experiment described in section 7 (autosaved at 05:14:35).
- Screenshot 21 (`О программе`) and 20 (`Топ тематики`) were taken from the
  user's instance; screenshots 22-24 were taken from the test instance that had
  `compat.kap` open.
