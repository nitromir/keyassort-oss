# The `.kap` project format

A `.kap` file is a **KeyAssort** keyword-research project. It is a plain
SQLite 3 database with two families of encrypted text columns. This document
describes the format as it exists in a real 51 MB project produced by
KeyAssort 3.2.5, so that an independent reader/writer can open, edit and
create such files.

Everything below was derived by inspecting the file read-only. Nothing was
written back to it.

| | |
|---|---|
| Reference file | `bozzone.kap` |
| Size / SHA-256 | 51,060,736 bytes / `0497d374ddadb9e79973daf775391f4cf349a25634f41cc381deb4e3b37780d8` |
| Produced by | KeyAssort 3.2.5 (`Log.Version`), `Properties.VersionProjectDB = 16` |
| Container | SQLite 3, page size 4096, UTF-8, `journal_mode=delete`, `user_version=0`, `application_id=0`, schema version 41 |
| Objects | 20 tables, 16 explicit indexes, 1 implicit PK index, 0 views, 0 triggers |
| Machine-readable map | [`schema.json`](schema.json) |
| Verbatim DDL | [`schema.sql`](schema.sql) |

Related documents: [`architecture.md`](architecture.md) for the library
contract this format has to satisfy.

---

## 1. Container

The file is an ordinary SQLite database. There is no wrapper, no header
extension, no checksum and no compression at the container level: open it
with any SQLite client.

```
sqlite3 "file:project.kap?mode=ro" ".tables"
```

Observed header values:

| Field | Value |
|---|---|
| magic | `SQLite format 3\0` |
| page size | 4096 |
| write / read version | 1 / 1 (legacy journal) |
| reserved bytes per page | 0 |
| payload fractions | 64 / 32 / 32 |
| text encoding | 1 (UTF-8) |
| user_version | 0 |
| application_id | 0 |
| schema_version | 41 |
| freelist pages | 0 |

Practical consequences:

- `journal_mode` is `delete`. There is no `-wal`/`-shm` sidecar. Do not switch
  the project to WAL if you intend to hand it back to KeyAssort.
- The database is UTF-8. Any writer must keep that encoding; mixing UTF-16
  into an existing file is not possible without a full rebuild.
- KeyAssort rewrites and compacts the file itself (`Log` shows
  "Сжатие файла проекта" / "Открыли существующий проект"). A reader should
  therefore not assume stable `rootpage` values between sessions.

---

## 2. Encryption

Group names, cluster names and phrase texts are encrypted. Everything else is
plaintext.

### 2.1 Parameters

| Parameter | Value |
|---|---|
| Cipher | AES-128-CBC |
| Key | `b"c7pDHc4CJ6" + b"\x00" * 6` (16 bytes; 10 ASCII chars, 6 NUL bytes) |
| IV | `b"karatedoshotokan"` (16 bytes) |
| Padding | PKCS#7 |
| Output encoding | standard base64 with `=` padding |
| Deterministic | yes — fixed key and IV, no salt, no nonce |

The key is a hard-coded constant in `KeyAssort.Security.Encryptor`. It is a
fixed secret, not a per-project or per-user one: the same plaintext produces
the same ciphertext in every project.

### 2.2 Encrypted columns

| Table | Column | Content |
|---|---|---|
| `Clusters` | `Name` | cluster name |
| `Phrases` | `Phrase` | phrase text |
| `ParValueImp` | `Phrase` | duplicate of `Phrases.Phrase` |
| `ResTable` | `NameGroup` | group name |
| `ResTable` | `Phrase` | group name copy, or phrase text copy |

Every other text column is plaintext, including `Tabs.Name`,
`Properties.*`, `ColumnsSettings.*`, `UrlsAll.url`, `Log.*`,
`ParValueImp.P_S1..P_S10` and `ResTable.Comment`.

`ResTable.Comment` is empty throughout the reference project, so its
plaintext status is inferred from position rather than observed.

### 2.3 Determinism is a load-bearing property

Because the key and IV never change, the ciphertext is a **deterministic
function of the plaintext**. The reference file relies on this: the phrase
`программа для сто` appears as the same base64 blob in four different places.

```
ResTable   id=15  isGroup=1  NameGroup = NML6/DIkma/NAteGoyRZaJf2sJAPW+8P850jIEMpLZcMDjeRPKkQK4+SS9jlnFG8
ResTable   id=15  isGroup=1  Phrase    = NML6/DIkma/NAteGoyRZaJf2sJAPW+8P850jIEMpLZcMDjeRPKkQK4+SS9jlnFG8
Phrases    id=267            Phrase    = NML6/DIkma/NAteGoyRZaJf2sJAPW+8P850jIEMpLZcMDjeRPKkQK4+SS9jlnFG8
Clusters   id=134            Name      = NML6/DIkma/NAteGoyRZaJf2sJAPW+8P850jIEMpLZcMDjeRPKkQK4+SS9jlnFG8
```

A re-implementation may exploit this for joins and duplicate detection, but
must not depend on it for correctness: two different plaintexts can never
collide, yet a writer that encrypts with a different key would break the
equality with existing rows.

Round-trip verification over the whole reference file:
`encrypt(decrypt(x)) == x` for all 462 `ResTable.NameGroup`, 12,707
`ResTable.Phrase`, 565 `Clusters.Name`, 13,889 `Phrases.Phrase` and 13,889
`ParValueImp.Phrase` values. No exceptions.

### 2.4 Reference implementation

```python
import base64
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

KEY = b"c7pDHc4CJ6" + b"\x00" * 6
IV = b"karatedoshotokan"


def decrypt(blob: str) -> str:
    ct = base64.b64decode(blob, validate=True)
    d = Cipher(algorithms.AES(KEY), modes.CBC(IV)).decryptor()
    pt = d.update(ct) + d.finalize()
    pad = pt[-1]
    if not 1 <= pad <= 16 or pt[-pad:] != bytes([pad]) * pad:
        raise ValueError("bad PKCS7 padding")
    return pt[:-pad].decode("utf-8")


def encrypt(text: str) -> str:
    pt = text.encode("utf-8")
    pad = 16 - len(pt) % 16
    pt += bytes([pad]) * pad
    e = Cipher(algorithms.AES(KEY), modes.CBC(IV)).encryptor()
    return base64.b64encode(e.update(pt) + e.finalize()).decode()
```

`encrypt("НЕ СГРУППИРОВАНО")` returns
`NGLWEjxmEWhtQJZ/1JMHmQRGDIOMV8QRRxakgTYuy7c=`, the exact blob KeyAssort
stores for the "ungrouped" sentinel. That single value is the cheapest
self-test that a re-implementation uses the right key.

Ciphertext lengths are always a multiple of 16 bytes, so base64 lengths are
multiples of 24 characters (`24, 44, 64, 88, 108, 128, ...`). Decrypted names
in the reference file are 1–63 characters; phrase texts up to 78 characters.
There is no length limit in the format itself.

---

## 3. Table map

Row counts are from the reference file and are given to make the scale
obvious, not as requirements.

| Table | Rows | Role | Text encrypted |
|---|---:|---|---|
| `Clusters` | 565 | cluster tree ("clusters" tab) | `Name` |
| `Phrases` | 13,889 | every phrase in the project | `Phrase` |
| `ParValueImp` | 13,889 | imported market metrics, 1:1 with `Phrases` | `Phrase` |
| `ResTable` | 12,708 | results tree ("results" tab) | `NameGroup`, `Phrase` |
| `SprUrls` | 278,000 | SERP snapshots, 20 rows per phrase | none |
| `UrlsAll` | 132,301 | URL directory | none |
| `ListUrls` | 1 | URLs pinned into the list view | none |
| `Tabs` | 2 | tab registry | none |
| `Properties` | 45 | project settings | none |
| `ColumnsSettings` | 15 | column registry | none |
| `ColumnsSettingsByTabs` | 14 | per-tab column visibility | none |
| `PhrasesWordstat` | 698 | Wordstat expansion edges | none |
| `Log` | 1,000 | application log (trimmed) | none |
| `AutoCollect` | 0 | scheduler entries | none |
| `StopWordsTab` | 0 | stop-word list headers | none |
| `StopWords` | 0 | stop words | none |
| `Positions` | 0 | position history | none |
| `PositionColumnsSettings` | 0 | position column config | none |
| `RelevantURL` | 0 | relevant pages | none |
| `PhraseYandexIds` | 0 | cached Yandex query ids | none |

Seven tables are empty in this project but are part of the schema KeyAssort
creates; a writer should create them anyway. Their columns are documented
from the DDL and from naming conventions, and are marked *inferred* below.

---

## 4. Data model

A `.kap` project contains **two independent trees** on two tabs, plus a flat
phrase store that both trees reference.

```
Tabs.id = 1, TypeTab = 0  ──▶  "clusters" tab
                                 Clusters (tree)  ◀── Phrases.Cluster
                                 Phrases  (flat store, all keywords)

Tabs.id = 2, TypeTab = 1  ──▶  "results" tab
                                 ResTable (tree: groups + phrase leaves)
                                 ResTable.PhraseID ──▶ Phrases.Id

SprUrls ──▶ Phrases.Id, UrlsAll.id          (SERP snapshot, 20 rows/phrase)
ParValueImp ──▶ Phrases.Id                  (metrics, same id)
PhrasesWordstat ──▶ Phrases.Id (child/parent pairs)
```

### 4.1 `Tabs` and `idTab`

`Tabs` declares the tabs of the project and their type:

| id | Name | TypeTab | Meaning |
|---:|---|---:|---|
| 1 | `Вкладка` | 0 | clusters tab; owns `Clusters` and `Phrases` |
| 2 | `Вкладка` | 1 | results tab; owns `ResTable` |

`idTab` is a plain reference to `Tabs.id`:

- `Clusters.idTab` = 1 and `Phrases.idTab` = 1 in every row,
- `ResTable.idTab` = 2 in every row,
- a child row always carries the same `idTab` as its parent (verified: 0
  mismatches in 12,708 rows).

The tab captions are user-editable plaintext and carry no semantics; the
`TypeTab` value does.

### 4.2 `Clusters` — the cluster tree

```
Id            cluster id; -1 is reserved
ParentID      parent cluster id, 0 = root
Name          [ENC] cluster name
Visible       0/1
BackColor     signed ARGB, -1 = none
PhraseID      Phrases.Id of the cluster's key phrase, 0 = none
Disabled      0/1
idUrlSite     UrlsAll.id of the cluster target URL, -1 = none
idTab         1
StrongClustering  strength level, 0 on the sentinel, 2..3 observed
SortOrder     sibling order
```

The tree is rooted at `ParentID = 0`, which also holds the sentinel row:

```
Id = -1, ParentID = 0, Name = encrypt("НЕ СГРУППИРОВАНО"),
Visible = 1, BackColor = -1, PhraseID = 0, Disabled = 0,
idUrlSite = -1, idTab = 1, StrongClustering = 0, SortOrder = 1
```

`Phrases.Cluster = -1` is the "not assigned to any cluster" bucket and points
at that row (9,102 phrases in the reference project). The sentinel must exist
even when it is never displayed.

In the reference project the cluster tree is **flat**: all 565 rows have
`ParentID = 0`, no cluster has children, and `SortOrder` values 1..409 are
reused (e.g. three clusters share `SortOrder = 2`). Nesting is allowed by the
schema, and ordering must therefore be treated as `ORDER BY SortOrder, Id`,
not as a unique key.

`StrongClustering` is a per-cluster level. Observed values are 2 (221 rows)
and 3 (343 rows), plus 0 on the sentinel. No row carries 1 in this project,
so the full enum is not confirmed; treat it as an opaque small integer.

`Clusters.PhraseID` is 0 in every row here. Its meaning is inferred from the
`ResTable` counterpart of the same name: a pointer to the phrase that
represents the node.

### 4.3 `Phrases` — flat phrase store

```
Id                 phrase id
Phrase             [ENC] phrase text
Cluster            Clusters.Id, -1 = ungrouped
Visible            0/1
Marker             0/1 bookmark
BackColor          signed ARGB, -1 = none
Disabled           0/1
CntMainPage_Y/G    main-page counters for Yandex / Google
idTab              1
idKK               external keyword id (KeyCollector), 0 = none
idUrlRelevantPage_Y/G  RelevantURL.id, -1 or 0 = none
SortOrder          order inside the cluster
GeoMatchesYandex/Google  geo-dependency percent, 255 = not computed
TargetURLId        UrlsAll.id of the target URL, -1 = none
```

`Visible` is not a free flag. In the reference project it is exactly
equivalent to "this phrase was placed into the results tree":

```
Visible = 0 →  12,246 rows, all of them present in ResTable
Visible = 1 →   1,643 rows, none of them present in ResTable
```

Every phrase has exactly 20 `SprUrls` rows except phrase 9764, which has none
(it was added after the last SERP collection).

`SortOrder` inside a cluster is 1-based but not unique: 1,184
(`Cluster`, `SortOrder`) pairs are shared by more than one phrase. Use
`ORDER BY SortOrder, Id`.

### 4.4 `ResTable` — the results tree

`ResTable` is a mixed tree: `isGroup = 1` rows are groups, `isGroup = 0` rows
are phrase leaves. It is the export target of the tool, so it is the part
most editors will touch.

```
parentID     parent group id, 0 = root
isGroup      1 = group, 0 = phrase
NameGroup    [ENC] group name; '' on phrase rows
Phrase       [ENC] group: copy of NameGroup (may be ''); phrase: copy of Phrases.Phrase
PhraseID     0 on groups; Phrases.Id on phrase rows
id           row id
BackColor    signed ARGB, -1 = none
Disabled     0/1
SortOrder    sibling order
idUrlSite    UrlsAll.id of the group target URL, -1 = none
idTab        2
Comment      plaintext free text
```

Shape of the reference project:

```
depth 1   7 groups     parentID = 0        language buckets: АНГЛИЙСКИЙ, ЯПОНСКИЙ,
                                           РУССКИЙ, НЕМЕЦКИЙ, ИСПАНСКИЙ, КОРЕЙСКИЙ,
                                           УКРАИНСКИЙ   (SortOrder 1..7)
depth 2  455 groups    parentID = <bucket>  e.g. "программа для сто", "ats система",
                                           "レンタル 管理アプリ", "crm для клининга"
depth 3  12,246 phrases parentID = <group>  e.g. "программы для автосервиса",
                                           "autoglass crm", "crm для автомойки"
```

Every group at depth 2 has at least one phrase; there are no empty groups and
no groups deeper than depth 2 in this file. The schema permits arbitrary
depth.

`SortOrder` inside `ResTable` is the only ordering column that behaves like a
strict key in this file: for all 463 distinct parents the values are unique
and contiguous. Two bases occur:

- 455 parents start at 0 (`0..n-1`),
- 8 parents start at 1 (`1..n`): the root level (the seven language buckets,
  `SortOrder` 1..7) and the `ЯПОНСКИЙ` bucket itself (63 children,
  `SortOrder` 1..63).

A writer must keep the values unique per parent and must not mix bases inside
one parent, but either base is accepted by the original application.

`ResTable.Phrase` duplicates `Phrases.Phrase` for phrase rows (12,246/12,246
byte-identical) and duplicates `NameGroup` for group rows (461/462; the
exception is described in §7).

### 4.5 `ParValueImp` — imported metrics

A 1:1 side table keyed by `Phrases.Id`: `ParValueImp.ID` equals `Phrases.Id`
for all 13,889 rows and `ParValueImp.Phrase` equals `Phrases.Phrase`. Insert
and delete rows in both tables together.

Column meanings come from `ColumnsSettings` in the same file, which maps each
`NameIn` to a display label:

| Column | `ColumnsSettings.ParamName` | Type | Observed values |
|---|---|---|---|
| `P_N1` | Min search volume | REAL | 0 … 500,000 |
| `P_N2` | Max search volume | REAL | 0 … 500,000 |
| `P_S1` | Competition | text | `Low` 4,762, `Medium` 3,400, `High` 1,814, `''` 3,913 |
| `P_N3` | Competition index | REAL | 0 … 100 |
| `P_N4` | CPC | REAL | 0 … 24,039.62 with decimals |
| `P_S2` | Market | text | `US`, `JP`, `UA`, `DE`, `ES`, `''` |
| `P_S3` | Language | text | `en`, `ja`, `ru`, `de`, `es`, `''` |
| `P_S4` | Vertical | text | `core`, `other`, `construction`, `agency`, `beauty_cosmetology`, `''` |
| `P_S5..P_S10` | — | text | always empty |
| `P_N5..P_N10` | — | REAL | always 0 |
| `P_N1Date..P_N10Date` | — | text | `2026-12-01 00:00:00`, or `1900-01-01 00:00:00` when never measured |

`P_N1` and `P_N2` are equal in every row of this project, and `P_S1`/`P_N3`
are derived from the same competition scale. `Low`/`Medium`/`High` are the
only values seen; the empty string means "no data".

### 4.6 `SprUrls` and `UrlsAll` — SERP data

`SprUrls` is a SERP snapshot: for each phrase, the top 20 results.

```
id_phrase      Phrases.Id
npp            SERP position, 1..20
id_url         UrlsAll.id
nps            0/1 flag
prSpectr       0/1 "present in spectrum" flag
prNewRes       0/1 "new result" flag
Disabled       0/1
SearchSystem   1 = Yandex, 2 = Google
```

In the reference file all 278,000 rows are `SearchSystem = 2` (Google),
`npp` runs 1..20 for every phrase, and every phrase has exactly 20 rows
except phrase 9764 (see §7). `nps`, `prSpectr`, `prNewRes` and `Disabled` are
0 everywhere, so their exact meaning is inferred from the column names.

`UrlsAll` is the URL directory:

```
id           URL id
url          full URL, plaintext
host         host as it appeared in the SERP
LocalPath    path + query, exactly as in url
Protocol     'https' or 'http'
```

`UrlsAll.url` has a unique index. `host` and `LocalPath` are derived from
`url`, not normalised: `https://play.google.com/store/apps/details?id=com.inc.apps.photos&amp;hl=ru`
keeps the HTML-escaped `&amp;` in `LocalPath`.

`ListUrls` holds `id_url` values pinned into the list view. In the reference
project it contains a single row, `18`, which is a deliberately empty
`UrlsAll` row (`url=''`, `host=''`, `LocalPath=''`, `Protocol=''`). That empty
row is the "no URL" placeholder and must exist if `ListUrls` references it.

### 4.7 Auxiliary tables

`Properties` — project settings, plaintext key/value. The reference project
contains 45 keys: `VersionProjectDB` (16), `CntTOP`, `GoogleXML*`,
`ydxRegion*`, `WRegionRiver`, `WDevice`, `AutoCollect*` (9 keys),
`URLRelevantPage`, and 25 `WidthLeft_*` / `WidthRight_*` UI column widths.
`VersionProjectDB` is the schema version KeyAssort 3.2.5 writes and expects;
the rest is UI and collector state.

`ColumnsSettings` — column registry. `NameIn` is unique and is either a real
data column (`Phrase`, `GeoMatchesYandex`, `GeoMatchesGoogle`, `Comment`,
`P_N1..P_N4`, `P_S1..P_S4`) or a computed one (`CountItems`, `CntMainPage`,
`RelevantPage`). `ParamType` is `строковое`/`числовое`, `ColumnType` is 0
(numeric), 1 (text) or 2 (phrase), `prImp` marks importer-filled columns.

`ColumnsSettingsByTabs` — per-tab visibility/position of the columns above.

`PhrasesWordstat` — Wordstat expansion edges: `Id` is the child phrase,
`ParentId` the parent. `Id = ParentId` (387 rows) marks an expansion root.
Rows are not cleaned up when phrases are deleted.

`Log` — application log, plaintext. This project keeps the newest 1,000 rows
(ids 78,204–79,203); older entries are absent. Not required for the project
to open.

`AutoCollect`, `StopWordsTab`, `StopWords`, `Positions`,
`PositionColumnsSettings`, `RelevantURL`, `PhraseYandexIds` — empty in this
project. `StopWords` is the only table in the file with a declared foreign key
(`TabId → StopWordsTab.id ON DELETE CASCADE`). The rest are documented from
the DDL in [`schema.sql`](schema.sql).

---

## 5. Invariants

These are the conditions that hold in a file KeyAssort opens without
complaint. The first group is enforced by observation across the whole file;
the second group is required by the application's behaviour and is marked
where it is inferred.

### 5.1 Structural invariants (verified on the reference file)

1. `Properties` contains `VersionProjectDB = '16'` for KeyAssort 3.2.5.
2. `Tabs` contains at least one row with `TypeTab = 0` and one with
   `TypeTab = 1`; in this project exactly one of each (ids 1 and 2).
3. `Clusters` contains the sentinel row `Id = -1`, `ParentID = 0`,
   `Name = encrypt("НЕ СГРУППИРОВАНО")`, `idTab = 1`.
4. `Clusters.ParentID` is 0 or an existing `Clusters.Id`; no cycles.
5. `Clusters.idTab = 1` and `Phrases.idTab = 1`.
6. `ResTable.idTab = 2`, and a child row's `idTab` equals its parent's.
7. `ResTable.parentID` is 0 or an existing `ResTable.id` whose `isGroup = 1`
   (a parent is never a phrase row).
8. `ResTable.isGroup` is 0 or 1.
9. `ResTable` group rows have `PhraseID = 0`; phrase rows have a `PhraseID`
   that exists in `Phrases`.
10. `ResTable.Phrase` equals `Phrases.Phrase` for every phrase row.
11. `Phrases.Cluster` is -1 or an existing `Clusters.Id`.
12. `ParValueImp.ID` and `Phrases.Id` form the same set; row counts match.
13. `SprUrls.id_url` references existing `UrlsAll` rows (holds exactly).
    `SprUrls.id_phrase` normally references `Phrases.Id`, but tolerated
    orphans exist (§7), so a reader must left-join.
14. `SortOrder` is unique and contiguous per `ResTable.parentID`.
15. Every value in an encrypted column is valid base64 of a 16-byte-multiple
    AES-CBC/PKCS7 blob that decrypts to valid UTF-8.

### 5.2 Behavioural invariants (inferred, keep them)

16. `Phrases.Visible = 0` for every phrase placed in `ResTable`, `1`
    otherwise. Violating this makes a phrase appear twice in the UI.
17. `NameGroup` and `Phrase` on a group row carry the same ciphertext; a
    group renamed in one column only will show two different names.
18. Deleting a phrase requires deleting its `ParValueImp` row, its
    `SprUrls` rows, its `ResTable` leaf and its `PhrasesWordstat` edges.
19. Deleting a cluster requires reparenting or reassigning its phrases to
    `-1` first; `Phrases.Cluster` must never dangle.
20. `sqlite_sequence` must stay at or above `MAX(id)` of the owning table.
    Normal `INSERT` with an explicit id updates it automatically; a manual
    `UPDATE` of ids does not.
21. The file stays UTF-8 with page size 4096 and `journal_mode=delete`.

---

## 6. Creating a minimal valid `.kap` from scratch

The schema alone is not enough: KeyAssort needs the version marker, both tab
rows, the root result group and the column registry. The recipe below is the
exact seed of a freshly created project (`oracle-empty.kap`, made with
`Файл → Создать новый проект` and closed before any import). It produces a
172 KB file byte-identical to the oracle's except for the two `Log` rows the
oracle appends when it opens the project. The same rows live in
`src/keyassort/project_seed.py`.

```bash
python - <<'PY'
import sqlite3
db = sqlite3.connect("minimal.kap")
db.executescript(open("docs/schema.sql", encoding="utf-8").read())
db.commit()
PY
```

Then seed it. Names are ciphertext; regenerate them with `encrypt()` from
§2.4 instead of hard-coding.

```sql
INSERT INTO Properties (PropertyName, PropertyValue, Description) VALUES
  ('CntTOP', '10', 'Текущий ТОП для Яндекса'),
  ('VersionProjectDB', '16', ''),
  ('ydxRegion', '-1', ''),
  ('GoogleXMLDomen', '.com', ''),
  ('GoogleXMLCountry', '0', ''),
  ('GoogleXMLLang', '-', ''),
  ('GoogleXMLUULE', '0', ''),
  ('WRegionRiver', '', ''),
  ('WDevice', 'all', ''),
  ('URLRelevantPage', '', ''),
  ('AutoCollectEnabled', '0', ''),
  ('AutoCollectTimeStart', '01.01.2000 00:00:00', ''),
  ('AutoCollectMonday', '0', ''),
  ('AutoCollectTuesday', '0', ''),
  ('AutoCollectWednesday', '0', ''),
  ('AutoCollectThursday', '0', ''),
  ('AutoCollectFriday', '0', ''),
  ('AutoCollectSaturday', '0', ''),
  ('AutoCollectSunday', '0', ''),
  ('WidthLeft_Phrase', '302', ''),
  ('WidthLeft_StrongClustering', '50', ''),
  ('WidthLeft_CountItems', '60', ''),
  ('WidthRight_Phrase', '320', ''),
  ('WidthRight_CountItems', '60', '');

INSERT INTO Tabs (id, Name, TypeTab, URLforClustering, Disabled, Position) VALUES
  (1, 'Вкладка', 0, '', 0, 0),
  (2, 'Вкладка', 1, '', 0, 0);

-- The single top-level result group; Phrase stays empty for groups.
INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor,
                      Disabled, SortOrder, idUrlSite, idTab, Comment)
VALUES (0, 1, :enc_name, '', 0, -1, 0, 1, -1, 2, '');
```

INSERT INTO ColumnsSettings (ParamName, ParamType, NameIn, ParamNameNew, GrOper,
                             prImp, WSType, Position, Visible, ColumnType) VALUES
  ('Кластер/Фраза', 'строковое', 'Phrase', 'Кластер/Фраза', '', 1, '', 1, 1, 2),
  ('кол-во', 'строковое', 'CountItems', 'кол-во', '', 1, '', 2, 1, 1),
  ('Я - Geo', 'числовое', 'GeoMatchesYandex', 'Я - Geo', '', 1, '', 3, 0, 1),
  ('G - Geo', 'числовое', 'GeoMatchesGoogle', 'G - Geo', '', 1, '', 4, 0, 1),
  ('Гл-х Страниц', 'строковое', 'CntMainPage', 'Гл-х Страниц Яндекс', '', 1, '', 5, 0, 1),
  ('Релевантная страница', 'строковое', 'RelevantPage', 'Релевантная страница', '', 1, '', 6, 0, 1),
  ('Комментарий', 'строковое', 'Comment', 'Комментарий', '', 1, '', 7, 0, 1);

INSERT INTO ColumnsSettingsByTabs (IdTab, NameIn, Visible, Position, AdvancedColumnMode) VALUES
  (1, 'Phrase', 1, 1, 0), (1, 'CountItems', 1, 2, 0), (1, 'GeoMatchesYandex', 0, 3, 0),
  (1, 'GeoMatchesGoogle', 0, 4, 0), (1, 'CntMainPage', 0, 5, 0), (1, 'RelevantPage', 0, 6, 0),
  (1, 'Comment', 0, 7, 0),
  (2, 'Phrase', 1, 1, 0), (2, 'CountItems', 1, 2, 0), (2, 'GeoMatchesYandex', 0, 3, 0),
  (2, 'GeoMatchesGoogle', 0, 4, 0), (2, 'CntMainPage', 0, 5, 0), (2, 'RelevantPage', 0, 6, 0),
  (2, 'Comment', 0, 7, 0);
```

To add content after that:

```sql
-- a fresh project has no Clusters sentinel; the clustering run creates it
INSERT INTO Clusters (ParentID, Name, Visible, BackColor, PhraseID, Disabled,
                      idUrlSite, idTab, StrongClustering, SortOrder)
VALUES (0, :enc_name, 1, -1, 0, 0, -1, 1, 2, 2);

-- a phrase, always into both tables with the same id
INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled,
                     CntMainPage_Y, CntMainPage_G, idTab, idKK,
                     idUrlRelevantPage_Y, idUrlRelevantPage_G, SortOrder,
                     GeoMatchesYandex, GeoMatchesGoogle, TargetURLId)
VALUES (:id, :enc_text, :cluster_id, 1, 0, -1, 0, 0, 0, 1, 0, 0, -1, 1, 255, 255, -1);

INSERT INTO ParValueImp (ID, Phrase) VALUES (:id, :enc_text);

-- a results group and a phrase leaf under it; groups keep Phrase empty
INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor,
                      Disabled, SortOrder, idUrlSite, idTab, Comment)
VALUES (0, 1, :enc_name, '', 0, -1, 0, 1, -1, 2, '');

INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor,
                      Disabled, SortOrder, idUrlSite, idTab, Comment)
VALUES (:group_id, 0, '', :enc_text, :id, -1, 0, 1, -1, 2, '');
```

`SortOrder` starts at 0 or 1 per parent and must stay contiguous; the
`ResTable` examples above assume an empty parent.

---

## 7. Anomalies observed in the reference project

These are tolerated by KeyAssort and must be tolerated by a reader. They are
also a warning: a writer should not treat "no orphans" as an invariant it has
to restore.

| Location | Finding |
|---|---|
| `SprUrls` | 240 rows (12 distinct `id_phrase`: 3290, 3438, 3782, 4187, 4384, 4814, 5202, 6068, 6128, 6131, 7468, 9450) reference phrases that no longer exist. Each has a full 20-row block. |
| `PhrasesWordstat` | 213 `Id` and 105 `ParentId` values reference missing phrases. |
| `ResTable` | Group id 3078 (`Новая группа`, parent 14292) has `Phrase = ''` while `NameGroup` is set and it has 12 children. So `Phrase` is a denormalised copy that can be stale. |
| `Clusters` | `SortOrder` is not unique at `ParentID = 0`: 565 roots share 409 values. |
| `ResTable` | Two `SortOrder` bases coexist (455 parents start at 0, 8 at 1). |
| `UrlsAll` | Row 18 is entirely empty and is referenced by `ListUrls`. |
| `Phrases` | Phrase 9764 has no `SprUrls` rows. |
| `Clusters` | The tree is flat and `StrongClustering` never takes the value 1, so the enum is incomplete. |
| `Log` | Messages contain absolute Windows paths of the machine that last opened the project. |

None of these break `PRAGMA integrity_check` (returns `ok`) or
`PRAGMA foreign_key_check` (returns nothing).

---

## 8. Safe edit checklist

Follow this for any write path. It is the checklist behind
`KapProject.validate()` in [`architecture.md`](architecture.md).

**Before**

1. Refuse to write if the project was opened read-only.
2. Copy the file to `<name>.kap.bak-<YYYYmmdd-HHMMSS>` and keep the copy
   outside the transaction.
3. Make sure KeyAssort is not holding the file open. It rewrites and compacts
   the database on open/close; concurrent writers lose data silently.

**While writing**

4. Open with `sqlite3`, set `PRAGMA foreign_keys = ON`, and wrap the whole
   edit in one transaction. Roll back on any exception.
5. Never write plaintext into `Clusters.Name`, `Phrases.Phrase`,
   `ParValueImp.Phrase`, `ResTable.NameGroup` or `ResTable.Phrase`. Always go
   through `encrypt()`.
6. Never double-encrypt. When renaming, decrypt the current value first, or
   simply encrypt the new plaintext; re-encrypting a stored blob produces
   base64-of-base64 that decrypts to garbage.
7. Keep `NameGroup` and `Phrase` identical on group rows, and keep
   `ResTable.Phrase` identical to `Phrases.Phrase` on phrase rows.
8. Create and delete `Phrases` and `ParValueImp` rows together, with the same
   `Id`. Copy `Phrase` between them verbatim.
9. Keep `SortOrder` unique and contiguous per parent inside `ResTable`. When
   moving or deleting, renumber the affected siblings.
10. Keep `idTab` consistent: 1 for `Clusters`/`Phrases`, 2 for `ResTable`,
    equal to the parent's value.
11. Never delete a group that has children unless you delete or reparent the
    subtree in the same transaction.
12. Never leave `Phrases.Cluster` dangling. Deleting a cluster means setting
    its phrases to `-1` or moving them first.
13. Keep the `Clusters` sentinel row (`Id = -1`) present and decryptable.
14. When a phrase is placed into `ResTable`, set `Phrases.Visible = 0`; when
    it is removed, set it back to 1.
15. When deleting a phrase, also delete its `SprUrls` rows, `ParValueImp`
    row, `ResTable` leaf and `PhrasesWordstat` edges.
16. Do not change `Properties.VersionProjectDB`.
17. Do not add triggers or views; the reference file has none.
18. Do not switch to WAL and do not change `page_size` or the text encoding.

**After**

19. Run the validation queries in §9 and require the same results as before
    the edit (no new dangling parents, no new missing `PhraseID`, unchanged
    phrase count unless the edit changed it on purpose).
20. `PRAGMA integrity_check` must return `ok` and `PRAGMA foreign_key_check`
    must return no rows.
21. Open the result in KeyAssort once, on a copy, before replacing the
    original.

---

## 9. Validation queries

Copy-paste checks used while documenting the format. All of them return 0 in
the reference project except where noted.

```sql
-- container
PRAGMA integrity_check;            -- 'ok'
PRAGMA foreign_key_check;          -- empty
PRAGMA journal_mode;               -- 'delete'

-- trees
SELECT count(*) FROM ResTable r
 WHERE r.parentID <> 0
   AND NOT EXISTS (SELECT 1 FROM ResTable p WHERE p.id = r.parentID AND p.isGroup = 1);

SELECT count(*) FROM ResTable
 WHERE isGroup = 1 AND PhraseID <> 0;

SELECT count(*) FROM ResTable r
 WHERE r.isGroup = 0
   AND NOT EXISTS (SELECT 1 FROM Phrases p WHERE p.Id = r.PhraseID);

SELECT count(*) FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID
 WHERE r.Phrase <> p.Phrase;

SELECT count(*) FROM Clusters c
 WHERE c.ParentID <> 0
   AND NOT EXISTS (SELECT 1 FROM Clusters p WHERE p.Id = c.ParentID);

SELECT count(*) FROM Phrases p
 WHERE p.Cluster NOT IN (-1, 0)
   AND NOT EXISTS (SELECT 1 FROM Clusters c WHERE c.Id = p.Cluster);

-- sort order inside the results tree
SELECT parentID, count(*) AS n, min(SortOrder), max(SortOrder),
       count(DISTINCT SortOrder) AS d
  FROM ResTable GROUP BY parentID
HAVING d <> n OR max(SortOrder) - min(SortOrder) + 1 <> n;   -- empty

-- metrics mirror
SELECT count(*) FROM Phrases p
 WHERE NOT EXISTS (SELECT 1 FROM ParValueImp v WHERE v.ID = p.Id);   -- 0
SELECT count(*) FROM ParValueImp v
 WHERE NOT EXISTS (SELECT 1 FROM Phrases p WHERE p.Id = v.ID);      -- 0

-- crypto self-test: every encrypted value must decrypt
-- (run in Python; see §2.4)
```

A Python validator should additionally decrypt every value of the five
encrypted columns and fail on the first `UnicodeDecodeError` or bad padding.

---

## 10. Open questions

- The exact enum behind `Clusters.StrongClustering` is not confirmed: 0, 2 and
  3 occur, 1 never does.
- `SprUrls.nps`, `prSpectr`, `prNewRes` and `Phrases.Marker` are 0 everywhere
  in this project, so their meaning is inferred from the column names only.
- `Positions`, `RelevantURL`, `PositionColumnsSettings`, `PhraseYandexIds`,
  `AutoCollect`, `StopWords` and `StopWordsTab` are empty in this project and
  in all its backups; their semantics are documented from the DDL and from
  `ColumnsSettings` cross-references, not from data.
- `ResTable.Comment` is empty everywhere, so its plaintext status is inferred.
- `idKK` ("id ключевого слова") is 0 everywhere; it most likely carries a
  KeyCollector keyword id when a project is imported from there.
- Whether KeyAssort rejects a file whose `VersionProjectDB` is lower than 16
  or silently migrates it was not tested.
