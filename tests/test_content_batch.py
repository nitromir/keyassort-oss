"""Durable ordered batches and the shared token ledger."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from keyassort.content import ContentService
from keyassort.content_batch import (
    BatchError,
    BatchService,
    BudgetError,
    TokenLedger,
)
from keyassort.kap import KapProject


def _group(project: KapProject, name: str) -> int:
    for node in project.tree("results"):
        if node.name == name:
            return int(node.id)
        for child in node.children or []:
            if child.name == name:
                return int(child.id)
    raise AssertionError(name)


def _url(path: Path, value: str) -> int:
    conn = sqlite3.connect(path)
    try:
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
            "VALUES (?, ?, '', 'https')",
            (value, value.split("/")[2]),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def _hit(path: Path, phrase_id: int, url_id: int, npp: int) -> None:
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


def _page(project: KapProject, target: str) -> dict:
    service = ContentService(project)
    page = service.create_page(title=target, target_url=target, language="en")
    service.assign_group(page["pageId"], _group(project, "agency"))
    phrase_id = int(
        project.connection.execute(
            "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND PhraseID > 0 "
            "ORDER BY id LIMIT 1"
        ).fetchone()[0]
    )
    for index in range(1, 7):
        _hit(
            Path(project.path),
            phrase_id,
            _url(Path(project.path), f"https://{target.split('/')[-1]}-{index}.example/"),
            index,
        )
    snapshot = service.build_snapshot(
        page["pageId"], engine="google", depth=20, references=5
    )
    return {"pageId": page["pageId"], "inputSnapshotId": snapshot["inputSnapshotId"]}


def _plan(service: BatchService, project: KapProject) -> dict:
    pages = [
        _page(project, "https://example.com/batch-a"),
        _page(project, "https://example.com/batch-b"),
    ]
    return service.prepare(
        pages,
        goal="draft",
        profile_digest="a" * 32,
        secret_ref="env:TEST_LLM_KEY",
        max_total_tokens=1000,
        commission_draft=True,
    )


def test_prepare_and_start_are_ordered_and_idempotent(project: KapProject) -> None:
    service = BatchService(project)
    preview = _plan(service, project)
    assert preview["capabilities"]["pages"] == 2
    assert [page["order"] for page in preview["plan"]["pages"]] == [0, 1]
    batch = service.start(
        preview["plan"],
        expected_plan_digest=preview["plan"]["planDigest"],
        idempotency_key="batch-key",
    )
    again = service.start(
        preview["plan"],
        expected_plan_digest=preview["plan"]["planDigest"],
        idempotency_key="batch-key",
    )
    assert again["batchId"] == batch["batchId"]
    assert batch["progress"]["pending"] == 2
    assert service.get(batch["batchId"])["planDigest"] == preview["plan"]["planDigest"]
    with pytest.raises(BatchError, match="stale"):
        service.start(
            preview["plan"],
            expected_plan_digest="f" * 32,
            idempotency_key="other",
        )


def test_ledger_reserves_settles_unknown_and_blocks_overrun() -> None:
    ledger = TokenLedger(100)
    first = ledger.reserve(page_id="a" * 32, stage="read", amount=40)
    second = ledger.reserve(page_id="a" * 32, stage="brief", amount=30)
    used, held = ledger.totals()
    assert (used, held) == (0, 70)
    with pytest.raises(BudgetError, match="exhausted"):
        ledger.reserve(page_id="a" * 32, stage="section", amount=31)
    ledger.settle(first, actual=25)
    ledger.settle(second, actual=None)
    used, held = ledger.totals()
    assert used == 25
    assert held == 30
    assert ledger.snapshot()["unknown"] == 1


def test_ledger_violation_is_recorded() -> None:
    ledger = TokenLedger(100)
    operation = ledger.reserve(page_id="a" * 32, stage="read", amount=10)
    with pytest.raises(BudgetError, match="exceeds"):
        ledger.settle(operation, actual=11)
    assert ledger.entries[operation]["state"] == "violation"
    assert ledger.entries[operation]["actual"] == 11


def test_pause_cancel_and_page_transitions(project: KapProject) -> None:
    service = BatchService(project)
    preview = _plan(service, project)
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    page_id = preview["plan"]["pages"][0]["pageId"]
    service.mark_page(batch["batchId"], page_id, state="running")
    assert service.next_page(batch["batchId"])["pageId"] == page_id
    service.mark_page(batch["batchId"], page_id, state="succeeded")
    assert service.next_page(batch["batchId"])["order"] == 1

    paused = service.pause(batch["batchId"])
    assert paused["requestedState"] == "pause"
    assert service.next_page(batch["batchId"]) is None
    acknowledged = service.acknowledge(batch["batchId"], "pause")
    assert acknowledged["state"] == "paused"
    resumed = service.resume(batch["batchId"])
    assert resumed["state"] == "queued"

    cancelled = service.cancel(batch["batchId"])
    assert cancelled["requestedState"] == "cancel"
    final = service.acknowledge(batch["batchId"], "cancel")
    assert final["state"] == "cancelled"
    with pytest.raises(BatchError, match="terminal"):
        service.cancel(batch["batchId"])


def test_start_rejects_a_newer_page_snapshot(project: KapProject) -> None:
    service = BatchService(project)
    pages = [_page(project, "https://example.com/batch-stale")]
    preview = service.prepare(
        pages,
        goal="draft",
        profile_digest="a" * 32,
        secret_ref="env:TEST_LLM_KEY",
        max_total_tokens=1000,
        commission_draft=True,
    )
    ContentService(project).build_snapshot(
        pages[0]["pageId"], engine="google", depth=10, references=5
    )
    with pytest.raises(BatchError, match="newer snapshot"):
        service.start(
            preview["plan"],
            expected_plan_digest=preview["plan"]["planDigest"],
        )


def test_second_batch_cannot_share_a_page(project: KapProject) -> None:
    service = BatchService(project)
    first = _plan(service, project)
    service.start(first["plan"], expected_plan_digest=first["plan"]["planDigest"])
    second = service.prepare(
        first["plan"]["pages"][:1],
        goal="draft",
        profile_digest="a" * 32,
        secret_ref="env:TEST_LLM_KEY",
        max_total_tokens=1000,
        commission_draft=True,
    )
    with pytest.raises(BatchError, match="another active batch"):
        service.start(
            second["plan"], expected_plan_digest=second["plan"]["planDigest"]
        )


def test_one_running_page_and_pause_frees_the_queue(project: KapProject) -> None:
    service = BatchService(project)
    preview = _plan(service, project)
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    first = preview["plan"]["pages"][0]["pageId"]
    second = preview["plan"]["pages"][1]["pageId"]
    service.mark_page(batch["batchId"], first, state="running")
    with pytest.raises(BatchError, match="already running"):
        service.mark_page(batch["batchId"], second, state="running")
    service.pause(batch["batchId"])
    paused = service.acknowledge(batch["batchId"], "pause")
    assert paused["plan"]["pages"][0]["state"] == "paused"
    service.resume(batch["batchId"])
    assert service.next_page(batch["batchId"])["pageId"] == second


def test_batch_runner_executes_pages_with_shared_budget(
    project: KapProject, monkeypatch
) -> None:
    from keyassort.content_llm import FakeChatTransport, LLMProfile, profile_digest
    from keyassort.content_tasks import FakeReaderProvider, TaskWorker
    from test_content_authoring import _responses
    from test_content_tasks import _page_with_candidates

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/batch-run")
    snapshot = ContentService(project).latest_snapshot(page_id)
    profile = LLMProfile(
        base_url="https://llm.example/v1",
        model="model-1",
        secret_ref="env:TEST_LLM_KEY",
    )
    service = BatchService(project)
    preview = service.prepare(
        [{"pageId": page_id, "inputSnapshotId": snapshot["inputSnapshotId"]}],
        goal="brief",
        provider="fake",
        profile_digest=profile_digest(profile),
        secret_ref=profile.secret_ref,
        max_total_tokens=200000,
        profile=profile.nonsecret(),
    )
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        deadline = time.monotonic() + 30
        current = None
        while time.monotonic() < deadline:
            current = BatchService(project).get(batch["batchId"])
            if current["state"] == "succeeded":
                break
            time.sleep(0.05)
    finally:
        worker.stop()
    assert current is not None
    assert current["state"] == "succeeded", current
    assert current["progress"]["succeeded"] == 1, current["plan"]["pages"]
    assert current["outcome"] == "all_ready"
    assert current["ledger"]["used"] > 0
    assert current["ledger"]["held"] == 0


def test_service_reservation_is_durable_and_violation_persists(
    project: KapProject,
) -> None:
    service = BatchService(project)
    preview = _plan(service, project)
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    page_id = preview["plan"]["pages"][0]["pageId"]
    operation = service.reserve(
        batch["batchId"], page_id=page_id, stage="read", amount=10
    )
    assert service.get(batch["batchId"])["ledger"]["held"] == 10
    with pytest.raises(BudgetError, match="exceeds"):
        service.settle(batch["batchId"], operation, actual=11)
    fresh = BatchService(project).get(batch["batchId"])
    assert fresh["ledger"]["violations"] == 1
    assert fresh["ledger"]["used"] == 11


def _auto_batch(project: KapProject, targets: list[str]):
    from keyassort.content_llm import LLMProfile, profile_digest

    profile = LLMProfile(
        base_url="https://llm.example/v1",
        model="model-1",
        secret_ref="env:TEST_LLM_KEY",
    )
    pages = []
    for target in targets:
        from test_content_tasks import _page_with_candidates

        page_id = _page_with_candidates(project, target)
        snapshot = ContentService(project).latest_snapshot(page_id)
        pages.append(
            {"pageId": page_id, "inputSnapshotId": snapshot["inputSnapshotId"]}
        )
    service = BatchService(project)
    preview = service.prepare(
        pages,
        goal="brief",
        provider="fake",
        profile_digest=profile_digest(profile),
        secret_ref=profile.secret_ref,
        max_total_tokens=500000,
        profile=profile.nonsecret(),
    )
    return service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    ), [item["pageId"] for item in pages]


def test_local_failure_pauses_page_and_continues(
    project: KapProject, monkeypatch
) -> None:
    from keyassort.content_llm import FakeChatTransport
    from keyassort.content_tasks import FakeReaderProvider, TaskWorker
    from test_content_authoring import _responses

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    batch, pages = _auto_batch(
        project,
        [
            "https://example.com/local-a",
            "https://example.com/local-b",
            "https://example.com/local-c",
        ],
    )
    responses = _responses(project, pages[0], auto=True)
    responses.append("not a json object")
    responses.extend(_responses(project, pages[2], auto=True))
    transport = FakeChatTransport(responses)
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            current = BatchService(project).get(batch["batchId"])
            if current["state"] in ("succeeded", "paused", "cancelled"):
                break
            time.sleep(0.05)
    finally:
        worker.stop()
    assert current["state"] == "succeeded", current
    assert current["outcome"] == "completed_with_limits", current
    assert current["progress"]["succeeded"] == 2
    assert current["progress"]["paused"] == 1


def test_global_provider_failure_stops_the_batch(
    project: KapProject, monkeypatch
) -> None:
    from keyassort.content_llm import FakeChatTransport, LLMError
    from keyassort.content_tasks import FakeReaderProvider, TaskWorker
    from test_content_authoring import _responses

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    batch, pages = _auto_batch(
        project,
        [
            "https://example.com/global-a",
            "https://example.com/global-b",
            "https://example.com/global-c",
        ],
    )
    responses = _responses(project, pages[0], auto=True)
    responses.append(LLMError("bad key", kind="auth", http_status=401))
    transport = FakeChatTransport(responses)
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            current = BatchService(project).get(batch["batchId"])
            if current["state"] == "paused":
                break
            time.sleep(0.05)
    finally:
        worker.stop()
    assert current["state"] == "paused", current
    assert current["pauseReason"] == "provider_stop:auth", current
    assert current["progress"]["pending"] == 1, current


def test_ledger_survives_reload(project: KapProject) -> None:
    service = BatchService(project)
    preview = _plan(service, project)
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    ledger = service.ledger(batch["batchId"])
    operation = ledger.reserve(
        page_id=preview["plan"]["pages"][0]["pageId"], stage="read", amount=50
    )
    ledger.settle(operation, actual=20)
    service.save_ledger(batch["batchId"], ledger)
    fresh = BatchService(project).get(batch["batchId"])
    assert fresh["ledger"]["used"] == 20
    assert fresh["ledger"]["maxTotalTokens"] == 1000


def test_runner_parks_page_when_snapshot_changes_after_batch_start(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-01: a child task must never adopt a snapshot the operator did
    not confirm, even when it arrives after the batch was accepted."""

    from keyassort.content_batch import BatchRunner
    from keyassort.content_llm import LLMProfile, profile_digest
    from keyassort.content_tasks import TaskService
    from test_content_tasks import _page_with_candidates

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/batch-frozen")
    frozen = ContentService(project).latest_snapshot(page_id)
    profile = LLMProfile(
        base_url="https://llm.example/v1",
        model="model-1",
        secret_ref="env:TEST_LLM_KEY",
    )
    service = BatchService(project)
    preview = service.prepare(
        [{"pageId": page_id, "inputSnapshotId": frozen["inputSnapshotId"]}],
        goal="brief",
        provider="fake",
        profile_digest=profile_digest(profile),
        secret_ref=profile.secret_ref,
        max_total_tokens=200000,
        profile=profile.nonsecret(),
    )
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    # A fresh snapshot with a larger reference set arrives after Start, before
    # this page is dispatched.
    newer = ContentService(project).build_snapshot(
        page_id, engine="google", depth=20, references=6
    )
    assert newer["inputSnapshotId"] != frozen["inputSnapshotId"]

    BatchRunner(project.path).advance(batch["batchId"])

    current = BatchService(project).get(batch["batchId"])
    page = current["plan"]["pages"][0]
    assert page["state"] == "paused", page
    assert page["taskId"] is None, page
    # No child task was created for the unconfirmed snapshot (0 provider calls).
    assert TaskService(project).list_tasks(page_id)["tasks"] == []


def test_batch_pause_completes_once_the_child_is_paused(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-02: a batch pause must be acknowledged once the child task has
    stopped, instead of staying requested forever and blocking resume."""

    from keyassort.content_batch import BatchRunner
    from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    batch, _ = _auto_batch(
        project,
        [
            "https://example.com/batch-pause-a",
            "https://example.com/batch-pause-b",
        ],
    )
    # Drive the runner once so the first page owns a live child task.
    BatchRunner(project.path).advance(batch["batchId"])
    running = BatchService(project).get(batch["batchId"])
    child_id = running["plan"]["pages"][0]["taskId"]
    assert child_id, running

    tasks = TaskService(project)
    tasks.request_pause(child_id)  # child: queued -> pausing
    BatchService(project).pause(batch["batchId"])  # batch: requestedState=pause

    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.02
    )
    worker.start()
    try:
        deadline = time.monotonic() + 10
        current = BatchService(project).get(batch["batchId"])
        while time.monotonic() < deadline:
            current = BatchService(project).get(batch["batchId"])
            if current["state"] == "paused":
                break
            time.sleep(0.02)
    finally:
        worker.stop()

    # The batch acknowledged the pause: no forever-pending requestedState.
    assert current["state"] == "paused", current
    assert current["requestedState"] is None, current
    assert tasks.get_task(child_id)["state"] == "paused"
    # Resume is accepted again and does not recreate the child task.
    resumed = BatchService(project).resume(batch["batchId"])
    assert resumed["state"] in ("queued", "running"), resumed
