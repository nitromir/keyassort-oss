"""Undo/redo stack tests (P2b 4.1)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

from fastapi.testclient import TestClient

from keyassort import crypto
from keyassort.kap import KapProject
from keyassort.web.app import create_app


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings_db = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings_db).close()
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    return connection


def _phrase_id(path: Path, text: str) -> int:
    with _connect(path) as conn:
        row = conn.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt(text),)
        ).fetchone()
    assert row is not None
    return int(row["Id"])


def _phrase_text(path: Path, phrase_id: int) -> str:
    with _connect(path) as conn:
        row = conn.execute("SELECT Phrase FROM Phrases WHERE Id = ?", (phrase_id,)).fetchone()
    assert row is not None
    return crypto.decrypt_text(str(row[0]))


def _cluster(path: Path, phrase_id: int) -> int:
    with _connect(path) as conn:
        row = conn.execute("SELECT Cluster FROM Phrases WHERE Id = ?", (phrase_id,)).fetchone()
    return int(row[0])


def _leaf(path: Path, text: str) -> sqlite3.Row:
    with _connect(path) as conn:
        row = conn.execute(
            "SELECT id, parentID, PhraseID FROM ResTable WHERE isGroup = 0 AND Phrase = ?",
            (crypto.encrypt(text),),
        ).fetchone()
    assert row is not None
    return row


def _group_id(path: Path, name: str) -> int:
    with _connect(path) as conn:
        row = conn.execute(
            "SELECT id FROM ResTable WHERE isGroup = 1 AND NameGroup = ?",
            (crypto.encrypt(name),),
        ).fetchone()
    assert row is not None
    return int(row["id"])


def test_undo_move_phrase_in_clusters(client: TestClient, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "cluster phrase one")
    assert _cluster(kap_path, phrase_id) == 1

    response = client.post(
        f"/api/workspace/phrases/{phrase_id}/move",
        data={"group_id": "2", "tab": "clusters"},
    )
    assert response.status_code == 200, response.text
    assert _cluster(kap_path, phrase_id) == 2

    undone = client.post("/api/workspace/undo").json()
    assert undone["ok"] is True
    assert undone["kind"] == "move"
    assert _cluster(kap_path, phrase_id) == 1

    redone = client.post("/api/workspace/redo").json()
    assert redone["ok"] is True
    assert _cluster(kap_path, phrase_id) == 2


def test_undo_move_phrase_in_results(client: TestClient, kap_path: Path) -> None:
    leaf = _leaf(kap_path, "crm pricing")
    target = _group_id(kap_path, "услуги")

    response = client.post(
        f"/api/workspace/phrases/{leaf['id']}/move",
        data={"group_id": str(target), "tab": "results"},
    )
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        moved = conn.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (leaf["id"],)
        ).fetchone()[0]
    assert int(moved) == target

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        restored = conn.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (leaf["id"],)
        ).fetchone()[0]
    assert int(restored) == int(leaf["parentID"])

    assert client.post("/api/workspace/redo").json()["ok"] is True
    with _connect(kap_path) as conn:
        again = conn.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (leaf["id"],)
        ).fetchone()[0]
    assert int(again) == target


def test_undo_delete_phrases(client: TestClient, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "услуги для бизнеса")
    text = _phrase_text(kap_path, phrase_id)

    response = client.post("/api/workspace/find/delete", data={"ids": str(phrase_id)})
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        assert conn.execute("SELECT 1 FROM Phrases WHERE Id = ?", (phrase_id,)).fetchone() is None
        assert (
            conn.execute(
                "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
                (phrase_id,),
            ).fetchone()[0]
            == 0
        )

    undone = client.post("/api/workspace/undo").json()
    assert undone["ok"] is True
    assert undone["kind"] == "delete"
    assert _phrase_text(kap_path, phrase_id) == text
    with _connect(kap_path) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
                (phrase_id,),
            ).fetchone()[0]
            == 1
        )

    assert client.post("/api/workspace/redo").json()["ok"] is True
    with _connect(kap_path) as conn:
        assert conn.execute("SELECT 1 FROM Phrases WHERE Id = ?", (phrase_id,)).fetchone() is None


def test_undo_delete_group_restores_subtree(client: TestClient, kap_path: Path) -> None:
    group_id = _group_id(kap_path, "crm")
    with _connect(kap_path) as conn:
        before = conn.execute(
            "SELECT count(*) FROM ResTable WHERE parentID = ?", (group_id,)
        ).fetchone()[0]
        texts = [
            crypto.decrypt_text(str(row[0]))
            for row in conn.execute(
                "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND parentID = ?",
                (group_id,),
            )
        ]

    response = client.post(
        f"/api/workspace/groups/{group_id}/delete",
        data={"recursive": "1", "tab": "results"},
    )
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        assert conn.execute("SELECT 1 FROM ResTable WHERE id = ?", (group_id,)).fetchone() is None
        assert (
            conn.execute(
                "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND parentID = ?", (group_id,)
            ).fetchone()[0]
            == 0
        )

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM ResTable WHERE isGroup = 1 AND id = ?", (group_id,)
            ).fetchone()[0]
            == 1
        )
        restored = [
            crypto.decrypt_text(str(row[0]))
            for row in conn.execute(
                "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND parentID = ?",
                (group_id,),
            )
        ]
    assert restored == texts
    assert before == len(texts)

    assert client.post("/api/workspace/redo").json()["ok"] is True
    with _connect(kap_path) as conn:
        assert conn.execute("SELECT 1 FROM ResTable WHERE id = ?", (group_id,)).fetchone() is None


def test_undo_replace_restores_texts(client: TestClient, kap_path: Path) -> None:
    with _connect(kap_path) as conn:
        before = {
            int(row["Id"]): crypto.decrypt_text(str(row["Phrase"]))
            for row in conn.execute("SELECT Id, Phrase FROM Phrases")
        }

    response = client.post(
        "/api/workspace/replace",
        data={"query": "crm", "replacement": "CRM", "scope": "all"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["replaced"] > 0
    with _connect(kap_path) as conn:
        changed = {
            int(row["Id"]): crypto.decrypt_text(str(row["Phrase"]))
            for row in conn.execute("SELECT Id, Phrase FROM Phrases")
        }
    assert changed != before

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        restored = {
            int(row["Id"]): crypto.decrypt_text(str(row["Phrase"]))
            for row in conn.execute("SELECT Id, Phrase FROM Phrases")
        }
    assert restored == before

    assert client.post("/api/workspace/redo").json()["ok"] is True
    with _connect(kap_path) as conn:
        again = {
            int(row["Id"]): crypto.decrypt_text(str(row["Phrase"]))
            for row in conn.execute("SELECT Id, Phrase FROM Phrases")
        }
    assert again == changed


def test_undo_cluster_restores_assignments(client: TestClient, kap_path: Path) -> None:
    with _connect(kap_path) as conn:
        before = {
            int(row[0]): int(row[1])
            for row in conn.execute("SELECT Id, Cluster FROM Phrases")
        }

    response = client.post(
        "/api/workspace/cluster",
        data={"mode": "middle", "strength": "3", "top_n": "10", "engine": "google"},
    )
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        after = {
            int(row[0]): int(row[1])
            for row in conn.execute("SELECT Id, Cluster FROM Phrases")
        }
    assert after != before

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        restored = {
            int(row[0]): int(row[1])
            for row in conn.execute("SELECT Id, Cluster FROM Phrases")
        }
    assert restored == before

    assert client.post("/api/workspace/redo").json()["ok"] is True
    with _connect(kap_path) as conn:
        again = {
            int(row[0]): int(row[1])
            for row in conn.execute("SELECT Id, Cluster FROM Phrases")
        }
    assert again == after


def test_undo_empty_and_depth(client: TestClient, kap_path: Path) -> None:
    empty = client.post("/api/workspace/undo").json()
    assert empty["ok"] is False
    assert empty["message"] == "Нечего отменять"

    phrase_id = _phrase_id(kap_path, "cluster phrase one")
    for step in range(22):
        target = 1 if step % 2 else 2
        response = client.post(
            f"/api/workspace/phrases/{phrase_id}/move",
            data={"group_id": str(target), "tab": "clusters"},
        )
        assert response.status_code == 200, response.text

    for _ in range(20):
        assert client.post("/api/workspace/undo").json()["ok"] is True
    overflow = client.post("/api/workspace/undo").json()
    assert overflow["ok"] is False
    assert overflow["message"] == "Нечего отменять"
    assert overflow["redo"] == 20


def test_undo_skips_other_operations(client: TestClient, kap_path: Path) -> None:
    """Создание группы не входит в стек: отменять нечего."""
    response = client.post(
        "/api/workspace/groups",
        data={"name": "temp", "parent_id": "0", "tab": "results"},
    )
    assert response.status_code == 200, response.text
    result = client.post("/api/workspace/undo").json()
    assert result["ok"] is False
    assert result["message"] == "Нечего отменять"
    with KapProject(str(kap_path), readonly=True) as project:
        assert project.connection.execute(
            "SELECT 1 FROM ResTable WHERE isGroup = 1 AND NameGroup = ?",
            (crypto.encrypt("temp"),),
        ).fetchone() is not None


def test_undo_move_group(client: TestClient, kap_path: Path) -> None:
    group_id = _group_id(kap_path, "crm")
    agency = _group_id(kap_path, "agency")

    response = client.post(
        f"/api/workspace/groups/{group_id}/move",
        data={"parent_id": "0", "tab": "results"},
    )
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        assert conn.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (group_id,)
        ).fetchone()[0] == 0

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        assert conn.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (group_id,)
        ).fetchone()[0] == agency


def test_undo_delete_cluster_group(client: TestClient, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "cluster phrase one")
    assert _cluster(kap_path, phrase_id) == 1

    response = client.post(
        "/api/workspace/groups/1/delete",
        data={"recursive": "1", "tab": "clusters"},
    )
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        assert conn.execute("SELECT 1 FROM Clusters WHERE Id = 1").fetchone() is None
    assert _cluster(kap_path, phrase_id) == -1

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        assert conn.execute("SELECT 1 FROM Clusters WHERE Id = 1").fetchone() is not None
    assert _cluster(kap_path, phrase_id) == 1


def test_undo_transfer_phrase_to_left(client: TestClient, kap_path: Path) -> None:
    leaf = _leaf(kap_path, "crm pricing")
    with _connect(kap_path) as conn:
        old_cluster = conn.execute(
            "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (leaf["PhraseID"],)
        ).fetchone()

    response = client.post(
        "/api/workspace/group-ops",
        data={
            "action": "move-left",
            "entries": json.dumps(
                [
                    {
                        "kind": "phrase",
                        "tab": "results",
                        "id": int(leaf["id"]),
                        "phrase_id": int(leaf["PhraseID"]),
                    }
                ]
            ),
            "target": "clusters",
        },
    )
    assert response.status_code == 200, response.text
    with _connect(kap_path) as conn:
        assert conn.execute(
            "SELECT 1 FROM ResTable WHERE id = ?", (leaf["id"],)
        ).fetchone() is None

    assert client.post("/api/workspace/undo").json()["ok"] is True
    with _connect(kap_path) as conn:
        row = conn.execute(
            "SELECT parentID FROM ResTable WHERE id = ?", (leaf["id"],)
        ).fetchone()
        phrase = conn.execute(
            "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (leaf["PhraseID"],)
        ).fetchone()
    assert row is not None and int(row[0]) == int(leaf["parentID"])
    assert (int(phrase[0]), int(phrase[1])) == (int(old_cluster[0]), int(old_cluster[1]))

