# Structure, language and tab behavior protocol (PRJ, STR, SET-18)

Status: **verified at DB level for visible scope, language split/grouping and
tab registry; UI-only rules still open**. Owner: structure/UI agent.
Oracle: KeyAssort 3.2.5 reference project
`vikna-apk/docs/keyword-research/bozzone.kap` (read-only queries) and the
`cluster-test.kap` copies in `D:/Temp/ka-ui-test/`. Ours:
`src/keyassort/kap.py` and `src/keyassort/languages.py`.

The original UI is the oracle. Every rule below was measured on the reference
database, not inferred from the screenshots. Rules that could not be measured
without driving the UI are listed under **Open UI experiments**.

## 1. Visible scope: left pane versus right pane

Measured on the reference project (2026-12-02):

| Scope | Query | Count |
| --- | --- | ---: |
| Left-pane phrases | `SELECT count(*) FROM Phrases WHERE Visible = 1` | 1,643 |
| of which sentinel | `... AND Cluster = -1` | 1,019 |
| of which clustered | `... AND Cluster > 0` | 624 |
| Left-pane cluster rows | `SELECT count(*) FROM Clusters WHERE Visible = 1` | 203 |
| Right-pane phrases | `SELECT count(*) FROM ResTable WHERE isGroup = 0` | 12,246 |
| Right-pane groups | `SELECT count(*) FROM ResTable WHERE isGroup = 1` | 462 |

`Phrases.Visible` is not a free hide flag. The two flags are exactly
anti-correlated with right-pane membership:

```
Visible = 0 -> 12,246 rows, all of them present in ResTable
Visible = 1 ->  1,643 rows, none of them present in ResTable
```

`ResTable` has no visibility column. The right pane shows every row; the left
pane shows only `Phrases.Visible = 1` inside `Clusters.Visible = 1` rows. The
left-pane status bar in the UI (`Фраз/групп:1643/203`) matches the two counts
above, and the sentinel `НЕ СГРУППИРОВАНО` is one of the 203 rows and holds
1,019 of the 1,643 phrases.

Rules that follow:

1. `tree("clusters", visible_only=True)`, `groups(tab="clusters",
   visible_only=True)`, `clusters(visible_only=True)` and
   `cluster_phrases(..., visible_only=True)` filter `Clusters.Visible = 1` and
   `Phrases.Visible = 1`.
2. `Clusters.Id = -1` is the sentinel ("not grouped") and is never removed from
   the visible tree or the visible count, even if its `Visible` flag is 0.
3. `pane_counts("clusters")` returns `{"phrases": 1643, "groups": 203}` on the
   reference project; `pane_counts("results")` returns
   `{"phrases": 12246, "groups": 462}`.
4. Pane moves keep the flags consistent: `add_phrase` writes a `ResTable` leaf
   and `Phrases.Visible = 0`; `delete_phrase` releases the master row with
   `Visible = 1` when it is no longer in `ResTable`; clustering does not change
   `Visible` (the 624 clustered working phrases stay `Visible = 1`).
5. The right-pane tree is already correct without a flag: 7 language
   categories at the root with subtree totals 6930/2014/1641/979/451/160/71,
   sum 12,246, and 462 groups total.

## 2. Visibility toggles

`docs/dotnet-api.md` lists the DAL methods; they identify the columns:

* `LeftTabDAL.SetClustersVisible`, `OffVisibleClusters` — the left-pane eye
  toggles `Clusters.Visible`.
* `RightTabDAL.ResTreeDisable` — the right-pane eye has no `Visible` column to
  write, so it toggles `ResTable.Disabled`.
* `Clusters.Disabled` and `Phrases.Disabled` are separate flags
  (`SetClustersDisable`, `PhraseDisableList`). All of them are 0 in the
  reference project, so filtering behaviour is not observable there.

Implemented: `set_cluster_visible(cluster_id, visible)` and
`set_phrase_visible(phrase_id, visible)`. Both write only the flag; pane
membership is changed by `add_phrase`/`delete_phrase`, which keep rule 4.

## 3. Language grouping and splitting

The reference project was produced by running the reference scripts
`kap_split_mixed_groups.py` and then `kap_language_groups.py`; the backup
`bozzone.kap.bak-lang-20261201-174708` is the before-state and the current
`bozzone.kap` is the after-state. This gives a complete before/after oracle.

### 3.1 Before/after diff

| Property | Before | After |
| --- | ---: | ---: |
| Root groups | 392 | 7 |
| Nested groups | 16 | 455 |
| Groups total | 408 | 462 |
| Phrases | 12,246 | 12,246 |

54 group names exist only in the after-state: the 7 language categories
(`АНГЛИЙСКИЙ`, `ЯПОНСКИЙ`, `РУССКИЙ`, `НЕМЕЦКИЙ`, `ИСПАНСКИЙ`,
`КОРЕЙСКИЙ`, `УКРАИНСКИЙ`) and 47 new `"<source> [XX]"` split subgroups (two
more groups with that suffix already existed). 390 groups changed parent; no
group name was removed.

### 3.2 Split rule (verified)

* 49 groups in the after-state carry the `" [EN|JA|RU|DE|ES|KO|UK]"` suffix.
  All 49 are language-pure (`ParValueImp.P_S3` of every phrase equals the
  suffix) and sit directly under the category of that language. 0 exceptions.
* Every split subgroup holds at least 5 phrases; the observed minimum is 5 and
  the maximum is 69.
* Every source group keeps at least 5 phrases in its assigned language.
* 99 groups remain mixed. 92 of them have every minority slice below 5. The
  other 7 have a slice of 5 or more but the source would be left with fewer
  than 5 phrases in its assigned language, so the split was refused as well.
  Examples: `beauty salon crm` (en 3, ru 19), `platform crm` (en 2, ru 16),
  `crm бітрік` (uk 3, ru 36). A full re-run of the rule over the after-state
  produced 0 cases where a split was allowed but missing.
* The assigned language is `detect_language(group_name, counts)`: a
  Russian-named group such as `crm для малого бизнеса` produced `[EN]` and
  `[DE]` subgroups, so the name script decides the source language, not the
  dominant phrase language.
* The subgroup name is exactly `f"{source_name} [{CODE}]"` with the uppercase
  code from `languages.LANG_CODES`.

This is the five-phrase micro-group threshold requested by the user: a mixed
group is not split when the created slice or the remaining group would hold
fewer than 5 phrases.

### 3.3 Grouping rule (verified)

* Only top-level groups are moved. The 16 nested groups in the before-state
  stayed nested under their (moved) parents; they were not promoted.
* Missing categories are created in `languages.LANG_ORDER`
  (`en, ja, ru, de, es, ko, uk`) and receive `SortOrder` 1..7.
* Moved groups are appended under the category of their detected language.
* The 7 root categories have `own = 0`; all 12,246 phrases are in their
  subtrees.

### 3.4 Differential: ours versus oracle

Starting from `bozzone.kap.bak-lang-20261201-174708`, our
`split_mixed_languages(min_phrases=5)` followed by `organize_by_language()`
produced:

```
split:    groups_examined=406 groups_split=36 groups_created=49 phrases_moved=660
organize: groups=390 moved=390 missing_categories=['ko','uk']
groups: 462 (oracle 462)
names equal: True
parent matches: 462/462
per-group language distribution diffs: 0
```

The group ids differ (allocation order), the names, parents and phrase
language distributions do not. This is the oracle fixture for the language
rules.

## 4. Tabs

`Tabs` schema: `id, Name, TypeTab, URLforClustering, Disabled, Position`.
`docs/dotnet-api.md` decompiles the enum as
`TypeTab.LeftTab = 0` (clusters) and `TypeTab.RightTab = 1` (results). The
reference rows agree:

| id | Name | TypeTab | Disabled | Position | owns |
| ---: | --- | ---: | ---: | ---: | --- |
| 1 | `Вкладка` | 0 | 0 | 0 | `Clusters.idTab = 1`, `Phrases.idTab = 1` |
| 2 | `Вкладка` | 1 | 0 | 0 | `ResTable.idTab = 2` |
| 3 | `Вкладка2` | 0 | 1 | 1 | empty |

So **TypeTab 0 = clusters/left, 1 = results/right**, and `idTab` is a plain
reference to `Tabs.id`. The join proves it without relying on the enum name:

```sql
SELECT t.id, t.TypeTab, count(*) FROM Tabs t JOIN Clusters c ON c.idTab = t.id
GROUP BY t.id, t.TypeTab;   -- (1, 0, 564)
SELECT t.id, t.TypeTab, count(*) FROM Tabs t JOIN ResTable r ON r.idTab = t.id
GROUP BY t.id, t.TypeTab;   -- (2, 1, 12708)
```

`idTab = 1` / `idTab = 2` are row ids, not kinds; reading them as `TypeTab`
is what produces the inverted "0 = results" conclusion. The decompiled enum
(`docs/dotnet-api.md`: `LeftTab = 0`, `RightTab = 1`) and both reference
databases agree with the join above.

`+` creates an empty tab bound to the same project: a new `Tabs` row with the
next id, the pane's `TypeTab`, `Disabled = 0`, `Position = max + 1`, and the
default name `ВкладкаN` (the reference's third row is `Вкладка2`, Position 1).
The new tab shows `0/0` because no `ResTable`/`Clusters`/`Phrases` row carries
its `idTab`; data is not duplicated.

`ColumnsSettingsByTabs` is per-tab column state (`IdTab, NameIn, Visible,
Position, AdvancedColumnMode`). The reference has 45 rows: the same 15 columns
for tabs 1, 2 and the extra tab 3, so `+` also materialises the default column
set. Implemented in `create_tab`.

`Удалить` is a soft delete: the reference keeps the third row with
`Disabled = 1` (`TabsDAL.TabDisable`). `TabsDAL.RemoveTab` is the hard delete.
Implemented as `delete_tab(tab_id, hard=False)`; a hard delete refuses when
data rows still reference the tab or when it is the last tab of its type.

`RenameTab` updates `Tabs.Name` only; the caption is plaintext and carries no
semantics.

## 5. Sorting, rename and drag

* Stored order is `ResTable.SortOrder` (groups 1-based, phrases 0-based) and
  `Clusters.SortOrder`; `tree()` returns that order. The web layer implements
  the SET-18 sort scopes (`name`, `count`, `sort_order`) in memory without
  rewriting `SortOrder`.
* Group rename writes `ResTable.NameGroup` and `ResTable.Phrase` together
  (`rename_group`); cluster rename writes `Clusters.Name` only. The reference
  has 461/462 group rows with `Phrase == NameGroup`; one legacy row (id 3078,
  `Новая группа`) has `Phrase = ''`. The rule is therefore "write both, read
  with a fallback to `NameGroup`", not a strict equality invariant;
  `_row_name` implements the fallback.
* `delete_group(recursive=True)` removes the subtree and releases master
  phrases; `delete_group` without `recursive` refuses a non-empty group.
* Drag between panes is not observable from the DB alone; the expected effect
  is the pane-move rule in §1.4 and is covered by `add_phrase`/`delete_phrase`.
* Auto-rename on sort (`Автопереименование заголовков групп по верхней фразе
  при сортировке`) is a program setting, not a project property; it is not
  implemented. The setting is not stored in `Properties`, so a UI experiment
  is required before implementing it.

## 6. Implementation map

| Rule | Method |
| --- | --- |
| Visible left-pane counts | `KapProject.pane_counts("clusters")` |
| Right-pane counts | `KapProject.pane_counts("results")` |
| Visible cluster tree | `tree("clusters", visible_only=True)`, `groups(tab="clusters", visible_only=True)`, `clusters(visible_only=True)` |
| Visible phrase list | `cluster_phrases(..., visible_only=True)`, `phrases(tab="clusters", visible_only=True)` |
| Cluster visibility toggle | `set_cluster_visible(cluster_id, visible)` |
| Phrase visibility toggle | `set_phrase_visible(phrase_id, visible)` |
| Split rule | `split_mixed_languages(min_phrases=5)`, `languages.plan_split` |
| Grouping rule | `organize_by_language()` |
| Tab registry | `tabs()` |
| Tab create | `create_tab(name=None, type_tab=TAB_TYPE_CLUSTERS)` |
| Tab rename | `rename_tab(tab_id, name)` |
| Tab delete | `delete_tab(tab_id, hard=False)` |

Tests: `tests/test_structure_parity.py` (visible scope, threshold boundary,
tab CRUD, reference counts) and `tests/test_validate_languages.py` (split and
organize units).

## 7. Open UI experiments

Run these after the clustering agent releases the UI. Each one is a copy of a
project, one manual action, then a DB diff. The snapshot command only needs
`sqlite3`:

```bash
python -I -c "
import sqlite3,sys
c=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True)
for q in ['select Id,Visible,Disabled from Clusters order by Id',
          'select Cluster,Visible,count(*) from Phrases group by 1,2 order by 1,2',
          'select id,Name,TypeTab,Disabled,Position from Tabs order by id',
          'select parentID,isGroup,PhraseID,Disabled,SortOrder from ResTable order by id']:
    print(q)
    for r in c.execute(q): print(' ',tuple(r))
" D:/Temp/ka-ui-test/<copy>.kap
```

1. **Eye icon, left pane.** Select one visible cluster, click the eye, run the
   snapshot. Expected: `Clusters.Visible` changes for the selected row; check
   whether `Phrases.Visible` of its phrases also changes (cascade or not).
2. **Eye icon, right pane.** Select one `ResTable` group/phrase, click the eye.
   Expected: `ResTable.Disabled` changes; confirm the row disappears from the
   pane and whether the count excludes it.
3. **Delete tab.** Create a tab with `+`, right-click → `Удалить`, snapshot
   `Tabs`. Expected: `Disabled = 1` and the row kept (soft delete) or the row
   removed (hard delete). Also try deleting the last tab of a pane.
4. **Second `+`.** Click `+` twice and snapshot `Tabs` and
   `ColumnsSettingsByTabs`. Expected names `Вкладка2`, `Вкладка3`, increasing
   `Position`, and 15 copied column rows per tab.
5. **Drag left → right.** Drag one phrase from the clusters pane into a
   right-pane group, snapshot `Phrases.Visible`, `Phrases.Cluster` and the new
   `ResTable` row. Expected: `Visible = 0`, `ResTable.PhraseID` set.
6. **Drag right → left.** Drag the same phrase back. Expected: the `ResTable`
   row is deleted and `Phrases.Visible = 1`.
7. **Auto-rename on sort.** Enable
   `Автопереименование заголовков групп по верхней фразе при сортировке`,
   sort a group by a column, snapshot `ResTable.NameGroup`/`Phrase`. Expected:
   the group name becomes its top phrase; record whether `SortOrder` changes.
8. **Group `-` delete.** Delete a non-empty group with the toolbar `-` and
   check whether the subtree is removed or only the selected row.

## 8. Falsification log

* Our left pane counted all 13,889 `Phrases` rows and all 564 clusters; the
  oracle shows 1,643 phrases and 203 rows. Fixed by the visible-scope methods.
* Our sentinel count was 9,102 (all unclustered phrases); the oracle shows
  1,019 (`Visible = 1` only).
* Our `cluster_phrases` returned 4,787 real-cluster phrases; the oracle left
  pane shows 624 clustered plus 1,019 sentinel phrases.
* A coordinator message inverted the `TypeTab` mapping (0 = results);
  `docs/dotnet-api.md` (`LeftTab = 0`) and both reference databases
  (`Clusters.idTab = 1` with `Tabs.id = 1, TypeTab = 0`) confirm 0 = clusters.
* No split-threshold counterexample was found: 49/49 split groups are pure and
  >= 5 phrases; of the 99 remaining mixed groups, 92 have every minority slice
  below 5 and 7 would leave the source below 5, so none violates the
  both-sides >= 5 rule.
* `ResTable.Phrase` is not always a copy of `NameGroup`: group row 3078 has
  `NameGroup = 'Новая группа'` and `Phrase = ''`. Reading must fall back to
  `NameGroup`; `rename_group` still writes both columns.
