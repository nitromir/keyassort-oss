"""Known draft failures must stop before expensive review."""

import json
import time

import pytest

from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_authoring import AuthoringBlocked, AuthoringPipeline
from keyassort.content_llm import FakeChatTransport
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from test_content_authoring import _responses, _section_body
from test_content_tasks import _page_with_candidates, _wait


def _settled_state(
    project,
    page_id: str,
    task_id: str,
    service=None,
    transport=None,
    timeout: float = 30.0,
) -> dict:
    """The state is final only once the self-check record exists.

    A task sits in waiting_agent between capture and authoring, so the task
    state alone cannot say that the authoring run has finished.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = ArtifactService(project).read_page(page_id, task_id=task_id)
        if state["selfCheck"]["state"] != "missing":
            return state
        time.sleep(0.05)
    task = service.get_task(task_id) if service else {}
    raise AssertionError(
        "authoring did not settle",
        task.get("state"),
        task.get("phase"),
        task.get("failureKind"),
        task.get("failureReason"),
        [item.get("kind") for item in task.get("events") or []][-8:],
        len(getattr(transport, "calls", []) or []),
    )


def test_auto_draft_stops_before_review_on_known_failure(project, monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", "fake-secret")
    page_id = _page_with_candidates(project, "https://example.com/early-known-block")
    service = TaskService(project)
    options = {
        "provider": "fake", "goal": "draft", "execution_mode": "auto",
        "commission_draft": True, "max_total_tokens": 300000,
        "llm_profile": {"base_url": "https://llm.example/v1", "model": "fake",
                        "secret_ref": "env:TEST_LLM_KEY", "max_output_tokens": 1200},
    }
    plan = service.prepare(page_id, **options)["plan"]
    task = service.start(page_id, **options, expected_plan_digest=plan["planDigest"],
                         expected_input_snapshot_id=plan["inputSnapshotId"],
                         expected_page_record_revision=plan["pageRecordRevision"])
    snapshot = ContentService(project).latest_snapshot(page_id)
    responses = _responses(project, page_id, draft=True, auto=True)
    responses[-3] = json.dumps({"text": _section_body(snapshot)
                                + " Our product can guarantee appointments."})
    transport = FakeChatTransport(responses)
    worker = TaskWorker(project.path, provider=FakeReaderProvider(delay=0), interval=0.02,
                        llm_transport_factory=lambda _profile: transport)
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("waiting_agent", "succeeded"))
        # Состояние оседает только пока воркер жив: остановка посреди
        # авторинга честно не оставляет self-check-записи.
        state = _settled_state(project, page_id, task["taskId"], service, transport)
    finally:
        worker.stop()
    # П3: quality never parks the task in waiting_user; it stops with artifacts.
    # Either the draft ships with a defect manifest, or there is no text yet
    # and the refusal carries the reason; both are honest, neither is silent.
    assert final["state"] in ("waiting_agent", "waiting_user")
    stages = [call[-1]["content"].split("\n", 1)[0] for call in transport.calls]
    assert "Stage: fact_check" not in stages
    assert "Stage: editor_review" not in stages
    assert state["selfCheck"]["state"] == "blocked", [
        (item.get("kind"), item.get("data")) for item in final.get("events") or []
    ][-6:] + [(final.get("phase"), final.get("result"))]
    assert state["readiness"]["goalCompleted"] is False
    # The law: a registered draft exists even when the review refuses to pass it.
    assert state["latest"]["draft"]["artifactVersionId"]

    resumed = FakeChatTransport([])
    result = AuthoringPipeline(project, service.get_task(task["taskId"]), transport=resumed).run()
    assert result["checks"]["result"] == "blocked"
    assert resumed.calls == []

    edited = ArtifactService(project).register(
        page_id, "draft", "draft.md", "# Changed draft\n\nNew text from the editor.",
        task_id=task["taskId"], commission="editor correction",
    )["artifact"]
    transport = FakeChatTransport([])
    with pytest.raises(AuthoringBlocked, match="draft.*changed"):
        AuthoringPipeline(project, service.get_task(task["taskId"]), transport=transport).run()
    assert transport.calls == []
    latest = ArtifactService(project).read_page(page_id, task_id=task["taskId"])["latest"]
    assert latest["draft"]["artifactVersionId"] == edited["artifactVersionId"]
