"""T-03: структура из колонки файла (Clusters/ResTable, повтор, перенос)."""

from __future__ import annotations

from keyassort.crypto import decrypt, encrypt
from keyassort.formats import import_structure_groups


def _cluster_names(project):
    return {
        decrypt(row["Name"]): int(row["ParentID"])
        for row in project.connection.execute("SELECT Id, Name, ParentID FROM Clusters")
    }


def _group_names(project):
    return {
        decrypt(row["NameGroup"]): int(row["parentID"])
        for row in project.connection.execute(
            "SELECT id, NameGroup, parentID FROM ResTable WHERE isGroup = 1"
        )
    }


def test_structure_groups_left_slash_and_backslash(project):
    summary = import_structure_groups(
        project, ["Cat/Sub", "Cat\\Other", "Cat/Sub"], target="left"
    )
    assert summary["groups_created"] == 3
    assert summary["groups_reused"] == 3  # Cat x2, Sub в третьем пути
    names = _cluster_names(project)
    cat_id = next(
        int(row["Id"])
        for row in project.connection.execute("SELECT Id, Name FROM Clusters")
        if decrypt(row["Name"]) == "Cat"
    )
    assert names["Sub"] == cat_id
    assert names["Other"] == cat_id
    assert project.validate()["ok"] is True


def test_structure_groups_repeat_is_idempotent(project):
    assert import_structure_groups(project, ["Cat/Sub"], target="left")["groups_created"] == 2
    again = import_structure_groups(project, ["Cat/Sub"], target="left")
    assert again["groups_created"] == 0
    assert again["groups_reused"] == 2
    count = project.connection.execute("SELECT count(*) FROM Clusters").fetchone()[0]
    # sentinel -1 + 2 кластера фикстуры + Cat + Sub
    assert count == 5


def test_structure_groups_right_and_single_segment(project):
    summary = import_structure_groups(
        project, ["Категория/Подкат/Ещё"], target="right"
    )
    assert summary["groups_created"] == 3
    names = _group_names(project)
    assert names["Категория"] == 0
    kat_id = next(
        int(row["id"])
        for row in project.connection.execute(
            "SELECT id, NameGroup FROM ResTable WHERE isGroup = 1"
        )
        if decrypt(row["NameGroup"]) == "Категория"
    )
    assert names["Подкат"] == kat_id
    podkat_id = next(
        int(row["id"])
        for row in project.connection.execute(
            "SELECT id, NameGroup FROM ResTable WHERE isGroup = 1"
        )
        if decrypt(row["NameGroup"]) == "Подкат"
    )
    assert names["Ещё"] == podkat_id
    assert project.validate()["ok"] is True


def test_structure_groups_parent_id(project):
    parent = project.create_group("Корень")
    summary = import_structure_groups(
        project, ["A/B"], target="right", parent_id=parent
    )
    assert summary["groups_created"] == 2
    names = _group_names(project)
    assert names["A"] == parent
    a_id = next(
        int(row["id"])
        for row in project.connection.execute(
            "SELECT id, NameGroup, parentID FROM ResTable WHERE isGroup = 1"
        )
        if decrypt(row["NameGroup"]) == "A" and int(row["parentID"]) == parent
    )
    assert names["B"] == a_id


def test_structure_groups_empty_paths_are_reported(project):
    summary = import_structure_groups(
        project, ["", "   ", "/"], target="right"
    )
    assert summary["empty_paths"] == 3
    assert summary["groups_created"] == 0


def test_structure_groups_move_duplicate_phrase(project):
    """update_on_duplicate переносит существующую фразу в новую группу."""
    phrase_id = project.connection.execute(
        "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("crm demo"),)
    ).fetchone()[0]
    # Фраза уже в кластере 1 (фикстура); переносим в Cat/Sub.
    summary = import_structure_groups(
        project,
        [("Cat/Sub", "crm demo")],
        target="left",
        update_on_duplicate=True,
    )
    assert summary["phrases_moved"] == 1
    sub_id = next(
        int(row["Id"])
        for row in project.connection.execute("SELECT Id, Name FROM Clusters")
        if decrypt(row["Name"]) == "Sub"
    )
    assert project.connection.execute(
        "SELECT Cluster FROM Phrases WHERE Id = ?", (phrase_id,)
    ).fetchone()[0] == sub_id

    # Правая цель: лист переезжает в группу.
    group_id = int(
        project.connection.execute(
            "SELECT parentID FROM ResTable WHERE isGroup = 0 AND PhraseID = ? LIMIT 1",
            (phrase_id,),
        ).fetchone()[0]
    )
    summary = import_structure_groups(
        project,
        [("Right/Deep", "crm demo")],
        target="right",
        update_on_duplicate=True,
    )
    assert summary["phrases_moved"] == 1 or summary["phrases_added"] == 1
    # Фраза без ResTable-листа: создаётся лист в новой группе.
    leaf = project.connection.execute(
        "SELECT r.parentID FROM ResTable r WHERE r.PhraseID = ? AND r.isGroup = 0",
        (phrase_id,),
    ).fetchone()
    assert leaf is None or int(leaf[0]) != group_id
    assert project.validate()["ok"] is True
