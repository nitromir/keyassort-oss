# tasks — tops-import-p2

> Правила исполнителям: коммиты НЕ делать; править только файлы своего батча; `.kap` только копии; `rtk grep` не использовать (только `rg`); apply_patch — нативный; тесты выводом в файл (`> log 2>&1`, не pipe); комментарии — пещерный русский; минимальные диффы; исследование ≤1/3 времени (декомпиляция только точечными rg). Скиллы ponytail + rtk-workflow — обязательное чтение в ТЗ.

## 1. Батч T — значок строки → попап топов (spec: row-tops)

- [x] 1.1 Значок фразы/подгруппы/группы кликабельный в обеих панелях — коммит b9d1692
- [x] 1.2 Маршрут агрегации `/api/workspace/row-tops` (фраза — SprUrls-топ, группа — Кол-во фраз/Сред. позиция) — b9d1692
- [x] 1.3 Попап: вкладки Yandex/Google, колонки, чекбоксы, «Копировать в буфер» — b9d1692
- [x] 1.4 «Топ тематики» → тот же попап — b9d1692
- [x] 1.5 Тесты test_row_tops.py (6), node --check, ruff — b9d1692

## 2. Батч I — добавление фраз + паритет импорта (spec: import-add-parity)

- [x] 2.1 «Ручное добавление фраз» → левая панель, без выбора группы — b9d1692 (+мост Cluster 0/-1)
- [x] 2.2 Сверка с keyassort.com/instructions.html: все 7 вариантов, расхождения исправлены (serp-accept, file-picker структуры) — b9d1692
- [x] 2.3 Тесты test_import_add.py (8), node --check, ruff — b9d1692

## 3. Батч P2a — пул прокси + prune кластеризации (spec: p2-parity)

- [x] 3.1 Ротация `SettingsDB.ProxyList` (round-robin, prUseProxy) — коммит 833db69
- [x] 3.2 Prune кластеризации `apply_clusters(prune=True)`; дефолт аддитивный как в оракуле — 833db69
- [x] 3.3 Daemon автопроверки (перенесён в P2b) — eb3b6b8
- [x] 3.4 Тесты (20), ruff — 833db69

## 4. Батч P2b — undo/redo + серверная фильтрация + daemon (spec: p2-parity)

- [x] 4.1 Undo/redo: стек снимков (move/delete/replace/cluster, глубина 20), эндпоинты + кнопки — eb3b6b8
- [x] 4.2 Фильтр панелей на сервере по всем данным (contains/not-contains/слов и) — eb3b6b8
- [x] 4.3 Daemon: lifespan-задача, тик 60с, расписание AutoCheckSettings, лог — eb3b6b8
- [x] 4.4 Тесты (23 новых, 143 в зоне зелёные), ruff, node --check — eb3b6b8

## 5. Батч P2c — KC XML + шапка/типы/cut (spec: p2-parity)

- [x] 5.1 Полная схема KC XML: недостающих узлов нет (7 атрибутов по реальному экспорту), `DataType` по override — коммит efa2fd5
- [x] 5.2 XLSX: числовой/строковый тип ячейки по `ParamType` — efa2fd5
- [x] 5.3 Шапка: общий скроллер с телом, sticky, единый `columnLayout`/`applyWidths`, без `1fr` — коммит P2c-b
- [x] 5.4 Eager cut: скрытие при «Вырезать» + transfer при вставке, undo вставки — P2c-b
- [x] 5.5 Тесты (test_header_cut/test_kc4_schema), ruff, node --check — efa2fd5 + P2c-b

## 6. Контроль и финал

- [x] 6.1 Полный suite: 684 теста, 0 фейлов (`D:/Temp/ka-ui-test/pytest-full-tops.log`), ruff чист, node --check
- [x] 6.2 Smoke 8777: попап значка («Таблица со всеми URL по этому кластеру», Yandex/Google), добавление влево без выбора группы, шапка в общем скроллере, undo/redo, 0 console-ошибок
- [x] 6.3 Коммиты: 833db69, b9d1692, efa2fd5, eb3b6b8, df02962 + финал — push main
