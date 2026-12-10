"""A pending version change blocks before any paid call and is approvable."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keyassort.content_authoring import (
    STAGE_VERSIONS,
    AuthoringPipeline,
    AuthoringVersionMismatch,
)
from keyassort.content_llm import FakeChatTransport
from keyassort.content_tasks import TaskService
from test_content_authoring import _capture, _reading
from test_content_tasks import _page_with_candidates


def _task(project, page_id: str) -> dict:
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    return task


def test_a_version_change_blocks_before_the_first_paid_call(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/version-block")
    task = _task(project, page_id)
    transport = FakeChatTransport([_reading()] * 5)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    # A recorded change with an unproven reading contract forces a decision.
    pipeline.state["versionChange"] = {
        "previousPromptVersion": "content-authoring-6",
        "previousStageVersions": {"reading": "old-reading"},
    }
    with pytest.raises(AuthoringVersionMismatch) as caught:
        pipeline.read_all()
    assert transport.calls == []  # nothing was sent
    assert set(caught.value.report["requiresRecompute"]) >= {"reading", "draft"}
    assert caught.value.report["reusable"] == []
    assert caught.value.report["digest"]


def test_a_proven_reading_is_reused_and_only_later_stages_are_listed(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/version-reuse")
    task = _task(project, page_id)
    first = AuthoringPipeline(
        project, task, transport=FakeChatTransport([_reading()] * 5)
    )
    first.read_all()
    recorded = dict(first.state["checkpoints"])
    assert recorded
    again = AuthoringPipeline(
        project, task, transport=FakeChatTransport([_reading()] * 5)
    )
    again.state["versionChange"] = {
        "previousPromptVersion": "content-authoring-6",
        "previousStageVersions": {"reading": STAGE_VERSIONS["reading"]},
    }
    with pytest.raises(AuthoringVersionMismatch) as caught:
        again.read_all()
    report = caught.value.report
    assert report["readingCompatible"] is True
    assert report["reusable"] == ["reading"]
    assert "reading" not in report["requiresRecompute"]
    assert again.transport.calls == []


def test_prepare_carries_the_approved_digest_into_the_plan(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/version-approve")
    service = TaskService(project)
    profile = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
    }
    plain = service.prepare(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=1000,
    )
    assert "versionApproval" not in plain["plan"]
    approved = service.prepare(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=1000,
        version_approval="a" * 32,
    )
    assert approved["plan"]["versionApproval"] == "a" * 32
    assert approved["plan"]["planDigest"] != plain["plan"]["planDigest"]
    # The digest the caller confirms binds the approval: a stale one is refused.
    with pytest.raises(Exception, match="changed"):
        service.start(
            page_id,
            provider="fake",
            goal="brief",
            execution_mode="auto",
            llm_profile=profile,
            max_total_tokens=1000,
            version_approval="a" * 32,
            expected_plan_digest=plain["plan"]["planDigest"],
            expected_input_snapshot_id=plain["plan"]["inputSnapshotId"],
            expected_page_record_revision=plain["plan"]["pageRecordRevision"],
        )


def test_the_summary_exposes_the_pending_version_change(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/version-summary")
    task = _task(project, page_id)
    path = Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["failureKind"] = "version_mismatch"
    record["authoringVersionChange"] = {
        "digest": "b" * 32,
        "requiresRecompute": ["ranking", "draft"],
        "reusable": ["reading"],
        "reason": "ranking changed",
    }
    path.write_text(json.dumps(record), encoding="utf-8")
    summary = TaskService(project).get_task(task["taskId"])
    change = summary["authoringVersionChange"]
    assert change["digest"] == "b" * 32
    assert change["requiresRecompute"] == ["ranking", "draft"]
    assert summary["failureKind"] == "version_mismatch"
