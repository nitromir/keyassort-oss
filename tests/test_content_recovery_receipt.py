"""Recovery receipts for paid LLM calls (review section 2).

Each test pins one way a paid answer used to be lost or paid for twice:

- a pause confirmed while a paid call was open must not resume into a second
  charge, it must return to the explicit ``retry_unknown(allow_paid=True)``;
- a second worker must not confirm a control that the live owner still has in
  flight, and a finished record must never become ``paused`` again;
- an answer whose ledger write failed is charged once from its receipt and is
  never requested again, while an unwritable receipt keeps the reservation.

Only the synthetic project fixture, the fake reader and the fake LLM transport
are used: no network, no Jina, no real provider.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_content_authoring import _responses
from test_content_recheck_fixes import (
    _auto_task_at_authoring,
    _read_task_record,
    _rewrite_task,
    _wait,
)

from keyassort import content_batch
from keyassort import content_tasks
from keyassort.content_batch import BatchService
from keyassort.content_llm import FakeChatTransport, LLMError
from keyassort.content_tasks import TaskError, TaskService, TaskWorker


def _task_path(project, task_id: str) -> Path:
    return Path(str(project.path) + ".content") / "tasks" / f"{task_id}.json"


def _receipts_path(project, task_id: str) -> Path:
    return (
        Path(str(project.path) + ".content") / "authoring" / f"{task_id}.payments.json"
    )


def _checkpoint_path(project, task_id: str) -> Path:
    return Path(str(project.path) + ".content") / "authoring" / f"{task_id}.json"


def _ledger(project) -> dict:
    batches = BatchService(project).list()["batches"]
    assert batches, "the run must be accounted by a durable batch"
    return batches[0]["ledger"]


def _entries(ledger: dict) -> list[dict]:
    return list(ledger.get("entries") or [])


def _baseline(project) -> tuple[set[str], int, int]:
    """Ledger state the fixture bootstrap already wrote, if it got that far."""
    batches = BatchService(project).list()["batches"]
    ledger = (batches[0]["ledger"] if batches else {}) or {}
    known = {entry["operationId"] for entry in ledger.get("entries") or []}
    return known, int(ledger.get("used") or 0), int(ledger.get("held") or 0)


def _new_operations(project, known: set[str]) -> list[dict]:
    return [
        entry
        for entry in _entries(_ledger(project))
        if entry["operationId"] not in known
    ]


class _HookedTransport(FakeChatTransport):
    """Fake transport that runs one callback while the request is in flight."""

    def __init__(self, responses, hook=None) -> None:
        super().__init__(responses)
        self.hook = hook

    def complete(self, messages, *, max_output_tokens=None):
        hook, self.hook = self.hook, None
        if hook is not None:
            hook()
        return super().complete(messages, max_output_tokens=max_output_tokens)


def test_pause_during_a_paid_call_needs_an_explicit_paid_retry(
    project, monkeypatch
) -> None:
    """A pause over an open call keeps its reservation and its one send."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id, task = _auto_task_at_authoring(project, "https://example.com/paid-pause")
    service = TaskService(project)
    task_id = task["taskId"]
    known, used_before, held_before = _baseline(project)

    responses = _responses(project, page_id, auto=True)
    responses[0] = LLMError(
        "timed out; delivery unknown",
        kind="timeout",
        dispatched=True,
        delivery_uncertain=True,
    )
    transport = _HookedTransport(responses, hook=lambda: service.request_pause(task_id))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: transport
    )
    worker.start()
    try:
        paused = _wait(service, task_id, ("paused", "waiting_user"))
    finally:
        worker.stop()

    assert paused["state"] == "paused", paused
    assert paused["failureKind"] == "timeout", paused
    operation = _read_task_record(project, task_id)["authoringOperation"]
    assert operation and operation["operationId"], operation
    ledger = _ledger(project)
    operations = _new_operations(project, known)
    assert len(transport.calls) == 1
    assert [item["operationId"] for item in operations] == [operation["operationId"]]
    assert operations[0]["state"] == "unknown"
    assert ledger["held"] == held_before + operations[0]["reserved"]
    assert ledger["used"] == used_before

    # A plain resume must not turn the unknown delivery into a second send.
    resumed = service.resume(task_id)
    assert resumed["state"] == "waiting_user", resumed
    assert resumed["failureKind"] == "timeout", resumed
    assert resumed["authoringRecovery"]["action"] == "retry_unknown", resumed
    assert len(transport.calls) == 1
    assert _ledger(project)["held"] == ledger["held"]

    with pytest.raises(TaskError, match="confirm"):
        service.recover(task_id, "retry_unknown")
    confirmed = service.recover(task_id, "retry_unknown", allow_paid=True)
    assert confirmed["state"] == "waiting_agent", confirmed
    record = _read_task_record(project, task_id)
    retry = record["authoringRetry"]
    assert retry["retryOf"] == operation["operationId"], retry
    assert retry["retryId"] and retry["retryId"] != retry["retryOf"], retry
    assert record["authoringOperation"] is None

    # The explicit attempt is a new paid operation that names the original.
    retry_transport = FakeChatTransport(_responses(project, page_id, auto=True))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: retry_transport
    )
    worker.start()
    try:
        final = _wait(service, task_id, ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", (final["failureKind"], final["failureReason"])

    ledger = _ledger(project)
    after = {entry["operationId"]: entry for entry in _entries(ledger)}
    assert after[operation["operationId"]]["state"] == "unknown"
    assert ledger["held"] == held_before + operations[0]["reserved"]
    receipts = json.loads(_receipts_path(project, task_id).read_text(encoding="utf-8"))[
        "receipts"
    ]
    linked = [
        receipt
        for receipt in receipts.values()
        if receipt.get("retryOf") == operation["operationId"]
    ]
    assert linked, receipts
    assert {item["retryId"] for item in linked} == {retry["retryId"]}
    assert {item["operationId"] for item in linked} == (
        set(after) - known - {operation["operationId"]}
    )


def test_second_worker_never_confirms_the_owners_cancel(project, monkeypatch) -> None:
    """B sees cancelling while A waits; only A writes the terminal state."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id, task = _auto_task_at_authoring(project, "https://example.com/two-workers")
    service = TaskService(project)
    task_id = task["taskId"]
    known, used_before, held_before = _baseline(project)
    record_path = _task_path(project, task_id)
    seen: dict[str, str] = {}

    def cancel_and_peek() -> None:
        service.request_cancel(task_id)
        seen["before"] = _read_task_record(project, task_id)["state"]
        bystander = TaskWorker(
            project.path,
            interval=0.02,
            llm_transport_factory=lambda _p: pytest.fail(
                "a bystander must never run the article"
            ),
        )
        bystander._process_task(record_path)
        seen["after"] = _read_task_record(project, task_id)["state"]

    transport = _HookedTransport(
        _responses(project, page_id, auto=True), hook=cancel_and_peek
    )
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: transport
    )
    worker.start()
    try:
        final = _wait(
            service, task_id, ("cancelled", "paused", "waiting_user", "succeeded")
        )
    finally:
        worker.stop()

    assert seen == {"before": "cancelling", "after": "cancelling"}, seen
    assert final["state"] == "cancelled", (final["state"], final["failureReason"])
    operations = _new_operations(project, known)
    ledger = _ledger(project)
    assert len(transport.calls) == 1
    assert len(operations) == 1
    assert operations[0]["state"] == "settled"
    assert operations[0]["actual"] > 0
    assert ledger["used"] == used_before + operations[0]["actual"]
    assert ledger["held"] == held_before and ledger["unknown"] == 0


def test_a_pause_never_overwrites_a_finished_record(project, monkeypatch) -> None:
    """The stale acknowledgement path cannot resurrect a cancelled task."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    _, task = _auto_task_at_authoring(project, "https://example.com/terminal-pause")
    task_id = task["taskId"]
    _rewrite_task(
        project, task_id, state="cancelled", phase="cancelled", requestedState=None
    )
    worker = TaskWorker(project.path)
    worker._ack_pause(_read_task_record(project, task_id))
    assert _read_task_record(project, task_id)["state"] == "cancelled"


def test_answer_is_charged_once_when_the_ledger_write_fails(
    project, monkeypatch
) -> None:
    """local_save records the received answer instead of paying again."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id, task = _auto_task_at_authoring(project, "https://example.com/ledger-write")
    service = TaskService(project)
    task_id = task["taskId"]
    known, used_before, held_before = _baseline(project)

    real = content_batch._atomic_json
    fails = {"left": 1}

    def flaky(path, payload):
        entries = ((payload or {}).get("ledger") or {}).get("entries") or {}
        # Only the operation this test just created: the fixture bootstrap may
        # already have settled an earlier one in the same ledger.
        settling = any(
            str(entry.get("operationId")) not in known
            and str(entry.get("state")) in ("settled", "unknown")
            for entry in entries.values()
        )
        if settling and fails["left"]:
            fails["left"] -= 1
            raise OSError("the ledger write failed")
        return real(path, payload)

    monkeypatch.setattr(content_batch, "_atomic_json", flaky)
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: transport
    )
    worker.start()
    try:
        blocked = _wait(service, task_id, ("waiting_user",))
    finally:
        worker.stop()

    assert blocked["state"] == "waiting_user", blocked
    assert blocked["failureKind"] == "payment_save_failed", (
        blocked["failureKind"],
        blocked["failureReason"],
        len(transport.calls),
    )
    assert blocked["authoringRecovery"]["action"] == "local_save", blocked
    payment = _read_task_record(project, task_id)["authoringPayment"]
    assert payment and payment["operationId"] and payment["actual"] > 0, payment
    assert len(transport.calls) == 1
    ledger = _ledger(project)
    operations = _new_operations(project, known)
    assert [item["operationId"] for item in operations] == [payment["operationId"]]
    assert ledger["used"] == used_before
    assert ledger["held"] == held_before + operations[0]["reserved"]

    monkeypatch.setattr(content_batch, "_atomic_json", real)
    recovered = service.recover(task_id, "local_save")
    ledger = _ledger(project)
    assert ledger["used"] == used_before + payment["actual"], ledger
    assert ledger["held"] == held_before and ledger["unknown"] == 0, ledger
    assert len(transport.calls) == 1
    # The received answer is applied to its own stage instead of being lost:
    # the same task continues from the checkpoint the replay just wrote.
    assert recovered["state"] == "waiting_agent", recovered
    assert _read_task_record(project, task_id)["authoringPayment"] is None
    checkpoint = json.loads(
        _checkpoint_path(project, task_id).read_text(encoding="utf-8")
    )
    assert checkpoint["readerIntent"]["question"] == (
        "Which option fits the reader's work?"
    )
    assert payment["operationId"] in checkpoint["receivedApplications"]
    # Applied text is dropped from the receipt; the cost stays for the record.
    receipts = json.loads(_receipts_path(project, task_id).read_text(encoding="utf-8"))[
        "receipts"
    ]
    assert "received" not in receipts[payment["operationId"]]

    # Repeating the same completion with the same spend is not a second charge.
    batch_id = BatchService(project).list()["batches"][0]["batchId"]
    BatchService(project).settle(
        batch_id, payment["operationId"], actual=payment["actual"]
    )
    ledger = _ledger(project)
    assert ledger["used"] == used_before + payment["actual"], ledger
    assert ledger["held"] == held_before, ledger
    assert len(_new_operations(project, known)) == 1


def test_an_unwritable_receipt_keeps_the_repeat_blocked(project, monkeypatch) -> None:
    """Without a receipt the previous reservation still holds the repeat."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id, task = _auto_task_at_authoring(
        project, "https://example.com/receipt-write"
    )
    service = TaskService(project)
    task_id = task["taskId"]
    known, used_before, held_before = _baseline(project)

    real = content_tasks._atomic_write

    def flaky(path, payload):
        if str(path).endswith(".payments.json"):
            raise OSError("the receipt write failed")
        return real(path, payload)

    monkeypatch.setattr(content_tasks, "_atomic_write", flaky)
    transport = FakeChatTransport(_responses(project, page_id, auto=True))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: transport
    )
    worker.start()
    try:
        blocked = _wait(service, task_id, ("waiting_user",))
    finally:
        worker.stop()

    assert blocked["failureKind"] == "payment_save_failed", blocked
    # Nothing was stored, so no action is offered and none is invented.
    assert blocked["authoringRecovery"] == {
        "kind": "payment_save_failed",
        "stage": "authoring",
        "available": False,
        "action": None,
    }, blocked["authoringRecovery"]
    record = _read_task_record(project, task_id)
    assert record["authoringPayment"] is None
    receipts_file = _receipts_path(project, task_id)
    receipts = (
        json.loads(receipts_file.read_text(encoding="utf-8"))["receipts"]
        if receipts_file.exists()
        else {}
    )
    ledger = _ledger(project)
    operations = _new_operations(project, known)
    assert len(operations) == 1 and operations[0]["state"] == "reserved"
    assert operations[0]["operationId"] not in receipts
    assert ledger["used"] == used_before
    assert ledger["held"] == held_before + operations[0]["reserved"]
    assert len(transport.calls) == 1
    with pytest.raises(TaskError, match="no longer available"):
        service.recover(task_id, "local_save")
