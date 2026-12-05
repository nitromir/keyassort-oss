"""B5: менеджер стоп-слов — разметка, CRUD, фильтр, область поиска."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture()
def client(kap_path: Path, settings_db: Path):  # noqa: ANN201
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as instance:
        yield instance


def _create_list(client: TestClient, name: str = "Мои стоп-слова", scope: str = "local") -> int:
    response = client.post(
        "/api/workspace/stopwords/list/create",
        data={"scope": scope, "name": name},
    )
    assert response.status_code == 200, response.text
    return int(response.json()["list_id"])


def _lists(client: TestClient, scope: str = "local") -> list[dict]:
    response = client.get("/api/workspace/stopwords", params={"scope": scope})
    assert response.status_code == 200, response.text
    return response.json()["lists"]


def test_stopwords_manager_markup(client: TestClient) -> None:
    body = client.get("/").text
    assert 'data-modal="stopwords"' in body
    # Подписи сверены по живому оракулу (окно «Стоп-слова»).
    for label in (
        "Глобальные",
        "Локальные",
        "Зависимость от словоформы",
        "Да (частичное вхождение)",
        "Да (полное вхождение)",
        "Нет",
        "Добавьте новое стоп-слово и нажмите Enter",
        "Добавить списком",
        "Фильтр. Введите текст.",
        "Стоп-слова",
        "Искать все стоп-слова в этой группе",
        "Искать только отмеченные",
    ):
        assert label in body, label
    assert 'name="stopwords-mode"' in body
    assert 'name="stopwords-wordform"' in body
    assert 'name="stopwords-area"' in body
    assert "data-stopwords-list" in body
    assert "data-stopwords-filter" in body
    assert "data-stopwords-words" in body
    assert "data-stopwords-remove" in body


def test_stopwords_add_and_add_list(client: TestClient) -> None:
    list_id = _create_list(client)
    single = client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "zoho"},
    )
    assert single.json()["added"] == 1
    batch = client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "hubspot\nsalesforce\nbitrix\n"},
    )
    assert batch.json()["added"] == 3
    target = next(item for item in _lists(client) if item["id"] == list_id)
    assert target["count"] == 4
    assert target["words"] == ["zoho", "hubspot", "salesforce", "bitrix"]


def test_stopwords_duplicates_are_case_insensitive(client: TestClient) -> None:
    list_id = _create_list(client)
    client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "zoho"},
    )
    response = client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "ZOHO\nzoho"},
    )
    assert response.json()["added"] == 0
    target = next(item for item in _lists(client) if item["id"] == list_id)
    assert target["count"] == 1


def test_stopwords_remove_checked(client: TestClient) -> None:
    list_id = _create_list(client)
    client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "zoho\nhubspot"},
    )
    response = client.post(
        "/api/workspace/stopwords/remove",
        data={"scope": "local", "list_id": list_id, "words": "zoho\nhubspot"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["removed"] == 2
    target = next(item for item in _lists(client) if item["id"] == list_id)
    assert target["count"] == 0


def test_stopwords_filter_contract(client: TestClient) -> None:
    """Фильтр в окне — подстрока; сервер отдаёт полный список слов."""
    list_id = _create_list(client)
    client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "zoho\nhubspot\nsalesforce"},
    )
    target = next(item for item in _lists(client) if item["id"] == list_id)
    filtered = [word for word in target["words"] if "hub" in word.lower()]
    assert filtered == ["hubspot"]


def test_stopwords_global_lists_are_separate(client: TestClient) -> None:
    global_id = _create_list(client, name="Глобальные", scope="global")
    added = client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "global", "list_id": global_id, "words": "zoho"},
    )
    assert added.json()["added"] == 1
    global_lists = _lists(client, "global")
    assert [item["id"] for item in global_lists] == [global_id]
    assert global_lists[0]["words"] == ["zoho"]
    # глобальные не попадают в локальные
    assert _lists(client, "local") == []
    removed = client.post(
        "/api/workspace/stopwords/remove",
        data={"scope": "global", "list_id": global_id, "words": "zoho"},
    )
    assert removed.json()["removed"] == 1
    deleted = client.post(
        "/api/workspace/stopwords/list/delete",
        data={"scope": "global", "list_id": global_id},
    )
    assert deleted.json()["removed"] == 1
    assert _lists(client, "global") == []


def test_stopwords_apply_restricted_to_marked(
    client: TestClient, kap_path: Path
) -> None:
    list_id = _create_list(client)
    client.post(
        "/api/workspace/stopwords/add",
        data={"scope": "local", "list_id": list_id, "words": "crm"},
    )
    with KapProject(kap_path, readonly=True) as project:
        rows = project.connection.execute(
            "SELECT PhraseID, Phrase FROM ResTable WHERE isGroup = 0"
        ).fetchall()
    matching = [
        int(row[0])
        for row in rows
        if "crm" in crypto.decrypt(str(row[1])).casefold()
    ]
    assert len(matching) >= 2
    marked = matching[0]
    restricted = client.post(
        "/api/workspace/stopwords/apply",
        data={
            "list_id": list_id,
            "scope": "all",
            "wordform": "partial",
            "ids": str(marked),
        },
    )
    payload = restricted.json()
    assert payload["count"] == 1
    assert [row["id"] for row in payload["rows"]] == [marked]
    whole = client.post(
        "/api/workspace/stopwords/apply",
        data={"list_id": list_id, "scope": "all", "wordform": "partial"},
    )
    assert whole.json()["count"] >= len(matching)
