"""text-quality 4.3: писатель догребает чанки полных тел по RETRIEVE."""

from __future__ import annotations

import json
import re

from keyassort.content import ContentService
from keyassort.content_authoring import AuthoringPipeline, _json_object
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import (
    _capture,
    _outline,
    _page_with_candidates,
    _reading,
)


def test_a_raw_newline_inside_a_json_string_is_accepted() -> None:
    answer = '{"text":"first line\nsecond line"}'
    assert _json_object(answer, "section") == {"text": "first line\nsecond line"}


def test_retrieve_lines_are_stripped_before_the_json_is_parsed() -> None:
    answer = 'RETRIEVE: pricing table\nRETRIEVE: booking limits\n{"text":"body"}'
    assert _json_object(answer, "section") == {"text": "body"}


def _pipeline(project, answers):
    """Тела длиннее доли бюджета: бриф их усекает, ретрив читает целиком."""
    page_id = _page_with_candidates(project, "https://example.com/retrieval")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    responses = [_reading() for _ in range(5)] + [_outline(snapshot)] + answers
    pipeline = AuthoringPipeline(
        project, task, transport=FakeChatTransport(responses)
    )
    pipeline.read_all()
    # Одно тело раздуваем сверх доли: метка усечения попадает в бриф.
    source_id = pipeline.source_ids[0]
    path = pipeline.sources.root / source_id / "clean.md"
    path.write_text(
        ("Fake retained body with pricing details. " * 4000), encoding="utf-8"
    )
    pipeline._bodies_are_truncated()
    return pipeline


def _section_calls(pipeline) -> list[str]:
    """Тексты вызовов секции: инструкция лежит во втором сообщении."""
    return [
        call[-1]["content"]
        for call in pipeline.transport.calls
        if "Stage: section" in call[-1]["content"]
    ]


def test_a_retrieve_request_gets_a_second_call_with_provenance(project) -> None:
    pipeline = _pipeline(
        project,
        [
            'RETRIEVE: pricing details\n{"text":"first"}',
            json.dumps({"text": "second"}),
        ],
    )
    assert pipeline._bodies_are_truncated() is True
    pipeline.sections()
    calls = _section_calls(pipeline)
    assert len(calls) == 2
    assert "RETRIEVE: <query>" in calls[0]
    block = calls[1].split("RETRIEVED CHUNKS:")[1]
    assert re.search(r"\[[^\]]+, \d+\]", block)
    assert "pricing details" in block.lower()
    metrics = pipeline.state["runMetrics"]["retriev"]
    assert metrics["queries"] == 1
    assert metrics["chunks"] >= 1


def test_without_retrieve_lines_there_is_one_call(project) -> None:
    pipeline = _pipeline(project, [json.dumps({"text": "only"})])
    pipeline.sections()
    assert len(_section_calls(pipeline)) == 1
    assert "retriev" not in (pipeline.state.get("runMetrics") or {})


def test_the_chunk_budget_is_not_exceeded(project) -> None:
    pipeline = _pipeline(project, [json.dumps({"text": "only"})])
    block, count = pipeline._retrieved_chunks(["pricing details"])
    assert count <= 3
    assert len(block) <= 4000 + 64
