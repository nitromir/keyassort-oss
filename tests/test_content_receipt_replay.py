"""Applying the paid answer that arrived before its ledger write failed (SS2).

``AuthoringPipeline._call`` settles a call before parsing it.  A settle that
fails used to leave the receipt holding only the operation, its stage and its
cost, so the received answer could only be paid for again or lost.  These
tests pin the replay:

- the answer is kept in the closed receipt file before the ledger write;
- a restart applies it to the same stage of the same task without a new HTTP;
- the ledger moves once, the hold is released and one result is on disk;
- a crash between applying and clearing the receipt replays idempotently;
- while it waits, neither ``accept_limits`` nor ``resume`` send it again;
- a receipt that cannot be written keeps the attempt blocked and honest.

Synthetic only: the fixture project, the fake reader and a local transport.
No network, no Jina, no real provider, no real database.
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

from keyassort import content_authoring
from keyassort import content_batch
from keyassort import content_tasks
from keyassort.content import ContentService
from keyassort.content_batch import BatchService
from keyassort.content_llm import FakeChatTransport
from keyassort.content_tasks import TaskError, TaskService, TaskWorker

# A question that can only come from the first paid answer.
QUESTION = "Which free booking tool keeps the client record and the deposit?"


def _content_dir(project) -> Path:
    return Path(str(project.path) + ".content")


def _receipts_path(project, task_id: str) -> Path:
    return _content_dir(project) / "authoring" / f"{task_id}.payments.json"


def _checkpoint_path(project, task_id: str) -> Path:
    return _content_dir(project) / "authoring" / f"{task_id}.json"


def _checkpoint(project, task_id: str) -> dict:
    path = _checkpoint_path(project, task_id)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _receipts(project, task_id: str) -> dict:
    path = _receipts_path(project, task_id)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["receipts"]


def _ledger(project) -> dict:
    batches = BatchService(project).list()["batches"]
    assert batches, "the run must be accounted by a durable batch"
    return batches[0]["ledger"]


def _baseline(project) -> tuple[set[str], int, int]:
    """Ledger state the fixture bootstrap already wrote, if it got that far."""
    batches = BatchService(project).list()["batches"]
    ledger = (batches[0]["ledger"] if batches else {}) or {}
    known = {entry["operationId"] for entry in ledger.get("entries") or []}
    return known, int(ledger.get("used") or 0), int(ledger.get("held") or 0)


def _new_operations(project, known: set[str]) -> list[dict]:
    return [
        entry
        for entry in _ledger(project).get("entries") or []
        if entry["operationId"] not in known
    ]


def _stage_of(call: list[dict]) -> str:
    head = str((call[-1] or {}).get("content") or "")
    if not head.startswith("Stage: "):
        return ""
    return head.split("\n", 1)[0][len("Stage: ") :]


def _stages(transport) -> list[str]:
    return [_stage_of(call) for call in transport.calls]


def _intent_answer(snapshot: dict, question: str = QUESTION) -> str:
    return json.dumps(
        {
            "question": question,
            "action": "Choose a booking tool for the studio",
            "boundary": "Client booking, not staff rostering",
            "examples": [
                {
                    "rowId": snapshot["rows"][0]["rowId"],
                    "decision": "include",
                    "reason": "client booking",
                }
            ],
        }
    )


def _answers(project, page_id: str, snapshot: dict, goal: str) -> list[str]:
    values = _responses(project, page_id, auto=True, draft=goal == "draft")
    values[0] = _intent_answer(snapshot)
    return values


def _break_ledger_write(monkeypatch, known: set[str]):
    """Fail exactly one ledger write for an operation this run created."""
    real = content_batch._atomic_json
    fails = {"left": 1}

    def flaky(path, payload):
        entries = ((payload or {}).get("ledger") or {}).get("entries") or {}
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
    return real


def _blocked_on_payment(project, monkeypatch, target: str, *, goal: str = "brief"):
    """Run until the first answer is received and its ledger write fails."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id, task = _auto_task_at_authoring(project, target, goal=goal)
    task_id = task["taskId"]
    known, used_before, held_before = _baseline(project)
    snapshot = ContentService(project).latest_snapshot(page_id)
    values = _answers(project, page_id, snapshot, goal)

    real_ledger = _break_ledger_write(monkeypatch, known)
    transport = FakeChatTransport(list(values))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: transport
    )
    worker.start()
    try:
        blocked = _wait(TaskService(project), task_id, ("waiting_user",))
    finally:
        worker.stop()
    assert blocked["failureKind"] == "payment_save_failed", (
        blocked["failureKind"],
        blocked["failureReason"],
        _stages(transport),
    )
    return {
        "page_id": page_id,
        "task_id": task_id,
        "known": known,
        "usedBefore": used_before,
        "heldBefore": held_before,
        "values": values,
        "transport": transport,
        "blocked": blocked,
        "realLedger": real_ledger,
    }


@pytest.mark.parametrize("goal", ["brief", "draft"])
def test_received_answer_is_applied_after_a_failed_ledger_write(
    project, monkeypatch, goal
) -> None:
    """One HTTP, one operation, one charge, one applied result on disk."""
    run = _blocked_on_payment(
        project, monkeypatch, f"https://example.com/receipt-replay-{goal}", goal=goal
    )
    task_id, transports = run["task_id"], run["transport"]
    service = TaskService(project)

    # The answer is on disk with its binding, and only one send happened.
    assert _stages(transports) == ["reader_intent"], _stages(transports)
    record = _read_task_record(project, task_id)
    payment = record["authoringPayment"]
    operation = payment["operationId"]
    received = _receipts(project, task_id)[operation]["received"]
    assert received["taskId"] == task_id
    assert received["operationId"] == operation
    assert received["stage"] == "reader_intent"
    assert received["inputDigest"]
    assert QUESTION in received["text"]
    assert received["finishReason"] in (None, "stop")
    assert received["actual"] == payment["actual"] and payment["actual"] > 0
    # The text stays in the closed receipt, never in the task record or events.
    assert QUESTION not in json.dumps(record, ensure_ascii=False)
    # The button contract: a replayable payment is available for local_save.
    assert run["blocked"]["authoringRecovery"] == {
        "kind": "payment_save_failed",
        "stage": "reader_intent",
        "available": True,
        "action": "local_save",
    }, run["blocked"]["authoringRecovery"]
    # Nothing is applied yet: the stage never reached its checkpoint.
    assert "readerIntent" not in _checkpoint(project, task_id)
    assert _ledger(project)["used"] == run["usedBefore"]
    assert _ledger(project)["held"] == run["heldBefore"] + payment["reserved"], _ledger(
        project
    )

    # A restarted process applies the same answer to the same task.
    restarted = TaskService(project)
    recovered = restarted.recover(task_id, "local_save")
    assert recovered["state"] == "waiting_agent", (
        recovered["state"],
        recovered["failureKind"],
        recovered["failureReason"],
    )
    assert recovered["authoringRecovery"] is None
    assert recovered["taskId"] == task_id
    ledger = _ledger(project)
    assert ledger["used"] == run["usedBefore"] + payment["actual"], ledger
    assert ledger["held"] == run["heldBefore"] and ledger["unknown"] == 0, ledger
    assert len(_new_operations(project, run["known"])) == 1
    assert _read_task_record(project, task_id)["authoringPayment"] is None

    checkpoint = _checkpoint(project, task_id)
    assert checkpoint["readerIntent"]["question"] == QUESTION
    mark = checkpoint["receivedApplications"][operation]
    assert mark["stage"] == "reader_intent"
    assert mark["inputDigest"] == received["inputDigest"]

    # The same task continues; the reading request carries the exact question.
    nxt = FakeChatTransport(list(run["values"][1:]))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: nxt
    )
    worker.start()
    try:
        final = _wait(service, task_id, ("succeeded", "waiting_user"))
    finally:
        worker.stop()
    assert final["state"] == "succeeded", (final["failureKind"], final["failureReason"])
    assert "reader_intent" not in _stages(nxt), _stages(nxt)
    readings = [call for call in nxt.calls if _stage_of(call) == "reading"]
    assert readings and QUESTION in readings[0][-1]["content"]
    # A paid once: one intent call in total, one intent operation in the ledger.
    assert (_stages(transports) + _stages(nxt)).count("reader_intent") == 1
    stages = [entry["stage"] for entry in _new_operations(project, run["known"])]
    assert stages.count("reader_intent") == 1, stages
    assert _ledger(project)["unknown"] == 0


def test_a_crash_between_applying_and_clearing_the_receipt_replays_once(
    project, monkeypatch
) -> None:
    """The second recovery finds the answer applied and never charges again."""
    run = _blocked_on_payment(project, monkeypatch, "https://example.com/receipt-crash")
    task_id = run["task_id"]
    service = TaskService(project)
    monkeypatch.setattr(content_batch, "_atomic_json", run["realLedger"])
    payment = _read_task_record(project, task_id)["authoringPayment"]
    operation = payment["operationId"]

    real_write = content_tasks._atomic_write
    broken = {"left": 1}

    def failing_task_write(path, payload):
        if Path(str(path)).name == f"{task_id}.json" and broken["left"]:
            broken["left"] -= 1
            raise OSError("the task record write failed")
        return real_write(path, payload)

    monkeypatch.setattr(content_tasks, "_atomic_write", failing_task_write)
    with pytest.raises(OSError):
        service.recover(task_id, "local_save")
    monkeypatch.setattr(content_tasks, "_atomic_write", real_write)

    # Applied on disk, receipt still there: the crash happened in between.
    checkpoint = _checkpoint(project, task_id)
    assert checkpoint["readerIntent"]["question"] == QUESTION
    assert _read_task_record(project, task_id)["authoringPayment"] is not None
    mark = json.dumps(checkpoint["receivedApplications"][operation], sort_keys=True)
    ledger = _ledger(project)
    assert ledger["used"] == run["usedBefore"] + payment["actual"]

    again = TaskService(project).recover(task_id, "local_save")
    assert again["state"] == "waiting_agent", (again["state"], again["failureReason"])
    ledger = _ledger(project)
    assert ledger["used"] == run["usedBefore"] + payment["actual"], ledger
    assert ledger["held"] == run["heldBefore"] and ledger["unknown"] == 0, ledger
    assert len(_new_operations(project, run["known"])) == 1
    assert _read_task_record(project, task_id)["authoringPayment"] is None
    # One applied result, unchanged by the repeat.
    repeated = _checkpoint(project, task_id)
    assert (
        json.dumps(repeated["receivedApplications"][operation], sort_keys=True) == mark
    )
    assert repeated["readerIntent"]["question"] == QUESTION
    # Both recoveries were local: the single send is the one that failed.
    assert _stages(run["transport"]) == ["reader_intent"]


def test_a_waiting_answer_is_not_sent_again_by_limits_or_resume(
    project, monkeypatch
) -> None:
    """accept_limits cannot re-arm the stage and resume applies, not resends."""
    run = _blocked_on_payment(project, monkeypatch, "https://example.com/receipt-guard")
    task_id = run["task_id"]
    service = TaskService(project)
    payment = _read_task_record(project, task_id)["authoringPayment"]

    with pytest.raises(TaskError, match="waiting to be applied"):
        service.recover(task_id, "accept_limits", reason="the pack is enough")
    assert _read_task_record(project, task_id)["state"] == "waiting_user"
    assert _stages(run["transport"]) == ["reader_intent"]
    assert _ledger(project)["used"] == run["usedBefore"]

    # A pause confirmed with the answer still unapplied resumes into applying it.
    _rewrite_task(project, task_id, state="paused", requestedState=None)
    resumed = service.resume(task_id)
    assert resumed["state"] == "waiting_agent", (
        resumed["state"],
        resumed["failureReason"],
    )
    assert _stages(run["transport"]) == ["reader_intent"], _stages(run["transport"])
    ledger = _ledger(project)
    assert ledger["used"] == run["usedBefore"] + payment["actual"]
    assert ledger["held"] == run["heldBefore"] and ledger["unknown"] == 0
    assert len(_new_operations(project, run["known"])) == 1
    assert _checkpoint(project, task_id)["readerIntent"]["question"] == QUESTION


def test_an_unwritable_ledger_receipt_leaves_the_attempt_blocked(
    project, monkeypatch
) -> None:
    """No receipt, no answer to apply: the stage stays blocked and honest."""
    monkeypatch.setenv("TEST_LLM_KEY", "test-secret")
    page_id, task = _auto_task_at_authoring(
        project, "https://example.com/receipt-unwritable"
    )
    task_id = task["taskId"]
    known, used_before, held_before = _baseline(project)
    snapshot = ContentService(project).latest_snapshot(page_id)
    values = _answers(project, page_id, snapshot, "brief")

    real = content_tasks._atomic_write

    def flaky(path, payload):
        if str(path).endswith(".payments.json"):
            raise OSError("the receipt write failed")
        return real(path, payload)

    monkeypatch.setattr(content_tasks, "_atomic_write", flaky)
    transport = FakeChatTransport(list(values))
    worker = TaskWorker(
        project.path, interval=0.02, llm_transport_factory=lambda _p: transport
    )
    worker.start()
    try:
        blocked = _wait(TaskService(project), task_id, ("waiting_user",))
    finally:
        worker.stop()

    assert blocked["failureKind"] == "payment_save_failed", blocked
    # Nothing was stored, so no recovery action is honestly offered.
    assert blocked["authoringRecovery"] == {
        "kind": "payment_save_failed",
        "stage": "authoring",
        "available": False,
        "action": None,
    }, blocked["authoringRecovery"]
    assert _read_task_record(project, task_id)["authoringPayment"] is None
    operations = _new_operations(project, known)
    assert len(operations) == 1 and operations[0]["state"] == "reserved"
    receipts = _receipts(project, task_id)
    assert operations[0]["operationId"] not in receipts
    assert all("received" not in item for item in receipts.values())
    assert _ledger(project)["used"] == used_before
    assert _ledger(project)["held"] == held_before + operations[0]["reserved"]
    with pytest.raises(TaskError, match="no longer available"):
        TaskService(project).recover(task_id, "local_save")
    assert _stages(transport) == ["reader_intent"]


def test_an_unusable_stored_answer_gets_an_honest_exit(project, monkeypatch) -> None:
    """settle fails on an answer its own stage can never accept."""
    run = _blocked_on_payment(project, monkeypatch, "https://example.com/receipt-bad-json")
    task_id = run["task_id"]
    payment = _read_task_record(project, task_id)["authoringPayment"]
    # Replace the stored text with something the stage cannot parse.
    document = json.loads(_receipts_path(project, task_id).read_text(encoding="utf-8"))
    stored = document["receipts"][payment["operationId"]]["received"]
    stored["text"] = "{not json"
    _receipts_path(project, task_id).write_text(json.dumps(document), encoding="utf-8")

    result = TaskService(project).recover(task_id, "local_save")

    # The spend is recorded exactly once and the task is not stuck.
    assert result["state"] == "waiting_user", result
    assert result["failureKind"] == "answer_rejected"
    assert "recorded from its receipt" in (result["failureReason"] or "")
    assert _ledger(project)["used"] == run["usedBefore"] + payment["actual"]
    assert _stages(run["transport"]) == ["reader_intent"]
    events = [type_ for type_ in [
        item["type"] for item in TaskService(project).read_events(task_id)["events"]
    ]]
    assert "authoring_received_rejected" in events

def test_a_failed_apply_keeps_the_attempt_blocked(project, monkeypatch) -> None:
    """An unwritable checkpoint after a received answer never fakes success."""
    run = _blocked_on_payment(
        project, monkeypatch, "https://example.com/receipt-unsaved"
    )
    task_id = run["task_id"]
    service = TaskService(project)
    payment = _read_task_record(project, task_id)["authoringPayment"]
    monkeypatch.setattr(content_batch, "_atomic_json", run["realLedger"])

    real = content_authoring._atomic_json
    broken = {"left": 1}

    def failing_checkpoint(path, payload):
        if Path(str(path)).name == f"{task_id}.json" and broken["left"]:
            broken["left"] -= 1
            raise OSError("the authoring checkpoint write failed")
        return real(path, payload)

    monkeypatch.setattr(content_authoring, "_atomic_json", failing_checkpoint)
    with pytest.raises(TaskError, match="not applied"):
        service.recover(task_id, "local_save")
    monkeypatch.setattr(content_authoring, "_atomic_json", real)

    # The cost is recorded once, the answer keeps waiting, nothing is claimed.
    record = _read_task_record(project, task_id)
    assert record["state"] == "waiting_user", record["state"]
    assert record["authoringPayment"]["operationId"] == payment["operationId"]
    assert "readerIntent" not in _checkpoint(project, task_id)
    assert _ledger(project)["used"] == run["usedBefore"] + payment["actual"]
    assert _stages(run["transport"]) == ["reader_intent"]

    # The same action succeeds once the local write works again.
    applied = TaskService(project).recover(task_id, "local_save")
    assert applied["state"] == "waiting_agent", (
        applied["state"],
        applied["failureReason"],
    )
    assert _checkpoint(project, task_id)["readerIntent"]["question"] == QUESTION
    assert _ledger(project)["used"] == run["usedBefore"] + payment["actual"]
    assert len(_new_operations(project, run["known"])) == 1
