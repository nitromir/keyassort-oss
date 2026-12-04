"""Find&Replace window: delete/navigation/replace matching the oracle.

Covers ``openspec/changes/fix-parity-tails/specs/find-replace/spec.md``:
modeless markup, the «Текущая вкладка» rule with hidden phrases, deletion
with tree repacking, selection-limited replacement, empty/whitespace
replacement and the regex wrappers.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("keyassort.kap", reason="keyassort.kap.KapProject is not available yet")
pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]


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


def _create_group(client: TestClient, name: str) -> int:
    response = client.post(
        "/api/workspace/groups", data={"name": name, "tab": "results"}
    )
    assert response.status_code == 200, response.text
    return int(response.json()["id"])


def _add_phrase(client: TestClient, group_id: int, text: str) -> None:
    response = client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": text},
    )
    assert response.status_code == 200, response.text


def _db_rows(path: Path, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return [tuple(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def _phrase_id(path: Path, text: str) -> int:
    for row in _db_rows(path, "SELECT Id, Phrase FROM Phrases"):
        if crypto.decrypt(str(row[1] or "")) == text:
            return int(row[0])
    raise AssertionError(f"phrase not found: {text}")


def _sort_orders(path: Path, parent_id: int) -> list[int]:
    return [
        int(row[0])
        for row in _db_rows(
            path,
            "SELECT SortOrder FROM ResTable WHERE isGroup = 0 AND parentID = ? "
            "ORDER BY SortOrder, id",
            (parent_id,),
        )
    ]


# ---------------------------------------------------------------------------
# modeless window + navigation metadata
# ---------------------------------------------------------------------------


def test_find_window_is_modeless_and_links_result_rows(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    body = page.text
    assert 'class="ka-overlay ka-overlay-modeless" data-modal="find"' in body
    # Клики вне окна проходят в главную панель, окно остаётся открытым.
    assert ".ka-overlay.ka-overlay-modeless" in body
    assert "pointer-events: none" in body
    assert ".ka-row.ka-found" in body
    script = (PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js")
    source = script.read_text(encoding="utf-8")
    assert "revealPhrase: revealPhrase" in source
    find_source = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace-find.js"
    ).read_text(encoding="utf-8")
    assert "/api/workspace/find/delete" in find_source
    assert "navigateRow(row)" in find_source
    assert "selectedPhraseIds" in find_source


def test_find_rows_carry_group_id_for_navigation(
    client: TestClient, kap_path: Path
) -> None:
    group_id = _create_group(client, "OSS nav group")
    _add_phrase(client, group_id, "oss navigation token")

    right = client.post(
        "/api/workspace/find", data={"query": "oss navigation token", "area": "right"}
    )
    assert right.status_code == 200, right.text
    row = next(
        item for item in right.json()["rows"] if item["text"] == "oss navigation token"
    )
    assert row["group_id"] == group_id
    assert row["record_id"] > 0

    left = client.post(
        "/api/workspace/find", data={"query": "cluster phrase one", "area": "left"}
    )
    assert left.status_code == 200, left.text
    left_row = left.json()["rows"][0]
    assert left_row["group_id"] == 1


# ---------------------------------------------------------------------------
# «Текущая вкладка» + Visible = 0
# ---------------------------------------------------------------------------


def test_current_tab_scope_skips_hidden_phrases(client: TestClient, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "cluster phrase one")
    conn = sqlite3.connect(str(kap_path))
    try:
        conn.execute("UPDATE Phrases SET Visible = 0 WHERE Id = ?", (phrase_id,))
        conn.commit()
    finally:
        conn.close()

    hidden = client.post(
        "/api/workspace/find",
        data={"query": "cluster phrase one", "area": "left", "tabs": "current", "left_tab_id": 1},
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["count"] == 0

    visible = client.post(
        "/api/workspace/find",
        data={"query": "cluster phrase", "area": "left", "tabs": "current", "left_tab_id": 1},
    )
    assert visible.status_code == 200, visible.text
    texts = [row["text"] for row in visible.json()["rows"]]
    assert texts == ["cluster phrase two"]


# ---------------------------------------------------------------------------
# delete + repacking
# ---------------------------------------------------------------------------


def test_find_delete_removes_all_leaf_occurrences(
    client: TestClient, kap_path: Path
) -> None:
    group_one = _create_group(client, "OSS leaf one")
    group_two = _create_group(client, "OSS leaf two")
    _add_phrase(client, group_one, "oss leaf token")
    _add_phrase(client, group_two, "oss leaf token")
    phrase_id = _phrase_id(kap_path, "oss leaf token")

    found = client.post("/api/workspace/find", data={"query": "oss leaf token", "area": "right"})
    assert found.status_code == 200, found.text
    rows = [
        row for row in found.json()["rows"] if row["text"] == "oss leaf token"
    ]
    assert len(rows) == 2
    assert {row["phrase_id"] for row in rows} == {phrase_id}
    assert {row["group_id"] for row in rows} == {group_one, group_two}

    deleted = client.post(
        "/api/workspace/find/delete", data={"ids": str(phrase_id)}
    )
    assert deleted.status_code == 200, deleted.text
    payload = deleted.json()
    assert payload["ok"] is True
    assert payload["deleted"] == 1
    assert payload["rows"] == 2
    assert payload["empty_groups"] == 2

    assert not _db_rows(kap_path, "SELECT Id FROM Phrases WHERE Id = ?", (phrase_id,))
    assert not _db_rows(
        kap_path, "SELECT id FROM ResTable WHERE isGroup = 0 AND PhraseID = ?", (phrase_id,)
    )
    # Пустые группы сохраняются, дерево не рушится.
    assert _db_rows(kap_path, "SELECT id FROM ResTable WHERE id = ? AND isGroup = 1", (group_one,))
    assert _db_rows(kap_path, "SELECT id FROM ResTable WHERE id = ? AND isGroup = 1", (group_two,))
    assert _sort_orders(kap_path, group_one) == []
    assert _sort_orders(kap_path, group_two) == []

    # Счётчики дерева сходятся с БД после удаления.
    tree = client.get("/api/workspace/tree", params={"tab": "results"})
    assert tree.status_code == 200, tree.text
    counts = {}

    def walk(nodes):
        for node in nodes or []:
            counts[int(node["id"])] = int(node.get("count") or 0)
            walk(node.get("children"))

    walk(tree.json()["nodes"])
    assert counts.get(group_one) == 0
    assert counts.get(group_two) == 0


def test_find_delete_repacks_sort_order(client: TestClient, kap_path: Path) -> None:
    group_id = _create_group(client, "OSS repack group")
    _add_phrase(client, group_id, "oss repack alpha")
    _add_phrase(client, group_id, "oss repack beta")
    _add_phrase(client, group_id, "oss repack gamma")
    middle = _phrase_id(kap_path, "oss repack beta")
    assert _sort_orders(kap_path, group_id) == [0, 1, 2]

    deleted = client.post("/api/workspace/find/delete", data={"ids": str(middle)})
    assert deleted.status_code == 200, deleted.text
    assert _sort_orders(kap_path, group_id) == [0, 1]
    texts = [
        crypto.decrypt(str(row[0] or ""))
        for row in _db_rows(
            kap_path,
            "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND parentID = ? "
            "ORDER BY SortOrder, id",
            (group_id,),
        )
    ]
    assert texts == ["oss repack alpha", "oss repack gamma"]


def test_find_delete_rejects_bad_ids(client: TestClient) -> None:
    bad = client.post("/api/workspace/find/delete", data={"ids": "abc"})
    assert bad.status_code == 400
    assert "Некорректный" in bad.json()["error"]
    empty = client.post("/api/workspace/find/delete", data={"ids": ""})
    assert empty.status_code == 400


# ---------------------------------------------------------------------------
# replacement by selection, empty/whitespace, regex
# ---------------------------------------------------------------------------


def test_replace_selection_updates_all_leaves(client: TestClient, kap_path: Path) -> None:
    group_one = _create_group(client, "OSS replace leaf one")
    group_two = _create_group(client, "OSS replace leaf two")
    _add_phrase(client, group_one, "oss replace leaf token")
    _add_phrase(client, group_two, "oss replace leaf token")
    phrase_id = _phrase_id(kap_path, "oss replace leaf token")

    replaced = client.post(
        "/api/workspace/replace",
        data={
            "query": "leaf token",
            "replacement": "leaf changed",
            "ids": str(phrase_id),
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["replaced"] == 1

    texts = {
        crypto.decrypt(str(row[0] or ""))
        for row in _db_rows(
            kap_path,
            "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
            (phrase_id,),
        )
    }
    assert texts == {"oss replace leaf changed"}


def test_replace_empty_and_whitespace_result_is_skipped(
    client: TestClient, kap_path: Path
) -> None:
    group_id = _create_group(client, "OSS empty replace")
    _add_phrase(client, group_id, "oss empty target")
    phrase_id = _phrase_id(kap_path, "oss empty target")

    empty = client.post(
        "/api/workspace/replace",
        data={"query": "oss empty target", "replacement": "", "ids": str(phrase_id)},
    )
    assert empty.status_code == 200, empty.text
    payload = empty.json()
    assert payload["replaced"] == 0
    assert payload["skipped"][0]["reason"] == "empty"
    assert "пустой результат" in payload["skipped"][0]["message"]
    assert _phrase_id(kap_path, "oss empty target") == phrase_id

    spaces = client.post(
        "/api/workspace/replace",
        data={"query": "oss empty target", "replacement": "   ", "ids": str(phrase_id)},
    )
    assert spaces.status_code == 200, spaces.text
    assert spaces.json()["replaced"] == 0
    assert _phrase_id(kap_path, "oss empty target") == phrase_id


def test_replace_regex_wrappers_and_invalid_pattern(
    client: TestClient, kap_path: Path
) -> None:
    group_id = _create_group(client, "OSS regex group")
    _add_phrase(client, group_id, "oss regex alpha 123")
    _add_phrase(client, group_id, "oss crmx token")
    phrase_id = _phrase_id(kap_path, "oss regex alpha 123")

    # .NET-токены замены: $2/$1 -> группы.
    replaced = client.post(
        "/api/workspace/replace",
        data={
            "query": r"regex (\w+) (\d+)",
            "replacement": "$2-$1",
            "regex": "1",
            "ids": str(phrase_id),
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["replaced"] == 1
    assert _phrase_id(kap_path, "oss 123-alpha") == phrase_id

    # \b в «Слово целиком»: crm не должен совпасть с crmx.
    word = client.post(
        "/api/workspace/find",
        data={"query": r"\bcrm\b", "regex": "1", "match": "word"},
    )
    assert word.status_code == 200, word.text
    texts = [row["text"] for row in word.json()["rows"]]
    assert "oss crmx token" not in texts

    invalid = client.post(
        "/api/workspace/find", data={"query": "([a-", "regex": "1"}
    )
    assert invalid.status_code == 400
    assert "регулярное" in invalid.json()["error"]

    invalid_replace = client.post(
        "/api/workspace/replace",
        data={"query": "([a-", "replacement": "x", "regex": "1"},
    )
    assert invalid_replace.status_code == 400
    assert "регулярное" in invalid_replace.json()["error"]
