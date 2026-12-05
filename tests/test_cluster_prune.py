"""Tests for the re-clustering prune mode (P2a 3.2).

The spec scenario: a cluster that lost every phrase after a repeated
clustering run must disappear from ``Clusters``.  The vendor's verified
behavior is the opposite (it keeps the rows and sets ``Disabled = 1``, see
``docs/behavior/clustering.md`` §1.2 and §5), so pruning is an explicit
``prune=True`` opt-in; the default stays oracle-compatible.

Run with::

    PYTHONPATH=src python -m pytest tests/test_cluster_prune.py -o addopts="" -q
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from _kap_fixture import build_project
from keyassort.clustering import ClusterResult, apply_clusters
from keyassort.crypto import encrypt
from keyassort.kap import KapProject


def _cluster_row(cluster_id: int, name: str, sort_order: int = 2) -> tuple[object, ...]:
    return (
        cluster_id,
        0,
        encrypt(name),
        1,
        -1,
        0,
        0,
        -1,
        1,
        3,
        sort_order,
    )


def _prepare(path: Path) -> dict[str, int]:
    """Strip the fixture clusters and build a controlled two-cluster state."""
    build_project(path)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("DELETE FROM Clusters WHERE Id <> -1")
        conn.execute("UPDATE Phrases SET Cluster = -1")
        conn.executemany(
            "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, "
            "Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_cluster_row(10, "old-a"), _cluster_row(20, "old-b")),
        )
        ids: dict[str, int] = {}
        for index, text in enumerate(("a", "b", "c", "d"), start=1):
            cursor = conn.execute(
                "INSERT INTO Phrases (Phrase, Cluster, Visible, idTab, SortOrder) "
                "VALUES (?, -1, 1, 1, ?)",
                (encrypt(text), index),
            )
            ids[text] = int(cursor.lastrowid)
        conn.execute(
            "UPDATE Phrases SET Cluster = 10 WHERE Id IN (?, ?)",
            (ids["a"], ids["b"]),
        )
        conn.execute(
            "UPDATE Phrases SET Cluster = 20 WHERE Id IN (?, ?)",
            (ids["c"], ids["d"]),
        )
        conn.commit()
    finally:
        conn.close()
    return ids


def _result(top: int, members: list[int]) -> ClusterResult:
    return ClusterResult(
        mode="middle", phrase_ids=members, top_phrase=top, strength=3
    )


def _cluster_ids(conn: sqlite3.Connection) -> set[int]:
    return {int(row[0]) for row in conn.execute("SELECT Id FROM Clusters")}


def _phrase_state(conn: sqlite3.Connection) -> dict[int, tuple[int, int]]:
    return {
        int(row[0]): (int(row[1]), int(row[2]))
        for row in conn.execute("SELECT Id, Cluster, SortOrder FROM Phrases")
    }


@pytest.fixture()
def prepared(tmp_path: Path):
    path = tmp_path / "prune.kap"
    ids = _prepare(path)
    with KapProject(path) as project:
        yield project, ids


def test_visible_scope_prune_deletes_emptied_cluster(prepared) -> None:
    project, ids = prepared
    conn = project.connection
    # c/d stay hidden so their cluster keeps members; cluster 10 is emptied.
    conn.execute("UPDATE Phrases SET Visible = 0 WHERE Id IN (?, ?)", (ids["c"], ids["d"]))
    phrases_before = _phrase_state(conn)
    total_before = len(phrases_before)

    stats = apply_clusters(
        project,
        [_result(ids["a"], [ids["a"], ids["b"]])],
        visible_scope=True,
        prune=True,
    )

    assert stats == {"clusters": 1, "phrases": 2, "deleted": 0, "pruned": 1}
    assert 10 not in _cluster_ids(conn)
    assert 20 in _cluster_ids(conn)
    sentinel = conn.execute("SELECT SortOrder FROM Clusters WHERE Id = -1").fetchone()
    assert sentinel is not None
    assert int(sentinel[0]) == 1
    new_id = conn.execute("SELECT Id FROM Clusters WHERE Id NOT IN (-1, 20)").fetchone()[0]
    members = {
        int(row[0]) for row in conn.execute("SELECT Id FROM Phrases WHERE Cluster = ?", (new_id,))
    }
    assert members == {ids["a"], ids["b"]}
    assert conn.execute("SELECT Cluster FROM Phrases WHERE Id = ?", (ids["c"],)).fetchone()[0] == 20

    # No phrase lost and no phrase SortOrder changed.
    after = _phrase_state(conn)
    assert len(after) == total_before
    assert {phrase_id: sort for phrase_id, (_cluster, sort) in after.items()} == {
        phrase_id: sort for phrase_id, (_cluster, sort) in phrases_before.items()
    }


def test_visible_scope_default_keeps_emptied_cluster(prepared) -> None:
    project, ids = prepared
    conn = project.connection
    conn.execute("UPDATE Phrases SET Visible = 0 WHERE Id IN (?, ?)", (ids["c"], ids["d"]))

    stats = apply_clusters(
        project, [_result(ids["a"], [ids["a"], ids["b"]])], visible_scope=True
    )

    assert stats == {"clusters": 1, "phrases": 2, "deleted": 0}
    # Oracle-compatible default: the emptied row stays in Clusters.
    assert 10 in _cluster_ids(conn)
    assert conn.execute("SELECT count(*) FROM Phrases WHERE Cluster = 10").fetchone()[0] == 0


def test_replace_prune_deletes_previous_clusters(prepared) -> None:
    project, ids = prepared
    conn = project.connection
    phrases_before = _phrase_state(conn)

    stats = apply_clusters(
        project, [_result(ids["a"], [ids["a"], ids["b"]])], prune=True
    )

    assert stats == {"clusters": 1, "phrases": 2, "deleted": 2, "pruned": 2}
    assert _cluster_ids(conn) == {-1, conn.execute("SELECT Id FROM Clusters WHERE Id > 20").fetchone()[0]}
    assert conn.execute("SELECT count(*) FROM Phrases").fetchone()[0] == len(phrases_before)
    # c/d were reset to the sentinel, not deleted.
    assert conn.execute("SELECT Cluster FROM Phrases WHERE Id = ?", (ids["c"],)).fetchone()[0] == -1


def test_replace_default_keeps_retired_rows(prepared) -> None:
    project, ids = prepared
    conn = project.connection

    stats = apply_clusters(project, [_result(ids["a"], [ids["a"], ids["b"]])])

    assert stats == {"clusters": 1, "phrases": 2, "deleted": 2}
    assert _cluster_ids(conn) == {-1, 10, 20, conn.execute("SELECT Id FROM Clusters WHERE Id > 20").fetchone()[0]}
    retired = conn.execute(
        "SELECT count(*) FROM Clusters WHERE Id IN (10, 20) AND Disabled = 1"
    ).fetchone()[0]
    assert retired == 2


def test_prune_keeps_clusters_with_remaining_members(prepared) -> None:
    project, ids = prepared
    conn = project.connection

    stats = apply_clusters(
        project,
        [_result(ids["a"], [ids["a"]])],
        replace=False,
        prune=True,
    )

    assert stats == {"clusters": 1, "phrases": 1, "deleted": 0, "pruned": 0}
    assert {10, 20} <= _cluster_ids(conn)
    assert conn.execute("SELECT Cluster FROM Phrases WHERE Id = ?", (ids["b"],)).fetchone()[0] == 10
    assert conn.execute("SELECT Cluster FROM Phrases WHERE Id = ?", (ids["a"],)).fetchone()[0] != 10


def test_prune_keeps_parent_cluster_with_children(prepared) -> None:
    project, ids = prepared
    conn = project.connection
    conn.execute(
        "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, "
        "Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
        "VALUES (30, 10, ?, 1, -1, 0, 0, -1, 1, 3, 2)",
        (encrypt("child"),),
    )
    conn.commit()

    stats = apply_clusters(project, [_result(ids["a"], [ids["a"], ids["b"]])], prune=True)

    assert 10 in _cluster_ids(conn)
    assert 30 not in _cluster_ids(conn)
    assert stats["pruned"] == 2
