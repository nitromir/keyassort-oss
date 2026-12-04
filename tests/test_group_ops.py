"""Batch 4 group operations: move-left, reset URL, cut/paste, reset clusters.

The tests drive the same HTTP endpoints the workspace context menus call.  A
temporary synthetic project (``kap_path``) is used, so the oracle reference is
never touched.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

STATIC = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "templates"


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as test_client:
        yield test_client


def _sql(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def _execute(path: Path, query: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(query, params)
        conn.commit()
    finally:
        conn.close()


def _walk(nodes):
    for node in nodes or []:
        yield node
        yield from _walk(getattr(node, "children", None))


def _group_id(path: Path, name: str, tab: str = "results") -> int:
    with KapProject(str(path), readonly=True) as project:
        for node in _walk(project.tree(tab)):
            if node.name == name:
                return int(node.id)
    raise AssertionError(f"group {name!r} not found")


def _row_id(path: Path, text: str) -> int:
    encrypted = crypto.encrypt(text)
    row = _sql(
        path,
        "SELECT id FROM ResTable WHERE isGroup = 0 AND Phrase = ? LIMIT 1",
        (encrypted,),
    )
    assert row
    return int(row[0]["id"])


def _phrase_id(path: Path, text: str) -> int:
    encrypted = crypto.encrypt(text)
    row = _sql(path, "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,))
    assert row
    return int(row[0]["Id"])


def _ops(client: TestClient, action: str, entries: list[dict], **fields):
    data = {"action": action, "entries": json.dumps(entries, ensure_ascii=False)}
    data.update({key: str(value) for key, value in fields.items()})
    response = client.post("/api/workspace/group-ops", data=data)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 4.1 «Сбросить целевой URL»
# ---------------------------------------------------------------------------


def test_reset_target_url_sets_null_or_default(client: TestClient, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "crm for agency")
    _execute(kap_path, "UPDATE Phrases SET TargetURLId = 42 WHERE Id = ?", (phrase_id,))
    payload = _ops(
        client,
        "reset-url",
        [{"tab": "results", "kind": "phrase", "id": phrase_id, "phrase_id": phrase_id}],
    )
    assert payload["updated"] >= 1
    row = _sql(kap_path, "SELECT TargetURLId, Phrase FROM Phrases WHERE Id = ?", (phrase_id,))
    # Reference schema: NOT NULL DEFAULT -1; a nullable copy gets NULL.
    assert row[0]["TargetURLId"] in (None, -1)
    # Other fields stay intact.
    assert crypto.decrypt(str(row[0]["Phrase"])) == "crm for agency"


# ---------------------------------------------------------------------------
# 4.1 «Сбросить кластеризацию»
# ---------------------------------------------------------------------------


def test_reset_clusters_keeps_phrases_and_repacks(client: TestClient, kap_path: Path) -> None:
    payload = _ops(
        client,
        "reset-clusters",
        [{"tab": "clusters", "kind": "group", "id": 1}],
    )
    assert payload["clusters"] == 1
    assert payload["phrases"] == 1
    row = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Phrase = ?", (crypto.encrypt("cluster phrase one"),))
    assert row[0]["Cluster"] == -1
    assert row[0]["Visible"] == 1
    assert _sql(kap_path, "SELECT * FROM Clusters WHERE Id = 1") == []
    roots = _sql(
        kap_path,
        "SELECT Id, SortOrder FROM Clusters WHERE ParentID = 0 ORDER BY SortOrder, Id",
    )
    assert [int(item["SortOrder"]) for item in roots] == list(range(1, len(roots) + 1))
    # The phrase still exists in the left pane.
    assert _sql(kap_path, "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt("cluster phrase one"),))


# ---------------------------------------------------------------------------
# 4.1 «Перенести влево»
# ---------------------------------------------------------------------------


def test_move_phrase_left(client: TestClient, kap_path: Path) -> None:
    agency = _group_id(kap_path, "agency")
    row_id = _row_id(kap_path, "crm for agency")
    phrase_id = _phrase_id(kap_path, "crm for agency")
    payload = _ops(
        client,
        "move-left",
        [{"tab": "results", "kind": "phrase", "id": row_id, "phrase_id": phrase_id}],
    )
    assert payload["moved"] == 1
    assert _sql(kap_path, "SELECT id FROM ResTable WHERE id = ?", (row_id,)) == []
    row = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (phrase_id,))
    assert row[0]["Cluster"] == -1
    assert row[0]["Visible"] == 1
    sorts = _sql(
        kap_path,
        "SELECT SortOrder FROM ResTable WHERE parentID = ? AND isGroup = 0 ORDER BY SortOrder",
        (agency,),
    )
    assert [int(item["SortOrder"]) for item in sorts] == list(range(len(sorts)))


def test_move_group_left_mirrors_tree(client: TestClient, kap_path: Path) -> None:
    crm = _group_id(kap_path, "crm")
    payload = _ops(
        client,
        "move-left",
        [{"tab": "results", "kind": "group", "id": crm}],
    )
    assert payload["moved"] == 1
    assert payload["clusters"] >= 1
    assert payload["phrases"] == 2
    cluster = _sql(
        kap_path,
        "SELECT Id, Name, ParentID FROM Clusters WHERE Id > 0 ORDER BY Id DESC LIMIT 1",
    )[0]
    assert crypto.decrypt(str(cluster["Name"])) == "crm"
    assert _sql(kap_path, "SELECT id FROM ResTable WHERE id = ?", (crm,)) == []
    for text in ("crm pricing", "crm demo"):
        row = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Phrase = ?", (crypto.encrypt(text),))
        assert int(row[0]["Cluster"]) == int(cluster["Id"])
        assert int(row[0]["Visible"]) == 1


# ---------------------------------------------------------------------------
# 4.1 Cut/paste
# ---------------------------------------------------------------------------


def test_paste_phrase_between_right_groups(client: TestClient, kap_path: Path) -> None:
    agency = _group_id(kap_path, "agency")
    crm = _group_id(kap_path, "crm")
    row_id = _row_id(kap_path, "crm for agency")
    _ops(
        client,
        "transfer",
        [{"tab": "results", "kind": "phrase", "id": row_id}],
        target="results",
        target_id=crm,
    )
    row = _sql(kap_path, "SELECT parentID, SortOrder FROM ResTable WHERE id = ?", (row_id,))
    assert int(row[0]["parentID"]) == crm
    for parent in (agency, crm):
        sorts = _sql(
            kap_path,
            "SELECT SortOrder FROM ResTable WHERE parentID = ? AND isGroup = 0 ORDER BY SortOrder",
            (parent,),
        )
        assert [int(item["SortOrder"]) for item in sorts] == list(range(len(sorts)))


def test_paste_results_phrase_into_cluster(client: TestClient, kap_path: Path) -> None:
    row_id = _row_id(kap_path, "crm for agency")
    phrase_id = _phrase_id(kap_path, "crm for agency")
    _ops(
        client,
        "transfer",
        [{"tab": "results", "kind": "phrase", "id": row_id, "phrase_id": phrase_id}],
        target="clusters",
        target_id=1,
    )
    row = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (phrase_id,))
    assert int(row[0]["Cluster"]) == 1
    assert int(row[0]["Visible"]) == 1
    assert _sql(kap_path, "SELECT id FROM ResTable WHERE id = ?", (row_id,)) == []


def test_paste_cluster_phrase_into_right_group(client: TestClient, kap_path: Path) -> None:
    agency = _group_id(kap_path, "agency")
    phrase_id = _phrase_id(kap_path, "cluster phrase one")
    _ops(
        client,
        "transfer",
        [{"tab": "clusters", "kind": "phrase", "id": phrase_id}],
        target="results",
        target_id=agency,
    )
    row = _sql(kap_path, "SELECT parentID, PhraseID FROM ResTable WHERE PhraseID = ?", (phrase_id,))
    assert row and int(row[0]["parentID"]) == agency
    phrase = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (phrase_id,))
    assert int(phrase[0]["Cluster"]) == -1
    assert int(phrase[0]["Visible"]) == 0


def test_paste_cluster_group_into_right(client: TestClient, kap_path: Path) -> None:
    _ops(
        client,
        "transfer",
        [{"tab": "clusters", "kind": "group", "id": 1}],
        target="results",
        target_id=0,
    )
    groups = _sql(kap_path, "SELECT id, NameGroup FROM ResTable WHERE isGroup = 1")
    names = {crypto.decrypt(str(item["NameGroup"])) for item in groups}
    assert "купить" in names
    assert _sql(kap_path, "SELECT Id FROM Clusters WHERE Id = 1") == []
    row = _sql(
        kap_path,
        "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND Phrase = ?",
        (crypto.encrypt("cluster phrase one"),),
    )
    assert row


# ---------------------------------------------------------------------------
# 4.2 / 4.3 UI wiring (static assertions: no browser in CI)
# ---------------------------------------------------------------------------


def test_menus_and_google_search_labels() -> None:
    script = (STATIC / "workspace.js").read_text(encoding="utf-8")
    for label in (
        "Показать фразы без URL-ов",
        "Редактировать F2",
        "Копировать текст Ctrl+C",
        "Вырезать Ctrl+X",
        "Вставить Ctrl+V",
        "Инвертировать отметку Ctrl+Q",
        "Снять отметку по всем фразам Ctrl+W",
        "Создать группы по каждой отмеченной фразе",
        "Сбросить кластеризацию",
        "Искать фразу в Google Alt+Click",
        "Создать группу/подкатегорию",
        "Редактировать",
        "Перенести влево",
        "Копировать текст",
        "Искать фразу в Google",
        "Сбросить целевой URL",
    ):
        assert label in script, label
    assert "https://www.google.com/search?q=" in script
    assert "encodeURIComponent" in script


def test_manual_add_phrase_dialog_has_group_select() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    assert "data-add-phrase-group" in html
    script = (STATIC / "workspace.js").read_text(encoding="utf-8")
    assert "fillAddPhraseGroups" in script
    assert "openAddPhrase(0)" in script


def test_manual_add_phrase_endpoint(client: TestClient, kap_path: Path) -> None:
    crm = _group_id(kap_path, "crm")
    response = client.post(
        "/api/workspace/phrases",
        data={"group_id": crm, "text": "crm trial"},
    )
    assert response.status_code == 200, response.text
    row = _sql(
        kap_path,
        "SELECT parentID FROM ResTable WHERE Phrase = ?",
        (crypto.encrypt("crm trial"),),
    )
    assert row and int(row[0]["parentID"]) == crm
