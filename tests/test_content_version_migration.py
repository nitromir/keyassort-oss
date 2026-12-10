"""A version change is approved on the existing task, not a new plan."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keyassort.content_tasks import TaskError, TaskService
from test_content_authoring import _capture
from test_content_tasks import _page_with_candidates


def _blocked(project, digest: str = "c" * 32) -> tuple[str, Path]:
    page_id = _page_with_candidates(project, f"https://example.com/migrate-{digest[:6]}")
    task = _capture(project, page_id, "brief")
    path = (
        Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json"
    )
    record = json.loads(path.read_text(encoding="utf-8"))
    record["state"] = "waiting_user"
    record["phase"] = "authoring"
    record["failureKind"] = "version_mismatch"
    record["failureReason"] = "version compatibility needs an approved recompute"
    record["authoringVersionChange"] = {
        "digest": digest,
        "requiresRecompute": ["reading", "evidence", "ranking", "draft", "review"],
        "reusable": [],
        "reason": "reading contract or source bodies changed",
    }
    record["jobRevision"] = int(record.get("jobRevision") or 0) + 1
    path.write_text(json.dumps(record), encoding="utf-8")
    return task["taskId"], path


def test_the_summary_offers_the_approval_action(project) -> None:
    task_id, _path = _blocked(project)
    summary = TaskService(project).get_task(task_id)
    approval = summary["authoringVersionApproval"]
    assert approval["available"] is True
    assert approval["action"] == "approve_version"
    assert approval["digest"] == "c" * 32
    assert "reading" in approval["requiresRecompute"]


def test_approval_resumes_the_same_task_and_binds_the_digest(project) -> None:
    task_id, path = _blocked(project)
    service = TaskService(project)
    revision = service.get_task(task_id)["jobRevision"]
    resumed = service.recover(
        task_id, "approve_version", version_digest="c" * 32,
        expected_job_revision=revision,
    )
    assert resumed["taskId"] == task_id
    assert resumed["state"] == "waiting_agent"
    assert resumed["failureKind"] is None
    assert resumed["authoringVersionApproval"] is None
    assert resumed["authoringVersionApproved"]["digest"] == "c" * 32
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["plan"]["versionApproval"] == "c" * 32
    # The same page keeps exactly this task: no second plan is created.
    tasks = [item for item in service.list_tasks()["tasks"] if item["pageId"] == resumed["pageId"]]
    assert [item["taskId"] for item in tasks] == [task_id]


def test_approval_recomputes_the_plan_digest_it_changed(project) -> None:
    task_id, path = _blocked(project)
    service = TaskService(project)
    before = json.loads(path.read_text(encoding="utf-8"))
    resumed = service.recover(task_id, "approve_version", version_digest="c" * 32)
    record = json.loads(path.read_text(encoding="utf-8"))
    # prepare() hashes the plan inputs including the approval, so the stored
    # digest must describe the approved plan rather than the earlier one.
    assert record["planDigest"] != before["planDigest"]
    assert record["plan"]["planDigest"] == record["planDigest"]
    assert resumed["taskId"] == task_id

def test_a_stale_or_missing_digest_is_refused_without_changes(project) -> None:
    task_id, path = _blocked(project)
    service = TaskService(project)
    before = path.read_text(encoding="utf-8")
    with pytest.raises(TaskError, match="does not match"):
        service.recover(task_id, "approve_version", version_digest="d" * 32)
    with pytest.raises(TaskError, match="needs the reported digest"):
        service.recover(task_id, "approve_version")
    assert path.read_text(encoding="utf-8") == before


def test_a_task_without_a_version_change_cannot_be_approved(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/migrate-none")
    task = _capture(project, page_id, "brief")
    service = TaskService(project)
    path = Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["state"] = "waiting_user"
    path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(TaskError, match="no pending version change"):
        service.recover(task["taskId"], "approve_version", version_digest="c" * 32)


def test_revision_guard_still_applies_to_approval(project) -> None:
    task_id, _path = _blocked(project)
    service = TaskService(project)
    revision = service.get_task(task_id)["jobRevision"]
    with pytest.raises(TaskError, match="task changed"):
        service.recover(
            task_id, "approve_version", version_digest="c" * 32,
            expected_job_revision=revision - 1,
        )