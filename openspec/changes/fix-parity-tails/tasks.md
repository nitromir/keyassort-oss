# tasks — fix-parity-tails

> Правила для исполнителей (сабагентов): коммиты НЕ делать — коммитит контролёр; править только файлы своего батча, минимальные точечные диффы; `.kap` референсы только копировать, никогда не писать в исходники (`D:/Temp/ka-ui-test/bozzone.kap`, `vikna-apk/**`); живой оракул — только под `mkdir D:/Temp/ka-ui-test/oracle.lock` и только на копиях; тесты сначала targeted, затем полный suite с tee-логом; `rtk grep` не использовать (только `rg`), apply_patch — только нативный.

## 1. Батч 1 — Позиции (spec: positions)

- [x] 1.1 Верифицировать open questions на копии: граница prune — строгий `<` (тело удаления обфусцировано), зафиксировано
- [x] 1.2 Check: мультивыбор столбцов + scope `left|right|both`, движок из `ParsingType` (enum Google=0/Yandex=1/YandexXML=2) — коммит 21a5e48
- [x] 1.3 Дедуп `Positions`: одна строка на (фраза, столбец, дата) — 21a5e48
- [x] 1.4 Импорт: только `Positions`, существующий `NameIn`, неизвестный → 4xx — 21a5e48
- [x] 1.5 Регистрация столбцов `ColumnsSettings`/`ColumnsSettingsByTabs` — 21a5e48
- [x] 1.6 Prune: GET-счётчик + `confirm=1`, двухшаговое подтверждение в UI — 21a5e48
- [x] 1.7 Тесты + ruff — 21a5e48 (плюс фикс смешанных движков check и тестов старого контракта)
- [ ] 1.8 Smoke UI (8779): диалог проверки, импорт, prune-preview; отчёт контролёру

## 2. Батч 2 — Find&Replace (spec: find-replace)

- [x] 2.1 Верифицировать open question №4: hard DELETE vs `Visible=0` при «удалить» в оракуле — SQL-дифф на копии; зафиксировать — вердикт: hard DELETE (phrasesToRemoveId/toMoveClusters), пустые группы сохраняем
- [x] 2.2 `kap.delete_phrases(ids)`: удаление фраз + перепаковка `SortOrder`/`parentID` в `Clusters` и `ResTable`, очистка висящих ссылок; транзакционно (kap.py) — коммит 97d5983
- [x] 2.3 Контекстное «удалить» → `delete_phrases` (multi-leaf) — коммит a12af6d
- [x] 2.4 Modeless + навигация/подсветка строки в панели — a12af6d
- [x] 2.5 «Текущая вкладка»: снимок вкладок на старте поиска, `Visible=0` исключены — a12af6d
- [x] 2.6 F1/«заменить всё» по выделению; пустая замена — skip-and-continue с сообщением; одно сводное сообщение; regex-обёртки серверные (расхождения .NET-only задокументированы); репарс сразу — a12af6d
- [x] 2.7 Тесты (9 новых, 125 в зоне зелёные), `node --check`, ruff — a12af6d
- [ ] 2.8 Smoke UI: modeless, удаление, навигация, замена; отчёт

## 3. Батч 3 — Collect (spec: collect)

- [x] 3.1 Вердикт: оракул не персистит движок (static GlobalParams.dataCollectionSettings.SearchSystem, decompiled:11327/12089) — клон хранит в Properties `OSS.ActiveEngine`
- [x] 3.2 Режимы `add`/`checked` включены (serp.append + UI) — будет коммит
- [x] 3.3 Статус-счётчик «Обработано N из M», реестр status_id, GET /collect/status
- [x] 3.4 Пустой движок → 400 до записи (collect и cluster)
- [x] 3.5 Кластеры engine-scoped, чужие строки не трогаются (тест)
- [x] 3.6 Per-engine TOP/регион `OSS.CollectTop/Region_*`, движок переживает перезапуск, scope left/right/both, compare по явным sources
- [x] 3.7 Тесты (9 новых + зона зелёная), ruff, node --check; хвост serp.py (схлопывание хостов) закрыт
- [ ] 3.8 Smoke UI: режимы, предупреждение, смена движка; отчёт

## 4. Батч 4 — Group-operations + params (spec: group-operations, params-settings)

- [x] 4.1 «Перенести влево»/«Сбросить целевой URL»/cut-paste/«Сбросить кластеризации» — коммит 6d5c955 (transfer_nodes/reset_*)
- [x] 4.2 «Искать фразу в Google» + Alt+Click — 6d5c955
- [x] 4.3 Ручное добавление фразы в правую панель (выбор целевой группы) — 6d5c955
- [x] 4.4 CLI `--clear` с точной семантикой «Да» — коммит 7bf249d
- [x] 4.5 Параметры: data-type override (`ParamType`), clear-append (`IsRemoveOld`) — 6d5c955
- [x] 4.6 Тесты (test_group_ops/test_params_settings, 134 зелёные) + node --check + ruff — 6d5c955
- [x] 4.7 Smoke UI 8777: 0 console-ошибок, modeless-find, scope left/right/both, режимы сбора, export-меню — контролёр 2026-12-05

## 5. Батч 5 — Import-formats (spec: import-formats)

- [x] 5.1 SERP-импорт: поля `ListUrls`/`nps`/`prSpectr`/`prNewRes`, схлопывание хостов (formats.py) — будет коммит
- [x] 5.2 Переимпорт выдачи: старые `SprUrls` заменяются — formats.py
- [x] 5.3 Merge: дедуп фраз/хостов, mapping, движок источника — formats.py
- [x] 5.4 Clamp глубины: `MAX_IMPORT_DEPTH=64`, фразы не теряются — formats.py
- [x] 5.5 Фильтры файловых диалогов (.kap / .xlsx,.csv / .csv,.txt) — 6d5c955
- [x] 5.6 `.kc4`-фикстура `tests/data/oracle-export.kc4` (реальный фрагмент экспорта оракула) + тест write_kc_xml
- [x] 5.7 Тесты (181 зелёные) + ruff — хвост: serp.py import_serp_urls вне зоны → batch3
- [ ] 5.8 Smoke UI: импорт выдачи, merge; отчёт

## 6. Контроль и финал (spec: test-reference-policy)

- [x] 6.1 Дифф-отчёт по инциденту autosave `vikna-apk/**/bozzone.kap` (только отчёт, файл не трогать) — готово: `D:/Temp/ka-ui-test/specs/INCIDENT-autosave-bozzone.md`
- [x] 6.2 Тест-политика референсов: `tests/test_reference_policy.py` (sha256 исходников, frozen-приоритет), fallback-warning в `conftest.py` — eda7d41
- [x] 6.3 `docs/behavior/ui.md`: секция волны + 4 новых known-divergence — eda7d41
- [x] 6.4 Полный suite: 617 тестов, 0 фейлов (лог `D:/Temp/ka-ui-test/pytest-full-final2.log`), ruff чист, node --check всех JS — плюс фикс тайм-бага `check(now=moment)` — eda7d41
- [x] 6.5 Коммиты по батчам + push: ae0d1cd, 97d5983, 7bf249d, 21a5e48, a12af6d, 281175d, eddfe7d, 6d5c955, eda7d41
