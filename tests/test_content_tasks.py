"""Durable content tasks: fake reader lifecycle, controls and crash recovery."""

from __future__ import annotations

import json
import multiprocessing
import sqlite3
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from _web_client import WriteClient as TestClient  # noqa: E402

from keyassort import content_tasks  # noqa: E402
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
            # waiting_agent is also the transient state of a claim: a task
            # that a worker owns is not waiting for anyone, and a task that
            # no worker claimed yet has no events either.
            if task["state"] != "waiting_agent":
                return task
            if task.get("authoringWorkerId") or service.read_events(task_id)["events"]:
                return task
        time.sleep(0.05)
    task = service.get_task(task_id)
    raise AssertionError(f"task stayed {task['state']}, expected {states}")


def _start(service: TaskService, page_id: str, **kwargs) -> dict:
    goal = kwargs.get("goal", "references")
    provider = kwargs.get("provider", "jina")
    prepared = service.prepare(
        page_id,
        goal=goal,
        provider=provider,
        commission_draft=bool(kwargs.get("commission_draft")),
    )
    assert prepared["plan"], prepared
    plan = prepared["plan"]
    return service.start(
        page_id,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
        **kwargs,
    )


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

    first = service.start(
        page_id,
        provider="fake",
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    second = service.start(
        page_id,
        provider="fake",
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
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
    task = _start(service, page_id, provider="fake")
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
    task = _start(service, page_id, provider="fake")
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
    task = _start(service, page_id, provider="fake")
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


def test_cancel_race_keeps_failed_receipt_and_stops_dispatch(
    project: KapProject,
) -> None:
    class BlockingFailure:
        def __init__(self) -> None:
            self.entered = threading.Event()
            self.release = threading.Event()
            self.calls = 0

        def capture(self, url: str) -> dict:
            self.calls += 1
            self.entered.set()
            self.release.wait(5)
            return {
                "status": "failed",
                "kind": "denied",
                "error": "synthetic denial",
                "title": None,
                "text": "",
                "raw_text": "",
                "truncated": False,
                "bytes": 0,
            }

    page_id = _page_with_candidates(project, "https://example.com/cancel-race")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    provider = BlockingFailure()
    worker = TaskWorker(project.path, provider=provider, interval=0.02)
    worker.start()
    try:
        assert provider.entered.wait(5)
        service.request_cancel(task["taskId"])
        provider.release.set()
        final = _wait(service, task["taskId"], ("cancelled",))
    finally:
        worker.stop()
    assert final["requestedState"] is None
    assert final["attempts"][0]["status"] == "failed"
    assert final["attempts"][0]["errorKind"] == "denied"
    assert "synthetic denial" in final["failureReason"]
    assert provider.calls == 1
    assert final["progress"]["captured"] == 0


def test_pause_race_keeps_failed_receipt_and_can_resume(
    project: KapProject,
) -> None:
    class BlockingFailure:
        def __init__(self) -> None:
            self.entered = threading.Event()
            self.release = threading.Event()

        def capture(self, url: str) -> dict:
            self.entered.set()
            self.release.wait(5)
            return {
                "status": "failed",
                "kind": "denied",
                "error": "synthetic denial",
                "title": None,
                "text": "",
                "raw_text": "",
                "truncated": False,
                "bytes": 0,
            }

    page_id = _page_with_candidates(project, "https://example.com/pause-race")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    provider = BlockingFailure()
    worker = TaskWorker(project.path, provider=provider, interval=0.02)
    worker.start()
    try:
        assert provider.entered.wait(5)
        service.request_pause(task["taskId"])
        provider.release.set()
        paused = _wait(service, task["taskId"], ("paused",))
    finally:
        worker.stop()
    assert paused["requestedState"] is None
    assert paused["attempts"][0]["errorKind"] == "denied"
    assert "synthetic denial" in paused["failureReason"]
    resumed = service.resume(task["taskId"])
    assert resumed["state"] in ("collecting", "queued")


def test_unknown_cancel_race_is_acknowledged(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/unknown-cancel")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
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
    service.request_cancel(task["taskId"])
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.02
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("cancelled",))
    finally:
        worker.stop()
    assert final["requestedState"] is None
    assert final["attempts"][0]["status"] == "unknown"
    assert final["failureReason"]


def test_waiting_user_retry_and_accept_limits_are_explicit(
    project: KapProject,
) -> None:
    class FailOnce:
        def __init__(self) -> None:
            self.calls = 0

        def capture(self, url: str) -> dict:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("synthetic transient failure")
            return FakeReaderProvider(delay=0).capture(url)

    page_id = _page_with_candidates(project, "https://example.com/recovery-page")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    provider = FailOnce()
    worker = TaskWorker(project.path, provider=provider, interval=0.02)
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], ("waiting_user",))
        failed = waiting["attempts"][0]
        assert failed["status"] == "failed"
        accepted = service.recover(
            task["taskId"],
            "accept_limits",
            reason="operator accepts the limited pack",
            expected_job_revision=waiting["jobRevision"],
        )
        assert accepted["state"] == "succeeded"
        assert accepted["result"]["limited"] is True
        assert accepted["result"]["goalCompleted"] is False
        assert provider.calls == 1
    finally:
        worker.stop()


def test_skip_keeps_failed_attempt_and_finishes_limited(
    project: KapProject,
) -> None:
    class FailOnce:
        def __init__(self) -> None:
            self.calls = 0

        def capture(self, url: str) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {
                    "status": "failed",
                    "kind": "denied",
                    "error": "synthetic denial",
                    "title": None,
                    "text": "",
                    "raw_text": "",
                    "truncated": False,
                    "bytes": 0,
                }
            return FakeReaderProvider(delay=0).capture(url)

    page_id = _page_with_candidates(project, "https://example.com/skip-page")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    provider = FailOnce()
    worker = TaskWorker(project.path, provider=provider, interval=0.02)
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], ("waiting_user",))
        failed = next(
            item for item in waiting["attempts"] if item["status"] == "failed"
        )
        service.recover(
            task["taskId"],
            "skip",
            attempt_id=failed["attemptId"],
            reason="operator excluded this source",
            expected_job_revision=waiting["jobRevision"],
        )
        final = _wait(service, task["taskId"], ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", final
    assert final["result"]["limited"] is True
    assert final["result"]["goalCompleted"] is False
    assert final["progress"]["captured"] == 4
    assert final["progress"]["failed"] == 1
    assert provider.calls == 5
    skipped = next(
        item for item in final["attempts"] if item["attemptId"] == failed["attemptId"]
    )
    assert skipped["resolution"] == "skipped"


def test_retry_reuses_slot_without_recapturing_successful_sources(
    project: KapProject,
) -> None:
    class FailOnce:
        def __init__(self) -> None:
            self.calls = 0
            self.urls: list[str] = []

        def capture(self, url: str) -> dict:
            self.calls += 1
            self.urls.append(url)
            if self.calls == 2:
                return {
                    "status": "failed",
                    "kind": "timeout",
                    "error": "synthetic transient timeout",
                    "title": None,
                    "text": "",
                    "raw_text": "",
                    "truncated": False,
                    "bytes": 0,
                }
            return FakeReaderProvider(delay=0).capture(url)

    page_id = _page_with_candidates(project, "https://example.com/retry-once")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    provider = FailOnce()
    worker = TaskWorker(project.path, provider=provider, interval=0.02)
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], ("waiting_user",))
        failed = next(
            item for item in waiting["attempts"] if item["status"] == "failed"
        )
        service.recover(
            task["taskId"],
            "retry",
            attempt_id=failed["attemptId"],
            expected_job_revision=waiting["jobRevision"],
        )
        final = _wait(service, task["taskId"], ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", final
    assert final["progress"]["captured"] == 5
    assert provider.calls == 6
    assert provider.urls.count(failed["url"]) == 2


def test_unknown_retry_requires_explicit_paid_confirmation(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/unknown-retry")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    task_path = (
        Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json"
    )
    record = json.loads(task_path.read_text(encoding="utf-8"))
    record["state"] = "collecting"
    record["phase"] = "capture"
    record["attempts"] = [
        {
            "attemptId": "b" * 32,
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
        waiting = _wait(service, task["taskId"], ("waiting_user",))
        with pytest.raises(TaskError, match="confirm"):
            service.recover(
                task["taskId"],
                "retry_unknown",
                attempt_id=waiting["attempts"][0]["attemptId"],
            )
        accepted = service.recover(
            task["taskId"],
            "retry_unknown",
            attempt_id=waiting["attempts"][0]["attemptId"],
            allow_paid=True,
            expected_job_revision=waiting["jobRevision"],
        )
        assert accepted["state"] == "collecting"
        final = _wait(service, task["taskId"], ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded"
    assert final["progress"]["captured"] == 5


def test_local_save_recovers_without_another_provider_call(
    project: KapProject, monkeypatch
) -> None:
    from keyassort.content_sources import SourceStore

    original = SourceStore.save_capture
    failures = {"left": 1}

    def flaky_save(self, **kwargs):
        if failures["left"]:
            failures["left"] -= 1
            raise OSError("synthetic disk failure")
        return original(self, **kwargs)

    monkeypatch.setattr(SourceStore, "save_capture", flaky_save)
    provider = FakeReaderProvider(delay=0)
    calls = {"count": 0}
    original_capture = provider.capture

    def counted_capture(url):
        calls["count"] += 1
        return original_capture(url)

    provider.capture = counted_capture
    page_id = _page_with_candidates(project, "https://example.com/local-save")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
    worker = TaskWorker(project.path, provider=provider, interval=0.03)
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], ("waiting_user",))
        failed = next(
            item for item in waiting["attempts"] if item["status"] == "failed"
        )
        assert failed["errorKind"] == "save_failed"
        monkeypatch.setattr(SourceStore, "save_capture", original)
        service.recover(
            task["taskId"],
            "local_save",
            attempt_id=failed["attemptId"],
            expected_job_revision=waiting["jobRevision"],
        )
        final = _wait(service, task["taskId"], ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", final
    assert final["progress"]["captured"] == 5
    assert calls["count"] == 5


def test_restart_marks_started_attempt_unknown_without_retry(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/crash-page")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")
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


def test_start_rejects_a_changed_snapshot_while_nonterminal(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/conflict-page")
    service = TaskService(project)
    prepared = service.prepare(page_id, provider="fake")
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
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
    with pytest.raises(TaskError, match="stale"):
        service.start(
            page_id,
            provider="fake",
            expected_plan_digest=plan["planDigest"],
            expected_input_snapshot_id=plan["inputSnapshotId"],
            expected_page_record_revision=plan["pageRecordRevision"],
        )
    assert service.get_task(task["taskId"])["state"] == "queued"
    assert len(service.list_tasks()["tasks"]) == 1


def test_start_requires_confirmed_digest_and_rejects_six_url_plan(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/stale-preview")
    service = TaskService(project)
    preview = service.prepare(page_id, provider="fake")
    plan = preview["plan"]
    assert len(plan["selectedUrls"]) == 5
    with pytest.raises(TaskError, match="digest is required"):
        service.start(page_id, provider="fake")
    ContentService(project).build_snapshot(
        page_id, engine="google", depth=20, references=6
    )
    with pytest.raises(TaskError, match="stale"):
        service.start(
            page_id,
            provider="fake",
            expected_plan_digest=plan["planDigest"],
            expected_input_snapshot_id=plan["inputSnapshotId"],
            expected_page_record_revision=plan["pageRecordRevision"],
            idempotency_key=plan["planDigest"],
        )
    assert service.list_tasks()["tasks"] == []
    current = service.prepare(page_id, provider="fake")["plan"]
    started = service.start(
        page_id,
        provider="fake",
        expected_plan_digest=current["planDigest"],
        expected_input_snapshot_id=current["inputSnapshotId"],
        expected_page_record_revision=current["pageRecordRevision"],
    )
    assert len(started["plan"]["selectedUrls"]) == 6


def test_project_switch_rebinds_content_worker(
    project: KapProject, tmp_path: Path
) -> None:
    from _kap_fixture import build_project

    page_a = _page_with_candidates(project, "https://example.com/first-project")
    second_path = build_project(tmp_path / "second.kap")
    with KapProject(second_path) as second:
        page_b = _page_with_candidates(second, "https://example.com/second-project")
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(project.path, settings_db=settings)

    def run_task(client, page_id: str) -> dict:
        prepared = client.post(
            "/api/content/tasks/prepare",
            data={"page_id": page_id, "provider": "fake"},
        ).json()
        plan = prepared["plan"]
        started = client.post(
            "/api/content/tasks",
            data={
                "page_id": page_id,
                "provider": "fake",
                "plan_digest": plan["planDigest"],
                "input_snapshot_id": plan["inputSnapshotId"],
                "page_record_revision": plan["pageRecordRevision"],
            },
        ).json()
        deadline = time.monotonic() + 8
        final = {}
        while time.monotonic() < deadline:
            tasks = client.get("/api/content/tasks").json()
            final = next(
                item for item in tasks["tasks"] if item["taskId"] == started["taskId"]
            )
            if final["state"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(0.05)
        return final

    with TestClient(app) as client:
        opened = client.post(
            "/api/workspace/open",
            data={"path": str(second_path)},
        )
        assert opened.status_code == 200, opened.text
        final_b = run_task(client, page_b)
        assert final_b["state"] == "succeeded", final_b
        assert final_b["progress"]["captured"] == 5

        opened = client.post(
            "/api/workspace/open",
            data={"path": str(project.path)},
        )
        assert opened.status_code == 200, opened.text
        final_a = run_task(client, page_a)
        assert final_a["state"] == "succeeded", final_a
        assert final_a["progress"]["captured"] == 5


def test_switch_keeps_inflight_result_in_original_project(
    project: KapProject, tmp_path: Path
) -> None:
    from _kap_fixture import build_project

    class BlockingSuccess:
        def __init__(self) -> None:
            self.entered = threading.Event()
            self.release = threading.Event()

        def capture(self, url: str) -> dict:
            self.entered.set()
            self.release.wait(5)
            return FakeReaderProvider(delay=0).capture(url)

    page_a = _page_with_candidates(project, "https://example.com/inflight-a")
    second_path = build_project(tmp_path / "second.kap")
    with KapProject(second_path) as second:
        page_b = _page_with_candidates(second, "https://example.com/inflight-b")
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(project.path, settings_db=settings)
    with TestClient(app) as client:
        provider = BlockingSuccess()
        app.state.content_task_worker.provider = provider
        prepared = client.post(
            "/api/content/tasks/prepare",
            data={"page_id": page_a, "provider": "fake"},
        ).json()
        plan = prepared["plan"]
        task_a = client.post(
            "/api/content/tasks",
            data={
                "page_id": page_a,
                "provider": "fake",
                "plan_digest": plan["planDigest"],
                "input_snapshot_id": plan["inputSnapshotId"],
                "page_record_revision": plan["pageRecordRevision"],
            },
        ).json()
        assert provider.entered.wait(5)
        opened: dict = {}

        def switch() -> None:
            opened["response"] = client.post(
                "/api/workspace/open", data={"path": str(second_path)}
            )

        thread = threading.Thread(target=switch)
        thread.start()
        time.sleep(0.2)
        provider.release.set()
        thread.join(8)
        assert not thread.is_alive()
        assert opened["response"].status_code == 200, opened["response"].text

        with KapProject(project.path) as original:
            stored_a = TaskService(original).get_task(task_a["taskId"])
        assert stored_a["state"] == "succeeded", stored_a
        assert stored_a["progress"]["captured"] == 5

        prepared_b = client.post(
            "/api/content/tasks/prepare",
            data={"page_id": page_b, "provider": "fake"},
        ).json()
        plan_b = prepared_b["plan"]
        task_b = client.post(
            "/api/content/tasks",
            data={
                "page_id": page_b,
                "provider": "fake",
                "plan_digest": plan_b["planDigest"],
                "input_snapshot_id": plan_b["inputSnapshotId"],
                "page_record_revision": plan_b["pageRecordRevision"],
            },
        ).json()
        deadline = time.monotonic() + 8
        final_b = {}
        while time.monotonic() < deadline:
            tasks = client.get("/api/content/tasks").json()
            final_b = next(
                item for item in tasks["tasks"] if item["taskId"] == task_b["taskId"]
            )
            if final_b["state"] == "succeeded":
                break
            time.sleep(0.05)
        assert final_b["state"] == "succeeded", final_b
        assert final_b["progress"]["captured"] == 5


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
        plan = prepared.json()["plan"]
        binding = {
            "plan_digest": plan["planDigest"],
            "input_snapshot_id": plan["inputSnapshotId"],
            "page_record_revision": plan["pageRecordRevision"],
        }
        started = client.post(
            "/api/content/tasks",
            data={"page_id": page_id, "provider": "fake", **binding},
        )
        assert started.status_code == 200, started.text
        task_id = started.json()["taskId"]
        duplicate = client.post(
            "/api/content/tasks",
            data={"page_id": page_id, "provider": "fake", **binding},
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


def test_start_takes_the_cross_process_lock(
    project: KapProject, monkeypatch
) -> None:
    """P2-10: старт берёт общий межпроцессный лок, иначе два процесса создадут
    две задачи на одну страницу."""
    probes: list[Path] = []
    real = content_tasks._file_lock

    def spy(path):
        probes.append(Path(path))
        return real(path)

    monkeypatch.setattr(content_tasks, "_file_lock", spy)
    service = TaskService(project)
    page_id = _page_with_candidates(project, "https://lock.example/")
    _start(service, page_id, provider="fake")
    assert (service.tasks_dir / ".lock") in probes


def _cancel_from_another_process(kap_path: str, task_id: str, started, done) -> None:
    """The CLI/MCP cancel write from a genuinely separate OS process."""
    from keyassort.content_tasks import TaskService
    from keyassort.kap import KapProject

    started.set()
    with KapProject(kap_path) as project:
        TaskService(project).request_cancel(task_id)
    done.set()


def test_worker_read_modify_write_is_cross_process_atomic(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-08: worker completion and another process's control write must be
    serialized.  Both take the same file lock, so a cancel requested between the
    worker's read and write is never clobbered by a stale object (a lost cancel
    would trigger a paid second dispatch).  Two real processes; the barrier is
    the local completion write, not a sleep and not a lock-call spy.
    """
    page_id = _page_with_candidates(project, "https://rmw.example/")
    service = TaskService(project)
    task = _start(service, page_id, provider="fake")

    class CountingProvider:
        def __init__(self) -> None:
            self.calls = 0
            self._inner = FakeReaderProvider()

        def capture(self, url: str) -> dict:
            self.calls += 1
            return self._inner.capture(url)

    provider = CountingProvider()
    worker = TaskWorker(project.path, provider=provider, interval=0.5)

    # Deterministic barrier between the worker's read and its task write: the
    # worker pauses inside its completion write, holding the file lock after the
    # fix.  save_capture is a real local-I/O seam inside that read-modify-write.
    entered = threading.Event()
    release = threading.Event()
    real_save = worker.sources.save_capture

    def blocking_save(*args, **kwargs):
        entered.set()
        release.wait(10)
        return real_save(*args, **kwargs)

    monkeypatch.setattr(worker.sources, "save_capture", blocking_save)
    worker.start()
    try:
        assert entered.wait(10), "worker never reached the completion write"

        ctx = multiprocessing.get_context("spawn")
        started = ctx.Event()
        done = ctx.Event()
        proc = ctx.Process(
            target=_cancel_from_another_process,
            args=(str(project.path), task["taskId"], started, done),
        )
        proc.start()
        try:
            assert started.wait(10), "control process never issued the cancel"
            # Fixed code: the worker holds the file lock, so the cancel waits.
            # Broken code: no lock is held, so the cancel is written at once.
            blocked = not done.wait(2.0)
        finally:
            release.set()
        proc.join(timeout=10)
        assert not proc.is_alive(), "control process hung"
        assert done.is_set(), "cancel write never completed"
        final = _wait(
            service, task["taskId"], ("cancelled", "succeeded", "failed"), timeout=8
        )
    finally:
        _stop(worker)

    assert blocked is True, "the control write was not serialized behind the worker"
    assert final["state"] == "cancelled"
    assert final["requestedState"] is None
    # The cancel must stop the pipeline instead of being clobbered.  On the base
    # bug the stale completion overwrote the request and every reference was
    # still fetched (all 5 dispatched, state succeeded).
    assert provider.calls < 5, "a lost cancel let the whole reference set dispatch"


def test_cli_task_mutations_use_the_same_service(project: KapProject, capsys) -> None:
    """P2-8: CLI даёт те же mutation-команды, что и HTTP (prepare/start/control)."""
    from keyassort.cli import main

    page_id = _page_with_candidates(project, "https://cli-tasks.example/")
    code = main(
        [
            "content",
            "task-prepare",
            str(project.path),
            "--page",
            page_id,
            "--provider",
            "fake",
        ]
    )
    assert code == 0
    prepared = json.loads(capsys.readouterr().out)
    assert prepared["canStart"] is True
    plan = prepared["plan"]

    code = main(
        [
            "content",
            "task-start",
            str(project.path),
            "--page",
            page_id,
            "--provider",
            "fake",
            "--plan-digest",
            plan["planDigest"],
            "--snapshot",
            plan["inputSnapshotId"],
        ]
    )
    assert code == 0
    task = json.loads(capsys.readouterr().out)
    assert task["state"] == "queued"

    code = main(
        ["content", "task-control", str(project.path), task["taskId"], "cancel"]
    )
    assert code == 0
    cancelled = json.loads(capsys.readouterr().out)
    assert cancelled["taskId"] == task["taskId"]


def test_cli_task_start_requires_a_plan_digest(project: KapProject, capsys) -> None:
    """P2-8: без подтверждённого плана CLI отказывает, как HTTP (guard платного старта)."""
    from keyassort.cli import main

    page_id = _page_with_candidates(project, "https://cli-guard.example/")
    with pytest.raises(SystemExit) as excinfo:
        main(["content", "task-start", str(project.path), "--page", page_id])
    assert excinfo.value.code == 2


def test_copywriting_entry_opens_existing_registry(kap_path: Path, tmp_path: Path) -> None:
    """UI-01: «Копирайтинг» — существующий реестр, не второй экран."""
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as client:
        body = client.get("/").text
        assert 'data-action="content-pages"' in body
        assert ">Копирайтинг<" in body
        assert 'data-modal="content-pages"' in body
        # Карточка и четыре раздела сохранены.
        assert "Семантика" in body
        assert "Референсы" in body
        assert "Бриф и черновик" in body
        assert "История" in body
        # Профиль и пакет — только оболочка с чтением статуса.
        assert "data-content-profile-status" in body
        assert "data-content-batch-status" in body
        assert "data-content-batch-prepare" in body
        assert "data-content-batch-start" in body
        assert client.get("/api/content/batches").status_code == 200

    static = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"
    script = (static / "content.js").read_text(encoding="utf-8")
    assert 'KA.registerAction("content-pages", openDialog)' in script
    # Чтение списка пакетов при открытии, POST — через существующий CSRF api().
    assert 'api("/api/content/batches")' in script
    assert "loadBatches" in script
    assert 'api("/api/content/batches/prepare"' in script
    workspace_script = (static / "workspace.js").read_text(encoding="utf-8")
    assert 'headers.set("X-KeyAssort-CSRF", token)' in workspace_script

