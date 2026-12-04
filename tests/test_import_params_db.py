"""T-02: запись «Файла с параметрами» в проект (Phrases/ParValueImp/ColumnsSettings)."""

from __future__ import annotations

import openpyxl

from keyassort.crypto import decrypt, encrypt
from keyassort.importer import read_param_rows


def _csv(path, text: str):
    path.write_text(text, encoding="utf-8")
    return path


def _rows(path, phrase_column=0, param_columns=None):
    return read_param_rows(
        path, phrase_column=phrase_column, param_columns=param_columns or {1: "P_N1"}
    )


def test_import_params_left_writes_phrases_params_and_columns(tmp_path, project):
    source = _csv(
        tmp_path / "params.csv",
        "Ключевое слово;volume\n"
        "купить слона;1000\n"
        "слон цена;250\n"
        "купить слона;999\n"  # внутрифайловый дубль
        "\n",
    )
    rows = _rows(source)
    summary = project.import_param_rows(
        rows,
        target="left",
        param_names={"P_N1": "volume"},
        param_types={"P_N1": "NUM"},
    )
    assert summary["added"] == 2
    assert summary["duplicates"] == 1
    assert summary["columns_added"] == 1

    conn = project.connection
    phrases = {
        decrypt(row["Phrase"]): row
        for row in conn.execute(
            "SELECT Id, Phrase, Cluster, Visible, idTab, SortOrder FROM Phrases"
        )
        if decrypt(row["Phrase"]) in {"купить слона", "слон цена"}
    }
    assert set(phrases) == {"купить слона", "слон цена"}
    for row in phrases.values():
        assert int(row["Cluster"]) == 0
        assert int(row["Visible"]) == 1
        assert int(row["idTab"]) == 1
    value = conn.execute(
        "SELECT P_N1 FROM ParValueImp WHERE ID = ?", (phrases["купить слона"]["Id"],)
    ).fetchone()[0]
    assert value == 1000

    column = conn.execute(
        "SELECT ParamName, ParamType, NameIn, ParamNameNew, prImp, Visible, ColumnType "
        "FROM ColumnsSettings WHERE NameIn = 'P_N1'"
    ).fetchone()
    assert tuple(column) == ("volume", "числовое", "P_N1", "volume", 1, 1, 0)
    tabs = {
        int(row[0])
        for row in conn.execute("SELECT IdTab FROM ColumnsSettingsByTabs WHERE NameIn = 'P_N1'")
    }
    assert tabs == {1, 2}


def test_import_params_xlsx_text_column_and_no_op_repeat(tmp_path, project):
    source = tmp_path / "params.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Ключевое слово", "language"])
    sheet.append(["купить слона", "ru"])
    sheet.append(["слон цена", "ru"])
    workbook.save(source)

    rows = read_param_rows(source, phrase_column=0, param_columns={1: "P_S3"})
    summary = project.import_param_rows(
        rows, param_names={"P_S3": "language"}, param_types={"P_S3": "STR"}
    )
    assert summary["added"] == 2
    params = project.connection.execute(
        "SELECT P_S3 FROM ParValueImp ORDER BY ID"
    ).fetchall()
    assert [row[0] for row in params[-2:]] == ["ru", "ru"]
    column = project.connection.execute(
        "SELECT ParamName, ParamType FROM ColumnsSettings WHERE NameIn = 'P_S3'"
    ).fetchone()
    assert tuple(column) == ("language", "строковое")

    # Повторный импорт без флага не трогает уже заполненные значения.
    phrase_id = project.connection.execute(
        "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
    ).fetchone()[0]
    with project._lock:
        project.connection.execute("UPDATE ParValueImp SET P_S3 = 'en' WHERE ID = ?", (phrase_id,))
    again = project.import_param_rows(rows)
    assert again["added"] == 0
    assert again["skipped"] == 2
    assert project.connection.execute(
        "SELECT P_S3 FROM ParValueImp WHERE ID = ?", (phrase_id,)
    ).fetchone()[0] == "en"


def test_import_params_update_only_empty_values(tmp_path, project):
    source = _csv(
        tmp_path / "update.csv", "Ключевое слово;volume\nкупить слона;321\n"
    )
    rows = _rows(source)
    project.import_param_rows(rows, param_names={"P_N1": "volume"})
    phrase_id = project.connection.execute(
        "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("купить слона"),)
    ).fetchone()[0]
    # Ненулевое значение не перетирается даже с pr_update_params.
    project.import_param_rows(rows, pr_update_params=True)
    assert project.connection.execute(
        "SELECT P_N1 FROM ParValueImp WHERE ID = ?", (phrase_id,)
    ).fetchone()[0] == 321
    # Пустое/дефолтное — обновляется.
    with project._lock:
        project.connection.execute("UPDATE ParValueImp SET P_N1 = 0 WHERE ID = ?", (phrase_id,))
    summary = project.import_param_rows(rows, pr_update_params=True)
    assert summary["updated_params"] == 1
    assert project.connection.execute(
        "SELECT P_N1 FROM ParValueImp WHERE ID = ?", (phrase_id,)
    ).fetchone()[0] == 321


def test_import_params_right_target_creates_res_leaves(tmp_path, project):
    group_id = project.create_group("Правая группа")
    source = _csv(
        tmp_path / "right.csv", "Ключевое слово;volume\nкупить слона;10\nслон цена;20\n"
    )
    rows = _rows(source)
    summary = project.import_param_rows(
        rows, target="right", group_id=group_id, param_names={"P_N1": "volume"}
    )
    assert summary["added"] == 2
    leaves = project.connection.execute(
        "SELECT PhraseID, parentID, idTab FROM ResTable WHERE isGroup = 0 AND parentID = ?",
        (group_id,),
    ).fetchall()
    assert len(leaves) == 2
    for leaf in leaves:
        master = project.connection.execute(
            "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (leaf["PhraseID"],)
        ).fetchone()
        assert int(master["Cluster"]) == -1
        assert int(master["Visible"]) == 0
        assert int(leaf["idTab"]) == 2
    assert project.validate()["ok"] is True


def test_import_params_empty_and_defective_counters(tmp_path, project):
    rows = [
        {"phrase": "", "params": {"P_N1": 1}},
        {"phrase": "купить слона", "params": {"P_N11": 1, "NOPE": 2, "P_N1": 5}},
        {"phrase": "слон цена", "params": {"P_N1": None}},
    ]
    summary = project.import_param_rows(rows, param_names={"P_N1": "volume"})
    assert summary["empty"] == 1
    assert summary["defective"] == 1
    assert summary["added"] == 2


def test_import_params_structure_paths_land_in_groups(tmp_path, project):
    source = _csv(
        tmp_path / "structured.csv",
        "Ключевое слово;Структура;volume\n"
        "купить слона;Cat/Sub;10\n"
        "слон цена;Cat/Other;20\n",
    )
    rows = read_param_rows(
        source, phrase_column=0, param_columns={1: "P_S1", 2: "P_N1"}
    )
    summary = project.import_param_rows(
        rows,
        target="left",
        structure=[row["params"].pop("P_S1") for row in rows],
        param_names={"P_N1": "volume"},
    )
    assert summary["groups_created"] == 3  # Cat, Sub, Other
    cluster_rows = {
        decrypt(row["Name"]): (int(row["Id"]), int(row["ParentID"]))
        for row in project.connection.execute("SELECT Id, Name, ParentID FROM Clusters")
    }
    assert set(("Cat", "Sub", "Other")) <= set(cluster_rows)
    cat_id = cluster_rows["Cat"][0]
    assert cluster_rows["Sub"][1] == cat_id
    assert cluster_rows["Other"][1] == cat_id
    cluster_of = {
        decrypt(row["Phrase"]): int(row["Cluster"])
        for row in project.connection.execute("SELECT Phrase, Cluster FROM Phrases")
    }
    assert cluster_of["купить слона"] == cluster_rows["Sub"][0]
    assert cluster_of["слон цена"] == cluster_rows["Other"][0]
