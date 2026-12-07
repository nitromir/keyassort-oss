"""Durable content tasks: fake reader lifecycle, controls and crash recovery."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.content import ContentService  # noqa: E402
from keyassort.content_sources import SourceStore  # noqa: E402
from keyassort.content_tasks import (  # noqa: E402
    FakeReaderProvider,
    ReaderConfigError,
    TaskError,
    TaskService,
    TaskWorker,
)
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402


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


def _page_with_candidates(project: KapProject, target: str) -> str:
    service = ContentService(project)
    page = service.create_page(
        title="Task page",
        target_url=target,
        language="en",
    )
    service.assign_group(page["pageId"], _group(project, "agency"))
    phrase_id, _ = project.connection.execute(
        "SELECT PhraseID, id FROM ResTable WHERE isGroup = 0 AND PhraseID > 0 "
        "ORDER BY id LIMIT 1"
    ).fetchone()
    for index in range(1, 7):
        _add_hit(
            Path(project.path),
            int(phrase_id),
            _add_url(Path(project.path), f"https://task-{index}.example/"),
            index,
        )
    service.build_snapshot(page["pageId"], engine="google", depth=20, references=5)
    return str(page["pageId"])


def _wait(
    service: TaskService, task_id: str, states: tuple[str, ...], timeout: float = 8.0
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = service.get_task(task_id)
        if task["state"] in states:
            return task
        time.sleep(0.05)
    task = service.get_task(task_id)
    raise AssertionError(f"task stayed {task['state']}, expected {states}")


def _stop(worker: TaskWorker) -> None:
    worker.stop()


def test_fake_reader_is_test_only(project: KapProject, monkeypatch) -> None:
    monkeypatch.delenv("KEYASSORT_CONTENT_FAKE", raising=False)
    service = TaskService(project)
    capabilities = service.reader_capabilities()
    assert capabilities["default"] == "jina"
    assert [item["name"] for item in capabilities["providers"]] == ["jina"]
    with pytest.raises(TaskError, match="test-only"):
        service.prepare("0" * 32, provider="fake")


def test_worker_without_fake_provider_fails_closed(
    project: KapProject, monkeypatch
) -> None:
    monkeypatch.delenv("KEYASSORT_CONTENT_FAKE", raising=False)
    worker = TaskWorker(project.path)
    assert worker.provider is None
    with pytest.raises(ReaderConfigError, match="test-only"):
        worker._provider_for({"provider": "fake"})
    worker.stop()


def test_list_tasks_without_registry_is_empty(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        payload = TaskService(project).list_tasks()
    assert payload["projectId"] is None
    assert payload["tasks"] == []
    assert payload["active"] == 0


def test_prepare_reports_jina_capability_without_calling(
    project: KapProject, monkeypatch
) -> None:
    monkeypatch.setenv("JINA_API_KEY", "test-key")
    page_id = _page_with_candidates(project, "https://example.com/jina-plan")
    service = TaskService(project)
    prepared = service.prepare(page_id, provider="jina")
    assert prepared["canStart"] is True
    assert prepared["capabilities"]["network"] is True
    assert prepared["capabilities"]["paidRequests"] == 5
    assert prepared["plan"]["provider"] == "jina"
    capabilities = service.reader_capabilities()
    jina = next(
        provider for provider in capabilities["providers"] if provider["name"] == "jina"
    )
    assert jina["available"] is True
    assert jina["paid"] is True


def test_fake_worker_completes_references_goal(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/task-page")
    service = TaskService(project)
    prepared = service.prepare(page_id, provider="fake")
    assert prepared["canStart"] is True, prepared
    assert prepared["capabilities"] == {
        "reader": "fake",
        "network": False,
        "executor": False,
        "paidRequests": 0,
    }
    plan = prepared["plan"]
    assert plan["requestBudget"] == 5
    assert len(plan["selectedUrls"]) == 5

    first = service.start(page_id, provider="fake")
    second = service.start(page_id, provider="fake")
    assert first["taskId"] == second["taskId"]
    assert first["state"] == "queued"

    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.03
    )
    worker.start()
    try:
        final = _wait(service, first["taskId"], ("succeeded", "failed", "cancelled"))
    finally:
        _stop(worker)
    assert final["state"] == "succeeded"
    assert final["result"]["goalCompleted"] is True
    assert final["result"]["requested"] == 5
    assert final["result"]["captured"] == 5
    assert final["progress"] == {
        "selected": 5,
        "reserved": 5,
        "captured": 5,
        "partial": 0,
        "failed": 0,
        "unknown": 0,
        "saved": 5,
        "inFlight": 0,
        "remaining": 0,
    }
    assert [item["url"] for item in final["captures"]] == plan["selectedUrls"]
    assert all(item["sourceVersionId"] for item in final["captures"])
    source = SourceStore(project.path).read_chunk(
        final["captures"][0]["sourceVersionId"]
    )
    assert "Fake retained body" in source["content"]
    assert source["meta"]["taskId"] == first["taskId"]
    assert source["meta"]["language"] is None
    assert source["meta"]["provider"] == "fake"

    events = service.read_events(first["taskId"])
    sequences = [event["sequence"] for event in events["events"]]
    assert sequences == list(range(1, len(sequences) + 1))
    assert len({event["eventId"] for event in events["events"]}) == len(sequences)
    event_types = [event["type"] for event in events["events"]]
    assert event_types[0] == "task_queued"
    assert "worker_started" in event_types
    assert event_types.count("request_reserved") == 5
    assert event_types.count("capture_saved") == 5
    assert event_types[-1] == "task_succeeded"

    replay = service.read_events(first["taskId"], after=3)
    assert all(event["sequence"] > 3 for event in replay["events"])


def test_pause_and_resume_are_acknowledged(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/pause-page")
    service = TaskService(project)
    task = service.start(page_id, provider="fake")
    requested = service.request_pause(task["taskId"])
    assert requested["state"] == "pausing"
    assert requested["requestedState"] == "pause"

    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.03
    )
    worker.start()
    try:
        paused = _wait(service, task["taskId"], ("paused",))
        assert paused["requestedState"] is None
        assert paused["progress"]["captured"] < 5
        resumed = service.resume(task["taskId"])
        assert resumed["state"] in ("collecting", "queued")
        final = _wait(service, task["taskId"], ("succeeded", "failed"))
    finally:
        _stop(worker)
    assert final["state"] == "succeeded"


def test_pause_during_capture_waits_for_ack_then_resumes(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/mid-pause")
    service = TaskService(project)
    task = service.start(page_id, provider="fake")
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0.2), interval=0.02
    )
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            current = service.get_task(task["taskId"])
            if current["progress"]["captured"] >= 1:
                break
            time.sleep(0.02)
        requested = service.request_pause(task["taskId"])
        assert requested["state"] == "pausing"
        assert requested["requestedState"] == "pause"
        paused = _wait(service, task["taskId"], ("paused",))
        assert paused["requestedState"] is None
        assert 1 <= paused["progress"]["captured"] < 5
        service.resume(task["taskId"])
        final = _wait(service, task["taskId"], ("succeeded", "failed"))
    finally:
        _stop(worker)
    assert final["state"] == "succeeded"
    assert final["progress"]["captured"] == 5


def test_cancel_stops_new_dispatch(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/cancel-page")
    service = TaskService(project)
    task = service.start(page_id, provider="fake")
    requested = service.request_cancel(task["taskId"])
    assert requested["state"] == "cancelling"
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.03
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("cancelled",))
    finally:
        _stop(worker)
    assert final["state"] == "cancelled"
    assert final["result"] is None
    assert final["progress"]["captured"] <= 5


def test_restart_marks_started_attempt_unknown_without_retry(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/crash-page")
    service = TaskService(project)
    task = service.start(page_id, provider="fake")
    task_path = (
        Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json"
    )
    record = json.loads(task_path.read_text(encoding="utf-8"))
    record["state"] = "collecting"
    record["phase"] = "capture"
    record["attempts"] = [
        {
            "attemptId": "a" * 32,
            "sourceUrl": record["plan"]["selectedUrls"][0],
            "status": "started",
            "reservedAt": record["createdAt"],
            "startedAt": record["createdAt"],
            "finishedAt": None,
            "result": None,
        }
    ]
    record["lease"] = None
    task_path.write_text(json.dumps(record), encoding="utf-8")

    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.03
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("waiting_user",))
    finally:
        _stop(worker)
    assert "charge it again" in final["failureReason"]
    assert final["progress"]["reserved"] == 1
    assert final["progress"]["captured"] == 0
    stored = json.loads(task_path.read_text(encoding="utf-8"))
    assert [item["status"] for item in stored["attempts"]] == ["unknown"]
    types = [event["type"] for event in stored["events"]]
    assert types.count("capture_unknown") == 1
    assert "capture_saved" not in types


def test_start_rejects_a_different_plan_while_nonterminal(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/conflict-page")
    service = TaskService(project)
    task = service.start(page_id, provider="fake")
    # A fresh hit changes the snapshot/plan while the first task is active.
    phrase_id = int(
        project.connection.execute(
            "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND PhraseID > 0 "
            "ORDER BY id LIMIT 1"
        ).fetchone()[0]
    )
    _add_hit(
        Path(project.path),
        phrase_id,
        _add_url(Path(project.path), "https://task-new.example/"),
        1,
    )
    ContentService(project).build_snapshot(
        page_id, engine="google", depth=20, references=5
    )
    with pytest.raises(TaskError, match="another plan"):
        service.start(page_id, provider="fake")
    assert service.get_task(task["taskId"])["state"] == "queued"


def test_task_http_routes_and_worker(
    kap_path: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("JINA_API_KEY", raising=False)
    with KapProject(kap_path) as project:
        page_id = _page_with_candidates(project, "https://example.com/api-task-page")
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as client:
        prepared = client.post(
            "/api/content/tasks/prepare",
            data={"page_id": page_id, "provider": "fake"},
        )
        assert prepared.status_code == 200, prepared.text
        assert prepared.json()["canStart"] is True
        started = client.post(
            "/api/content/tasks",
            data={"page_id": page_id, "provider": "fake"},
        )
        assert started.status_code == 200, started.text
        task_id = started.json()["taskId"]
        duplicate = client.post(
            "/api/content/tasks",
            data={"page_id": page_id, "provider": "fake"},
        )
        assert duplicate.json()["taskId"] == task_id

        deadline = time.monotonic() + 8
        payload = {}
        while time.monotonic() < deadline:
            payload = client.get("/api/content/tasks").json()
            item = next(task for task in payload["tasks"] if task["taskId"] == task_id)
            if item["state"] == "succeeded":
                break
            time.sleep(0.05)
        assert item["state"] == "succeeded", item
        assert payload["worker"]["status"] == "online"
        assert payload["active"] == 0
        events = client.get(f"/api/content/tasks/{task_id}/events").json()
        assert events["events"][0]["type"] == "task_queued"
        assert events["events"][-1]["type"] == "task_succeeded"

        source_id = item["captures"][0]["sourceVersionId"]
        assert source_id
        sources = client.get("/api/content/sources", params={"task_id": task_id}).json()
        assert sources["total"] == 5
        chunk = client.get(f"/api/content/sources/{source_id}").json()
        assert "Fake retained body" in chunk["content"]
        assert chunk["meta"]["taskId"] == task_id
        assert chunk["done"] is True

        capabilities = client.get("/api/content/reader/capabilities").json()
        assert capabilities["default"] == "jina"
        jina = next(
            item for item in capabilities["providers"] if item["name"] == "jina"
        )
        assert jina["available"] is False
        blocked = client.post(
            "/api/content/tasks/prepare",
            data={"page_id": page_id, "provider": "jina"},
        ).json()
        assert blocked["canStart"] is False
        assert "not configured" in blocked["blockedReason"]
