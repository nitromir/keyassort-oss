# Behavior protocols and falsification

Goal: prove where `keyassort-oss` differs from KeyAssort 3.2.5, record how the
original actually behaves, and make each implemented function behave the same.
The original program is the oracle. "Looks similar" is not evidence; a protocol
must name the input, the UI steps, the database/file state before and after, and
the differential result.

## Definition of done for a function

1. A protocol section in `docs/behavior/<module>.md` describes the trigger,
   inputs, observable effects (database rows, files, UI state), edge cases and
   error paths.
2. The implementation matches the protocol on a controlled fixture.
3. `tools/diff_kap.py` reports no unexplained differences for the operation.
4. Tests cover the behavior, including at least one oracle-derived fixture.
5. The row in `docs/behavior/MATRIX.md` is updated to `verified`.

A documented divergence is allowed only when the vendor behavior cannot be
reproduced (for example a network provider), and the reason is written down.

## Oracle environment

- KeyAssort 3.2.5, ClickOnce executable, normally running as PID 26812 with a
  project open. Do not close it without need.
- UI automation helpers live in `tools/oracle/` and are copies of the scripts
  used for the first experiments. They use Win32 `EnumWindows`, UI Automation
  and `SendKeys`; the main window title starts with `KeyAssort v 3.2.5`.
- Screenshots of the reference UI are in `docs/audit/screenshots/`.
- The UI map is `docs/audit/keyassort-ui-map.md`; the TOP/site-frequency
  deep-dive is `docs/audit/top-clustering-and-site-frequency.md`.

## Controlled experiment recipe

1. Copy a base project to two files, for example
   `D:/Temp/ka-ui-test/oracle-<case>.kap` and `ours-<case>.kap`.
2. Normalise the input with SQL (same statements on both copies): delete or
   reset clusters, set `Phrases.Visible`, clear markers, etc.
3. Run the operation in the original through UI automation. Wait for the
   completion dialog (`Кластеризация завершена.` for clustering) and dismiss it.
4. Run the same operation with our CLI or web API on the other copy.
5. Compare with:

   ```bash
   PYTHONPATH=src python tools/diff_kap.py oracle-<case>.kap ours-<case>.kap \
       --what clusters --json D:/Temp/ka-ui-test/diff-<case>.json
   ```

6. Record the counts, the first concrete counterexamples and the conclusion in
   the module protocol. Keep the `.kap` files and the JSON diff until the case
   is closed.

Never compare raw row ids across files: ids are allocation-order dependent.
`diff_kap.py` compares decrypted cluster membership, group paths and phrase
metadata instead.

## Known oracle automation notes

- The ribbon button `Кластеризовать` is at screen `(550, 70)` on the current
  1920x1080 layout. Clicking `(595, 76)` hits the strength spinner instead.
- The clustering dialog is a child window titled `Настройки кластеризации`.
  Its strength edit is a `WindowsForms10.EDIT` pane, not a UI Automation Edit;
  the spinner arrows are at the right edge and are the reliable way to change
  the value. Typing into the edit does not commit reliably.
- After `Сохранить` the original may show `Вы уверены?` when not all phrases
  have SERP data. Click `Да` to continue.
- Completion shows a `KeyAssort` dialog with `OK`; dismiss it before the next
  experiment.
- An `Ошибка` dialog with `ОК` means the same file is already open in the same
  instance. Do not reopen it; reuse the open project or open a different copy.
- The original auto-saves. Do not run two experiments against the same file.

## Module ownership

| Module | Protocol | Implementation | Notes |
| --- | --- | --- | --- |
| Clustering | `clustering.md` | `src/keyassort/clustering.py` | oracle UI experiments serialized |
| Cleaning | `cleaning.md` | `src/keyassort/cleaning.py` | tool windows, DB effects |
| Structure / language / tabs | `structure.md` | `src/keyassort/kap.py`, language helpers | right pane, visibility, grouping |
| Formats / import-export | `formats.md` | `src/keyassort/formats.py` | oracle export files |
| Positions / niche | `positions-niche.md` | `src/keyassort/positions.py`, `niche.py` | read-only views + position writes |
| Collection | `collection.md` | `src/keyassort/collect.py` | network providers, fixtures |
| UI control surface | `ui.md` | `src/keyassort/web/**` | every menu, toolbar, dialog |
| Performance | `performance.md` | `db.py`, `kap.py`, exporter | benchmark, not behavior |

Only one agent may drive the original UI at a time. Announce the experiment in
the module protocol and keep it short. Other agents can read databases and
write code while an experiment runs.

## Domain model: working set vs assigned structure

The reference project shows a rule that is easy to miss:

- `Phrases.Visible=1` is the **left-pane working set**: phrases not yet assigned
  to the right-pane structure. In `cluster-test.kap`: 1,643 visible, of which
  624 are in clusters and 1,019 are in the sentinel; 1,642 have SERP rows; none
  are present in `ResTable`.
- `Phrases.Visible=0` is the **assigned structure**: all 12,246 hidden phrases
  are present in `ResTable` groups.
- The original's left pane status is `Фраз/групп:1643/203`, and
  `НЕ СГРУППИРОВАНО` is 1,019, not the 9,102 unclustered phrases in the whole
  database.
- Clustering, cleaning and other left-pane operations act on the visible
  working set. Moving a phrase into the right pane hides it from the left.
- `ResTable` is the right-pane site structure and is independent from
  `Clusters`/`Phrases.Cluster`.

Any implementation that reads "all phrases" where the original reads "visible
working set" is wrong even if the algorithm is otherwise identical.

## Falsification log

Concrete counterexamples found so far:

- Clustering scope: the original operates on `Phrases.Visible=1` (1,643 rows in
  the reference project), our CLI clusters all 13,889 rows.
- Clustering write policy: the original appends clusters for the visible scope,
  resets visible phrases to the sentinel and keeps old cluster rows even when
  they become empty; our writer used to delete all clusters.
- Clustering result: on an all-visible clean fixture, strength 3 / middle /
  TOP 20, the original produced 2,156 real clusters and 10,540 grouped phrases;
  ours produces 1,937 and 10,362. 2,175 phrase assignments differ, average
  Jaccard 0.856. The remaining gap is in seed order or the shared-URL metric,
  not in scope or write policy.

Details and reproduction commands are in `clustering.md`.
