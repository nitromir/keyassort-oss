"""A version mismatch is reported, approved and resumed on the same task."""

from __future__ import annotations

import json
import time
from pathlib import Path

from keyassort.content_authoring import PROMPT_VERSION
from keyassort.content_authoring import AuthoringPipeline
from keyassort.content_llm import FakeChatTransport
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from test_content_authoring import _responses
from test_content_tasks import _page_with_candidates, _wait


def _old_checkpoint(project, task: dict) -> Path:
    """Write a checkpoint that the previous prompt version produced."""
    root = Path(str(project.path) + ".content") / "authoring"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{task['taskId']}.json"
    state = {
        "schemaVersion": 1,
        "taskId": task["taskId"],
        "pageId": task["pageId"],
        "inputSnapshotId": (task.get("plan") or {}).get("inputSnapshotId"),
        "promptVersion": "content-authoring-6",
        "checkpoints": {},
        "assessments": {},
        "evidence": [],
        "outline": None,
        "map": None,
        "briefSha256": None,
        "sections": {},
        "draft": None,
        "selfCheck": None,
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def test_the_worker_reports_then_resumes_the_same_task_after_approval(project, monkeypatch) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/migrate-e2e")
    service = TaskService(project)
    profile = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "timeout_seconds": 10,
        "max_output_tokens": 1200,
        "context_window_tokens": 130000,
    }
    prepared = service.prepare(
        page_id, provider="fake", goal="brief", execution_mode="auto",
        llm_profile=profile, max_total_tokens=200000,
    )
    plan = prepared["plan"]
    task = service.start(
        page_id, provider="fake", goal="brief", execution_mode="auto",
        llm_profile=profile, max_total_tokens=200000,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    transport = FakeChatTransport(_responses(project, page_id, auto=True))

    def factory(_profile):
        return transport

    # A checkpoint from the previous prompt version exists before the task runs.
    _old_checkpoint(project, task)

    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.02,
        llm_transport_factory=factory,
    )
    worker.start()
    try:
        blocked = _wait(service, task["taskId"], ("waiting_user",))
    finally:
        worker.stop()
    # Nothing was sent before the decision.
    assert transport.calls == []
    approval = blocked["authoringVersionApproval"]
    assert approval["available"] is True
    assert "reading" in approval["requiresRecompute"]
    assert blocked["failureKind"] == "version_mismatch"

    approved = service.recover(
        task["taskId"], "approve_version",
        version_digest=approval["digest"],
        expected_job_revision=blocked["jobRevision"],
    )
    assert approved["taskId"] == task["taskId"]
    assert approved["state"] == "waiting_agent"

    # The approved task continues on the same record without a version block.
    record = json.loads(
        (Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json")
        .read_text(encoding="utf-8")
    )
    assert record["taskId"] == task["taskId"]
    assert record["plan"]["versionApproval"] == approval["digest"]
    resumed = AuthoringPipeline(
        project, record, transport=FakeChatTransport(_responses(project, page_id, auto=True))
    )
    resumed.run()
    assert resumed.transport.calls, "the approved recompute never reached the model"
    assert resumed.state["versionApproved"] == approval["digest"]
    assert PROMPT_VERSION != "content-authoring-6"