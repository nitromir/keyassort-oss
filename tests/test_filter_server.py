"""Server-side pane filtering tests (P2b 4.2)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

from fastapi.testclient import TestClient

from keyassort import crypto
from keyassort.web.app import create_app


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    _ensure_serp_tables(kap_path)
    settings_db = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings_db).close()
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


def _ensure_serp_tables(path: Path) -> None:
    """Синтетический проект без SERP-таблиц; запросу фраз они нужны."""
    connection = sqlite3.connect(str(path))
    try:
        connection.executescript(
            "CREATE TABLE IF NOT EXISTS UrlsAll ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT DEFAULT '', "
            "host TEXT DEFAULT '');"
            "CREATE TABLE IF NOT EXISTS RelevantURL ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, URLID INTEGER DEFAULT 0, "
            "PhraseId INTEGER DEFAULT 0);"
        )
        connection.commit()
    finally:
        connection.close()


def _walk(nodes):
    for node in nodes or []:
        yield node
        yield from _walk(node.get("children") or [])


def _tree(client: TestClient, tab: str, **params) -> dict:
    query = {"tab": tab, **params}
    response = client.get("/api/workspace/tree", params=query)
    assert response.status_code == 200, response.text
    return response.json()


def _group_id(path: Path, name: str) -> int:
    connection = sqlite3.connect(str(path))
    try:
        row = connection.execute(
            "SELECT id FROM ResTable WHERE isGroup = 1 AND NameGroup = ?",
            (crypto.encrypt(name),),
        ).fetchone()
    finally:
        connection.close()
    assert row is not None
    return int(row[0])


def test_filter_tree_matches_phrase_in_unloaded_group(
    client: TestClient, kap_path: Path
) -> None:
    payload = _tree(client, "results", filter="crm pricing")
    assert payload["filtered"] is True
    nodes = list(_walk(payload["nodes"]))
    ids = {int(node["id"]) for node in nodes}
    crm = _group_id(kap_path, "crm")
    assert crm in ids
    assert [node for node in nodes if int(node["id"]) == crm][0]["count"] == 1
    # Ни одна другая группа не попала в результат.
    names = {node["name"] for node in nodes}
    assert "услуги" not in names
    assert "АНГЛИЙСКИЙ" in names


def test_filter_tree_words_threshold(client: TestClient, kap_path: Path) -> None:
    payload = _tree(client, "results", filter="", words=4)
    nodes = list(_walk(payload["nodes"]))
    agency = _group_id(kap_path, "agency")
    match = [node for node in nodes if int(node["id"]) == agency]
    assert match and match[0]["count"] == 1
    assert [node for node in nodes if node["name"] == "услуги"] == []


def test_filter_tree_not_contains(client: TestClient, kap_path: Path) -> None:
    payload = _tree(client, "results", filter="crm", op="not-contains")
    nodes = list(_walk(payload["nodes"]))
    services = [node for node in nodes if node["name"] == "услуги"]
    assert services and services[0]["count"] == 3
    assert [node for node in nodes if node["name"] == "agency"] == []


def test_filter_tree_group_name_only(client: TestClient, kap_path: Path) -> None:
    payload = _tree(client, "results", filter="logistics", groups=1)
    nodes = list(_walk(payload["nodes"]))
    logistics = [node for node in nodes if node["name"] == "logistics"]
    assert logistics and logistics[0]["count"] == 0

    without = _tree(client, "results", filter="logistics", groups=0)
    assert list(_walk(without["nodes"])) == []


def test_filter_clusters_tree(client: TestClient) -> None:
    payload = _tree(client, "clusters", filter="cluster phrase one")
    nodes = list(_walk(payload["nodes"]))
    assert [int(node["id"]) for node in nodes] == [1]
    assert nodes[0]["count"] == 1


def test_filter_phrases_endpoint(client: TestClient, kap_path: Path) -> None:
    agency = _group_id(kap_path, "agency")
    response = client.get(
        "/api/workspace/phrases",
        params={
            "tab": "results",
            "group_id": agency,
            "filter": "best crm",
            "op": "contains",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [row["text"] for row in payload["phrases"]] == ["best crm for agencies"]
    assert payload["filtered"] is True
    assert payload["total"] is None


def test_filter_phrases_words(client: TestClient, kap_path: Path) -> None:
    crm = _group_id(kap_path, "crm")
    payload = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": crm, "filter": "", "words": 2},
    ).json()
    assert sorted(row["text"] for row in payload["phrases"]) == ["crm demo", "crm pricing"]
