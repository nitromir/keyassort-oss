# Stack fit: Python + SQLite + FastAPI at KeyAssort data sizes

Status: audit deliverable D (see `docs/audit/PLAN.md`). Measurements taken
2026-12-02 on the machine described below. No core source was modified.

**Scope of this document.** It answers question 4 of the audit plan: is
Python + SQLite + FastAPI an adequate stack for the real data sizes the vendor
claims (500,000 queries), and where does it stop scaling? It measures the
operations the tool implements today: file operations, editing, import/export,
validation and language tools. It does **not** measure a clusterer, because
the tool does not have one yet; section 6 estimates the clustering stage
separately.

---

## 0. Verdict (short)

- **As written today, the stack is adequate for about 100,000 result phrases,
  not for 500,000.** At 500k the measured read paths take 15-37 s per
  operation, CSV export needs 58 s and 1.4 GB RSS, and the library import path
  runs at 4.4 rows/s because it is O(n²). A full 500k import would take
  roughly 16-32 hours.
- **The stack itself is not the limit.** Four concrete implementation
  problems account for almost all of the gap: three missing indexes on the
  import path, an unconditional language-count JOIN over every phrase, a
  non-streaming export that materialises every row as a `Phrase` object, and
  substring search that decrypts every row on every query. Each was measured
  with a fix; the fixes are listed in section 8.
- **With the P0 fixes, 500k is comfortable for this tool's scope**: import
  ~13k rows/s (~40 s for 500k), info/tree/groups ~1-2 s, export ~10-20 s with
  ~100 MB RSS, search milliseconds with an FTS5 sidecar. 1M remains feasible
  for batch operations; interactive read paths and XLSX export need the same
  fixes plus streaming.
- **Clustering is not comparable to the vendor claim.** The tokenisation +
  inverted index + candidate-pair stage is cheap (0.37-1.11 s for the real
  14,389-phrase project; estimated 3-8 s for 100k, 15-40 s for 500k). The
  unknown is similarity scoring and graph clustering; a vectorised
  numpy/scipy implementation should meet "a couple of minutes" for 100k, but
  that is an estimate, not a measurement.

---

## 1. What was measured

### 1.1 Environment

| Item | Value |
| --- | --- |
| OS | Windows 11 10.0.26300 (win32 10.0.26300 x64) |
| CPU | AMD64 Family 23 Model 96 Stepping 1 (Zen 2 class), 6 physical / 12 logical cores |
| RAM | 16,505,962,496 bytes total (15.4 GiB); 5,050,593,280 bytes available (4.7 GiB) during the runs |
| Disk | `D:` volume, 145 GiB free at the start; storage type not recorded |
| Python | 3.14.10 (tags/v3.14.10, MSC v.1944 64-bit) |
| SQLite (Python module) | 3.50.4, `journal_mode=delete`, page size 4096 |
| psutil | 7.2.1 |
| cryptography | 46.0.3 |
| openpyxl | 3.1.5 |
| FastAPI | 0.128.0 (not exercised in these benchmarks; only the library/CLI paths) |
| numpy / scipy | 2.3.5 / 1.17.0 (available; used only in the clustering estimate) |
| Working copy | `D:\Temp\ka-bench\` |

The 16 GB machine matters for the export numbers: the 1M CSV export peaked at
2.76 GB RSS, close to the 4.7 GB that was free. On an 8 GB machine the same
export would be at risk of swapping or failing.

### 1.2 Datasets

| Dataset | Result phrases (`ResTable`) | `Phrases` rows | Groups | Clusters | URLs / SERP rows | File size | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `bozzone.kap` (real) | 12,246 | 13,889 | 462 | 565 | 132,301 / 278,000 | 51,019,776 B (48.7 MiB) | Real KeyAssort 3.2.5 project, mixed languages, full SERP data |
| synthetic 100k | 100,000 | 110,000 | 500 | 21 | 0 / 0 | 61,243,392 B (58.4 MiB) | 10% extra clustered `Phrases`, no SERP rows |
| synthetic 500k | 500,000 | 550,000 | 2,500 | 21 | 0 / 0 | 307,765,248 B (293.5 MiB) | same |
| synthetic 1M | 1,000,000 | 1,100,000 | 5,000 | 21 | 0 / 0 | 608,669,696 B (580.5 MiB) | same |

The synthetic datasets are deliberately smaller on disk than a real project of
the same phrase count would be: they have no `SprUrls`/`UrlsAll` rows. The
real project has about 22.7 SERP rows per result phrase, so a real 500k
project with the same SERP density would be on the order of 2 GB, not 300 MB.
Bulk operations that touch `SprUrls` (delete/purge, vacuum, backup) would be
proportionally slower on real data than the numbers below suggest. The
measured hot queries do not touch `SprUrls` except the `stats` URL count.

Synthetic text is generated from a 2,000-token vocabulary with Zipf weights
(4-6 tokens per phrase). That is adequate for SQL, decryption and memory
costs, but it is not representative of real language detection or of real
clustering pair counts; the real-project numbers in section 6 are the
realistic ones for clustering.

### 1.3 Method

- `tools/bench_kap.py` runs every measured operation in a **fresh
  subprocess**, so peak RSS is not polluted by a previous operation. The
  reported `seconds` is the in-process operation time; `wall_seconds` (not
  shown in the tables) also includes interpreter startup and imports, about
  0.3-0.5 s per operation.
- Peak memory is sampled from the subprocess at 5 ms intervals with
  `psutil.Process().memory_info().rss`. `delta` is peak minus the RSS before
  the operation. For operations shorter than ~100 ms the sampler may miss the
  true peak; absolute peak RSS is also reported.
- Every operation has a timeout; the command has a global budget. No case in
  this report hit the timeout.
- The real project was copied to the temp directory before any write
  (`vacuum`, `import_csv`). The source was only read by the copy; the copy was
  opened read-only for read-only operations and read-write for import/vacuum.
- Synthetic datasets were seeded with raw SQL inside one transaction. That is
  the **seed** path, not the library import path; the library import path is
  measured separately and is the first bottleneck (section 5.1).
- The schema for synthetic datasets was copied verbatim from the real
  `bozzone.kap` (`sqlite_master` DDL, 20 tables and 16 explicit indexes), so
  the query plans are the real ones.

### 1.4 Exact commands

```bash
# environment
PYTHONPATH=src python -X utf8 tools/bench_kap.py env

# real project (read-only copy; 500-row CSV import; vacuum last)
PYTHONPATH=src python -X utf8 tools/bench_kap.py real \
  --kap ../vikna-apk/docs/keyword-research/bozzone.kap \
  --import-rows 500 --budget 180

# synthetic scaling (clean rebuild)
PYTHONPATH=src python -X utf8 tools/bench_kap.py synthetic \
  --sizes 100k,500k --budget 420 --force

# 1M (separate run because of the budget)
PYTHONPATH=src python -X utf8 tools/bench_kap.py synthetic \
  --sizes 1m --budget 480 --timeout 300

# import path and the index experiment
PYTHONPATH=src python -X utf8 tools/bench_kap.py import-scaling \
  --sizes 1k,2k,5k,10k

# query plans and index inventory
PYTHONPATH=src python -X utf8 tools/bench_kap.py plans \
  --kap D:/Temp/ka-bench/synthetic/synthetic-500000.kap

# clustering feasibility
PYTHONPATH=src python -X utf8 tools/bench_kap.py cluster \
  --sizes 10k,50k --min-shared 1
PYTHONPATH=src python -X utf8 tools/bench_kap.py cluster \
  --kap D:/Temp/ka-bench/real/bozzone.kap --max-df 200 --min-shared 1
```

The cache/index/streaming/FTS5 probes in section 5 were ad-hoc SQL and
Python against the same 500k dataset; the exact SQL is quoted with each
result. Raw JSON for every run is under `D:\Temp\ka-bench\` (see Appendix A).

---

## 2. Real project benchmark (`bozzone.kap`, 12,246 result phrases)

All operations were run on a copy. `rows` is result phrases for
info/stats/validate/export, groups for tree/groups, matches for search, and
rows added for import. `rows/s` is the corresponding throughput.

| Operation | Rows | Seconds | Rows/s | Peak RSS MB | Delta MB |
| --- | ---: | ---: | ---: | ---: | ---: |
| info (info + stats, as `ka info`) | 12,246 | 0.174 | 70,379 | 35.9 | 4.7 |
| stats | 12,246 | 0.151 | 81,099 | 36.4 | 5.1 |
| tree (results) | 462 groups | 0.092 | 5,022 groups/s | 34.8 | 3.6 |
| groups (all) | 462 groups | 0.097 | 4,763 groups/s | 35.3 | 4.2 |
| phrases page (limit 500) | 500 | 0.058 | 8,621 | 36.3 | 5.3 |
| search, first 100 (`crm`) | 100 | 0.010 | 10,000 | 33.1 | 1.9 |
| search, all matches (`crm`) | 3,436 | 0.550 | 6,247 | 45.3 | 14.2 |
| validate | 12,246 | 1.103 | 11,102 | 34.4 | 3.2 |
| `PRAGMA integrity_check` only | - | 1.045 | - | 33.8 | 2.8 |
| export CSV | 12,246 | 0.730 | 16,775 | 69.1 | 38.0 |
| export XLSX | 12,246 | 2.669 | 4,588 | 113.4 | 82.3 |
| import CSV (500 rows, new group) | 500 | 1.528 | 332 | 34.8 | 3.6 |
| vacuum (includes 48.7 MiB backup copy) | - | 0.642 | - | 36.5 | 5.4 |

Observations:

- At 12k phrases every file operation is sub-second except XLSX export
  (2.7 s) and a 500-row import (1.5 s). The real project is not a stress test
  for the stack.
- The 500-row import already shows the quadratic import path: 332 rows/s at
  13,889 `Phrases` rows. The same operation at 100k/500k is 22/4.4 rows/s
  (section 5.1).
- `search_all` returned 3,436 matches and scanned all 12,246 rows in 0.55 s
  (about 22k rows/s scanned). At 500k the same scan takes 37 s.
- XLSX export is 3.7x slower than CSV and uses 2.2x more memory at 12k; the
  gap grows with size (section 5.5).

---

## 3. Synthetic scaling (100k / 500k / 1M result phrases)

### 3.1 Results

All datasets were built with the real `.kap` schema. `import` is the library
`add_phrases` path (not the raw seed); the row count is bounded so the
quadratic path does not dominate the run. `search_all` is a rare-token
substring search over every phrase (`kw1400`); the scan rate is
`result_phrases / seconds`, shown in the notes.

| Dataset | Operation | Rows | Seconds | Rows/s | Peak RSS MB | Delta MB |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 100k | info | 100,000 | 2.091 | 47,824 | 38.0 | 7.0 |
| 100k | stats | 100,000 | 1.983 | 50,429 | 38.5 | 7.4 |
| 100k | tree | 500 groups | 1.764 | 283 groups/s | 36.4 | 5.1 |
| 100k | groups | 500 groups | 1.723 | 290 groups/s | 36.2 | 5.0 |
| 100k | phrases page (500) | 500 | 0.099 | 5,051 | 35.5 | 4.4 |
| 100k | search first 100 | 100 | 0.039 | 2,564 | 35.2 | 4.0 |
| 100k | search all (rare token) | 41 matches | 5.975 | 16,736 scan/s | 54.5 | 23.5 |
| 100k | validate | 100,000 | 0.954 | 104,822 | 36.1 | 4.9 |
| 100k | integrity_check only | - | 0.391 | - | 33.8 | 2.7 |
| 100k | export CSV | 100,000 | 9.546 | 10,476 | 315.0 | 284.0 |
| 100k | import (library) | 200 | 9.154 | 21.9 | 35.1 | 3.9 |
| 100k | vacuum | - | 0.674 | - | 36.3 | 5.2 |
| 500k | info | 500,000 | 16.267 | 30,737 | 41.7 | 10.5 |
| 500k | stats | 500,000 | 15.774 | 31,698 | 41.3 | 10.2 |
| 500k | tree | 2,500 groups | 14.535 | 172 groups/s | 39.2 | 8.1 |
| 500k | groups | 2,500 groups | 14.676 | 170 groups/s | 39.2 | 8.0 |
| 500k | phrases page (500) | 500 | 0.396 | 1,263 | 36.4 | 5.2 |
| 500k | search first 100 | 100 | 0.030 | 3,333 | 35.0 | 3.9 |
| 500k | search all (rare token) | 205 matches | 37.004 | 13,512 scan/s | 55.2 | 24.0 |
| 500k | validate | 500,000 | 7.108 | 70,343 | 38.4 | 7.3 |
| 500k | integrity_check only | - | 4.253 | - | 34.1 | 2.8 |
| 500k | export CSV | 500,000 | 57.903 | 8,635 | 1,402.0 | 1,371.0 |
| 500k | import (library) | 50 | 11.462 | 4.4 | 35.0 | 3.8 |
| 500k | vacuum | - | 3.584 | - | 37.0 | 5.7 |
| 1M | info | 1,000,000 | 37.113 | 26,945 | 45.0 | 13.8 |
| 1M | stats | 1,000,000 | 35.574 | 28,110 | 45.0 | 14.0 |
| 1M | tree | 5,000 groups | 39.634 | 126 groups/s | 42.9 | 11.8 |
| 1M | groups | 5,000 groups | 41.244 | 121 groups/s | 43.0 | 11.9 |
| 1M | phrases page (500) | 500 | 0.802 | 623 | 36.1 | 5.0 |
| 1M | search first 100 | 100 | 0.034 | 2,941 | 35.0 | 3.8 |
| 1M | search all (rare token) | 437 matches | 93.708 | 10,671 scan/s | 55.6 | 24.4 |
| 1M | validate | 1,000,000 | 15.570 | 64,226 | 38.4 | 7.3 |
| 1M | integrity_check only | - | 7.978 | - | 34.0 | 2.8 |
| 1M | export CSV | 1,000,000 | 120.174 | 8,321 | 2,760.4 | 2,729.3 |
| 1M | import (library) | 50 | 22.898 | 2.2 | 35.0 | 3.8 |
| 1M | vacuum | - | 7.985 | - | 36.8 | 5.7 |

Notes:

- The 100k/500k numbers are from a clean rebuild (`--force`) with the real
  schema. A previous run of the same 100k dataset measured 4.42 s for `info`;
  run-to-run variance on sub-5 s operations is up to 2x depending on OS cache
  and background load. The 1M run was a single run.
- `search_all` scans every `Phrases` row, decrypts it and builds a `Phrase`
  object, then filters in Python. The scan rate is 10.7k-16.7k rows/s.
  `search_first` stops after 100 matches, so it is fast even at 1M.
- `vacuum` includes `make_backup()`, which copies the whole file. The
  synthetic files are 58-580 MiB; a real 500k project with SERP data would be
  several times larger, and the backup copy would dominate.
- `import` row counts are bounded (200 at 100k, 50 at 500k/1M) to keep the
  run under budget; the per-row cost is the meaningful number and is shown in
  section 5.1.

### 3.2 Scaling analysis

Approximate scaling from 100k to 500k to 1M (same operation, same schema):

| Operation | 100k | 500k | 1M | Scaling |
| --- | ---: | ---: | ---: | --- |
| info | 2.09 s | 16.27 s | 37.11 s | ~linear in phrases, with a superlinear step at 500k |
| tree / groups | 1.72-1.76 s | 14.5-14.7 s | 39.6-41.2 s | same |
| search all (scan) | 5.98 s | 37.0 s | 93.7 s | ~linear (10.7k-16.7k rows/s) |
| export CSV | 9.55 s / 284 MB | 57.9 s / 1.37 GB | 120.2 s / 2.73 GB | ~linear in time; memory ~2.7 KB/row |
| validate | 0.95 s | 7.11 s | 15.57 s | sublinear after 500k; integrity_check is 4.25/7.98 s |
| import (library) | 45.8 ms/row | 229 ms/row | 458 ms/row | per-row cost linear in n -> O(n²) total |
| vacuum | 0.67 s | 3.58 s | 7.99 s | ~linear in file size |

The important non-linearity is import: the per-row cost doubles when the
dataset doubles, so importing N rows into an N-row project costs O(N²). The
read paths are linear in the number of phrases (with a large constant), which
means 500k is 5x the 100k time, not 25x.

Memory is the other non-linearity: CSV export grows at about 2.7 KB per row
because it materialises all rows and all `Phrase` objects. 1M export used
2.73 GB, which is 4.5x the 500k figure and close to the free RAM on this
machine. The memory figures in this table are delta RSS; absolute peaks are
in section 3.1.

---

## 4. Query plans, indexes, schema capacity

### 4.1 Index inventory

The real schema has 16 explicit indexes. The ones relevant to the library are:

| Table | Index | Columns |
| --- | --- | --- |
| `ResTable` | `idxParID` | `parentID` |
| `ResTable` | `idxPhraseID` | `phraseid` |
| `ResTable` | `idxTabResTable` | `idTab` |
| `Phrases` | `ind_cluster` | `cluster` |
| `Phrases` | `idxTabPhrases` | `idTab` |
| `Clusters` | `ind_parcluster` | `ParentID` |
| `Clusters` | `idxTabClusters` | `idTab` |
| `ParValueImp` | (implicit PK only) | `ID` |

There is **no** index on `Phrases(Phrase)`, no composite index on
`Phrases(Cluster, SortOrder)`, no composite index on
`ResTable(parentID, SortOrder)`, and no index starting with
`ResTable(isGroup, parentID)`.

### 4.2 Hot query plans (500k dataset, SQLite 3.50.4)

All plans were produced with `EXPLAIN QUERY PLAN` on the 500k dataset. The
full JSON is in `D:\Temp\ka-bench\plans\plans-synthetic-500000.json`.

| Query (library path) | Plan | Implication |
| --- | --- | --- |
| `SELECT count(*) FROM ResTable WHERE isGroup = 1/0` | `SCAN ResTable` | Full scan per count; 0.14 s at 500k, acceptable for a one-off |
| group rows (`_RESULT_GROUP_SQL`) | `SCAN ResTable USING INDEX idxParID` + `USE TEMP B-TREE FOR LAST 2 TERMS OF ORDER BY` | Scans all 500k rows to list 2,500 groups; composite `(parentID, SortOrder)` would allow ordered index scan |
| `_direct_phrase_counts` | `SCAN ResTable USING INDEX idxParID` | Full index scan; 0.30 s at 500k |
| `_group_language_counts` | `SEARCH r USING INDEX idxParID (parentID>?)` + PK lookups into `Phrases`/`ParValueImp` + `USE TEMP B-TREE FOR GROUP BY` | **12-15 s at 500k**; index-order scan causes random row fetches; the `Phrases` join is redundant |
| `_language_totals` | `SCAN r` + PK lookups + temp b-tree | 0.56 s at 500k; SQLite chose a full table scan here, which is 20x faster than the index-order plan above |
| `phrase_page` (`LIMIT 500`) | `SCAN r` + temp b-tree for `ORDER BY` | Scans all rows to return 500; 0.40 s at 500k, 0.80 s at 1M |
| `phrase_scan` (no filter) | `SCAN r USING INDEX idxParID` + temp b-tree | Full scan; 43 s at 500k for 500k `Phrase` objects |
| `_ensure_phrase` lookup | `SCAN Phrases` | **Full table scan per inserted phrase**; the import bottleneck |
| `_next_phrase_store_sort` | `SEARCH Phrases USING INDEX ind_cluster (Cluster=?)` | Scans every `Cluster=-1` row to compute `MAX(SortOrder)`; O(n) per insert |
| `_next_phrase_sort` | `SEARCH ResTable USING INDEX idxParID (parentID=?)` | Scans the target group to compute `MAX(SortOrder)`; O(group) per insert |
| `validate_visible_mismatch` | `SCAN p` + `LIST SUBQUERY 1 SCAN ResTable` + `LIST SUBQUERY 2 SCAN ResTable` + bloom filters | Two full `ResTable` scans per validate |
| `validate_dangling_parents` | `SCAN r USING COVERING INDEX idxParID` + correlated PK lookup | O(n) index lookups; fine |
| `validate_orphan_phrases` | `SCAN p USING COVERING INDEX ind_cluster` + `SEARCH r USING COVERING INDEX idxPhraseID` | O(n) index lookups; fine |
| `validate_missing_metadata` | `SCAN p USING COVERING INDEX ind_cluster` + PK lookup | O(n) index lookups; fine |
| `release_referenced` / `purge_restable` | `SEARCH ResTable USING INDEX idxPhraseID (PhraseID=?)` | Uses the existing index; fine |

### 4.3 Missing indexes and their measured impact

The three indexes below were added to a copy of the 500k dataset. They are
ordinary SQLite indexes and do not change any data; the `.kap` file remains
readable by KeyAssort in principle, but the compatibility audit should verify
that the vendor app tolerates extra indexes before they are written into
production files.

```sql
CREATE INDEX bench_ix_phrase ON Phrases(Phrase);
CREATE INDEX bench_ix_cluster_sort ON Phrases(Cluster, SortOrder);
CREATE INDEX bench_ix_parent_sort ON ResTable(parentID, SortOrder);
```

Measured effect on the library import path (same data, same code, only the
indexes added):

| Seed phrases | Baseline rows/s | With indexes rows/s | Speedup |
| ---: | ---: | ---: | ---: |
| 1,000 | 1,378 | 10,339 | 7.5x |
| 2,000 | 813 | 12,172 | 15x |
| 5,000 | 313 | 11,974 | 38x |
| 10,000 | 131 | 15,067 | 115x |
| 100,000 (1,000 requested, 800 added) | 19.4 | 13,863 (9,800 added) | 714x |
| 500,000 (50 requested) | 4.4 | 13,112 (9,950 added) | ~2,980x |

The indexed rate is essentially constant (12-15k rows/s) from 1k to 500k,
which is what a linear import should look like. The baseline rate falls as
1/n, which is the signature of the O(n²) path.

### 4.4 Schema capacity

SQLite itself is not a constraint at these sizes. The 1M synthetic file is
609 MB and validates `ok`; page counts are 74k at 500k and ~149k at 1M;
rowids are 64-bit and the `INTEGER PRIMARY KEY` columns have ample headroom.
The schema supports 500k+ phrases without changes. The problems are query
shape and the encrypted-text design, not table capacity.

One structural limit is worth stating: because `Phrases.Phrase`,
`ResTable.Phrase` and `ParValueImp.Phrase` are AES ciphertext, SQLite cannot
index or search the plaintext. Equality lookup can use an index on the
ciphertext (deterministic encryption makes equal plaintexts equal
ciphertexts), but substring search cannot. That is why global search is a
full decrypt scan today and why FTS5 or an in-memory cache is the right
answer.

---

## 5. Bottlenecks and measured fixes

### 5.1 Import path: the first and worst bottleneck

`KapProject.add_phrases()` calls `_ensure_phrase()` for every phrase. That
method runs `SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1` with no index on
`Phrases(Phrase)`, so it scans the whole `Phrases` table for every inserted
row. It also calls `_next_phrase_store_sort()` (`MAX(SortOrder)` over all
`Cluster=-1` rows) and `_next_phrase_sort()` (`MAX(SortOrder)` over the
target group) for every row. All three are O(n) per row, so the import is
O(n²).

Measured per-row cost of the library import (baseline schema):

| Dataset size | Imported rows | Seconds | ms/row | rows/s |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1,000 | 0.729 | 0.73 | 1,378 |
| 2,000 | 2,000 | 2.467 | 1.23 | 813 |
| 5,000 | 5,000 | 15.989 | 3.20 | 313 |
| 10,000 | 10,000 | 76.414 | 7.64 | 131 |
| 100,000 | 200 | 9.154 | 45.8 | 21.9 |
| 500,000 | 50 | 11.462 | 229.2 | 4.4 |
| 1,000,000 | 50 | 22.898 | 458.0 | 2.2 |

The per-row cost is linear in the dataset size from 100k upward (45.8 ->
229 -> 458 ms for 100k -> 500k -> 1M). Extrapolated full imports:

| Target | As-is (baseline schema) | With the three indexes |
| ---: | ---: | ---: |
| 100,000 | ~40-75 min | ~7 s |
| 500,000 | ~16-32 h | ~38 s |
| 1,000,000 | ~64-127 h | ~80 s |

The ranges use the measured per-row cost at the final size as an upper bound
and half of it as a lower bound (average table size during a full import).
The index estimate uses the measured 13.1-13.9k rows/s. This is the single
most important finding in the report: the current import path cannot
realistically ingest a 500k project, while the storage layer easily can.

Additional import costs not included above: `add_phrases()` first loads all
existing phrases of the target group into a Python set and decrypts them
(cheap for a leaf group, expensive if the target group holds 100k rows), and
the whole import runs in one transaction (good for durability, but it means a
failure rolls back everything).

### 5.2 Group and language aggregation: 15 s at 500k

`stats()`, `tree()`, `groups()` and every `_group_models()` call
unconditionally run `_group_language_counts()`:

```sql
SELECT r.parentID, v.P_S3, count(*)
FROM ResTable r
JOIN Phrases p ON p.Id = r.PhraseID
LEFT JOIN ParValueImp v ON v.ID = p.Id
WHERE r.isGroup = 0 AND r.parentID > 0
GROUP BY r.parentID, v.P_S3
```

At 500k this query alone takes 12.6-15.0 s. The `JOIN Phrases` is redundant
(`r.PhraseID` already points at `Phrases.Id`), and the `parentID > 0` filter
makes SQLite use `idxParID` in index order, which turns the scan into random
row fetches. Measured variants on the same 500k dataset:

| Variant | Seconds |
| --- | ---: |
| Baseline (default 2 MB cache) | 11.6-12.6 |
| `PRAGMA cache_size=-262144` (256 MB) | 2.31 |
| `PRAGMA cache_size=-1048576` (1 GB) | 2.26 |
| `SELECT ... FROM ResTable r NOT INDEXED ...` (force table scan) | 0.69 |
| Covering index `ResTable(parentID, isGroup, PhraseID)` | 9.33 |
| Covering index + 256 MB cache | 1.47 |
| Remove the `Phrases` join + 256 MB cache | 1.01 |
| Remove the `Phrases` join + covering index | 0.83 |

The best single change is to stop using `idxParID` for this aggregation
(`NOT INDEXED` or a covering index that makes the index scan cheap): 11.6 s
-> 0.69 s, a 17x improvement. A 256 MB cache alone gives 5x. Removing the
redundant join gives another ~20%. In the library this is a code change, not
a schema change: make language counts lazy (only when a caller asks for
`Group.language` or the language tools run), or rewrite the query.

`stats()` (and therefore the CLI `info` command, which calls `info()` and
`stats()`) also calls `groups()` just to count groups. A direct
`SELECT count(*) ... GROUP BY parentID` is 0.3 s at 500k; the language JOIN is
the rest. `info()` itself does not call `groups()`, but it does call
`_language_totals()` (0.56 s at 500k), which is a separate full scan.

### 5.3 Global search: 37 s at 500k, 94 s at 1M

`phrases(search=...)` streams every row, decrypts the ciphertext and filters
in Python. The measured scan rate is 10.7k-16.7k rows/s. At 500k a rare-token
search takes 37 s; at 1M, 94 s. A common token with `limit=100` returns in
0.03 s because the loop stops early, but a rare token (or a user who pages
past the first matches) pays the full scan.

Measured alternatives on the same 500k dataset:

| Approach | Build / warm-up | Query | Memory | Notes |
| --- | ---: | ---: | ---: | --- |
| Current full scan (default cache) | - | 39.8 s | 24 MB delta | 500k result phrases (550k `Phrases` total) |
| Current full scan + 256 MB cache | - | 28.4 s | 306 MB delta | 1.4x faster, more memory |
| Decrypt all into a Python list | 7.65 s | 0.07 s per substring search | ~258 MB peak | 550k texts; good for a long-running web process |
| FTS5 sidecar (`CREATE VIRTUAL TABLE ... fts5(phrase)`) | 2.35 s + 7.65 s decrypt | <0.01 s (`MATCH`) | 38.6 MB on disk | FTS5 is compiled into the bundled SQLite 3.50.4 |

The FTS5 sidecar is the strongest option: a 39 MB index for 550k phrases,
built in ~10 s including decryption, and millisecond queries. It can live in
a separate SQLite file next to the `.kap`, so the vendor file is untouched;
it must be rebuilt or updated on writes. The in-memory cache is simpler and
gives 0.07 s searches after a 7.65 s warm-up, which is fine for the FastAPI
process but not for one-shot CLI calls.

### 5.4 CSV export: 58 s and 1.4 GB at 500k

`export_csv()` calls `_group_models()` (the 15 s language aggregation) and
`phrases(limit=0)`, which does `fetchall()` and builds a `Phrase` object with
a 30-column parameter dict for every row. The result is a list of 500k
objects, then a CSV write. At 1M the peak was 2.76 GB.

Measured variants on the same 500k dataset:

| Approach | Rows | Seconds | Peak RSS MB | Delta MB |
| --- | ---: | ---: | ---: | ---: |
| Library `export_csv` (default cache) | 500,050 | 60.6 | 1,397.7 | 1,370.2 |
| Library `export_csv` + 256 MB cache | 500,050 | 35.4 | 1,680.5 | 1,653.2 |
| Streaming raw export (cursor -> CSV, decrypt per row) + 256 MB cache | 550,050 | 10.1 | 109.9 | 82.6 |

The streaming export is 6x faster and 16x smaller in memory, even though it
wrote more rows (all `Phrases`, not just `ResTable`). It skips the group model
and the `Phrase` object construction. A production implementation should
stream `ResTable` rows joined to group names and write CSV/XLSX incrementally;
for XLSX, use openpyxl's write-only mode or generate CSV and convert.

### 5.5 XLSX export: 25.7 s and 530 MB at 100k

XLSX was measured on the real project (12,246 rows: 2.67 s, 82.3 MB delta)
and on the synthetic 100k dataset (100,200 rows: 25.65 s, 530.1 MB peak,
499.0 MB delta, 6.67 MB output). That is about 3.9k rows/s and ~5 KB/row of
memory, because openpyxl keeps the workbook in memory. Extrapolating to
500k: ~128 s and ~2.6 GB; 1M: ~256 s and ~5.2 GB, which would not fit in the
4.7 GB that was free on this machine. XLSX is fine for the 12k real project
and for 100k with headroom, but it is not a 500k/1M format in this
implementation.

### 5.6 Validation: 7-16 s at 500k-1M

`validate()` is O(n) with several full passes: `PRAGMA integrity_check`
(4.25 s at 500k, 7.98 s at 1M), a `ResTable` scan for dangling parents, a
`ResTable` scan for invalid phrase ids, `validate_visible_mismatch` with two
`ResTable` list subqueries, and three `Phrases` scans for orphans, missing
metadata and dangling clusters. The total is 7.1 s at 500k and 15.6 s at 1M.
This is acceptable for a maintenance command, but it is not something to run
on every page load. The `integrity_check` alone is more than half the cost;
a "quick validate" mode could skip it or run it only on demand.

### 5.7 Pagination: 0.4-0.8 s per page at 500k-1M

`phrases(limit=500)` without a group filter uses `SCAN r` plus a temp b-tree
for `ORDER BY r.parentID, r.SortOrder, r.id`, so every page scans and sorts
all rows. The measured 0.40 s at 500k and 0.80 s at 1M is tolerable for a
single page, but it means the cost does not drop with `LIMIT`. The composite
index `ResTable(parentID, SortOrder)` (plus the implicit rowid) would let
SQLite return the first 500 rows in index order and stop. The same index
helps `_RESULT_GROUP_SQL` and `_next_phrase_sort`.

---

## 6. Clustering feasibility (estimate, not an implementation)

The tool does not cluster. The vendor claims 100,000 queries clustered in
"a couple of minutes"; that number cannot be compared directly with the file
operations above. To estimate whether Python could meet it, the benchmark
implements only the first stage of a clusterer:

1. load and decrypt phrases;
2. tokenise (lowercase, letters/digits, stopwords removed);
3. build an inverted index token -> phrase ids;
4. generate candidate pairs by shared tokens, with a document-frequency cap
   (`max_df`) and a minimum shared-token count (`min_shared`).

It does not compute similarity, build a graph or assign clusters.

### 6.1 Measured candidate-generation cost

Real project (`bozzone.kap`, 14,389 `Phrases` rows, 4,205 unique tokens,
41,326 token occurrences):

| max_df | min_shared | Candidate pairs | Load s | Tokenise s | Index s | Candidates s | Total s | Peak MB | Est. pair set MB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 200 | 1 | 363,242 | 0.18 | 0.03 | 0.01 | 0.15 | 0.37 | 43.5 | 24.9 |
| 200 | 2 | 28,122 | 0.19 | 0.04 | 0.01 | 0.14 | 0.38 | 43.3 | 1.9 |
| 1,000 | 1 | 3,064,579 | 0.18 | 0.03 | 0.01 | 0.90 | 1.11 | 43.7 | 210.4 |
| 1,000 | 2 | 681,571 | 0.17 | 0.03 | 0.01 | 0.75 | 0.96 | 43.5 | 46.8 |

Synthetic datasets (2,000-token vocabulary, so pair counts are not
representative of real text; they show the scaling shape):

| Dataset | max_df | min_shared | Candidate pairs | Total s | Peak MB |
| --- | ---: | ---: | ---: | ---: | ---: |
| synthetic 10k | 200 | 1 | 610,071 | 0.41 | 41.2 |
| synthetic 50k | 200 | 1 | 2,744,208 | 2.31 | 75.0 |
| synthetic 10k | 200 | 2 | 5,169 | 0.32 | 41.1 |
| synthetic 50k | 200 | 2 | 6,595 | 1.65 | 74.3 |

### 6.2 Extrapolation to 100k and 500k

The candidate stage scales roughly linearly with phrase count for a fixed
token distribution and `max_df`. From the real 14,389-phrase measurement:

| Target | max_df=200, min_shared=1 | max_df=200, min_shared=2 | max_df=1000, min_shared=1 |
| ---: | ---: | ---: | ---: |
| 100k | ~2.6 s, ~2.5M pairs | ~2.6 s, ~0.2M pairs | ~7.7 s, ~21M pairs |
| 500k | ~13 s, ~12.6M pairs | ~13 s, ~1M pairs | ~39 s, ~106M pairs |

These are estimates: real vocabulary and token-frequency distributions change
the pair counts substantially (the real project's 4,205 unique tokens and
Zipf-like distribution are not the same as the synthetic 2,000-token
vocabulary). The important conclusions are:

- The tokenisation/inverted-index/candidate stage is cheap: seconds, not
  minutes, for 100k; tens of seconds for 500k.
- The memory for candidate pairs is the risk, not the CPU. 21M pairs as
  Python tuples is ~1.5 GB; as two int32 arrays it is ~170 MB. A real
  implementation should store pairs in numpy arrays, not a Python set.
- The downstream similarity scoring and graph clustering are not measured.
  A vectorised numpy/scipy implementation (sparse TF-IDF/cosine matrix,
  threshold, `scipy.sparse.csgraph.connected_components`) on a few million
  candidate pairs is a seconds-to-low-minutes operation on this hardware. A
  pure-Python pairwise loop over 20M pairs would be tens of seconds to
  minutes and should be avoided.

**Clustering verdict (estimate):** Python is adequate for 100k clustering in
"a couple of minutes" if the pair generation is blocked (`max_df`/`min_shared`)
and the similarity/graph stages are vectorised. 500k is feasible in a few
minutes with the same design and numpy arrays; a C#/Rust extension is not
required at 100k, and is optional at 500k+.

---

## 7. Vendor claims: what is comparable and what is not

The vendor claims, as recorded in the audit brief:

1. KeyAssort was tested on 500,000 queries.
2. It clusters 100,000 queries in "a couple of minutes".

| Claim | Comparable to our measurements? | Evidence |
| --- | --- | --- |
| 500,000 queries tested | Partly. The storage layer handles 500k rows; the vendor's engine is C# and is not measured here. | Synthetic 500k: validate `ok`, 308 MB file, 16 s info, 37 s search, 58 s export, 4.4 rows/s import. The file layer is fine; the current Python read/import paths are not interactive at 500k. |
| 100,000 clustered in a couple of minutes | **No.** Our tool does not cluster. Only the candidate-generation stage is measured. | Real 14,389 phrases: 0.37-1.11 s for tokenise+index+candidates. Estimated 2.6-7.7 s for 100k. Similarity/graph stages are not implemented. |
| File operations (open, edit, import, export, validate) | Yes. These are the operations the tool implements. | Real 12k: all sub-second except XLSX (2.7 s) and a 500-row import (1.5 s). Synthetic 500k: 15-58 s for the current read/export paths, fixable to ~1-20 s. |

So the vendor's 500k claim is plausible for the vendor's own engine, and the
SQLite container demonstrably holds 500k+ rows. It is **not** evidence that
the current Python implementation is interactive at 500k; that depends on the
fixes in section 8.

---

## 8. Recommendations

Priority order is by measured impact on the 500k target. Each item states
what was measured and what remains to be verified.

### P0: required for 500k

1. **Add the three import indexes (or an equivalent import fast path).**
   ```sql
   CREATE INDEX ix_phrases_phrase ON Phrases(Phrase);
   CREATE INDEX ix_phrases_cluster_sort ON Phrases(Cluster, SortOrder);
   CREATE INDEX ix_res_parent_sort ON ResTable(parentID, SortOrder);
   ```
   Measured: 131 -> 15,067 rows/s at 10k; 19.4 -> 13,863 rows/s at 100k;
   4.4 -> 13,112 rows/s at 500k. A full 500k import drops from ~16-32 hours
   to ~38 s. Cost: larger file and slower single-row inserts; the indexes are
   ordinary SQLite objects, but the compatibility audit must confirm that
   KeyAssort 3.2.5 opens a `.kap` with extra indexes and keeps them (or that
   dropping them after import is acceptable). If extra indexes in the vendor
   file are not acceptable, create them at the start of the import
   transaction and drop them at the end, or import through a temporary
   sidecar database and copy rows in.
   Also consider replacing the per-row `MAX(SortOrder)` queries with a
   precomputed counter (the import knows how many rows it is adding), which
   removes the need for the two `MAX` indexes.

2. **Make language counts lazy and fix the aggregation query.**
   `_group_language_counts()` is called by `stats()`, `tree()`, `groups()`
   and `_group_models()` (and therefore by the CLI `info` command through
   `stats()`) even when the caller does not need `Group.language`. Measured:
   12.6-15.0 s at 500k, and it is the dominant cost of
   `info`/`stats`/`tree`/`groups` (16.3/15.8/14.5/14.7 s).
   - Only compute it when a language field is requested (CLI `groups
     --language`, `split-lang`, `lang-groups`, or the web UI when it shows
     language).
   - Remove the redundant `JOIN Phrases p ON p.Id = r.PhraseID`; join
     `ParValueImp` directly on `r.PhraseID`.
   - Force a table scan (`FROM ResTable r NOT INDEXED`) or add a covering
     index; measured 11.6 s -> 0.69 s with `NOT INDEXED`.
   - For repeated calls in the FastAPI process, cache the result keyed by a
     project version/mtime.

3. **Stream exports; do not materialise `Phrase` objects.**
   Measured: 60.6 s / 1.37 GB -> 10.1 s / 83 MB for 550k rows with a raw
   cursor-to-CSV loop. A streaming export should also avoid
   `_group_models()` (another ~15 s at 500k); join group names in SQL or
   build a small group-id -> path map once (2,500 groups is cheap).
   For XLSX, use openpyxl's write-only mode or write CSV for large exports;
   the current in-memory workbook is ~5 KB/row (530 MB at 100k, ~2.6 GB at
   500k, ~5.2 GB at 1M).

4. **Add a plaintext search index.**
   The current full-scan search is 37 s at 500k and 94 s at 1M. Options:
   - FTS5 sidecar database (measured: 38.6 MB, 2.35 s build for 550k
     phrases, sub-10 ms `MATCH` queries). Keep it in a separate file so the
     `.kap` is untouched; rebuild/update on writes.
   - In-memory decrypted cache (measured: 7.65 s warm-up, 0.07 s per
     substring search, ~258 MB for 550k phrases). Good for a long-running
     FastAPI process, not for one-shot CLI calls.
   - If neither is acceptable, at least cache decrypted text per group and
     reuse it across paginated searches.

### P1: tuning and operational

5. **Tune SQLite for bulk work.** `PRAGMA cache_size=-262144` (256 MB) gave
   5x on the language aggregation, 1.7x on export and 1.4x on the full scan.
   It increases RSS; use it for batch/CLI operations and keep a smaller cache
   for concurrent web requests. `PRAGMA synchronous=NORMAL` during bulk
   import is a common trade-off (not measured here); `PRAGMA optimize` /
   `ANALYZE` after large changes may improve plans.
6. **Batch imports in one transaction** (already done) and avoid per-row
   `MAX`/lookup queries. If a full import is a first-class use case, consider
   a staging table and a single `INSERT ... SELECT` with `ROW_NUMBER()` for
   `SortOrder`, which turns the whole import into a few set-based statements.
7. **Keep `journal_mode=DELETE` for `.kap` files.** The vendor file uses
   `journal_mode=delete` and ships as a single file; WAL would add
   `-wal`/`-shm` siblings, which is best avoided for `.kap` files. Use WAL
   only for sidecar indexes (FTS5) where the vendor is not involved.
8. **Index `ResTable(parentID, SortOrder)`** for pagination and group
   listing; it turns the current full scan + sort into an ordered index scan
   with early `LIMIT`. Measured pagination is 0.40 s at 500k and 0.80 s at
   1M without it; with the index it should be milliseconds. This index is
   also one of the three import indexes.
9. **Consider a "quick validate" mode** that skips `PRAGMA integrity_check`
   (4.25 s at 500k, 7.98 s at 1M) and runs it only on demand or on a
   schedule.

### P2: architecture, only if 1M+ or multi-user becomes a target

10. **FastAPI caching.** The web UI calls `_tree()` (and therefore
    `tree()`/`groups()`) on several routes. At 500k those are 14-16 s today
    (1-2 s after the P0 fixes). Cache the group tree, language counts and
    stats in the app with an mtime/version key; invalidate on writes. This is
    the difference between a usable and an unusable dashboard.
11. **DuckDB/Postgres** are not needed for the current single-user,
    single-file scope. They become relevant if the tool needs concurrent
    writers, analytical queries over SERP rows, or 10M+ phrases. A sidecar
    DuckDB/Parquet export of decrypted phrases + metadata would make
    clustering and analytics much faster without touching the `.kap` format.
12. **Clustering engine.** Implement it as a separate stage, not inside the
    SQLite query path: decrypt/load, tokenise, block with `max_df`/
    `min_shared`, store candidate pairs in numpy arrays, score with
    sparse TF-IDF/cosine, and use `scipy.sparse.csgraph` for connected
    components. Do not use a Python `set` of tuples for tens of millions of
    pairs. A C#/Rust extension is optional at 500k and unnecessary at 100k.

---

## 9. Final verdict

**Is Python + SQLite + FastAPI suitable for 500k phrases for this tool's
scope?**

- **Storage and file operations: yes.** SQLite holds 500k-1M phrases without
  difficulty; the 1M synthetic file validates `ok`; the `.kap` schema needs no
  changes for capacity.
- **Current implementation at 500k: no, not interactive.** `info`/`tree`/
  `groups` take 15-16 s, global search 37 s, CSV export 58 s and 1.4 GB, and
  the import path is 4.4 rows/s (O(n²)). At 100k the same operations are
  2 s / 6 s / 10 s / 22 rows/s, which is usable for a desktop tool but still
  not snappy.
- **After the P0 fixes: yes for this tool's scope.** Import becomes
  ~13k rows/s (a 500k import in ~40 s), group/info operations ~1-2 s, export
  ~10-20 s with ~100 MB, and search milliseconds with an FTS5 sidecar. The
  fixes are implementation changes (indexes, lazy language counts, streaming,
  a plaintext index), not a stack replacement.
- **At 1M: batch operations are feasible, interactive read paths need the
  same fixes, and XLSX export should be replaced by streaming CSV or
  write-only XLSX.** The 1M CSV export already used 2.73 GB, so memory is the
  first thing to fix on smaller machines.
- **Clustering: Python is adequate for 100k with vectorised numpy/scipy; 500k
  is feasible but needs blocked candidate generation and array-based pair
  storage.** The vendor's "couple of minutes for 100k" is plausible for a
  properly vectorised Python implementation, but this audit did not measure a
  full clusterer, so the claim should be re-tested once one exists.

The stack is not the bottleneck. The measured bottlenecks are the import
query shape, an unconditional aggregation, a non-streaming export and a
full-scan search. Fix those four and 500k is within reach on this class of
hardware.

---

## Appendix A: raw results

All JSON files are under `D:\Temp\ka-bench\` (temp data, not committed):

| Path | Content |
| --- | --- |
| `real\real-bench.json` | real project, all operations |
| `synthetic\synthetic-bench-100000-500000.json` | 100k/500k clean run |
| `synthetic\synthetic-bench-1000000.json` | 1M run |
| `import-scaling\import-scaling.json` | 1k/2k/5k/10k baseline vs indexed import |
| `plans\plans-synthetic-10000.json` | query plans, 10k |
| `plans\plans-synthetic-500000.json` | query plans, 500k |
| `cluster\cluster-bench-real-minshared1-maxdf200.json` | real clustering, max_df 200, min_shared 1 |
| `cluster\cluster-bench-real-minshared1-maxdf1000.json` | real clustering, max_df 1000, min_shared 1 |
| `cluster\cluster-bench-real-minshared2-maxdf200.json` | real clustering, max_df 200, min_shared 2 |
| `cluster\cluster-bench-real-minshared2-maxdf1000.json` | real clustering, max_df 1000, min_shared 2 |
| `cluster\cluster-bench-synthetic-minshared1-maxdf200.json` | synthetic 10k/50k clustering |
| `probe-xlsx-100k.json` | XLSX export at 100k |
| `probe_export.py` | ad-hoc cache/streaming/FTS5 probe script |

Ad-hoc probe SQL (500k dataset, read-only copy, same interpreter):

```sql
-- language aggregation variants
SELECT r.parentID, v.P_S3, count(*)
FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID
LEFT JOIN ParValueImp v ON v.ID = p.Id
WHERE r.isGroup = 0 AND r.parentID > 0
GROUP BY r.parentID, v.P_S3;

SELECT r.parentID, v.P_S3, count(*)
FROM ResTable r NOT INDEXED LEFT JOIN ParValueImp v ON v.ID = r.PhraseID
WHERE r.isGroup = 0 AND r.parentID > 0
GROUP BY r.parentID, v.P_S3;
```

FTS5 probe:

```sql
CREATE VIRTUAL TABLE phrases USING fts5(phrase);
INSERT INTO phrases(phrase) VALUES (?);  -- one row per decrypted phrase
SELECT count(*) FROM phrases WHERE phrases MATCH 'kw1400';
```

## Appendix B: synthetic dataset definition

`tools/bench_kap.py synthetic` builds a project with:

- the DDL copied verbatim from `bozzone.kap` (20 tables, 16 explicit
  indexes);
- `Properties.VersionProjectDB = 16`, two `Tabs` rows;
- a group tree of 3 language categories, 24 topic groups and the remaining
  leaf groups (473 leaves / 500 groups at 100k, 2,500 groups at 500k, 5,000
  at 1M);
- `n` result phrases in `ResTable`, distributed round-robin across leaves,
  with `SortOrder` contiguous per group and `PhraseID` pointing at `Phrases`;
- `0.10 n` additional clustered `Phrases` rows with `Cluster` 1-20 and no
  `ResTable` row (mirrors the real 13,889/12,246 ratio);
- `ParValueImp` rows with `P_S1` intent, `P_S2` region, `P_S3` language,
  `P_S4` topic and `P_N1` volume;
- phrase text from a 2,000-token vocabulary with Zipf weights, 4-6 tokens per
  phrase;
- no `SprUrls`/`UrlsAll` rows.

The seed uses raw SQL in one transaction (`executemany`, 5,000 rows per
batch); seed throughput was 33.4k rows/s at 100k and 25.8k rows/s at 500k.
The seed path is intentionally separate from the library import path so the
quadratic import does not make dataset creation impractical.

## Appendix C: limitations

- The real project is 12,246 result phrases, not 500k. The 500k/1M numbers
  are synthetic. The synthetic text is not linguistically realistic; the
  real-project results in section 2 and section 6 are the reality check.
- The synthetic datasets have no SERP rows. Real 500k projects with SERP data
  will be larger on disk and slower for delete/purge/vacuum/backup; the hot
  read queries measured here do not scan `SprUrls`, so their timings should
  hold, but file-size-dependent operations will not.
- Operations were measured on a warm OS page cache after a fresh build; the
  first run on a cold cache can be slower (observed up to 2x on the 100k
  `info` op). The 1M run was a single run and has no variance estimate.
- Peak RSS is sampled at 5 ms; very short operations may under-report the
  true peak. The 1M export peak of 2.76 GB was close to the free memory and
  could be higher on a machine with more free RAM (the allocator may reuse
  freed pages differently).
- The FastAPI layer was not exercised; the measurements are library/CLI
  paths. A web request adds JSON serialisation and, if the app calls
  `tree()`/`groups()` per request (as `_tree()` does), repeats the 14-16 s
  aggregation at 500k.
- The clustering estimate covers tokenisation, indexing and candidate pairs
  only. Similarity scoring, graph construction and connected components were
  not implemented or measured.
- The import index experiment adds indexes to a copy of the vendor schema. It
  was not verified against KeyAssort 3.2.5 itself; the compatibility audit
  should confirm that extra indexes are tolerated (or that they can be
  created and dropped inside the import transaction).
