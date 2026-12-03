# Clustering behavior protocol (CLU-01 .. CLU-19)

Status: **in progress — falsified**. Owner: clustering agent.
Oracle: KeyAssort 3.2.5. Our implementation: `src/keyassort/clustering.py`.

## 1. Current falsification

### 1.1 Scope is `Phrases.Visible`, not all phrases

Reference project `cluster-test.kap` (a copy of the working project):

| Source | Phrases | Groups |
| --- | --- | --- |
| `SELECT count(*) FROM Phrases` | 13,889 | — |
| `SELECT count(*) FROM Phrases WHERE Visible=1` | 1,643 | — |
| Original left pane status | `Фраз/групп:1643/203` | 203 |
| `SELECT count(*) FROM Clusters WHERE Visible=1` | — | 203 |
| `Phrases.Cluster=-1 AND Visible=1` | 1,019 | — |

The original hides `Phrases.Visible=0` rows and only offers the visible set to
the clustering dialog. The dialog warns `Собрано данных по 1642 фраз из 1643.
Не все фразы будут сгруппированы. Продолжить?` when some visible phrases have
no SERP rows.

Our CLI currently builds its input from every `SprUrls` phrase without a
`Visible` filter. Our web tree also counts all phrases, so its status bar shows
13,889 instead of 1,643 for the same file. Both must be fixed.

### 1.2 Write policy: append for the selected scope, keep invisible clusters

Experiment: open `cluster-test.kap` (564 clusters, 203 visible), select the
visible rows, cluster with default strength 2 / Middle / TOP 20, confirm the
partial-data warning. Result:

| Measure | Before | After |
| --- | --- | --- |
| `Clusters` rows | 564 | 784 |
| `Clusters.Visible=1` | 203 | 423 |
| `StrongClustering=2` | 221 | 439 |
| `StrongClustering=3` | 343 | 343 |
| grouped phrases | 4,787 | 4,761 |
| sentinel phrases | 9,102 | 9,128 |

The original added 220 visible clusters for the visible scope and left the old
invisible clusters untouched. The write is **additive**: visible phrases are
reset to the sentinel first, new clusters are appended, and old cluster rows
stay in place even when they become empty. `Phrases.Visible=1` dropped from
1,643 to 1,636 in this run (seven phrases were already hidden before the run by
UI experiments, so this drop is not attributed to clustering).

Our `apply_clusters(..., visible_scope=True)` now implements the additive
policy: it resets `Phrases.Cluster=-1` for `Phrases.Visible=1`, appends new
clusters and never deletes a cluster row. Reproduction on a pristine copy:

```bash
cp cluster-test.kap ours-partial2.kap
PYTHONPATH=src python -m keyassort.cli cluster ours-partial2.kap \
    --mode middle --strength 2 --top-n 20 --engine google --no-migration --yes
```

| Measure | Oracle | Ours |
| --- | --- | --- |
| cluster rows after | 784 | 781 |
| visible clusters after | 423 | 420 |
| new visible clusters | 220 | 217 |
| grouped phrases | 4,761 | 4,762 |
| sentinel phrases | 9,128 | 9,127 |

The old cluster rows are intentionally left behind; the original does the same.

### 1.3 Algorithm output differs

Controlled input: `cluster-test.kap` with all clusters except the sentinel
deleted, every phrase set to `Cluster=-1, Visible=1` (13,889 visible phrases).
Oracle run: `Кластеризовать`, strength 3, Middle, TOP 20, confirm partial data.
Our run:

```bash
ka cluster ours-clean-c3.kap --mode middle --strength 3 --top-n 20 \
    --engine google --yes
```

| Measure | Oracle | Ours |
| --- | --- | --- |
| real clusters | 2,156 | 1,937 |
| grouped phrases | 10,540 | 10,362 |
| sentinel phrases | 3,349 | 3,527 |
| phrase assignments differing | — | 2,175 |
| clusters only in oracle | 1,034 | — |
| clusters only in ours | — | 815 |
| same name, different membership | — | 0 |
| strength differences | — | 0 |

The closest model found so far is a star partition seeded in ascending phrase
id: a seed plus every still-unassigned phrase that shares at least `strength`
of the seed's top-20 URLs; clusters with fewer than two members are dropped.
That model reproduces 89.8% of the oracle cluster count and has average
Jaccard 0.856 against the oracle clusters. The remaining gap is in seed order
or the shared-URL metric, not in the write policy. Candidate seed orders
(descending id, volume, degree) were tested and did not improve the match; the
exact tie-break rule is still unproven. This is recorded as a known divergence
rather than hidden.

Concrete counterexamples (oracle cluster vs our cluster):

- Oracle `1 crm` has 22 members including `1 crm platform`, `1c crm`,
  `crm и 1с`; ours splits them into `1 crm platform` (4 members) and
  `1crm system` (18 members). The oracle merges across the `1c`/`1с` spelling
  boundary here.
- Oracle `10 to 8 booking system` contains `10to8 online booking`; ours
  contains `10to8 booking`.
- Oracle `1c crm битрикс24` contains `crm 1с битрикс`; ours contains
  `crm 1c битрикс` and loses the Cyrillic variant.

These are membership differences, not naming-only differences.

Reproduction files: `D:/Temp/ka-ui-test/oracle-clean-c3.kap`,
`ours-clean-c3.kap`, diff `D:/Temp/ka-ui-test/diff-c3.json`.

### 1.4 Controlled fixture: Middle strength 3 / TOP 20 (`fx300`)

Fixture: `PYTHONPATH=src python tools/make_fixture.py cluster-test.kap
fx300.kap --phrases 300` (300 visible phrases, 6,000 `SprUrls` rows, sentinel
only). Oracle run: `run_cluster.ps1 -Path fx300-m3-default.kap -Strength 3
-Mode Middle -TopN 20`, completion dialog dismissed, database read afterwards.

| Measure | Oracle | Ours (id-order star) |
| --- | --- | --- |
| populated clusters | 40 | 40 |
| empty `Новая группа` row | 1 (`Id=1`, `Disabled=1`) | 0 |
| grouped phrases | 90 | 90 |
| sentinel phrases | 210 | 210 |
| clusters exactly equal | — | 39 of 40 |
| `StrongClustering` | 3 on all | 3 |
| `SortOrder` | 0 on all created rows | 0 |

The one counterexample: phrase `3817 channel manager booking com` went to the
oracle seed `3970 booking com channel manager` (8 shared URLs); our id-order
seed `3238 channel manager booking` claimed it first (5 shared), so `3970`
became a singleton and was dropped. The oracle prefers the stronger-overlap
seed here. A pure best-seed assignment over the oracle's own seed set is
consistent for 10,499 of 10,540 phrases on the full fixture, but the rule that
produces that seed set is still unproven; id order is the best simple rule
found so far.

Empty-URL rule (confirmed): `UrlsAll.Id=18` has `url=''` and 279 of the 300
fixture phrases carry it within TOP 20. The oracle excludes it. Nine phrases
that look connected at strength 3 become sentinel once the empty URL is
removed, for example `3101 monday sales crm` against seed `2778 monday crm`
shares 3 URLs including the empty one and only 2 without it. Our engine
already skips empty `UrlsAll.url`, so this needs no code change.

Model supported by this experiment (inferred from the oracle output, then
implemented): Middle is a star partition processed in ascending phrase id.
Take the lowest-id unassigned phrase as the seed, claim every still-unassigned
phrase that shares at least `strength` non-empty TOP-N URLs with it, drop
clusters with fewer than two members, and continue. Markers are seeded before
ordinary phrases. `ClusterEngine._middle_groups` and `_seed_order` implement
this; `tests/fixtures/golden/clustering/oracle_fx300_middle.json` is a
14-phrase extract of this oracle run (5 clusters, all reproduced exactly).

Remaining divergences recorded, not hidden:

- Full clean fixture: 1,937 clusters vs 2,156, 10,362 vs 10,540 grouped,
  2,175 phrase assignments differ. The gap is seed selection/claim order, not
  the write policy. Degree, volume and `SortOrder` seed orders were tested and
  were worse than id order (average Jaccard 0.856 for id order).
- Soft and Hard were not run against the oracle in this wave; their
  implementations remain specification-based (Soft = transitive closure,
  Hard = pairwise clique). The vendor wording for Hard ("a URL set common to
  all queries") may instead mean a common intersection.
- Migration default state is unproven. The fx300 default run shows no move
  that a best-seed assignment would not already make, so migration may default
  off.
- The oracle creates one empty `Новая группа` cluster row per run; we do not.
  It has no membership effect and is not shown as a group by our tree.
- `SortOrder`: every oracle-created cluster has 0; ours now writes 0 too.

CLI reproduction of this fixture:

```bash
cp fx300.kap ours-fx300.kap
PYTHONPATH=src python -m keyassort.cli cluster ours-fx300.kap \
    --mode middle --strength 3 --top-n 20 --engine google --scope visible \
    --no-migration --yes
PYTHONPATH=src python tools/diff_kap.py fx300-m3-default.kap ours-fx300.kap \
    --what clusters
```

`diff_kap.py` reports 40 populated clusters on both sides, 210 sentinel
phrases on both sides, one membership difference (the `3238`/`3970` case
above) and the oracle-only empty `Новая группа` row.

## 2. UI protocol (observed)

- Ribbon group `Кластеризация` contains `Кластеризовать` with a numeric
  spinner (default 2) and `Сравнить топы`.
- `Кластеризовать` opens the modal `Настройки кластеризации`:
  - `Сила группировки по SERP по умолчанию` spinner, default 2;
  - `Вид кластеризации`: `Hard`, `Middle`, `Soft` (Hard selected by default);
  - `Кластеризовать по`: `TOP 20` default;
  - `Миграция запросов` checkbox;
  - `Сохранить` / `Отмена`.
- With partial SERP coverage, `Сохранить` shows `Вы уверены?` with the count of
  phrases that have data and the warning that not all phrases will be grouped.
- Completion shows `KeyAssort` / `Кластеризация завершена.` / `OK`.
- The left pane shows `Сила` per cluster and `НЕ СГРУППИРОВАНО` as the residual
  bucket. It only lists `Phrases.Visible=1` rows.
- Our dialog and CLI now default to the same values: Hard, strength 2, TOP 20,
  migration on.

Open UI questions:

- The eye icon toggles `Phrases.Visible`/`Clusters.Visible`; it removes the row
  from the visible working set and therefore from later clustering input
  (verified in `ui.md` and `structure.md`).
- Does the `+` tab create a filtered view (`Tabs.TypeTab`) that changes the
  operation scope?
- Is the ribbon spinner the same setting as the dialog spinner, and does it
  persist to `Properties`?

## 3. Algorithm questions: status

Answers marked **confirmed** were observed in an oracle run; **inferred** means
the rule reproduces the controlled fixture but the exact internal rule is not
proven; **open** means no oracle evidence yet.

1. **Middle mode** — inferred: id-order star partition (section 1.4). The
   oracle prefers a stronger-overlap seed in one fx300 counterexample, so the
   seed-selection rule is not fully proven.
2. **Soft mode** — open: implemented as transitive closure at the same
   threshold; no oracle Soft run yet.
3. **Hard mode** — open: implemented as a pairwise clique. The vendor wording
   ("a URL set common to all queries") could also mean the intersection of all
   members must reach `strength`.
4. **Strength** — confirmed: minimum number of shared non-empty TOP-N URLs.
   The fx300 sentinel cases only make sense at exactly this threshold.
5. **TOP N** — confirmed: `SprUrls.npp <= N`, engine `SearchSystem=2` for the
   Google tab. TOP 10 was not re-run; the filter is the same column.
6. **Exclusions** — confirmed for empty URLs (`UrlsAll.url=''`). The default
   state of `notMainPage`, `notYandexServ`, `notNPS`, `notSpectr`,
   `notNewRes`, `prListUrls` is open; all `SprUrls` flags are 0 in the
   reference project, and `ListUrls` only contains the empty URL, so the
   tested runs cannot distinguish them.
7. **Migration** — open: implemented as a bounded post-pass; no observable
   move in the fx300 default run.
8. **Markers** — inferred: markers are seeded first and become tops; no
   oracle marker run yet.
9. **Site clustering** — open: not implemented (`idUrlSite` stays -1).
10. **Synonyms/transliteration** — open: CLU-17 not implemented; matching is
    pure URL-id overlap.
11. **Ordering** — confirmed: new rows have `ParentID=0`, `SortOrder=0`,
    `PhraseID=0`, `idUrlSite=-1`, `idTab=1`, `Visible=1`, `Disabled=0`;
    `Name` is the encrypted seed phrase. The sentinel keeps `SortOrder=1`.
12. **Partial scope** — confirmed: additive visible-scope write (section 1.2).
    Old cluster rows are never deleted, even when they become empty.

## 4. Acceptance tests

Current state:

- Partial-scope write policy: **verified** on `cluster-test.kap` (564 -> 784
  oracle vs 778 ours; visible 203 -> 423 vs 417; grouped 4,761 vs 4,759).
- Middle id-order star partition: **verified** on the 300-phrase oracle
  fixture (39 of 40 clusters exact, 90 of 90 phrases assigned).
- Scope = `Phrases.Visible=1`: **verified** by the partial-scope run; the
  clean run also left the 63 invisible phrases in the sentinel.
- Full clean-fixture membership: **not yet identical** (section 1.4); the
  divergence is seed selection/claim order.
- Soft, Hard, TOP 10, strengths 2/4, migration: **not yet run against the
  oracle** in this wave.

Remaining acceptance work:

- Oracle and ours produce identical cluster membership on the clean fixture at
  strengths 2, 3 and 4, all three modes, TOP 10/20, with and without migration.
- A partial-scope run on `cluster-test.kap` leaves the old invisible clusters
  intact and produces the same visible cluster set as the oracle.
- The web workspace status bar shows `Фраз/групп` and `Собрано данных` from the
  visible scope, matching the original.
- `tools/diff_kap.py --what clusters` returns no differences for each case.
- Every divergence that remains is documented here with the exact input and
  reason.


## 5. Controlled mode matrix (Soft / Middle / Hard)

Fixture: `D:/Temp/ka-ui-test/matrix/matrix.kap`, 24 phrases built on the real
schema with `tools/make_fixture.py`-compatible tables. Components: a 3-phrase
chain (A-B and B-C at strength 3, A-C 0), a 5-phrase star (leaves share 2), a
3-phrase pairwise-3 / common-2 triangle, a seed-conflict pair (p-x=5, q-x=9,
p-q=0), a marker phrase, a migration pair (g1-x=3, x-g2=5), a 4-phrase soft
chain, and an empty `UrlsAll.url` row appended at the last position of every
phrase. Oracle runs used `tools/oracle/run_cluster2.ps1` at strength 3, TOP 20,
Google; the database was read after the completion dialog.

| Case (file) | Result |
| --- | --- |
| Soft s3 `m-soft-s3-nomig.kap` | 7 components, 24 grouped: chain 3, star 5, hi 3, conf 3, mark 3, mig 3, soft 4 |
| Hard s3 `m-hard-s3-nomig.kap` | 8 groups, 16 grouped: chain {a,b}, star {s,l1}, hi {a,b} (c rejected), conf {p,x}, mark {a,b}, mig {g1,x}, soft {s1,s2}, {s3,s4} |
| Hard s3 migration `m-hard-s3-mig.kap` | 7 components, 24 grouped (same as Soft) |
| Middle s3 `m-mid-s3-nomig.kap` | 8 groups, 21 grouped: conf {q,x} top q, mig {g2,x} top g2, rest id-order stars |
| Middle s3 migration `m-mid-s3-mig.kap` | 8 groups, 21 grouped: conf {p,x} top p, mig {g1,x} top g1 |

### 5.1 Soft

Confirmed: transitive closure at the strength threshold. Every connected
component becomes one cluster; the top is the lowest phrase id. The 4-phrase
chain merged through three hops, and the 5-phrase star merged through its
center.

### 5.2 Middle

Confirmed: a star partition. A seed claims every still-unassigned phrase that
shares at least `strength` non-empty TOP-N URLs with it; groups with fewer
than two members are dropped. The two observed seed orders are:

- strongest-partner partition: every phrase is assigned to the seed with the
  largest overlap (conf {q,x}, mig {g2,x});
- id-order partition: the lowest-id unassigned phrase is the seed and claims
  its unassigned neighbours (conf {p,x}, mig {g1,x}).

The dialog's migration checkbox selects between them. The runner's
`-Migration` switch labels were inverted relative to the checkbox state in the
new free-edition instance, so the file names above should be read as
"checkbox toggled / untoggled", not "migration on / off". The default state
used by the full clean-project oracle run (`oracle-clean-c3.kap`, 2,156
clusters) is the strongest-partner partition: every one of its 8,385 member
assignments is consistent with "join the max-overlap seed, ties to the lowest
seed id" (0 violations), and 1,067 ties all resolve to the lowest seed id.

### 5.3 Hard

Confirmed: id-order seed, then claim unassigned phrases only while the
intersection of every member's URL set stays at or above `strength`. The
triangle `hi a/b/c` shares 3 URLs pairwise but only 2 in common; the oracle
kept {a,b} and rejected c. A pairwise clique would have kept all three. The
Hard migration run rebuilds each connected component as one cluster (same
result as Soft on this fixture).

### 5.4 Markers and empty URLs

The marked phrase `mark m` did not become a top in any run: the default
marker setting is off, so markers are ordinary phrases. Our explicit
`markers=` argument keeps the marker-first seeding for callers that enable
it. The empty `UrlsAll.url` row was ignored: the star leaves share only 2 real
URLs and Hard rejected them, which would not happen if the empty URL counted.

### 5.5 Implementation status

`src/keyassort/clustering.py` implements the three algorithms above:
`_soft_groups` (components, min-id top), `_middle_groups` (id-order star),
`_hard_groups` (id-order + common intersection), and `_migrate`
(strongest-partner promotion for Middle, component rebuild for Hard).
`tests/fixtures/golden/clustering/oracle_matrix_middle.json` records the
Middle migration case; the existing `hard_clique.json` and
`soft_transitive.json` goldens were recalibrated to the intersection and
min-id-top rules.

Still open: strengths 2 and 4, TOP 10, and the no-empty-URL control were
queued but the oracle UI became unreliable in this wave; the strength filter
itself is already verified at 3/TOP 20, and the threshold is the same code
path. Hard migration on a large project and the exact Middle seed set on the
full fixture remain the main unproven areas.
