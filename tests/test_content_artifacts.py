"""Authoring artifacts: guarded registration and final task receipts."""

from __future__ import annotations

import json
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest

from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactError, ArtifactService
from keyassort.content_export import ExportService
from keyassort.content_sources import SourceStore
from keyassort.content_tasks import (
    FakeReaderProvider,
    TaskError,
    TaskService,
    TaskWorker,
)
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


def _page_with_candidates(project: KapProject, target: str) -> str:
    service = ContentService(project)
    page = service.create_page(title="Artifact page", target_url=target, language="en")
    service.assign_group(page["pageId"], _group(project, "agency"))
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
            _add_url(Path(project.path), f"https://artifact-{index}.example/"),
            index,
        )
    service.build_snapshot(page["pageId"], engine="google", depth=20, references=5)
    return str(page["pageId"])


def _wait(task_service: TaskService, task_id: str, state: str) -> dict:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = task_service.get_task(task_id)
        if task["state"] == state:
            return task
        time.sleep(0.03)
    raise AssertionError(f"task stayed {task_service.get_task(task_id)['state']}")


def test_shared_source_serves_both_pages_and_exports(
    project: KapProject, tmp_path: Path
) -> None:
    page_a = _page_with_candidates(project, "https://example.com/shared-a")
    page_b = _page_with_candidates(project, "https://example.com/shared-b")
    content = ContentService(project)
    snapshot_a = content.latest_snapshot(page_a)
    snapshot_b = content.latest_snapshot(page_b)
    project_id = content.read_registry()["projectId"]
    payload = {
        "status": "ok",
        "title": "Shared source",
        "text": "Same retained body",
        "raw_text": "Same raw response",
        "truncated": False,
        "contentType": "text/plain",
        "httpStatus": 200,
        "usage": None,
    }
    store = SourceStore(project.path)
    capture_a = store.save_capture(
        project_id=project_id,
        page_id=page_a,
        task_id="a" * 32,
        attempt_id="b" * 32,
        input_snapshot_id=snapshot_a["inputSnapshotId"],
        requested_url="https://common.example/reference",
        provider="fake",
        result=payload,
    )
    capture_b = store.save_capture(
        project_id=project_id,
        page_id=page_b,
        task_id="c" * 32,
        attempt_id="d" * 32,
        input_snapshot_id=snapshot_b["inputSnapshotId"],
        requested_url="https://common.example/reference",
        provider="fake",
        result=payload,
    )
    assert capture_a["sourceVersionId"] == capture_b["sourceVersionId"]
    assert capture_b["pageId"] == page_b
    assert store.get_meta(capture_a["sourceVersionId"])["pageId"] == page_a
    assert store.list_sources(page_id=page_b)["total"] == 1
    assert store.find_by_attempt("c" * 32, "d" * 32)["pageId"] == page_b

    artifacts = ArtifactService(project)
    state_a = artifacts.read_page(
        page_a, input_snapshot_id=snapshot_a["inputSnapshotId"]
    )
    state_b = artifacts.read_page(
        page_b, input_snapshot_id=snapshot_b["inputSnapshotId"]
    )
    source_id = capture_a["sourceVersionId"]
    assert state_a["pack"]["sourceVersionIds"] == [source_id]
    assert state_b["pack"]["sourceVersionIds"] == [source_id]

    export = ExportService(project)
    pack_a = tmp_path / "shared-a.zip"
    pack_b = tmp_path / "shared-b.zip"
    export.export_page(
        page_a,
        str(pack_a),
        input_snapshot_id=snapshot_a["inputSnapshotId"],
    )
    export.export_page(
        page_b,
        str(pack_b),
        input_snapshot_id=snapshot_b["inputSnapshotId"],
    )
    with zipfile.ZipFile(pack_b) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["pageId"] == page_b
        meta = json.loads(archive.read(f"sources/{source_id}/meta.json"))
        assert meta["pageId"] == page_b
        assert archive.read(f"sources/{source_id}/raw.txt") == b"Same raw response"
    with zipfile.ZipFile(pack_a) as archive:
        meta = json.loads(archive.read(f"sources/{source_id}/meta.json"))
        assert meta["pageId"] == page_a


def _capture_page(project: KapProject, target: str, *, goal: str = "brief") -> tuple:
    page_id = _page_with_candidates(project, target)
    service = TaskService(project)
    prepared = service.prepare(
        page_id,
        provider="fake",
        goal=goal,
        commission_draft=goal == "draft",
    )
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal=goal,
        commission_draft=goal == "draft",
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
    return page_id, waiting


def _map_payload(
    project: KapProject,
    page_id: str,
    task: dict,
    *,
    complete: bool = True,
    comparable: bool = True,
    language: str = "en",
    limitations: list[dict] | None = None,
) -> dict:
    snapshot = ContentService(project).latest_snapshot(page_id)
    source_ids = [
        item["sourceVersionId"] for item in task["captures"] if item["sourceVersionId"]
    ]
    return {
        "schemaVersion": 1,
        "pageId": page_id,
        "inputSnapshotId": snapshot["inputSnapshotId"],
        "reads": [
            {
                "sourceVersionId": source_id,
                "complete": complete,
                "blocks": ["Fake retained body"],
            }
            for source_id in source_ids
        ],
        "assessments": [
            {
                "sourceVersionId": source_id,
                "language": language,
                "comparable": comparable,
                "note": "operator observation",
            }
            for source_id in source_ids
        ],
        "queries": [
            {"phraseId": phrase_id, "disposition": "section:intro"}
            for phrase_id in snapshot["masterPhraseIds"]
        ],
        "limitations": limitations or [],
    }


def _register_map(
    artifacts: ArtifactService, project: KapProject, page_id: str, task: dict, **kwargs
) -> dict:
    payload = _map_payload(project, page_id, task, **kwargs)
    return artifacts.register(
        page_id,
        "map",
        "map.json",
        json.dumps(payload),
        task_id=task["taskId"],
    )


def _self_check(
    artifacts: ArtifactService,
    page_id: str,
    task: dict,
    artifact_ids: list[str],
    *,
    result: str = "passed",
    defects: list | None = None,
) -> dict:
    payload = {
        "schemaVersion": 1,
        "pageId": page_id,
        "inputSnapshotId": task["plan"]["inputSnapshotId"],
        "result": result,
        "artifactVersionIds": artifact_ids,
        "note": "author self-check against these versions",
    }
    if defects:
        payload["defects"] = defects
    return artifacts.register(
        page_id,
        "self_check",
        "self-check.json",
        json.dumps(payload),
        task_id=task["taskId"],
    )


def test_brief_goal_waits_for_authoring_and_rejects_draft(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/brief-page")
    assert task["goal"] == "brief"
    assert task["state"] == "waiting_agent"
    assert task["result"]["goalCompleted"] is False
    assert task["progress"]["captured"] == 5
    artifacts = ArtifactService(project)
    with pytest.raises(ArtifactError, match="commissioned draft"):
        artifacts.register(
            page_id,
            "draft",
            "draft.md",
            "# Draft\n\nText",
            task_id=task["taskId"],
            commission="please",
        )
    assert (
        artifacts.read_page(page_id, task_id=task["taskId"])["latest"]["draft"] is None
    )


def test_brief_requires_reading_map_and_self_check(
    project: KapProject,
) -> None:
    page_id, task = _capture_page(project, "https://example.com/brief-flow")
    artifacts = ArtifactService(project)
    with pytest.raises(ArtifactError, match="map.json checkpoint"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    incomplete = _register_map(artifacts, project, page_id, task, complete=False)
    with pytest.raises(ArtifactError, match="complete reading checkpoint"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    _register_map(artifacts, project, page_id, task)
    brief = artifacts.register(
        page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
    )
    map_id = incomplete["artifact"]["artifactVersionId"]
    current_map = brief["page"]["latest"]["map"]["artifactVersionId"]
    assert current_map != map_id
    with pytest.raises(ArtifactError, match="current artifact versions"):
        _self_check(
            artifacts, page_id, task, [map_id, brief["artifact"]["artifactVersionId"]]
        )
    blocked = _self_check(
        artifacts,
        page_id,
        task,
        [current_map, brief["artifact"]["artifactVersionId"]],
        result="blocked",
    )
    assert blocked["task"]["state"] == "waiting_agent"
    assert blocked["page"]["selfCheck"]["state"] == "blocked"
    passed = _self_check(
        artifacts,
        page_id,
        task,
        [current_map, brief["artifact"]["artifactVersionId"]],
    )
    assert passed["task"]["state"] == "succeeded"
    assert passed["task"]["result"]["goalCompleted"] is True
    assert passed["page"]["readiness"]["goalCompleted"] is True
    assert len(passed["task"]["result"]["artifacts"]) == 2
    assert passed["task"]["result"]["selfCheckId"]
    assert passed["task"]["result"]["artifacts"] == sorted(
        [current_map, brief["artifact"]["artifactVersionId"]]
    )


def test_transport_shortfall_needs_a_second_reason(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/transport-limit")
    task_path = (
        Path(str(project.path) + ".content") / "tasks" / f"{task['taskId']}.json"
    )
    record = json.loads(task_path.read_text(encoding="utf-8"))
    record["attempts"] = record["attempts"][:-1]
    task_path.write_text(json.dumps(record), encoding="utf-8")
    trimmed = TaskService(project).get_task(task["taskId"])
    assert len(trimmed["captures"]) == 4
    assert trimmed["progress"]["selected"] == 5

    artifacts = ArtifactService(project)
    _register_map(artifacts, project, page_id, trimmed)
    with pytest.raises(ArtifactError, match="language limitation"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    _register_map(
        artifacts,
        project,
        page_id,
        trimmed,
        limitations=[{"kind": "language", "reason": "one target-language body"}],
    )
    with pytest.raises(ArtifactError, match="comparability limitation"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    _register_map(
        artifacts,
        project,
        page_id,
        trimmed,
        limitations=[
            {"kind": "language", "reason": "one target-language body"},
            {"kind": "comparability", "reason": "one comparable body"},
        ],
    )
    with pytest.raises(ArtifactError, match="transport limitation"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    _register_map(
        artifacts,
        project,
        page_id,
        trimmed,
        limitations=[
            {"kind": "language", "reason": "one target-language body"},
            {"kind": "comparability", "reason": "one comparable body"},
            {"kind": "transport", "reason": "one URL was not captured"},
        ],
    )
    brief = artifacts.register(
        page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
    )
    assert brief["page"]["readiness"]["brief"] is True
    after = json.loads(task_path.read_text(encoding="utf-8"))
    assert len(after["attempts"]) == 4


def test_new_brief_version_invalidates_old_self_check(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/brief-version")
    artifacts = ArtifactService(project)
    _register_map(artifacts, project, page_id, task)
    first = artifacts.register(
        page_id, "brief", "brief.md", "# First\n\nBody", task_id=task["taskId"]
    )
    _self_check(
        artifacts,
        page_id,
        task,
        [
            first["page"]["latest"]["map"]["artifactVersionId"],
            first["artifact"]["artifactVersionId"],
        ],
    )
    second = artifacts.register(
        page_id, "brief", "brief.md", "# Second\n\nBody", task_id=task["taskId"]
    )
    state = second["page"]
    assert (
        state["latest"]["brief"]["artifactVersionId"]
        != first["artifact"]["artifactVersionId"]
    )
    assert state["selfCheck"]["state"] == "stale"
    assert state["readiness"]["selfCheckPassed"] is False
    updated = _self_check(
        artifacts,
        page_id,
        task,
        [
            state["latest"]["map"]["artifactVersionId"],
            state["latest"]["brief"]["artifactVersionId"],
        ],
    )
    assert updated["task"]["state"] == "succeeded"
    assert updated["page"]["selfCheck"]["state"] == "passed"
    assert updated["page"]["readiness"]["selfCheckPassed"] is True


def test_language_shortfall_needs_its_own_limitation(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/language-limit")
    artifacts = ArtifactService(project)
    _register_map(artifacts, project, page_id, task, comparable=False, language="de")
    with pytest.raises(ArtifactError, match="language limitation"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    _register_map(
        artifacts,
        project,
        page_id,
        task,
        comparable=False,
        language="de",
        limitations=[{"kind": "language", "reason": "only one German body"}],
    )
    with pytest.raises(ArtifactError, match="comparability limitation"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
        )
    _register_map(
        artifacts,
        project,
        page_id,
        task,
        comparable=False,
        language="de",
        limitations=[
            {"kind": "language", "reason": "only one German body"},
            {"kind": "comparability", "reason": "only one comparable body"},
            {"kind": "transport", "reason": "two hosts refused the reader"},
        ],
    )
    brief = artifacts.register(
        page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
    )
    assert brief["page"]["readiness"]["brief"] is True


def test_brief_rejects_a_block_that_does_not_resolve(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/block-ref")
    artifacts = ArtifactService(project)
    payload = _map_payload(project, page_id, task)
    payload["reads"][0]["blocks"] = ["text that is absent from the retained body"]
    artifacts.register(
        page_id,
        "map",
        "map.json",
        json.dumps(payload),
        task_id=task["taskId"],
    )
    with pytest.raises(ArtifactError, match="does not resolve"):
        artifacts.register(
            page_id, "brief", "brief.md", "# Brief\\n\\nBody", task_id=task["taskId"]
        )


def test_empty_foreign_and_wrong_page_are_rejected(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/foreign")
    artifacts = ArtifactService(project)
    map_payload = _map_payload(project, page_id, task)
    with pytest.raises(ArtifactError, match="empty"):
        artifacts.register(page_id, "map", "map.json", "", task_id=task["taskId"])
    wrong_page = dict(map_payload)
    wrong_page["pageId"] = "f" * 32
    with pytest.raises(ArtifactError, match="another page"):
        artifacts.register(
            page_id,
            "map",
            "map.json",
            json.dumps(wrong_page),
            task_id=task["taskId"],
        )
    missing_source = dict(map_payload)
    missing_source["reads"] = [
        {"sourceVersionId": "a" * 32, "complete": True, "blocks": ["b"]}
    ]
    with pytest.raises(ArtifactError, match="unknown source"):
        artifacts.register(
            page_id,
            "map",
            "map.json",
            json.dumps(missing_source),
            task_id=task["taskId"],
        )
    with pytest.raises(ArtifactError, match="not valid UTF-8"):
        artifacts.register(
            page_id,
            "map",
            "map.json",
            b"\xff\xfe",
            task_id=task["taskId"],
        )


def test_draft_goal_completes_only_with_commission(project: KapProject) -> None:
    page_id, task = _capture_page(
        project, "https://example.com/draft-page", goal="draft"
    )
    assert task["plan"]["commissionDraft"] is True
    artifacts = ArtifactService(project)
    prepared = TaskService(project).prepare(
        page_id, provider="fake", goal="draft", commission_draft=False
    )
    assert prepared["canStart"] is False
    assert "commission" in prepared["blockedReason"]
    map_meta = _register_map(artifacts, project, page_id, task)
    brief = artifacts.register(
        page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
    )
    with pytest.raises(ArtifactError, match="commission reason"):
        artifacts.register(
            page_id,
            "draft",
            "draft.md",
            "# Draft\n\nText",
            task_id=task["taskId"],
        )
    draft = artifacts.register(
        page_id,
        "draft",
        "draft.md",
        "# Draft\n\nText",
        task_id=task["taskId"],
        commission="production article order 42",
    )
    passed = _self_check(
        artifacts,
        page_id,
        task,
        [
            map_meta["artifact"]["artifactVersionId"],
            brief["artifact"]["artifactVersionId"],
            draft["artifact"]["artifactVersionId"],
        ],
    )
    assert passed["task"]["state"] == "succeeded"
    assert passed["task"]["result"]["goal"] == "draft"
    assert passed["page"]["readiness"]["goalCompleted"] is True
    assert len(passed["task"]["result"]["artifacts"]) == 3


def test_late_artifact_stays_bound_to_old_snapshot(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/stale-binding")
    old_snapshot = task["plan"]["inputSnapshotId"]
    artifacts = ArtifactService(project)
    map_meta = _register_map(artifacts, project, page_id, task)
    phrase_id = int(
        project.connection.execute(
            "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND PhraseID > 0 "
            "ORDER BY id LIMIT 1"
        ).fetchone()[0]
    )
    _add_hit(
        Path(project.path),
        phrase_id,
        _add_url(Path(project.path), "https://late.example/"),
        1,
    )
    content = ContentService(project)
    content.build_snapshot(page_id, engine="google", depth=20, references=5)
    brief = artifacts.register(
        page_id,
        "brief",
        "brief.md",
        "# Old binding\n\nBody",
        input_snapshot_id=old_snapshot,
        task_id=task["taskId"],
    )
    assert brief["page"]["inputSnapshotId"] == old_snapshot
    assert brief["page"]["latest"]["brief"] is not None
    current = artifacts.read_page(page_id)
    assert current["inputSnapshotId"] != old_snapshot
    assert current["latest"]["brief"] is None
    assert current["versions"]["map"] == []
    assert map_meta["artifact"]["inputSnapshotId"] == old_snapshot


def test_artifact_http_boundary(project: KapProject, tmp_path: Path) -> None:
    from _web_client import WriteClient as TestClient

    from keyassort.web.app import create_app

    page_id = _page_with_candidates(project, "https://example.com/artifact-api")
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(project.path, settings_db=settings)
    with TestClient(app) as client:
        prepared = client.post(
            "/api/content/tasks/prepare",
            data={"page_id": page_id, "goal": "brief", "provider": "fake"},
        ).json()
        assert prepared["canStart"] is True, prepared
        assert prepared["capabilities"]["executor"] == "manual-registration"
        started = client.post(
            "/api/content/tasks",
            data={
                "page_id": page_id,
                "goal": "brief",
                "provider": "fake",
                "plan_digest": prepared["plan"]["planDigest"],
                "input_snapshot_id": prepared["plan"]["inputSnapshotId"],
                "page_record_revision": prepared["plan"]["pageRecordRevision"],
            },
        ).json()
        deadline = time.monotonic() + 8
        task = {}
        while time.monotonic() < deadline:
            task = client.get("/api/content/tasks").json()
            task = next(
                item for item in task["tasks"] if item["taskId"] == started["taskId"]
            )
            if task["state"] == "waiting_agent":
                break
            time.sleep(0.05)
        assert task["state"] == "waiting_agent", task
        snapshot = client.get(f"/api/content/pages/{page_id}/snapshot").json()
        source_ids = [
            item["sourceVersionId"]
            for item in task["captures"]
            if item["sourceVersionId"]
        ]
        map_payload = {
            "schemaVersion": 1,
            "pageId": page_id,
            "inputSnapshotId": snapshot["inputSnapshotId"],
            "reads": [
                {
                    "sourceVersionId": source_id,
                    "complete": True,
                    "blocks": ["Fake retained body"],
                }
                for source_id in source_ids
            ],
            "assessments": [
                {
                    "sourceVersionId": source_id,
                    "language": "en",
                    "comparable": True,
                }
                for source_id in source_ids
            ],
            "queries": [
                {"phraseId": phrase_id, "disposition": "section:intro"}
                for phrase_id in snapshot["masterPhraseIds"]
            ],
            "limitations": [],
        }
        mapped = client.post(
            f"/api/content/pages/{page_id}/artifacts",
            data={
                "kind": "map",
                "filename": "map.json",
                "content": json.dumps(map_payload),
                "task_id": task["taskId"],
            },
        )
        assert mapped.status_code == 200, mapped.text
        brief = client.post(
            f"/api/content/pages/{page_id}/artifacts",
            data={
                "kind": "brief",
                "filename": "brief.md",
                "content": "# Brief\n\nBody",
                "task_id": task["taskId"],
            },
        )
        assert brief.status_code == 200, brief.text
        state = client.get(
            f"/api/content/pages/{page_id}/artifacts",
            params={"task_id": task["taskId"]},
        ).json()
        assert state["readiness"]["brief"] is True
        body = client.get(
            f"/api/content/artifacts/{brief.json()['artifact']['artifactVersionId']}"
        ).json()
        assert body["content"].startswith("# Brief")
        check_payload = {
            "schemaVersion": 1,
            "pageId": page_id,
            "inputSnapshotId": snapshot["inputSnapshotId"],
            "result": "passed",
            "artifactVersionIds": [
                state["latest"]["map"]["artifactVersionId"],
                state["latest"]["brief"]["artifactVersionId"],
            ],
            "note": "self-check passed",
        }
        checked = client.post(
            f"/api/content/pages/{page_id}/artifacts",
            data={
                "kind": "self_check",
                "filename": "self-check.json",
                "content": json.dumps(check_payload),
                "task_id": task["taskId"],
            },
        )
        assert checked.status_code == 200, checked.text
        assert checked.json()["task"]["state"] == "succeeded"
        assert checked.json()["task"]["result"]["goalCompleted"] is True


def test_wrong_task_cannot_finish_authoring(project: KapProject) -> None:
    page_id, task = _capture_page(project, "https://example.com/wrong-task")
    artifacts = ArtifactService(project)
    map_meta = _register_map(artifacts, project, page_id, task)
    brief = artifacts.register(
        page_id, "brief", "brief.md", "# Brief\n\nBody", task_id=task["taskId"]
    )
    check = _self_check(
        artifacts,
        page_id,
        task,
        [
            map_meta["artifact"]["artifactVersionId"],
            brief["artifact"]["artifactVersionId"],
        ],
    )
    with pytest.raises(TaskError, match="another receipt"):
        TaskService(project).complete_authoring(
            check["task"]["taskId"], ["a" * 32, "b" * 32], "c" * 32
        )
