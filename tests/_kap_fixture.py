"""Synthetic ``.kap`` fixture builder used by the test suite.

The schema is copied verbatim from a real KeyAssort project (``bozzone.kap``,
``VersionProjectDB = 16``) so the tests exercise the same table shapes the
library has to read.  Only the tables the library touches are created; SERP
tables such as ``SprUrls`` are kept because ``validate()`` reports URL counts.

The builder writes a small bilingual project:

* ``АНГЛИЙСКИЙ`` / ``agency`` with six English and six German phrases,
  plus a nested ``crm`` group with two English phrases;
* ``РУССКИЙ`` / ``услуги`` with three Russian phrases;
* an empty group ``logistics``;
* two clusters with clustered ``Phrases`` rows that are not in ``ResTable``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from keyassort.crypto import encrypt

SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE ResTable (parentID INTEGER DEFAULT 0 NOT NULL, isGroup BOOLEAN DEFAULT 0 NOT NULL,
        NameGroup TEXT DEFAULT '' NOT NULL, Phrase TEXT DEFAULT '' NOT NULL, PhraseID INTEGER DEFAULT 0,
        id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, BackColor INTEGER DEFAULT -1 NOT NULL,
        Disabled BOOLEAN DEFAULT 0 NOT NULL, SortOrder INTEGER NOT NULL,
        idUrlSite INTEGER DEFAULT -1 NOT NULL, idTab INTEGER DEFAULT 2 NOT NULL,
        Comment TEXT DEFAULT '' NOT NULL)
    """,
    """
    CREATE TABLE Phrases
    (
        Id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
        Phrase TEXT NULL,
        Cluster INTEGER NOT NULL DEFAULT 0,
        Visible BOOLEAN NULL DEFAULT 1,
        Marker BOOLEAN NULL DEFAULT 0,
        BackColor INTEGER NOT NULL DEFAULT -1,
        Disabled BOOLEAN NOT NULL DEFAULT 0,
        CntMainPage_Y INTEGER NOT NULL DEFAULT 0,
        CntMainPage_G INTEGER NOT NULL DEFAULT 0,
        idTab INTEGER NOT NULL DEFAULT 1,
        idKK INTEGER NOT NULL DEFAULT 0,
        idUrlRelevantPage_Y INTEGER NULL DEFAULT 0,
        idUrlRelevantPage_G INTEGER NULL DEFAULT 0,
        SortOrder INTEGER NOT NULL DEFAULT 0,
        GeoMatchesYandex INTEGER NOT NULL DEFAULT 255,
        GeoMatchesGoogle INTEGER NOT NULL DEFAULT 255,
        TargetURLId INTEGER DEFAULT -1 NOT NULL
    )
    """,
    """
    CREATE TABLE ParValueImp (ID INTEGER PRIMARY KEY NOT NULL, Phrase TEXT DEFAULT '' NOT NULL,
        P_S1 TEXT DEFAULT '' NOT NULL, P_S2 TEXT DEFAULT '' NOT NULL, P_S3 TEXT DEFAULT '' NOT NULL,
        P_S4 TEXT DEFAULT '' NOT NULL, P_S5 TEXT DEFAULT '' NOT NULL, P_S6 TEXT DEFAULT '' NOT NULL,
        P_S7 TEXT DEFAULT '' NOT NULL, P_S8 TEXT DEFAULT '' NOT NULL, P_S9 TEXT DEFAULT '' NOT NULL,
        P_S10 TEXT DEFAULT '' NOT NULL, P_N1 REAL DEFAULT 0 NOT NULL, P_N2 REAL DEFAULT 0 NOT NULL,
        P_N3 REAL DEFAULT 0 NOT NULL, P_N4 REAL DEFAULT 0 NOT NULL, P_N5 REAL DEFAULT 0 NOT NULL,
        P_N6 REAL DEFAULT 0 NOT NULL, P_N7 REAL DEFAULT 0 NOT NULL, P_N8 REAL DEFAULT 0 NOT NULL,
        P_N9 REAL DEFAULT 0 NOT NULL, P_N10 REAL DEFAULT 0 NOT NULL,
        P_N1Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N2Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N3Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N4Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N5Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N6Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N7Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N8Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N9Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL,
        P_N10Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL)
    """,
    """
    CREATE TABLE Clusters (Id INTEGER PRIMARY KEY NOT NULL, ParentID INTEGER DEFAULT 0 NOT NULL,
        Name TEXT DEFAULT '' NOT NULL, Visible BOOLEAN DEFAULT 1, BackColor INTEGER DEFAULT -1 NOT NULL,
        PhraseID INTEGER DEFAULT 0 NOT NULL, Disabled BOOLEAN DEFAULT 0 NOT NULL,
        idUrlSite INTEGER DEFAULT -1 NOT NULL, idTab INTEGER DEFAULT 1 NOT NULL,
        StrongClustering INTEGER DEFAULT 0 NOT NULL, SortOrder INTEGER DEFAULT 0 NOT NULL)
    """,
    """
    CREATE TABLE Properties (PropertyName TEXT PRIMARY KEY NOT NULL,
        PropertyValue TEXT DEFAULT '' NOT NULL, Description TEXT DEFAULT '' NOT NULL)
    """,
    """
    CREATE TABLE Tabs
    (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        Name TEXT DEFAULT '' NOT NULL,
        TypeTab INTEGER NOT NULL,
        URLforClustering TEXT DEFAULT '' NOT NULL,
        Disabled INTEGER DEFAULT 0 NOT NULL,
        Position INTEGER DEFAULT 0 NOT NULL
    )
    """,
    """
    CREATE TABLE UrlsAll (id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, url TEXT DEFAULT '' NOT NULL,
        host TEXT DEFAULT '' NOT NULL, LocalPath TEXT DEFAULT '' NOT NULL,
        Protocol TEXT DEFAULT '' NOT NULL)
    """,
    """
    CREATE TABLE SprUrls (id_phrase INTEGER NOT NULL, npp INTEGER NOT NULL, id_url INTEGER NOT NULL,
        nps BOOLEAN DEFAULT 0 NOT NULL, prSpectr BOOLEAN DEFAULT 0 NOT NULL,
        prNewRes BOOLEAN DEFAULT 0 NOT NULL, Disabled BOOLEAN DEFAULT 0 NOT NULL,
        SearchSystem INTEGER DEFAULT 1 NOT NULL)
    """,
    "CREATE INDEX idxParID ON ResTable (ParentID)",
    "CREATE INDEX idxPhraseID ON restable (phraseid)",
    "CREATE INDEX ind_cluster ON Phrases (cluster ASC)",
    "CREATE INDEX ind_parcluster ON Clusters (ParentID ASC)",
)

EN_PHRASES = (
    "crm for agency",
    "agency crm software",
    "best crm for agencies",
    "crm automation agency",
    "crm integration agency",
    "crm reporting agency",
)
DE_PHRASES = (
    "crm für agentur",
    "crm software agentur",
    "beste crm agentur",
    "crm automatisierung agentur",
    "crm integration agentur",
    "crm bericht agentur",
)
RU_PHRASES = ("услуги для бизнеса", "услуги бухгалтерии", "услуги маркетинга")
CRM_PHRASES = ("crm pricing", "crm demo")
CLUSTER_PHRASES = ("cluster phrase one", "cluster phrase two")


def _add_group(conn: sqlite3.Connection, name: str, parent_id: int, sort_order: int) -> int:
    encrypted = encrypt(name)
    cursor = conn.execute(
        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, Disabled, "
        "SortOrder, idUrlSite, idTab, Comment) VALUES (?, 1, ?, ?, 0, -1, 0, ?, -1, 2, '')",
        (parent_id, encrypted, encrypted, sort_order),
    )
    return int(cursor.lastrowid)


def _add_phrase(
    conn: sqlite3.Connection,
    group_id: int,
    text: str,
    sort_order: int,
    language: str = "",
    volume: float = 0.0,
    cluster: int = -1,
) -> tuple[int, int]:
    encrypted = encrypt(text)
    phrase_id = int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]) + 1
    conn.execute(
        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled, idTab, "
        "SortOrder) VALUES (?, ?, ?, ?, 0, -1, 0, 1, ?)",
        # KeyAssort hides phrases placed in ResTable and keeps them ungrouped.
        (phrase_id, encrypted, cluster, 0 if cluster == -1 else 1, sort_order),
    )
    conn.execute(
        "INSERT INTO ParValueImp (ID, Phrase, P_S1, P_S2, P_S3, P_S4, P_N1) "
        "VALUES (?, ?, 'Low', 'US', ?, 'topic', ?)",
        (phrase_id, encrypted, language, volume),
    )
    cursor = conn.execute(
        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, Disabled, "
        "SortOrder, idUrlSite, idTab, Comment) VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, 2, '')",
        (group_id, encrypted, phrase_id, sort_order),
    )
    return int(cursor.lastrowid), phrase_id


def build_project(path: str | Path) -> Path:
    """Create a synthetic ``.kap`` project at ``path`` and return the path."""
    target = Path(path)
    conn = sqlite3.connect(str(target))
    try:
        for statement in SCHEMA:
            conn.execute(statement)
        conn.execute("INSERT INTO Tabs (Name, TypeTab, Position) VALUES ('Вкладка', 0, 0)")
        conn.execute("INSERT INTO Tabs (Name, TypeTab, Position) VALUES ('Вкладка', 1, 0)")
        conn.execute(
            "INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('VersionProjectDB', '16')"
        )
        conn.execute(
            "INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('CntTOP', '20')"
        )
        conn.execute("INSERT INTO UrlsAll (url, host) VALUES ('https://example.com/', 'example.com')")

        en_cat = _add_group(conn, "АНГЛИЙСКИЙ", 0, 1)
        ru_cat = _add_group(conn, "РУССКИЙ", 0, 2)
        agency = _add_group(conn, "agency", en_cat, 1)
        crm = _add_group(conn, "crm", agency, 1)
        logistics = _add_group(conn, "logistics", en_cat, 2)
        services = _add_group(conn, "услуги", ru_cat, 1)

        for index, text in enumerate(EN_PHRASES):
            _add_phrase(conn, agency, text, index, language="en", volume=100.0 + index)
        for index, text in enumerate(DE_PHRASES):
            _add_phrase(conn, agency, text, len(EN_PHRASES) + index, language="de", volume=50.0)
        for index, text in enumerate(CRM_PHRASES):
            _add_phrase(conn, crm, text, index, language="en", volume=20.0)
        for index, text in enumerate(RU_PHRASES):
            _add_phrase(conn, services, text, index, language="ru", volume=10.0)

        # Cluster tree: root row uses Id = -1 like KeyAssort, plus two clusters.
        conn.execute(
            "INSERT INTO Clusters (Id, ParentID, Name, Visible, idTab, SortOrder) "
            "VALUES (-1, 0, ?, 1, 1, 1)",
            (encrypt("НЕ СГРУППИРОВАНО"),),
        )
        for index, name in enumerate(("купить", "заказать"), start=1):
            conn.execute(
                "INSERT INTO Clusters (Id, ParentID, Name, Visible, idTab, SortOrder) "
                "VALUES (?, 0, ?, 1, 1, ?)",
                (index, encrypt(name), index + 1),
            )
        for index, text in enumerate(CLUSTER_PHRASES, start=1):
            phrase_id = (
                int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]) + 1
            )
            encrypted = encrypt(text)
            conn.execute(
                "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, idTab, SortOrder) "
                "VALUES (?, ?, ?, 1, 1, ?)",
                (phrase_id, encrypted, index, index),
            )
            conn.execute(
                "INSERT INTO ParValueImp (ID, Phrase, P_S3) VALUES (?, ?, 'en')",
                (phrase_id, encrypted),
            )
        conn.commit()
        # Keep ids stable for tests that reference them by name.
        _ = logistics
    finally:
        conn.close()
    return target


def add_dangling_group(path: str | Path, name: str = "orphan") -> int:
    """Append a group whose parent does not exist, for validation tests."""
    conn = sqlite3.connect(str(path))
    try:
        encrypted = encrypt(name)
        cursor = conn.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
            "Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (999999, 1, ?, ?, 0, -1, 0, 1, -1, 2, '')",
            (encrypted, encrypted),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()
