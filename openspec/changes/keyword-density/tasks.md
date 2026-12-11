# tasks — keyword-density

> Правила: коммиты делает контролёр; минимальные диффы; тесты сначала targeted, затем зоны; ruff обязателен; пороги — константы в `content_authoring_common.py`.

## 1. Подсчёт

- [x] 1.1 `_keyword_density(draft, sources) -> dict[word, {article, base, ratio, count}]` в `content_review.py`: монослова строк запроса, плотности, медиана источников; без вызовов модели
- [x] 1.2 Константы `KEYWORD_DENSITY_TOLERANCE = 3`, `KEYWORD_DENSITY_FLOOR = 10` в `content_authoring_common.py`
- [x] 1.3 Тест: подсчёт по фикстуре с известными числами; слово с нулевой базой не даёт кратности

## 2. Находка и правка

- [x] 2.1 density-находки: слово сверх нормы, секции концентрации, `kind: density` — считаются локально и идут в `findings`/`repair_groups`, НЕ в `deterministic.issues` (тот путь = blocked без ремонта)
- [x] 2.2 `repair_groups` передаёт density-находку в секцию; директива синонимов в промпт `section_repair`, H1 и один H2 сохраняют точное слово
- [x] 2.3 Тесты: перебор ловится (94 вхождения), естественная оптимизация нет (8 при 2,1×), после правки плотность в норме

## 3. Табло и регрессия

- [x] 3.1 `density` (слово, статья/1000, база/1000, кратность) в `run-report.json`; топ-строка в `run-report.md`
- [x] 3.2 Тест табло: числа в JSON, строка в MD
- [x] 3.3 Регрессия зон (authoring, review_keys, y_corpus, tasks), ruff; коммит и пуш
