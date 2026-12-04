"""T-11 backend: «Структура сайта» — кодировка, parent, счётчики, повтор."""

from __future__ import annotations

import pytest

from keyassort.crypto import decrypt, encrypt
from keyassort.formats import (
    FormatError,
    import_structure_txt,
    import_structure_txt_report,
)


def _names(project):
    return {
        decrypt(row["NameGroup"]): int(row["parentID"])
        for row in project.connection.execute(
            "SELECT id, NameGroup, parentID FROM ResTable WHERE isGroup = 1"
        )
    }


def test_structure_txt_utf8_details_and_tree(project, tmp_path):
    source = tmp_path / "structure.txt"
    source.write_text("Cat\n\tSub\n\t\tDeep\n", encoding="utf-8")
    report = import_structure_txt_report(project, source, encoding="utf-8")
    assert report["groups_created"] == 3
    assert report["groups_reused"] == 0
    names = _names(project)
    assert names["Cat"] == 0
    cat_id = next(
        int(row["id"])
        for row in project.connection.execute(
            "SELECT id, NameGroup FROM ResTable WHERE isGroup = 1"
        )
        if decrypt(row["NameGroup"]) == "Cat"
    )
    assert names["Sub"] == cat_id
    assert project.validate()["ok"] is True


def test_structure_txt_cp1251_and_repeat_reuses(project, tmp_path):
    source = tmp_path / "structure-1251.txt"
    source.write_bytes("Финансы\n\tКредиты\n".encode("cp1251"))
    assert import_structure_txt(project, source, encoding="cp1251") == 2
    # Повторный импорт не создаёт дубликатов.
    assert import_structure_txt(project, source, encoding="cp1251") == 0
    finance = project.connection.execute(
        "SELECT id, Phrase FROM ResTable WHERE isGroup = 1 AND NameGroup = ?",
        (encrypt("Финансы"),),
    ).fetchone()
    assert finance is not None
    children = project.connection.execute(
        "SELECT NameGroup FROM ResTable WHERE isGroup = 1 AND parentID = ?",
        (finance["id"],),
    ).fetchall()
    assert [decrypt(row[0]) for row in children] == ["Кредиты"]


def test_structure_txt_parent_and_empty_file(project, tmp_path):
    parent = project.create_group("Корень")
    source = tmp_path / "parent.txt"
    source.write_text("A\n\tB\n", encoding="utf-8")
    report = import_structure_txt_report(project, source, parent_id=parent)
    assert report["groups_created"] == 2
    names = _names(project)
    assert names["A"] == parent

    empty = tmp_path / "empty.txt"
    empty.write_text("\n\n", encoding="utf-8")
    with pytest.raises(FormatError):
        import_structure_txt(project, empty)


def test_structure_txt_invalid_encoding_is_reported(project, tmp_path):
    source = tmp_path / "structure.txt"
    source.write_bytes("Cat\n".encode("utf-8") + b"\xff\xff")
    with pytest.raises(FormatError):
        import_structure_txt(project, source, encoding="utf-8")
