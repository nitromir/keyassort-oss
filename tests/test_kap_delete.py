"""Find&Replace delete primitives: hard DELETE, repack and reference cleanup.

The scenarios mirror ``openspec/changes/fix-parity-tails/specs/find-replace``
(«Удаление из результатов с перепаковкой деревьев») and Decision 5 of the
change design: phrase ids are hard-deleted together with every ``ResTable``
leaf and every phrase-level side table, the result tree is renumbered and
emptied groups are kept.
"""

from __future__ import annotations

import sqlite3

import pytest

from keyassort.kap import KapError, KapProject

#: Phrase-level tables the synthetic fixture does not create but real projects
#: have.  Names/columns follow ``src/keyassort/schema.sql``.
REFERENCE_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS Positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        PhraseId INTEGER DEFAULT 0 NOT NULL,
        NameIn TEXT DEFAULT '' NOT NULL,
        Date TEXT DEFAULT '1900-01-01' NOT NULL,
        Value INTEGER DEFAULT 0 NOT NULL,
        SearchSystems INTEGER DEFAULT 1 NOT NULL,
        URLID INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS RelevantURL (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        PhraseId INTEGER DEFAULT 0 NOT NULL,
        NameIn TEXT DEFAULT '' NOT NULL,
        SearchSystems INTEGER DEFAULT 1 NOT NULL,
        URLID INTEGER,
        Nps INTEGER DEFAULT 0 NOT NULL
    )
    """,
    "CREATE TABLE IF NOT EXISTS PhrasesWordstat (Id INTEGER PRIMARY KEY, ParentId INTEGER NOT NULL)",
    """
    CREATE TABLE IF NOT EXISTS PhraseYandexIds (
        Id INTEGER PRIMARY KEY AUTOINCREMENT,
        PhraseId INTEGER NOT NULL,
        RegionId INTEGER NOT NULL,
        Device TEXT NOT NULL,
        TOP INTEGER NOT NULL,
        IdTime TEXT NOT NULL,
        YandexId TEXT NOT NULL
    )
    """,
)


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def _phrase_ids(project: KapProject, group_name: str) -> list[int]:
    return [phrase.phrase_id for phrase in project.phrases(_group_id(project, group_name))]


def _count(project: KapProject, sql: str, params: tuple = ()) -> int:
    row = project.connection.execute(sql, params).fetchone()
    return int(row[0]) if row is not None else 0


def _sort_orders(project: KapProject, parent_id: int) -> list[int]:
    return [
        int(row[0])
        for row in project.connection.execute(
            "SELECT SortOrder FROM ResTable WHERE isGroup = 0 AND parentID = ? "
            "ORDER BY SortOrder, id",
            (parent_id,),
        )
    ]


def _add_reference_tables(conn: sqlite3.Connection) -> None:
    for statement in REFERENCE_SCHEMA:
        conn.execute(statement)
    conn.commit()


def test_delete_phrases_repacks_and_updates_counts(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    crm = _group_id(project, "crm")
    agency_ids = _phrase_ids(project, "agency")
    victims = agency_ids[:2]
    counts_before = project.pane_counts("results")
    masters_before = _count(project, "SELECT count(*) FROM Phrases")
    meta_before = _count(project, "SELECT count(*) FROM ParValueImp")

    result = project.delete_phrases(victims)

    assert result == {"deleted": 2, "rows": 2, "empty_groups": 0}
    assert _count(
        project,
        f"SELECT count(*) FROM Phrases WHERE Id IN ({','.join('?' * len(victims))})",
        tuple(victims),
    ) == 0
    assert _count(
        project,
        f"SELECT count(*) FROM ResTable WHERE isGroup = 0 "
        f"AND PhraseID IN ({','.join('?' * len(victims))})",
        tuple(victims),
    ) == 0
    # SortOrder is 0-based and contiguous in the touched group and untouched
    # in the neighbour.
    assert _sort_orders(project, agency) == list(range(len(agency_ids) - 2))
    assert _sort_orders(project, crm) == [0, 1]
    assert project.pane_counts("results")["phrases"] == counts_before["phrases"] - 2
    assert project.pane_counts("results")["groups"] == counts_before["groups"]
    assert _count(project, "SELECT count(*) FROM Phrases") == masters_before - 2
    assert _count(project, "SELECT count(*) FROM ParValueImp") == meta_before - 2
    remaining = {phrase.phrase_id for phrase in project.phrases(agency)}
    assert remaining.isdisjoint(victims)


def test_delete_phrases_removes_all_multi_leaf_occurrences(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    crm = _group_id(project, "crm")
    victim = _phrase_ids(project, "agency")[0]
    conn = project.connection
    source = conn.execute(
        "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND PhraseID = ? ORDER BY id LIMIT 1",
        (victim,),
    ).fetchone()
    assert source is not None
    conn.execute(
        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
        "Disabled, SortOrder, idUrlSite, idTab, Comment) "
        "VALUES (?, 0, '', ?, ?, -1, 0, 99, -1, 2, '')",
        (crm, source[0], victim),
    )
    conn.commit()
    assert _count(
        project, "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID = ?", (victim,)
    ) == 2

    result = project.delete_phrases([victim])

    assert result["rows"] == 2
    assert _count(project, "SELECT count(*) FROM ResTable WHERE PhraseID = ?", (victim,)) == 0
    assert _count(project, "SELECT count(*) FROM Phrases WHERE Id = ?", (victim,)) == 0
    assert _sort_orders(project, agency) == list(range(11))
    assert _sort_orders(project, crm) == [0, 1]


def test_delete_phrases_cleans_references(project: KapProject) -> None:
    conn = project.connection
    _add_reference_tables(conn)
    victim = _phrase_ids(project, "agency")[0]
    survivor = _phrase_ids(project, "agency")[1]
    survivor2 = _phrase_ids(project, "agency")[2]
    conn.executemany(
        "INSERT INTO Positions (PhraseId, NameIn, Date, Value) VALUES (?, 'p', '2026-01-01', 5)",
        ((victim,), (survivor,)),
    )
    conn.executemany(
        "INSERT INTO RelevantURL (PhraseId, NameIn, Nps) VALUES (?, 'p', 1)",
        ((victim,), (survivor,)),
    )
    conn.executemany(
        "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) VALUES (?, 1, 1, 1)",
        ((victim,), (survivor,)),
    )
    conn.executemany(
        "INSERT INTO PhraseYandexIds (PhraseId, RegionId, Device, TOP, IdTime, YandexId) "
        "VALUES (?, 1, 'desktop', 20, '2026-01-01', 'y')",
        ((victim,), (survivor,)),
    )
    conn.executemany(
        "INSERT INTO PhrasesWordstat (Id, ParentId) VALUES (?, ?)",
        ((victim, survivor), (survivor2, victim), (survivor, survivor2)),
    )
    # ``Clusters.PhraseID`` points at the cluster's key phrase (0 = none).
    conn.execute("UPDATE Clusters SET PhraseID = ? WHERE Id = 1", (victim,))
    conn.execute("UPDATE Clusters SET PhraseID = ? WHERE Id = 2", (survivor,))
    conn.commit()

    project.delete_phrases([victim])

    assert _count(project, "SELECT count(*) FROM Positions WHERE PhraseId = ?", (victim,)) == 0
    assert _count(project, "SELECT count(*) FROM RelevantURL WHERE PhraseId = ?", (victim,)) == 0
    assert _count(project, "SELECT count(*) FROM SprUrls WHERE id_phrase = ?", (victim,)) == 0
    assert _count(project, "SELECT count(*) FROM PhraseYandexIds WHERE PhraseId = ?", (victim,)) == 0
    assert _count(
        project,
        "SELECT count(*) FROM PhrasesWordstat WHERE Id = ? OR ParentId = ?",
        (victim, victim),
    ) == 0
    assert _count(project, "SELECT count(*) FROM ParValueImp WHERE ID = ?", (victim,)) == 0
    cluster = conn.execute("SELECT PhraseID FROM Clusters WHERE Id = 1").fetchone()
    assert int(cluster[0]) == 0
    kept = conn.execute("SELECT PhraseID FROM Clusters WHERE Id = 2").fetchone()
    assert int(kept[0]) == survivor
    # The surviving phrase keeps all of its own references.
    assert _count(project, "SELECT count(*) FROM Positions WHERE PhraseId = ?", (survivor,)) == 1
    assert _count(project, "SELECT count(*) FROM RelevantURL WHERE PhraseId = ?", (survivor,)) == 1
    assert _count(project, "SELECT count(*) FROM SprUrls WHERE id_phrase = ?", (survivor,)) == 1
    assert _count(
        project, "SELECT count(*) FROM PhraseYandexIds WHERE PhraseId = ?", (survivor,)
    ) == 1
    assert _count(
        project, "SELECT count(*) FROM PhrasesWordstat WHERE Id = ? AND ParentId = ?",
        (survivor, survivor2),
    ) == 1
    report = project.validate()
    assert report["invalid_phrase_ids"] == 0
    assert report["counts"]["metadata_without_phrase"] == 0
    assert report["counts"]["phrases_without_metadata"] == 0


def test_delete_phrases_keeps_emptied_group(project: KapProject) -> None:
    crm = _group_id(project, "crm")
    victims = _phrase_ids(project, "crm")
    assert len(victims) == 2

    result = project.delete_phrases(victims)

    assert result == {"deleted": 2, "rows": 2, "empty_groups": 1}
    assert _count(project, "SELECT count(*) FROM ResTable WHERE id = ? AND isGroup = 1", (crm,)) == 1
    assert _count(project, "SELECT count(*) FROM ResTable WHERE parentID = ?", (crm,)) == 0
    assert project.group(crm).phrase_count == 0
    report = project.validate()
    assert crm in report["empty_group_ids"]
    assert report["ok"] is True
    # Empty group keeps its place among the siblings.
    assert project.group(crm).sort_order == 1
    assert project.group(crm).parent_id == _group_id(project, "agency")


def test_delete_cluster_phrases_updates_left_counters(project: KapProject) -> None:
    before = project.pane_counts("clusters")["phrases"]
    victim = project.cluster_phrases(1)[0]
    assert victim.phrase_id > 0

    result = project.delete_phrases([victim.phrase_id])

    assert result == {"deleted": 1, "rows": 0, "empty_groups": 0}
    assert _count(project, "SELECT count(*) FROM Phrases WHERE Id = ?", (victim.phrase_id,)) == 0
    assert project.pane_counts("clusters")["phrases"] == before - 1
    # The cluster itself is kept even when its last phrase is gone.
    assert _count(project, "SELECT count(*) FROM Clusters WHERE Id = 1") == 1
    assert project.group(1, tab="clusters").phrase_count == 0
    assert project.group(2, tab="clusters").phrase_count == 1


def test_delete_phrases_rolls_back_on_error(
    project: KapProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = _phrase_ids(project, "agency")[0]
    before = {
        "phrases": _count(project, "SELECT count(*) FROM Phrases"),
        "leaves": _count(project, "SELECT count(*) FROM ResTable WHERE isGroup = 0"),
        "meta": _count(project, "SELECT count(*) FROM ParValueImp"),
    }

    def explode(self: KapProject, group_id: int) -> None:
        raise RuntimeError(f"boom on group {group_id}")

    monkeypatch.setattr(KapProject, "_renumber_phrases", explode)
    with pytest.raises(RuntimeError):
        project.delete_phrases([victim])

    assert _count(project, "SELECT count(*) FROM Phrases") == before["phrases"]
    assert _count(project, "SELECT count(*) FROM ResTable WHERE isGroup = 0") == before["leaves"]
    assert _count(project, "SELECT count(*) FROM ParValueImp") == before["meta"]
    assert _count(project, "SELECT count(*) FROM Phrases WHERE Id = ?", (victim,)) == 1
    assert _count(
        project, "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID = ?", (victim,)
    ) == 1
    assert project.connection.in_transaction is False


def test_delete_phrases_noop_for_empty_and_unknown_ids(project: KapProject) -> None:
    zero = {"deleted": 0, "rows": 0, "empty_groups": 0}
    assert project.delete_phrases([]) == zero
    assert project.delete_phrases([0, -1, 999_999]) == zero
    backups = list(project.path.parent.glob(project.path.name + ".bak-*"))
    assert backups == []


def test_delete_phrases_readonly(readonly_project: KapProject) -> None:
    with pytest.raises(KapError):
        readonly_project.delete_phrases([1])
