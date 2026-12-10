"""The production worker reaches its transport instead of stopping before it."""

from __future__ import annotations

import json

import pytest

from keyassort.content_llm import (
    LLMError,
    LLMProfile,
    OpenAIChatTransport,
    fits_call,
    input_token_upper_bound,
)
from keyassort.content_tasks import FakeReaderProvider, TaskService, TaskWorker
from test_content_tasks import _page_with_candidates, _wait


def _profile(**overrides) -> LLMProfile:
    values = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "timeout_seconds": 10,
        "max_output_tokens": 1200,
        "context_window_tokens": 130000,
    }
    values.update(overrides)
    return LLMProfile(**values).validate()


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, _size: int = -1) -> bytes:
        return self._body

    def close(self) -> None:
        return None


def _chat(text: str, *, prompt: int = 10, completion: int = 5) -> _Response:
    return _Response(
        json.dumps(
            {
                "model": "model-1",
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "total_tokens": prompt + completion,
                },
            }
        ).encode("utf-8")
    )


def test_production_transport_counts_with_a_documented_upper_bound() -> None:
    transport = OpenAIChatTransport(_profile(), secret="secret", opener=lambda *_: None)
    messages = [{"role": "user", "content": "Read this source body."}]
    count = transport.count_input_tokens(messages, max_output_tokens=900)
    assert transport.token_count_kind == "upper_bound"
    assert count == input_token_upper_bound(messages)
    # Never below a plausible token count for the same text.
    assert count >= len("Read this source body.") // 4


@pytest.mark.parametrize(
    "text",
    [
        "Which free booking plan suits a small studio?",
        "\u042f\u043a\u0438\u0439 \u0431\u0435\u0437\u043a\u043e\u0448\u0442\u043e\u0432\u043d\u0438\u0439 \u0442\u0430\u0440\u0438\u0444 \u043f\u0456\u0434\u0445\u043e\u0434\u0438\u0442\u044c \u0441\u0442\u0443\u0434\u0456\u0457?",
        "\u042f\u043a\u043e\u0439 \u0431\u0435\u0441\u043f\u043b\u0430\u0442\u043d\u044b\u0439 \u0442\u0430\u0440\u0438\u0444 \u043f\u043e\u0434\u0445\u043e\u0434\u0438\u0442 \u0441\u0442\u0443\u0434\u0438\u0438?",
        "Welcher kostenlose Tarif passt zu einem kleinen Studio?",
        "\u091b\u094b\u091f\u0947 \u0938\u094d\u091f\u0942\u0921\u093f\u092f\u094b \u0915\u0947 \u0932\u093f\u090f \u0915\u094c\u0928 \u0938\u093e \u092e\u0941\u092b\u094d\u0924 \u092a\u094d\u0932\u093e\u0928 \u0939\u0948?",
    ],
)
def test_upper_bound_covers_every_page_language(text: str) -> None:
    transport = OpenAIChatTransport(_profile(), secret="secret", opener=lambda *_: None)
    messages = [
        {"role": "system", "content": "Return JSON."},
        {"role": "user", "content": text},
    ]
    count = transport.count_input_tokens(messages, max_output_tokens=900)
    assert count >= len(text.encode("utf-8"))
    assert fits_call(_profile(), count, 900) is True
    huge = [{"role": "user", "content": "x" * 200_000}]
    assert fits_call(_profile(), input_token_upper_bound(huge), 900) is False


def test_declared_counter_replaces_the_bound_and_is_labelled() -> None:
    seen = {}

    def counter(messages, *, max_output_tokens):
        seen["output"] = max_output_tokens
        return 42

    transport = OpenAIChatTransport(
        _profile(), secret="secret", opener=lambda *_: None, token_counter=counter
    )
    assert transport.token_count_kind == "declared"
    assert (
        transport.count_input_tokens(
            [{"role": "user", "content": "x"}], max_output_tokens=900
        )
        == 42
    )
    assert seen["output"] == 900


def test_worker_sends_through_the_production_transport(project, monkeypatch) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id = _page_with_candidates(project, "https://example.com/production-transport")
    service = TaskService(project)
    profile = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "timeout_seconds": 10,
        "max_output_tokens": 1200,
        "context_window_tokens": 130000,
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
    intent = json.dumps(
        {
            "question": "Which booking plan suits the reader?",
            "action": "Choose a plan",
            "boundary": "Client booking, not staff rostering",
            "examples": [],
        }
    )
    bodies = []

    def opener(request, _timeout):
        bodies.append(json.loads(request.data.decode("utf-8")))
        if len(bodies) == 1:
            return _chat(intent)
        raise OSError("synthetic network failure")

    def factory(profile_value):
        return OpenAIChatTransport(profile_value, secret="test-secret", opener=opener)

    worker = TaskWorker(
        project.path,
        provider=FakeReaderProvider(delay=0),
        interval=0.02,
        llm_transport_factory=factory,
    )
    worker.start()
    try:
        final = _wait(
            service, task["taskId"], ("waiting_user", "completed", "cancelled")
        )
    finally:
        worker.stop()
    # The first paid stage left the process: no pre-send token-count block.
    assert bodies, final
    assert bodies[0]["messages"][-1]["content"].startswith("Stage: reader_intent\n")
    assert bodies[0]["max_tokens"] == 1200
    assert final.get("failureKind") != "input_token_count_unavailable"
    events = service.read_events(task["taskId"])["events"]
    messages = " ".join(str(item.get("detail") or "") for item in events)
    assert "input token count is unavailable" not in messages


def test_call_reserves_input_plus_output_and_traces_the_units(project) -> None:
    from keyassort.content_authoring import AuthoringBlocked, AuthoringPipeline
    from keyassort.content import ContentService

    page_id = _page_with_candidates(project, "https://example.com/reserve-units")
    snapshot_id = ContentService(project).latest_snapshot(page_id)["inputSnapshotId"]
    task = {
        "taskId": "reserve" * 5 + "ab",
        "pageId": page_id,
        "plan": {
            "inputSnapshotId": snapshot_id,
            "executionMode": "auto",
            "attempts": [],
        },
        "attempts": [],
    }

    class Transport:
        profile = _profile()
        token_count_kind = "upper_bound"

        def __init__(self, count):
            self.count = count
            self.calls = 0

        def count_input_tokens(self, messages, *, max_output_tokens):
            return self.count

        def complete(self, messages, *, max_output_tokens=None):
            self.calls += 1
            raise AssertionError("must not dispatch")

    class Budget:
        def __init__(self):
            self.reservations = []

        def reserve(self, stage, amount):
            self.reservations.append((stage, amount))
            return "op"

        def settle(self, operation, amount):
            return None

    transport, budget = Transport(119100), Budget()
    pipeline = AuthoringPipeline(project, task, transport=transport, budget=budget)
    assert budget.reservations == []
    # The stub transport fails after the reservation was taken.
    with pytest.raises(LLMError):
        pipeline._call("reading", "instruction", "payload", max_output_tokens=900)
    assert budget.reservations == [("reading", 120000)]
    trace = pipeline.state["stageTrace"][-1]
    assert trace["inputUpper"] == 119100 and trace["inputKind"] == "upper_bound"
    assert trace["output"] == 900 and trace["reserved"] == 120000
    assert trace["wireBytes"] > 0

    refused = Transport(119101)
    pipeline = AuthoringPipeline(project, task, transport=refused, budget=budget)
    with pytest.raises(AuthoringBlocked, match="119101"):
        pipeline._call("reading", "instruction", "payload", max_output_tokens=900)
    assert refused.calls == 0
    assert len(budget.reservations) == 1
