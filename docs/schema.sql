-- schema.sql - full DDL of a KeyAssort .kap project database, as found.
--
-- Source of truth: bozzone.kap (KeyAssort 3.2.5, Properties.VersionProjectDB = 16),
-- SQLite 3, page_size 4096, UTF-8, journal_mode=delete, user_version 0,
-- application_id 0, schema_version 41. 51,060,736 bytes, 12,466 pages.
--
-- Everything below the "DDL" marker is the verbatim text of sqlite_master.sql
-- for every object in the file, in the original creation order (rootpage order).
-- Only line endings were normalised (CRLF -> LF); no other byte was changed.
-- There are no views and no triggers in this file.
--
-- Column annotations are SQL comments placed *between* statements, never inside
-- them, so the DDL itself stays byte-identical to what KeyAssort wrote.
--
-- Encryption legend used in the annotations:
--   [ENC]  AES-128-CBC/PKCS7 ciphertext, base64-encoded (see docs/kap-format.md)
--   [PLAIN] cleartext
--   [NUM]  integer/float, never encrypted
--
-- Apply this file to an empty database to obtain a schema-compatible .kap:
--   sqlite3 new.kap < schema.sql
-- The schema alone is not enough for KeyAssort to open the file; seed rows are
-- required. See "Minimal valid .kap" in docs/kap-format.md.

-- =====================================================================
-- DDL
-- =====================================================================

PRAGMA foreign_keys = OFF;   -- matches the file: only StopWords declares an FK

--
-- Clusters: the "clusters" tab tree (Tabs.TypeTab = 0, idTab = 1).
-- Row Id = -1 / ParentID = 0 / Name = [ENC] "НЕ СГРУППИРОВАНО" is the
-- mandatory "ungrouped" sentinel; Phrases.Cluster = -1 points at it.
-- Id, Name:             [ENC] cluster name (base64 AES blob)
-- ParentID:             0 = root, otherwise Clusters.Id of the parent cluster
-- Visible:              0/1 tree visibility
-- BackColor:            signed ARGB int, -1 = no fill
-- PhraseID:             Phrases.Id of the cluster's key phrase, 0 = none
-- Disabled:             0/1, excluded from export/clustering when 1
-- idUrlSite:            UrlsAll.id of the cluster target URL, -1 = none
-- idTab:                Tabs.id of the owning tab (1 = clusters tab)
-- StrongClustering:     cluster strength level, 0 on the sentinel, 2..3 observed
-- SortOrder:            sibling order, 0-based in this file; duplicates occur
CREATE TABLE Clusters (Id INTEGER PRIMARY KEY NOT NULL, ParentID INTEGER DEFAULT 0 NOT NULL, Name TEXT DEFAULT '' NOT NULL, Visible BOOLEAN DEFAULT 1, BackColor INTEGER DEFAULT -1 NOT NULL, PhraseID INTEGER DEFAULT 0 NOT NULL, Disabled BOOLEAN DEFAULT 0 NOT NULL, idUrlSite INTEGER DEFAULT -1 NOT NULL, idTab INTEGER DEFAULT 1 NOT NULL, StrongClustering INTEGER DEFAULT 0 NOT NULL, SortOrder INTEGER DEFAULT 0 NOT NULL);

--
-- ListUrls: ids of URLs pinned into the "list" view. Plain integers.
-- In this project it holds a single row, 18, which is a deliberately empty
-- UrlsAll row (url='', host='') acting as the "no URL" placeholder.
CREATE TABLE ListUrls (id_url INTEGER NULL);

--
-- ParValueImp: imported market-metrics side table, 1:1 with Phrases by ID.
-- ID:      Phrases.Id (same value, same row count, explicit insert required)
-- Phrase:  [ENC] duplicate of Phrases.Phrase (identical ciphertext)
-- P_S1:    [PLAIN] Competition: Low / Medium / High / ''
-- P_S2:    [PLAIN] Market: ISO-3166 alpha-2 country code (US, JP, UA, DE, ...)
-- P_S3:    [PLAIN] Language: ISO-639-1 (en, ja, ru, de, ...)
-- P_S4:    [PLAIN] Vertical / niche label (core, other, construction, agency, ...)
-- P_S5..P_S10: [PLAIN] reserved, empty in this file
-- P_N1:    [NUM] Min search volume (REAL)
-- P_N2:    [NUM] Max search volume (REAL)
-- P_N3:    [NUM] Competition index 0..100
-- P_N4:    [NUM] CPC, decimal
-- P_N5..P_N10: [NUM] reserved, 0 in this file
-- P_NxDate: [PLAIN] measurement timestamp 'YYYY-MM-DD HH:MM:SS';
--          '1900-01-01 00:00:00' = never measured
-- Column meanings are taken from ColumnsSettings.ParamName in this same file.
CREATE TABLE ParValueImp (ID INTEGER PRIMARY KEY NOT NULL, Phrase TEXT DEFAULT '' NOT NULL, P_S1 TEXT DEFAULT '' NOT NULL, P_S2 TEXT DEFAULT '' NOT NULL, P_S3 TEXT DEFAULT '' NOT NULL, P_S4 TEXT DEFAULT '' NOT NULL, P_S5 TEXT DEFAULT '' NOT NULL, P_S6 TEXT DEFAULT '' NOT NULL, P_S7 TEXT DEFAULT '' NOT NULL, P_S8 TEXT DEFAULT '' NOT NULL, P_S9 TEXT DEFAULT '' NOT NULL, P_S10 TEXT DEFAULT '' NOT NULL, P_N1 REAL DEFAULT 0 NOT NULL, P_N2 REAL DEFAULT 0 NOT NULL, P_N3 REAL DEFAULT 0 NOT NULL, P_N4 REAL DEFAULT 0 NOT NULL, P_N5 REAL DEFAULT 0 NOT NULL, P_N6 REAL DEFAULT 0 NOT NULL, P_N7 REAL DEFAULT 0 NOT NULL, P_N8 REAL DEFAULT 0 NOT NULL, P_N9 REAL DEFAULT 0 NOT NULL, P_N10 REAL DEFAULT 0 NOT NULL, P_N1Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N2Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N3Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N4Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N5Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N6Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N7Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N8Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N9Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, P_N10Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL);

--
-- Phrases: every keyword known to the project, 1:1 with ParValueImp.ID.
-- Id:                   integer PK (AUTOINCREMENT)
-- Phrase:               [ENC] phrase text
-- Cluster:              Clusters.Id of the owning cluster, -1 = ungrouped
-- Visible:              0/1; 0 for every phrase that is placed in ResTable
-- Marker:               0/1 bookmark flag
-- BackColor:            signed ARGB int, -1 = no fill
-- Disabled:             0/1
-- CntMainPage_Y/G:      count of main pages found in Yandex / Google
-- idTab:                Tabs.id of the owning tab (1 = clusters tab)
-- idKK:                 external keyword id (KeyCollector), 0 = none
-- idUrlRelevantPage_Y/G: RelevantURL.id of the relevant page, -1/0 = none
-- SortOrder:            order inside the cluster, 1-based in this file
-- GeoMatchesYandex/Google: geo-dependency percent, 255 = not computed
-- TargetURLId:          UrlsAll.id of the phrase target URL, -1 = none
CREATE TABLE Phrases
(
    -- Основной идентификатор
    Id                    INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    
    -- Текст фразы
    Phrase                TEXT NULL,
    
    -- Кластер и видимость
    Cluster               INTEGER NOT NULL DEFAULT 0,
    Visible               BOOLEAN NULL DEFAULT 1,
    Marker                BOOLEAN NULL DEFAULT 0,
    
    -- Цвет и статус
    BackColor             INTEGER NOT NULL DEFAULT -1,
    Disabled              BOOLEAN NOT NULL DEFAULT 0,
    
    -- Счетчики главной страницы для Yandex и Google
    CntMainPage_Y         INTEGER NOT NULL DEFAULT 0,
    CntMainPage_G         INTEGER NOT NULL DEFAULT 0,
    
    -- Идентификаторы вкладки и ключевого слова
    idTab                 INTEGER NOT NULL DEFAULT 1,
    idKK                  INTEGER NOT NULL DEFAULT 0,
    
    -- Идентификаторы релевантных страниц для Yandex и Google
    idUrlRelevantPage_Y   INTEGER NULL DEFAULT 0,
    idUrlRelevantPage_G   INTEGER NULL DEFAULT 0,
    
    -- Порядок сортировки
    SortOrder             INTEGER NOT NULL DEFAULT 0,
	
	-- геозависимость
    GeoMatchesYandex      INTEGER NOT NULL DEFAULT 255,
    GeoMatchesGoogle      INTEGER NOT NULL DEFAULT 255,
	
	-- ID Целевого URL
	TargetURLId INTEGER DEFAULT -1 NOT NULL
);

--
-- Properties: project settings, key/value, [PLAIN] text.
-- VersionProjectDB = '16' is the schema version KeyAssort 3.2.5 writes and
-- expects; other keys are UI state (column widths), collector settings and
-- the Wordstat/Google XML defaults. See docs/kap-format.md for the full list.
CREATE TABLE Properties (PropertyName TEXT PRIMARY KEY NOT NULL, PropertyValue TEXT DEFAULT '' NOT NULL, Description TEXT DEFAULT '' NOT NULL);

--
-- ResTable: the "results" tab tree (Tabs.TypeTab = 1, idTab = 2).
-- Mixed tree: isGroup = 1 rows are groups, isGroup = 0 rows are phrase leaves.
-- parentID:   0 = root group, otherwise ResTable.id of the parent group
-- isGroup:    1 = group, 0 = phrase
-- NameGroup:  [ENC] group name; '' on phrase rows
-- Phrase:     [ENC] for groups a copy of NameGroup (may be ''), for phrase
--             rows a copy of Phrases.Phrase (identical ciphertext)
-- PhraseID:   0 on groups, Phrases.Id on phrase rows
-- id:         integer PK (AUTOINCREMENT)
-- BackColor:  signed ARGB int, -1 = no fill
-- Disabled:   0/1
-- SortOrder:  sibling order; 0- or 1-based depending on how the group was
--             created, unique and contiguous per parent in this file
-- idUrlSite:  UrlsAll.id of the group target URL, -1 = none
-- idTab:      Tabs.id of the owning tab (2 = results tab)
-- Comment:    [PLAIN] free text, empty in this file
CREATE TABLE ResTable (parentID INTEGER DEFAULT 0 NOT NULL, isGroup BOOLEAN DEFAULT 0 NOT NULL, NameGroup TEXT DEFAULT '' NOT NULL, Phrase TEXT DEFAULT '' NOT NULL, PhraseID INTEGER DEFAULT 0, id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, BackColor INTEGER DEFAULT -1 NOT NULL, Disabled BOOLEAN DEFAULT 0 NOT NULL, SortOrder INTEGER NOT NULL, idUrlSite INTEGER DEFAULT -1 NOT NULL, idTab INTEGER DEFAULT 2 NOT NULL, Comment TEXT DEFAULT '' NOT NULL);

--
-- ColumnsSettings: column definition registry, [PLAIN] text.
-- NameIn is the data column (Phrase, CountItems, GeoMatchesYandex, ...,
-- P_N1..P_N4, P_S1..P_S4); ParamName/ParamNameNew are display labels;
-- ParamType is 'строковое'/'числовое'; ColumnType 0/1/2 selects the cell
-- renderer; prImp marks columns filled by the importer; Position is the
-- display order; Visible the default visibility.
-- IdxUniqueColumnsSettings makes NameIn unique.
CREATE TABLE ColumnsSettings (
    ParamName TEXT NOT NULL,
    ParamType TEXT NOT NULL,
    NameIn TEXT NOT NULL,
    ParamNameNew TEXT DEFAULT '' NOT NULL,
    GrOper TEXT DEFAULT '' NOT NULL,
    prImp BOOLEAN DEFAULT 1 NOT NULL,
    WSType TEXT DEFAULT '' NOT NULL,
    Position INTEGER NOT NULL DEFAULT 0, 
    Visible INTEGER NOT NULL DEFAULT 1,
    ColumnType INTEGER NOT NULL DEFAULT 0
);

--
-- SprUrls: SERP snapshot, 20 rows per phrase (npp 1..20).
-- id_phrase:    Phrases.Id
-- npp:          position number in the SERP, 1..20
-- id_url:       UrlsAll.id
-- nps:          0/1 flag (0 in this file)
-- prSpectr:     0/1 "present in spectrum" flag (0 in this file)
-- prNewRes:     0/1 "new result" flag (0 in this file)
-- Disabled:     0/1
-- SearchSystem: 1 = Yandex, 2 = Google; only 2 occurs in this file
-- No primary key; duplicates are prevented only by the (id_phrase, npp,
-- SearchSystem) convention, which holds in this file.
CREATE TABLE SprUrls (id_phrase INTEGER NOT NULL, npp INTEGER NOT NULL, id_url INTEGER NOT NULL, nps BOOLEAN DEFAULT 0 NOT NULL, prSpectr BOOLEAN DEFAULT 0 NOT NULL, prNewRes BOOLEAN DEFAULT 0 NOT NULL, Disabled BOOLEAN DEFAULT 0 NOT NULL, SearchSystem INTEGER DEFAULT 1 NOT NULL);

--
-- UrlsAll: URL directory, [PLAIN] text.
-- id:        integer PK (AUTOINCREMENT)
-- url:       full URL; row 18 is the empty "no URL" placeholder
-- host:      URL host as found in the SERP
-- LocalPath: path + query, exactly as it appeared in url
-- Protocol:  'https' or 'http'; '' only on the placeholder row
-- IdxUniqueUrls (idxUrl) makes url unique.
CREATE TABLE UrlsAll (id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, url TEXT DEFAULT '' NOT NULL, host TEXT DEFAULT '' NOT NULL, LocalPath TEXT DEFAULT '' NOT NULL, Protocol TEXT DEFAULT '' NOT NULL);

--
-- Tabs: tab registry, [PLAIN] text.
-- id:        Tabs.id referenced by Clusters.idTab / Phrases.idTab / ResTable.idTab
-- Name:      tab caption ('Вкладка' by default)
-- TypeTab:   0 = clusters tab (owns Clusters/Phrases), 1 = results tab (owns ResTable)
-- URLforClustering / Disabled / Position: UI state
-- A project needs at least one row with TypeTab = 0 and one with TypeTab = 1.
CREATE TABLE Tabs 
(
	id INTEGER PRIMARY KEY AUTOINCREMENT, 
	Name TEXT  DEFAULT '' NOT NULL, 
	TypeTab INTEGER NOT NULL, 
	URLforClustering TEXT DEFAULT '' NOT NULL, 
	Disabled INTEGER DEFAULT 0 NOT NULL, 
	Position INTEGER DEFAULT 0 NOT NULL
);

--
-- PhrasesWordstat: Wordstat expansion edges, [PLAIN] integers.
-- Id = child Phrases.Id, ParentId = parent Phrases.Id. Id = ParentId marks a
-- root of the expansion. Rows may outlive deleted phrases (orphans observed).
CREATE TABLE PhrasesWordstat (Id INTEGER PRIMARY KEY, ParentId INTEGER NOT NULL);

--
-- Log: application log, [PLAIN] text, trimmed to the newest 1000 rows.
-- Not required for the project to open.
CREATE TABLE Log (Id INTEGER PRIMARY KEY AUTOINCREMENT, 
                  Message TEXT DEFAULT '' NOT NULL, 
				  Proxy TEXT DEFAULT '' NOT NULL, 
				  Time TEXT DEFAULT '' NOT NULL,
				  Version TEXT DEFAULT '' NOT NULL);

--
-- PositionColumnsSettings: per-column position-tracking targets, [PLAIN].
-- Empty in this project. IdxUniquePosSet makes NameIn unique.
CREATE TABLE PositionColumnsSettings(
    NameIn TEXT DEFAULT '' NOT NULL,
    ParsingType INTEGER DEFAULT 0 NOT NULL,
    URL TEXT DEFAULT '' NOT NULL,
    Subdomain INTEGER DEFAULT 0 NOT NULL,
    TOP INTEGER DEFAULT 0 NOT NULL,
    GoogleDomain TEXT DEFAULT '' NOT NULL,
    RegionId INTEGER DEFAULT 0 NOT NULL,
    Language TEXT DEFAULT '' NOT NULL,
    Device INTEGER DEFAULT 0 NOT NULL,
	AdvancedColumnMode INTEGER DEFAULT 0 NOT NULL,
	UrlMatchMode INTEGER DEFAULT 0 NOT NULL
);

--
-- Positions: historic position snapshots, [PLAIN] integers/text.
-- Empty in this project. Date is 'YYYY-MM-DD'; SearchSystems 1 = Yandex,
-- 2 = Google; URLID points at UrlsAll.id.
CREATE TABLE Positions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    PhraseId INTEGER DEFAULT 0 NOT NULL,
    NameIn TEXT DEFAULT '' NOT NULL,
    Date TEXT DEFAULT '1900-01-01' NOT NULL,
    Value INTEGER DEFAULT 0 NOT NULL,
	SearchSystems INTEGER DEFAULT 1 NOT NULL,
	URLID INTEGER
);

--
-- RelevantURL: relevant pages per phrase, [PLAIN].
-- Empty in this project. PhraseId -> Phrases.Id, URLID -> UrlsAll.id,
-- Nps = relevance score. IdxRelevantURLPhraseId indexes PhraseId.
CREATE TABLE RelevantURL(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    PhraseId INTEGER DEFAULT 0 NOT NULL,
    NameIn TEXT DEFAULT '' NOT NULL,
	SearchSystems INTEGER DEFAULT 1 NOT NULL,
	URLID INTEGER,
    Nps INTEGER DEFAULT 0 NOT NULL	
);

--
-- AutoCollect: which columns the scheduler collects, [PLAIN].
-- Empty in this project. TabId -> Tabs.id, NameIn -> ColumnsSettings.NameIn.
CREATE TABLE AutoCollect (
    NameIn TEXT,
    TabId INTEGER
);

--
-- StopWordsTab: stop-word list headers, [PLAIN]. Empty in this project.
CREATE TABLE StopWordsTab (
    id   INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    Name TEXT NOT NULL
);

--
-- StopWords: stop words per list, [PLAIN]. Empty in this project.
-- The only declared foreign key in the whole file:
--   FOREIGN KEY (TabId) REFERENCES StopWordsTab(id) ON DELETE CASCADE
CREATE TABLE StopWords (
    id     INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    TabId  INTEGER NOT NULL,
    Name   TEXT NOT NULL,
    FOREIGN KEY (TabId) REFERENCES StopWordsTab(id) ON DELETE CASCADE
);

--
-- ColumnsSettingsByTabs: per-tab column visibility and order, [PLAIN].
-- IdTab -> Tabs.id, NameIn -> ColumnsSettings.NameIn.
CREATE TABLE ColumnsSettingsByTabs (
    IdTab INTEGER,
    NameIn TEXT NOT NULL,
    Visible INTEGER NOT NULL DEFAULT 1,
    Position INTEGER NOT NULL DEFAULT 0,
	AdvancedColumnMode INTEGER DEFAULT 0 NOT NULL
);

--
-- PhraseYandexIds: cached Yandex query ids for the fast position check, [PLAIN].
-- Empty in this project.
CREATE TABLE PhraseYandexIds (
    Id INTEGER PRIMARY KEY AUTOINCREMENT,
    PhraseId INTEGER NOT NULL,
    RegionId INTEGER NOT NULL,
    Device TEXT NOT NULL,
    TOP INTEGER NOT NULL,
    IdTime TEXT NOT NULL,
    YandexId TEXT NOT NULL
);

-- =====================================================================
-- Indexes (verbatim)
-- =====================================================================

-- IdxUniquePosSet on PositionColumnsSettings
CREATE UNIQUE INDEX IdxUniquePosSet ON PositionColumnsSettings(NameIn);

-- IdxUniquePositionsPhraseId on Positions
CREATE INDEX IdxUniquePositionsPhraseId ON Positions(PhraseId);

-- IdxRelevantURLPhraseId on RelevantURL
CREATE INDEX IdxRelevantURLPhraseId ON RelevantURL(PhraseId);

-- ind_parcluster on Clusters
CREATE INDEX ind_parcluster ON Clusters (ParentID ASC);

-- idxIdUListUrls on ListUrls
CREATE INDEX idxIdUListUrls ON ListUrls (id_url);

-- ind_cluster on Phrases
CREATE INDEX ind_cluster ON Phrases (cluster ASC);

-- idxParID on ResTable
CREATE INDEX idxParID ON ResTable (ParentID);

-- idxPhraseID on ResTable
CREATE INDEX idxPhraseID ON restable (phraseid);

-- idxIdP on SprUrls
CREATE INDEX idxIdP ON SprUrls (id_phrase);

-- idxIdUSprUrls on SprUrls
CREATE INDEX idxIdUSprUrls ON SprUrls (id_url);

-- idxSS on SprUrls
CREATE INDEX idxSS ON SprUrls (SearchSystem);

-- idxUrl on UrlsAll
CREATE UNIQUE INDEX idxUrl ON UrlsAll (url);

-- idxTabPhrases on Phrases
CREATE INDEX idxTabPhrases ON Phrases (idTab);

-- idxTabClusters on Clusters
CREATE INDEX idxTabClusters ON Clusters (idTab);

-- idxTabResTable on ResTable
CREATE INDEX idxTabResTable ON ResTable (idTab);

-- IdxUniqueColumnsSettings on ColumnsSettings
CREATE UNIQUE INDEX IdxUniqueColumnsSettings ON ColumnsSettings(NameIn);

-- Implicit indexes created by PRIMARY KEY / UNIQUE constraints:
--   sqlite_autoindex_Properties_1 on Properties

-- sqlite_sequence is created implicitly by the AUTOINCREMENT columns.
-- Its rows are (name, seq) and must stay >= MAX(id) of the owning table:
--   Log = 79203
--   Phrases = 15445
--   ResTable = 14346
--   Tabs = 2
--   UrlsAll = 149662

-- No views, no triggers in this file.
