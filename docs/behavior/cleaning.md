# Cleaning behavior protocol (CLN-01 .. CLN-12)

Status: **partially verified**. Owner: cleaning agent. Oracle: KeyAssort 3.2.5
(PID 26812). Ours: `src/keyassort/cleaning.py`.

Verification labels used below:

- **verified** — controlled oracle experiment with a before/after database
  diff.
- **documented** — vendor documentation (keyassort.com instructions) defines
  the rule; no contradicting oracle evidence.
- **inferred** — the rule follows from the schema or the domain model and is
  not directly observable without a longer UI session.

## Domain model and scope (verified)

`docs/behavior/README.md` ("Domain model") and the oracle status bar give the
scope of every left-pane tool:

- Left pane = `Phrases.Visible = 1`, the working set. In
  `clean-fixture-work.kap` the status bar was `Фраз/групп:163/2` and the
  database has 163 visible phrases (162 sentinel + 1 clustered); the right
  pane was `166/87` and `ResTable` has 166 leaves. `Собрано данных: 150 из
  163` / `150 из 166` shows that the panes are not filtered by SERP data.
- Right pane = `ResTable` leaves (`Visible = 0` phrases assigned to groups).
- The left scope is therefore **not** `Phrases.Cluster > 0`: 162 of the 163
  visible phrases are unclustered sentinel rows and still belong to the left
  pane. `cleaning.py` now implements `clusters`/`left` as `Visible = 1` and
  `results`/`right` as a `ResTable` leaf; `all` is their union. Disabled rows
  are excluded from both pane scopes (trash state, CLN-08).
- `Найти/Заменить` has `Область поиска: слева, справа, слева и справа` and
  `Текущая вкладка / все вкладки` (documented). With `Слева и справа` +
  `Все вкладки` + `Обычный` + `Часть фразы`, searching `zzq` on the fixture
  returned `Найдено фраз: 29` = 13 left + 16 right controlled phrases
  (verified). `Текущая вкладка` returned 0 while the right pane was active
  and its groups were collapsed; the exact active-tab rule is still open
  (see gaps).

## CLN-01 Stop words

Trigger: `Стоп-слова` toolbar button; lists are stored in `StopWordsTab` /
`StopWords`. The reference supports global/local lists, per-list words, a
checklist and `Искать все стоп-слова в этой группе` / `Искать только
отмеченные`.

Wordform modes (documented, `instructions.html#instr5_3`; implemented):

| UI label | Rule | Implementation |
| --- | --- | --- |
| `Да (частичное вхождение)` | literal substring: `тип` finds `типичный`, `логотип` | case-insensitive substring of the stop-word text |
| `Да (Полное вхождение)` | the phrase contains the word "and nothing else" | whole-phrase equality after token normalisation |
| `Нет` | no word-form dependence: `тип` finds `типы`, `типов`, `типа` | every stop-word token lemma must occur in the phrase lemmas |

`Найти` is a view: it opens the special `Стоп-слова` tab in the left pane and
does not change `Phrases`/`ResTable` (documented; the dialog result grid was
observed, the tab itself was not diffed — see gaps). Deleting rows in that
tab removes them from their source tabs (documented). Our
`apply_stop_words` is the preview and returns ids; the CLI `--delete` uses
the trash flag.

Experiment fixture: `tools/make_clean_fixture.py` adds `zzq услуга`,
`zzq микроуслуга`, `zzq услуги для бизнеса`, `zzq услуга под ключ` and
`zzq под ключ услуга` on both panes. The stop-words dialog was opened on
`clean-fixture-work.kap`; the list editor and the three radio buttons were
confirmed present, but the result tab was not yet diffed.

## CLN-02 Implicit duplicates

Documented (`instructions.html#instr5_2`): `Область поиска: справа / слева и
текущая вкладка / все вкладки`; `Словоформа: точная и общая` — "при выборе
общей будут найдены все склонения и спряжения искомого слова"; `Слова
исключения` for conjunctions and prepositions; `Умная отметка` "отметит все
фразы в группе, кроме верхней"; deleted rows in the special tab are removed
from their source tabs; colour marks propagate to the source tabs.

Implemented: `find_duplicates("exact")` = identical normalised text
(casefold, `ё`→`е`, punctuation/space normalisation); `"general"` =
lemmatised token set minus the exclusion list (word order and duplicates
ignored). `mark_duplicates` is the smart mark: `Phrases.Marker = 1` on every
member except the kept one, `Disabled` is not touched. `delete=True` purges
the extra members and renumbers their groups.

The smart mark was **not** observed in the DB yet (the dialog was not run to
completion); the `Marker` interpretation is documented ("отметка") and
inferred from the schema. The existing `Disabled`-based behaviour was wrong
for this tool.

## CLN-03 Find and replace (verified columns, documented modes)

Documented modes: case sensitivity; `Область поиска: слева, справа, слева и
справа`; `Текущая вкладка / все вкладки`; `Режим поиска: обычный или
регулярное выражение`; `Часть фразы, слово целиком, фраза целиком`;
`Заменить (F1)` / `Заменить всё`.

Oracle experiment 2026-12-02 (`clean-fixture-work.kap`, built from
`fixture-300-res.kap` with `tools/make_clean_fixture.py`):

- Input: query `zzq`, replacement `azzr`, `Область поиска: Слева и справа`,
  `Все вкладки`, `Обычный`, `Часть фразы`, case sensitivity off.
- Found: 29 phrases (13 left + 16 right).
- Result message: `Было произведено замен 25`.
- DB diff (`tools/clean_db_diff.py`): 25 `Phrases.Phrase` rows changed, 14
  `ResTable.Phrase` leaf rows changed. `ParValueImp.Phrase` unchanged (e.g.
  `Phrases.Id=3916` = `azzr купить дом`, `ParValueImp.Phrase` = `zzq купить
  дом`). `ResTable.NameGroup`/`Phrase` on `isGroup=1` unchanged (`zzq group
  crm`), `Clusters.Name` unchanged (`zzq cluster crm`).
- Skipped replacements: the reference warns `Замена фразы "…" на фразу "…"
  не может быть произведена, так как фраза "…" уже существует` and continues.
  The skipped rows were the case-insensitive collisions (`zzq Купить Дом` vs
  `azzr купить дом`, `zzq OLD YEAR 2024` vs `azzr old year 2024`) and the
  duplicated fixture phrase `zzq left old year 2024`. One extra skip
  (`zzq left купить дом`) was a UI self-conflict: the target text was created
  by the same run, so the tool saw it as existing. Our implementation skips
  only real collisions (the phrase's own old text is not a conflict); this is
  the documented intent and the DB state differs from the oracle by that one
  row.
- After the replace the original offered `Пересобрать выдачу по фразам?`
  (Yandex/Google/both). `Отмена` leaves SERP data untouched.

Edge cases and errors: empty query raises `KapError`; invalid regex raises;
empty replacement is skipped (a phrase cannot be empty); a replacement that
would duplicate a phrase text is skipped and not counted.

## CLN-05/12 Inline filter

Documented: operators `Содержит`, `Не содержит`, `Состоит из`, a text field,
a word-count constraint, the reset funnel, and the setting `При фильтрации
учитывать названия групп и категорий`. The filter is view-only; it does not
change `Visible`.

Implemented in `inline_filter`: `contains` = case-insensitive substring,
`not_contains` = negation, `equals` (`Состоит из`) = the phrase tokens equal
the filter tokens, `words=N` = exact token count, `include_groups=True`
appends the decrypted group path. The boolean multi-step filter
(`И`/`ИЛИ`/`+`/`-`, CLN-05) remains `filter_phrases`. Operator semantics are
**documented/inferred**; the exact status-bar counts were not recorded.

## CLN-06/07/10

`filter_by_parameters` (numeric/string columns), `phrases_without_serp`
(no `SprUrls` rows) and `find_groups` (group headings) now use the same
working-set scope (`Visible=1`) as the other left-pane tools. Parameter
filter syntax is ours (`field OP value`), not a 1:1 copy of the reference
column filters.

## CLN-08 Trash and CLN-09 colours

The schema has no trash table (`docs/schema.sql`); `Disabled` is documented
as the 0/1 exclusion flag on `Phrases`, `ResTable` and `Clusters`.
`trash`/`restore` therefore set and clear `Phrases.Disabled` and
`ResTable.Disabled`; this is **inferred** (no disabled rows existed in the
reference project and the delete action was not diffed).

`BackColor` is a signed ARGB integer; `-1` means no fill. `set_color` writes
`Phrases.BackColor` and every `ResTable` leaf. The palette values are ours;
the reference lets the user edit eight swatches. Colour propagation between
tabs is documented and implemented by writing the master row and the leaves.

## Remaining gaps (UI experiments still needed)

1. Stop words: run `Найти` for each wordform mode and record the special-tab
   rows; delete one row there and diff `Phrases`/`ResTable` (hard delete vs
   `Disabled=1`).
2. Implicit duplicates: run `Найти` for `Точная` and `Общая` on the controlled
   fixture, record the grouped rows, then `Умная отметка` and diff
   `Phrases.Marker`.
3. Trash: delete a phrase with the trash icon and diff the row (row present
   with `Disabled=1` or hard delete).
4. Inline filter: record the pane status-bar counts for the three operators
   and the word-count control.
5. `Текущая вкладка` scope: determine which pane/tab is "current" when the
   dialog opens and how it interacts with `Слева/справа`.
