"""Public export must not present unchecked drafts as accepted articles."""

import zipfile

import pytest

from keyassort.content_artifacts import ArtifactService
from keyassort.content_export import ExportError, ExportService
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from test_content_artifacts import _register_map, _self_check
from test_content_export import _packed_page, _wait


@pytest.mark.parametrize("mode", ["full", "metadata"])
def test_stale_draft_is_not_exported(project, tmp_path, mode):
    page_id, task = _packed_page(project, "https://example.com/review-stale", goal="draft")
    ArtifactService(project).register(
        page_id,
        "draft",
        "draft.md",
        "# A newer draft\n\nUnreviewed text.",
        task_id=task["taskId"],
        commission="updated draft",
    )
    destination = tmp_path / f"{mode}.zip"
    receipt = ExportService(project).export_page(
        page_id, str(destination), mode=mode, task_id=task["taskId"]
    )
    assert receipt["manifest"]["selfCheck"]["state"] == "stale"
    assert receipt["manifest"]["selfCheck"]["current"] is False
    assert {item["kind"] for item in receipt["manifest"]["artifacts"]} == {"brief", "map"}
    with zipfile.ZipFile(destination) as archive:
        assert not any(name.startswith("artifacts/draft/") for name in archive.namelist())
        assert not any(name.startswith("artifacts/self_check/") for name in archive.namelist())


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_metadata_export_requires_the_review_body(project, tmp_path, damage):
    page_id, task = _packed_page(project, "https://example.com/review-body", goal="draft")
    artifacts = ArtifactService(project)
    state = artifacts.read_page(page_id, task_id=task["taskId"])
    review = state["selfCheck"]["current"]
    body = (artifacts.root / page_id / state["inputSnapshotId"] / "self_check"
            / review["artifactVersionId"] / review["file"])
    if damage == "missing":
        body.unlink()
    else:
        body.write_text("{}", encoding="utf-8")
    destination = tmp_path / "damaged-review.zip"
    with pytest.raises(ExportError):
        ExportService(project).export_page(
            page_id, str(destination), mode="metadata", task_id=task["taskId"]
        )
    assert not destination.exists()


@pytest.mark.parametrize("mode", ["full", "metadata"])
def test_taskless_export_includes_a_reviewed_draft_from_one_task(project, tmp_path, mode):
    page_id, task = _packed_page(project, "https://example.com/review-valid", goal="draft")
    destination = tmp_path / f"valid-{mode}.zip"
    receipt = ExportService(project).export_page(page_id, str(destination), mode=mode)
    assert receipt["manifest"]["taskId"] == task["taskId"]
    assert receipt["manifest"]["selfCheck"]["state"] == "passed"
    assert receipt["manifest"]["selfCheck"]["current"] is True
    assert {item["kind"] for item in receipt["manifest"]["artifacts"]} == {
        "brief", "map", "draft", "self_check"
    }
    with zipfile.ZipFile(destination) as archive:
        assert any(name.startswith("artifacts/draft/") for name in archive.namelist()) == (mode == "full")
        assert any(name.startswith("artifacts/self_check/") for name in archive.namelist()) == (mode == "full")


@pytest.mark.parametrize("mode", ["full", "metadata"])
def test_taskless_export_does_not_mix_a_brief_check_with_another_tasks_draft(
    project, tmp_path, mode
):
    page_id, first = _packed_page(project, "https://example.com/review-mixed", goal="draft")
    tasks = TaskService(project)
    prepared = tasks.prepare(page_id, provider="fake", goal="brief")
    plan = prepared["plan"]
    second = tasks.start(
        page_id, provider="fake", goal="brief",
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    worker = TaskWorker(project.path, provider=FakeReaderProvider(delay=0), interval=0.03)
    worker.start()
    try:
        second = _wait(tasks, second["taskId"], "waiting_agent")
    finally:
        worker.stop()
    artifacts = ArtifactService(project)
    map_version = _register_map(artifacts, project, page_id, second)["artifact"]
    brief = artifacts.register(
        page_id, "brief", "brief.md", "# Second task\n\nBody", task_id=second["taskId"]
    )["artifact"]
    _self_check(artifacts, page_id, second, [map_version["artifactVersionId"], brief["artifactVersionId"]])
    assert first["taskId"] != second["taskId"]

    destination = tmp_path / f"mixed-{mode}.zip"
    receipt = ExportService(project).export_page(page_id, str(destination), mode=mode)
    assert receipt["manifest"]["selfCheck"]["current"] is False
    assert receipt["manifest"]["selfCheck"]["state"] != "passed"
    assert not {"draft", "self_check"} & {item["kind"] for item in receipt["manifest"]["artifacts"]}
    with zipfile.ZipFile(destination) as archive:
        assert not any(name.startswith("artifacts/draft/") for name in archive.namelist())
        assert not any(name.startswith("artifacts/self_check/") for name in archive.namelist())


@pytest.mark.parametrize("mode", ["full", "metadata"])
def test_export_manifest_carries_the_defects_and_issues_of_the_check(project, tmp_path, mode):
    page_id, task = _packed_page(project, "https://example.com/review-defects", goal="draft")
    artifacts = ArtifactService(project)
    review = artifacts.read_page(page_id, task_id=task["taskId"])["selfCheck"]["current"]
    defects = [{"sectionId": "s5", "issue": "quote lists calendars, not double booking"}]
    issues = ["unsupported product promise: the product provides"]
    _self_check(
        artifacts, page_id, task, review["artifactVersionIds"], result="blocked",
        defects=defects, issues=issues,
    )
    destination = tmp_path / f"defects-{mode}.zip"
    receipt = ExportService(project).export_page(
        page_id, str(destination), mode=mode, task_id=task["taskId"]
    )
    assert receipt["manifest"]["selfCheck"]["state"] == "blocked"
    assert receipt["manifest"]["selfCheck"]["defects"] == defects
    assert receipt["manifest"]["selfCheck"]["issues"] == issues
