"""Autonomous reading -> map/brief -> commissioned sections -> self-check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_authoring import (
    AuthoringBlocked,
    AuthoringError,
    AuthoringPipeline,
    _aggregate_assessment,
    _reading_assessment,
)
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
    rows = snapshot.get("rows") or [{}]
    row = rows[0]
    key = str(row.get("text") or row.get("masterText") or "phrase")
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
                    "rowId": int(item.get("rowId") or 0),
                    "tabId": int(item.get("tabId") or 0),
                    "phraseId": int(item.get("phraseId") or 0),
                    "disposition": "section:s1",
                    "reason": "primary intent",
                }
                for item in rows
            ],
            "limitations": [],
            "exclusions": [],
        }
    )


def _section_body(snapshot: dict) -> str:
    """A section body that passes the server-side structure checks."""
    row = (snapshot.get("rows") or [{}])[0]
    key = str(row.get("text") or row.get("masterText") or "phrase")
    return (
        f"The direct answer is that {key} works this way in practice. "
        "This section explains the detail in plain prose and stays inside the "
        "stated boundary, with no invented numbers."
    )


def _responses(project: KapProject, page_id: str, *, draft: bool = False) -> list[str]:
    snapshot = ContentService(project).latest_snapshot(page_id)
    values = [_reading() for _ in range(5)]
    values.append(_outline(snapshot))
    if draft:
        values.append(json.dumps({"text": _section_body(snapshot)}))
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
        max_total_tokens=200000,
    )
    assert prepared["canStart"] is True, prepared
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=200000,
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
        max_total_tokens=200000,
    )
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=200000,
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


def test_truncated_source_is_blocked_not_complete(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-trunc")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(
        project, task, transport=FakeChatTransport(_responses(project, page_id))
    )
    source_id = pipeline.source_ids[0]
    meta_path = pipeline.sources.root / source_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["truncated"] = True
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(AuthoringBlocked):
        pipeline.read_all()
    assert pipeline.state["checkpoints"] == {}


def test_empty_source_body_is_blocked(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-empty")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    source_id = pipeline.source_ids[0]
    (pipeline.sources.root / source_id / "clean.md").write_text("", encoding="utf-8")
    with pytest.raises(AuthoringBlocked):
        pipeline.read_all()


def test_reading_assessment_requires_values() -> None:
    good = {
        "language": "en",
        "comparable": True,
        "relevance": "high",
        "bodyStatus": "complete",
        "usefulness": "u",
        "materialType": "guide",
        "dependency": "independent",
    }
    assert _reading_assessment(good)["relevance"] == "high"
    for bad in (
        {**good, "language": ""},
        {**good, "relevance": "sometimes"},
        {**good, "bodyStatus": "maybe"},
        {**good, "usefulness": "  "},
    ):
        with pytest.raises(AuthoringError):
            _reading_assessment(bad)


def test_assessment_aggregate_uses_worst_status_and_all_comparable() -> None:
    base = {
        "language": "en",
        "comparable": True,
        "relevance": "high",
        "bodyStatus": "complete",
        "usefulness": "u",
        "materialType": "guide",
        "dependency": "independent",
    }
    aggregate = _aggregate_assessment(
        {
            0: base,
            1: {**base, "bodyStatus": "shell", "comparable": False, "relevance": "low"},
        }
    )
    assert aggregate["bodyStatus"] == "shell"
    assert aggregate["comparable"] is False
    assert aggregate["relevance"] == "low"
    assert aggregate["chunkCount"] == 2


def test_outline_key_must_live_inside_one_row(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-bigram")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.snapshot = {
        "rows": [
            {"rowId": 10, "phraseId": 1, "tabId": 1, "text": "alpha beta"},
            {"rowId": 11, "phraseId": 2, "tabId": 1, "text": "gamma delta"},
        ],
        "masterPhraseIds": [1, 2],
    }
    payload = {
        "h1": "H",
        "sections": [
            {
                "sectionId": "s1",
                "heading": "H2",
                "level": 2,
                "keys": ["beta gamma"],
                "targetWords": 100,
                "evidenceIds": [],
            }
        ],
        "queries": [
            {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
            {"rowId": 11, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
        ],
    }
    with pytest.raises(AuthoringError, match="one real query row"):
        pipeline._validate_outline(payload)


def _row_scope_pipeline(project: KapProject) -> AuthoringPipeline:
    """KA-AUTO-05: two rows share master phraseId 1 but carry distinct text."""
    page_id = _page_with_candidates(project, "https://example.com/auto-rows")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.snapshot = {
        "rows": [
            {"rowId": 10, "phraseId": 1, "tabId": 1, "text": "alpha beta"},
            {"rowId": 11, "phraseId": 1, "tabId": 1, "text": "alpha gamma"},
            {"rowId": 12, "phraseId": 2, "tabId": 1, "text": "delta epsilon"},
        ],
        "masterPhraseIds": [1, 2],
    }
    return pipeline


def _row_scope_outline(queries: list[dict]) -> dict:
    return {
        "h1": "H",
        "sections": [
            {
                "sectionId": "s1",
                "heading": "H2",
                "level": 2,
                "keys": ["alpha beta"],
                "targetWords": 100,
                "evidenceIds": [],
            }
        ],
        "queries": queries,
    }


def _all_rows() -> list[dict]:
    return [
        {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
        {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
        {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
    ]


def test_outline_disposes_every_row_by_qualified_id(project: KapProject) -> None:
    """KA-AUTO-05: покрытие доказывается по rowId, а не по общему master phraseId."""
    pipeline = _row_scope_pipeline(project)
    payload = _row_scope_outline(_all_rows())
    pipeline._validate_outline(payload)
    assert sorted(item["rowId"] for item in payload["queries"]) == [10, 11, 12]


def test_outline_rejects_master_only_coverage_with_split_rows(
    project: KapProject,
) -> None:
    """KA-AUTO-05: masterPhraseIds 1/2 «покрыты», но строка 11 так и осталась
    нераспределённой — это и есть дефект, который ловится по rowId."""
    pipeline = _row_scope_pipeline(project)
    payload = _row_scope_outline(
        [
            {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
            {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
        ]
    )
    with pytest.raises(AuthoringError, match="dispose every result row"):
        pipeline._validate_outline(payload)


@pytest.mark.parametrize(
    "queries, message",
    [
        # чужой rowId, которого нет в snapshot
        (
            [
                {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 99, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "not a snapshot result row",
        ),
        # та же строка распределена дважды
        (
            [
                {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "same result row twice",
        ),
        # чужой phraseId для существующего rowId
        (
            [
                {"rowId": 10, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "phraseId does not match",
        ),
        # чужой tabId (другая панель)
        (
            [
                {"rowId": 10, "phraseId": 1, "tabId": 2, "disposition": "section:s1"},
                {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "tabId does not match",
        ),
        # неизвестная диспозиция
        (
            [
                {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "merged"},
                {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "unknown disposition",
        ),
        # несуществующая секция
        (
            [
                {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "section:s9"},
                {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "missing section",
        ),
        # excluded без причины
        (
            [
                {"rowId": 10, "phraseId": 1, "tabId": 1, "disposition": "excluded"},
                {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
                {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
            ],
            "needs a reason",
        ),
    ],
)
def test_row_scope_negatives_are_rejected(
    project: KapProject, queries: list[dict], message: str
) -> None:
    pipeline = _row_scope_pipeline(project)
    with pytest.raises(AuthoringError, match=message):
        pipeline._validate_outline(_row_scope_outline(queries))


def test_section_validation_rejects_foreign_link(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-link")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    section = {
        "sectionId": "s1",
        "heading": "First section",
        "level": 2,
        "keys": ["alpha"],
    }
    with pytest.raises(AuthoringBlocked, match="non-selected URL"):
        pipeline._validate_section(section, "See [x](https://evil.example/).")


def test_self_check_flags_invented_price(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-invent")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    body = "Buy now for 1999 rub and trust us completely without any doubt at all."
    pipeline.state["outline"] = {
        "sections": [
            {"sectionId": "s1", "heading": "First", "level": 2, "keys": ["alpha"]}
        ]
    }
    pipeline.state["sections"] = {"s1": {"text": body}}
    pipeline.state["draft"] = f"# H\n\n## First\n\n{body}\n"
    issues = pipeline._deterministic_checks()["issues"]
    assert any("invented price" in issue for issue in issues)


def _reading_with_claim(claim_type: str) -> str:
    payload = json.loads(_reading())
    payload["evidence"][0]["claimType"] = claim_type
    return json.dumps(payload)


def test_competitor_product_fact_is_demoted_to_source_claim(
    project: KapProject,
) -> None:
    """KA-AUTO-04: product_fact из внешнего источника не наше доказательство."""
    page_id = _page_with_candidates(project, "https://example.com/auto-claim")
    task = _capture(project, page_id, "brief")
    transport = FakeChatTransport(
        [_reading_with_claim("product_fact")] + [_reading() for _ in range(4)]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    item = pipeline.state["evidence"][0]
    assert item["declaredClaimType"] == "product_fact"
    assert item["claimType"] == "source_claim"
    assert item["demotionReason"]


def test_reading_rejects_unknown_claim_type(project: KapProject) -> None:
    """KA-AUTO-04: backend допускает только разрешённые типы утверждений."""
    page_id = _page_with_candidates(project, "https://example.com/auto-bad-claim")
    task = _capture(project, page_id, "brief")
    transport = FakeChatTransport(
        [_reading_with_claim("rumour")] + [_reading() for _ in range(4)]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    with pytest.raises(AuthoringError, match="unknown claim type"):
        pipeline.read_all()


def test_self_check_prompt_carries_brief_facts_and_prohibitions(
    project: KapProject,
) -> None:
    """KA-AUTO-04: self-check получает не голую статью, а требования и evidence."""
    page_id = _page_with_candidates(project, "https://example.com/auto-self-ctx")
    task = _capture(project, page_id, "brief")
    transport = FakeChatTransport(_responses(project, page_id))
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    prompt = transport.calls[-1][1]["content"]
    assert "BRIEF REQUIREMENTS" in prompt
    assert "QUERY DISPOSITIONS" in prompt
    assert "PRODUCT PROHIBITIONS" in prompt
    assert "ALLOWED FACTS" in prompt
    assert "Fake retained body" in prompt  # evidence quote is actually supplied


def test_unsupported_product_promise_blocks_self_check(
    project: KapProject,
) -> None:
    """KA-AUTO-04: обещание о нашем продукте без product_fact блокирует черновик."""
    page_id = _page_with_candidates(project, "https://example.com/auto-promise")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    body = "Our product can analyse thousands of keywords efficiently."
    pipeline.state["outline"] = {
        "sections": [
            {"sectionId": "s1", "heading": "First", "level": 2, "keys": ["keywords"]}
        ]
    }
    pipeline.state["sections"] = {"s1": {"text": body}}
    pipeline.state["draft"] = f"# H\n\n## First\n\n{body}\n"
    checks = pipeline._deterministic_checks()
    assert checks["ok"] is False
    assert any("unsupported product promise" in issue for issue in checks["issues"])
    # A confirmed own product fact would lift the promise guard.
    pipeline.state["evidence"] = [
        {"evidenceId": "e1", "claimType": "product_fact", "quote": "our own fact"}
    ]
    lifted = pipeline._deterministic_checks()["issues"]
    assert not any("unsupported product promise" in issue for issue in lifted)


def test_edited_evidence_drops_stale_section_checkpoints(
    project: KapProject,
) -> None:
    """QA17: правка входа делает принятую секцию устаревшей, её переписывают."""
    page_id = _page_with_candidates(project, "https://example.com/auto-edit-resume")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    values = [_reading() for _ in range(5)] + [
        _outline(snapshot),
        json.dumps({"text": _section_body(snapshot)}),
        json.dumps({"text": _section_body(snapshot)}),
    ]
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    pipeline.sections()
    calls_after_first = len(transport.calls)
    # Пользователь правит доказательство: старый текст секции опирается на
    # устаревший вход и не должен переиспользоваться.
    pipeline.state["evidence"][0]["note"] = "edited by hand"
    pipeline.sections()
    assert len(transport.calls) == calls_after_first + 1


def test_external_input_edit_after_restart_rewrites_sections(
    project: KapProject,
) -> None:
    """QA17: правка версии входа МЕЖДУ процессами (restart) инвалидирует секции.

    This is the external scenario the in-memory ``evidence.note`` edit does not
    prove: the saved input version is edited on disk (as a separate editor or
    process would), then a fresh pipeline reads it back after a restart.  The
    section key carries the brief/map/evidence digests, so the accepted section
    is rewritten instead of reused from the stale checkpoint.
    """
    page_id = _page_with_candidates(project, "https://example.com/auto-edit-restart")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    transport = FakeChatTransport(
        [_reading() for _ in range(5)]
        + [
            _outline(snapshot),
            json.dumps({"text": _section_body(snapshot)}),
            json.dumps({"text": _section_body(snapshot)}),
        ]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    pipeline.sections()
    calls_after_first = len(transport.calls)
    # Внешняя правка сохранённого входа: правим map на диске, вне pipeline.
    path = Path(str(project.path) + ".content") / "authoring" / f"{task['taskId']}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["map"]["limitations"] = [
        {"kind": "transport", "reason": "edited outside the pipeline"}
    ]
    path.write_text(json.dumps(record), encoding="utf-8")
    # Restart: свежий pipeline читает версии входа с диска.
    restarted = AuthoringPipeline(project, task, transport=transport)
    restarted.sections()
    assert len(transport.calls) == calls_after_first + 1


def test_artifacts_do_not_leak_across_tasks(project: KapProject) -> None:
    """QA18: чужие артефакты другой задачи не попадают в read_page."""
    page_id = _page_with_candidates(project, "https://example.com/auto-foreign")
    first = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(
        project, first, transport=FakeChatTransport(_responses(project, page_id))
    )
    pipeline.run()
    snapshot_id = first["plan"]["inputSnapshotId"]
    artifacts = ArtifactService(project)
    own = artifacts.read_page(
        page_id, input_snapshot_id=snapshot_id, task_id=first["taskId"]
    )
    assert own["latest"]["brief"] is not None
    second = _capture(project, page_id, "brief")
    assert second["taskId"] != first["taskId"]
    foreign = artifacts.read_page(
        page_id, input_snapshot_id=snapshot_id, task_id=second["taskId"]
    )
    assert foreign["latest"]["brief"] is None
    assert foreign["latest"]["map"] is None


def test_authoring_save_failure_waits_without_extra_provider_calls(
    project: KapProject, monkeypatch
) -> None:
    """QA23: сбой локальной записи останавливает задачу без лишних LLM-вызовов."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/auto-save-fail")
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
        max_total_tokens=200000,
    )
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=200000,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    from keyassort import content_authoring

    def disk_full(_path, _payload):
        raise OSError("disk full")

    monkeypatch.setattr(content_authoring, "_atomic_json", disk_full)
    transport = FakeChatTransport(_responses(project, page_id))
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("waiting_user",))
    finally:
        worker.stop()
    assert "disk full" in final["failureReason"]
    assert len(transport.calls) == 1


def test_authoring_local_save_recovery_continues_without_repeat_call(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-06: полученный ответ переживает сбой записи и пишется локально.

    Приёмка: fake ответ → одноразовый OSError на checkpoint → waiting_user →
    устранение ошибки хранилища → local_save → продолжение.  local_save не
    вызывает провайдера (calls не растёт) и не повторяет засчитанный usage.
    """
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/auto-local-save")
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
        max_total_tokens=200000,
    )
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=200000,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    from keyassort import content_authoring

    real_atomic = content_authoring._atomic_json
    seen = {"failed": False}

    def flaky(path, payload):  # noqa: ANN001
        # Одноразовый сбой хранилища: последующие записи успешны.
        if not seen["failed"]:
            seen["failed"] = True
            raise OSError("disk full")
        return real_atomic(path, payload)

    monkeypatch.setattr(content_authoring, "_atomic_json", flaky)
    transport = FakeChatTransport(_responses(project, page_id))
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], ("waiting_user",))
    finally:
        worker.stop()
    # Ответ первого чтения уже получен, но не сохранён: ровно один LLM-вызов.
    assert waiting["failureKind"] == "save_failed"
    assert "disk full" in waiting["failureReason"]
    assert len(transport.calls) == 1
    # KA-AUTO-06: the descriptor exposes the LLM local-save stage for the UI.
    assert waiting["authoringRecovery"] == {
        "kind": "save_failed",
        "stage": "authoring",
        "available": True,
    }

    # Ошибка хранилища устранена; local_save дописывает удержанный ответ.
    recovered = service.recover(task["taskId"], "local_save")
    assert recovered["state"] == "waiting_agent"
    assert recovered["failureReason"] is None
    assert recovered["authoringRecovery"] is None
    # local_save не вызывает провайдера и не повторяет settled usage.
    assert len(transport.calls) == 1

    # Продолжение: уже принятый chunk не перечитывается (calls не удваиваются).
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("succeeded", "failed", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", final
    # 5 чтений + outline + self-check; повторного вызова первого chunk нет.
    assert len(transport.calls) == 7


def test_authoring_local_save_without_retained_result_is_honest(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-06: после утраты volatile ответа нет ложного local-save success."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/auto-lost-answer")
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
        max_total_tokens=200000,
    )
    plan = prepared["plan"]
    task = service.start(
        page_id,
        provider="fake",
        goal="brief",
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=200000,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    from keyassort import content_authoring

    def disk_full(_path, _payload):
        raise OSError("disk full")

    monkeypatch.setattr(content_authoring, "_atomic_json", disk_full)
    transport = FakeChatTransport(_responses(project, page_id))
    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=lambda _profile: transport,
    )
    worker.start()
    try:
        waiting = _wait(service, task["taskId"], ("waiting_user",))
    finally:
        worker.stop()
    assert waiting["failureKind"] == "save_failed"
    # Имитируем смерть процесса до сохранения удержанного ответа.
    task_path = service.tasks_dir / f"{task['taskId']}.json"
    record = json.loads(task_path.read_text(encoding="utf-8"))
    record.pop("authoringRecovery", None)
    task_path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(Exception) as excinfo:
        service.recover(task["taskId"], "local_save")
    # Честный отказ: результат не сохранён и повтор вызвал бы провайдера.
    assert "provider" in str(excinfo.value)
    assert len(transport.calls) == 1


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, _amount: int = -1) -> bytes:
        return self._body

    def close(self) -> None:
        return None


class _CountingOpener:
    """Stand-in for the network opener: records dispatch, never touches the net."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.calls = 0

    def __call__(self, _request, _timeout):  # noqa: ANN001
        self.calls += 1
        return _FakeResponse(self.body)


def _budget_scope(project: KapProject, page_id: str, snapshot_id: str):
    """A real per-page BatchBudget backed by a durable batch record."""
    from keyassort.content_batch import BatchBudget, BatchService
    from keyassort.content_llm import LLMProfile, profile_digest

    profile = LLMProfile(
        base_url="https://llm.example/v1",
        model="model-1",
        secret_ref="env:TEST_LLM_KEY",
    )
    service = BatchService(project)
    preview = service.prepare(
        [{"pageId": page_id, "inputSnapshotId": snapshot_id}],
        goal="brief",
        provider="fake",
        profile_digest=profile_digest(profile),
        secret_ref=profile.secret_ref,
        max_total_tokens=500000,
        profile=profile.nonsecret(),
    )
    batch = service.start(
        preview["plan"], expected_plan_digest=preview["plan"]["planDigest"]
    )
    return profile, BatchBudget(service, batch["batchId"], page_id), batch["batchId"]


def _pipeline_task(page_id: str, snapshot_id: str) -> dict:
    """A minimal authoring task; ``_call`` only needs page, snapshot and id."""
    return {
        "taskId": "f" * 32,
        "pageId": page_id,
        "plan": {"inputSnapshotId": snapshot_id},
        "attempts": [],
    }


@pytest.mark.parametrize(
    "body",
    [
        b"this is not json",                          # malformed body
        b'{"usage": {"total_tokens": 7}}',            # no choices
        b'{"choices": [{"message": {}}]}',            # no content text
    ],
)
def test_dispatched_unusable_response_keeps_the_reservation(
    project: KapProject, monkeypatch, body: bytes
) -> None:
    """KA-AUTO-03: a request that reached the provider must not settle as zero
    just because the returned content is unusable."""
    from keyassort.content_batch import BatchService
    from keyassort.content_llm import LLMError, OpenAIChatTransport

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/budget-bad")
    snapshot_id = ContentService(project).latest_snapshot(page_id)["inputSnapshotId"]
    task = _pipeline_task(page_id, snapshot_id)
    profile, budget, batch_id = _budget_scope(project, page_id, snapshot_id)
    opener = _CountingOpener(body)
    transport = OpenAIChatTransport(profile, secret="test-secret", opener=opener)
    pipeline = AuthoringPipeline(project, task, transport=transport, budget=budget)
    with pytest.raises(LLMError):
        pipeline._call("reading", "read it", "DATA", max_output_tokens=100)
    assert opener.calls == 1
    # A fresh service instance reads the persisted ledger after "restart".
    ledger = BatchService(project).ledger(batch_id).snapshot()
    if body == b'{"usage": {"total_tokens": 7}}':
        # KA-AUTO-03: a valid usage block is kept even when the choices are
        # unusable, so a known charge is never reported as unknown.
        assert ledger["used"] == 7
        assert ledger["unknown"] == 0
    else:
        assert ledger["used"] == 0
        assert ledger["held"] > 0
        assert ledger["unknown"] == 1


def test_oversized_response_keeps_the_reservation(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-03: a too-large answer was still produced and may be billed."""
    from keyassort import content_llm
    from keyassort.content_batch import BatchService
    from keyassort.content_llm import LLMError, OpenAIChatTransport

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/budget-large")
    snapshot_id = ContentService(project).latest_snapshot(page_id)["inputSnapshotId"]
    task = _pipeline_task(page_id, snapshot_id)
    profile, budget, batch_id = _budget_scope(project, page_id, snapshot_id)
    opener = _CountingOpener(b"x" * (content_llm._MAX_RESPONSE_BYTES + 1))
    transport = OpenAIChatTransport(profile, secret="test-secret", opener=opener)
    pipeline = AuthoringPipeline(project, task, transport=transport, budget=budget)
    with pytest.raises(LLMError):
        pipeline._call("reading", "read it", "DATA", max_output_tokens=100)
    assert opener.calls == 1
    ledger = BatchService(project).ledger(batch_id).snapshot()
    assert ledger["used"] == 0
    assert ledger["held"] > 0
    assert ledger["unknown"] == 1


def test_valid_usage_is_recorded_even_when_content_is_rejected(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-03: usable billing survives unusable content."""
    from keyassort.content_batch import BatchService
    from keyassort.content_llm import OpenAIChatTransport

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/budget-usage")
    snapshot_id = ContentService(project).latest_snapshot(page_id)["inputSnapshotId"]
    task = _pipeline_task(page_id, snapshot_id)
    profile, budget, batch_id = _budget_scope(project, page_id, snapshot_id)
    body = json.dumps(
        {
            "choices": [{"message": {"content": "42"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }
    ).encode("utf-8")
    opener = _CountingOpener(body)
    transport = OpenAIChatTransport(profile, secret="test-secret", opener=opener)
    pipeline = AuthoringPipeline(project, task, transport=transport, budget=budget)
    with pytest.raises(AuthoringError):
        pipeline._call("outline", "do it", "DATA", max_output_tokens=100)
    assert opener.calls == 1
    ledger = BatchService(project).ledger(batch_id).snapshot()
    assert ledger["used"] == 15
    assert ledger["held"] == 0


def test_local_rejection_before_dispatch_settles_zero(
    project: KapProject, monkeypatch
) -> None:
    """KA-AUTO-03: only a provably-undispatched request is free."""
    from keyassort.content_batch import BatchService
    from keyassort.content_llm import LLMError, OpenAIChatTransport

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/budget-local")
    snapshot_id = ContentService(project).latest_snapshot(page_id)["inputSnapshotId"]
    task = _pipeline_task(page_id, snapshot_id)
    profile, budget, batch_id = _budget_scope(project, page_id, snapshot_id)
    opener = _CountingOpener(b"{}")
    transport = OpenAIChatTransport(profile, secret="test-secret", opener=opener)
    pipeline = AuthoringPipeline(project, task, transport=transport, budget=budget)
    # 99999 exceeds the pinned profile ceiling: rejected before any dispatch.
    with pytest.raises(LLMError):
        pipeline._call("reading", "read it", "DATA", max_output_tokens=99999)
    assert opener.calls == 0
    ledger = BatchService(project).ledger(batch_id).snapshot()
    assert ledger["used"] == 0
    assert ledger["held"] == 0
    assert ledger["unknown"] == 0
