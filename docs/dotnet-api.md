# KeyAssort .NET API map (reflection dump)

Reverse-engineering notes for the open-source clone. Everything here was obtained
with **reflection only** (`[Reflection.Assembly]::LoadFrom` + `GetTypes` +
`GetCustomAttributesData`). Reflection exposes metadata — type names, signatures,
fields, attributes, P/Invoke declarations — but **not method bodies**. No IL was
decoded for this document; the few behavioural facts below that are not visible in
metadata were obtained by *calling* the public API at runtime (marked
**[runtime probe]**) or are explicitly marked as hypotheses.

Raw artefacts produced by the same run:

| File | Content |
|---|---|
| `docs/dotnet-types.json` | 24.8 MB machine-readable dump: 8 199 type records with full member signatures, attributes, constants, assembly refs, resources |
| `docs/dotnet-dump.txt` | 7.5 MB readable dump: namespace index, then one block per type in C#-ish notation |
| `tools/dump_dotnet_api.ps1` | the generator (UTF-8 **with BOM**, PowerShell 5.1) |

Regenerate with:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\dump_dotnet_api.ps1
```

The script never writes to the application folder; it only reads
`KeyAssort.exe` and the DLLs next to it.

---

## 1. Assembly metadata

| Property | Value |
|---|---|
| Path | `%LOCALAPPDATA%\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe` |
| Size / SHA-256 | 10 685 784 bytes / `e3ac398e95368d46c74c70202e9fa786bf29dce2e380270015fe8ae1e4152786` |
| Assembly name | `KeyAssort, Version=3.1.9825.30133, Culture=neutral, PublicKeyToken=null` (not strong-named) |
| Module MVID | `58c2a727-ae2d-408c-91bf-72c6850d2bdb` |
| Image runtime | `v4.0.30319` (CLR 4) |
| Compiled target | `TargetFrameworkAttribute = .NETFramework,Version=v4.8` |
| `AssemblyFileVersion` | `3.1` |
| ClickOnce identity (`KeyAssort.exe.manifest`) | `KeyAssort.exe, version 3.2.5.121, publicKeyToken 5760b4ae34c99e68, language ru, msil` |
| Entry point | `KeyAssort.Program::Main` (`[STAThread]`) |
| `InternalsVisibleTo` | `KeyAssortTest` |
| Assembly GUID | `b47f0643-20e1-4416-9260-e2872b980b41` |
| Neutral resources language | `ru` |
| Copyright attribute | `Copyright c KeyAssort 2026` |
| Types / exported types | 8 199 / 397 |
| Members (all types) | 27 995 methods, 7 000 fields, 838 properties |

Assembly-level attributes are listed in full in `dotnet-types.json` →
`assemblyAttributes`, and in the header of `dotnet-dump.txt`.

### 1.1 The assembly is packed — most "types" are noise

Of the 8 199 types only **488** are real code; ~7 700 are artefacts:

* `KeyAssort.DAL.LeftTabDAL+a`, `+b`, … `+z`, `+0` … — private nested delegates whose
  `Invoke` signature always starts with the declaring type
  (`Void Invoke(KeyAssort.DAL.LeftTabDAL, System.String, System.Int32)`). One such
  delegate exists per protected method.
* Native stubs `KeyAssort32.dll` / `KeyAssort64.dll` (PE32 / PE32+, **no CLR header**,
  internal DLL name `Protect32.dll` / `Protect64.dll`, exactly one export `P0`) are
  shipped but **not referenced by any managed metadata** (no `DllImport`, no
  `AssemblyRef`, no string in `#US`).

That combination — one native stub exporting `P0`, plus per-method delegate thunks —
is the signature of **ILProtector** (the string `ILProtector` also appears in the
native DLLs). Practical consequences for the clone:

* metadata (names, signatures, attributes) is intact — that is why this dump works;
* method bodies may be stored encrypted/compressed and are replaced at runtime by a
  call through the thunk delegate, so IL reading is only reliable for the *unprotected*
  methods (e.g. property getters/setters, which are plain `ldarg/ret` — the dump's
  `ilSize` confirms: 36–40 bytes each);
* `ilSize` in the dump is the size of the on-disk body and is **not** a complexity
  metric for protected methods.

Ignore every type whose name matches `^<>`, `^[a-z0-9]{1,2}$`, `^<.*>d__\d+$` when
reading the API.

### 1.2 Deployment layout (ClickOnce, `language=ru`)

```
KeyAssort.exe                     main assembly (packed)
KeyAssort.exe.config              app config (see §2)
KeyAssort.exe.manifest            ClickOnce manifest: file list + hashes
KeyAssort.manifest                application manifest (trustInfo, asInvoker)
KeyAssort32.dll / KeyAssort64.dll ILProtector native stubs (P0)
KeyAssort.resources.dll  (en/)     satellite resources
System.Data.SqlServerCe.resources.dll (ru/)
UpdateDBv3.db                     SQLite DB with the project/settings DDL scripts
x86/SQLite.Interop.dll            native SQLite (32-bit)
x64/SQLite.Interop.dll            native SQLite (64-bit)
Resources/OpenSans-Regular.ttf    UI font
Resources/Regions.txt             region list for Yandex/Google targeting
Logo.ico
```

Third-party assemblies shipped (versions from `KeyAssort.exe.manifest`):
`DocumentFormat.OpenXml 2.5.5631.0`, `EPPlus 4.1.0.0`, `ErikEJ.SqlCe 2.1.6.15`,
`FlatTabControl 1.0.9825.30130`, `Geckofx-Core 45.0.34.0`, `Geckofx-Winforms 45.0.34.0`,
`HtmlAgilityPack 1.11.26.0`, `Ionic.Zip 1.9.1.8`, `KA_TabControl 1.0.0.0`,
`Newtonsoft.Json 12.0.0.0`, `ObjectListView 2.9.1.30130`, `OpenXml.Excel.Data 1.0.0.0`,
`Salient.Data 1.0.0.0`, `System.Data.SQLite 1.0.118.0`,
`System.Data.SqlServerCe 3.5.1.0`, `socks5 1.0.0.0`, `xNet 3.3.2.0`.

`KeyAssort.exe`'s own `AssemblyRef` table (30 entries, full list in the JSON) does
**not** contain `EntityFramework`, `EntityFramework.SqlServer`, any `IKVM.*`,
`HtmlAgilityPack` or `Salient.Data` — those are either referenced indirectly by the
libraries above or left over in the config.

---

## 2. Configuration

### 2.1 `KeyAssort.exe.config`

* `<startup supportedRuntime version="v4.0" sku=".NETFramework,Version=v4.5"/>`
* `<entityFramework>` registers `System.Data.SqlClient` and
  `System.Data.SQLite.EF6` providers — **but `EntityFramework.dll` is not shipped**
  and no type in the dump references EF. Treat the section as vestigial: the data
  layer is plain ADO.NET over `System.Data.SQLite`.
* 12 `bindingRedirect`s for `IKVM.Runtime`, `IKVM.OpenJDK.*` `8.1.5717.0` — no IKVM
  assembly is shipped either; also vestigial.
* `<userSettings>` for `KeyAssort.Properties.Settings` (15 window-layout values:
  `Top, Left, Width, Height, SplitDistance, Proxy*Width, ProcLeftTreeFontSize,
  ProcRightTreeFontSize, WindowState`). The .NET class
  `KeyAssort.Properties.Settings : ApplicationSettingsBase` exists in the dump with
  exactly those properties; it only stores window geometry.

### 2.2 Application settings that *do* matter

Real settings are not in the config file. `KeyAssort.GlobalParams` (static) holds
nested settings classes; the field names show what is persisted in a separate
settings database:

```
KeyAssort.GlobalParams+DBConnectionStrings
    ConnectionParamDataSource      ConnectionDopParam        ConnectionDopParamCE
    SettingsDataSourceConnection   SettingsFileNameDB        PasswordSettingsDB
    CurProjectConnectionString     CurProjectConnectionStringCE
    UpdatesDataSourceConnection
KeyAssort.GlobalParams+GeneralSettings
    ShowToolTip LogToFile HeadersInFilter prExportTop10 TopForExport
    prShowNumMainPages prShowColRelevantPage URLRelevantPage prShowColumnComment
    LeftRenameBySort UserIdForEncryption MinimizeToTray AskClusteringParameters
    StopWordsGlobal SortOptionLeft/Right backColor1..8 LefColumnsWidth RightColumnsWidth
KeyAssort.GlobalParams+ClusteringSettings
    ClusteringGroup StrongClustering TypeCluster Migration PrMarkers prSiteClustering
    cbTOPClusterText notYandexServ notMainPage notNPS notSpectr notNewRes prListUrls
    prExtendSemantic cntClusterTOP
KeyAssort.GlobalParams+ProxySettings, +AntigateSettings
```

`PasswordSettingsDB` strongly suggests the settings SQLite file is password-protected;
`UserIdForEncryption` is mixed into per-user encryption of exported/licence data.

### 2.3 `UpdateDBv3.db` (shipped, read-only)

Plain SQLite 3 database with the DDL KeyAssort itself executes:

| Table | Rows | Purpose |
|---|---|---|
| `ScriptsCreateDB(npp, ScriptText)` | 33 | `CREATE TABLE …` for a **new project**, in execution order |
| `Scripts(ID, Version, ScriptText)` | 9 | DDL for the **settings** database |
| `ScriptsUpdateDB(Version, ScriptText)` | 15 | project schema migrations, version 2 … 16+ |
| `ScriptsCE`, `ScriptsUpdateDBCE` | 20 / 165 | same for the legacy SQL Server Compact storage |

`KeyAssort.DAL.UpdateDAL` opens this file (`ConnectionUpdates`) through
`OpenConnectionUpdates()` and exposes `GetCreatePorjectScripts()` (sic) and
`GetUpdateSetupDBScripts(version, tableName)`. This is the authoritative source for
"what a fresh project must look like" — the same DDL that `docs/schema.sql`
documents, and it confirms the project DB schema version chain
(`Properties.VersionProjectDB`).

---

## 3. Namespace / type inventory

Counts below exclude protector thunks and compiler-generated closures. Full lists:
`dotnet-dump.txt` → "TYPE INDEX BY NAMESPACE".

| Namespace | Real types | Role |
|---|---:|---|
| `KeyAssort` | 72 | app shell: `MainForm`, `Program`, `Tab`, `LeftTab`, `RightTab`, tab controls, enums (`TypeTab`, `SearchSystems`, `SpecialTabIds`, `SortOptions`), `GlobalParams`, `ClusteringQuery`, `ProjectDBUtility`, `Language`, `Regions` helpers |
| `KeyAssort.View` (+ `.Dialogs`, `.Helpers`) | 36 | ~30 `frm*` dialogs (setup, compare, trash, stop words, notifications, log, chart, geo dependency, …) |
| `KeyAssort.Controls` | 25 | custom WinForms controls (tab controls, filter row, tip/notification controls, progress bar, column settings) |
| `KeyAssort.Parsing` (+ `.SERP`, `.Wordstat`, `.CollectPhrases`, `.Tips`, `.RelatedSearches`, `.Dialogs`) | 69 | SERP scraping/API (Google, Yandex, Yandex.XML/XMLRiver), Wordstat, proxies, captcha services |
| `KeyAssort.DAL` (+ `.MSSQLCE`, `.ConvertToSQLite`) | 27 | data access layer (see §4.2) |
| `KeyAssort.Model` (+ `.Find`, `.StopWords`, `.ImplicitDuplicates`, `.ClusteringSettings`, `.CollectPositions`, `.ColumnSettings`, `.GeoDependency`, `.Notifications`, `.Trash`, `.ProjectDBInfo`, …) | 85 | domain model + per-feature models |
| `KeyAssort.Clustering` | 14 | clustering engine (soft/middle/hard) |
| `KeyAssort.Import` (+ `.ImportKeyAssort`, `.ImportKeyCollector`, `.ImportPositions`, `.ImportUrls`, `.Utils`, `.Views`, `.Intarfaces`) | 46 | every import path |
| `KeyAssort.Export` | 13 | xlsx / xml(KeyCollector) / txt export |
| `KeyAssort.Filter` | 10 | column filter model (`FilterSettings`, `FilterSettingRow`, comparison enums) |
| `KeyAssort.UndoRedo` | 7 | undo/redo stack objects |
| `KeyAssort.Utils` | 14 | DPI, fonts, reinstaller, watchdog, shell helpers |
| `KeyAssort.Extensions` | 10 | WinForms extensions, COMBOBOXINFO |
| `KeyAssort.Security` | 2 | `Encryptor`, `LicenseData` |
| `KeyAssort.Params` | 7 | collection settings, Wordstat column enums |
| `KeyAssort.VersionUpdate` | 3 | `Updater`, `UpdaterCE`, `ProjectUpdateCE` |
| `KeyAssort.XMLRiver` | 4 | XMLRiver API client |
| `KeyAssort.Regions` | 4 | region/city catalogs |
| `<global>` | 7 | `LicenseDataGenerator`, `SearchSystems`, `SortOptions`, `Statuses*`, `TypeTabsSet`, anonymous types |
| `Anticaptcha*`, `RuCaptcha_API` | 20 | third-party captcha clients (sources vendored into the exe) |
| `Microsoft.Office.Interop.Excel` | 4 | interop stubs (COM not required at runtime) |
| `Unicode`, `System.Threading` | 3 | helpers |

---

## 4. Key classes

### 4.1 `KeyAssort.Security`

```csharp
public class Encryptor {                       // static-only usage
    private static readonly string Passphrase; // <- "c7pDHc4CJ6"   [runtime probe]
    private static Aes _Aes;                   // AES-128, CBC, PKCS7 [runtime probe]
    public static string Encrypt(string plainText);
    public static string Decrypt(string cipherText);
}

public class LicenseData {                     // DTO
    public string ShortLic { get; set; }
    public long   Timestamp { get; set; }
    public string ShortSignature { get; set; }
}

public static class LicenseDataGenerator {     // global namespace
    private static readonly byte[] AppSalt;
    public static LicenseData GenerateLicenseData(string fullLicense, string userId);
    private static string GetShortLicenseId(string fullLicense);
    private static string ComputeHmacSha256(string data, byte[] key);
}
```

**Recovered crypto parameters [runtime probe, verified byte-for-byte]**

```
algorithm : AES-128-CBC, PKCS#7 padding
key       : ASCII("c7pDHc4CJ6") followed by 6 NUL bytes  (16 bytes)
IV        : ASCII("karatedoshotokan")                     (16 bytes)
output    : Base64 of the ciphertext (no MAC, no IV prefix, deterministic)
```

Verification: `Encryptor.Encrypt("test phrase")` returns `NNCwlzN1x/j9m39nEZj3NA==`,
which is exactly what `System.Security.Cryptography.Aes` produces with the parameters
above (`Aes.Create()` + those key/IV + CBC/PKCS7 + Base64). Same plaintext always
yields the same ciphertext — the clone can therefore reproduce/verify project data
without any native code.

**Where it is used:** `KeyAssort.Model.Phrase` keeps the phrase text in
`_EncryptedName` / `_DecryptedName` and exposes `EncryptedName`, `DecryptedName`,
`Name`; `KeyAssort.Model.ResTree` does the same for `EncryptedNameGroup` /
`DecryptedNameGroup` / `NameGroup`. So phrase and group names are stored encrypted in
the project database, matching the `[ENC]` annotations in `docs/schema.sql`.
`LicenseData` is the licence file format (HMAC-SHA256 over licence data with an
embedded salt).

### 4.2 Data access layer (`KeyAssort.DAL`) — raw ADO.NET over SQLite

There is **no ORM**. Every DAL class derives from `KeyAssort.DAL.DAL`, which holds a
single static `System.Data.SQLite.SQLiteConnection` and a writer lock:

```csharp
public class DAL : IDisposable {
    public static SQLiteConnection Connection;
    public static object LockWriter;
    public static void InitConnection();  public static void OpenConnection();
    public static void CloseConnection();
    public static LockedTransaction BeginTransaction(IsolationLevel isolationLevel = (IsolationLevel)4096); // ReadCommitted
    public long GetNextID(string TableName, string NameColumnId = "id");
    public void DelDisabledRows();  public void ClearDatabase();  public bool CheckDatabaseErrors();
    public void ExecuteNonQueryScript(string scriptText);
    public Dictionary<string,string> GetMapParamsImp(bool prImp = false, bool needParamNameNew = false);
}

public sealed class LockedTransaction : IDisposable {   // SQLiteTransaction + monitor lock
    public SQLiteConnection Connection { get; }  public IsolationLevel IsolationLevel { get; }
    public SQLiteTransaction Inner { get; }
    public void Commit();  public void Rollback();
}
```

Per-domain DALs (all `: DAL`):

| Class | Responsibility (from signatures) |
|---|---|
| `LeftTabDAL` | the **clusters** tree (`TypeTab.LeftTab`): `GetAllLeftDataByTab(idTab, startCluster)`, `GetClustersDict`, `InsertNewCluster(id, name, idTab, IdUrlSite=-1, StrongClustering=0)`, `ReNameCluster`, `AddListCluster(Dictionary<int,StCluster>, LeftIdTab, StrongClusteringOld, StrongClusteringNew)`, `UpdateListClusters`, `AddInItemFromLeft/FromRight(...) : Task<bool>`, `SetURLforClustering`/`GetURLforClustering`, `SetClustersVisible`, `SetClustersDisable`, `OffVisibleClusters`, `SortOrderUpdate`, `SetPhraseParameter`, `ChangingPhraseParameter`, `GetCountPhrasesInTab`, `GetCountGroupsInTab`, `ResetСlusteringOfTab`, `DeletePhrasesOfTab` |
| `RightTabDAL` | the **results** tree (`ResTable`): `GetAllRightDataByTab`, `AddNewGroup(parentId, nextSortOrder, idTab, groupName)`, `GetNextSortOrderByTab`, `UpdateSortOrder`, `EnsureBasket(idTab)`/`GetBasket` (special "basket" node), `ResTreeDisable`, `GetParentId`, `AddItemFromRight/Groups/Phrases`, `AddInItemFromLeft`, `GetColorsTab`, `IsSearchResultsReady` |
| `PhrasesDAL` | phrase CRUD/import: `AddPhrasesFromDataTable(DataTable, colPhrase, idTab, prUpdateParams, out CntAlreadyExist, out cntUpdateRowsParams, UpdateStructureOnDuplicatePhrases, ImportPhrasesWithStructure, TypeTab)`, `AddPhrasesWithParamsToProject`, `SavePhrasesIntoDB`, `CheckExistsPhrases`, `GetPhrasesInTrash`, `SetMarkerPhrase/Cluster`, `PhraseDisableList`, `GetUrlsByPhrase`, `UpdateGeoMatches`, `ChangesPositions`, `GetCountPhrasesTab`, `DeleteForCollection` |
| `TabsDAL` | tab table: `GetTabsFromDB`, `InsertTabsToDB(name, TypeTab, position)`, `GetTypeTabTab`, `RenameTab`, `RemoveTab`, `TabDisable`, `UpdateTabsPositions`, `GetNextTabId` |
| `SettingsDAL` | **separate** settings SQLite DB (`ConnectionSettings`): `AddParamToSettings`, `GetParamValue`, `GetParamValueDefalut`, `SetParamValue`, `GetProxyById`, `ExecuteNonQueryScript` |
| `UpdateDAL` | **separate** `UpdateDBv3.db` (`ConnectionUpdates`): `GetLastVersionDB`, `GetCreatePorjectScripts`, `GetUpdateSetupDBScripts(version, tableName)` |
| `PositionsDAL` | position tracking / statistics: `InsertPositions(SearchSystems, List<PhraseParsingResult>)`, `GetPhrasePositionValues*`, `GetPercent`, `GetAverageValue`, `GetDictionaryPositions`, `GetPositionCollectionDates`, `SaveTargetURL`, `DeleteOldPositions`, `PositionExists` |
| `SprParamsDAL` | per-column parameter storage: `SaveColumn(nameIn, name, WSTypes)`, `GetDictWSColumnsMapping`, `ClearParamDataByTab/ByList`, `Delete*Column*` |
| `StopWordsDAL`, `ImpDuplDAL`, `AutoCollectDAL`, `LogDAL`, `NotificationsDAL`, `UndoDAL`, `YxmlDAL`, `ColumnsSettingsByTabsDAL`, `ProjectSettingsDAL` | stop-word lists, implicit duplicates, auto-collection columns, log, notice board, undo stack, XMLRiver settings, column settings, project properties |
| `MSSQLCE.*` (`DAL_CE`, `PhrasesDAL_CE`, `TabsDAL_CE`, `SettingsDAL_CE`, `SprParamsDAL_CE`, `ProjectSettingsDAL_CE`) | legacy SQL Server Compact implementation of the same surface (`System.Data.SqlServerCe` 3.5.1 + `ErikEJ.SqlCe`) |
| `ConvertToSQLite.ProjectToSQLiteDAL`, `SettingsToSQLiteDAL` | one-way migration from the old `.sdf` storage to SQLite |

`KeyAssort.ClusteringQuery` is a static class holding SQL fragments used to build
cluster queries: `sortOrderSQL`, `markersWhere`, `markersIdWhere`,
`notYandexServWhere`, `notMainPageWhere`, `notNPSWhere`, `notSpectrWhere`,
`notNewResWhere`, `notListUrlsWhere`, `LeftJoinListUrls`. These are `static readonly`
strings (values not visible via reflection) — the names map 1:1 to the
`ClusteringSettings` checkboxes (`notYandexServ`, `notMainPage`, `notNPS`, …) and to
columns in `SprUrls`/`UrlsAll`.

### 4.3 Domain model (what a project row actually contains)

```csharp
public class Phrase : DynamicObject {          // KeyAssort.Model
    public long Id;  public long ParentId;  public long TargetURLId;
    private string _EncryptedName, _DecryptedName;
    public string EncryptedName {get;set;}  public string DecryptedName {get;set;}
    public string Name {get;}                        // decrypts
    public decimal GeoMatchesYandex, GeoMatchesGoogle;
    public decimal CntMainPages_Y, CntMainPages_G, CntMainPage;
    public decimal P_N1..P_N10;   public DateTime P_N1Date..P_N10Date;
    public string  P_S1..P_S10;
    private readonly Dictionary<string,int> _properties;   // dynamic per-column access
}

public class Clusters {                        // KeyAssort.Model
    public Phrase PhraseObj; public string Phrase; public long PhraseID;
    public int ClusterID; public List<Clusters> Childrens; public Clusters Parent;
    public bool IsCluster; public int IdUrlSite; public string NppUrlSite;
    public int CountItems; public int idTab; public decimal CntMainPage;
    public bool Marker; public decimal P_N1..P_N10; public string P_S1..P_S10;
    public decimal GeoMatchesGoogle, GeoMatchesYandex;
    public bool isFiltered; public CheckState Checked; public int SortOrder;
    public int ColorItem; public bool IsIdUrlSite; public int StrongClustering;
    public string RelevantPage;  public string RelevantPage_Y, RelevantPage_G;
    public bool IsFilter(FilterSettings f); public bool IsFilterColor(Color c);
    public int CompareTo(Clusters other, string field);
}

public class ResTree {                         // results-tree node (ResTable)
    public int Id; public int ParentID; public bool IsGroup;
    public int IdUrlSite; public string NppUrlSite;
    public string EncryptedNameGroup {get;set;}  public string DecryptedNameGroup {get;set;}
    public string NameGroup {get;}
    public Phrase PhraseObj; public string Phrase; public long phraseID;
    public string Comment; public string RelevantPage, RelevantPage_Y, RelevantPage_G;
    public decimal CntMainPage; public decimal P_N1..P_N10; public string P_S1..P_S10;
    public bool isFiltered; public string CountItems; public int cnt_groups, cnt_phrases;
    public int SortOrder; public int colorItem; public int IdTab; public CheckState Checked;
}

public class Tabs { public int Id; public string Name; public TypeTab TypeTab;
                    public int OrderId, Position, PhrasesCount, GroupsCount, CollectedData;
                    public bool IsSelect, IsVisible;
                    public Dictionary<SearchSystems,int> CountСollectedPhrases;
                    public Dictionary<WSTypes,int> CountСollectedPhrasesWordstat; }
```

`TypeTab` (the tab kind) is `LeftTab = 0` (clusters), `RightTab = 1` (results),
`StopWordsTab = 2`, `ImplDuplTab = 3`, `None = -1`. `SpecialTabIds` are negative row
ids: `IdTabStopWords = -1`, `IdTabImplDupl = -2`. `SearchSystems` is
`Yandex = 1`, `Google = 2`; per-engine values are stored in paired columns
(`…_Y` / `…_G`, `CntMainPage_Y/G`, `GeoMatchesYandex/Google`).

`KeyAssort.Model.ProjectDBInfo.TableColunmProperty` and `IndexProperty` are the
schema-introspection DTOs (`Column_name, Data_type, Character_maximum_length,
Is_nullable, Column_default, Autoinc_seed, Autoinc_increment` /
`Table_name, Column_name, Index_name, Unique`) — the app reads
`sqlite_master`/`PRAGMA` to migrate old projects.

### 4.4 Clustering

```csharp
public abstract class Clustering {
    public ClusteringGlobalParams ParamsClast;
    public int LeftIdTab, RightIdTab; public string UrlSiteCluster;
    public bool isGroupClastering; public int idGroupClastering {get;set;}
    public ProgressReporter progressReporter;
    public Action<Dictionary<int,StCluster>, List<int>, ClusteringGlobalParams> Show_frmNewGroup;

    public bool LoadForClusterization(int clusterID,
        Dictionary<int,HashSet<int>> UrlsPhrases,
        Dictionary<int,HashSet<int>> UrlsPhrasesMarker,
        Dictionary<int,HashSet<int>> PhrasesUrls);
    public bool LoadForClusterizationSite(int clusterID, Dictionary<int,int> ResultPhraseClaster,
                                          Dictionary<int,int> ResultClasterUrl);
    public bool FormulateClustersList(int clusterID, Dictionary<int,int> ResultClaster,
                                      Dictionary<int,StCluster> ListClasters);
    public bool AddListCluster(Dictionary<int,StCluster> ListClasters);
    public bool UpdateListClusters(Dictionary<int,StCluster> ResultPhraseClaster);
    public Task<bool> Clusterings(int clusterID);          // async driver
    public abstract bool Clusterization(int clusterID);
    public abstract bool ClusterizationForSite(int clusterID);
    public abstract void ExtendSemantic(int clusterID);
}

public class ClusteringHard   : Clustering { /* + Clusterization(UrlsPhrases, UrlsPhrasesMarker, PhrasesUrls, ResultPhraseClaster),
                                                 ExtendSemantic(List<LeftPhraseUrls>, List<RightUrlsGroups>, Dictionary<int,int>) */ }
public class ClusteringMiddle : Clustering { }
public class ClusteringSoft   : Clustering { }

public enum ClusteringTypeEnum { Soft = 1, Hard = 2, Middle = 3 }
public struct ClusteringGlobalParams { ClusteringTypeEnum TypeCluster; bool Migration, PrMarkers;
                                       int cntClusterTOP; bool prExtendSemantic; SearchSystems SearchSystem;
                                       int StrongClustering; Clusters ClusteringGroup {get;set;} }
public struct StCluster { int Id; int IdUrlSite; string Name; }
public struct LeftPhraseUrls { int IdPhrase; string Phrase; int BackColor; HashSet<int> UrlsPhrase; }
public struct RightUrlsGroups { int IdUrl; int IdGroup; }
public struct PhraseCnt { int IdPhrase; int count; }
```

The data flow is clear from the signatures: load phrase→URL sets (`SprUrls`/`UrlsAll`)
for a tab, cluster by URL overlap (soft/middle/hard = aggressiveness), produce
`Dictionary<phraseId, clusterId>`, materialise `StCluster` records, write them with
`AddListCluster` (which creates `Clusters` rows and updates `Phrases.Cluster`).
"Site clustering" (`ClusterizationForSite`, `UrlSiteCluster`) groups by target site
instead of by phrase. `ExtendSemantic` matches existing right-tab groups against
left-tab phrases.

### 4.5 Import / export

Import (`KeyAssort.Import.*`) — abstract base `Import` with `Task ImportAsync()` /
`Task ImportToProject()`, progress events, duplicate counter:

* `ImportTXT` (`fileName`, `codePage`) — delimited text, code-page selectable
  (`frmSelectCodePage` exists for this);
* `ImportClipboard` — paste from clipboard;
* `ImportMain`, `ImportLib`, `UrlsImport` — orchestration;
* `ImportPositions` (`ImportFromCSV`, `ImportFromExcel`, `ImportedPosition`) — position
  history import;
* `ImportUrls` (`ImportUrlsFromCSV`, `ImportUrlsFromXLSX`) — target URL lists;
* `ImportKeyAssort` (`DALImportKeyAssort`, `ImportKeyAssort`) — **import from another
  KeyAssort project**; `ImportLib` shows the merge algorithm: read
  `Phrases`/`Clusters`/`ResTable` as `DataTable`, build id remap dictionaries
  (`mappingPhrases`, `mappingTabs`, `mappingClusters`), then
  `InsertPhrases` → `InsertClusters` → `InsertResTable` → `InserClustersStructure` /
  `InsertResTableStructure`;
* `ImportKeyCollector` (`ImportKK`, `KKGroups`, `KKKeywords`, `KKSearchEngines`,
  `ImportKKTypes`, `ListColumnsKK`) — KeyCollector XML/project import.

Export (`KeyAssort.Export.*`) — abstract `BaseExport(TreeListView tlv)` with
`abstract Task Export()`; the UI picks the variant with
`Controls.ExportTypes { KK = 0, Excel = 1, TOP = 2, Positions = 3 }`. Concrete:
`ExportToExcel` (EPPlus/OpenXML, style sheet with
per-color fills, `dictSprUrls_1..10` caches), `ExportPositions`, `ExportTop`,
`ExportXmlFormatKC` (`GetGroups(ResTree)` → XElement; nested `PhraseParamsXML {Name,
Label, DataType}` — the KeyCollector XML schema), `StyleSheet`, `Utility`,
`WorksheetInfo`, `BorderTypes`.

### 4.6 UI / application shell

`KeyAssort.MainForm` (231 methods, 154 fields) is the whole application: menu
(create/open/save project, import submenu for txt/excel/clipboard/positions/urls/KK/KA,
export, setup, help, last-projects list), `LeftTabControl`/`RightTabControl`
(`KA_TabControl.TabControlX`), `Tab` instances per tab, `frmTop` (SERP buttons),
`FrmGroupClusteringResult`, `FilterControl`, `ColorSelectContextMenu`,
`ProgressBars`, tray icon, `UiHangWatchdog`.

Async state machines in the dump name the top-level flows directly:
`CreateNewProject`, `OpenExistProject`, `OpenLastProject`, `UpdateProjectVersionAsync`,
`RefreshAllTabsAsync`, `CreateTabs`, `ReCreateTab`, `RunClustering`,
`btnClusterization_Click`, `ImportAll`, `ExportKeyCollectorToolStripMenuItem_Click`,
`SaveProjectToolStripMenuItem_Click`, `LoadSettings`, `MainForm_Shown`.

Undo/redo is a first-class feature: `UndoRedo.UndoRedoMain`, `UndoElement`,
`ClustersUndo`, `PhrasesUndo`, `ResTableUndo`, `TabsUndo`, `ParValueImpUndo`
persisted through `DAL.UndoDAL` (toolbar `btnUndo`/`btnRedo`).

Filtering is client-side over loaded models: `Filter.FilterSettings` +
`FilterSettingRow(SearchModeFilterEnum, filterText, level, countWords,
ComparisonTypeEnum, MoreLessEnum, OtherTypesComparisonsEnum, isNumeric)` with
`CriterionIsMet(phrase, fieldValue)` and helpers `Cyrillic/Latin/Numbers/Symbols/
WordRepetitions`; `Clusters.IsFilter` / `ResTree` filtering calls into it.

### 4.7 Parsing (out of scope for the clone MVP)

`KeyAssort.Parsing.*` covers SERP collection (Google via Geckofx browser, Yandex via
XMLRiver/Yandex.XML API), Wordstat frequency/words, related searches, tips, proxies
(`Proxy`, `SocksProxy`, `Socks5ClientConnect`), captcha (`Anticaptcha`, `RuCaptcha_API`,
`frmBrowser` with Geckofx). `DataCollectionSettings` holds thread counts, retries,
delays, region ids, TOP depth per search system.

---

## 5. Data-flow hypotheses

Confidence: **A** = directly implied by signatures/attributes, **B** = strongly
suggested, **C** = inference.

1. **Startup (A).** `Program.Main` → `SetProcessDPIAware()` → `MainForm` →
   `GlobalParams.LoadSettings()` / `LoadProjectSettings()` → `SettingsDAL.InitConnection()`
   (separate settings SQLite DB, `PasswordSettingsDB`) → last project from
   `LastProjectsToolStripMenuItem` → `OpenExistProject`.
2. **Project open (A/B).** The chosen file path becomes
   `GlobalParams.DBConnectionStrings.CurProjectConnectionString`, then
   `DAL.InitConnection()`/`OpenConnection()` creates the static `SQLiteConnection`.
   `UpdateDAL.GetLastVersionDB()` compares `Properties.VersionProjectDB` with the
   scripts in `UpdateDBv3.db`; `MainForm.UpdateProjectVersionAsync` runs
   `ScriptsUpdateDB` migrations before the UI loads. Old SQL-Server-Compact projects
   are detected (`CurProjectConnectionStringCE`) and converted by
   `ConvertToSQLite.*` (`ProjectUpdateCE`/`UpdaterCE`).
3. **Tree load (A).** `TabsDAL.GetTabsFromDB()` → for each tab
   `LeftTabDAL.GetAllLeftDataByTab` / `RightTabDAL.GetAllRightDataByTab` →
   `Clusters`/`ResTree` object graphs → `ObjectListView.TreeListView` in `Tab`.
   Names are decrypted on read (`Phrase.DecryptedName`, `ResTree.DecryptedNameGroup`).
4. **Phrase write path (A/B).** Import produces a `DataTable`; `PhrasesDAL.
   AddPhrasesFromDataTable` maps columns through `GetMapParamsImp()` (a
   `Dictionary<columnName, paramName>` from `ColumnsSettings`), writes `Phrases` +
   `ParValueImp` rows, encrypting the phrase text first (`Encryptor`), and optionally
   rebuilds the tree (`UpdateStructure*`).
5. **Clustering (A/B).** `MainForm.RunClustering` → `frmClusteringSettings` →
   `ClusteringSettings` → `Clustering` subclass → `LoadForClusterization` (URL sets
   from `SprUrls`/`UrlsAll`) → `Clusterization` → `FormulateClustersList` →
   `AddListCluster` (DB write) → `MainForm.RefreshRightTab`. `StrongClustering`
   (1..3) selects the aggressiveness preset; `ClusteringQuery` supplies the SQL
   filters (markers, "not main page", "not NPS", "not spectr", "not new results").
6. **Positions (A).** `PositionsDAL.InsertPositions` stores parsed SERP positions per
   phrase/engine/date; `GetPercent`, `GetAverageValue`, `GetPhrasePositionValues*`
   feed the statistics views and `ExportPositions`.
7. **Undo (B).** Every destructive tree operation pushes an `UndoElement` through
   `UndoDAL`; `UndoRedoMain` replays or reverts it.
8. **Native DLLs (B).** `KeyAssort32/64.dll` are the ILProtector runtime stubs and are
   loaded by the protector's injected code, not by application logic. Nothing in the
   project format depends on them.

---

## 6. What to reimplement (for the clone)

Priority order for `src/keyassort/*` as planned in `docs/architecture.md`:

### Must have (project round-trip)

1. **`crypto.py`** — AES-128-CBC/PKCS#7, key `b"c7pDHc4CJ6" + b"\0"*6`, IV
   `b"karatedoshotokan"`, Base64 output. Deterministic; verified against the real
   binary. Encrypt on write and decrypt on read for `Phrases.Phrase`,
   `Clusters.Name`, `ResTable.NameGroup`, `ParValueImp.Phrase` (same ciphertext as
   `Phrases.Phrase`).
2. **`db.py` / `kap.py`** — schema from `docs/schema.sql` (authoritative: matches
   `ScriptsCreateDB` in `UpdateDBv3.db`). Reproduce the invariants the DAL enforces:
   `GetNextID(table, "id")` id allocation, `Phrases.Cluster = -1` sentinel,
   `Clusters` root row `Id=-1` ("НЕ СГРУППИРОВАНО"), `ResTable` root/basket nodes,
   `SortOrder` maintenance, `Disabled`/`Visible` flags, `Properties.VersionProjectDB`
   (16 for 3.2.5).
3. **Tree operations** mirroring `LeftTabDAL`/`RightTabDAL`: create/rename/move/delete
   group, move phrase between groups, reorder (`UpdateSortOrder`), enable/disable,
   colors (`BackColor`), markers (`Marker`).
4. **`importer.py` / `exporter.py`** — TXT/CSV/XLSX import with column mapping
   (`ColumnsSettings`), KeyCollector XML export (`ExportXmlFormatKC` shape:
   groups → phrases → `PhraseParamsXML{Name,Label,DataType}`), XLSX export with
   per-color fills.
5. **`validate.py`** — integrity checks matching `DAL.CheckDatabaseErrors()` and
   `DelDisabledRows()` semantics.

### Should have

6. **Tab model** (`Tabs` + `TypeTab`): multiple left/right tabs per project, tab
   create/rename/disable/remove, `SpecialTabIds` (-1 stop words, -2 implicit
   duplicates).
7. **Clustering** — URL-overlap clustering (soft/middle/hard) with the
   `notYandexServ/notMainPage/notNPS/notSpectr/notNewRes` filters and
   `StrongClustering` presets; `ExtendSemantic` and site clustering can follow.
8. **Filtering** — `FilterSettingRow` semantics (Cyrillic/Latin/Numbers/Symbols,
   word-repetition counts, numeric comparisons `More/Less/Equals`, `IsNumericFilter`).
9. **Undo/redo** — optional in the MVP, but the DB already has the `Undo` tables.

### Explicitly out of scope for the MVP

SERP parsing (`KeyAssort.Parsing.*`), Wordstat, proxies/captcha, positions
collection, Geckofx browser, auto-update (`Updater`), licence handling
(`LicenseData`/`LicenseDataGenerator`), SQL Server Compact legacy support
(`MSSQLCE.*`), the whole WinForms UI.

---

## 7. Limits of this dump / open questions

* **No method bodies.** Everything about behaviour above is inferred from signatures,
  field names, attributes and the runtime probes. Where the clone needs exact
  semantics (e.g. `StrongClustering` presets, `GetPercent` formula, filter
  `CriterionIsMet`), a decompiler pass on the *unprotected* methods is required.
* **ILProtector** may encrypt bodies; `ilSize` is the on-disk size, not complexity.
* Values of `static readonly` fields and of strings initialised in `.cctor` are
  invisible to reflection (this is why `Passphrase`, `ConnectionParamDataSource`,
  `ClusteringQuery.*Where` etc. were recovered by probing, not by reading metadata).
  `const` fields *are* captured (`constantValue` in the JSON): 268 literal fields,
  but only 51 of them are strings and all are UI prefixes/URLs
  (`PrefixNps = "NPS"`, `PrefixPrevious = "PreviousValue"`,
  `PrefixRelevantURLId`, `PrefixNameIn = "CPS_"`, `NoticeUrl =
  "https://keyassort.com/alerts.xml"`, `notMapped = "Нет соответствия"`).
  **No SQL text exists as a `const`** — queries are either cctor-initialised fields or
  built inline in method bodies, so the clone must infer them from the schema and the
  DAL method names.
* The `.kap` extension does not appear anywhere in the managed metadata (the file
  dialog filter is built at runtime); the format is documented in `docs/kap-format.md`
  / `docs/schema.sql`.
* `EntityFramework` and `IKVM.*` entries in `KeyAssort.exe.config` are dead weight —
  neither assembly is shipped and nothing references them.
* `KeyAssort.Properties.Settings` only stores window geometry; real settings live in
  the separate settings SQLite DB (`SettingsDAL`, `Params`/`ProxyList`/`Notice`
  tables per `Scripts` in `UpdateDBv3.db`).
* Type-load failures: **none** — all 8 199 types and 0 loader errors on this build,
  because every dependency needed for metadata resolution ships in the same folder.

---

## 8. Querying the dump

```bash
# all types in a namespace, without protector noise
python -c "import json;d=json.load(open('docs/dotnet-types.json',encoding='utf-8'));\
print('\n'.join(t['fullName'] for t in d['types'] if t.get('namespace')=='KeyAssort.DAL'))"

# every method of a type with its signature pieces
python -c "import json;d=json.load(open('docs/dotnet-types.json',encoding='utf-8'));\
t=[x for x in d['types'] if x['fullName']=='KeyAssort.DAL.PhrasesDAL'][0];\
[print(m['visibility'],m['returnType'],m['name'],'(',', '.join(p['type']+' '+p['name'] for p in m['parameters']),')') for m in t['methods']]"

# constants and enum members
python -c "import json;d=json.load(open('docs/dotnet-types.json',encoding='utf-8'));\
[print(t['fullName'],f['name'],f.get('constantValue')) for t in d['types'] for f in t.get('fields',[]) if f.get('isLiteral')]"
```

In the text dump, `### <Full.Type.Name>` starts each type block; `rg -n "^### KeyAssort.DAL" docs/dotnet-dump.txt` jumps to the DAL section.
