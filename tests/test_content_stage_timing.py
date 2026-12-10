"""Per-stage timing is recorded for every paid call."""

import time

from keyassort.content_authoring import AuthoringPipeline
from keyassort.content_llm import ChatResult, FakeChatTransport
from test_content_authoring import _capture, _responses
from test_content_tasks import _page_with_candidates


class _SlowTransport(FakeChatTransport):
    """A transport with a known delay, standing in for provider latency."""

    def __init__(self, responses, delay: float = 0.01) -> None:
        super().__init__(responses)
        self.delay = delay

    def complete(self, messages, *, max_output_tokens=None) -> ChatResult:
        time.sleep(self.delay)
        return super().complete(messages, max_output_tokens=max_output_tokens)


def test_every_stage_records_its_own_seconds(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/stage-timing")
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    transport = _SlowTransport(_responses(project, page_id, auto=True, draft=True))
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    rows = pipeline.state["stageTrace"]
    assert rows
    assert all("seconds" in row for row in rows)
    # A stage with a known delay must be measured, not rounded away.
    assert all(row["seconds"] >= 0.005 for row in rows)
    stages = {row["stage"] for row in rows}
    assert {"reader_intent", "reading", "outline", "section"} <= stages
    total = sum(row["seconds"] for row in rows)
    assert total >= 0.01 * len(rows)