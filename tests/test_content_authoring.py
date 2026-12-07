"""Autonomous reading -> map/brief -> commissioned sections -> self-check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_authoring import AuthoringError, AuthoringPipeline
from keyassort.content_llm import FakeChatTransport
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from keyassort.kap import KapProject
from test_content_tasks import _page_with_candidates, _wait


def _start(project: KapProject, page_id: str, goal: str) -> dict:
    service = TaskService(project)
    prepared = service.prepare(
        page_id,
        provider="fake",
        goal=goal,
        commission_draft=goal == "draft",
    )
    plan = prepared["plan"]
    return service.start(
        page_id,
        provider="fake",
        goal=goal,
        commission_draft=goal == "draft",
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )


def _capture(project: KapProject, page_id: str, goal: str = "brief") -> dict:
    task = _start(project, page_id, goal)
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.02
    )
    worker.start()
    try:
        return _wait(TaskService(project), task["taskId"], ("waiting_agent",))
    finally:
        worker.stop()


def _reading(quote: str = "Fake retained body") -> str:
    return json.dumps(
        {
            "accepted": True,
            "assessment": {
                "language": "en",
                "comparable": True,
                "relevance": "high",
                "bodyStatus": "complete",
                "usefulness": "useful",
                "materialType": "guide",
                "dependency": "independent",
            },
            "evidence": [
                {
                    "quote": quote,
                    "claimType": "source_claim",
                    "note": "test",
                }
            ],
            "notes": "read",
        }
    )


def _outline(snapshot: dict) -> str:
    row = (snapshot.get("rows") or [{}])[0]
    key = str(row.get("text") or row.get("masterText") or "phrase")
    phrase_ids = [
        int(value)
        for value in snapshot.get("masterPhraseIds") or []
    ] or [int(row.get("phraseId"))]
    return json.dumps(
        {
            "intent": "explain the topic",
            "format": "guide",
            "h1": "Test article",
            "sections": [
                {
                    "sectionId": "s1",
                    "heading": "First section",
                    "level": 2,
                    "keys": [key],
                    "intent": "answer the main query",
                    "evidenceIds": ["e1"],
                    "targetWords": 300,
                }
            ],
            "queries": [
                {
                    "phraseId": phrase_id,
                    "disposition": "section:s1",
                    "reason": "primary intent",
                }
                for phrase_id in phrase_ids
            ],
            "limitations": [],
            "exclusions": [],
        }
    )


def _responses(project: KapProject, page_id: str, *, draft: bool = False) -> list[str]:
    snapshot = ContentService(project).latest_snapshot(page_id)
    values = [_reading() for _ in range(5)]
    values.append(_outline(snapshot))
    if draft:
        values.append(json.dumps({"text": "Section body from evidence."}))
    values.append(
        json.dumps(
            {
                "result": "passed",
                "note": "checked",
                "issues": [],
            }
        )
    )
    return values


def test_worker_runs_autonomous_brief_with_injected_transport(
    project: KapProject, monkeypatch
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/auto-worker")
    service = TaskService(project)
    profile = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "timeout_seconds": 10,
        "max_output_tokens": 1200,
    }
    prepared = service.prepare(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=5000,
    )
    assert prepared["canStart"] is True, prepared
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=5000,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    transport = FakeChatTransport(_responses(project, page_id))
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", final
    assert final["result"]["goalCompleted"] is True
    state = ArtifactService(project).read_page(
        page_id,
        input_snapshot_id=plan["inputSnapshotId"],
        task_id=task["taskId"],
    )
    assert state["readiness"]["brief"] is True
    assert state["latest"]["draft"] is None


def test_restart_marks_inflight_authoring_unknown_without_replay(
    project: KapProject, monkeypatch
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/auto-restart")
    service = TaskService(project)
    profile = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
    }
    prepared = service.prepare(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=5000,
    )
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=5000,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    path = (
        Path(str(project.path) + ".content")
        / "tasks"
        / f"{task['taskId']}.json"
    )
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(
        {
            "state": "waiting_agent",
            "phase": "authoring",
            "authoringWorkerId": "dead-worker",
        }
    )
    path.write_text(json.dumps(record), encoding="utf-8")

    def no_calls(_profile):
        raise AssertionError("restart must not send an LLM request")

    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=no_calls,
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("waiting_user",))
    finally:
        worker.stop()
    assert final["failureKind"] == "unknown_delivery", final


def test_brief_pipeline_registers_real_map_brief_and_self_check(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-brief")
    task = _capture(project, page_id, "brief")
    assert len(task["attempts"]) == 5, task
    transport = FakeChatTransport(_responses(project, page_id))
    pipeline = AuthoringPipeline(project, task, transport=transport)
    assert len(pipeline.source_ids) == 5, pipeline.source_ids
    result = pipeline.run()
    assert result["draft"] is None
    assert result["checks"]["result"] == "passed"
    state = pipeline.artifacts.read_page(
        page_id,
        input_snapshot_id=task["plan"]["inputSnapshotId"],
        task_id=task["taskId"],
    )
    assert state["readiness"]["brief"] is True
    assert state["latest"]["map"] is not None
    assert state["latest"]["draft"] is None
    final = TaskService(project).get_task(task["taskId"])
    assert final["state"] == "succeeded"
    assert len(transport.calls) == 7  # five chunks, outline, self-check


def test_draft_pipeline_starts_sections_without_brief_approval(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-draft")
    task = _capture(project, page_id, "draft")
    transport = FakeChatTransport(_responses(project, page_id, draft=True))
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["draft"] is not None
    assert result["checks"]["result"] == "passed"
    state = pipeline.artifacts.read_page(
        page_id,
        input_snapshot_id=task["plan"]["inputSnapshotId"],
        task_id=task["taskId"],
    )
    assert state["readiness"]["draft"] is True
    assert state["latest"]["draft"] is not None
    assert TaskService(project).get_task(task["taskId"])["state"] == "succeeded"


def test_partial_reading_never_registers_a_brief(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-partial")
    task = _capture(project, page_id, "brief")
    transport = FakeChatTransport([_reading()])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    with pytest.raises(Exception):
        pipeline.run()
    state = pipeline.artifacts.read_page(
        page_id,
        input_snapshot_id=task["plan"]["inputSnapshotId"],
        task_id=task["taskId"],
    )
    assert state["readiness"]["brief"] is False
    assert state["latest"]["brief"] is None


def test_foreign_evidence_quote_is_rejected(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-bad")
    task = _capture(project, page_id, "brief")
    values = [_reading(quote="not in the retained body") for _ in range(5)]
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    with pytest.raises(AuthoringError, match="does not resolve"):
        pipeline.read_all()
    assert not pipeline.path.exists() or not (
        pipeline.state.get("checkpoints", {}).get(
            next(iter(pipeline.state.get("checkpoints", {})), ""), {}
        )
    ).get("complete")


def test_section_checkpoint_prevents_repeating_accepted_sections(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-resume")
    task = _capture(project, page_id, "draft")
    transport = FakeChatTransport(_responses(project, page_id, draft=True))
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    draft = pipeline.sections()
    calls_after_first = len(transport.calls)
    again = pipeline.sections()
    assert again == draft
    assert len(transport.calls) == calls_after_first
