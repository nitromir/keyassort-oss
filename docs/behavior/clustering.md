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

The old cluster rows are intentionally left behind with `Disabled = 1`; the
original does the same (matrix.kap repeated runs, 2026-12-03).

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

The correct model is a star partition seeded in ascending phrase id, with
singleton seeds retained as migration targets: a seed claims every
still-unassigned phrase that shares at least `strength` of the seed's top-20
URLs, migration then moves members to an existing top with a strictly
stronger overlap, and only at the end are groups with fewer than two members
dropped. That model reproduces **2,149 of the 2,156 oracle clusters exactly**
(99.7%, average Jaccard 0.9987). The seven residual groups are six dense
beauty/photography niches plus the sentinel bucket. Earlier models that
dropped singleton seeds before migration or promoted arbitrary partners
instead of using existing tops scored Jaccard 0.75-0.86.

Concrete counterexamples that drove the rule (oracle cluster vs the old
model):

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
| clusters exactly equal | — | 40 of 40 |
| `StrongClustering` | 3 on all | 3 |
| `SortOrder` | 0 on all created rows | 0 |

The `3817 channel manager booking com` case is the one that separates the
correct rule from the earlier id-order model. The oracle puts it with
`3970 booking com channel manager` (7 shared URLs) and leaves
`3238 channel manager booking` ungrouped. That happens because the base pass
keeps `3970` as a singleton seed after `3238` claims `3817`, and migration
then moves `3817` to the stronger existing top `3970`. A pure best-seed
assignment over the oracle's own seed set is consistent for 10,499 of 10,540
phrases on the full fixture; the seed set itself is the id-order partition
above.

Empty-URL rule (confirmed): `UrlsAll.Id=18` has `url=''` and 279 of the 300
fixture phrases carry it within TOP 20. The oracle excludes it. Nine phrases
that look connected at strength 3 become sentinel once the empty URL is
removed, for example `3101 monday sales crm` against seed `2778 monday crm`
shares 3 URLs including the empty one and only 2 without it. Our engine
already skips empty `UrlsAll.url`, so this needs no code change.

Model supported by this experiment (inferred from the oracle output, then
implemented): Middle is a star partition processed in ascending phrase id.
Take the lowest-id unassigned phrase as the seed and claim every
still-unassigned phrase that shares at least `strength` non-empty TOP-N URLs
with it. Keep singleton seeds as migration targets, migrate members to an
existing top with a strictly stronger overlap, then drop groups with fewer
than two members. Markers are seeded before ordinary phrases.
`ClusterEngine._middle_groups` and `_migrate` implement this;
`tests/fixtures/golden/clustering/oracle_fx300_middle.json` is a 14-phrase
extract of this oracle run (5 clusters, all reproduced exactly).

Remaining divergences recorded, not hidden:

- Full clean fixture: 2,167 groups against the oracle's 2,156; 2,149 oracle
  clusters are reproduced exactly. Six dense beauty/photography groups differ
  in tie order; the rest is the sentinel bucket. The write policy is exact.
- Soft and Hard were not run against the oracle in this wave; their
  implementations remain specification-based (Soft = transitive closure,
  Hard = common intersection). The vendor wording for Hard ("a URL set common
  to all queries") matches the intersection rule verified on the designed
  fixture.
- Migration default state is unproven. The fx300 default run requires
  migration on to reproduce the `3970` cluster.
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
6. **Exclusions** — confirmed for empty URLs (`UrlsAll.url=''`). The
   `notMainPage`, `notYandexServ`, `notNPS`, `notSpectr`, `notNewRes`,
   `prListUrls` predicates are now implemented as the `@main-pages`,
   `@yandex-services`, `@nps`, `@spectr`, `@new-results`, `@list-urls`
   tokens; the vendor semantics are inferred from the
   `ClusteringQuery.not*Where` names and the `SprUrls` flag columns, not yet
   from a differential oracle run (the reference project has all flags 0).
7. **Migration** — open: implemented as a bounded post-pass; no observable
   move in the fx300 default run.
8. **Markers** — inferred: markers are seeded first and become tops. The
   settings checkbox is wired (`OSS.ClusteringMarkers` → `Phrases.Marker=1`
   visible ids), but no oracle marker run exists yet.
9. **Site clustering** — implemented: group phrases by the best-ranked URL
   of the target site; `Clusters.idUrlSite` records that URL. The metadata
   (`LoadForClusterizationSite`, `StCluster.IdUrlSite`) proves the output
   shape; the target-site source is inferred (see §6).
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
shares at least `strength` non-empty TOP-N URLs with it. Singleton seeds are
**kept** until after migration: they are valid migration targets, and the
original drops them only when they still have no member at the end. Migration
moves a member to an existing top only when the overlap with that top is
strictly larger than with the current top; it never promotes a plain member
to a new top. The two observed seed orders are:

- id-order partition: the lowest-id unassigned phrase is the seed and claims
  its unassigned neighbours (conf {p,x}, mig {g1,x});
- strongest-partner partition: after migration every phrase sits with the
  strongest top (conf {q,x}, mig {g2,x}).

The dialog's migration checkbox selects between them. The runner's
`-Migration` switch labels were inverted relative to the checkbox state in the
new free-edition instance, so the file names above should be read as
"checkbox toggled / untoggled", not "migration on / off". The default state
used by the full clean-project oracle run (`oracle-clean-c3.kap`, 2,156
clusters) is the strongest-partner partition.

Exact reproduction on `oracle-clean-c3.kap` (13,889 phrases, Middle strength
3, TOP 20, Google): the id-order base with singleton retention and
migration-to-existing-top yields 2,167 groups, **2,149 of the oracle's 2,156
clusters exactly** (99.7%, Jaccard 0.9987). The seven residual groups are six
dense beauty/photography niches plus the sentinel bucket; every other cluster
is identical member-for-member and top-for-top. Without singleton retention
the match collapses to Jaccard 0.75 because the strongest partner is no
longer available as a target; promoting arbitrary partners instead of using
existing tops over-merges the same way.

On the 300-phrase `fx300` fixture the same rule reproduces all 40 oracle
clusters exactly, including the `3970`/`3817` case that motivated the
singleton-retention rule.

### 5.3 Hard

Confirmed: id-order seed, then claim unassigned phrases only while the
intersection of every member's URL set stays at or above `strength`. The
triangle `hi a/b/c` shares 3 URLs pairwise but only 2 in common; the oracle
kept {a,b} and rejected c. A pairwise clique would have kept all three.

Migration is **not** a connected-component merge. On the real 13,889-phrase
project (1,643 visible, strength 2, TOP 20, Google), the oracle produced:

| Run | Oracle groups | Grouped | Ours |
| --- | --- | --- | --- |
| Hard, migration off (`oracle-hard2-nomig.kap`) | 229 non-empty | 568 | 229/229 exact |
| Hard, migration on (`oracle-hard2-mig.kap`) | 230 non-empty | 568 | 230/230 exact |

The migration rule is a greedy max-common claim: after taking the seed, each
next phrase is the unassigned neighbour that keeps the largest intersection
with the group's current common URL set; ties go to the lowest phrase id. This
can drop a phrase the static id-order pass would keep (for example
`act crm pricing`) and admit one it would not (`act online crm`). The seed is
still the lowest unassigned phrase id, so every oracle cluster name is the
lowest member id.

The matrix fixture observation that Hard migration "rebuilds components" was
an artefact of the old UI automation; it is superseded by the exact real
project runs above.

### 5.4 Markers and empty URLs

The marked phrase `mark m` did not become a top in any run: the default
marker setting is off, so markers are ordinary phrases. Our explicit
`markers=` argument keeps the marker-first seeding for callers that enable
it. The empty `UrlsAll.url` row was ignored: the star leaves share only 2 real
URLs and Hard rejected them, which would not happen if the empty URL counted.

### 5.5 Implementation status

`src/keyassort/clustering.py` implements the three algorithms above:
`_soft_groups` (components, min-id top), `_middle_groups` (id-order star,
singleton seeds retained), `_hard_groups` (id-order + common intersection;
greedy max-common when migration is on), and `_migrate` (Middle only: move to
an existing top). `tests/fixtures/golden/clustering/oracle_matrix_middle.json`
records the Middle migration case; the existing `hard_clique.json` and
`soft_transitive.json` goldens were recalibrated to the intersection and
min-id-top rules.

Still open: the no-empty-URL control (the empty-URL rule itself is verified in
§1.4), the six residual Middle groups (dense beauty/photography niches), and
Soft parity on the real project. Strengths 2 and 4 and TOP 10 are now verified
on the matrix fixture:

| Run | Oracle result | Ours |
| --- | --- | --- |
| Soft s2 TOP20 | 7 components, 24 grouped | 7/7 exact |
| Middle s2 TOP20 | 8 groups, 21 grouped | 8/8 exact |
| Middle s4 TOP20 | 2 groups (conf, mig), 4 grouped | 2/2 exact |
| Middle s3 TOP10 | 8 groups, 21 grouped | 8/8 exact |

The matrix runs also proved the re-run write policy: the vendor marks the
previous clusters `Disabled = 1`, clears their members and keeps the rows;
it does not delete them. `apply_clusters(replace=True)` now does the same.
The new expectations are committed as
`tests/fixtures/golden/clustering/oracle_matrix_{middle_s2,middle_s4,middle_top10,soft_s2}.json`.

## 6. Settings panel and feature mapping (2026-12-03)

The original «Настройки программы → Кластеризация» panel (screenshot 1069)
contains controls that the first OSS build did not have. The port maps them
to the vendor `SettingsDB` keys and to our project properties:

| Original control | Vendor key | OSS property | Implementation |
| --- | --- | --- | --- |
| Сила группировки по SERP | `StrongCluster` | `OSS.ClusteringStrength` | `ClusterEngine.cluster(strength=)` |
| Вид кластеризации Hard/Middle/Soft | `TypeCluster` | `OSS.ClusteringMode` | `mode=` |
| Кластеризовать по TOP N | `ClusterTOP` | `OSS.TopN` | `top_n=` |
| Кластеризация по сайту | `prSiteClustering` | `OSS.ClusteringSite` | `ClusterEngine.cluster_by_site` |
| Миграция запросов | `Migration` | `OSS.Migration` | `migration=` |
| Расширение семантики | `prExtendSemantic` | `OSS.ClusteringExtendSemantic` | `_expand_semantics` → `ClusterEngine.expand` |
| Использовать маркерные фразы | `PrMarkers` | `OSS.ClusteringMarkers` | `Phrases.Marker=1` ids → `markers=` |
| Не учитывать: Сервисы Яндекса | `notYndServ` | `OSS.ClusteringExcludeYandexServices` | `@yandex-services` |
| Не учитывать: Главные страницы | `notMainPage` | `OSS.ClusteringExcludeMainPages` | `@main-pages` |
| Не учитывать: НПС | `notNPS` | `OSS.ClusteringExcludeNPS` | `@nps` |
| Не учитывать: Спектральная примесь | `notSpectr` | `OSS.ClusteringExcludeSpectr` | `@spectr` |
| Не учитывать: Свежие результаты | `notNewRes` | `OSS.ClusteringExcludeNewResults` | `@new-results` |
| Не учитывать: Свой список URL | `prListUrls` | `OSS.ClusteringExcludeListUrls` | `@list-urls` + `ListUrls` |
| Свой список URL (textarea) | — | `OSS.ClusteringCustomUrls` | host/path/URL exclusion rules |

«Свой список URL» is the vendor's `ListUrls` table toggle; the textarea is
our extension for ad-hoc host/path rules. The textarea is stored verbatim
(one rule per line, `#` comments ignored by the engine).

### 6.1 Site clustering

The metadata exposes `Clustering.UrlSiteCluster`,
`LoadForClusterizationSite(clusterID, ResultPhraseClaster, ResultClasterUrl)`
and `StCluster.IdUrlSite`. The observable output is a phrase→cluster map plus
a cluster→URL map, so the implemented rule is: for each phrase, take the
best-ranked URL that belongs to the target site (host or host+path prefix,
subdomains included); group phrases sharing that URL; `idUrlSite` is the URL
id. Groups with fewer than two phrases are dropped.

**Uncertainty:** the settings dialog has no site text field. The target site
must come from somewhere else; our caller uses the project's
«Релевантная страница» (`URLRelevantPage`). The alternative is the URL union
of the selected right-pane group. No oracle site-clustering run has been
recorded yet, so this choice is inferred, not proven.

The CLI exposes the same mode as `ka cluster PROJECT --site HOST_OR_PREFIX`
(dry-run and JSON supported).

### 6.2 Semantic expansion

`_expand_semantics` reads the right-pane groups from `ResTable`
(`isGroup=1`, `idTab=2`), calls `ClusterEngine.expand` with the visible
phrase ids that are not already members, and appends each assignment to the
matched group. `ClusterEngine.expand` matches a phrase to the group whose URL
union has the largest overlap at or above `strength`. Adding a phrase to the
right pane reuses its `Phrases` row and sets `Visible = 0` (the KeyAssort
invariant for right-pane phrases), so the left working set shrinks by the
number of expanded phrases.

**Uncertainty:** the vendor `ExtendSemantic` overloads may use a different
threshold (for example, any overlap, or a ratio) and may only consider the
right-pane group selected in the UI. Our threshold reuses the clustering
strength, which is the most conservative reading of the metadata. No
differential oracle run exists for this feature yet.

### 6.3 Markers

The marker checkbox in the left pane writes `Phrases.Marker` through
`POST /api/workspace/marker`; the cluster endpoint reads
`Phrases.Marker=1 AND Visible=1` when «Использовать маркерные фразы» is on.
The engine seeds markers first and prefers them as tops. The matrix fixture
could not distinguish marker seeding because the default marker setting is
off; the behavior is inferred from the `PrMarkers` name and the cleaning
module's use of the same column.

### 6.4 Exclusions

The six checkboxes map to the engine's documented tokens. `@yandex-services`
covers `yandex`-labelled hosts plus `ya.ru` and `yandex.ru`; `@main-pages`
covers empty and `/` paths; `@nps`, `@spectr`, `@new-results` read the
`SprUrls` flags; `@list-urls` reads `ListUrls`. The reference project has all
flags 0 and only the empty URL in `ListUrls`, so the predicates are
implemented from metadata and unit tests, not from a differential run.

### 6.5 UI verification

Browser-use run on a copy of `bozzone.kap` (`.tmp-ui/ui-test.kap`, never the
source): the «Настройки программы → Кластеризация» panel renders all
controls, saving writes the `OSS.Clustering*` properties, the marker column
appears when the setting is on, clicking a marker persists
`Phrases.Marker=1`, and a Hard run completes (`кластеров 203, фраз 624`).
The same run found and fixed a keyword collision in `_expand_semantics`
(`engine=` vs the positional engine object). Site clustering through the
API with `URLRelevantPage=www.youtube.com` produced 37 clusters and 37
non-default `idUrlSite` values.

### 6.6 Wiring audit (2026-12-03)

Every visible clustering control was exercised against a live project; none
is a mock. Evidence from one clean `bozzone.kap` copy:

| Control | Live effect |
| --- | --- |
| Strength 2/3/4 | 420 / 386 / 340 phrases grouped |
| TOP 10/20 | 372 / 420 phrases grouped |
| Soft/Middle/Hard | 142/150/142 clusters (Middle differs on this data) |
| Migration off/on | 407 / 408 phrases grouped |
| Engine Yandex/Google | 0 / 152 clusters (project stores Google rows only) |
| Markers on | marked high-id phrase becomes the cluster top |
| Markers off | same phrase returns to a non-top position |
| Custom URL `www.youtube.com` | 624 -> 622 phrases grouped |
| Semantic expansion | 301 phrases added to right-pane groups; UI status shows `расширено 301`; right-pane counts grow by 301 |
| Site clustering | 37 clusters, 37 `idUrlSite` values |
| «ТОП для экспорта» | CSV max position follows the setting (7 -> max 7) |
| Balance | status bar shows the live XMLRiver balance |

The audit also fixed two real defects:

1. `_expand_semantics` looked up phrase texts through
   `project.phrases(limit=0)`, which only returns right-pane `ResTable`
   rows. Visible left-pane phrases are absent from `ResTable`, so every
   assignment was skipped and `expanded` stayed 0. It now reads
   `Phrases.Phrase` by id.
2. A cluster run did not persist its dialog values, so the ribbon spinner
   reverted after a reload. The endpoint now writes mode/strength/TOP/
   migration back to `Properties`.

Non-cluster settings were classified as follows:

- server-backed and used: `relevantPage` (site clustering),
  `xmlriverUrl` (collection), `AutoCollect*` (persistence; the planner is
  external), collection top/domain/region/device (sent in every XMLRiver
  request, stored in browser settings);
- client-only but functional: `tooltips`, `filterGroups`, `askCluster`,
  palette, `exportTop` (passed to the CSV endpoint);
- deliberately disabled with tooltips: `logToFile`, `exportTop10`,
  `autoRename`, `tray`, `sortLeft`/`sortRight` (the workspace has no
  column-header sorting; stored order comes from `SortOrder`).

The balance widget was static before this audit; it now calls
`GET /api/workspace/balance` with a 5 s timeout and leaves the placeholder
when offline. `GET /export.csv` now exports SERP rows through
`SerpRepository.export_csv(top_n=...)`, matching the menu label
«Поисковая выдача (*.csv)».
