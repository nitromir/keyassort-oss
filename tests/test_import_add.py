"""Батч I: ручное добавление фраз в левую панель и паритет импорта.

Сценарии спеки ``import-add-parity``:

* «Ручное добавление фраз» — многострочный ввод, только левая панель
  («НЕ СГРУППИРОВАНО»: ``Cluster=0``, ``Visible=1``, ``idTab=1``), правая
  панель не меняется;
* «Список фраз» (txt) — левая панель;
* «Файл с параметрами» — «Нет» добавляет, «Да» очищает проект;
* «С данными о поисковой выдаче» — фразы + SERP в левую панель;
* «Структура сайта» — группы в правую панель;
* KC4 — выбор групп и режим со структурой (правая) / без (левая);
* «Импорт позиций» — только для фраз, уже находящихся справа.

Проект — синтетическая копия из ``tests/_kap_fixture.py``; эталонный
``bozzone.kap`` не трогается.
"""

from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.formats import import_positions  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "keyassort" / "web" / "static"


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture()
def client(kap_path: Path, settings_db: Path) -> Iterator[TestClient]:
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _sql(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def _count(path: Path, table: str) -> int:
    return int(_sql(path, f"SELECT count(*) FROM {table}")[0][0])


def _phrase_row(path: Path, text: str):
    return _sql(
        path,
        "SELECT Id, Cluster, Visible, idTab FROM Phrases WHERE Phrase = ?",
        (crypto.encrypt(text),),
    )


def _res_leaves(path: Path) -> int:
    return int(_sql(path, "SELECT count(*) FROM ResTable WHERE isGroup = 0")[0][0])


def _walk(nodes):
    for node in nodes or []:
        yield node
        yield from _walk(node.get("children") or [])


# ---------------------------------------------------------------------------
# 2.1 Ручное добавление — в левую панель
# ---------------------------------------------------------------------------


def test_manual_add_dialog_has_no_group_select(client: TestClient) -> None:
    """Диалог ручного добавления не предлагает правую панель/группу."""
    body = client.get("/").text
    assert 'data-modal="add-phrase"' in body
    assert "data-add-phrase-text" in body
    assert "data-add-phrase-group" not in body
    assert "Целевая группа" not in body
    assert "в левую панель" in body

    script = (STATIC / "workspace.js").read_text(encoding="utf-8")
    assert '"/api/workspace/import/text"' in script
    assert "fillAddPhraseGroups" not in script


def test_manual_add_phrases_go_to_left_pane(
    client: TestClient, kap_path: Path
) -> None:
    """Две фразы из ручного добавления — в «НЕ СГРУППИРОВАНО», правая цела."""
    right_before = _count(kap_path, "ResTable")
    clusters_before = _count(kap_path, "Clusters")
    right_tree_before = client.get("/api/workspace/tree", params={"tab": "results"})
    assert right_tree_before.status_code == 200, right_tree_before.text
    right_names_before = {
        node["name"] for node in _walk(right_tree_before.json()["nodes"])
    }

    response = client.post(
        "/api/workspace/import/text",
        data={"text": "ручн альфа\nручн бета\n", "clear": "0"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 2

    for text in ("ручн альфа", "ручн бета"):
        rows = _phrase_row(kap_path, text)
        assert len(rows) == 1, text
        row = rows[0]
        assert (int(row["Cluster"]), int(row["Visible"]), int(row["idTab"])) == (0, 1, 1)
        phrase_id = int(row["Id"])
        assert _sql(
            kap_path, "SELECT count(*) FROM ParValueImp WHERE ID = ?", (phrase_id,)
        )[0][0] == 1
        # Правой панели (листа ResTable) у фразы нет.
        assert _sql(
            kap_path, "SELECT count(*) FROM ResTable WHERE PhraseID = ?", (phrase_id,)
        )[0][0] == 0

    assert _count(kap_path, "ResTable") == right_before
    assert _count(kap_path, "Clusters") == clusters_before
    right_tree_after = client.get("/api/workspace/tree", params={"tab": "results"})
    assert right_tree_after.status_code == 200, right_tree_after.text
    assert {
        node["name"] for node in _walk(right_tree_after.json()["nodes"])
    } == right_names_before


# ---------------------------------------------------------------------------
# 2.2 Паритет вариантов импорта
# ---------------------------------------------------------------------------


def test_import_phrase_list_txt_goes_left(
    client: TestClient, kap_path: Path, tmp_path: Path
) -> None:
    """«Список фраз» (txt) — в левую панель, правая не меняется."""
    source = tmp_path / "phrases.txt"
    source.write_text("файл альфа\nфайл бета\n", encoding="utf-8")
    right_before = _res_leaves(kap_path)

    response = client.post(
        "/api/workspace/import/phrases",
        data={"path": str(source), "encoding": "utf-8", "clear": "0"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 2

    for text in ("файл альфа", "файл бета"):
        row = _phrase_row(kap_path, text)[0]
        assert (int(row["Cluster"]), int(row["Visible"]), int(row["idTab"])) == (0, 1, 1)
        assert _sql(
            kap_path, "SELECT count(*) FROM ResTable WHERE PhraseID = ?", (int(row["Id"]),)
        )[0][0] == 0
    assert _res_leaves(kap_path) == right_before


def test_import_params_append_and_clear(
    client: TestClient, kap_path: Path
) -> None:
    """«Файл с параметрами»: «Нет» — добавить, «Да» — очистить проект."""
    body = (
        "Фраза;Объём\n"
        "парам альфа;5\n"
        "парам бета;7\n"
    ).encode("utf-8")
    right_before = _res_leaves(kap_path)

    appended = client.post(
        "/api/workspace/import/params",
        files={"file": ("params.csv", body, "text/csv")},
        data={"phrase_column": "0", "param_mapping": ["1:auto"], "target": "left"},
    )
    assert appended.status_code == 200, appended.text
    summary = appended.json()
    assert summary["added"] == 2
    assert summary["cleared"] is False
    for text in ("парам альфа", "парам бета"):
        row = _phrase_row(kap_path, text)[0]
        assert int(row["Cluster"]) == 0
        assert int(row["Visible"]) == 1
    assert _res_leaves(kap_path) == right_before  # «Нет» правая панель цела

    replacement = (
        "Фраза\n"
        "только новая\n"
    ).encode("utf-8")
    cleared = client.post(
        "/api/workspace/import/params",
        files={"file": ("params2.csv", replacement, "text/csv")},
        data={"phrase_column": "0", "target": "left", "clear": "1"},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["cleared"] is True
    # «Да» — проект очищен: остались только фразы нового файла.
    assert int(_sql(kap_path, "SELECT count(*) FROM Phrases")[0][0]) == 1
    assert _phrase_row(kap_path, "только новая")


def test_import_serp_goes_left(client: TestClient, kap_path: Path) -> None:
    """«С данными о поисковой выдаче» — фразы + SERP в левую панель."""
    body = (
        "Фраза;URL1;URL2\n"
        "серп альфа;https://a.example/1;https://b.example/2\n"
        "серп бета;https://a.example/3;\n"
    ).encode("utf-8")
    right_before = _res_leaves(kap_path)

    response = client.post(
        "/api/workspace/import/serp",
        files={"file": ("serp.csv", body, "text/csv")},
        data={"phrase_column": "0", "engine": "google"},
    )
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["phrases_added"] == 2
    for text in ("серп альфа", "серп бета"):
        row = _phrase_row(kap_path, text)[0]
        assert (int(row["Cluster"]), int(row["Visible"]), int(row["idTab"])) == (0, 1, 1)
    assert _res_leaves(kap_path) == right_before


def test_import_structure_goes_right(client: TestClient, kap_path: Path) -> None:
    """«Структура сайта» — группы в правой панели, левая не меняется."""
    source = kap_path.parent / "structure.txt"
    source.write_text("Сайт\n\tУслуги\n\t\tSEO\n", encoding="utf-8")
    left_before = _count(kap_path, "Phrases")

    response = client.post(
        "/api/workspace/import/structure",
        data={"path": str(source), "encoding": "utf-8"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["groups_created"] == 3

    tree = client.get("/api/workspace/tree", params={"tab": "results"})
    assert tree.status_code == 200, tree.text
    names = {node["name"] for node in _walk(tree.json()["nodes"])}
    assert {"Сайт", "Услуги", "SEO"} <= names
    assert _count(kap_path, "Phrases") == left_before


def _build_kc4(path: Path) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE Groups (Id INTEGER PRIMARY KEY, ParentId INTEGER, Name BLOB)"
        )
        conn.execute(
            "INSERT INTO Groups (Id, ParentId, Name) VALUES (1, 0, ?)",
            ("Категория".encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO Groups (Id, ParentId, Name) VALUES (2, 1, ?)",
            (gzip.compress("Подкатегория".encode("utf-8")),),
        )
        conn.execute(
            "CREATE TABLE Keywords (Id INTEGER PRIMARY KEY, Keyword BLOB, GroupId INTEGER)"
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId) VALUES (1, ?, 2)",
            (gzip.compress("кц фраза".encode("utf-8")),),
        )
        conn.execute("CREATE TABLE SearchEngines (Id INTEGER PRIMARY KEY, Name TEXT)")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (1, 'Yandex')")
        conn.commit()
    finally:
        conn.close()
    return path


def test_import_kc4_right_mode_with_group_selection(
    client: TestClient, kap_path: Path, tmp_path: Path
) -> None:
    """KC4: режим со структурой (правая) + выбор групп."""
    source = _build_kc4(tmp_path / "project.kc4")
    clusters_before = _count(kap_path, "Clusters")

    response = client.post(
        "/api/workspace/import/kc4",
        files={"file": ("project.kc4", source.read_bytes(), "application/octet-stream")},
        data={"mode": "right", "group_ids": ["1"]},
    )
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["mode"] == "right"
    assert summary["groups"] == 2
    assert summary["phrases_added"] == 1

    groups = {
        crypto.decrypt(str(row[0]))
        for row in _sql(kap_path, "SELECT NameGroup FROM ResTable WHERE isGroup = 1")
    }
    assert {"Категория", "Подкатегория"} <= groups
    assert _count(kap_path, "Clusters") == clusters_before  # левая не тронута


def test_import_positions_only_for_right_pane_phrases(project: KapProject) -> None:
    """«Импорт позиций» пишет Positions фразе, уже находящейся справа.

    Верхняя часть сценария: фраза ``crm for agency`` есть в ``ResTable``;
    импорт не создаёт новых строк ``ResTable`` и пишет только ``Positions``.
    """
    res_rows = {
        crypto.decrypt(str(row[0]))
        for row in project.connection.execute(
            "SELECT p.Phrase FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID "
            "WHERE r.isGroup = 0"
        )
    }
    assert "crm for agency" in res_rows
    right_before = int(
        project.connection.execute("SELECT count(*) FROM ResTable").fetchone()[0]
    )
    source = Path(project.path).parent / "positions.csv"
    source.write_text("Ключевое слово;05.05.2023\ncrm for agency;5\n", encoding="utf-8")

    written = import_positions(project, source, create_column=True)
    assert written == 1
    assert int(project.connection.execute("SELECT count(*) FROM ResTable").fetchone()[0]) == (
        right_before
    )
    dates = {
        str(row[0])
        for row in project.connection.execute("SELECT DISTINCT Date FROM Positions")
    }
    assert dates == {"2023-05-05"}


def test_import_text_rejects_right_tab_as_target(
    client: TestClient, kap_path: Path
) -> None:
    """Подсказки добавляются только в левую вкладку: правая — ошибка 400."""
    response = client.post(
        "/api/workspace/import/text",
        data={"text": "подсказка вправо", "tab_id": "2"},
    )
    assert response.status_code == 400
    assert "not a clusters tab" in response.json()["error"]
    assert not _phrase_row(kap_path, "подсказка вправо")
