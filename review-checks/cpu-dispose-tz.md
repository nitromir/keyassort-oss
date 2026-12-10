# ТЗ: CPU-кластеризация фраз до dispose (вместо 532 singleton-единиц)

## Измерено на живом снимке r5 (не умозрительно)

Снимок: review-checks/real-base-e2e/r5/real-base.kap.content/snapshots/4922a0ffb782dc117976dd95e9e876e4.json
- rows = 532, все фразы уникальны.
- Сегодняшние прогоны: intent.groups не запрашивается -> _row_units возвращает 532 singleton-единицы.
- Худший прогон dispose: 40 вызовов / 1011 c / 425 235 токенов; последний отказ "dispose: invalid batch: foreign or repeated unit number".

Локальная кластеризация (NFKC + casefold + токены минус стоп-слова, Жаккар к пивоту), числа на этом же снимке:

| порог | кластеров | топ-размеры | синглтоны |
|---|---|---|---|
| 0.5 | 106 | 200, 97, 11… | 58 |
| 0.6 | 182 | 44, 42, 42, 27 | 96 |
| 0.7 | 235 | 44, 42, 31, 17 | 153 |
| 0.8 | 245 | 44, 42, 31, 17 | 166 |

Пример кластера (thr=0.6, 42 члена): appointment scheduling software; appointment scheduling software for business; appointment scheduling software for small business; appointment scheduling software free; appointment scheduling services…

Выбор: порог 0.6. При нём 182 кластера; OUTLINE_ROW_BUDGET=60 -> ceil(182/60) = **4 LLM-вызова dispose** вместо десятков.

## Точное место вставки

content_authoring.py, _row_units (строка ~2437). Сейчас: если intent.groups пусто, return ({number: [row_id] для каждой строки}, …, SINGLETON_UNITS_VERSION, {}).
Меняем: при пустых intent.groups строить кластеры функцией cpu_row_clusters(rows) и возвращать units = {номер пивота: [rowId всех членов]}, версию **"cpu-jaccard-1"** вместо SINGLETON_UNITS_VERSION.
Дальше ничего не трогать: _dispose_rows grouped-ветка и content_grouping.expand_groups уже умеют multi-member units (units: Mapping[int, Collection[int]], проверено кодом на content_grouping.py:37-51).

## Алгоритм cpu_row_clusters(rows) — детерминированный, без сети

1. norm(фраза) = NFKC -> casefold -> токены [a-z0-9]+ минус стоп-слова.
   Стартовый словарь: the a an for of best top free app apps software system tool tools in to and my me with on your online business small.
   (free/business/small выносим: это модификаторы, не ядро запроса — кластер выше это подтверждает.)
2. Проход по строкам в порядке snapshot; строка падает в первый кластер, где Жаккар(norm, norm(пивота)) >= 0.6; иначе новый кластер.
3. Пивот: первая (по порядку) фраза кластера. Не "самая короткая" — первая проще и детерминированнее.
4. Никаких LLM-вызовов внутри. Чистая функция rows -> units, отдельный модуль или content_grouping.

## Инварианты (проверить)

- Каждая строка ровно в одном кластере: set(rowId) == set(всех членов) (expand_groups:50 уже требует units покрывают batch ровно).
- rowDispositions/rowDispositionsBinding не меняют схему; старые чекпоинты с singleton-v1 невалидируются через version != "cpu-jaccard-1" (механизм уже есть, _dispose_rows:2554-2563).
- Ошибка модели в номере: пересылать только затронутые кластеры (pending уже считается в юнитах, _pending_units); пачку не резать.

## Тест

tests/test_content_grouping_clusters.py:
- вход: rows из снимка r5 (читать файл снимка в тесте);
- assert 150 <= кластеров <= 250 при пороге 0.6;
- assert каждая строка ровно в одном юните;
- assert детерминизм: два прогона дают идентичные units;
- assert ноль вызовов транспорта (кластеризация чистая).

## Приёмка (живой прогон run_real.py)

- dispose: <= 4 вызовов (182 кластера / 60 бюджет), без truncated, без invalid batch.
- validate_row_dispositions проходит на всех 532 строках.
- Если живой прогон даст заметно другие кластеры (модель изменит intent) — калибровать порог только на снимке локально, без платных прогонов.
