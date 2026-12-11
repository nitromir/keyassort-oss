"""Обрезанный reading_overview повторяется с поднятым полом капа."""

from __future__ import annotations

import json

from keyassort.content_authoring import AuthoringPipeline
from keyassort.content_llm import ChatResult, FakeChatTransport, LLMProfile
from test_content_authoring import _capture, _page_with_candidates, _reading


class _TruncatingTransport(FakeChatTransport):
    """Первый ответ обрезан, дальше — полные."""

    def __init__(self, responses):
        super().__init__(responses)
        self.truncated_once = False

    def complete(self, messages, *, max_output_tokens=None):
        if not self.truncated_once and "Stage: reading_overview" in messages[-1][
            "content"
        ]:
            self.truncated_once = True
            self.calls.append([dict(item) for item in messages])
            return ChatResult(
                text="",
                input_tokens=10,
                output_tokens=max_output_tokens or 0,
                total_tokens=10 + (max_output_tokens or 0),
                model="fake",
                finish_reason="length",
                raw_usage=None,
            )
        return super().complete(messages, max_output_tokens=max_output_tokens)


def test_a_truncated_overview_is_asked_again(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/overview-retry")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    source_ids = list(pipeline.source_ids)
    assessment = json.loads(_reading())["assessment"]
    overview = json.dumps(
        {
            "sources": [
                {
                    "sourceVersionId": source_id,
                    "accepted": True,
                    "assessment": assessment,
                    "evidence": [],
                }
                for source_id in source_ids
            ]
        }
    )
    transport = _TruncatingTransport([overview])
    # Обзор считается только для транспорта с профилем и счётчиком токенов.
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1",
        model="fake",
        secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=32768,
        context_window_tokens=120000,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = {}
    pipeline._read_overview()
    # Обрезанный ответ не убил этап: обзор спрошен снова и разобран.
    assert transport.truncated_once is True
    assert len(transport.calls) == 2
