# Reverse engineering: KeyAssort 3.2.5 native core

Scope: `KeyAssort64.dll` (Ghidra program, image base `0x180000000`, 1,931
functions, 2,224 `.pdata` entries) and the ILSpy dump
`D:/Temp/ka-ui-test/ilspy/KeyAssort.decompiled.cs` (92,250 lines). No source
code was changed.

Evidence labels used below:

- **verified (native)** — read from the decompiled native code, address given.
- **verified (ILSpy body)** — the method body survived ILProtector and is real
  C# in the dump, line given.
- **verified (metadata)** — type, field or signature from the assembly
  metadata in the dump, line given. The signature is authoritative; the body
  is an `Invoke(id)` stub.
- **inferred** — derived from signatures, call shape or the oracle protocols in
  this directory; not directly observed.

## 0. What the native DLL actually is

This is the most important finding, because it determines what native
decompilation can and cannot prove.

1. **verified (native)** `KeyAssort64.dll` is a native PE with **no CLR
   directory** (data directory 14 = 0). Exports: `P0 -> 0x18003a9a0`,
   `Ordinal_1 -> 0x18003a9a0`, `entry -> 0x18006e4d0`. Imports: `mscoree.dll`
   (`CorBindToRuntimeEx`), `KERNEL32`, `ADVAPI32` (`CryptAcquireContextA`,
   `CryptGenRandom`), `OLEAUT32`, `WINMM`. The ASCII string `Protect64.dll`
   sits at `0x1800b2e12` and is loaded dynamically, not through the import
   table.
2. **verified (native)** `P0` (`0x18003a9a0`) receives `(int version, IUnknown
   moduleType)` and binds four `<Module>` methods by id. It pushes
   `{1,0}, {13,0}, {11,0}, {4,0}` into a vector and calls `FUN_180013df0`,
   which builds `std::function` factory slots for ids `1..0x12` (vtables at
   `0x180095ad0`..`0x180095e00`) and invokes one factory per requested id:

   ```c
   puVar5 = FUN_18006d9e4(0x10); *(int *)puVar5 = 1;     /* id 1  */
   FUN_180018470(puVar6, puVar5);
   puVar5 = FUN_18006d9e4(0x10); *(int *)puVar5 = 0xd;   /* id 13 */
   ...
   cVar3 = FUN_180013df0(&puStack_d8, puVar6, auStack_60);
   ```
3. **verified (native)** `FUN_18000a460` builds three function-pointer tables
   of 153, 25 and 76 entries (`0x99/0x19/0x4c`, allocated 0x4C8/200/0x260
   bytes). Sampled entries are byte-buffer decryptors, not application code:
   `FUN_18000cfb0` XORs a buffer using a mask fetched at
   `0x9dc8 % (len-3)`, then re-XORs bytes at `0x2b29 % len` and
   `0x52b9 % len`, then applies a second mask at `0xa74a % (len-3)`.
   `FUN_180010480` XORs with constant masks (`0x1e5c`, `0x5c`) and selects a
   per-id decryptor out of a table:

   ```c
   (**(code **)(*(longlong *)(param_1 + 0x20) +
       (longlong)(int)((longlong)(*param_4 + 0xa12dU & 0xffffff) %
            (longlong)*(int *)(param_1 + 0x28)) * 8))(param_5);
   ```
4. **verified (native + dump)** Scale mismatch: the ILSpy dump contains 5,104
   distinct `Invoke(id)` stubs (ids 0..6868), while Ghidra sees 1,931
   functions. No static id-to-code table exists: scans of `.rdata`/`.data` for
   8/12/16/24-byte `{id, code}` records, for 4-byte RVAs and for relative jump
   tables found no run longer than 235 entries. Resolution happens at runtime.

**Conclusion (inferred, strongly supported).** `KeyAssort64.dll` is the
ILProtector 2.x native runtime for the protected assembly: it hosts the CLR,
binds `<Module>.Invoke`/`<Module>.String` delegates and decrypts method bodies
per id at first use. The clustering, collection and position algorithms are
**not** separate native functions; they are encrypted IL in the managed
assembly. The `FUN_*` bodies Ghidra shows are CRT, Crypto++ (RTTI names and
unrolled bignum squaring at `0x18004d430`), CLR hosting and decryptors.

Consequence: type and signature evidence is reliable and comes from ILSpy
metadata; control-flow evidence comes from the oracle protocols already in
this directory. Russian literals do not survive in the dump (the only Cyrillic
is inside identifiers such as `Сompleted`); every UI string is
`global::<Module>.String(id)`, so text such as `Новая группа` cannot be found
statically.

## 1. Clustering

### 1.1 Entry points and pipeline

**verified (metadata)** Classes: `Clustering` 91361, `ClusteringHard` 91902,
`ClusteringMiddle` 91988, `ClusteringSoft` 92104. Invoke ids:

| Method | id |
| --- | --- |
| `Clustering.Clusterings(int clusterID)` (async) | 6710 |
| `Clustering.LoadForClusterization(clusterID, UrlsPhrases, UrlsPhrasesMarker, PhrasesUrls)` | 6704 |
| `Clustering.FormulateClustersList(clusterID, ResultClaster, ListClasters)` | 6706 |
| `Clustering.AddListCluster` / `UpdateListClusters` | 6707 / 6708 |
| `Clustering.AllToOneClaster(IList)` / `DropGroupSinglePhrase(int)` | 6709 / 6711 |
| `Clustering.LoadLeftForExtendSemantic` / `SaveLeftToRightPhrases` | 6712 / 6713 |
| `Hard.ClusterizationForSite` / `Clusterization(dicts)` / `Clusterization(clusterID)` / `ExtendSemantic` / `LoadRightForExtendSemantic` | 6737 / 6738 / 6739 / 6740-6741 / 6742 |
| `Middle` same five | 6806 / 6807 / 6808 / 6809-6810 / 6811 |
| `Soft` same five | 6863 / 6864 / 6865 / 6866-6867 / 6868 |

**inferred** Pipeline: `Clusterings(clusterID)` → `LoadForClusterization` →
`Clusterization(...)` → `FormulateClustersList` → `AddListCluster` /
`UpdateListClusters`, with `AllToOneClaster` and `DropGroupSinglePhrase` as
post-passes. The async display class `<>c__DisplayClass35_0` (91364) exposes
`b__0/b__2/b__3/b__1` with ids 6729-6732, i.e. the body is split into three
phases plus a task continuation.

### 1.2 Parameters

**verified (metadata)** `ClusteringGlobalParams` 91277: `TypeCluster`,
`Migration`, `PrMarkers`, `cntClusterTOP`, `prExtendSemantic`, `SearchSystem`,
`StrongClustering`, `ClusteringGroup`.

**verified (ILSpy body)** The `Clustering` constructor 91701 is one of the few
unprotected bodies and shows the exact wiring:

```csharp
ParamsClast.TypeCluster = GlobalParams.ClusteringSettings.TypeCluster;
ParamsClast.Migration = GlobalParams.ClusteringSettings.Migration;
ParamsClast.PrMarkers = GlobalParams.ClusteringSettings.PrMarkers;
ParamsClast.cntClusterTOP = GlobalParams.ClusteringSettings.cntClusterTOP;
ParamsClast.prExtendSemantic = GlobalParams.ClusteringSettings.prExtendSemantic;
ParamsClast.SearchSystem = GlobalParams.dataCollectionSettings.SearchSystem;
ParamsClast.StrongClustering = GlobalParams.ClusteringSettings.StrongClustering;
ParamsClast.ClusteringGroup = GlobalParams.ClusteringSettings.ClusteringGroup;
```

**verified (metadata)** `ClusteringTypeEnum` 91325: `Soft = 1, Hard,
Middle` (Hard = 2, Middle = 3). The UI default "Hard" in
`docs/behavior/clustering.md` refers to the dialog selection, not to the
enum's numeric order.

**verified (metadata)** `ClusteringSettings` 9983 fields: `cntClusterTOP`,
`_prSiteClustering`, `_cbTOPClusterText`, `_notYandexServ`, `_notMainPage`,
`_prListUrls`; properties `StrongClustering`, `TypeCluster`, `Migration`,
`PrMarkers`, `prSiteClustering`, `cbTOPClusterText`, `notYandexServ`,
`notMainPage`, `notNPS`, `notSpectr`, `notNewRes`, `prListUrls`,
`prExtendSemantic`.

### 1.3 Algorithm data model

**verified (metadata)** The clustering engine works on a bipartite
phrase/URL graph plus a separate marker graph:

- `LeftPhraseUrls` 91331 `{ int IdPhrase; string Phrase; int BackColor;
  HashSet<int> UrlsPhrase; }`
- `LoadForClusterization(int, Dictionary<int,HashSet<int>> UrlsPhrases,
  Dictionary<int,HashSet<int>> UrlsPhrasesMarker,
  Dictionary<int,HashSet<int>> PhrasesUrls)` 6704 — URL→phrases, marker
  URL→phrases, and phrase→URLs.
- Hard: `ExtendSemantic(List<LeftPhraseUrls>, List<RightUrlsGroups>,
  Dictionary<int,int>)` 91952; `RightUrlsGroups { int IdUrl; int IdGroup; }`
  91347.
- Middle: `KeyPhraseCount { int IdKeyPhrase; int Count; }` 91990,
  `RightPhraseGroups { int IndxPhrase; int IndxGroup; }` 91997,
  `PhraseUrls { long idPhrase; HashSet<int> Urls; }` 92004,
  `RightGroupPhrases { int idGroup; List<PhraseUrls> Phrases; }` 92011.
- Soft: `ExtendSemantic(..., Dictionary<int,HashSet<int>> WhatExtend,
  Dictionary<int,int> WhatExtendPhraseGroup, ...)` 92156.

`KeyPhraseCount` and `RightPhraseGroups` appear in no public signature, so they
are internal helpers of the Middle algorithm; their exact use is **opaque**.
The three public `ExtendSemantic` overloads differ in how the right-hand tree
is represented (URL/group pairs for Hard, group→phrase lists for Middle, raw
phrase→URL sets plus a phrase→group map for Soft), which is **verified
(metadata)** and is the strongest structural statement available about the
three modes.

### 1.4 Strength, TOP N and exclusions

**verified (metadata)** `ClusteringQuery` 2866 exposes the SQL fragments the
engine builds: `sortOrderSQL`, `markersIdWhere`, `markersWhere`,
`notYandexServWhere`, `notMainPageWhere`, `notNPSWhere`, `notSpectrWhere`,
`notNewResWhere`, `notListUrlsWhere`, `LeftJoinListUrls`, and
`SetClusteringQuery()`.

This is the definitive predicate set for the exclusion question: `nps`
(`notNPSWhere`), `prSpectr` (`notSpectrWhere`), `prNewRes`
(`notNewResWhere`), main page (`notMainPageWhere`), Yandex services
(`notYandexServWhere`), `ListUrls` (`notListUrlsWhere` plus
`LeftJoinListUrls`), markers (`markersWhere`/`markersIdWhere`) and an
ordering clause (`sortOrderSQL`). The matching toggles are the
`ClusteringSettings` flags of section 1.2 and `ClusteringGlobalParams`
(`cntClusterTOP` = TOP N, `StrongClustering` = strength, `SearchSystem`).

**inferred** The predicates are applied only when the corresponding toggle is
on; the SQL text itself is inside encrypted bodies. The oracle findings in
`clustering.md` (empty URL excluded, TOP N = `SprUrls.npp <= N`, Google =
`SearchSystem = 2`) remain the operational truth.

### 1.5 Markers

**verified (metadata)** Markers are a first-class path, not a naming trick: a
dedicated `UrlsPhrasesMarker` dictionary in `LoadForClusterization` (6704),
the `PrMarkers` flag in both settings and `ClusteringGlobalParams`,
`markersWhere`/`markersIdWhere` SQL fragments, `Clusters.Marker` (bool) on the
cluster model (45433), and a per-phrase `LeftPhraseUrls.BackColor` field
(marker highlighting is inferred).

**inferred** Markers are loaded as their own URL→phrase map and seeded before
ordinary phrases, matching the oracle observation in `clustering.md`.

### 1.6 "Новая группа" empty row

**inferred, high confidence** The row is created by code, not by a visible
literal: `Новая группа` does not occur anywhere in the dump (all UI text goes
through `String(id)`), while the cluster model carries `Parent`, `SortOrder`,
`PhraseID`, `IdUrlSite`, `idTab`, `StrongClustering` and `Marker`. The oracle
run in `clustering.md` records one empty row (`Id=1`, `Disabled=1`) per run;
the creation site is opaque.

## 2. Collection

### 2.1 Services and enums

**verified (metadata)** `Services` 33329 `{ None = -1, Google, Yandex,
WordStat }`; `SearchSystems` 213 `{ Yandex = 1, Google }`;
`GoogleParsingServices` 4293 `{ GoogleSERP, XMLRiver }`;
`YandexParsingServices` 4298 `{ YandexXML, Yandex }`;
`ParsingServicesEnum` 57984 `{ Google, Yandex, YandexXML }`;
`DevicesGoogleEnum` 77127 and `DevicesYandexRiverEnum` 77407
`{ desktop, tablet, mobile }`; `DevicesYandexXMLEnum` 77429
`{ desktop = 0, mobile = 2 }`; `WordstatColumnEnum` 43507 `{ Left, Right }`;
`WSTypes` 43528 `{ WS, WSQ, WSQE, WSSQ, WSSQE }`.

### 2.2 Error handling

**verified (ILSpy body)** `XMLRiver..cctor` 33497 is unprotected and gives the
vendor's fatal error list exactly:

```csharp
CriticalErrorsXMLRiver.Add(31);  CriticalErrorsXMLRiver.Add(42);
CriticalErrorsXMLRiver.Add(45);  CriticalErrorsXMLRiver.Add(102);
CriticalErrorsXMLRiver.Add(103); CriticalErrorsXMLRiver.Add(104);
CriticalErrorsXMLRiver.Add(105); CriticalErrorsXMLRiver.Add(106);
CriticalErrorsXMLRiver.Add(107); CriticalErrorsXMLRiver.Add(200);
```

`ExceptionsXMLRiver(int code, string text)` 33382 sets `CriticalException`
from that list. This **extends** `collection.md`: 102 and 200 are fatal in the
vendor's list, which the document did not record.

### 2.3 Transport and retry knobs

**verified (metadata)** `RiverApiClient` 33271: `GetData(url, proxy)` 2586,
`GetDataSocksProxy` 2587, `CreateRequest(proxy)` 2588,
`GetDataHttpProxy` 2589 — the transport is chosen by proxy kind (**inferred**
for the selection rule).

**verified (metadata)** `DataCollectionSettings` 43584 carries the retry,
paging and threading knobs as fields, not constants: `CntTrys`, `DelayTrys`,
`ydxDelay`, `ydxRegion`, `ydxRegionRiver`, `YdxTOP`, `YdxTOPRiver`,
`Subdomains`, `cntYdxThreads`, `cntYdxRiverThreads`, `AllowThreadsRiver`,
`FrequencyOfCheck = 100`, `SaveData = true`, `ProxyIdFor* = -1`, `WSParams`.

### 2.4 SERP request and parse

**verified (metadata)** `GoogleParser.RequestToXMLRiver(string completeUrl,
long phraseID, Proxy in_proxy, int startNpp, out string ErrorText, out int
ErrorCode, out List<DataRowStruct> rows)` 77248 and
`AddToResultRowsListByPhrase(rows, phraseID, countTop)` 77260.
`YandexParser.RequestToYandex(...)` 77581,
`GetCompleteUrlGetId(string phrase, int ydxRegion, string partnerka, string
device, int ydxTop)` 77947, `ParsingXMLResponse(string xmlString, long
phraseId)` 78007, `SaveIdToDB(long phraseID, string yxmlId,
DataCollectionSettings settingsParsing)` 78043.

`startNpp` is the paging cursor (request a start position, append), which is
the mechanism behind "TOP 20 costs two requests" in `collection.md`;
`partnerka`, `device` and `ydxTop` confirm the Yandex request parameters.
`SaveIdToDB(phraseID, yxmlId, ...)` is the delayed-Yandex id persistence
(COL-15): the request id is stored per phrase before polling.

### 2.5 Parsed row to `SprUrls`

**verified (metadata)** `DataRowStruct` 75882 is exactly the write shape:

```csharp
public struct DataRowStruct {
    public long ID_Phrase; public byte GeoMatchesYandex; public byte GeoMatchesGoogle;
    public string url; public byte npp; public string LocalPath; public string Host;
    public string Protocol; public int nps; public int prSpectr; public int prNewRes;
    public byte SearchSystem;
}
```

This confirms that `nps`, `prSpectr` and `prNewRes` are per-row SERP
attributes supplied by the parser, not derived later, and that `host` and
`protocol` are split out for `UrlsAll`.

**verified (metadata)** The single write entry is
`SERPParser.DataTableToBD(DataTable DTUrls, Dictionary<long,List<ParsingData>>
parsingData = null, ParsingTypeEnum ParsingType = ParsingTypeEnum.None, string
NameIn = "", List<Phrase> allPhrases = null)` 77016, with `ParsingTypeEnum`
75875 `{ None, ParsingTwoRegions, CollectPositions, RelatedQueries }`.

**verified (metadata)** `ParsingElement` 69748 is the per-phrase work item:
`DataRows`, `DataRowsSecond`, `IsFirstRegion`, `RegionFirstParsed`,
`RegionSecondParsed`, `PhraseID`, `Phrase`, `WSType`, `YxmlId`, `YxmlTop`,
`YxmlDevice`, `YxmlRegion`, `Page`, `PhraseRows`, `StartNpp`. The
`IsFirstRegion`/`RegionFirstParsed`/`RegionSecondParsed` triple is the
two-region mode.

**inferred** Sitelinks: `ParsingElement` carries only flat `DataRowStruct`
rows, so a nested sitelink URL is either emitted as its own row or dropped by
the parser; metadata cannot distinguish. The rule in `collection.md` (a
`<sitelink><url>` is not a position) remains authoritative.

### 2.6 Wordstat

**verified (metadata)** `WSWordsParams` 43536 with
`IsFrequencyInRange(int frequency)` 43560 and `Clone` 43572; `WSTypes` 43528
`{ WS, WSQ, WSQE, WSSQ, WSSQE }`; `WordstatColumnEnum` 43507 `{ Left, Right }`;
`ParsingElement.WSType` and `DataRowStruct` show wordstat results run through
the same `DataTableToBD` path (**inferred** for the exact table).

**inferred** `WS/WSQ/WSQE/WSSQ/WSSQE` are the five frequency kinds the docs
call base/phrase/exact/refined; the mapping to `P_N1..P_N10` is in the
encrypted body.

### 2.7 Suggestions and related questions

**verified (metadata)** `TipsParser` 79569:
`RequestToXMLRiver(PhraseParse element, string completeUrl,
CollectionParameters phrasesParams, Proxy in_proxy, out string ErrorText, out
int ErrorCode, out int countPhrases)` 79807,
`CreateTipsYandexRequest(Proxy)` 79819, `GetPhrases` 79832, `Start` 79844,
`StartParsing` 79857; `TipsParserYandex` 79872 and `TipsParserGoogle` 79905
override `CreateUrl`/`AddUrlParams`.

`RelatedSearchesParser` 79938 mirrors it: `RequestToXMLRiver` 80176,
`CreateRelatedYandexRequest(Proxy)` 80188, `GetPhrases` 80201, `Start` 80213,
`StartParsing` 80226; `RelatedSearchesParserYandex` 80241 and
`RelatedSearchesParserGoogle` 80274 override the URL building.

**verified (metadata)** `CollectionParameters` 69242 gives the exact
brute-force option set: `Location`, `Country`, `Language`, `YandexDomain`,
`CheckSpace`, `CheckWithoutSpace`, `CheckInStart`,
`CheckInStartWithoutSpace`, `CheckCyrill`, `CheckLatin`, `CheckNumbers`,
`CheckUserList`, `TipsUserList`, `Domain`, `Device`, `Deep`. `Deep` is the
depth control; the four `Check*Space`/`CheckInStart*` flags are the
"пробел в конце/в начале" variants.

**verified (metadata)** `YandexParser.CountPages(CollectionParameters)` 78818
and `GetQueryList(string query, CollectionParameters tipsParams, int page = -1)`
78878 are the paging/expansion helpers shared by tips and related searches.

### 2.8 Balance

**verified (metadata)** `XMLRiver.GetBalance()` 2595 returns `double`;
`SERPParser.SetStatusLabelXMLRiverBalance(double)` 76706 and
`Parser.UpdateBalanceRiver` 79554 push it to the status bar. The endpoint and
parse are opaque; `collection.md` documents `/api/get_balance/`.

## 3. Positions

### 3.1 Columns

**verified (metadata)** `ColumnPosition` 57703 (extends `ColumnKA`) has
`PrefixNameIn = "CPS_"`, `Settings` (`DataCollectionSettings`),
`AdvancedColumnMode`, `UrlMatchMode`, `ParsingService`, `SiteUrl`,
`ColumnFullName`; helpers `NewNameIn` 57782, `CreateNewColumn(tabId)` 57794,
`DuplicateColumn` 57806, `UpdateFullName` 57818, `Equal` 57870.

Two consequences: every position column's `NameIn` is generated with the
`CPS_` prefix (**inferred** for the numbering), and each column carries a full
`DataCollectionSettings`, so region, device, TOP and domain are per column,
not global.

**verified (metadata)** `UrlMatchModeEnum` 57962
`{ OnlyDomain, UrlStarts, FullUrl }` — the target/relevant URL matching modes.

### 3.2 Check and matching path

**verified (metadata)** `CheckPositions` 57599: `ShowForm` 57653,
`CollectionPositionsStart(List<ColumnPosition>)` 4282, event
`OnCollectionPositionsClick`. `CollectPositions` 57665:
`ShowForm(ColumnPosition, bool createNewColumn = true)` 57679,
`SaveColumnSettingsToProject` 57691.

**verified (metadata)** The matching primitives are on `SERPParser`:
`IsUrlMatch(string host, string siteURL, bool subdomain, UrlMatchModeEnum
UrlMatchMode)` 77064, `FindSinglePosition(List<DataRowStruct> phraseRows,
string siteURL, bool subdomain, UrlMatchModeEnum urlMatchMode)` 77076 →
`ParsingData`, `SitePosition(List<DataRowStruct> phraseRows,
List<URLCollectingPosition> siteURLs, bool subdomain, UrlMatchModeEnum
urlMatchMode)` 77088 → `List<ParsingData>`; `URLCollectingPosition` 69854
`{ SiteURL, URLFound, NameIn }`.

So the model is: iterate the parsed SERP rows of a phrase, compare each row's
host/url against a configured `SiteURL` under one of the three modes, with
subdomain as a separate boolean, and emit one `ParsingData` per matched
target. This is **verified (metadata)**; the comparison code is opaque.

**verified (metadata)** `ParsingData` 75863 `{ byte GeoValue; int
PositionValue; string FoundUrl; int Nps; string NameIn }` — the position
result record written per column.

### 3.3 Write and history

**verified (metadata)** `PositionData` 57990 `{ int PhraseID; string NameIn;
DateTime Date; int Value }`, matching the `Positions` table columns.

**verified (metadata)** `DataTableToBD(..., ParsingTypeEnum.CollectPositions,
NameIn, ...)` 77016 is the write entry for position collection, and
`ParsingTypeEnum.CollectPositions` is a distinct mode from SERP collection.
`PositionsChangesChart` 58008 (`CreateChart(phraseId, nameIn)` 4304,
`ShowForm` 4305) builds the history chart from the same `(phraseId, NameIn)`
key.

**inferred** `Value = PositionValue` (1..TOP, with the vendor's 101 sentinel
for "outside TOP"); the sentinel comes from the vendor samples in
`positions-niche.md`, not from metadata.

## 4. Cross-check against the existing protocols

| Question | What this wave adds |
| --- | --- |
| CLU strength / TOP N | `cntClusterTOP` and `StrongClustering` confirmed as parameters of the algorithm (`ClusteringGlobalParams`); the predicate text is opaque, so the oracle rules in `clustering.md` stand. |
| CLU excluded columns | New: the exact predicate names exist as SQL fragments — `nps`, `prSpectr`, `prNewRes`, main page, Yandex services, `ListUrls`, markers. This answers "which columns are filtered" at the design level. |
| CLU modes | Enum values confirmed (`Soft=1, Hard=2, Middle=3`); the three `ExtendSemantic` overloads show the right-tree representation each mode uses. Loop bodies remain opaque. |
| COL error handling | Vendor fatal list is now exact: `31, 42, 45, 102, 103, 104, 105, 106, 107, 200`. `collection.md` should treat 102 and 200 as fatal. |
| COL paging | `startNpp` + `countTop` confirm the cursor model behind TOP-N request counts. |
| POS matching | `UrlMatchModeEnum { OnlyDomain, UrlStarts, FullUrl }` plus `IsUrlMatch`/`FindSinglePosition`/`SitePosition` confirm the matching model and per-column settings. |

## 5. What remains opaque

- All algorithm bodies (Hard/Middle/Soft loops, seed order, tie-breaks,
  migration). They are encrypted IL; only signatures and the oracle runs
  constrain them.
- The SQL text behind `ClusteringQuery.*Where` and which toggle enables which
  predicate.
- The Wordstat frequency-kind to `P_Nx` mapping (`WSTypes` exists; the mapping
  is in code).
- Sitelink handling in the SERP parser.
- The `Новая группа` creation site and its literal.
- The id-to-code table: no static table exists in the DLL; ILProtector
  resolves ids at runtime, so Ghidra cannot name `FUN_*` after a method.
