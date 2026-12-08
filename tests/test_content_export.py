"""Private page-pack export: allow-listed entries and durable receipts."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest

from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_export import ExportError, ExportService
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from keyassort.kap import KapProject


def _group(project: KapProject, name: str) -> int:
    for node in project.tree("results"):
        if node.name == name:
            return int(node.id)
        for child in node.children or []:
            if child.name == name:
                return int(child.id)
    raise AssertionError(f"group {name!r} not found")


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
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, Disabled, SearchSystem) "
            "VALUES (?, ?, ?, 0, 2)",
            (phrase_id, npp, url_id),
        )
        conn.commit()
    finally:
        conn.close()


def _wait(service: TaskService, task_id: str, state: str) -> dict:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = service.get_task(task_id)
        if task["state"] == state:
            return task
        time.sleep(0.03)
    raise AssertionError(f"task stayed {service.get_task(task_id)['state']}")


def _packed_page(
    project: KapProject, target: str, *, goal: str = "brief"
) -> tuple[str, dict]:
    content = ContentService(project)
    page = content.create_page(title="Export page", target_url=target, language="en")
    content.assign_group(page["pageId"], _group(project, "agency"))
    phrase_id = int(
        project.connection.execute(
            "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND PhraseID > 0 "
            "ORDER BY id LIMIT 1"
        ).fetchone()[0]
    )
    for index in range(1, 6):
        _add_hit(
            Path(project.path),
            phrase_id,
            _add_url(Path(project.path), f"https://export-{index}.example/"),
            index,
        )
    content.build_snapshot(page["pageId"], engine="google", depth=20, references=5)
    service = TaskService(project)
    commission = goal == "draft"
    prepared = service.prepare(
        page["pageId"], provider="fake", goal=goal, commission_draft=commission
    )
    plan = prepared["plan"]
    task = service.start(
        page["pageId"],
        provider="fake",
        goal=goal,
        commission_draft=commission,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.03
    )
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], "waiting_agent")
    finally:
        worker.stop()
    snapshot = content.latest_snapshot(page["pageId"])
    sources = [
        item["sourceVersionId"]
        for item in waiting["captures"]
        if item["sourceVersionId"]
    ]
    map_payload = {
        "schemaVersion": 1,
        "pageId": page["pageId"],
        "inputSnapshotId": snapshot["inputSnapshotId"],
        "reads": [
            {
                "sourceVersionId": source_id,
                "complete": True,
                "blocks": ["Fake retained body"],
            }
            for source_id in sources
        ],
        "assessments": [
            {
                "sourceVersionId": source_id,
                "language": "en",
                "comparable": True,
            }
            for source_id in sources
        ],
        "queries": [
            {"phraseId": phrase_id, "disposition": "section:one"}
            for phrase_id in snapshot["masterPhraseIds"]
        ],
        "limitations": [],
    }
    artifacts = ArtifactService(project)
    map_meta = artifacts.register(
        page["pageId"],
        "map",
        "map.json",
        json.dumps(map_payload),
        task_id=waiting["taskId"],
    )
    brief_meta = artifacts.register(
        page["pageId"],
        "brief",
        "brief.md",
        "# Export brief\n\nBody",
        task_id=waiting["taskId"],
    )
    if commission:
        draft_meta = artifacts.register(
            page["pageId"],
            "draft",
            "draft.md",
            "# Export draft\n\nBody",
            task_id=waiting["taskId"],
            commission="test ordered draft",
        )
        artifacts.register(
            page["pageId"],
            "self_check",
            "self-check.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "pageId": page["pageId"],
                    "inputSnapshotId": snapshot["inputSnapshotId"],
                    "result": "passed",
                    "artifactVersionIds": [
                        map_meta["artifact"]["artifactVersionId"],
                        brief_meta["artifact"]["artifactVersionId"],
                        draft_meta["artifact"]["artifactVersionId"],
                    ],
                    "note": "author self-check against these versions",
                }
            ),
            task_id=waiting["taskId"],
        )
    return str(page["pageId"]), waiting


def test_full_and_metadata_export_only_registered_data(
    project: KapProject, tmp_path: Path
) -> None:
    page_id, task = _packed_page(project, "https://example.com/export-full")
    service = ExportService(project)
    full_path = tmp_path / "pack-full.zip"
    receipt = service.export_page(
        page_id,
        str(full_path),
        mode="full",
        task_id=task["taskId"],
    )
    assert full_path.is_file()
    assert receipt["bytes"] == full_path.stat().st_size
    assert receipt["sha256"] == hashlib.sha256(full_path.read_bytes()).hexdigest()
    assert receipt["manifest"]["inputSnapshotId"] == task["plan"]["inputSnapshotId"]
    assert receipt["manifest"]["pageId"] == page_id
    assert receipt["manifest"]["mode"] == "full"
    assert len(receipt["manifest"]["sources"]) == 5
    assert {item["kind"] for item in receipt["manifest"]["artifacts"]} == {
        "brief",
        "map",
    }
    with zipfile.ZipFile(full_path) as archive:
        names = archive.namelist()
        assert "manifest.json" in names
        assert "snapshot.json" in names
        assert len([name for name in names if name.endswith("/raw.txt")]) == 5
        assert len([name for name in names if name.endswith("/clean.md")]) == 5
        assert any(name.startswith("artifacts/brief/") for name in names)
        assert any(name.startswith("artifacts/map/") for name in names)
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["projectId"]
        assert manifest["pack"]["sourceVersionIds"]

    metadata_path = tmp_path / "pack-meta.zip"
    metadata = service.export_page(
        page_id,
        str(metadata_path),
        mode="metadata",
        task_id=task["taskId"],
    )
    assert metadata["manifest"]["mode"] == "metadata"
    with zipfile.ZipFile(metadata_path) as archive:
        names = archive.namelist()
    assert names == ["manifest.json", "snapshot.json"]
    assert not any(name.startswith("sources/") for name in names)
    assert not any(name.startswith("artifacts/") for name in names)

    listed = service.list_exports(page_id)
    assert listed["total"] == 2
    assert {item["mode"] for item in listed["exports"]} == {"full", "metadata"}
    receipts = list((Path(str(project.path) + ".content") / "exports").glob("*.json"))
    assert len(receipts) == 2


def test_export_http_boundary(project: KapProject, tmp_path: Path) -> None:
    from _web_client import WriteClient as TestClient

    from keyassort.web.app import create_app

    page_id, task = _packed_page(project, "https://example.com/export-http")
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(project.path, settings_db=settings)
    destination = tmp_path / "http-pack.zip"
    with TestClient(app) as client:
        exported = client.post(
            f"/api/content/pages/{page_id}/export",
            data={
                "destination": str(destination),
                "mode": "full",
                "task_id": task["taskId"],
            },
        )
        assert exported.status_code == 200, exported.text
        payload = exported.json()
        assert payload["sha256"]
        assert destination.is_file()
        listed = client.get("/api/content/exports", params={"page_id": page_id}).json()
        assert listed["total"] == 1
        assert listed["exports"][0]["exportId"] == payload["exportId"]
        blocked = client.post(
            f"/api/content/pages/{page_id}/export",
            data={
                "destination": str(
                    Path(str(project.path) + ".content") / "blocked.zip"
                ),
                "mode": "metadata",
                "task_id": task["taskId"],
            },
        )
        assert blocked.status_code == 400
        assert "sidecar" in blocked.json()["error"]


def test_cli_content_commands_use_the_same_service(
    project: KapProject, tmp_path: Path, capsys
) -> None:
    from keyassort.cli import main

    page_id, task = _packed_page(project, "https://example.com/export-cli")
    destination = tmp_path / "cli-pack.zip"
    code = main(
        [
            "content",
            "export",
            str(project.path),
            "--page",
            page_id,
            "-o",
            str(destination),
            "--mode",
            "metadata",
            "--task",
            task["taskId"],
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["manifest"]["pageId"] == page_id
    assert payload["mode"] == "metadata"
    assert destination.is_file()

    code = main(["content", "pages", str(project.path), "--json"])
    assert code == 0
    pages = json.loads(capsys.readouterr().out)
    assert [item["pageId"] for item in pages["pages"]] == [page_id]

    code = main(
        [
            "content",
            "artifacts",
            str(project.path),
            "--page",
            page_id,
            "--task",
            task["taskId"],
        ]
    )
    assert code == 0
    state = json.loads(capsys.readouterr().out)
    assert state["readiness"]["brief"] is True

    source_id = task["captures"][0]["sourceVersionId"]
    code = main(
        [
            "content",
            "source",
            str(project.path),
            source_id,
            "--limit",
            "100",
        ]
    )
    assert code == 0
    chunk = json.loads(capsys.readouterr().out)
    assert "Fake retained body" in chunk["content"]

    code = main(["content", "sources", str(project.path), "--task", task["taskId"]])
    assert code == 0
    sources = json.loads(capsys.readouterr().out)
    assert sources["total"] == 5

    code = main(["content", "tasks", str(project.path), "--page", page_id])
    assert code == 0
    tasks = json.loads(capsys.readouterr().out)
    assert [item["taskId"] for item in tasks["tasks"]] == [task["taskId"]]

    code = main(["content", "task", str(project.path), task["taskId"]])
    assert code == 0
    single = json.loads(capsys.readouterr().out)
    assert single["taskId"] == task["taskId"]

    code = main(["content", "events", str(project.path), task["taskId"]])
    assert code == 0
    events = json.loads(capsys.readouterr().out)
    assert events["events"][0]["type"] == "task_queued"

    code = main(["content", "exports", str(project.path), "--page", page_id])
    assert code == 0
    exports = json.loads(capsys.readouterr().out)
    assert exports["total"] == 1
    assert exports["exports"][0]["sha256"] == payload["sha256"]


def test_export_receipt_survives_a_restart(
    project: KapProject, tmp_path: Path
) -> None:
    """QA28: после рестарта рецепт и архив остаются и воспроизводятся бит-в-бит."""
    page_id, task = _packed_page(project, "https://example.com/export-restart")
    destination = tmp_path / "restart-pack.zip"
    first = ExportService(project).export_page(
        page_id, str(destination), mode="full", task_id=task["taskId"]
    )
    assert destination.is_file()
    # Рестарт сервера: свежий процесс открывает тот же сайдкар с диска.
    with KapProject(project.path, readonly=True) as reopened:
        service = ExportService(reopened)
        listed = service.list_exports(page_id)
        assert listed["total"] == 1
        assert listed["exports"][0]["exportId"] == first["exportId"]
        again = service.export_page(
            page_id, str(destination), mode="full", task_id=task["taskId"]
        )
        # Архив детерминирован, поэтому повторный экспорт совпадает по sha256.
        assert again["sha256"] == first["sha256"]
    assert hashlib.sha256(destination.read_bytes()).hexdigest() == first["sha256"]
    with zipfile.ZipFile(destination) as archive:
        assert "manifest.json" in archive.namelist()


def test_export_of_ordered_draft_keeps_current_self_check_after_restart(
    project: KapProject, tmp_path: Path
) -> None:
    """QA28: заказанный draft и его актуальный self-check экспортируются после рестарта."""
    page_id, task = _packed_page(
        project, "https://example.com/export-draft", goal="draft"
    )
    destination = tmp_path / "draft-pack.zip"
    first = ExportService(project).export_page(
        page_id, str(destination), mode="full", task_id=task["taskId"]
    )
    with zipfile.ZipFile(destination) as archive:
        names = archive.namelist()
    assert any(name.startswith("artifacts/draft/") for name in names)
    assert any(name.startswith("artifacts/self_check/") for name in names)
    with KapProject(project.path, readonly=True) as reopened:
        state = ArtifactService(reopened).read_page(page_id, task_id=task["taskId"])
        assert state["latest"]["draft"] is not None
        assert state["selfCheck"]["current"] is not None
        again = ExportService(reopened).export_page(
            page_id, str(destination), mode="full", task_id=task["taskId"]
        )
        assert again["sha256"] == first["sha256"]
    assert hashlib.sha256(destination.read_bytes()).hexdigest() == first["sha256"]


def test_export_rejects_sidecar_destination_and_tampered_body(
    project: KapProject, tmp_path: Path
) -> None:
    page_id, task = _packed_page(project, "https://example.com/export-safety")
    service = ExportService(project)
    sidecar_target = Path(str(project.path) + ".content") / "pack.zip"
    with pytest.raises(ExportError, match="outside the content sidecar"):
        service.export_page(page_id, str(sidecar_target), task_id=task["taskId"])
    with pytest.raises(ExportError, match="directory does not exist"):
        service.export_page(
            page_id, str(tmp_path / "no-parent" / "pack.zip"), task_id=task["taskId"]
        )

    source_id = task["captures"][0]["sourceVersionId"]
    clean = Path(str(project.path) + ".content") / "sources" / source_id / "clean.md"
    clean.write_text("tampered body", encoding="utf-8")
    with pytest.raises(ExportError, match="does not match its receipt"):
        service.export_page(page_id, str(tmp_path / "pack.zip"), task_id=task["taskId"])
    assert not (tmp_path / "pack.zip").exists()
