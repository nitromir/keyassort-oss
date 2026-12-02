# TOP clustering and the site-frequency window

Deep-dive requested 2026-12-02. Evidence: vendor manual, live KeyAssort UI,
`bozzone.kap`, and the .NET metadata. No source changes.

## 1. TOP clustering: what the setting actually does

The vendor calls it «Кластелизовать по» / «Кластеризация по топам». It is not a
separate algorithm. It is the **SERP depth** fed into the same overlap engine:

1. Collection stores, for every phrase, the top `npp` URLs in `SprUrls`
   (`id_phrase`, `npp`, `id_url`, `SearchSystem`, flags). In the reference
   project: 13,900 phrases × 20 positions = 278,000 rows; `npp` is 1..20.
2. The clustering setting `TOP N` (3/5/10/15/20/30/50, default 10) filters
   `SprUrls.npp <= N`. If you collected TOP 20, you can re-cluster the same
   data at TOP 5/10/15/20 without re-collecting.
3. The engine builds a URL set per phrase from `SprUrls` + `UrlsAll`, applies
   the engine filter (`SearchSystem`), the TOP-N filter, exclusions
   (`nps`, `prSpectr`, `prNewRes`, URL/domain/section rules), then computes
   shared-URL overlap.
4. `strength` is the minimum number of shared URLs. Vendor defaults: hard 2,
   middle 3, soft 4.
5. Modes:
   - soft: transitive connectivity (A-B and B-C merge A and C);
   - middle: one central phrase, others join at `strength` overlap with it;
   - hard: every pair in the group must meet the shared-URL threshold.
6. Migration re-checks stronger links and can move a phrase to another group.
   Markers make selected phrases the group tops. «Кластеризация по сайту» adds
   the site's existing ranking pages as seeds/constraints.
7. «Сравнить топы» is a read-only diagnostic: 2–10 phrases, their tops
   side by side, color-coded overlaps.

## 2. What clustering writes to the database

Clustering writes the **left tree** only:

- `Clusters` rows: `Id`, `ParentID=0`, `Name` = AES-encrypted top phrase,
  `StrongClustering` = the strength used, `SortOrder`, `idTab=1`,
  `Visible`, `BackColor`, `Disabled`.
- `Phrases.Cluster` = cluster id for every grouped phrase.
- Phrases that found no links go to the sentinel cluster `Id=-1`
  («НЕ СГРУППИРОВАНО»).

It does **not** write `ResTable`. `ResTable` is the right pane (manual site
structure); the two trees are separate. Moving a cluster into the right pane
creates `ResTable` group/phrase rows, but that is a structure operation, not
the clusterer.

Reference measurements:

| Fact | Value |
| --- | --- |
| `Clusters` rows | 565 (564 real + sentinel -1) |
| `StrongClustering` distribution | 0: 1 (sentinel), 2: 221, 3: 343 |
| `Phrases.Cluster=-1` | 9,102 phrases |
| `Phrases.Cluster<>-1` | 4,787 phrases |
| `Clusters.PhraseID` | 0 in all sampled rows |
| `Clusters.ParentID` | 0 (flat) |
| `Clusters.Visible` | 0 for most, 1 for sentinel and a few |

Worked example: cluster `4479` «restaurant crm», `StrongClustering=2`, 9
phrases. Its top non-empty URL `https://crmindex.ru/for/horeca` appears for 6
of those phrases at positions 1 (5 phrases) and 3 (1 phrase). With
`npp<=10` the cluster's URL set is one list; with `npp<=20` additional URLs
appear (e.g. `restocrm.com`, `bonum-studio.com`, `sostav.ru`). That is the
TOP-N effect in practice.

## 3. The site-frequency window

There are two different read-only views; neither writes to the database.

### 3.1 «Топ тематики» (top thematic)

- Opens from the main toolbar.
- Aggregates `SprUrls` joined to `UrlsAll` by **host**, for the selected
  engine tab.
- Columns: `№`, `URL` (host/domain), `Упоминаний в ТОП` (rows/mentions),
  `Запросов в ТОП` (distinct phrases).
- Filters: only sites with **10 or more mentions**; empty hosts are excluded.
- The reference project's numbers match the screenshot exactly:
  `play.google.com` 7,272 mentions / 2,765 phrases; `www.youtube.com` 6,197 /
  4,518; `www.reddit.com` 3,998 / 3,277; `apps.apple.com` 2,944 / 1,122.
- Purpose: see the strongest competitors/niche leaders in the collected SERP
  data. The export's `ТОП тематики` sheet uses the same aggregate (domain +
  query count).

### 3.2 «ТОП выдачи по группе»

- Opens for a cluster/group; shows top URLs for that group's phrases.
- For a selected URL it lists the phrases that rank for it and the position in
  parentheses, e.g. `crm для ресторана (1)`, `crm software for restaurants (3)`.
- Filters: engine, TOP-N depth, exclusions; empty URLs are skipped.
- Purpose: validate a cluster, see which page would represent the group, and
  inspect phrase-level positions behind the aggregate.

### 3.3 «Сравнить топы»

- 2–10 selected phrases; shows each phrase's top with color-coded overlaps.
- Read-only; used to debug why phrases did or did not cluster.

## 4. How the data is reorganized

```
collection ──► SprUrls + UrlsAll          (SERP snapshot, read-only for views)
                     │
                     ├─ TOP-N filter (npp<=N) ──► clustering engine
                     │                              │
                     │                              ├─► Clusters (left tree)
                     │                              └─► Phrases.Cluster
                     │
                     ├─ host aggregate ──► «Топ тематики» window / export sheet
                     └─ URL aggregate  ──► «ТОП выдачи по группе» window

manual structure ──► ResTable (right tree)   [separate from clustering]
```

- The SERP snapshot is persistent; the frequency views are computed on demand.
- Clustering changes only `Clusters` and `Phrases.Cluster`.
- Structure changes only `ResTable`.
- Exports read all three; they do not mutate the project.

## 5. Engine mapping and caveats

- `SearchSystems` enum in the .NET assembly: **1 = Yandex, 2 = Google**.
  The reference project's 278,000 `SprUrls` rows are all `SearchSystem=2`
  (Google). Verified live on 2026-12-02 in KeyAssort 3.2.5: the Yandex tab is
  empty, and the Google tab shows the numbers above. Screenshot 20 appears to
  show Yandex selected while displaying Google data; that was a transient
  capture state, not a different mapping.
- `nps`, `prSpectr`, `prNewRes`, `Disabled` are all 0 in the reference project;
  they are exclusion flags used by the clustering settings.
- `UrlsAll` contains empty URL/host rows (30,452 mentions). The UI excludes
  them from top thematic; any reimplementation must do the same.
- `Clusters.Visible` is 0 for most clusters and 1 for the sentinel/few others;
  its exact UI meaning (expanded/hidden) is not proven. Treat it as UI state,
  not cluster membership.
- `Clusters.PhraseID` is 0 in this project; do not rely on it as the top
  phrase id. The top phrase is the decrypted `Name`.
- `SortOrder` is the cluster display order, not a 1..N sequence; the UI can
  re-sort by strength/size.

## 6. What a faithful reimplementation must do

1. Store SERP rows with phrase id, 1-based position, URL id, engine id and the
   exclusion flags; never lose the engine distinction.
2. Implement TOP-N as a filter on `npp`, not as a separate collection.
3. Write `Clusters`/`Phrases.Cluster` exactly as above, including the sentinel
   `-1`, strength in `StrongClustering`, and encrypted top phrase in `Name`.
4. Keep the right pane `ResTable` independent from the left cluster tree.
5. Compute top thematic by host with `mentions >= 10`, excluding empty URLs,
   and expose mentions + distinct phrases per engine.
6. Compute group top URLs by URL, with phrase-position pairs, filtered by
   engine and TOP-N.
7. Do not persist frequency aggregates; they are views over `SprUrls`.
