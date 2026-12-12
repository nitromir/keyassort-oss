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
    AuthoringResponseError,
    _aggregate_assessment,
    _byline,
    _condition_owner,
    _reading_assessment,
    _resolves_in_card,
    _review_brief,
)
from keyassort.content_llm import ChatResult, FakeChatTransport
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from keyassort.kap import KapProject
from test_content_tasks import _page_with_candidates, _wait


def test_the_page_byline_is_the_author_the_page_prints() -> None:
    body = (
        "# The 5 best schedulers\n\n"
        "By Kiera Abbamonte · April 10, 2026\n\n"
        "Setmore is free.\n"
    )
    assert _byline(body) == "Kiera Abbamonte"
    # A sentence that merely starts with a number is not a byline, and a page
    # that prints none keeps an empty owner instead of inventing one.
    assert _byline("# Title\n\nBy 2026 the market had changed.\n") == ""
    assert _byline("no byline here\n") == ""


def test_a_card_owns_the_condition_it_names_and_no_other() -> None:
    # A call-to-action label still names its plan: the verb is not the plan.
    assert _resolves_in_card("Pro", "Get Pro") is True
    assert _resolves_in_card("Free plan", "Start Free") is True
    # The Pro card compares itself with the free plan; that is not its name.
    assert _resolves_in_card("Free", "Get Pro") is False
    assert _resolves_in_card("Free", "") is False


def test_a_condition_the_card_prints_is_its_own_unless_it_names_a_neighbour() -> None:
    block = "## Get Pro\n$9 per user\nAnnual billing available.\nCompare with the free plan."
    others = ["Setmore Pricing", "Start Free"]
    # A term this card prints belongs to it, even when the label does not name it.
    assert _condition_owner("Annual billing", "Get Pro", block, others) is True
    # The comparison with the free plan is not ownership: the neighbour owns it.
    assert _condition_owner("Free", "Get Pro", block, others) is False
    # A term nobody prints in this card is not this card's condition.
    assert _condition_owner("Priority support", "Get Pro", block, others) is False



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
            "writeOrder": ["s1"],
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


def _intent_response(snapshot: dict) -> str:
    return json.dumps({
        "question": "Which option fits the reader's work?",
        "action": "Choose a suitable option",
        "boundary": "Client work rather than staff rostering",
        "examples": [{"rowId": snapshot["rows"][0]["rowId"], "decision": "include", "reason": "client work"}],
    })


def _selection(section_id: str, evidence_id: str = "e1") -> str:
    return json.dumps({"sectionId": section_id, "claims": [{"claim": "Fake retained body",
                       "product": None, "speaker": None, "conditions": None,
                       "evidenceIds": [evidence_id]}], "gaps": [], "contradictions": []})


def _grouped(snapshot: dict, queries: list[dict]) -> str:
    numbers = {row["rowId"]: index for index, row in enumerate(snapshot.get("rows") or [], start=1)}
    groups = {}
    for item in queries:
        key = (item["disposition"], item.get("reason") or "")
        groups.setdefault(key, []).append(numbers[item["rowId"]])
    return json.dumps({"groups": [{"to": target, "ids": ids, "reason": reason}
                                  for (target, reason), ids in groups.items()]})


def _responses(
    project: KapProject, page_id: str, *, draft: bool = False, auto: bool = False
) -> list[str]:
    snapshot = ContentService(project).latest_snapshot(page_id)
    values = [_intent_response(snapshot)] if auto else []
    values.extend(_reading() for _ in range(5))
    values.append(_outline(snapshot))
    if auto and snapshot.get("rows"):
        values.append(_grouped(snapshot, json.loads(_outline(snapshot))["queries"]))
    if auto:
        values.append(_selection("s1"))
    if draft:
        values.append(json.dumps({"text": _section_body(snapshot)}))
    verdict = json.dumps({"result": "passed", "note": "checked", "issues": []})
    if auto and draft:
        values.append(verdict)  # one section fact-check
    values.append(verdict)
    return values


def test_reader_question_is_established_before_source_reading(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-before-sources")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    first_row = snapshot["rows"][0]
    intent = {
        "question": "Which agency CRM fits this work?",
        "action": "Choose a suitable CRM",
        "boundary": "Agency client management, not employee rosters",
        "examples": [{"rowId": first_row["rowId"], "decision": "include", "reason": "client management"}],
    }
    responses = _responses(project, page_id, auto=True)
    responses[0] = json.dumps(intent)
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    first = transport.calls[0][-1]["content"]
    assert first.startswith("Stage: reader_intent\n")
    assert str(first_row["text"]) in first
    assert "Fake retained body" not in first
    assert pipeline.state["readerIntent"]["question"] == intent["question"]
    assert transport.calls[1][-1]["content"].startswith("Stage: reading\n")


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
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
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
    section_prompts = [
        call[-1]["content"] for call in transport.calls
        if call[-1]["content"].startswith("Stage: section")
    ]
    assert section_prompts and all(
        "The source bodies in the brief and the quotes under Evidence" in prompt
        and "assigned key verbatim in the body" in prompt
        for prompt in section_prompts
    )
    assert "Page working label (not the required article H1)" in pipeline.state["briefText"]
    assert "reference only, not the article target" in pipeline.state["briefText"]
    assert "Working target:" not in pipeline.state["briefText"]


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


def test_markdown_link_may_be_unwrapped_but_words_may_not_change(
    project: KapProject,
) -> None:
    """A reading quote is literal source text, not a paraphrase."""
    page_id = _page_with_candidates(project, "https://example.com/marked-quote")
    task = _capture(project, page_id, "brief")
    linked = "[Paid plans](https://example.com/pricing) from $16/month"
    payload = json.loads(_reading(quote="Paid plans from $16/month"))
    transport = FakeChatTransport([json.dumps(payload)] * 5)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    body = linked
    original = pipeline._body
    pipeline._body = lambda source_id: body  # the quote resolves in this chunk
    try:
        pipeline.read_all()
    finally:
        pipeline._body = original
    first = pipeline.state["evidence"][0]
    # Matching ignores the link wrapper, but the stored quote is the source
    # slice itself, so the recorded address and the quote cannot diverge.
    assert body[first["start"]:first["end"]] == first["quote"]
    assert first["quote"].endswith("from $16/month")
    assert "https://example.com/pricing" not in first["quote"] or "(" in first["quote"]


@pytest.mark.parametrize("trailing, ok", [("\n\nNote: this is what I found.", True), (' {"extra": 1}', False)])
def test_trailing_text_after_json_is_judged(trailing: str, ok: bool) -> None:
    from keyassort.content_authoring import AuthoringResponseError, _json_object

    text = '{"result": "passed", "issues": []}' + trailing
    if ok:
        assert _json_object(text, "self_check")["result"] == "passed"
    else:
        with pytest.raises(AuthoringResponseError, match="more than one JSON value"):
            _json_object(text, "self_check")


def test_a_foreign_product_is_marked_in_reading_not_refused(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/product-attribution")
    task = _capture(project, page_id, "brief")
    text = "## Square Appointments\nSquare free plan supports one location.\n\n## CozyCal\nAutomatic assignment."
    payload = json.loads(_reading("Square free plan supports one location."))
    payload["evidence"][0]["product"] = "CozyCal"
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([json.dumps(payload)]))
    chunk = {"text": text, "index": 0, "start": 0, "end": len(text)}
    # A plain reading keeps the quote and marks the conflict; the strict rule
    # guards new evidence, not the whole source.
    _, entries = pipeline._read_chunk(chunk, pipeline.source_ids[0])
    assert entries[0]["product"] == "CozyCal"
    assert entries[0]["attributionConflict"]
    payload["evidence"][0]["product"] = "Square"
    pipeline.transport = FakeChatTransport([json.dumps(payload)])
    _, entries = pipeline._read_chunk(chunk, pipeline.source_ids[0])
    assert entries[0]["product"] == "Square"
    assert not entries[0]["attributionConflict"]
    assert text[entries[0]["start"]:entries[0]["end"]] == entries[0]["quote"]


def test_a_repeated_quote_keeps_the_first_exact_address(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/ambiguous-quote")
    task = _capture(project, page_id, "brief")
    text = "First tier: Same quoted phrase. Second tier: Same quoted phrase."
    quote = "Same quoted phrase"
    payload = json.loads(_reading(quote))
    transport = FakeChatTransport([json.dumps(payload)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    chunk = {"text": text, "index": 0, "start": 0, "end": len(text)}
    # A phrase that occurs twice keeps its first exact address instead of
    # refusing the whole source.
    _, entries = pipeline._read_chunk(chunk, pipeline.source_ids[0])
    assert entries[0]["start"] == text.find(quote)
    assert text[entries[0]["start"]:entries[0]["end"]] == entries[0]["quote"] == quote

    start = text.rfind(quote)
    payload["evidence"][0]["start"] = start
    pipeline.transport = FakeChatTransport([json.dumps(payload)])
    _, entries = pipeline._read_chunk(chunk, pipeline.source_ids[0])
    assert entries[0]["start"] == start
    assert text[entries[0]["start"]:entries[0]["end"]] == entries[0]["quote"] == quote


def test_a_foreign_evidence_quote_is_skipped_not_fatal(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-bad")
    task = _capture(project, page_id, "brief")
    values = [_reading(quote="not in the retained body") for _ in range(5)]
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    # One unresolvable citation cannot empty a whole source: it is skipped.
    pipeline.read_all()
    assert pipeline.state["evidence"] == []


def test_bad_reading_answer_is_reasked_for_the_same_chunk(
    project: KapProject,
) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-requote")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    # The first answer quotes another source; the same chunk is then re-asked.
    values = [_reading(quote="not in the retained body")]
    values += [_reading() for _ in range(5)]
    values.append(_outline(snapshot))
    values.append(json.dumps({"result": "passed", "note": "checked", "issues": []}))
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    state = pipeline.read_all()
    assert transport.calls, "the rejected chunk must be asked for again"
    source_id = pipeline.source_ids[0]
    assert state["checkpoints"][source_id]["complete"] is True
    assert all(
        pipeline._body(source_id)[item["start"]:item["end"]] == item["quote"]
        for item in state["evidence"]
    )


def test_partial_row_batch_keeps_only_missing_ids() -> None:
    from keyassort.content_authoring import accept_rows

    rows = [
        {"rowId": n, "phraseId": n + 100, "tabId": 2, "tab": "results", "text": f"row {n}"}
        for n in (11, 12, 13)
    ]
    sections = [{"sectionId": "s1"}, {"sectionId": "s4"}]
    items = [
        {"rowId": 13, "disposition": "section:s4", "reason": "relevant"},
        {"rowId": 11, "disposition": "section:s1", "reason": "relevant"},
    ]
    accepted, missing = accept_rows(rows, items, sections)
    assert [item["rowId"] for item in accepted] == [13, 11]
    assert [item["rowId"] for item in missing] == [12]
    assert accepted[0]["phraseId"] == 113
    assert accepted[0]["tabId"] == 2
    with pytest.raises(ValueError):
        accept_rows(rows, items + [items[0]], sections)
    with pytest.raises(ValueError):
        accept_rows(rows, [{"rowId": 99, "disposition": "section:s1"}], sections)
    with pytest.raises(ValueError):
        accept_rows(rows, [{"rowId": 11, "disposition": "excluded", "reason": ""}], sections)
    with pytest.raises(ValueError):
        accept_rows(rows, [{"rowId": 11, "disposition": "section:s9"}], sections)
    with pytest.raises(ValueError):
        accept_rows(rows, [{"rowId": 11, "phraseId": 111, "tabId": 7,
                            "disposition": "section:s1"}], sections)


def test_disposition_resume_requests_only_missing_rows(project: KapProject) -> None:
    from keyassort.content_authoring import AuthoringPaused

    page_id = _page_with_candidates(project, "https://example.com/disposition-resume")
    task = _capture(project, page_id, "brief")
    rows = [
        {"rowId": n, "phraseId": n + 100, "tabId": 2, "tab": "results", "text": f"query {n}"}
        for n in (11, 12, 13)
    ]
    sections = [
        {"sectionId": "s1", "heading": "Client bookings", "intent": "Book a client"},
        {"sectionId": "s4", "heading": "Plan limits", "intent": "Compare pricing"},
    ]
    paused = False

    class PauseAfterBatch(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            nonlocal paused
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            paused = True
            return result

    first = PauseAfterBatch([json.dumps({"queries": [
        {"rowId": 13, "disposition": "section:s4", "reason": "plan"},
        {"rowId": 11, "disposition": "section:s1", "reason": "client"},
    ]})])
    pipeline = AuthoringPipeline(project, task, transport=first,
                                 control=lambda: "pause" if paused else None)
    with pytest.raises(AuthoringPaused):
        pipeline._dispose_rows(sections, rows)
    resumed = FakeChatTransport([json.dumps({"queries": [
        {"rowId": 12, "disposition": "section:s1", "reason": "client"},
    ]})])
    reopened = AuthoringPipeline(project, task, transport=resumed)
    accepted = reopened._dispose_rows(sections, rows)
    assert [item["rowId"] for item in accepted] == [11, 12, 13]
    prompt = resumed.calls[0][-1]["content"]
    assert "row 12 " in prompt
    assert "row 11 " not in prompt and "row 13 " not in prompt
    assert "Client bookings" in prompt and "Compare pricing" in prompt


def test_invalid_plan_is_rejected_before_any_row_batch(project: KapProject, monkeypatch) -> None:
    from keyassort import content_authoring as module

    page_id = _page_with_candidates(project, "https://example.com/invalid-plan-first")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    outline["sections"][0]["heading"] = ""
    monkeypatch.setattr(module, "OUTLINE_ROW_BUDGET", 1)
    transport = FakeChatTransport([_reading() for _ in range(5)] + [json.dumps(outline)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    with pytest.raises(AuthoringError, match="heading"):
        pipeline.outline()
    assert not any(call[-1]["content"].startswith("Stage: dispose\n") for call in transport.calls)


def test_auto_plan_requires_explicit_write_order_before_disposition(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/missing-write-order")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    plan = json.loads(_outline(ContentService(project).latest_snapshot(page_id)))
    plan.pop("writeOrder", None)
    transport = FakeChatTransport([_reading()] * 5 + [json.dumps(plan)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    with pytest.raises(AuthoringError, match="write order"):
        pipeline.outline()
    assert not any(call[-1]["content"].startswith("Stage: dispose\n") for call in transport.calls)


def test_auto_disposes_even_small_row_sets_after_the_plan(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/small-dispositions")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    plan["queries"] = [
        {**item, "disposition": "excluded", "reason": "not the final assignment"}
        for item in plan["queries"]
    ]
    assignments = [{"rowId": row["rowId"], "disposition": "section:s1", "reason": "client booking"}
                   for row in snapshot["rows"]]
    transport = FakeChatTransport([_reading()] * 5
                                  + [json.dumps(plan), _grouped(snapshot, assignments), _selection("s1")])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = {"question": "How do clients book?", "boundary": "No shift rostering"}
    pipeline.read_all()
    result = pipeline.outline()

    assert [item["disposition"] for item in result["queries"]] == ["section:s1"] * len(assignments)
    prompts = [call[-1]["content"] for call in transport.calls]
    dispose = next(prompt for prompt in prompts if prompt.startswith("Stage: dispose\n"))
    assert "How do clients book?" in dispose and "No shift rostering" in dispose
    assert prompts.index(dispose) > next(i for i, prompt in enumerate(prompts) if prompt.startswith("Stage: outline\n"))
    assert pipeline.state["outlinePlan"]["payload"]["h1"] == plan["h1"]


def test_auto_selects_evidence_separately_for_each_section(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/independent-evidence")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    outline["sections"] = [{**template, "sectionId": sid, "heading": f"Heading {sid}"}
                           for sid in ("s1", "s2")]
    outline["writeOrder"] = ["s2", "s1"]
    answers = [json.dumps({"sectionId": sid, "claims": [{"claim": "Fake retained body",
               "product": None, "speaker": None, "conditions": None, "evidenceIds": [eid]}],
               "gaps": [], "contradictions": []}) for sid, eid in (("s1", "e1"), ("s2", "e2"))]
    transport = FakeChatTransport([_reading()] * 5 + [json.dumps(outline),
                                  _grouped(snapshot, outline["queries"])] + answers)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = {"question": "Which service fits?", "boundary": "client booking"}
    pipeline.read_all()
    result = pipeline.outline()
    assert [section["evidenceIds"] for section in result["sections"]] == [["e1"], ["e2"]]
    assert [item["sectionId"] for item in pipeline.state["map"]["evidenceSelections"]] == ["s1", "s2"]
    prompts = [call[-1]["content"] for call in transport.calls
               if call[-1]["content"].startswith("Stage: select_evidence\n")]
    assert len(prompts) == 2 and "Heading s2" in prompts[1]
    assert "Which service fits?" in prompts[1]
    _, brief = pipeline.brief()
    assert "Fake retained body" in brief
    assert "e2" in brief


def test_auto_evidence_selection_resumes_without_repeating_accepted_sections(project: KapProject) -> None:
    from keyassort.content_authoring import AuthoringPaused

    page_id = _page_with_candidates(project, "https://example.com/selection-resume")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    template = plan["sections"][0]
    plan["sections"] = [{**template, "sectionId": sid, "heading": f"Heading {sid}"}
                        for sid in ("s1", "s2")]
    plan["writeOrder"] = ["s1", "s2"]
    paused = False

    class PauseAfterSelection(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            nonlocal paused
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            if messages[-1]["content"].startswith("Stage: select_evidence\n"):
                paused = True
            return result

    transport = PauseAfterSelection([_reading()] * 5 + [json.dumps(plan),
                                    _grouped(snapshot, plan["queries"]), _selection("s1")])
    pipeline = AuthoringPipeline(project, task, transport=transport,
                                 control=lambda: "pause" if paused else None)
    pipeline.read_all()
    with pytest.raises(AuthoringPaused):
        pipeline.outline()
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([_selection("s2", "e2")]))
    result = resumed.outline()
    assert [section["evidenceIds"] for section in result["sections"]] == [["e1"], ["e2"]]
    assert len(resumed.transport.calls) == 1
    assert "Heading s2" in resumed.transport.calls[0][-1]["content"]


@pytest.mark.parametrize("problem", ["unknown", "product"])
def test_auto_evidence_selection_rejects_foreign_ids_and_attribution(project: KapProject, problem: str) -> None:
    page_id = _page_with_candidates(project, f"https://example.com/selection-{problem}")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    selection = json.loads(_selection("s1"))
    if problem == "unknown":
        selection["claims"][0]["evidenceIds"] = ["e999"]
    else:
        selection["claims"][0]["product"] = "Another product"
    transport = FakeChatTransport([_reading()] * 5 + [json.dumps(plan),
                                  _grouped(snapshot, plan["queries"]), json.dumps(selection)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    with pytest.raises(AuthoringError, match="select_evidence"):
        pipeline.outline()
    assert not pipeline.state.get("map")


def test_large_row_set_is_disposed_in_batches(project: KapProject) -> None:
    """A real set of hundreds of rows cannot fit one outline answer."""
    page_id = _page_with_candidates(project, "https://example.com/auto-batched-rows")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    rows = snapshot.get("rows") or []
    # The outline answer carries no rows: too many to dispose in one reply.
    values = [_reading() for _ in range(5)]
    values.append(_outline(snapshot).replace(
        json.dumps(
            [
                {
                    "rowId": int(row.get("rowId") or 0),
                    "tabId": int(row.get("tabId") or 0),
                    "phraseId": int(row.get("phraseId") or 0),
                    "disposition": "section:s1",
                    "reason": "primary intent",
                }
                for row in rows
            ]
        ),
        "[]",
    ))
    # The first dispose answer is cut by the output ceiling; the batch must
    # shrink until one answer fits, not fail the whole run.
    from keyassort.content_llm import ChatResult

    values.append(
        ChatResult(
            text='{"queries": [{"rowId": 1',
            input_tokens=3, output_tokens=4, total_tokens=7, model="model-1",
            finish_reason="length",
        )
    )
    for row in rows:
        values.append(json.dumps({"queries": [
            {
                "rowId": int(row.get("rowId") or 0),
                "tabId": int(row.get("tabId") or 0),
                "phraseId": int(row.get("phraseId") or 0),
                "disposition": "section:s1",
                "reason": "primary intent",
            }
        ]}))
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    # The whole set in one batch stands in for a batch too large for one answer.
    from keyassort import content_authoring as module

    original = module.OUTLINE_ROW_BUDGET
    module.OUTLINE_ROW_BUDGET = max(1, len(rows) - 1)
    try:
        outline = pipeline.outline()
    finally:
        module.OUTLINE_ROW_BUDGET = original
    assert len(outline["queries"]) == len(rows)
    assert pipeline.state["map"]["queries"] == outline["queries"]
    dispose = [
        call for call in transport.calls
        if call[-1]["content"].startswith("Stage: dispose")
    ]
    # The fake answers one row at a time, so the cut batch is re-asked instead
    # of failing the run, and every row ends up disposed.
    assert len(dispose) >= 2, "a cut batch is asked again, not failed"
    disposed = {
        int(item["rowId"]): item["disposition"]
        for item in pipeline.state["rowDispositions"]
    }
    assert set(disposed) == {int(row["rowId"]) for row in rows}


def test_auto_draft_resume_preserves_writing_and_publication_order(
    project: KapProject, monkeypatch, tmp_path: Path
) -> None:
    """The first call after pause sees both complete accepted sections."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/editorial-resume")
    service = TaskService(project)
    profile = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "max_output_tokens": 1200,
    }
    options = {
        "provider": "fake", "goal": "draft", "execution_mode": "auto",
        "commission_draft": True, "llm_profile": profile, "max_total_tokens": 300000,
    }
    prepared = service.prepare(page_id, **options)
    plan = prepared["plan"]
    task = service.start(
        page_id, **options, expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    publication = ["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s10"]
    writing = ["s2", "s4", "s5", "s6", "s7", "s3", "s8", "s1", "s10"]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"}
        for sid in publication
    ]
    outline["writeOrder"] = writing
    key = template["keys"][0]
    bodies = {
        sid: (
            f"{key} — the explanation for {sid} considers the reader's particular "
            f"decision and follows the evidence available for this part. "
            f"A distinct final sentence for {sid} must remain visible in full."
        )
        for sid in publication
    }

    class PauseAfterTwo(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            section_calls = [
                call for call in self.calls
                if call[-1]["content"].startswith("Stage: section\n")
            ]
            if len(section_calls) == 2:
                service.request_pause(task["taskId"])
            return result

    first = PauseAfterTwo(
        [_intent_response(snapshot)] + [_reading() for _ in range(5)]
        + [json.dumps(outline), _grouped(snapshot, outline["queries"])]
        + [_selection(sid) for sid in publication]
        + [json.dumps({"text": bodies[sid]}) for sid in writing[:2]]
    )
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.02,
        llm_transport_factory=lambda _profile: first,
    )
    worker.start()
    try:
        paused = _wait(service, task["taskId"], ("paused", "waiting_user", "succeeded"))
    finally:
        worker.stop()
    assert paused["state"] == "paused", paused
    section_calls = [
        call[-1]["content"] for call in first.calls
        if call[-1]["content"].startswith("Stage: section\n")
    ]
    assert len(section_calls) == 2
    assert "Section: Heading s2" in section_calls[0]
    assert "Section: Heading s4" in section_calls[1]
    assert "Assigned query rows:" in section_calls[0]
    assert "Evidence selection:" in section_calls[0]

    service.resume(task["taskId"])
    resumed = FakeChatTransport(
        [json.dumps({"text": bodies[sid]}) for sid in writing[2:]]
        + [json.dumps({"result": "passed", "note": "checked", "issues": [],
                       "summary": "No unresolved dependencies."})] * 20
    )
    worker = TaskWorker(
        project.path, provider=FakeReaderProvider(delay=0), interval=0.02,
        llm_transport_factory=lambda _profile: resumed,
    )
    worker.start()
    try:
        final = _wait(service, task["taskId"], ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", (final.get("failureReason"), final.get("failureKind"))
    assert final["result"]["goalCompleted"] is True
    first_prompt = resumed.calls[0][-1]["content"]
    assert "Section: Heading s5" in first_prompt
    assert bodies["s2"] in first_prompt
    assert bodies["s4"] in first_prompt
    section_prompts = [
        call[-1]["content"] for call in resumed.calls
        if call[-1]["content"].startswith("Stage: section\n")
    ]
    assert len(section_prompts) == len(writing) - 2
    for index, (sid, prompt) in enumerate(zip(writing[2:], section_prompts), start=2):
        assert f"Section: Heading {sid}" in prompt
        assert all(bodies[previous] in prompt for previous in writing[:index])
    artifacts = ArtifactService(project)
    page = artifacts.read_page(page_id, task_id=task["taskId"])
    draft_id = page["latest"]["draft"]["artifactVersionId"]
    draft = artifacts.read_content(draft_id, limit=10000)["content"]
    expected = "# Test article\n\n" + "\n\n".join(
        f"## Heading {sid}\n\n{bodies[sid]}" for sid in publication
    ) + "\n"
    assert draft == expected
    assert page["readiness"]["goalCompleted"] is True
    fact_prompts = [call[-1]["content"] for call in resumed.calls
                    if call[-1]["content"].startswith("Stage: fact_check\n")]
    assert len(fact_prompts) == len(publication)
    assert all(bodies[sid] in prompt for sid, prompt in zip(publication, fact_prompts))
    editor_prompts = [call[-1]["content"] for call in resumed.calls
                      if call[-1]["content"].startswith("Stage: editor_review\n")]
    assert len(editor_prompts) == 1
    assert expected in editor_prompts[0]
    assert all(f"Heading {sid}" in editor_prompts[0] for sid in publication)

    import zipfile
    from keyassort.content_export import ExportService

    destination = tmp_path / "accepted.zip"
    receipt = ExportService(project).export_page(page_id, str(destination), task_id=task["taskId"])
    assert receipt["manifest"]["selfCheck"]["current"] is True
    assert receipt["manifest"]["selfCheck"]["state"] == "passed"
    with zipfile.ZipFile(destination) as archive:
        names = archive.namelist()
        draft_path = next(name for name in names if name.startswith(f"artifacts/draft/{draft_id}/"))
        assert archive.read(draft_path).decode("utf-8") == expected
        review_path = next(name for name in names if name.startswith("artifacts/self_check/"))
        review = json.loads(archive.read(review_path))
        exported_ids = {item["artifactVersionId"] for item in receipt["manifest"]["artifacts"]
                        if item["kind"] in ("map", "brief", "draft")}
        assert set(review["artifactVersionIds"]) == exported_ids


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


def test_author_sees_restored_later_sections_when_an_earlier_one_is_missing(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/restore-later-parts")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    outline["sections"] = [{**template, "sectionId": sid, "heading": f"Heading {sid}"}
                           for sid in ("s2", "s4")]
    outline["writeOrder"] = ["s2", "s4"]
    for row in outline["queries"]:
        row["disposition"] = "section:s2"
    first_body = _section_body(snapshot)
    later_body = first_body + " This later section has its own final sentence."
    transport = FakeChatTransport([_reading()] * 5 + [json.dumps(outline)]
                                  + [json.dumps({"text": text}) for text in (first_body, later_body)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    pipeline.sections()
    del pipeline.state["sections"]["s2"]
    pipeline._save()

    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([json.dumps({"text": first_body})]))
    resumed.sections()
    assert len(resumed.transport.calls) == 1
    assert "Section: Heading s2" in resumed.transport.calls[0][-1]["content"]
    assert later_body in resumed.transport.calls[0][-1]["content"]


def test_a_stage_version_change_invalidates_the_old_checkpoint(project: KapProject) -> None:
    from keyassort.content_authoring import READING_VERSION, STAGE_VERSIONS

    page_id = _page_with_candidates(project, "https://example.com/stage-version-bump")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([_reading()] * 5))
    pipeline.read_all()
    # The prompt did not change, but the reading contract moved: the recorded
    # checkpoint with the old accepted shape must not survive the bump.
    stale = pipeline.state["stageVersions"]
    stale["reading"] = "reading-3"
    stale["review"] = "auto-review-early-block-1"
    pipeline._save()
    assert READING_VERSION != "reading-3"
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([_reading()] * 5))
    assert resumed._compatibility_report()["changed"] is True
    with pytest.raises(Exception):
        resumed.read_all()  # approval is required before any paid call
    resumed.state["stageVersions"] = dict(STAGE_VERSIONS)
    resumed.state["versionChange"] = {}
    resumed._save()


def test_a_truncated_reading_run_registers_a_blocked_check(project: KapProject) -> None:
    """run() with a cut reading still records the reason beside the map."""
    from keyassort.content_llm import ChatResult

    page_id = _page_with_candidates(project, "https://example.com/run-cut-read")
    task = _capture(project, page_id, "brief")
    values = [
        ChatResult(
            text='{"queries": []}',
            input_tokens=3, output_tokens=4, total_tokens=7, model="model-1",
            finish_reason="length",
        )
    ] + [json.dumps({})] * 8
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(values))
    with pytest.raises(AuthoringBlocked):
        pipeline.run()
    # The refusal is recorded: a blocked check with the reason and the saved
    # limitation exist in the checkpoint, so the reopen knows why to come back.
    assert "cut chunks" in str(pipeline.state.get("readingIncomplete"))
    assert pipeline.state["selfCheck"]["result"] == "blocked"
    assert "cut chunks" in str(pipeline.state["selfCheck"]["note"])


def test_complete_corpus_is_read_once_when_measured_to_fit(project: KapProject) -> None:
    from keyassort.content_llm import LLMProfile

    page_id = _page_with_candidates(project, "https://example.com/corpus-overview")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    reading = json.loads(_reading())
    response = {"sources": [
        {"sourceVersionId": sid, **reading} for sid in pipeline.source_ids
    ]}
    transport = FakeChatTransport([json.dumps(response)])
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="fake", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=8192, context_window_tokens=120000,
    )
    pipeline.transport = transport
    state = pipeline.read_all()
    assert len(transport.calls) == 1
    prompt = transport.calls[0][-1]["content"]
    assert prompt.startswith("Stage: reading_overview\n")
    assert all(sid in prompt for sid in pipeline.source_ids)
    assert all(state["checkpoints"][sid]["complete"] for sid in pipeline.source_ids)
    for item in state["evidence"]:
        body = pipeline._body(item["sourceVersionId"])
        assert body[item["start"]:item["end"]] == item["quote"]
    reopened = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    reopened.read_all()
    assert reopened.transport.calls == []


def test_a_truncated_reading_answer_leaves_the_source_incomplete(
    project: KapProject,
) -> None:
    """A cut answer is stored honestly: the source is not complete until re-read."""
    from keyassort.content_llm import ChatResult

    page_id = _page_with_candidates(project, "https://example.com/truncated-reading")
    task = _capture(project, page_id, "brief")
    values = [
        ChatResult(
            text='{"queries": []}',
            input_tokens=3, output_tokens=4, total_tokens=7, model="model-1",
            finish_reason="length",
        )
    ]
    values += [json.dumps({})] * 5  # the re-ask answers stay unusable
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    with pytest.raises(AuthoringBlocked):
        pipeline.read_all()
    source_id = pipeline.source_ids[0]
    checkpoint = pipeline.state["checkpoints"][source_id]
    # The cut chunk is not accepted and the source is not complete: a resume
    # must re-read it instead of building an article on unread text.
    assert any(not item.get("accepted") for item in checkpoint["chunks"]) or not checkpoint["chunks"]
    assert checkpoint.get("complete") is not True
    reopened = AuthoringPipeline(
        project, task, transport=FakeChatTransport([_reading() for _ in range(30)])
    )
    reopened.read_all()
    assert reopened.state["checkpoints"][source_id]["complete"] is True


def test_a_partial_overview_answer_cannot_mark_sources_complete(
    project: KapProject,
) -> None:
    """One unread source in the overview keeps every checkpoint incomplete."""
    from keyassort.content_llm import LLMProfile

    page_id = _page_with_candidates(project, "https://example.com/overview-partial")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    good = json.loads(_reading())
    bad = {**good, "accepted": False, "assessment": {**good["assessment"], "bodyStatus": "shell"}}
    response = {"sources": [
        {"sourceVersionId": sid, **(bad if index == 0 else good)}
        for index, sid in enumerate(pipeline.source_ids)
    ]}
    transport = FakeChatTransport([json.dumps(response)])
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="fake", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=8192, context_window_tokens=120000,
    )
    pipeline.transport = transport
    pipeline.read_all()
    # A shell answer is delivered and honest: the source completes, its
    # assessment keeps bodyStatus=shell, only a cut answer stays incomplete.
    assert all(pipeline.state["checkpoints"][sid]["complete"] for sid in pipeline.source_ids)
    assert pipeline.state["assessments"][pipeline.source_ids[0]]["chunks"][0]["bodyStatus"] == "shell"

def test_long_sources_split_by_headings_to_fit_measured_calls(project: KapProject) -> None:
    from keyassort.content_authoring import AuthoringPaused
    from keyassort.content_llm import LLMProfile, fits_call

    page_id = _page_with_candidates(project, "https://example.com/measured-fallback")
    task = _capture(project, page_id, "brief")

    class MeasuredTransport(FakeChatTransport):
        def count_input_tokens(self, messages, *, max_output_tokens):
            content = messages[-1]["content"]
            if content.startswith("Stage: reading_overview"):
                return 301
            assert content.startswith("Stage: reading\n")
            offset, text = content.split("SOURCE BODY START OFFSET: ", 1)[1].split("\n\n", 1)
            return 249 + len(offset) + len(text)

    response = json.loads(_reading())
    response["evidence"] = []
    transport = MeasuredTransport([json.dumps(response)] * 30)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="fake", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=1200, context_window_tokens=1500,
    )
    pipeline = AuthoringPipeline(
        project, task, transport=transport,
        control=lambda: "pause" if transport.calls else None,
    )
    parts = [f"# {name}\n" + name * 36 + "\n" for name in ("A", "B", "C")]
    body = "".join(parts)
    for source_id in pipeline.source_ids:
        (pipeline.sources.root / source_id / "clean.md").write_bytes(body.encode("utf-8"))

    with pytest.raises(AuthoringPaused):
        pipeline.read_all()
    assert len(transport.calls) == 1
    resumed_transport = MeasuredTransport([json.dumps(response)] * 30)
    resumed_transport.profile = transport.profile
    resumed = AuthoringPipeline(project, task, transport=resumed_transport)
    state = resumed.read_all()
    calls = transport.calls + resumed_transport.calls
    assert len(calls) == 3 * len(pipeline.source_ids)
    assert f"SOURCE BODY START OFFSET: {len(parts[0])}\n\n" in resumed_transport.calls[0][-1]["content"]
    for source_id in pipeline.source_ids:
        chunks = state["checkpoints"][source_id]["chunks"]
        assert [body[item["start"]:item["end"]] for item in chunks] == parts
        assert all(item["accepted"] for item in chunks)
    assert all(fits_call(transport.profile, transport.count_input_tokens(call, max_output_tokens=1200), 1200)
               for call in calls)


def test_changed_reader_intent_cannot_reuse_reading(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/reading-intent-binding")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([_reading()] * 5))
    pipeline.state["readerIntent"] = {"question": "How do clients book?"}
    pipeline.read_all()
    pipeline.state["readerIntent"] = {"question": "How do employees plan shifts?"}
    pipeline._save()

    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringBlocked, match="reader intent"):
        resumed.read_all()
    assert resumed.transport.calls == []


def test_changed_source_does_not_repeat_or_replace_paid_reading(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/reading-body-binding")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([_reading()] * 5))
    pipeline.read_all()
    original_evidence = list(pipeline.state["evidence"])
    source_id = pipeline.source_ids[0]
    (pipeline.sources.root / source_id / "clean.md").write_bytes(b"Changed body")

    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringBlocked, match="source body"):
        resumed.read_all()
    assert resumed.transport.calls == []
    assert resumed.state["evidence"] == original_evidence


def test_clean_body_offsets_preserve_crlf(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/crlf-source")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    source_id = pipeline.source_ids[0]
    body = "# Заметка\r\nЦитата с условиями.\r\n"
    (pipeline.sources.root / source_id / "clean.md").write_bytes(body.encode("utf-8"))
    assert pipeline._body(source_id) == body
    start = body.index("Цитата")
    assert pipeline._body(source_id)[start:start + len("Цитата")] == "Цитата"


def test_crlf_source_survives_reading_and_brief_registration(project: KapProject) -> None:
    from keyassort.content_sources import SourceStore

    page_id = _page_with_candidates(project, "https://example.com/crlf-brief")
    task = _capture(project, page_id, "brief")
    responses = _responses(project, page_id)
    responses[0] = _reading("Цитата с условиями.")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    source_id = pipeline.source_ids[0]
    body = "# Заметка\r\nЦитата с условиями.\r\n"
    (pipeline.sources.root / source_id / "clean.md").write_bytes(body.encode("utf-8"))

    pipeline.run()
    evidence = next(item for item in pipeline.state["evidence"] if item["sourceVersionId"] == source_id)
    assert body[evidence["start"]:evidence["end"]] == evidence["quote"] == "Цитата с условиями."
    public_body = SourceStore(project.path).read_chunk(source_id, offset=0, limit=500)["content"]
    assert public_body[evidence["start"]:evidence["end"]] == evidence["quote"]
    latest = ArtifactService(project).read_page(page_id, task_id=task["taskId"])["latest"]
    assert latest["brief"] is not None


def test_partial_source_status_is_not_treated_as_complete(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/partial-source")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    source_id = pipeline.source_ids[0]
    meta_path = pipeline.sources.root / source_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["captureStatus"] = "partial"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(AuthoringBlocked, match="partial"):
        pipeline.read_all()
    assert pipeline.transport.calls == []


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


def test_output_stats_floor_follows_successful_answers(project) -> None:
    """Числовая тень: пол считается по УСПЕШНЫМ ответам после обрезки."""
    page_id = _page_with_candidates(project, "https://example.com/output-stats")
    task = _capture(project, page_id, "brief")
    from keyassort.content_llm import LLMProfile

    transport = FakeChatTransport([])
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="fake", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=32768, context_window_tokens=120000,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    # Без обрезок пол нулевой, даже если успешные ответы большие.
    pipeline._record_output_stat("select_evidence", 1400, "stop")
    assert pipeline._output_limit(1600, "select_evidence") == 1600
    # Обрезанный ответ без единого успешного: пола нет, дефолт обрежется
    # снова, поэтому этап получает потолок профиля (живой прогон rX-r2e).
    pipeline._record_output_stat("select_evidence", 1600, "length")
    assert pipeline._output_limit(1600, "select_evidence") == 32768
    # Успешный ответ после обрезки оценивает потребность: 4 x его out.
    pipeline._record_output_stat("select_evidence", 2000, "stop")
    assert pipeline._output_limit(1600, "select_evidence") == 8000
    # Потолок профиля ограничивает подъём.
    pipeline._record_output_stat("select_evidence", 9000, "stop")
    assert pipeline._output_limit(1600, "select_evidence") == 32768
    # Этап без обрезок не тронут.
    assert pipeline._output_limit(1600, "reader_intent") == 1600


def test_output_stats_are_three_numbers_and_survive_the_task(project, monkeypatch) -> None:
    """Тень сжата до трёх чисел на этап, переживает задачу, сбой записи не роняет."""
    page_id = _page_with_candidates(project, "https://example.com/output-stats-file")
    task = _capture(project, page_id, "brief")
    from keyassort.content_llm import LLMProfile, profile_digest

    transport = FakeChatTransport([])
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="fake", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=32768, context_window_tokens=120000,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    # Сотни ответов не растят файл: поток сэмплов не хранится.
    for index in range(200):
        pipeline._record_output_stat("reading", 1000 + index % 7, "stop")
    pipeline._record_output_stat("reading", 4000, "length")
    pipeline._record_output_stat("reading", 5000, "stop")
    digest = profile_digest(transport.profile)
    stored = json.loads((pipeline.root / "output-stats.json").read_text(encoding="utf-8"))
    assert stored["profiles"][digest]["reading"] == {
        "maxOk": 5000, "truncated": 1, "calls": 202
    }
    # Новый инстанс той же kap читает пол из файла.
    reopened = AuthoringPipeline(project, task, transport=transport)
    assert reopened._output_limit(8192, "reading") == 20000
    # Сбой записи статистики не роняет прогон.
    from keyassort import content_authoring

    def disk_full(path, payload):
        raise OSError("disk full")

    monkeypatch.setattr(content_authoring, "_atomic_json", disk_full)
    pipeline._record_output_stat("reading", 100, "stop")


def test_old_sample_stream_is_discarded_not_misread(project) -> None:
    """Массив сэмплов прошлой версии не читается как сводка: пол честно нулевой."""
    page_id = _page_with_candidates(project, "https://example.com/output-stats-old")
    task = _capture(project, page_id, "brief")
    from keyassort.content_llm import LLMProfile, profile_digest

    transport = FakeChatTransport([])
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="fake", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=32768, context_window_tokens=120000,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    digest = profile_digest(transport.profile)
    pipeline.root.mkdir(parents=True, exist_ok=True)
    (pipeline.root / "output-stats.json").write_text(
        json.dumps(
            {
                "version": 1,
                "profiles": {digest: {"reading": [{"out": 32768, "finish": "length"}]}},
            }
        ),
        encoding="utf-8",
    )
    reopened = AuthoringPipeline(project, task, transport=transport)
    assert reopened._output_limit(8192, "reading") == 8192
    # Новая запись честно заводит сводку поверх устаревшего файла.
    reopened._record_output_stat("reading", 1200, "stop")
    stored = json.loads((reopened.root / "output-stats.json").read_text(encoding="utf-8"))
    assert stored["version"] == 2
    assert stored["profiles"][digest]["reading"]["maxOk"] == 1200


def test_failure_rules_classify_refusals_and_are_recalled(project) -> None:
    """Правила отказов: классификация, дедуп, recall, неклассифицируемое не хранится."""
    page_id = _page_with_candidates(project, "https://example.com/failure-rules")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline._record_failure_rule(
        "select_evidence",
        "select_evidence: newEvidence conditions 'free plan' do not resolve "
        "in the source card 'Get Pro'",
    )
    pipeline._record_failure_rule(
        "select_evidence",
        "select_evidence: newEvidence conditions 'Pro' do not resolve "
        "in the source card 'Start Free'",
    )
    pipeline._record_failure_rule(
        "select_evidence",
        "select_evidence: newEvidence speaker 'Setmore' is not this source's "
        "publisher, byline or card 'x'",
    )
    rules = pipeline._failure_rules["rules"]["select_evidence"]
    assert rules["conditions-not-in-card"]["count"] == 2
    assert rules["speaker-not-owner"]["count"] == 1
    # Неклассифицируемый отказ не хранится: без директивы recall бесполезен.
    pipeline._record_failure_rule("select_evidence", "select_evidence: 42 weird")
    assert set(rules) == {"conditions-not-in-card", "speaker-not-owner"}
    # Recall отдаёт директивы только для известных кодов и только на своём этапе.
    recall = pipeline._failure_recall("select_evidence")
    assert "KNOWN REFUSALS" in recall and "conditions-not-in-card" in recall
    assert "copy conditions verbatim" in recall
    assert pipeline._failure_recall("reading") == ""
    # Правила переживают задачу; повторный отказ после recall считается отдельно.
    reopened = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    reopened._record_failure_rule(
        "select_evidence",
        "select_evidence: newEvidence conditions 'free' do not resolve "
        "in the source card 'Get Pro'",
    )
    record = reopened._failure_rules["rules"]["select_evidence"]["conditions-not-in-card"]
    assert record["count"] == 3 and record["afterRecall"] == 1
    assert "comply exactly" in reopened._failure_recall("select_evidence")


def test_after_recall_counts_a_repeat_inside_one_run(project) -> None:
    """Recall живой: повтор после показанной в этом же прогоне директивы — провал."""
    page_id = _page_with_candidates(project, "https://example.com/after-recall-shown")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    refused = (
        "select_evidence: newEvidence conditions 'free plan' do not resolve "
        "in the source card 'Get Pro'"
    )
    pipeline._record_failure_rule("select_evidence", refused)
    rules = pipeline._failure_rules["rules"]["select_evidence"]
    # Стартовый срез пуст: первый отказ — не после recall.
    assert rules["conditions-not-in-card"]["afterRecall"] == 0
    # Директива ушла в промпт этого же прогона: повтор за ней считается.
    assert "conditions-not-in-card" in pipeline._failure_recall("select_evidence")
    pipeline._record_failure_rule("select_evidence", refused)
    record = rules["conditions-not-in-card"]
    assert record["count"] == 2 and record["afterRecall"] == 1


def test_attribution_refusal_is_classified_and_recalled(project: KapProject) -> None:
    """Отказ атрибуции — известный код: счётчик растёт, recall включается."""
    page_id = _page_with_candidates(project, "https://example.com/after-recall-attribution")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline._record_failure_rule(
        "select_evidence",
        "select_evidence: tariff attribution differs from the registered evidence",
    )
    rules = pipeline._failure_rules["rules"]["select_evidence"]
    assert rules["attribution-differs"]["count"] == 1
    assert "attribution-differs" in pipeline._failure_recall("select_evidence")
    assert (pipeline.root / "failure-rules.json").exists()


def test_recall_decays_after_clean_passes_and_returns_on_refusal(project) -> None:
    """Правило живёт в recall, только пока отказ повторяется."""
    page_id = _page_with_candidates(project, "https://example.com/failure-rules-decay")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    refused = (
        "select_evidence: newEvidence conditions 'free plan' do not resolve "
        "in the source card 'Get Pro'"
    )
    pipeline._record_failure_rule("select_evidence", refused)
    assert "conditions-not-in-card" in pipeline._failure_recall("select_evidence")
    # Два чистых прохода — правило ещё в recall.
    pipeline._stage_passed_clean("select_evidence")
    pipeline._stage_passed_clean("select_evidence")
    assert "conditions-not-in-card" in pipeline._failure_recall("select_evidence")
    # Третий чистый проход: этап научился, код уходит из промпта.
    pipeline._stage_passed_clean("select_evidence")
    assert pipeline._failure_recall("select_evidence") == ""
    # Счётчик истории не стёрт: новое повторение возвращает код сразу.
    pipeline._record_failure_rule("select_evidence", refused)
    assert "conditions-not-in-card" in pipeline._failure_recall("select_evidence")


def test_run_report_is_written_even_when_the_run_dies(project) -> None:
    """Умерший прогон оставляет табло: это самый интересный для разбора случай."""
    page_id = _page_with_candidates(project, "https://example.com/report-on-death")
    task = _capture(project, page_id, "brief")
    # Цель draft без заказа черновика умирает на первой же проверке run().
    task["goal"] = "draft"
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringError, match="draft was not commissioned"):
        pipeline.run()
    assert (pipeline.root / "run-report.json").exists()
    report = json.loads((pipeline.root / "run-report.json").read_text(encoding="utf-8"))
    assert report["taskId"] == pipeline.task_id and report["version"] >= 1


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
                "intent": "answer the reader",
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
                "intent": "answer the reader",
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


def test_a_wrong_identity_echo_does_not_reject_the_outline(project: KapProject) -> None:
    """The row identity is read from the snapshot, not from the answer."""
    pipeline = _row_scope_pipeline(project)
    payload = _row_scope_outline(
        [
            {"rowId": 10, "phraseId": 2, "tabId": 2, "disposition": "section:s1"},
            {"rowId": 11, "phraseId": 1, "tabId": 1, "disposition": "section:s1"},
            {"rowId": 12, "phraseId": 2, "tabId": 1, "disposition": "section:s1"},
        ]
    )
    pipeline._validate_outline(payload)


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


def test_failing_review_rewrites_the_draft_once(project: KapProject) -> None:
    """A specific finding must be answerable; a second failure still blocks."""
    page_id = _page_with_candidates(project, "https://example.com/auto-revise")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    blocked = json.dumps(
        {"result": "blocked", "note": "checked", "issues": [
            {"sectionId": "s1", "problem": "contradiction on pricing"}
        ]}
    )
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    values = [_reading() for _ in range(5)]
    values.append(_outline(snapshot))
    values.append(json.dumps({"text": _section_body(snapshot)}))
    values.append(blocked)
    # The revision round rewrites the section and then passes.
    values.append(json.dumps({"text": _section_body(snapshot) + " Pricing depends on the plan."}))
    values.append(passed)
    transport = FakeChatTransport(values)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    rewrites = [
        call for call in transport.calls
        if call[1]["content"].startswith("Stage: section_repair\n")
    ]
    assert rewrites, "the rejected draft must be rewritten with the findings"


def test_the_review_brief_drops_the_duplicated_evidence_selection_json() -> None:
    """The quotes are expanded below the selection: its JSON only repeats them."""
    from keyassort.content_authoring import _review_brief

    brief = (
        "- Reader task: choose a scheduler\n"
        "- Evidence selection: {\"claims\":[{\"claim\":\"x\"}]}\n"
        "- Evidence e1 (block 0): Free for up to 4 team members\n"
    )
    assert _review_brief(brief) == (
        "- Reader task: choose a scheduler\n"
        "- Evidence e1 (block 0): Free for up to 4 team members"
    )


def test_a_section_repair_asks_for_the_profile_ceiling(project: KapProject) -> None:
    """A repair rewrites a whole section; a cut repair loses the paid call."""
    from keyassort.content_llm import LLMProfile

    page_id = _page_with_candidates(project, "https://example.com/repair-ceiling")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    blocked = json.dumps(
        {"result": "blocked", "note": "checked", "issues": [
            {"sectionId": "s1", "problem": "contradiction on pricing"}
        ]}
    )
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    asks = []

    class RecordingTransport(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            if messages[-1]["content"].startswith("Stage: section_repair\n"):
                asks.append(max_output_tokens)
            return super().complete(messages, max_output_tokens=max_output_tokens)

    # A profile that fits the whole window reads every source in one overview
    # call instead of one call per source.
    seed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    overview = {
        "sources": [
            {"sourceVersionId": sid, **json.loads(_reading())} for sid in seed.source_ids
        ]
    }
    values = [
        json.dumps(overview),
        _outline(snapshot),
        json.dumps({"text": _section_body(snapshot)}),
        blocked,
        json.dumps({"text": _section_body(snapshot) + " Pricing depends on the plan."}),
        passed,
    ]
    transport = RecordingTransport(values)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=20000, context_window_tokens=130000,
    )
    result = AuthoringPipeline(project, task, transport=transport).run()
    assert result["checks"]["result"] == "passed", result["checks"].get("issues")
    assert asks == [20000]


def test_a_quote_travels_to_the_review_with_the_product_it_belongs_to(
    project: KapProject,
) -> None:
    """«Its forever free plan» не называет продукт: владелец едет с цитатой."""
    from keyassort.content_llm import LLMProfile

    page_id = _page_with_candidates(project, "https://example.com/repair-owner")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    reading = json.loads(_reading())
    reading["evidence"][0]["product"] = "Fake"
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": [
        {"sectionId": "s1", "problem": "The quote does not name its product."}
    ]})
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    seen = []

    class RecordingTransport(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            seen.append(messages[-1]["content"])
            return super().complete(messages, max_output_tokens=max_output_tokens)

    seed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    overview = {
        "sources": [
            {"sourceVersionId": sid, **reading} for sid in seed.source_ids
        ]
    }
    values = [
        json.dumps(overview),
        _outline(snapshot),
        json.dumps({"text": _section_body(snapshot)}),
        blocked,
        json.dumps({"text": _section_body(snapshot) + " The plan belongs to a vendor."}),
        passed,
    ]
    transport = RecordingTransport(values)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=20000, context_window_tokens=130000,
    )
    result = AuthoringPipeline(project, task, transport=transport).run()
    assert result["checks"]["result"] == "passed", result["checks"].get("issues")
    reviews = [text for text in seen if text.startswith("Stage: self_check\n")]
    repairs = [text for text in seen if text.startswith("Stage: section_repair\n")]
    assert any("[Fake" in text for text in reviews)
    assert repairs
    # Правка не знает своего места в статье: порядок печатается с её номером.
    assert "ARTICLE ORDER (this section is 1. " in repairs[0]
    assert "Name the product of every evidence line" in repairs[0]


def test_a_truncated_repair_is_asked_again_before_the_section_is_kept(
    project: KapProject,
) -> None:
    """Обрезанный ответ не разбирается: тот же вход просят ещё раз."""
    from keyassort.content_llm import ChatResult, LLMProfile

    page_id = _page_with_candidates(project, "https://example.com/repair-retry")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": [
        {"sectionId": "s1", "problem": "The cross-reference points the wrong way."}
    ]})
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    cut = ChatResult(
        text='{"text":"The plan', input_tokens=10, output_tokens=5,
        total_tokens=15, model="fake", finish_reason="length",
    )
    seed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    overview = {
        "sources": [
            {"sourceVersionId": sid, **json.loads(_reading())} for sid in seed.source_ids
        ]
    }
    values = [
        json.dumps(overview),
        _outline(snapshot),
        json.dumps({"text": _section_body(snapshot)}),
        blocked,
        cut,
        json.dumps({"text": _section_body(snapshot) + " The plan is above this part."}),
        passed,
    ]
    transport = FakeChatTransport(values)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=20000, context_window_tokens=130000,
    )
    result = AuthoringPipeline(project, task, transport=transport).run()
    assert result["checks"]["result"] == "passed", result["checks"].get("issues")
    repairs = [
        call for call in transport.calls
        if call[-1]["content"].startswith("Stage: section_repair\n")
    ]
    assert len(repairs) == 2


def test_a_twice_truncated_repair_keeps_the_section_and_ships(
    project: KapProject,
) -> None:
    """Вторая обрезка не отменяет статью: раздел остаётся, дефект в манифесте."""
    from keyassort.content_llm import ChatResult, LLMProfile

    page_id = _page_with_candidates(project, "https://example.com/repair-cut-twice")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": [
        {"sectionId": "s1", "problem": "The cross-reference points the wrong way."}
    ]})
    cut = ChatResult(
        text='{"text":"The plan', input_tokens=10, output_tokens=5,
        total_tokens=15, model="fake", finish_reason="length",
    )
    seed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    overview = {
        "sources": [
            {"sourceVersionId": sid, **json.loads(_reading())} for sid in seed.source_ids
        ]
    }
    values = [
        json.dumps(overview),
        _outline(snapshot),
        json.dumps({"text": _section_body(snapshot)}),
        blocked,
        cut,
        cut,
    ]
    transport = FakeChatTransport(values)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=20000, context_window_tokens=130000,
    )
    result = AuthoringPipeline(project, task, transport=transport).run()
    assert result["checks"]["result"] == "blocked"
    assert result["draft"]
    assert any("truncated" in str(issue) for issue in result["checks"]["issues"])


def test_blocked_review_after_repair_is_not_repaired_again_on_resume(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/no-repeat-repair")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": [
        {"sectionId": "s1", "problem": "The pricing statement needs attribution."}
    ]})
    repaired = _section_body(snapshot) + " The relevant limitation is attributed to its source."
    # П4: exactly two repair rounds are allowed, then the text ships as is.
    responses = ([_reading()] * 5 + [_outline(snapshot), json.dumps({"text": _section_body(snapshot)}),
                 blocked, json.dumps({"text": repaired}), blocked,
                 json.dumps({"text": repaired + " Still unattributed."}), blocked])
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    first = pipeline.run()
    assert first["checks"]["result"] == "blocked"
    assert len([call for call in pipeline.transport.calls
                if call[-1]["content"].startswith("Stage: section_repair\n")]) == 2
    # The law: a refused article is still a registered, readable artifact.
    assert first["draft"]

    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    result = resumed.run()
    assert result["checks"]["result"] == "blocked"
    assert resumed.transport.calls == []


def test_a_refused_section_still_ships_the_sections_already_written(
    project: KapProject,
) -> None:
    """П3: one empty answer must not cost the sections that were written."""
    page_id = _page_with_candidates(project, "https://example.com/partial-draft")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"}
        for sid in ("s1", "s2")
    ]
    outline["writeOrder"] = ["s2", "s1"]
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": []})
    responses = [_reading()] * 5 + [
        json.dumps(outline),
        json.dumps({"text": _section_body(snapshot)}),
        json.dumps({"text": ""}),
        blocked,
    ]
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    result = pipeline.run()
    assert result["draft"]
    shipped = pipeline.artifacts.read_content(result["draft"]["artifactVersionId"])["content"]
    assert "Heading s2" in shipped
    assert "Heading s1" not in shipped
    # The refused section is named, not silently dropped.
    assert "section s1 is missing" in result["checks"]["issues"]


def test_a_section_request_that_does_not_fit_drops_row_detail_before_refusing() -> None:
    """The last lever before a refusal: keep the keys, drop the row records."""
    from keyassort.content_llm import LLMProfile

    class _Transport:
        profile = LLMProfile(
            base_url="https://example.com/v1",
            model="test",
            secret_ref="os:TEST_KEY",
            context_window_tokens=2000,
            max_output_tokens=200,
        ).validate()

        def count_input_tokens(
            self, messages: list[dict[str, str]], *, max_output_tokens: int
        ) -> int:
            return sum(len(item.get("content", "")) for item in messages) // 4

    pipeline = AuthoringPipeline.__new__(AuthoringPipeline)
    pipeline.transport = _Transport()
    full = "Assigned query rows: " + "row " * 5000
    short = "Assigned query rows: " + "row " * 10

    def build(level: int) -> str:
        return short if level >= 2 else full

    assert (
        pipeline._bounded_section_text("section", "write", build, output=200) == short
    )

    def oversized(level: int) -> str:
        return "x" * 40000

    with pytest.raises(AuthoringBlocked, match="do not fit the model window"):
        pipeline._bounded_section_text("section", "write", oversized, output=200)


def test_a_finding_quote_that_cannot_be_located_keeps_the_finding() -> None:
    """A missed locator hint must not discard the review that found the defect."""
    pipeline = AuthoringPipeline.__new__(AuthoringPipeline)
    records = {"s1": {"text": "The body states the price once."}}
    sections = [{"sectionId": "s1", "evidenceIds": ["e1"]}]
    issue = {"sectionId": "s1", "problem": "price", "sentence": "Absent sentence."}
    pipeline._check_finding_scope(issue, sections, records, "s1")
    assert issue == {"sectionId": "s1", "problem": "price"}

    kept = {"sectionId": "s1", "problem": "price", "sentence": "states the price"}
    pipeline._check_finding_scope(kept, sections, records, "s1")
    assert kept["sentence"] == "states the price"

    # Evidence ownership stays strict: that address is what the repair cites.
    with pytest.raises(AuthoringResponseError, match="evidence outside this section"):
        pipeline._check_finding_scope(
            {"sectionId": "s1", "problem": "price", "evidenceIds": ["e9"]},
            sections,
            records,
            "s1",
        )


def test_a_repair_that_repeats_the_section_heading_is_accepted_without_it(
    project: KapProject,
) -> None:
    """A body that reprints its own heading is the same body, not a refusal."""
    page_id = _page_with_candidates(project, "https://example.com/repair-heading")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    body = _section_body(snapshot)
    blocked = json.dumps(
        {
            "result": "blocked",
            "note": "checked",
            "issues": [{"sectionId": "s1", "problem": "The claim is unsupported."}],
        }
    )
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    repaired = body + " The claim is now attributed to its source."
    responses = [_reading()] * 5 + [
        _outline(snapshot),
        json.dumps({"text": body}),
        blocked,
        json.dumps({"text": "## First section\n\n" + repaired}),
        passed,
    ]
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    assert pipeline.run()["checks"]["result"] == "passed"
    assert pipeline.state["sections"]["s1"]["text"] == repaired


@pytest.mark.parametrize("unchanged", [False, True])
def test_failed_repair_is_not_repeated_on_resume(project: KapProject, unchanged: bool) -> None:
    page_id = _page_with_candidates(project, f"https://example.com/failed-repair-{unchanged}")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    body = _section_body(snapshot)
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": [
        {"sectionId": "s1", "problem": "The claim is unsupported."}
    ]})
    responses = ([_reading()] * 5 + [_outline(snapshot), json.dumps({"text": body}), blocked,
                 json.dumps({"text": body if unchanged else ""})])
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    assert pipeline.run()["checks"]["result"] == "blocked"

    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    assert resumed.run()["checks"]["result"] == "blocked"
    assert resumed.transport.calls == []


@pytest.mark.parametrize("review", [
    {"result": "passed", "issues": [{"sectionId": "s4", "problem": "price"}]},
    {"result": "blocked", "issues": []},
    {"result": "blocked", "issues": ["unaddressed problem"]},
    {"result": "blocked", "issues": [{"sectionId": "s9", "problem": "price"}]},
    {"result": "blocked", "issues": [{"sectionId": "s4", "problem": " "}]},
])
def test_unsafe_review_cannot_trigger_automatic_repair(review: dict) -> None:
    from keyassort.content_authoring import repair_groups

    with pytest.raises(AuthoringError):
        repair_groups(review, {"s1", "s4"})


def test_repair_groups_carry_the_sentence_at_fault() -> None:
    """Правка получает точный адрес предложения, а не только описание проблемы."""
    from keyassort.content_authoring import repair_groups

    groups = repair_groups(
        {"result": "blocked", "issues": [
            {"sectionId": "s4", "problem": "Attribute the plan limitation.",
             "sentence": " The plan lacks a source. "},
        ]},
        {"s4"},
    )
    assert groups == {
        "s4": ['Attribute the plan limitation. Sentence at fault: "The plan lacks a source."']
    }


@pytest.mark.parametrize("only_bad", [False, True])
def test_reader_intent_drops_an_example_with_an_unknown_row(
    project: KapProject, only_bad: bool
) -> None:
    """Негодная строка в примере не стоит всего прогона: пример отбрасывается."""
    page_id = _page_with_candidates(project, "https://example.com/intent-unknown-row")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    responses = _responses(project, page_id, draft=True, auto=True)
    intent = json.loads(responses[0])
    intent["examples"] = [{"number": 999, "decision": "include", "reason": "ghost row"}]
    if not only_bad:
        row_id = ContentService(project).latest_snapshot(page_id)["rows"][0]["rowId"]
        intent["examples"].insert(
            0, {"rowId": row_id, "decision": "include", "reason": "client work"}
        )
    responses[0] = json.dumps(intent)
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    if only_bad:
        # Ни одного годного примера при наличии строк — как раньше, отказ.
        with pytest.raises(AuthoringResponseError, match="examples are missing"):
            pipeline.run()
        return
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    kept = pipeline.state["readerIntent"]["examples"]
    assert [item["reason"] for item in kept] == ["client work"]
    assert pipeline.state["refusalEvents"][-1]["stage"] == "reader_intent"


def test_review_repairs_only_the_addressed_section(project: KapProject, monkeypatch) -> None:
    """One finding changes s4 only; the verdict covers the new draft."""
    from keyassort import content_authoring as module
    from keyassort.content_llm import LLMProfile

    monkeypatch.setattr(module, "SELF_CHECK_INPUT_BYTES", 120000)

    page_id = _page_with_candidates(project, "https://example.com/local-repair")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    ids = [f"s{number}" for number in range(1, 9)]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"} for sid in ids
    ]
    outline["writeOrder"] = ["s2", "s4", "s5", "s6", "s7", "s3", "s8", "s1"]
    key = template["keys"][0]
    bodies = {
        sid: (
            f"{key} addresses the distinct reader decision in {sid} using the "
            f"facts accepted for that part and the page's editorial boundaries. "
            f"A final sentence for {sid} demonstrates this section remains intact."
        )
        for sid in ids
    }
    repaired = bodies["s4"] + " The pricing statement is now attributed to its source."
    review = {
        "result": "blocked", "note": "reviewed",
        "issues": [{"sectionId": "s4", "problem": "The pricing claim needs attribution."}],
    }
    responses = [_reading() for _ in range(5)] + [json.dumps(outline)]
    responses += [json.dumps({"text": bodies[sid]}) for sid in outline["writeOrder"]]
    responses += [json.dumps(review), json.dumps({"text": repaired}),
                  json.dumps({"result": "passed", "note": "checked", "issues": []})]
    transport = FakeChatTransport(responses)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=4096,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    assert pipeline.state["sections"]["s4"]["text"] == repaired
    assert all(pipeline.state["sections"][sid]["text"] == bodies[sid] for sid in ids if sid != "s4")
    repair_calls = [call[-1]["content"] for call in transport.calls
                    if call[-1]["content"].startswith("Stage: section_repair\n")]
    assert len(repair_calls) == 1
    assert bodies["s4"] in repair_calls[0]
    assert "The pricing claim needs attribution." in repair_calls[0]
    assert all(bodies[sid] in repair_calls[0] for sid in ids if sid != "s4")
    assert result["draft"]["artifactVersionId"] in result["checks"]["artifactVersionIds"]
    assert result["task"]["result"]["goalCompleted"] is True


def test_a_resumed_run_repairs_the_draft_its_previous_run_already_repaired(
    project: KapProject, monkeypatch
) -> None:
    """The attempt recorded before the pause was spent on the old draft, not this one."""
    from keyassort import content_authoring as module
    from keyassort.content_authoring import AuthoringPaused
    from keyassort.content_llm import LLMProfile

    monkeypatch.setattr(module, "SELF_CHECK_INPUT_BYTES", 120000)

    page_id = _page_with_candidates(project, "https://example.com/resumed-repair")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    ids = [f"s{number}" for number in range(1, 9)]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"} for sid in ids
    ]
    outline["writeOrder"] = ["s2", "s4", "s5", "s6", "s7", "s3", "s8", "s1"]
    key = template["keys"][0]
    bodies = {
        sid: (
            f"{key} addresses the distinct reader decision in {sid} using the "
            f"facts accepted for that part and the page's editorial boundaries. "
            f"A final sentence for {sid} demonstrates this section remains intact."
        )
        for sid in ids
    }
    first = bodies["s4"] + " The pricing statement is now attributed to its source."
    second = first + " The second limitation names its own evidence as well."
    review = {
        "result": "blocked", "note": "reviewed",
        "issues": [{"sectionId": "s4", "problem": "The pricing claim needs attribution."}],
    }
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    paused = False

    class PauseAfterRepair(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            nonlocal paused
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            if messages[-1]["content"].startswith("Stage: section_repair\n"):
                paused = True
            return result

    responses = [_reading() for _ in range(5)] + [json.dumps(outline)]
    responses += [json.dumps({"text": bodies[sid]}) for sid in outline["writeOrder"]]
    responses += [json.dumps(review), json.dumps({"text": first})]
    transport = PauseAfterRepair(responses)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=4096,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport,
                                 control=lambda: "pause" if paused else None)
    with pytest.raises(AuthoringPaused):
        pipeline.run()
    assert pipeline.state["sections"]["s4"]["text"] == first

    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport(
        [json.dumps(review), json.dumps({"text": second}), passed]
    ))
    result = resumed.run()
    assert result["checks"]["result"] == "passed"
    assert resumed.state["sections"]["s4"]["text"] == second
    repairs = [call[-1]["content"] for call in resumed.transport.calls
               if call[-1]["content"].startswith("Stage: section_repair\n")]
    assert len(repairs) == 1
    assert first in repairs[0]
    # Спор источников правка описывает словами каждого источника, а не выбором
    # одной стороны и не объяснением причины расхождения.
    assert "Resolve a contradiction by stating what each source says" in repairs[0]


def test_a_stored_body_that_repeats_its_heading_is_rendered_once(project: KapProject) -> None:
    """The assembly prints the heading; a stored body must not print it again."""
    page_id = _page_with_candidates(project, "https://example.com/repeated-heading")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.state["outline"] = {
        "h1": "Title", "writeOrder": ["s1"],
        "sections": [{"sectionId": "s1", "heading": "Heading s1", "level": 2}],
    }
    pipeline.state["sections"] = {"s1": {"text": "## Heading s1\n\nThe body."}}
    pipeline._drop_repeated_headings()
    assert pipeline.state["sections"]["s1"]["text"] == "The body."


def test_a_stored_body_that_opens_with_another_heading_loses_it(project: KapProject) -> None:
    """The plan heading is what assembly prints; a body heading at that level duplicates it."""
    page_id = _page_with_candidates(project, "https://example.com/other-heading")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.state["outline"] = {
        "h1": "Title", "writeOrder": ["s1"],
        "sections": [{"sectionId": "s1", "heading": "Basic Pricing", "level": 2}],
    }
    pipeline.state["sections"] = {"s1": {"text": "## Paid Pricing\n\nThe body."}}
    pipeline._drop_repeated_headings()
    assert pipeline.state["sections"]["s1"]["text"] == "The body."
    # Без пересборки кеш вычитки увидит старый дубль и правка вернёт тело как есть.
    assert pipeline.state["draft"].count("## ") == 1
    assert "## Basic Pricing" in pipeline.state["draft"]


def test_a_body_that_opens_with_a_deeper_subheading_keeps_it(project: KapProject) -> None:
    """A subheading below the section level is content, not a duplicate of the plan heading."""
    page_id = _page_with_candidates(project, "https://example.com/deeper-heading")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.state["outline"] = {
        "h1": "Title", "writeOrder": ["s1"],
        "sections": [{"sectionId": "s1", "heading": "Basic Pricing", "level": 2}],
    }
    pipeline.state["sections"] = {"s1": {"text": "### Free tier limits\n\nThe body."}}
    pipeline._drop_repeated_headings()
    assert pipeline.state["sections"]["s1"]["text"] == "### Free tier limits\n\nThe body."


def test_a_truncated_section_verdict_is_asked_once_more(project: KapProject) -> None:
    """Обрезанный вердикт пустой; повтор просит только JSON, без правил и рассуждений."""
    page_id = _page_with_candidates(project, "https://example.com/truncated-verdict")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    ids = ["s1", "s2"]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"} for sid in ids
    ]
    outline["writeOrder"] = ["s1", "s2"]
    key = template["keys"][0]
    bodies = {
        sid: (
            f"{key} addresses the distinct reader decision in {sid} using the "
            f"facts accepted for that part and the page's editorial boundaries. "
            f"A final sentence for {sid} demonstrates this section remains intact."
        )
        for sid in ids
    }
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    cut = ChatResult(
        text='{"result":"pas', input_tokens=10, output_tokens=5, total_tokens=15,
        model="fake", finish_reason="length",
    )
    responses = ([_intent_response(snapshot)] + [_reading()] * 5
                 + [json.dumps(outline), _grouped(snapshot, outline["queries"])]
                 + [_selection(sid) for sid in ids]
                 + [json.dumps({"text": bodies[sid]}) for sid in outline["writeOrder"]]
                 + [cut, passed, passed, passed])
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed", result["checks"].get("issues")
    checks = [call[-1]["content"] for call in transport.calls
              if call[-1]["content"].startswith("Stage: fact_check\n")]
    assert len(checks) == 3
    # Повтор компактный: те же данные, но без правил вычитки — экономит рассуждение.
    assert "No reasoning" in checks[1] and "Check only this section" not in checks[1]


def test_a_second_repair_round_runs_after_the_first_one_changed_the_draft(
    project: KapProject, monkeypatch
) -> None:
    """The review of the repaired draft may still ask for work; that is a new round."""
    from keyassort import content_authoring as module
    from keyassort.content_llm import LLMProfile

    monkeypatch.setattr(module, "SELF_CHECK_INPUT_BYTES", 120000)

    page_id = _page_with_candidates(project, "https://example.com/second-repair")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    ids = [f"s{number}" for number in range(1, 9)]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"} for sid in ids
    ]
    outline["writeOrder"] = ["s2", "s4", "s5", "s6", "s7", "s3", "s8", "s1"]
    key = template["keys"][0]
    bodies = {
        sid: (
            f"{key} addresses the distinct reader decision in {sid} using the "
            f"facts accepted for that part and the page's editorial boundaries. "
            f"A final sentence for {sid} demonstrates this section remains intact."
        )
        for sid in ids
    }
    first = bodies["s4"] + " The pricing statement is now attributed to its source."
    second = first + " The second limitation names its own evidence as well."
    review = {
        "result": "blocked", "note": "reviewed",
        "issues": [{"sectionId": "s4", "problem": "The pricing claim needs attribution."}],
    }
    responses = [_reading() for _ in range(5)] + [json.dumps(outline)]
    responses += [json.dumps({"text": bodies[sid]}) for sid in outline["writeOrder"]]
    responses += [json.dumps(review), json.dumps({"text": first}),
                  json.dumps(review), json.dumps({"text": second}),
                  json.dumps({"result": "passed", "note": "checked", "issues": []})]
    transport = FakeChatTransport(responses)
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1", model="model-1", secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=4096,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    assert pipeline.state["sections"]["s4"]["text"] == second
    repair_calls = [call[-1]["content"] for call in transport.calls
                    if call[-1]["content"].startswith("Stage: section_repair\n")]
    assert len(repair_calls) == 2
    assert first in repair_calls[1]
    assert "automatic repair already attempted" not in json.dumps(result["checks"])


def test_auto_repair_reviews_only_the_new_body_and_the_whole_article(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/auto-review-repair")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    publication = [f"s{number}" for number in range(1, 9)]
    outline["sections"] = [{**template, "sectionId": sid, "heading": f"Heading {sid}"}
                           for sid in publication]
    outline["writeOrder"] = ["s2", "s4", "s5", "s6", "s7", "s3", "s8", "s1"]
    key = template["keys"][0]
    bodies = {sid: f"{key} answers the reader's distinct question in {sid}. "
              f"The section {sid} explains its evidence without inventing product claims. "
              f"Its closing sentence remains specific to {sid}." for sid in publication}
    repaired = bodies["s4"] + " The plan limitation is now attributed to its source."
    sentence = "The section s4 explains its evidence without inventing product claims."
    passed = json.dumps({"result": "passed", "note": "checked", "issues": []})
    blocked = json.dumps({"result": "blocked", "note": "checked", "issues": [
        {"sectionId": "s4", "problem": "Attribute the plan limitation.", "sentence": sentence}
    ]})
    responses = ([_intent_response(snapshot)] + [_reading()] * 5
                 + [json.dumps(outline), _grouped(snapshot, outline["queries"])]
                 + [_selection(sid) for sid in publication]
                 + [json.dumps({"text": bodies[sid]}) for sid in outline["writeOrder"]]
                 + [blocked if sid == "s4" else passed for sid in publication]
                 + [json.dumps({"text": repaired})] + [passed] * (len(publication) + 1))
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    assert pipeline.state["sections"]["s4"]["text"] == repaired
    assert all(pipeline.state["sections"][sid]["text"] == bodies[sid] for sid in publication if sid != "s4")
    facts = [call[-1]["content"] for call in transport.calls
             if call[-1]["content"].startswith("Stage: fact_check\n")]
    # Вся статья проверена в первом проходе, затем только новое тело s4:
    # принятые фактчеки неизменённых разделов переиспользованы.
    assert len(facts) == 8 + 1
    assert "A recommendation or a selection criterion is not a fact" in facts[0]
    # Сводный раздел опирается на доказанное в статье, а не на чужую цитату.
    assert "may rest a fact another section of this article already supports" in facts[0]
    assert not any(
        "SECTION ID: s2\n" in prompt and repaired in prompt for prompt in facts
    )
    related = [prompt for prompt in facts if "SECTION ID: s3\n" in prompt]
    assert len(related) == 1 and repaired not in related[0]
    # Правка получает точное предложение и меняет только необходимое.
    repair = [call[-1]["content"] for call in transport.calls
              if call[-1]["content"].startswith("Stage: section_repair\n")][0]
    assert f'Sentence at fault: "{sentence}"' in repair
    assert "copy every other sentence verbatim" in repair
    # Независимый s8 проверен до правки и не перепроверяется: его вердикт
    # держится, а согласие всей статьи — работа редакционной вычитки ниже.
    related = [prompt for prompt in facts if "SECTION ID: s8\n" in prompt]
    assert len(related) == 1 and repaired not in related[0]
    editors = [call[-1]["content"] for call in transport.calls
               if call[-1]["content"].startswith("Stage: editor_review\n")]
    assert len(editors) == 1
    # Бриф доходит до вычитки без дублирующего JSON выбора доказательств:
    # цитаты напечатаны ниже него, сам JSON не несёт новых требований.
    assert _review_brief(pipeline.state["briefText"]) in editors[-1]
    assert repaired in editors[-1] and all(bodies[sid] in editors[-1] for sid in publication if sid != "s4")
    assert result["draft"]["artifactVersionId"] in result["checks"]["artifactVersionIds"]


@pytest.mark.parametrize("verdict", [
    {"result": "passed", "note": "bad", "issues": [{"sectionId": "s1", "problem": "unsupported"}]},
    {"result": "blocked", "note": "bad", "issues": []},
])
def test_auto_factcheck_failure_cannot_be_overruled_by_editor(project: KapProject, verdict: dict) -> None:
    page_id = _page_with_candidates(project, "https://example.com/factcheck-must-block")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    responses = _responses(project, page_id, draft=True, auto=True)
    responses[-2] = json.dumps(verdict)
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    result = pipeline.run()
    assert result["checks"]["result"] == "blocked"
    assert not result["checks"]["repairable"]
    assert not any(call[-1]["content"].startswith("Stage: section_repair\n")
                   for call in pipeline.transport.calls)
    assert not any(call[-1]["content"].startswith("Stage: editor_review\n")
                   for call in pipeline.transport.calls)


def test_auto_factcheck_unknown_section_stops_before_editor(project: KapProject) -> None:
    from keyassort.content_authoring import AuthoringResponseError

    page_id = _page_with_candidates(project, "https://example.com/factcheck-unknown")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    responses = _responses(project, page_id, draft=True, auto=True)
    responses[-2] = json.dumps({"result": "blocked", "note": "bad", "issues": [
        {"sectionId": "s999", "problem": "not this article"}
    ]})
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    with pytest.raises(AuthoringResponseError, match="section address"):
        pipeline.run()
    assert not any(call[-1]["content"].startswith("Stage: editor_review\n")
                   for call in pipeline.transport.calls)


def test_edited_map_cannot_replace_evidence_attribution(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/edited-map-evidence")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(
        _responses(project, page_id, draft=True, auto=True)))
    pipeline.run()
    binding = pipeline._registered_brief_view()
    edited = binding["map"]
    edited["evidence"][0]["product"] = "Another product"
    ArtifactService(project).register(page_id, "map", "map.json", json.dumps(edited),
                                      task_id=task["taskId"])
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringBlocked, match="evidence"):
        resumed.run()
    assert resumed.transport.calls == []


def test_neutral_service_sentence_is_not_an_own_product_promise(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/neutral-service")
    task = _capture(project, page_id, "draft")
    responses = _responses(project, page_id, draft=True)
    snapshot = ContentService(project).latest_snapshot(page_id)
    responses[-2] = json.dumps({"text": _section_body(snapshot) + (
        " The limitation is about the service, not about whether you can register the name."
    )})
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    result = pipeline.run()
    assert result["checks"]["deterministic"]["ok"] is True
    assert result["checks"]["result"] == "passed"
    assert TaskService(project).get_task(task["taskId"])["state"] == "succeeded"


def test_conditional_capability_is_not_a_product_promise(
    project: KapProject,
) -> None:
    """KA-AUTO-04 boundary: a criterion asks, a promise asserts."""
    page_id = _page_with_candidates(project, "https://example.com/conditional-cap")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    assert pipeline._product_promises(
        "The broader test is whether the tool can serve small teams."
    ) == []
    assert pipeline._product_promises(
        "It depends on whether the product will scale with headcount."
    ) == []
    assert pipeline._product_promises("The tool can schedule every appointment.")
    assert pipeline._product_promises("Our product can book clients automatically.")


def test_conditional_clause_does_not_hide_own_product_promise(project: KapProject) -> None:
    page_id = _page_with_candidates(project, "https://example.com/conditional-promise")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    assert pipeline._product_promises("Our product can schedule appointments if you subscribe.")
    assert pipeline._product_promises("If the tool can handle requests, our product can help.")
    assert not pipeline._product_promises("Ask whether the tool can support a larger team.")


def test_named_product_before_generic_subject_is_not_our_promise(
    project: KapProject,
) -> None:
    """KA-AUTO-04 boundary: a sentence about a named product describes it."""
    page_id = _page_with_candidates(project, "https://example.com/named-product")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.state["sourceMaps"] = {
        f"s{index}": {"entities": [f"Vendor{index}"] * 3} for index in range(6)
    }
    pipeline.state["sourceMaps"]["s9"] = {"entities": ["Setmore"]}
    # Седьмой по упоминаниям продукт вне _known_products, но блок не ложный.
    assert "Setmore" not in pipeline._known_products()
    assert pipeline._product_promises(
        "Setmore lists a free plan for up to 4 users; it also says the product "
        "provides 24/7 automated online booking, reminders, and payments."
    ) == []
    # Без поименованного референта родовое подлежащее — наше обещание.
    assert pipeline._product_promises("The tool can schedule every appointment.")
    # «our product» остаётся обещанием и рядом с чужим продуктом.
    assert pipeline._product_promises(
        "Setmore is cheaper, but our product can book clients automatically."
    )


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
    # The chunk is re-asked once; a model that insists still fails the source.
    transport = FakeChatTransport(
        [_reading_with_claim("rumour"), _reading_with_claim("rumour")]
        + [_reading() for _ in range(4)]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    with pytest.raises(AuthoringError, match="unknown claim type"):
        pipeline.read_all()
    assert len(transport.calls) == 2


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


@pytest.mark.parametrize("body", [
    "Our product can analyse thousands of keywords efficiently.",
    "The service can analyse thousands of keywords efficiently.",
    "Our product, using its own index, can analyse thousands of keywords efficiently.",
])
def test_unsupported_product_promise_blocks_self_check(
    project: KapProject, body: str,
) -> None:
    """KA-AUTO-04: обещание о нашем продукте без product_fact блокирует черновик."""
    page_id = _page_with_candidates(project, "https://example.com/auto-promise")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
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
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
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
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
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
    # The saved intent is not requested again after local-save recovery.
    stages = [call[-1]["content"].split("\n", 1)[0] for call in transport.calls]
    assert stages == (["Stage: reader_intent"] + ["Stage: reading"] * 5
                      + ["Stage: outline", "Stage: dispose", "Stage: select_evidence", "Stage: self_check"])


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
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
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
    monkeypatch.setattr(transport, "count_input_tokens", lambda _messages, **_kwargs: 10, raising=False)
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
    monkeypatch.setattr(transport, "count_input_tokens", lambda _messages, **_kwargs: 10, raising=False)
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
    monkeypatch.setattr(transport, "count_input_tokens", lambda _messages, **_kwargs: 10, raising=False)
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
    from keyassort.content_llm import OpenAIChatTransport

    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/budget-local")
    snapshot_id = ContentService(project).latest_snapshot(page_id)["inputSnapshotId"]
    task = _pipeline_task(page_id, snapshot_id)
    profile, budget, batch_id = _budget_scope(project, page_id, snapshot_id)
    opener = _CountingOpener(b"{}")
    transport = OpenAIChatTransport(profile, secret="test-secret", opener=opener)
    monkeypatch.setattr(transport, "count_input_tokens", lambda _messages, **_kwargs: 10, raising=False)
    pipeline = AuthoringPipeline(project, task, transport=transport, budget=budget)
    # 99999 exceeds the pinned profile ceiling: rejected before any reservation.
    with pytest.raises(AuthoringBlocked):
        pipeline._call("reading", "read it", "DATA", max_output_tokens=99999)
    assert opener.calls == 0
    ledger = BatchService(project).ledger(batch_id).snapshot()
    assert ledger["used"] == 0
    assert ledger["held"] == 0
    assert ledger["unknown"] == 0


def test_one_external_link_is_rendered_once_per_article() -> None:
    """Внешняя ссылка живёт в статье один раз: люди не повторяют её в каждом
    блоке текста (rX-r2k: 64 ссылки на 4 источника)."""
    from keyassort.content_authoring_common import render_parts

    sections = [
        {"sectionId": "s1", "heading": "First", "level": 2},
        {"sectionId": "s2", "heading": "Second", "level": 2},
    ]
    records = {
        "s1": {"text": "See [HubSpot](https://www.hubspot.com/products/crm) plans."},
        "s2": {
            "text": (
                "Claims ([HubSpot page](https://www.hubspot.com/products/crm)) "
                "stay, and [Zoho](https://www.zoho.com/crm/) appears once."
            )
        },
    }
    text = render_parts(sections, records)
    assert text.count("](https://www.hubspot.com/products/crm)") == 1
    assert text.count("](https://www.zoho.com/crm/)") == 1
    # Повтор убран целиком: ни ссылки, ни якоря, пустых скобок нет.
    assert "HubSpot page" not in text
    assert "Claims stay," in text
    assert "()" not in text
