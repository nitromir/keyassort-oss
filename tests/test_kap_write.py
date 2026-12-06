"""Write-path tests: CRUD, invariants, backups and transactions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from keyassort import crypto
from keyassort.db import transaction
from keyassort.kap import KapError, KapProject


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def _raw(project: KapProject, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return project.connection.execute(sql, params).fetchall()


def test_create_group_invariants(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        english = _group_id(project, "АНГЛИЙСКИЙ")
        new_id = project.create_group("new group", english)
        rows = _raw(project, "SELECT * FROM ResTable WHERE id = ?", (new_id,))
        row = rows[0]
        assert row["isGroup"] == 1
        assert row["idTab"] == 2
        assert row["BackColor"] == -1
        assert row["Disabled"] == 0
        assert row["idUrlSite"] == -1
        assert row["PhraseID"] == 0
        assert row["SortOrder"] == 3
        assert crypto.decrypt(row["NameGroup"]) == "new group"
        assert crypto.decrypt(row["Phrase"]) == ""
        assert project.group(new_id).name == "new group"


def test_create_group_top_level_and_errors(project: KapProject) -> None:
    new_id = project.create_group("top level")
    assert project.group(new_id).parent_id == 0
    assert project.group(new_id).sort_order == 3
    with pytest.raises(KapError):
        project.create_group("   ")
    with pytest.raises(KapError):
        project.create_group("orphan", parent_id=999_999)


def test_import_phrases_without_group_goes_left(kap_path: Path, tmp_path: Path) -> None:
    source = tmp_path / "phrases.txt"
    source.write_text("alpha\nbeta\n", encoding="utf-8")
    with KapProject(kap_path) as project:
        leaves_before = project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 0"
        ).fetchone()[0]
        result = project.import_phrases(source)
        assert result["added"] == 2
        rows = _raw(
            project,
            "SELECT Cluster, Visible, idTab, SortOrder, Phrase FROM Phrases "
            "WHERE Cluster = 0 ORDER BY SortOrder",
        )
        assert [
            (int(row["Cluster"]), int(row["Visible"]), int(row["idTab"])) for row in rows
        ] == [(0, 1, 1), (0, 1, 1)]
        assert [crypto.decrypt(row["Phrase"]) for row in rows] == ["alpha", "beta"]
        # The reference phrase-list import does not touch ResTable.
        assert project.connection.execute(
            "SELECT count(*) FROM ResTable WHERE isGroup = 0"
        ).fetchone()[0] == leaves_before
        assert project.connection.execute(
            "SELECT count(*) FROM ParValueImp p JOIN Phrases ph ON ph.Id = p.ID "
            "WHERE ph.Cluster = 0"
        ).fetchone()[0] == 2


def test_rename_group(project: KapProject) -> None:
    group_id = _group_id(project, "agency")
    project.rename_group(group_id, "агентство")
    assert project.group(group_id).name == "агентство"
    row = _raw(project, "SELECT NameGroup, Phrase FROM ResTable WHERE id = ?", (group_id,))[0]
    assert crypto.decrypt(row["NameGroup"]) == "агентство"
    # The oracle keeps groups' Phrase column empty; only NameGroup is the name.
    assert crypto.decrypt(row["Phrase"]) == ""
    with pytest.raises(KapError):
        project.rename_group(group_id, "")


def test_move_group_renumbers_siblings(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    crm = _group_id(project, "crm")
    logistics = _group_id(project, "logistics")
    russian = _group_id(project, "РУССКИЙ")
    project.move_group(crm, russian)
    moved = project.group(crm)
    assert moved.parent_id == russian
    assert moved.sort_order == 2
    assert project.groups(parent_id=agency) == []
    english = _group_id(project, "АНГЛИЙСКИЙ")
    english_children = project.groups(parent_id=english)
    assert [child.name for child in english_children] == ["agency", "logistics"]
    assert [child.sort_order for child in english_children] == [1, 2]
    assert project.group(logistics).sort_order == 2
    assert [child.name for child in project.groups(parent_id=russian)] == ["услуги", "crm"]


def test_move_group_compact_false_matches_oracle_drag(project: KapProject) -> None:
    """Оракул при drag дописывает группу в конец и не сжимает старых соседей."""
    crm = _group_id(project, "crm")
    russian = _group_id(project, "РУССКИЙ")
    root_before = {group.id: group.sort_order for group in project.groups(parent_id=0)}
    children_before = {
        group.id: group.sort_order for group in project.groups(parent_id=russian)
    }
    project.move_group(crm, russian, compact=False)

    moved = project.group(crm)
    assert moved.parent_id == russian
    assert moved.sort_order == max(children_before.values(), default=0) + 1
    assert {
        group.id: group.sort_order for group in project.groups(parent_id=0)
    } == {key: value for key, value in root_before.items() if key != crm}
    assert {
        group.id: group.sort_order
        for group in project.groups(parent_id=russian)
        if group.id != crm
    } == children_before


def test_move_group_rejects_cycles(project: KapProject) -> None:
    english = _group_id(project, "АНГЛИЙСКИЙ")
    agency = _group_id(project, "agency")
    crm = _group_id(project, "crm")
    with pytest.raises(KapError):
        project.move_group(agency, crm)
    with pytest.raises(KapError):
        project.move_group(agency, agency)
    # moving to a valid parent still works afterwards
    project.move_group(agency, english)
    assert project.group(agency).parent_id == english


def test_delete_group_refuses_non_empty(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    with pytest.raises(KapError):
        project.delete_group(agency)
    assert project.group(agency).phrase_count == 12


def test_delete_group_recursive(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        agency = _group_id(project, "agency")
        crm = _group_id(project, "crm")
        before = project.stats()["phrases"]
        project.delete_group(agency, recursive=True)
        assert [group.name for group in project.groups()] == [
            "АНГЛИЙСКИЙ",
            "РУССКИЙ",
            "logistics",
            "услуги",
        ]
        assert project.stats()["phrases"] == before - 14
        assert all(group.id not in (agency, crm) for group in project.groups())
        assert list(kap_path.parent.glob(kap_path.name + ".bak-*"))


def test_delete_empty_group(project: KapProject) -> None:
    logistics = _group_id(project, "logistics")
    project.delete_group(logistics)
    assert logistics not in {group.id for group in project.groups()}


def test_add_phrase_invariants(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        agency = _group_id(project, "agency")
        row_id = project.add_phrase(agency, "  new keyword  ")
        row = _raw(project, "SELECT * FROM ResTable WHERE id = ?", (row_id,))[0]
        assert row["isGroup"] == 0
        assert row["parentID"] == agency
        assert row["idTab"] == 2
        assert row["BackColor"] == -1
        assert row["Disabled"] == 0
        assert row["idUrlSite"] == -1
        assert row["NameGroup"] == ""
        assert row["SortOrder"] == 12
        assert crypto.decrypt(row["Phrase"]) == "new keyword"
        phrase_id = row["PhraseID"]
        assert phrase_id > 0
        phrases_row = _raw(project, "SELECT * FROM Phrases WHERE Id = ?", (phrase_id,))[0]
        assert crypto.decrypt(phrases_row["Phrase"]) == "new keyword"
        assert phrases_row["Cluster"] == -1  # KeyAssort's "not grouped" bucket
        assert phrases_row["Visible"] == 0  # hidden while it lives in ResTable
        assert phrases_row["idTab"] == 1
        meta = _raw(project, "SELECT * FROM ParValueImp WHERE ID = ?", (phrase_id,))
        assert len(meta) == 1
        found = project.phrases(group_id=agency, search="new keyword")
        assert [phrase.text for phrase in found] == ["new keyword"]


def test_add_phrase_reuses_master_row(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    services = _group_id(project, "услуги")
    first = project.add_phrase(agency, "reuse me")
    second = project.add_phrase(services, "reuse me")
    rows = _raw(
        project, "SELECT PhraseID FROM ResTable WHERE id IN (?, ?)", (first, second)
    )
    assert rows[0]["PhraseID"] == rows[1]["PhraseID"]


def test_add_phrase_errors(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    with pytest.raises(KapError):
        project.add_phrase(agency, "   ")
    with pytest.raises(KapError):
        project.add_phrase(999_999, "text")


def test_delete_phrase_renumbers(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    phrases = project.phrases(group_id=agency)
    target = phrases[3]
    project.delete_phrase(target.row_id)
    remaining = project.phrases(group_id=agency)
    assert len(remaining) == 11
    assert [phrase.sort_order for phrase in remaining] == list(range(11))
    assert target.row_id not in {phrase.row_id for phrase in remaining}
    with pytest.raises(KapError):
        project.delete_phrase(target.row_id)


def test_move_phrase(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    services = _group_id(project, "услуги")
    phrase = project.phrases(group_id=agency)[0]
    project.move_phrase(phrase.row_id, services)
    moved = project.phrases(group_id=services)
    assert moved[-1].row_id == phrase.row_id
    assert moved[-1].sort_order == 3
    assert [item.sort_order for item in project.phrases(group_id=agency)] == list(range(11))
    with pytest.raises(KapError):
        project.move_phrase(999_999, services)


def test_delete_phrase_creates_backup(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        phrase = project.phrases(limit=1)[0]
        project.delete_phrase(phrase.row_id)
        backups = list(kap_path.parent.glob(kap_path.name + ".bak-*"))
        assert backups
        assert backups[0].stat().st_size > 0


def test_transaction_rollback(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        conn = project.connection
        before = project.stats()["groups"]
        with pytest.raises(RuntimeError):
            with transaction(conn):
                project.create_group("rolled back")
                raise RuntimeError("boom")
        assert project.stats()["groups"] == before
        assert not conn.in_transaction


def test_failed_write_leaves_project_consistent(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    before = project.stats()
    with pytest.raises(KapError):
        project.move_group(agency, 999_999)
    assert project.stats()["phrases"] == before["phrases"]
    assert project.validate()["ok"] is True


def test_readonly_rejects_all_writes(readonly_project: KapProject) -> None:
    group_id = readonly_project.tree()[0].id
    phrase_row = readonly_project.phrases(limit=1)[0].row_id
    with pytest.raises(KapError):
        readonly_project.create_group("x")
    with pytest.raises(KapError):
        readonly_project.rename_group(group_id, "x")
    with pytest.raises(KapError):
        readonly_project.move_group(group_id, 0)
    with pytest.raises(KapError):
        readonly_project.delete_group(group_id, recursive=True)
    with pytest.raises(KapError):
        readonly_project.add_phrase(group_id, "x")
    with pytest.raises(KapError):
        readonly_project.delete_phrase(phrase_row)
    with pytest.raises(KapError):
        readonly_project.move_phrase(phrase_row, group_id)
    with pytest.raises(KapError):
        readonly_project.vacuum()


def test_group_sort_order_stays_contiguous(project: KapProject) -> None:
    english = _group_id(project, "АНГЛИЙСКИЙ")
    for index in range(3):
        project.create_group(f"extra {index}", english)
    project.delete_group(_group_id(project, "extra 1"))
    children = project.groups(parent_id=english)
    assert [child.sort_order for child in children] == list(range(1, len(children) + 1))


def test_invariants_after_mixed_operations(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        english = _group_id(project, "АНГЛИЙСКИЙ")
        russian = _group_id(project, "РУССКИЙ")
        agency = _group_id(project, "agency")
        group_id = project.create_group("invariants", english)
        for index in range(3):
            project.add_phrase(group_id, f"invariant phrase {index}")
        project.move_group(group_id, russian)
        project.rename_group(group_id, "invariants renamed")
        project.add_phrase(agency, "extra phrase")
        phrases = project.phrases(group_id=agency)
        project.delete_phrase(phrases[0].row_id)
        project.move_phrase(phrases[1].row_id, group_id)

        rows = project.connection.execute(
            "SELECT id, parentID, isGroup, PhraseID, SortOrder, BackColor, Disabled, idUrlSite, "
            "idTab FROM ResTable"
        ).fetchall()
        assert rows
        for row in rows:
            assert row["idTab"] == 2
            assert row["BackColor"] == -1
            assert row["Disabled"] == 0
            assert row["idUrlSite"] == -1
            if row["isGroup"]:
                assert row["PhraseID"] == 0
                assert row["SortOrder"] >= 1
            else:
                assert row["PhraseID"] > 0
                assert row["SortOrder"] >= 0

        by_parent: dict[tuple[int, int], list[int]] = {}
        for row in rows:
            by_parent.setdefault((row["isGroup"], row["parentID"]), []).append(row["SortOrder"])
        for (is_group, _), orders in by_parent.items():
            expected = list(range(1, len(orders) + 1)) if is_group else list(range(len(orders)))
            assert sorted(orders) == expected
        assert project.validate()["ok"] is True


def test_cluster_group_crud(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        cluster_id = project.create_group("new cluster", tab="clusters")
        assert project.group(cluster_id, tab="clusters").tab == "clusters"
        row = _raw(project, "SELECT * FROM Clusters WHERE Id = ?", (cluster_id,))[0]
        assert row["idTab"] == 1
        assert row["BackColor"] == -1
        assert row["Disabled"] == 0
        assert row["idUrlSite"] == -1
        assert row["SortOrder"] == 4
        project.rename_group(cluster_id, "renamed cluster", tab="clusters")
        assert project.group(cluster_id, tab="clusters").name == "renamed cluster"
        project.move_group(cluster_id, -1, tab="clusters")
        assert project.group(cluster_id, tab="clusters").parent_id == -1
        project.delete_group(cluster_id, tab="clusters")
        assert cluster_id not in {cluster.id for cluster in project.clusters()}


def test_delete_phrase_keeps_shared_master_row(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        agency = _group_id(project, "agency")
        services = _group_id(project, "услуги")
        first = project.add_phrase(agency, "shared keyword")
        second = project.add_phrase(services, "shared keyword")
        phrase_id = _raw(project, "SELECT PhraseID FROM ResTable WHERE id = ?", (first,))[0][0]
        project.delete_phrase(first)
        assert _raw(project, "SELECT count(*) FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 1
        assert _raw(project, "SELECT Visible FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 1
        assert _raw(project, "SELECT count(*) FROM ParValueImp WHERE ID = ?", (phrase_id,))[0][0] == 1
        project.delete_phrase(second)
        assert _raw(project, "SELECT count(*) FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 0
        assert _raw(project, "SELECT count(*) FROM ParValueImp WHERE ID = ?", (phrase_id,))[0][0] == 0


def test_delete_phrase_keeps_clustered_phrase(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        agency = _group_id(project, "agency")
        row_id = project.add_phrase(agency, "cluster phrase one")
        phrase_id = _raw(project, "SELECT PhraseID FROM ResTable WHERE id = ?", (row_id,))[0][0]
        # the keyword also belongs to cluster 1
        assert _raw(project, "SELECT Cluster FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 1
        project.delete_phrase(row_id)
        row = _raw(project, "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (phrase_id,))[0]
        assert row["Cluster"] == 1
        assert row["Visible"] == 1
        assert project.cluster_phrases(1)[0].text == "cluster phrase one"


def test_cluster_sentinel_is_protected(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        with pytest.raises(KapError):
            project.delete_group(-1, tab="clusters")
        assert project.group(-1, tab="clusters").name == "НЕ СГРУППИРОВАНО"
