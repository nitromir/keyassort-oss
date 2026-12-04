# tasks — fix-parity-tails

> Правила для исполнителей (сабагентов): коммиты НЕ делать — коммитит контролёр; править только файлы своего батча, минимальные точечные диффы; `.kap` референсы только копировать, никогда не писать в исходники (`D:/Temp/ka-ui-test/bozzone.kap`, `vikna-apk/**`); живой оракул — только под `mkdir D:/Temp/ka-ui-test/oracle.lock` и только на копиях; тесты сначала targeted, затем полный suite с tee-логом; `rtk grep` не использовать (только `rg`), apply_patch — только нативный.

## 1. Батч 1 — Позиции (spec: positions)

- [ ] 1.1 Верифицировать open questions на копии: граница prune (`<` vs `<=`) — SQL-диффом/живым прогоном; зафиксировать результат
- [ ] 1.2 Check: диалог получает мультивыбор столбцов (`NameIn`) и scope `left|right|both`; движок из `PositionColumnsSettings.ParsingType` (app.py, workspace-tools.js, workspace.html)
- [ ] 1.3 Дедуп `Positions`: `check()` перед INSERT удаляет строки (фраза, URL, та же дата) — одна строка на (фраза, дата) (positions.py)
- [ ] 1.4 Импорт: только `Positions` (`URLID NULL`, `Date` `YYYY-MM-DD`), без записей `RelevantURL`/`TargetURLId`; запрос принимает существующие `NameIn`, неизвестные → 4xx без записи (app.py, formats.py, positions.py)
- [ ] 1.5 Регистрация создаваемых столбцов: `ColumnsSettings` (`ParamName='G()'/'Y()'`, `ColumnType=3`, `Position=max+1`) + `ColumnsSettingsByTabs` (positions.py)
- [ ] 1.6 Prune: GET-счётчик «будет удалено N строк» + явное подтверждение; `.bak` — внутренняя защита (app.py, workspace-tools.js)
- [ ] 1.7 Тесты: targeted (`tests/test_positions.py`, `tests/test_web.py`), `ruff check .`; новые сценарии по каждому требованию spec: positions
- [ ] 1.8 Smoke UI (8779): диалог проверки, импорт, prune-preview; отчёт контролёру

## 2. Батч 2 — Find&Replace (spec: find-replace)

- [x] 2.1 Верифицировать open question №4: hard DELETE vs `Visible=0` при «удалить» в оракуле — SQL-дифф на копии; зафиксировать — вердикт: hard DELETE (phrasesToRemoveId/toMoveClusters), пустые группы сохраняем
- [x] 2.2 `kap.delete_phrases(ids)`: удаление фраз + перепаковка `SortOrder`/`parentID` в `Clusters` и `ResTable`, очистка висящих ссылок; транзакционно (kap.py) — коммит 97d5983
- [ ] 2.3 Контекстное «удалить» в результатах вызывает `delete_phrases` (все вхождения multi-leaf фраз) (workspace.js)
- [ ] 2.4 Modeless-окно: главная панель кликабельна при открытом окне; клик по строке результатов подсвечивает/скроллит строку главной панели (workspace.js, workspace.html)
- [ ] 2.5 Правило «Текущая вкладка»: активная вкладка на момент запуска; `Visible=0` исключены (workspace.js)
- [ ] 2.6 F1/«заменить всё» по выделению результатов; пустая/пробельная замена по trim-правилам; одно сводное сообщение на операцию; regex-обёртки (`\b`, скобки) как в оракуле; репарс сразу после операции (workspace.js)
- [ ] 2.7 Тесты: targeted (`tests/test_kap.py`, `tests/test_web.py`), `node --check` для правленых JS; инварианты `SortOrder` после удаления
- [ ] 2.8 Smoke UI: modeless, удаление, навигация, замена; отчёт

## 3. Батч 3 — Collect (spec: collect)

- [ ] 3.1 Верифицировать open question №2: где оракул хранит активный движок — дифф `Properties`/`ParValueImp` после смены движка на копии; зафиксировать
- [ ] 3.2 Включить режимы `add`/`checked` в UI и обработку на сервере (app.py, workspace-tools.js, workspace.html)
- [ ] 3.3 Предупреждение о незавершённом сборе: статус-счётчик обработанных фраз; тестовая фикстура-мок без сети (app.py, tests)
- [ ] 3.4 Пустой активный движок → явная ошибка, без записи в `SprUrls`/`Clusters` (app.py, kap.py)
- [ ] 3.5 Запись кластеров только активного движка; смена движка не пишет чужие кластеры (kap.py, app.py)
- [ ] 3.6 Per-engine TOP/регион; персистентность выбранного движка (по итогам 3.1); scope вкладок для сбора; «Сравнить топы» не зависит от активного движка (app.py, workspace-tools.js)
- [ ] 3.7 Тесты: targeted (`tests/test_web.py`, `tests/test_collect*` если есть), `ruff`/`node --check`
- [ ] 3.8 Smoke UI: режимы, предупреждение, смена движка; отчёт

## 4. Батч 4 — Group-operations + params (spec: group-operations, params-settings)

- [ ] 4.1 Меню правой панели: «Перенести влево», «Сбросить целевой URL», cut/paste, «Сбросить кластеризации» — с перепаковкой деревьев (workspace.js, app.py, kap.py)
- [ ] 4.2 «Искать фразу в Google»: URL поиска в новой вкладке (workspace.js) — open question №3
- [ ] 4.3 Ручное добавление фразы в правую панель с выбором целевой группы (workspace.js, app.py)
- [x] 4.4 CLI `--clear` с точной семантикой подтверждения «Да»; отказ → данные целы (cli.py) — коммит 7bf249d
- [ ] 4.5 Параметры: data-type override и clear-append (app.py, workspace-tools.js)
- [ ] 4.6 Тесты: targeted (`tests/test_web.py`, `tests/test_cli*`), `node --check`
- [ ] 4.7 Smoke UI: все пункты меню, добавление фразы; отчёт

## 5. Батч 5 — Import-formats (spec: import-formats)

- [ ] 5.1 SERP-импорт: поля `ListUrls`/`nps`/`prSpectr`/`prNewRes` по схеме оракула, схлопывание хостов (formats.py, kap.py)
- [ ] 5.2 Переимпорт выдачи удаляет старые `SprUrls` вместо дублей (formats.py)
- [ ] 5.3 Merge: дедуп фраз, mapping колонок, движок SERP из настроек источника (formats.py)
- [ ] 5.4 Clamp глубины структуры при импорте — схлопывание без потери фраз (formats.py)
- [ ] 5.5 Фильтры файловых диалогов по назначению операции (workspace.html, workspace-tools.js)
- [ ] 5.6 `.kc4`-фикстура в `tests/data/` + тест валидации `write_kc_xml` по структуре фикстуры (tests)
- [ ] 5.7 Тесты: targeted (`tests/test_formats*`, `tests/test_web.py`), `ruff`
- [ ] 5.8 Smoke UI: импорт выдачи, merge; отчёт

## 6. Контроль и финал (spec: test-reference-policy)

- [x] 6.1 Дифф-отчёт по инциденту autosave `vikna-apk/**/bozzone.kap` (только отчёт, файл не трогать) — готово: `D:/Temp/ka-ui-test/specs/INCIDENT-autosave-bozzone.md`
- [ ] 6.2 Тест-политика референсов: тест checksum исходников, fallback-лог в `conftest.py`, запрет записи в исходники (tests/conftest.py, tests)
- [ ] 6.3 Синхронизация `docs/behavior/ui.md` со всеми изменениями
- [ ] 6.4 Полный `pytest` с tee-логом (бюджет ~2x, стоп при краше/зависании), `ruff check .`, `node --check` всех правленых JS
- [ ] 6.5 Commit по каждому батчу + `git push origin main` (делает контролёр после ревью каждого батча)
