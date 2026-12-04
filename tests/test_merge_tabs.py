"""T-10: merge выбранных вкладок с ремапом idTab, без схлопывания."""

from __future__ import annotations

from keyassort.crypto import decrypt, encrypt
from keyassort.db import transaction
from keyassort.formats import merge_projects
from keyassort.kap import KapProject
from _kap_fixture import build_project


def _add_third_tab(path):
    """Добавить в source вкладку 3 (right) с группой Extra и фразой."""
    with KapProject(path) as source:
        tab_id = source.create_tab("Третья", 1)
        with transaction(source.connection):
            cursor = source.connection.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (0, 1, ?, '', 0, -1, 0, 1, -1, ?, '')",
                (encrypt("Extra"), tab_id),
            )
            group_id = int(cursor.lastrowid)
            phrase_id = int(
                source.connection.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]
            ) + 1
            cipher = encrypt("tab merge phrase")
            source.connection.execute(
                "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, idTab, SortOrder) "
                "VALUES (?, ?, -1, 0, 1, 100)",
                (phrase_id, cipher),
            )
            source.connection.execute(
                "INSERT INTO ParValueImp (ID, Phrase, P_N1) VALUES (?, ?, 42)",
                (phrase_id, cipher),
            )
            source.connection.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (?, 0, '', ?, ?, -1, 0, 1, -1, ?, '')",
                (group_id, cipher, phrase_id, tab_id),
            )
        return tab_id


def test_merge_selected_right_tab_keeps_tab_and_remaps_ids(tmp_path):
    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    source_tab = _add_third_tab(source_path)
    with KapProject(target_path) as target, KapProject(source_path) as source:
        original_rows = target.connection.execute(
            "SELECT count(*) FROM ResTable WHERE idTab = 2"
        ).fetchone()[0]
        original_tabs = target.connection.execute("SELECT count(*) FROM Tabs").fetchone()[0]
        summary = merge_projects(target, source, tabs=[source_tab])
        assert summary["tabs_added"] == 1
        assert summary["groups_added"] == 1
        assert summary["phrases_added"] == 1
        assert summary["params_updated"] == 1
        assert target.connection.execute("SELECT count(*) FROM Tabs").fetchone()[0] == original_tabs + 1
        # Исходное правое дерево цели не раздулось: вкладка не схлопнута.
        assert target.connection.execute(
            "SELECT count(*) FROM ResTable WHERE idTab = 2"
        ).fetchone()[0] == original_rows

        tab = target.connection.execute(
            "SELECT id, Name, TypeTab, Position FROM Tabs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert tab["Name"] == "Третья"
        assert int(tab["TypeTab"]) == 1
        new_tab_id = int(tab["id"])
        group = target.connection.execute(
            "SELECT id, idTab FROM ResTable WHERE isGroup = 1 AND idTab = ?",
            (new_tab_id,),
        ).fetchone()
        assert group is not None
        leaf = target.connection.execute(
            "SELECT r.idTab, p.Phrase, v.P_N1 FROM ResTable r "
            "JOIN Phrases p ON p.Id = r.PhraseID JOIN ParValueImp v ON v.ID = p.Id "
            "WHERE r.isGroup = 0 AND r.idTab = ?",
            (new_tab_id,),
        ).fetchone()
        assert leaf is not None
        assert decrypt(leaf["Phrase"]) == "tab merge phrase"
        assert leaf["P_N1"] == 42
        assert target.validate()["ok"] is True


def test_merge_selected_left_tab_copies_clusters_and_phrases(tmp_path):
    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    source_tab = 1
    with KapProject(target_path) as target, KapProject(source_path) as source:
        summary = merge_projects(target, source, tabs=[source_tab])
        assert summary["tabs_added"] == 1
        assert summary["clusters_added"] == 2
        assert summary["cluster_phrases_added"] == 2
        new_tab_id = int(
            target.connection.execute("SELECT MAX(id) FROM Tabs").fetchone()[0]
        )
        clusters = target.connection.execute(
            "SELECT Id, idTab FROM Clusters WHERE idTab = ? AND Id <> -1 "
            "ORDER BY Id",
            (new_tab_id,),
        ).fetchall()
        assert len(clusters) == 2
        cluster_ids = [int(row["Id"]) for row in clusters]
        marks = ",".join("?" * len(cluster_ids))
        phrases = target.connection.execute(
            f"SELECT Cluster, idTab FROM Phrases WHERE Cluster IN ({marks})",
            cluster_ids,
        ).fetchall()
        assert len(phrases) == 2
        assert all(int(row["idTab"]) == new_tab_id for row in phrases)
        # Целевые кластеры вкладки 1 не тронуты.
        assert target.connection.execute(
            "SELECT count(*) FROM Clusters WHERE idTab = 1"
        ).fetchone()[0] == 3
        assert target.validate()["ok"] is True


def test_merge_selected_tab_repeat_is_valid(tmp_path):
    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    source_tab = _add_third_tab(source_path)
    with KapProject(target_path) as target, KapProject(source_path) as source:
        merge_projects(target, source, tabs=[source_tab])
        second = merge_projects(target, source, tabs=[source_tab])
        assert second["tabs_added"] == 1
        assert target.connection.execute("SELECT count(*) FROM Tabs").fetchone()[0] == 4
        assert target.validate()["ok"] is True


def test_merge_unknown_tab_raises(tmp_path):
    import pytest

    from keyassort.formats import FormatError

    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    with KapProject(target_path) as target, KapProject(source_path) as source:
        with pytest.raises(FormatError):
            merge_projects(target, source, tabs=[999])


def test_merge_legacy_default_still_flattens(tmp_path):
    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    with KapProject(target_path) as target, KapProject(source_path) as source:
        summary = merge_projects(target, source)
        assert summary["tabs_added"] == 0
        assert summary["groups_added"] == 6
        assert target.connection.execute("SELECT count(*) FROM Tabs").fetchone()[0] == 2
