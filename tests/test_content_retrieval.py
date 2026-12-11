"""text-quality 4.3: писатель догребает чанки полных тел по RETRIEVE."""

from __future__ import annotations

import json

from keyassort.content import ContentService
from keyassort.content_authoring import AuthoringPipeline, _json_object
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import (
    _capture,
    _outline,
    _page_with_candidates,
    _reading,
)


def test_retrieve_lines_are_stripped_before_the_json_is_parsed() -> None:
    answer = 'RETRIEVE: pricing table\nRETRIEVE: booking limits\n{"text":"body"}'
    assert _json_object(answer, "section") == {"text": "body"}


def _retrieval_pipeline(project, *, answers):
    page_id = _page_with_candidates(project, "https://example.com/retrieval")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    responses = [_reading() for _ in range(5)] + [_outline(snapshot)] + answers
    pipeline = AuthoringPipeline(
        project, task, transport=FakeChatTransport(responses)
    )
    pipeline.read_all()
    return pipeline, snapshot


def _section_calls(pipeline) -> list[str]:
    """Тексты вызовов секции: инструкция лежит во втором сообщении."""
    return [
        call[-1]["content"]
        for call in pipeline.transport.calls
        if "Stage: section" in call[-1]["content"]
    ]


def test_a_retrieve_request_gets_a_second_call_with_provenance(project) -> None:
    pipeline, snapshot = _retrieval_pipeline(
        project,
        answers=[
            'RETRIEVE: fake retained\n{"text":"first"}',
            json.dumps({"text": "second"}),
        ],
    )
    # Тела усечены только в брифе; полные тела читает ретрив.
    pipeline._bodies_are_truncated = lambda: True
    pipeline.sections()
    section_calls = _section_calls(pipeline)
    assert len(section_calls) == 2
    assert "RETRIEVED CHUNKS:" in section_calls[1]
    assert "[" in section_calls[1].split("RETRIEVED CHUNKS:")[1]


def test_without_retrieve_lines_there_is_one_call(project) -> None:
    pipeline, snapshot = _retrieval_pipeline(
        project, answers=[json.dumps({"text": "only"})]
    )
    pipeline._bodies_are_truncated = lambda: True
    pipeline.sections()
    assert len(_section_calls(pipeline)) == 1


def test_the_chunk_budget_is_not_exceeded(project) -> None:
    pipeline, snapshot = _retrieval_pipeline(
        project,
        answers=[
            'RETRIEVE: fake\nRETRIEVE: retained\nRETRIEVE: body\n{"text":"first"}',
            json.dumps({"text": "second"}),
        ],
    )
    pipeline._bodies_are_truncated = lambda: True
    chunks = pipeline._retrieved_chunks(["fake retained body"])
    assert chunks.count("]\n") <= 3
    assert len(chunks) <= 4000 + 64
