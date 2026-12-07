"""T-04/T-08/T-09/T-10/T-11/T-14: web wrappers for File -> Импорт.

Every test works on a temporary copy of the synthetic ``.kap`` project built
by ``tests/_kap_fixture.py``; the reference project is never touched.
"""

from __future__ import annotations

import gzip
import re
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from _kap_fixture import build_project  # noqa: E402
from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402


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


def _cipher(text: str) -> str:
    return crypto.encrypt(text)


def _phrase_row(project_path: Path, text: str):
    connection = sqlite3.connect(str(project_path))
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(
            "SELECT Id, Cluster, Visible, idTab FROM Phrases WHERE Phrase = ?",
            (_cipher(text),),
        ).fetchone()
    finally:
        connection.close()


def _columns(project_path: Path) -> set[str]:
    connection = sqlite3.connect(str(project_path))
    try:
        try:
            rows = connection.execute("SELECT NameIn FROM ColumnsSettings").fetchall()
        except sqlite3.Error:
            return set()
        return {str(row[0]) for row in rows}
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# T-04: Файл с параметрами
# ---------------------------------------------------------------------------


def test_params_inspect_and_import_csv(client: TestClient, kap_path: Path) -> None:
    body = (
        "Ключевое слово;Частотность;Язык\n"
        "купить слона;120;ru\n"
        "слон цена;15;en\n"
    ).encode("utf-8")
    inspected = client.post(
        "/api/workspace/import/params/inspect",
        files={"file": ("params.csv", body, "text/csv")},
    )
    assert inspected.status_code == 200, inspected.text
    payload = inspected.json()
    assert [column["header"] for column in payload["columns"]] == [
        "Ключевое слово",
        "Частотность",
        "Язык",
    ]
    assert [column["detected_type"] for column in payload["columns"]] == [
        "STR",
        "NUM",
        "STR",
    ]
    assert payload["suggested_phrase_column"] == 0
    assert payload["row_count"] == 2
    assert payload["existing_columns"] == []

    imported = client.post(
        "/api/workspace/import/params",
        files={"file": ("params.csv", body, "text/csv")},
        data={
            "phrase_column": "0",
            "param_mapping": ["1:auto", "2:P_S3"],
            "target": "left",
        },
    )
    assert imported.status_code == 200, imported.text
    summary = imported.json()
    assert summary["added"] == 2
    assert summary["columns_added"] == 2
    assert summary["target"] == "left"
    assert summary["rows"] == 2

    row = _phrase_row(kap_path, "купить слона")
    assert row is not None
    assert int(row["Cluster"]) == 0
    assert int(row["Visible"]) == 1
    connection = sqlite3.connect(str(kap_path))
    try:
        params = connection.execute(
            "SELECT P_N1, P_S3 FROM ParValueImp WHERE ID = ?", (int(row["Id"]),)
        ).fetchone()
        assert params == (120.0, "ru")
        names = dict(
            connection.execute(
                "SELECT NameIn, ParamName FROM ColumnsSettings "
                "WHERE NameIn IN ('P_N1', 'P_S3')"
            ).fetchall()
        )
        assert names == {"P_N1": "Частотность", "P_S3": "Язык"}
    finally:
        connection.close()


def test_params_import_structure_and_update_params(
    client: TestClient, kap_path: Path
) -> None:
    body = (
        "Фраза;Объём;Структура\n"
        "новая фраза;5;Категория/Подкатегория\n"
    ).encode("utf-8")
    imported = client.post(
        "/api/workspace/import/params",
        files={"file": ("params.csv", body, "text/csv")},
        data={
            "phrase_column": "0",
            "param_mapping": ["1:auto"],
            "structure_column": "2",
            "target": "right",
        },
    )
    assert imported.status_code == 200, imported.text
    summary = imported.json()
    assert summary["added"] == 1
    assert summary["groups_created"] == 2
    row = _phrase_row(kap_path, "новая фраза")
    assert row is not None
    assert int(row["Cluster"]) == -1
    assert int(row["Visible"]) == 0
    connection = sqlite3.connect(str(kap_path))
    try:
        leaf = connection.execute(
            "SELECT r.parentID FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID "
            "WHERE p.Phrase = ? AND r.isGroup = 0",
            (_cipher("новая фраза"),),
        ).fetchone()
        assert leaf is not None
        parent = connection.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (int(leaf[0]),)
        ).fetchone()
        assert parent is not None
    finally:
        connection.close()

    repeated = client.post(
        "/api/workspace/import/params",
        files={"file": ("params.csv", body, "text/csv")},
        data={
            "phrase_column": "0",
            "param_mapping": ["1:auto"],
            "update_params": "1",
            "target": "right",
        },
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["added"] == 0
    assert repeated.json()["skipped"] == 1


def test_params_empty_file_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/workspace/import/params/inspect",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert response.status_code == 400
    assert "пуст" in response.json()["error"].casefold() or "empty" in response.json()[
        "error"
    ].casefold()


# ---------------------------------------------------------------------------
# T-08: С данными о поисковой выдаче
# ---------------------------------------------------------------------------


def test_serp_inspect_and_import(client: TestClient, kap_path: Path) -> None:
    body = (
        "Фраза;URL1;URL2\n"
        "купить слона;https://a.example/1;https://b.example/2\n"
        "слон цена;https://a.example/3;\n"
    ).encode("utf-8")
    inspected = client.post(
        "/api/workspace/import/serp/inspect",
        files={"file": ("serp.csv", body, "text/csv")},
    )
    assert inspected.status_code == 200, inspected.text
    payload = inspected.json()
    assert payload["suggested_phrase_column"] == 0
    assert payload["url_columns"] == [1, 2]
    assert payload["rows"] == 2

    imported = client.post(
        "/api/workspace/import/serp",
        files={"file": ("serp.csv", body, "text/csv")},
        data={"phrase_column": "0", "engine": "google"},
    )
    assert imported.status_code == 200, imported.text
    summary = imported.json()
    assert summary["phrases_added"] == 2
    assert summary["serp_rows"] == 3
    assert summary["phrases_with_data"] == 2

    row = _phrase_row(kap_path, "купить слона")
    assert row is not None
    connection = sqlite3.connect(str(kap_path))
    try:
        rows = connection.execute(
            "SELECT s.npp, u.url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
            "WHERE s.id_phrase = ? AND s.SearchSystem = 2 ORDER BY s.npp",
            (int(row["Id"]),),
        ).fetchall()
        assert rows == [(1, "https://a.example/1"), (2, "https://b.example/2")]
    finally:
        connection.close()

    repeated = client.post(
        "/api/workspace/import/serp",
        files={"file": ("serp.csv", body, "text/csv")},
        data={"phrase_column": "0", "engine": "google", "replace": "1"},
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["replaced_rows"] >= 2


# ---------------------------------------------------------------------------
# T-11: Структура сайта
# ---------------------------------------------------------------------------


def test_structure_import_utf8_and_cp1251(client: TestClient, kap_path: Path) -> None:
    utf8 = kap_path.parent / "structure-utf8.txt"
    utf8.write_text("Главная\n\tУслуги\n\t\tSEO\n", encoding="utf-8")
    response = client.post(
        "/api/workspace/import/structure",
        data={"path": utf8.name, "encoding": "utf-8"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["groups_created"] == 3

    cp1251 = kap_path.parent / "structure-cp1251.txt"
    cp1251.write_bytes("Главная\n\tМагазин\n".encode("cp1251"))
    response = client.post(
        "/api/workspace/import/structure",
        data={"path": cp1251.name, "encoding": "cp1251"},
    )
    assert response.status_code == 200, response.text
    # The root group already exists from the previous run, so only Магазин
    # is new; the counter reports what was created.
    assert response.json()["groups_created"] == 1
    assert response.json()["groups_reused"] == 1

    empty = kap_path.parent / "structure-empty.txt"
    empty.write_text("\n\t\n", encoding="utf-8")
    refused = client.post(
        "/api/workspace/import/structure", data={"path": empty.name}
    )
    assert refused.status_code == 400
    assert "пуст" in refused.json()["error"].casefold()


# ---------------------------------------------------------------------------
# T-09: Key Collector 4
# ---------------------------------------------------------------------------


def _build_kc4(path: Path) -> Path:
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE Groups (Id INTEGER PRIMARY KEY, ParentId INTEGER, Name BLOB)"
        )
        connection.execute(
            "INSERT INTO Groups (Id, ParentId, Name) VALUES (1, 0, ?)",
            ("Категория".encode("utf-8"),),
        )
        connection.execute(
            "INSERT INTO Groups (Id, ParentId, Name) VALUES (2, 1, ?)",
            (gzip.compress("Подкатегория".encode("utf-8")),),
        )
        connection.execute(
            "CREATE TABLE Keywords (Id INTEGER PRIMARY KEY, Keyword BLOB, GroupId INTEGER, "
            "P_N1 REAL)"
        )
        connection.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId, P_N1) VALUES (1, ?, 2, 100)",
            (gzip.compress("купить слона".encode("utf-8")),),
        )
        connection.execute(
            "CREATE TABLE SearchEngines (Id INTEGER PRIMARY KEY, Name TEXT)"
        )
        connection.execute("INSERT INTO SearchEngines (Id, Name) VALUES (1, 'Yandex')")
        connection.execute(
            "CREATE TABLE SerpUrls (KeywordId INTEGER, SearchEngineId INTEGER, "
            "Position INTEGER, Url BLOB)"
        )
        connection.execute(
            "INSERT INTO SerpUrls (KeywordId, SearchEngineId, Position, Url) "
            "VALUES (1, 1, 1, 'https://yandex.example/one')"
        )
        connection.commit()
    finally:
        connection.close()
    return path


def test_kc4_inspect_and_import_modes(client: TestClient, kap_path: Path) -> None:
    source = _build_kc4(kap_path.parent / "project.kc4")
    inspected = client.post(
        "/api/workspace/import/kc4/inspect", data={"path": source.name}
    )
    assert inspected.status_code == 200, inspected.text
    payload = inspected.json()
    assert payload["phrases"] == 1
    assert {group["name"] for group in payload["groups"]} == {
        "Категория",
        "Подкатегория",
    }
    assert payload["engines"] == ["Yandex"]

    imported = client.post(
        "/api/workspace/import/kc4",
        data={"path": source.name, "mode": "one_list"},
    )
    assert imported.status_code == 200, imported.text
    summary = imported.json()
    assert summary["mode"] == "one_list"
    row = _phrase_row(kap_path, "купить слона")
    assert row is not None
    assert int(row["Cluster"]) == 0
    assert int(row["Visible"]) == 1

    right_project = build_project(kap_path.parent / "kc4-right.kap")
    right_settings = kap_path.parent / "kc4-settings.db"
    sqlite3.connect(right_settings).close()
    right_app = create_app(right_project, settings_db=right_settings)
    with TestClient(right_app) as right_client:
        right = right_client.post(
            "/api/workspace/import/kc4",
            data={"path": source.name, "mode": "right"},
        )
    assert right.status_code == 200, right.text
    assert right.json()["mode"] == "right"
    row = _phrase_row(right_project, "купить слона")
    assert row is not None
    assert int(row["Cluster"]) == -1
    assert int(row["Visible"]) == 0


# ---------------------------------------------------------------------------
# T-10: Объединение проектов
# ---------------------------------------------------------------------------


def test_merge_inspect_and_import_tabs(client: TestClient, kap_path: Path) -> None:
    source = build_project(kap_path.parent / "source.kap")
    inspected = client.post(
        "/api/workspace/import/merge/inspect", data={"path": source.name}
    )
    assert inspected.status_code == 200, inspected.text
    payload = inspected.json()
    assert len(payload["tabs"]) == 2
    assert payload["phrases"] > 0

    tab_ids = [int(tab["id"]) for tab in payload["tabs"]]
    merged = client.post(
        "/api/workspace/import/merge",
        data={"path": source.name, "tabs": [str(tab_ids[0])]},
    )
    assert merged.status_code == 200, merged.text
    summary = merged.json()
    assert summary["tabs_added"] == 1
    with KapProject(kap_path, readonly=True) as project:
        assert len(project.tabs()) == len(tab_ids) + 1

    repeated = client.post(
        "/api/workspace/import/merge",
        data={"path": source.name, "tabs": [str(tab_ids[0])]},
    )
    assert repeated.status_code == 200, repeated.text


# ---------------------------------------------------------------------------
# T-12: Импорт позиций — только существующий NameIn, без свободного имени
# ---------------------------------------------------------------------------


def test_positions_import_rejects_free_text_column(
    client: TestClient, kap_path: Path
) -> None:
    body = "Ключевое слово;01.01.2026\nслон позиция;5\n".encode("utf-8")
    # старый контракт (create_column/new_column_name) игнорируется; колонки
    # в проекте нет → отказ без записи
    response = client.post(
        "/api/workspace/positions/import",
        files={"file": ("positions.csv", body, "text/csv")},
        data={
            "create_column": "1",
            "new_column_name": "CPS_NEW",
            "new_top": "10",
            "new_engine": "google",
            "mapping": "1",
            "phrase_column": "0",
            "position_columns": ["1"],
        },
    )
    assert response.status_code == 400, response.text
    connection = sqlite3.connect(str(kap_path))
    try:
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "Positions" in tables:
            assert connection.execute(
                "SELECT COUNT(*) FROM Positions"
            ).fetchone() == (0,)
        if "PositionColumnsSettings" in tables:
            assert connection.execute(
                "SELECT 1 FROM PositionColumnsSettings WHERE NameIn = 'CPS_NEW'"
            ).fetchone() is None
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# T-14: all File -> Импорт items are active
# ---------------------------------------------------------------------------


def test_positions_import_refreshes_workspace() -> None:
    """Импорт обновляет таблицу и счётчики без ручного ⟳."""
    path = (
        Path(__file__).resolve().parents[1]
        / "src" / "keyassort" / "web" / "static" / "workspace-tools.js"
    )
    script = path.read_text(encoding="utf-8")
    block = script.split("async function runPositionsImport")[1].split(
        "function openPositionsPrune"
    )[0]
    assert "await KA.reloadBothTabs();" in block


def test_import_menu_items_are_enabled(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    labels = [
        "Файл с параметрами",
        "С данными о поисковой выдаче",
        "Список фраз",
        "Ручное добавление фраз",
        "Импорт проекта Key Collector 4",
        "Объединение проектов KeyAssort 3.0",
        "Cтруктура сайта",
        "Импорт позиций",
    ]
    for label in labels:
        match = re.search(
            r"<button[^>]*>([^<]*" + re.escape(label) + r"[^<]*)</button>",
            response.text,
        )
        assert match is not None, f"menu item not found: {label}"
        assert "disabled" not in match.group(0), f"menu item is disabled: {label}"
