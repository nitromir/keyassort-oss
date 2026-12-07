"""Content sidecar: planned pages, native assignments and frozen snapshots."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from _web_client import WriteClient as TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as test_client:
        yield test_client


def _walk(nodes):
    for node in nodes or []:
        yield node
        yield from _walk(getattr(node, "children", None))


def _group_id(path: Path, name: str) -> int:
    with KapProject(str(path), readonly=True) as project:
        for node in _walk(project.tree("results")):
            if node.name == name:
                return int(node.id)
    raise AssertionError(f"group {name!r} not found")


def _execute(path: Path, query: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(query, params)
        conn.commit()
    finally:
        conn.close()


def _add_url(path: Path, url: str) -> int:
    conn = sqlite3.connect(path)
    try:
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
            "VALUES (?, ?, '', 'https')",
            (url, url.split("/")[2]),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def _add_hit(path: Path, phrase_id: int, url_id: int, npp: int) -> None:
    _execute(
        path,
        "INSERT INTO SprUrls (id_phrase, npp, id_url, Disabled, SearchSystem) "
        "VALUES (?, ?, ?, 0, 2)",
        (phrase_id, npp, url_id),
    )


def _phrase(path: Path, text: str) -> tuple[int, int]:
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT id, PhraseID FROM ResTable WHERE isGroup = 0 AND Phrase = ?",
            (crypto.encrypt(text),),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, text
    return int(row[0]), int(row[1])


def _create_page(client: TestClient, target: str, title: str = "Page") -> dict:
    response = client.post(
        "/api/content/pages",
        data={
            "title": title,
            "target_url": target,
            "language": "en",
            "page_type": "editorial-article",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["page"]


def _snapshot(client: TestClient, page_id: str) -> dict:
    response = client.post(
        f"/api/content/pages/{page_id}/snapshot",
        data={"engine": "google", "depth": 20},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_registry_starts_empty_and_has_explicit_project_binding(
    client: TestClient, kap_path: Path
) -> None:
    sidecar = Path(str(kap_path) + ".content")
    payload = client.get("/api/content/pages").json()
    assert payload["pages"] == []
    assert payload["projectId"] is None
    assert not (sidecar / "registry.json").exists()

    page = _create_page(client, "https://example.com/blog/crm", "CRM guide")
    assert page["pageId"]
    assert page["siteId"]
    assert page["planningState"] == "planned"
    assert page["targetUrl"] == "https://example.com/blog/crm"
    assert page["normalizedTargetKey"] == "https://example.com/blog/crm"

    registry = client.get("/api/content/pages").json()
    assert registry["projectId"]
    assert registry["registryRevision"] == 1
    assert [item["pageId"] for item in registry["pages"]] == [page["pageId"]]

    duplicate = client.post(
        "/api/content/pages",
        data={
            "title": "Same page",
            "target_url": "https://example.com/blog/crm",
            "language": "en",
        },
    )
    assert duplicate.status_code == 400
    assert "exists" in duplicate.json()["error"]


def test_page_target_rejects_non_http_and_fragments(client: TestClient) -> None:
    for target in ("ftp://example.com/a", "https://example.com/a#frag", ""):
        response = client.post(
            "/api/content/pages",
            data={"title": "Bad", "target_url": target, "language": "en"},
        )
        assert response.status_code == 400, target


def test_results_group_assignment_rejects_cluster_tab(
    client: TestClient, kap_path: Path
) -> None:
    page = _create_page(client, "https://example.com/landing", "Landing")
    response = client.post(
        f"/api/content/pages/{page['pageId']}/assignments",
        data={"group_id": 1, "tab_id": 1},
    )
    assert response.status_code == 400
    assert "results group" in response.json()["error"]


def test_native_membership_fills_snapshot_without_fixtures(
    client: TestClient, kap_path: Path
) -> None:
    agency = _group_id(kap_path, "agency")
    page = _create_page(client, "https://example.com/blog/crm", "CRM guide")
    assigned = client.post(
        f"/api/content/pages/{page['pageId']}/assignments",
        data={"group_id": agency},
    )
    assert assigned.status_code == 200, assigned.text
    assignment = assigned.json()["page"]["assignments"][0]
    assert assignment["membershipMode"] == "result-group-subtree"
    assert assignment["tab"] == "results"
    assert assignment["tabId"] == 2
    page_revision = assigned.json()["page"]["recordRevision"]

    row_id, phrase_id = _phrase(kap_path, "crm for agency")
    _execute(
        kap_path,
        "UPDATE ResTable SET Phrase = ? WHERE id = ?",
        (crypto.encrypt("row display override"), row_id),
    )
    _add_hit(kap_path, phrase_id, _add_url(kap_path, "https://ref.example/a"), 2)
    _add_hit(kap_path, phrase_id, _add_url(kap_path, "https://ref.example/b"), 5)

    snapshot = _snapshot(client, page["pageId"])
    assert snapshot["status"] == "ready"
    assert snapshot["nativeRevision"] is None
    assert snapshot["pageRecordRevision"] == page_revision
    assert snapshot["referencesRequested"] == 10
    assert snapshot["scope"] == {"kind": "planned-page", "tab": "results"}
    assert snapshot["inputSnapshotId"]
    assert snapshot["groups"] == [
        {
            "groupId": agency,
            "tabId": assignment["tabId"],
            "assignmentId": assignment["assignmentId"],
        }
    ]

    # agency subtree: six EN + six DE + two nested crm phrases.
    assert len(snapshot["rows"]) == 14
    by_row = {item["rowId"]: item for item in snapshot["rows"]}
    row = by_row[row_id]
    assert row["phraseId"] == phrase_id
    assert row["text"] == "row display override"
    assert row["masterText"] == "crm for agency"
    assert row["tab"] == "results"
    assert row["tabId"] == 2
    assert row["groupId"] == agency
    assert phrase_id in snapshot["masterPhraseIds"]
    assert len(snapshot["masterPhraseIds"]) == len(set(snapshot["masterPhraseIds"]))
    assert [item["url"] for item in snapshot["candidates"]] == [
        "https://ref.example/a",
        "https://ref.example/b",
    ]

    latest = client.get(f"/api/content/pages/{page['pageId']}/snapshot").json()
    assert latest["inputSnapshotId"] == snapshot["inputSnapshotId"]
    assert latest["rows"] == snapshot["rows"]


def test_snapshot_id_is_content_digest_not_kap_mtime(
    client: TestClient, kap_path: Path
) -> None:
    agency = _group_id(kap_path, "agency")
    page = _create_page(client, "https://example.com/blog/digest", "Digest")
    client.post(
        f"/api/content/pages/{page['pageId']}/assignments",
        data={"group_id": agency},
    )
    first = _snapshot(client, page["pageId"])
    os.utime(kap_path, (1, 1))
    second = _snapshot(client, page["pageId"])
    assert second["inputSnapshotId"] == first["inputSnapshotId"]
    assert second["createdAt"] == first["createdAt"]

    registry = client.get("/api/content/pages").json()
    matches = [
        item
        for item in registry["pages"][0]["latestSnapshot"].values()
        if item == first["inputSnapshotId"]
    ]
    assert matches
    snapshot_meta = registry["pages"][0]["latestSnapshot"]
    assert snapshot_meta["rowCount"] == 14
    assert snapshot_meta["candidateCount"] == 0
    raw = json.loads(
        (Path(str(kap_path) + ".content") / "registry.json").read_text(encoding="utf-8")
    )
    assert (
        len([item for item in raw["snapshots"] if item["pageId"] == page["pageId"]])
        == 1
    )


def test_switching_target_does_not_mix_rows_or_urls(
    client: TestClient, kap_path: Path
) -> None:
    agency = _group_id(kap_path, "agency")
    services = _group_id(kap_path, "услуги")
    first = _create_page(client, "https://example.com/a", "A")
    second = _create_page(client, "https://example.com/b", "B")
    client.post(
        f"/api/content/pages/{first['pageId']}/assignments",
        data={"group_id": agency},
    )
    client.post(
        f"/api/content/pages/{second['pageId']}/assignments",
        data={"group_id": services},
    )
    _, agency_phrase = _phrase(kap_path, "crm for agency")
    _, russian_phrase = _phrase(kap_path, "услуги для бизнеса")
    _add_hit(kap_path, agency_phrase, _add_url(kap_path, "https://agency.example/"), 1)
    _add_hit(kap_path, russian_phrase, _add_url(kap_path, "https://ru.example/"), 1)

    first_snapshot = _snapshot(client, first["pageId"])
    second_snapshot = _snapshot(client, second["pageId"])
    assert services not in {item["groupId"] for item in first_snapshot["rows"]}
    assert all(item["groupId"] == services for item in second_snapshot["rows"])
    assert [item["url"] for item in first_snapshot["candidates"]] == [
        "https://agency.example/"
    ]
    assert [item["url"] for item in second_snapshot["candidates"]] == [
        "https://ru.example/"
    ]
    assert not {item["rowId"] for item in first_snapshot["rows"]} & {
        item["rowId"] for item in second_snapshot["rows"]
    }


def test_empty_assignment_snapshot_is_blocked_not_ready(
    client: TestClient,
) -> None:
    page = _create_page(client, "https://example.com/empty", "Empty")
    snapshot = _snapshot(client, page["pageId"])
    assert snapshot["status"] == "BLOCKED_NO_SEMANTICS"
    assert snapshot["rows"] == []
    assert snapshot["candidates"] == []
    assert "inputSnapshotId" not in snapshot


def test_native_target_preview_is_read_only(client: TestClient, kap_path: Path) -> None:
    page = _create_page(client, "https://example.com/native-target", "Native")
    group_id = _group_id(kap_path, "agency")
    row_id, _ = _phrase(kap_path, "crm for agency")
    url_id = _add_url(kap_path, "https://example.com/native-target")
    _execute(
        kap_path, "UPDATE ResTable SET idUrlSite = ? WHERE id = ?", (url_id, group_id)
    )
    _execute(
        kap_path, "UPDATE ResTable SET idUrlSite = ? WHERE id = ?", (url_id, row_id)
    )
    before = client.get("/api/content/pages").json()

    response = client.get("/api/content/migration/preview")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["readonly"] is True
    assert payload["nativeRevision"] is None
    assert payload["associationCount"] == 2
    assert {item["scope"] for item in payload["associations"]} == {"group", "leaf"}
    leaf = next(item for item in payload["associations"] if item["scope"] == "leaf")
    assert leaf["rowId"] == row_id
    assert leaf["url"] == "https://example.com/native-target"
    assert leaf["pane"] == "results"
    assert leaf["tabId"] == 2
    assert leaf["matchingPageIds"] == [page["pageId"]]
    assert all(item["issue"] is None for item in payload["associations"])

    after = client.get("/api/content/pages").json()
    assert after["registryRevision"] == before["registryRevision"]
    assert after["pages"][0]["assignments"] == []


def test_save_as_stays_kap_only(client: TestClient, kap_path: Path) -> None:
    page = _create_page(client, "https://example.com/save", "Save")
    assert Path(str(kap_path) + ".content").is_dir()
    response = client.get("/api/workspace/save-as", params={"name": "copy"})
    assert response.status_code == 200
    assert response.content.startswith(b"SQLite format 3")
    assert page["pageId"]


def test_content_screen_markup_uses_real_sidecar_api() -> None:
    root = Path(__file__).resolve().parents[1]
    html = (
        root / "src" / "keyassort" / "web" / "templates" / "workspace.html"
    ).read_text(encoding="utf-8")
    script = (root / "src" / "keyassort" / "web" / "static" / "content.js").read_text(
        encoding="utf-8"
    )
    task_script = (
        root / "src" / "keyassort" / "web" / "static" / "content-tasks.js"
    ).read_text(encoding="utf-8")
    for marker in (
        'data-action="content-pages"',
        'data-modal="content-pages"',
        "data-content-page-select",
        'data-content-tab="semantics"',
        'data-content-tab="references"',
        'data-content-tab="brief"',
        'data-content-tab="history"',
        "data-content-group-select",
        "data-content-snapshot",
        "data-content-n",
        "data-content-migration",
        "data-content-migration-panel",
        "data-content-task-prepare",
        "data-content-provider",
        "data-content-goal",
        "data-content-commission",
        'data-modal="content-source"',
        "data-source-body",
        "data-source-more",
        "data-task-strip",
        'data-modal="content-tasks"',
        "/static/content-tasks.js",
        "/static/content.js",
    ):
        assert marker in html, marker
    for marker in (
        "/api/content/pages",
        "/assignments",
        "/snapshot",
        'state.snapshot.status === "BLOCKED_NO_SEMANTICS"',
        "Снимок входа не создан",
        "snapshot.pageRecordRevision",
        "referencesRequested",
        "Назначения изменены после снимка",
        "[data-content-n]",
        "/api/content/migration/preview",
        "только просмотр",
        "/api/content/tasks/prepare",
        "/api/content/tasks",
        "/api/content/reader/capabilities",
        "/artifacts",
        "/export",
        "manual-registration",
        "self-check",
        "Регистрация отклонена",
        "Приватный экспорт",
        "ka-content-mcp",
        "ka content export",
    ):
        assert marker in script, marker
    for marker in (
        "/api/content/tasks",
        "/api/content/sources",
        "request_reserved",
        "capture_partial",
        "capture_recovered",
        "worker unknown",
        "ожидает подтверждения worker",
        "content-tasks",
    ):
        assert marker in task_script, marker
