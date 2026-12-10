"""Durable content jobs and the real reference reader.

The task store is another sidecar namespace, ``<project.kap>.content/tasks``.
It is deliberately boring JSON: one record per task, one local worker, explicit
persisted attempts.  The Jina Reader is the production provider.  The
deterministic fake provider exists only for lifecycle tests and is never listed
by the public capabilities endpoint unless ``KEYASSORT_CONTENT_FAKE=1`` is set.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping
from urllib.parse import urlsplit

from .content import ContentError, ContentService, replace_retrying
from .content_batch import BatchError, BudgetError, _file_lock
from .content_llm import (
    ChatResult,
    LLMError,
    LLMProfileError,
    profile_digest,
    profile_from_mapping,
    resolve_secret,
)
from .content_reader import JinaReaderProvider, ReaderConfigError
from .content_sources import SourceError, SourceStore
from .kap import KapProject

__all__ = [
    "FakeReaderProvider",
    "TaskError",
    "TaskService",
    "TaskWorker",
    "TASK_SCHEMA_VERSION",
]

TASK_SCHEMA_VERSION = 1
SUPPORTED_GOALS = ("references", "brief", "draft")
SUPPORTED_PROVIDERS = ("fake", "jina")
TERMINAL_STATES = ("succeeded", "failed", "cancelled", "stale")
NONTERMINAL_STATES = (
    "queued",
    "collecting",
    "waiting_agent",
    "running",
    "waiting_user",
    "pausing",
    "cancelling",
    "paused",
)
_ACTIVE_STATES = ("queued", "collecting", "pausing", "cancelling")
_ATTENTION_STATES = ("waiting_user", "failed", "stale")
_TASK_LOCK = threading.RLock()
_TASK_FILE_RE = re.compile(r"^[0-9a-f]{32}\.json$")
# Paid-answer receipts kept per task; older ones fall off the tail.
_PAYMENT_RECEIPT_LIMIT = 50
# Applied receipts kept in the authoring checkpoint; older ones fall off.
_RECEIVED_APPLICATION_LIMIT = 20


class TaskError(ContentError):
    """Invalid task request or impossible lifecycle transition."""


# A finding, a reused checkpoint and a stage cut by the output ceiling are all
# answerable by one bounded retry; an unusable answer that no retry explains is not.
_RETRYABLE_AUTHORING_REASONS = re.compile(
    r"^(?:"
    r"self_check: LLM response is not JSON:"
    r"|self_check: LLM response must be an object"
    r"|evidence quote does not resolve in the submitted chunk"
    r"|reading evidence has an unknown claim type"
    r"|self-check did not pass"
    r"|[a-z_]+: LLM response was truncated"
    r")"
)


def _authoring_retry_available(task: Mapping[str, Any]) -> bool:
    return (
        task.get("state") == "waiting_user"
        and task.get("phase") == "authoring"
        and (task.get("plan") or {}).get("executionMode") == "auto"
        and (
            task.get("failureKind") in ("unknown_delivery", "timeout", "transport", "bad_response")
            # Older versions did not classify malformed self-check output.
            or (
                task.get("failureKind") is None
                and _RETRYABLE_AUTHORING_REASONS.search(
                    str(task.get("failureReason") or "")
                )
            )
        )
        and not task.get("authoringRecovery")
    )


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _atomic_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".tmp-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        replace_retrying(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_json(path: Path) -> Any:
    last_error: Exception | None = None
    for attempt in range(10):
        try:
            with path.open(encoding="utf-8") as handle:
                return json.load(handle)
        except PermissionError as exc:
            # Windows may transiently deny a read while another handle is
            # being closed by os.replace.  Retry the same immutable path.
            last_error = exc
            time.sleep(0.01 * (attempt + 1))
        except (OSError, json.JSONDecodeError) as exc:
            raise TaskError(f"cannot read task record {path.name}: {exc}") from exc
    raise TaskError(f"cannot read task record {path.name}: {last_error}")


def _payment_receipt_path(kap_path: str | Path, task_id: str) -> Path:
    """Durable receipts of paid answers, keyed by ledger operation."""
    return (
        Path(str(Path(kap_path)) + ".content")
        / "authoring"
        / f"{task_id}.payments.json"
    )


def _plan_digest(plan: Mapping[str, Any]) -> str:
    """Digest of a plan's own inputs, matching what prepare computes."""
    core = {
        key: value
        for key, value in plan.items()
        if key not in ("planDigest", "preparedAt", "pageTitle", "targetUrl")
    }
    return hashlib.sha256(_canonical(core).encode("utf-8")).hexdigest()[:32]

def _version_approval(task: Mapping[str, Any]) -> dict[str, Any] | None:
    """Publicly actionable consent for a pending version-change report."""
    change = task.get("authoringVersionChange") or {}
    digest = str(change.get("digest") or "")
    if task.get("failureKind") != "version_mismatch" or not digest:
        return None
    return {
        "available": True,
        "action": "approve_version",
        "digest": digest,
        "requiresRecompute": list(change.get("requiresRecompute") or []),
        "reusable": list(change.get("reusable") or []),
        "reason": change.get("reason"),
    }

def _unclosed_paid_operation(task: Mapping[str, Any]) -> dict[str, Any] | None:
    """The paid call a pause was confirmed on, if it was never settled."""
    operation = task.get("authoringOperation")
    if not isinstance(operation, dict) or not str(operation.get("operationId") or ""):
        return None
    if operation.get("actual") is not None:
        return None
    return operation


def _authoring_checkpoint_path(kap_path: str | Path, task_id: str) -> Path:
    return Path(str(Path(kap_path)) + ".content") / "authoring" / f"{task_id}.json"


def _authoring_applications(kap_path: str | Path, task_id: str) -> dict[str, Any]:
    """Receipts whose result already reached the authoring checkpoint."""
    path = _authoring_checkpoint_path(kap_path, task_id)
    if not path.exists():
        return {}
    try:
        state = _read_json(path)
    except TaskError:
        return {}
    applied = state.get("receivedApplications") if isinstance(state, dict) else None
    return applied if isinstance(applied, dict) else {}


def _receipt_applied(
    kap_path: str | Path,
    task_id: str,
    operation_id: str,
    received: Mapping[str, Any] | None,
) -> bool:
    """True when the checkpoint already holds this receipt's applied result."""
    mark = _authoring_applications(kap_path, task_id).get(str(operation_id))
    if not isinstance(mark, dict):
        return False
    if received is None:
        return True
    return str(mark.get("inputDigest") or "") == str(received.get("inputDigest") or "")


def _received_answer(
    kap_path: str | Path, task_id: str, operation_id: str
) -> dict[str, Any] | None:
    """The answer kept beside its cost before the ledger write, if any."""
    try:
        payload = _read_json(_payment_receipt_path(kap_path, task_id))
    except TaskError:
        return None
    receipts = payload.get("receipts") if isinstance(payload, dict) else None
    receipt = (receipts or {}).get(str(operation_id))
    if not isinstance(receipt, dict):
        return None
    received = receipt.get("received")
    if not isinstance(received, dict) or not str(received.get("text") or ""):
        return None
    return dict(received)


def _drop_received_answer(
    kap_path: str | Path, task_id: str, operation_id: str
) -> None:
    """Forget the answer text once its stage owns it; the cost stays."""
    path = _payment_receipt_path(kap_path, task_id)
    try:
        payload = _read_json(path)
    except TaskError:
        return
    receipts = payload.get("receipts") if isinstance(payload, dict) else None
    receipt = (receipts or {}).get(str(operation_id))
    if not isinstance(receipt, dict) or "received" not in receipt:
        return
    receipt.pop("received", None)
    try:
        _atomic_write(path, payload)
    except OSError:
        # The applied result already lives in the checkpoint; a stale copy of
        # the text must not fail the recovery.
        pass


class _AnswerKept(TaskError):
    """The stored answer is still valid; only a local write failed."""

class _ReceivedReplayStop(LLMError):
    """Control signal: the stored answer is not this stage input.

    It derives from ``LLMError`` so ``_call`` re-raises it unchanged instead
    of wrapping it in an unknown-delivery failure nobody can distinguish.
    """

    def __init__(self) -> None:
        super().__init__(
            "the stored answer does not answer this stage input",
            kind="replay_stop",
        )


class _ReceivedReplayTransport:
    """Hand one stored paid answer back to the stage that produced it.

    Nothing leaves the process: the first input whose fingerprint matches the
    receipt gets the stored text, and any other input stops the replay.
    """

    token_count_kind = "measured"

    def __init__(self, received: Mapping[str, Any], digest: Any) -> None:
        self.received = dict(received)
        self._digest = digest
        self.replayed = False
        self.calls = 0

    def count_input_tokens(
        self, messages: list[dict[str, str]], *, max_output_tokens: int
    ) -> int:
        # Nothing is dispatched, so no reservation is measured or held.
        return 0

    def complete(
        self, messages: list[dict[str, str]], *, max_output_tokens: int | None = None
    ) -> ChatResult:
        self.calls += 1
        if self.replayed or self._digest(messages) != str(
            self.received.get("inputDigest") or ""
        ):
            raise _ReceivedReplayStop()
        self.replayed = True
        return ChatResult(
            text=str(self.received.get("text") or ""),
            input_tokens=None,
            output_tokens=None,
            total_tokens=self.received.get("actual"),
            model="received",
            finish_reason=self.received.get("finishReason"),
        )


def _batch_budget(project: Any, kap_path: str | Path, task: Mapping[str, Any]) -> Any:
    """The ledger that already accounts this task, or None when it is gone."""
    from .content_batch import BatchBudget, BatchService, BatchStore

    plan = task.get("plan") or {}
    service = BatchService(project)
    page_id = str(task.get("pageId") or "")
    batch_id = str(plan.get("batchId") or "")
    if batch_id:
        return BatchBudget(service, batch_id, page_id)
    for record in BatchStore(kap_path).list():
        for page in (record.get("plan") or {}).get("pages") or []:
            if page.get("taskId") == task.get("taskId"):
                return BatchBudget(service, record["batchId"], page["pageId"])
    return None


def _public_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """A receipt without the answer text, which lives only in its own file."""
    public = {key: value for key, value in receipt.items() if key != "received"}
    if "received" in receipt:
        public["receivedRecorded"] = True
    return public


class _PaidOperationJournal:
    """Receipt every received paid answer before the shared ledger moves.

    The pipeline reserves one operation per LLM call and settles it with the
    provider's usage.  A settle whose write fails must keep both the answer's
    cost and the fact that the call happened; a pause confirmed while a call is
    open must leave that operation visible instead of resuming into a second
    charge.  The receipt is therefore written first, the ledger second, and
    neither failure is hidden.
    """

    def __init__(
        self,
        budget: Any,
        path: Path,
        *,
        task_id: str,
        retry_of: str = "",
        retry_id: str = "",
    ) -> None:
        self.budget = budget
        self.path = Path(path)
        self.task_id = str(task_id)
        self.retry_of = str(retry_of or "")
        self.retry_id = str(retry_id or "")
        self.batch_id = str(getattr(budget, "batch_id", "") or "")
        self._open: dict[str, dict[str, Any]] = {}
        self.failed_settlement: dict[str, Any] | None = None
        self.failed_receipt: dict[str, Any] | None = None

    # The pipeline only reserves and settles; both forward unchanged.
    def reserve(self, stage: str, amount: int) -> str:
        operation = str(self.budget.reserve(stage, int(amount)))
        self._open[operation] = {
            "operationId": operation,
            "stage": str(stage),
            "reserved": int(amount),
            "actual": None,
            "openedAt": _now(),
        }
        return operation

    def settle(
        self,
        operation_id: str,
        actual: int | None,
        received: Mapping[str, Any] | None = None,
    ) -> None:
        receipt = None
        if actual is not None:
            entry = self._open.get(operation_id) or {}
            receipt = {
                "operationId": operation_id,
                "stage": entry.get("stage"),
                "reserved": entry.get("reserved"),
                "actual": int(actual),
                "batchId": self.batch_id or None,
                "taskId": self.task_id,
                "receivedAt": _now(),
            }
            if self.retry_of:
                receipt["retryOf"] = self.retry_of
                receipt["retryId"] = self.retry_id
            if received is not None:
                # One atomic write carries both the cost and the answer.
                receipt["received"] = dict(received)
            try:
                self._write(receipt)
            except OSError as exc:
                # Without a receipt there is no proof of what to charge, so the
                # previous reservation keeps holding the repeat.
                self.failed_receipt = {**_public_receipt(receipt), "reason": str(exc)}
                raise
        try:
            self.budget.settle(operation_id, actual)
        except OSError as exc:
            # The answer and its cost are on disk: the ledger write, not the
            # delivery, is what failed.
            if receipt is not None:
                self.failed_settlement = {
                    **_public_receipt(receipt),
                    "reason": str(exc),
                }
            raise
        if actual is not None:
            self._open.pop(operation_id, None)

    def settle_received(
        self, operation_id: str, actual: int, received: Mapping[str, Any]
    ) -> None:
        """Settle one call and keep its answer in the same receipt write."""
        self.settle(operation_id, actual, received=received)

    def unclosed(self) -> dict[str, Any] | None:
        for operation in reversed(list(self._open.values())):
            if operation.get("actual") is None:
                return dict(operation)
        return None

    def _write(self, receipt: dict[str, Any]) -> None:
        receipts: dict[str, Any] = {}
        try:
            payload = _read_json(self.path)
        except TaskError:
            payload = None
        if isinstance(payload, dict):
            receipts = dict(payload.get("receipts") or {})
        receipts[str(receipt["operationId"])] = receipt
        if len(receipts) > _PAYMENT_RECEIPT_LIMIT:
            ordered = sorted(
                receipts, key=lambda key: str(receipts[key].get("receivedAt") or "")
            )
            for key in ordered[: len(receipts) - _PAYMENT_RECEIPT_LIMIT]:
                receipts.pop(key, None)
        _atomic_write(
            self.path,
            {"schemaVersion": 1, "taskId": self.task_id, "receipts": receipts},
        )


def _task_files(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(
        path for path in directory.glob("*.json") if _TASK_FILE_RE.fullmatch(path.name)
    )


def _task_dir(kap_path: str | Path) -> Path:
    return Path(str(Path(kap_path)) + ".content") / "tasks"


@contextmanager
def _task_lock(path: Path) -> Iterator[None]:
    """Межпроцессный замок старта задачи (тот же файловый лок, что у батчей)."""
    try:
        with _file_lock(path):
            yield
    except BatchError as exc:
        raise TaskError(str(exc)) from exc


@contextmanager
def _task_write(tasks_dir: Path) -> Iterator[None]:
    """Одна атомарная задача read-modify-write.

    ``_TASK_LOCK`` (reentrant ``threading.RLock``) синхронизирует только потоки
    одного процесса; ``_task_lock`` — общий файловый лок, который сериализует
    запись между процессами (web/CLI/MCP и worker).  Оба берутся в одном
    порядке (``_TASK_LOCK`` затем файловый лок) на всех write-путях, поэтому
    инверсии нет.  Блок нельзя вкладывать в другой ``_task_write`` и нельзя
    удерживать на время сети: ``_file_lock`` не реентерабелен, а сетевой вызов
    должен идти вне лока (KA-AUTO-08).
    """
    with _TASK_LOCK, _task_lock(tasks_dir / ".lock"):
        yield


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _fake_enabled() -> bool:
    return os.environ.get("KEYASSORT_CONTENT_FAKE", "").strip().lower() in (
        "1",
        "true",
        "on",
        "yes",
    )


def _is_terminal(task: dict[str, Any]) -> bool:
    return task.get("state") in TERMINAL_STATES


def _limited_result(task: dict[str, Any], reason: str) -> dict[str, Any]:
    attempts = task.get("attempts") or []
    statuses = [str(item.get("status") or "") for item in attempts]
    return {
        "goal": task.get("goal"),
        "goalCompleted": False,
        "limited": True,
        "limitedReason": reason,
        "requested": len((task.get("plan") or {}).get("selectedUrls") or []),
        "captured": statuses.count("captured"),
        "partial": statuses.count("partial"),
        "failed": statuses.count("failed"),
        "unknown": statuses.count("unknown"),
        "skipped": statuses.count("skipped"),
        "note": (
            "operator accepted a limited reference pack; this is not a "
            "complete brief, publication or catalogued corpus"
        ),
    }


class FakeReaderProvider:
    """Deterministic, no-network reader used to exercise the task lifecycle."""

    name = "fake"
    network = False

    def __init__(self, delay: float = 0.03) -> None:
        self.delay = max(0.0, float(delay))

    def capture(self, url: str) -> dict[str, Any]:
        if self.delay:
            time.sleep(self.delay)
        host = urlsplit(url).hostname or "source"
        title = f"Fake source: {host}"
        text = (
            f"Fake retained body for {url}. "
            "This is test content from the local provider; it is not evidence "
            "about the live page, its language, quality or completeness. "
            "The body exists only to verify durable capture bookkeeping."
        )
        return {
            "status": "ok",
            "title": title,
            "text": text,
            "raw_text": text,
            "truncated": False,
            "contentType": "text/plain",
            "httpStatus": 200,
            "finalUrl": url,
            "usage": None,
            "kind": None,
            "error": None,
        }


class TaskService:
    """Prepare/start/status/events/control for one open project."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self.content = ContentService(project)
        self.sources = SourceStore(project.path)
        self.tasks_dir = _task_dir(project.path)

    # ------------------------------------------------------------------
    # reading
    # ------------------------------------------------------------------
    def _project_id(self) -> str:
        registry = self.content.read_registry()
        project_id = str(registry.get("projectId") or "")
        if not project_id:
            raise TaskError("content registry has no project binding")
        return project_id

    def _task_path(self, task_id: str) -> Path:
        if len(task_id) != 32 or any(ch not in "0123456789abcdef" for ch in task_id):
            raise TaskError("invalid task id")
        return self.tasks_dir / f"{task_id}.json"

    def _load(self, task_id: str) -> dict[str, Any]:
        task = _read_json(self._task_path(task_id))
        if (
            not isinstance(task, dict)
            or task.get("schemaVersion") != TASK_SCHEMA_VERSION
        ):
            raise TaskError("unsupported task schema")
        if str(task.get("projectId") or "") != self._project_id():
            raise TaskError("task belongs to another project")
        return task

    def _save(self, task: dict[str, Any]) -> None:
        _atomic_write(self._task_path(str(task["taskId"])), task)

    def _all_tasks(self) -> list[dict[str, Any]]:
        tasks = []
        for path in _task_files(self.tasks_dir):
            try:
                task = _read_json(path)
            except TaskError:
                continue
            if (
                isinstance(task, dict)
                and task.get("schemaVersion") == TASK_SCHEMA_VERSION
            ):
                tasks.append(task)
        return tasks

    def list_tasks(self, page_id: str | None = None) -> dict[str, Any]:
        if not self.content.registry_path.exists():
            return {
                "schemaVersion": TASK_SCHEMA_VERSION,
                "projectId": None,
                "active": 0,
                "attention": 0,
                "worker": self._worker_status(),
                "tasks": [],
            }
        project_id = self._project_id()
        tasks = [
            task
            for task in self._all_tasks()
            if str(task.get("projectId") or "") == project_id
            and (not page_id or task.get("pageId") == page_id)
        ]
        summaries = [self._summary(task) for task in tasks]
        return {
            "schemaVersion": TASK_SCHEMA_VERSION,
            "projectId": project_id,
            "active": sum(
                1 for task in tasks if task.get("state") not in TERMINAL_STATES
            ),
            "attention": sum(
                1 for task in tasks if task.get("state") in _ATTENTION_STATES
            ),
            "worker": self._worker_status(),
            "tasks": summaries,
        }

    def get_task(self, task_id: str) -> dict[str, Any]:
        return self._summary(self._load(task_id))

    def read_events(
        self, task_id: str, after: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        task = self._load(task_id)
        after_value = max(0, int(after))
        limit_value = max(1, min(int(limit), 500))
        events = [
            event
            for event in task.get("events") or []
            if int(event.get("sequence") or 0) > after_value
        ][:limit_value]
        next_after = (
            int(events[-1]["sequence"])
            if events
            else int(task.get("eventSequence") or 0)
        )
        return {
            "taskId": task["taskId"],
            "jobRevision": int(task.get("jobRevision") or 0),
            "eventSequence": int(task.get("eventSequence") or 0),
            "after": after_value,
            "events": events,
            "nextAfter": next_after,
        }

    @staticmethod
    def _summary(task: dict[str, Any]) -> dict[str, Any]:
        plan = task.get("plan") or {}
        attempts = task.get("attempts") or []
        captures = [
            {
                "url": item.get("sourceUrl"),
                "status": item.get("status"),
                "sourceVersionId": (item.get("result") or {}).get("sourceVersionId"),
                "title": (item.get("result") or {}).get("title"),
                "bytes": (item.get("result") or {}).get("bytes"),
                "truncated": bool((item.get("result") or {}).get("truncated")),
                "httpStatus": (item.get("result") or {}).get("httpStatus"),
                "errorKind": (item.get("result") or {}).get("errorKind"),
                "error": (item.get("result") or {}).get("error"),
            }
            for item in attempts
            if (item.get("result") or {}).get("sourceVersionId")
        ]
        statuses = [str(item.get("status") or "") for item in attempts]
        captured = statuses.count("captured")
        partial = statuses.count("partial")
        failed = statuses.count("failed")
        unknown = statuses.count("unknown")
        in_flight = statuses.count("started")
        # KA-AUTO-06: surface the LLM authoring local-save stage so the UI can
        # offer the recovery action instead of leaving the task stuck.  Only a
        # safe descriptor is exposed; the retained answer stays on disk.
        active_recovery = task.get("authoringRecovery")
        authoring_recovery = None
        if isinstance(active_recovery, dict):
            retained = active_recovery.get("retained")
            authoring_recovery = {
                "kind": active_recovery.get("kind") or "save_failed",
                "stage": active_recovery.get("stage") or "authoring",
                "available": isinstance(retained, dict) and bool(retained),
            }
        elif isinstance(task.get("authoringPayment"), dict):
            # The answer was received; only its ledger write failed.  It is
            # replayable exactly when the receipt kept its text, so the same
            # action the checks expect (`available`) is offered.
            payment = task["authoringPayment"]
            authoring_recovery = {
                "kind": "payment_save_failed",
                "stage": payment.get("stage") or "authoring",
                "available": bool(payment.get("receivedRecorded")),
                "action": "local_save",
            }
        elif task.get("failureKind") == "payment_save_failed":
            # Even the receipt is unwritable: nothing can be applied, and the
            # held reservation is the only proof that the call happened.
            authoring_recovery = {
                "kind": "payment_save_failed",
                "stage": "authoring",
                "available": False,
                "action": None,
            }
        elif _authoring_retry_available(task):
            authoring_recovery = {
                "kind": task.get("failureKind") or "bad_response",
                "stage": "authoring",
                "available": False,
                "action": "retry_unknown",
            }
        return {
            "taskId": task.get("taskId"),
            "schemaVersion": task.get("schemaVersion"),
            "projectId": task.get("projectId"),
            "pageId": task.get("pageId"),
            "pageTitle": task.get("pageTitle"),
            "targetUrl": task.get("targetUrl"),
            "goal": task.get("goal"),
            "provider": task.get("provider"),
            "state": task.get("state"),
            "phase": task.get("phase"),
            "requestedState": task.get("requestedState"),
            "jobRevision": int(task.get("jobRevision") or 0),
            "eventSequence": int(task.get("eventSequence") or 0),
            "createdAt": task.get("createdAt"),
            "updatedAt": task.get("updatedAt"),
            "startedAt": task.get("startedAt"),
            "finishedAt": task.get("finishedAt"),
            "failureReason": task.get("failureReason"),
            "failureKind": task.get("failureKind"),
            "limitedReason": task.get("limitedReason"),
            "recovery": task.get("recovery"),
            "authoringRecovery": authoring_recovery,
            # A version change blocks before any paid call; approving its
            # exact digest resumes this same task.
            "authoringVersionChange": task.get("authoringVersionChange"),
            "authoringVersionApproval": _version_approval(task),
            "authoringVersionApproved": task.get("authoringVersionApproved"),
            "result": task.get("result"),
            "attempts": [
                {
                    "attemptId": item.get("attemptId"),
                    "url": item.get("sourceUrl"),
                    "status": item.get("status"),
                    "resolution": item.get("resolution"),
                    "recoveryOf": item.get("recoveryOf"),
                    "sourceVersionId": (item.get("result") or {}).get(
                        "sourceVersionId"
                    ),
                    "title": (item.get("result") or {}).get("title"),
                    "bytes": (item.get("result") or {}).get("bytes"),
                    "truncated": bool((item.get("result") or {}).get("truncated")),
                    "httpStatus": (item.get("result") or {}).get("httpStatus"),
                    "errorKind": (item.get("result") or {}).get("errorKind"),
                    "error": (item.get("result") or {}).get("error"),
                }
                for item in attempts
            ],
            "plan": {
                "inputSnapshotId": plan.get("inputSnapshotId"),
                "engine": plan.get("engine"),
                "depth": plan.get("depth"),
                "referencesRequested": plan.get("referencesRequested"),
                "candidateCount": plan.get("candidateCount"),
                "requestBudget": plan.get("requestBudget"),
                "selectedUrls": plan.get("selectedUrls") or [],
                "commissionDraft": bool(plan.get("commissionDraft")),
                "commissionReason": plan.get("commissionReason"),
                "executionMode": plan.get("executionMode") or "manual",
                "llmProfileDigest": plan.get("llmProfileDigest"),
                "maxTotalTokens": plan.get("maxTotalTokens"),
            },
            "progress": {
                "selected": len(plan.get("selectedUrls") or []),
                "reserved": len(attempts),
                "captured": captured,
                "partial": partial,
                "failed": failed,
                "unknown": unknown,
                "saved": len(captures),
                "inFlight": in_flight,
                "remaining": len(
                    {
                        str(url)
                        for url in plan.get("selectedUrls") or []
                    }
                    - {
                        str(item.get("sourceUrl") or "")
                        for item in attempts
                    }
                ),
            },
            "captures": captures,
            "lease": task.get("lease"),
        }

    def _worker_status(self) -> dict[str, Any]:
        path = self.tasks_dir / "_worker.json"
        if not path.exists():
            return {
                "status": "unknown",
                "lastHeartbeatAt": None,
                "workerId": None,
                "note": "worker has not reported yet",
            }
        try:
            value = _read_json(path)
        except TaskError:
            return {"status": "unknown", "lastHeartbeatAt": None, "workerId": None}
        heartbeat = str(value.get("heartbeatAt") or "")
        age = None
        if heartbeat:
            try:
                parsed = datetime.fromisoformat(heartbeat)
                age = max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds())
            except ValueError:
                age = None
        status = "online" if age is not None and age <= 6 else "unknown"
        if value.get("status") != "running":
            status = "unknown"
        return {
            "status": status,
            "lastHeartbeatAt": heartbeat or None,
            "workerId": value.get("workerId"),
            "ageSeconds": round(age, 1) if age is not None else None,
        }

    # ------------------------------------------------------------------
    # prepare / start
    # ------------------------------------------------------------------
    def reader_capabilities(self) -> dict[str, Any]:
        jina = JinaReaderProvider.from_env()
        providers = [
            {
                "name": "jina",
                "available": jina is not None,
                "network": True,
                "paid": True,
                "endpoint": jina.endpoint if jina else None,
                "note": (
                    "authenticated Reader request; token usage is billed by Jina"
                    if jina
                    else "JINA_API_KEY is not configured"
                ),
            }
        ]
        if _fake_enabled():
            providers.append(
                {
                    "name": "fake",
                    "available": True,
                    "network": False,
                    "paid": False,
                    "note": "test-only deterministic bodies; disabled in production",
                }
            )
        return {"default": "jina", "providers": providers}

    def prepare(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "jina",
        commission_draft: bool = False,
        execution_mode: str = "manual",
        llm_profile: Mapping[str, Any] | None = None,
        max_total_tokens: int = 0,
        commission_reason: str = "",
        batch_id: str = "",
        version_approval: str = "",
    ) -> dict[str, Any]:
        if goal not in SUPPORTED_GOALS:
            raise TaskError(f"unsupported task goal: {goal}")
        if provider not in SUPPORTED_PROVIDERS:
            raise TaskError(f"unsupported reader provider: {provider}")
        if execution_mode not in ("manual", "auto"):
            raise TaskError("execution mode must be manual or auto")
        if provider == "fake" and not _fake_enabled():
            raise TaskError(
                "fake reader is test-only; set KEYASSORT_CONTENT_FAKE=1 for tests"
            )
        profile = None
        profile_error = None
        if goal in ("brief", "draft") and execution_mode == "auto":
            if int(max_total_tokens or 0) <= 0:
                profile_error = "maxTotalTokens must be a positive integer"
            elif not llm_profile:
                profile_error = "LLM profile is not configured"
            else:
                try:
                    profile = profile_from_mapping(llm_profile)
                except LLMProfileError as exc:
                    profile_error = f"LLM profile is invalid: {exc}"
                else:
                    try:
                        resolve_secret(profile)
                    except LLMProfileError as exc:
                        profile_error = str(exc)
        project_id = self._project_id()
        page = self.content.get_page(page_id)
        snapshot = self.content.latest_snapshot(page_id)
        if snapshot is None:
            return {
                "projectId": project_id,
                "pageId": page_id,
                "goal": goal,
                "provider": provider,
                "canStart": False,
                "blockedReason": "input snapshot is missing",
                "plan": None,
            }
        if snapshot.get("status") != "ready":
            return {
                "projectId": project_id,
                "pageId": page_id,
                "goal": goal,
                "provider": provider,
                "canStart": False,
                "blockedReason": f"input snapshot is {snapshot.get('status')}",
                "plan": None,
            }
        if int(snapshot.get("pageRecordRevision") or 0) != int(
            page.get("recordRevision") or 0
        ):
            return {
                "projectId": project_id,
                "pageId": page_id,
                "goal": goal,
                "provider": provider,
                "canStart": False,
                "blockedReason": "page assignments changed after the input snapshot",
                "plan": None,
            }
        candidates = snapshot.get("candidates") or []
        requested = int(snapshot.get("referencesRequested") or 10)
        selected = [str(item.get("url") or "") for item in candidates[:requested]]
        selected = [url for url in selected if url]
        plan_core = {
            "projectId": project_id,
            "pageId": page_id,
            "pageRecordRevision": int(page.get("recordRevision") or 0),
            "inputSnapshotId": snapshot.get("inputSnapshotId"),
            "engine": snapshot.get("engine"),
            "depth": int(snapshot.get("depth") or 0),
            "referencesRequested": requested,
            "candidateCount": len(candidates),
            "selectedUrls": selected,
            "requestBudget": len(selected),
            "goal": goal,
            "provider": provider,
            "commissionDraft": goal == "draft" and bool(commission_draft),
            "commissionReason": _clean_text(commission_reason),
            "executionMode": execution_mode if goal in ("brief", "draft") else "manual",
        }
        if batch_id:
            plan_core["batchId"] = _clean_text(batch_id)
        approval = _clean_text(version_approval)
        if approval:
            # The approved digest names the exact recompute the user accepted;
            # it is part of the plan, so its digest confirms the approval too.
            plan_core["versionApproval"] = approval
        if profile is not None:
            plan_core.update(
                {
                    "llmProfile": profile.nonsecret(),
                    "llmSecretRef": profile.secret_ref,
                    "llmProfileDigest": profile_digest(profile),
                    "maxTotalTokens": int(max_total_tokens),
                }
            )
        digest = hashlib.sha256(_canonical(plan_core).encode("utf-8")).hexdigest()[:32]
        plan = {
            **plan_core,
            "planDigest": digest,
            "preparedAt": _now(),
            "pageTitle": page.get("workingTitle"),
            "targetUrl": page.get("targetUrl"),
        }
        active = next(
            (
                task
                for task in self._all_tasks()
                if task.get("pageId") == page_id and not _is_terminal(task)
            ),
            None,
        )
        reader_ready = provider == "fake" or JinaReaderProvider.from_env() is not None
        blocked = None
        if goal == "draft" and not commission_draft:
            blocked = "draft requires a separate commission"
        elif goal in ("brief", "draft") and execution_mode == "auto" and profile_error:
            blocked = profile_error
        elif not reader_ready:
            blocked = f"{provider} reader is not configured"
        elif not selected:
            blocked = "input candidate set is empty"
        elif active:
            blocked = "a nonterminal task already exists for this page"
        capabilities = {
            "reader": provider,
            "network": provider == "jina",
            "executor": False,
            "paidRequests": len(selected) if provider == "jina" else 0,
        }
        if goal in ("brief", "draft"):
            if execution_mode == "auto" and profile is not None:
                capabilities["executor"] = "autonomous-http"
                capabilities["automaticExecutor"] = True
                capabilities["llmProfileDigest"] = profile_digest(profile)
                capabilities["llmModel"] = profile.model
                capabilities["maxTotalTokens"] = int(max_total_tokens)
                capabilities["tokenCounting"] = (
                    "declared-input-bound"
                    if profile.input_token_bound
                    else "unavailable"
                )
            else:
                # Manual registration stays available, but only when it was
                # explicitly requested rather than as a hidden fallback.
                capabilities["executor"] = "manual-registration"
                capabilities["automaticExecutor"] = False
        if provider == "jina":
            capabilities["available"] = reader_ready
        return {
            "projectId": project_id,
            "pageId": page_id,
            "goal": goal,
            "provider": provider,
            "canStart": blocked is None,
            "blockedReason": blocked,
            "existingTaskId": active.get("taskId") if active else None,
            "capabilities": capabilities,
            "plan": plan,
        }

    def start(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "jina",
        commission_draft: bool = False,
        idempotency_key: str = "",
        expected_plan_digest: str = "",
        expected_input_snapshot_id: str = "",
        expected_page_record_revision: int | None = None,
        execution_mode: str = "manual",
        llm_profile: Mapping[str, Any] | None = None,
        max_total_tokens: int = 0,
        commission_reason: str = "",
        batch_id: str = "",
        version_approval: str = "",
    ) -> dict[str, Any]:
        with _task_write(self.tasks_dir):
            return self._start(
                page_id,
                goal=goal,
                provider=provider,
                commission_draft=commission_draft,
                idempotency_key=idempotency_key,
                expected_plan_digest=expected_plan_digest,
                expected_input_snapshot_id=expected_input_snapshot_id,
                expected_page_record_revision=expected_page_record_revision,
                execution_mode=execution_mode,
                llm_profile=llm_profile,
                max_total_tokens=max_total_tokens,
                commission_reason=commission_reason,
                batch_id=batch_id,
                version_approval=version_approval,
            )

    @staticmethod
    def _confirmed_digest(value: str) -> str:
        digest = _clean_text(value)
        if not re.fullmatch(r"[0-9a-f]{32}", digest):
            raise TaskError(
                "confirmed preview plan digest is required; prepare the task again"
            )
        return digest

    @staticmethod
    def _stale(reason: str) -> TaskError:
        error = TaskError(
            f"confirmed preview plan is stale: {reason}; prepare the task again"
        )
        # Machine-readable marker so callers (e.g. the batch runner) can park
        # the page for a new preview instead of treating it as a hard failure.
        error.stale = True
        return error

    def _start(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "jina",
        commission_draft: bool = False,
        idempotency_key: str = "",
        expected_plan_digest: str = "",
        expected_input_snapshot_id: str = "",
        expected_page_record_revision: int | None = None,
        execution_mode: str = "manual",
        llm_profile: Mapping[str, Any] | None = None,
        max_total_tokens: int = 0,
        commission_reason: str = "",
        batch_id: str = "",
        version_approval: str = "",
    ) -> dict[str, Any]:
        expected = self._confirmed_digest(expected_plan_digest)
        expected_snapshot = _clean_text(expected_input_snapshot_id)
        expected_revision: int | None = None
        if expected_page_record_revision not in (None, ""):
            try:
                expected_revision = int(expected_page_record_revision)
            except (TypeError, ValueError) as exc:
                raise TaskError("confirmed preview page revision is invalid") from exc
        wanted_commission = goal == "draft" and bool(commission_draft)
        explicit_key = _clean_text(idempotency_key)
        key = explicit_key or expected
        # An explicit key makes retry independent from later project changes.
        # Without one the caller binds to the current plan, so a changed
        # snapshot must be previewed again rather than silently retargeted.
        if explicit_key:
            for task in self._all_tasks():
                if task.get("idempotencyKey") != key:
                    continue
                task_plan = task.get("plan") or {}
                same_payload = (
                    task.get("pageId") == page_id
                    and task.get("goal") == goal
                    and task.get("provider") == provider
                    and bool(task_plan.get("commissionDraft")) == wanted_commission
                    and task.get("planDigest") == expected
                )
                if not same_payload:
                    raise TaskError("idempotency key is bound to another payload")
                return self._summary(task)
        prepared = self.prepare(
            page_id,
            goal=goal,
            provider=provider,
            commission_draft=commission_draft,
            execution_mode=execution_mode,
            llm_profile=llm_profile,
            max_total_tokens=max_total_tokens,
            commission_reason=commission_reason,
            batch_id=batch_id,
            version_approval=version_approval,
        )
        plan = prepared.get("plan")
        if plan is None:
            raise self._stale(
                _clean_text(prepared.get("blockedReason")) or "no current preview"
            )
        actual_digest = str(plan.get("planDigest") or "")
        if actual_digest != expected:
            raise self._stale("snapshot, assignments or plan inputs changed")
        actual_snapshot = str(plan.get("inputSnapshotId") or "")
        if expected_snapshot and actual_snapshot != expected_snapshot:
            raise self._stale("input snapshot changed")
        actual_revision = int(plan.get("pageRecordRevision") or 0)
        if expected_revision is not None and actual_revision != expected_revision:
            raise self._stale("page record revision changed")
        if not prepared.get("canStart"):
            if not plan.get("selectedUrls"):
                raise TaskError("input candidate set is empty")
            existing_id = prepared.get("existingTaskId")
            if existing_id:
                existing = self._load(str(existing_id))
                if existing.get("planDigest") == expected:
                    return self._summary(existing)
                raise TaskError(
                    "a nonterminal task with another plan exists for this page"
                )
            raise TaskError(prepared.get("blockedReason") or "cannot start task")
        digest = expected
        tasks = self._all_tasks()
        for task in tasks:
            if task.get("pageId") == page_id and not _is_terminal(task):
                if task.get("planDigest") == digest:
                    return self._summary(task)
                raise TaskError(
                    "a nonterminal task with another plan exists for this page"
                )
        task = {
            "schemaVersion": TASK_SCHEMA_VERSION,
            "taskId": uuid.uuid4().hex,
            "projectId": prepared["projectId"],
            "pageId": page_id,
            "pageTitle": plan.get("pageTitle"),
            "targetUrl": plan.get("targetUrl"),
            "goal": goal,
            "provider": provider,
            "plan": plan,
            "planDigest": digest,
            "idempotencyKey": key,
            "state": "queued",
            "phase": "queued",
            "requestedState": None,
            "jobRevision": 1,
            "eventSequence": 0,
            "events": [],
            "attempts": [],
            "result": None,
            "failureReason": None,
            "lease": None,
            "createdAt": _now(),
            "updatedAt": _now(),
            "startedAt": None,
            "finishedAt": None,
        }
        self._append_event(task, "task_queued", {"goal": goal, "provider": provider})
        self._save(task)
        return self._summary(task)

    def complete_authoring(
        self,
        task_id: str,
        artifact_version_ids: list[str],
        self_check_version_id: str,
    ) -> dict[str, Any]:
        """Record the final durable receipt after validated registration.

        Only :class:`~keyassort.content_artifacts.ArtifactService` calls this
        after it has checked the files, schemas and version bindings.  HTTP and
        UI clients never submit a completion receipt directly.
        """
        with _task_write(self.tasks_dir):
            task = self._load(task_id)
            if task.get("goal") not in ("brief", "draft"):
                raise TaskError("task goal does not include authoring")
            if task.get("state") == "succeeded":
                result = task.get("result") or {}
                if result.get("selfCheckId") == self_check_version_id:
                    return self._summary(task)
                raise TaskError("task is already completed with another receipt")
            if task.get("state") != "waiting_agent":
                raise TaskError("task is not waiting for authoring")
            if task.get("goal") == "draft" and not (task.get("plan") or {}).get(
                "commissionDraft"
            ):
                raise TaskError("draft task was not commissioned")
            expected = 3 if task.get("goal") == "draft" else 2
            versions = sorted(
                {
                    str(value)
                    for value in artifact_version_ids or []
                    if _clean_text(value)
                }
            )
            if len(versions) != expected:
                raise TaskError("final receipt does not cover every artifact")
            if not _clean_text(self_check_version_id):
                raise TaskError("final receipt requires a self-check version")
            task["state"] = "succeeded"
            task["phase"] = "done"
            task["requestedState"] = None
            task["failureReason"] = None
            task["failureKind"] = None
            task["lease"] = None
            task["finishedAt"] = _now()
            task["updatedAt"] = _now()
            task["result"] = {
                "goal": task.get("goal"),
                "goalCompleted": True,
                "requested": len((task.get("plan") or {}).get("selectedUrls") or []),
                "captured": sum(
                    1
                    for item in task.get("attempts") or []
                    if item.get("status") == "captured"
                ),
                "artifacts": versions,
                "selfCheckId": self_check_version_id,
                "note": (
                    "validated brief/map registration and self-check recorded; "
                    "publication and delivery are not included"
                ),
            }
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            self._append_event(task, "task_succeeded", task["result"])
            self._save(task)
            return self._summary(task)

    # ------------------------------------------------------------------
    # controls
    # ------------------------------------------------------------------
    def request_pause(self, task_id: str) -> dict[str, Any]:
        with _task_write(self.tasks_dir):
            return self._request_pause(task_id)

    def _request_pause(self, task_id: str) -> dict[str, Any]:
        task = self._load(task_id)
        if _is_terminal(task):
            raise TaskError("task is already terminal")
        if task.get("requestedState") == "cancel":
            raise TaskError("cancellation is already requested")
        if task.get("state") == "paused":
            return self._summary(task)
        if (
            task.get("state") == "waiting_user"
            and task.get("requestedState") == "pause"
        ):
            task["state"] = "paused"
            task["phase"] = "capture"
            task["requestedState"] = None
            task["lease"] = None
            task["updatedAt"] = _now()
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            data: dict[str, Any] = {"acknowledged": True}
            if task.get("failureReason"):
                data["reason"] = task["failureReason"]
            self._append_event(task, "task_paused", data)
            self._save(task)
            return self._summary(task)
        if task.get("state") in ("waiting_user", "failed", "stale"):
            raise TaskError("task waits for an explicit user decision")
        if task.get("state") == "waiting_agent":
            if (task.get("plan") or {}).get("executionMode") != "auto":
                raise TaskError("task waits for authoring registration")
            task["requestedState"] = "pause"
            task["state"] = "pausing"
            task["updatedAt"] = _now()
            self._append_event(task, "pause_requested", {"phase": "authoring"})
            self._save(task)
            return self._summary(task)
        task["requestedState"] = "pause"
        task["updatedAt"] = _now()
        self._append_event(task, "pause_requested", {})
        if task.get("state") in ("queued", "collecting"):
            task["state"] = "pausing"
        self._save(task)
        return self._summary(task)

    def request_cancel(self, task_id: str) -> dict[str, Any]:
        with _task_write(self.tasks_dir):
            return self._request_cancel(task_id)

    def _request_cancel(self, task_id: str) -> dict[str, Any]:
        task = self._load(task_id)
        if _is_terminal(task):
            raise TaskError("task is already terminal")
        if task.get("state") == "waiting_user":
            # No attempt is in flight here.  A cancel or a stuck pending cancel
            # from an older failure must terminate local work immediately.
            task["state"] = "cancelled"
            task["phase"] = "cancelled"
            task["requestedState"] = None
            task["lease"] = None
            task["finishedAt"] = _now()
            task["updatedAt"] = _now()
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            data: dict[str, Any] = {"acknowledged": True}
            if task.get("failureReason"):
                data["reason"] = task["failureReason"]
            self._append_event(task, "task_cancelled", data)
            self._save(task)
            return self._summary(task)
        if task.get("requestedState") == "cancel":
            return self._summary(task)
        task["requestedState"] = "cancel"
        task["updatedAt"] = _now()
        self._append_event(task, "cancel_requested", {})
        if task.get("state") != "stale":
            task["state"] = "cancelling"
        self._save(task)
        return self._summary(task)

    def resume(self, task_id: str) -> dict[str, Any]:
        with _task_write(self.tasks_dir):
            return self._resume(task_id)

    def _resume(self, task_id: str) -> dict[str, Any]:
        task = self._load(task_id)
        if task.get("state") != "paused":
            raise TaskError("only a paused task can resume")
        if task.get("requestedState"):
            raise TaskError("pause/cancel request is still pending")
        if task.get("authoringRecovery"):
            # KA-AUTO-06: a save failure raced with the pause and kept the
            # already-received answer.  Persist it locally instead of resuming
            # into a repeat request.
            return self._recover_authoring_local_save(task, task_id)
        if task.get("authoringPayment") is not None:
            # A received answer whose ledger write failed is recorded
            # from its receipt before anything else can charge again.
            return self._recover_authoring_payment(task, task_id)
        operation = _unclosed_paid_operation(task)
        if operation is not None and task.get("phase") == "authoring":
            # The pause was confirmed while a paid call was open: its
            # delivery and cost are unknown, so a plain resume would
            # pay for the same stage twice.  Hand the decision back.
            kind = str(task.get("failureKind") or "")
            if kind not in (
                "unknown_delivery",
                "timeout",
                "transport",
                "bad_response",
            ):
                kind = "unknown_delivery"
            task["state"] = "waiting_user"
            task["phase"] = "authoring"
            task["authoringWorkerId"] = None
            task["authoringStartedAt"] = None
            task["authoringHeartbeatAt"] = None
            task["lease"] = None
            task["requestedState"] = None
            task["failureKind"] = kind
            task["failureReason"] = (
                "a paid LLM call was still open when the pause was "
                "confirmed; its delivery is unknown, so continuing needs "
                "an explicit paid retry"
            )
            task["updatedAt"] = _now()
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            self._append_event(
                task,
                "authoring_paid_decision",
                {"operationId": operation.get("operationId"), "kind": kind},
            )
            self._save(task)
            return self._summary(task)
        if task.get("phase") == "authoring":
            # An authoring task resumes into authoring, not the capture loop.
            task["state"] = "waiting_agent"
            # KA-AUTO-08: a confirmed quiescent pause released the pipeline, so
            # ownership is transferred by clearing it.  A new worker may then
            # claim atomically and continue from the durable checkpoint instead
            # of being treated as an interrupted unknown delivery.
            task["authoringWorkerId"] = None
            task["authoringStartedAt"] = None
            task["authoringHeartbeatAt"] = None
        else:
            task["state"] = (
                "collecting" if task.get("phase") == "capture" else "queued"
            )
        task["lease"] = None
        task["failureReason"] = None
        task["failureKind"] = None
        task["updatedAt"] = _now()
        self._append_event(task, "task_resumed", {"state": task["state"]})
        self._save(task)
        return self._summary(task)

    def recover(
        self,
        task_id: str,
        action: str,
        *,
        attempt_id: str = "",
        candidate_url: str = "",
        reason: str = "",
        allow_paid: bool = False,
        expected_job_revision: int | None = None,
        version_digest: str = "",
    ) -> dict[str, Any]:
        """Resolve one waiting_user failure without implicit retries.

        ``retry`` is a bounded retry of a known transient failure.  An unknown
        delivery requires ``retry_unknown`` plus ``allow_paid=True``.  A
        replacement must come from the frozen snapshot candidates.  Skipping
        and accepting a limited pack keep their diagnostic receipts.
        """
        with _task_write(self.tasks_dir):
            task = self._load(task_id)
            if task.get("state") != "waiting_user":
                raise TaskError("task does not wait for a user decision")
            if expected_job_revision not in (None, ""):
                try:
                    revision = int(expected_job_revision)
                except (TypeError, ValueError) as exc:
                    raise TaskError("task revision is invalid") from exc
                if revision != int(task.get("jobRevision") or 0):
                    raise TaskError("task changed; refresh before recovery")
            if action == "approve_version":
                # A version change stops before any paid call.  Approving the
                # exact reported digest resumes this very task instead of
                # creating a second plan for the same page.
                return self._approve_authoring_version(task, version_digest)
            attempts = task.get("attempts") or []
            target = None
            if attempt_id:
                target = next(
                    (
                        item
                        for item in attempts
                        if item.get("attemptId") == attempt_id
                    ),
                    None,
                )
                if target is None:
                    raise TaskError("attempt not found")
            else:
                target = next(
                    (
                        item
                        for item in reversed(attempts)
                        if item.get("status") in ("failed", "partial", "unknown")
                        and not item.get("resolution")
                    ),
                    None,
                )
            reason_text = _clean_text(reason)
            if action == "accept_limits":
                if not reason_text:
                    raise TaskError("limited pack acceptance needs a reason")
                if (
                    task.get("authoringPayment") is not None
                    or task.get("authoringRecovery") is not None
                ):
                    # Sending the pack back to authoring would dispatch the
                    # stage whose answer is already here, unpaid for a second
                    # time.  The stored answer is applied first.
                    raise TaskError(
                        "a received answer is waiting to be applied; save it "
                        "locally before accepting limits"
                    )
                captured = sum(
                    1 for item in attempts if item.get("status") == "captured"
                )
                if task.get("goal") in ("brief", "draft") and captured == 0:
                    raise TaskError("limited pack has no captured source to author")
                self._finish_limited(task, reason_text)
                return self._summary(task)
            if action == "skip":
                if target is None:
                    raise TaskError("no unresolved attempt to skip")
                if not reason_text:
                    raise TaskError("skip needs a reason")
                target["resolution"] = "skipped"
                target["resolvedAt"] = _now()
                task["limitedReason"] = reason_text
                task["recovery"] = None
                task["lease"] = None
                task["requestedState"] = None
                task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                task["updatedAt"] = _now()
                self._append_event(
                    task,
                    "recovery_skipped",
                    {
                        "attemptId": target.get("attemptId"),
                        "url": target.get("sourceUrl"),
                        "reason": reason_text,
                    },
                )
                selected_urls = {
                    str(candidate)
                    for candidate in (task.get("plan") or {}).get("selectedUrls") or []
                }
                attempted_urls = {
                    str(item.get("sourceUrl") or "") for item in attempts
                }
                if all(url in attempted_urls for url in selected_urls):
                    captured = sum(
                        1 for item in attempts if item.get("status") == "captured"
                    )
                    if captured == 0:
                        task["state"] = "waiting_user"
                        task["failureReason"] = reason_text
                        self._save(task)
                    else:
                        self._finish_limited(task, reason_text)
                else:
                    task["state"] = "collecting"
                    task["phase"] = "capture"
                    task["failureReason"] = None
                    self._save(task)
                return self._summary(task)
            if action == "local_save" and task.get("authoringRecovery") is not None:
                return self._recover_authoring_local_save(task, task_id)
            if action == "local_save" and task.get("authoringPayment") is not None:
                # The answer arrived; only its ledger write failed.  Record
                # the same cost once instead of calling the provider again.
                return self._recover_authoring_payment(task, task_id)
            if action == "retry_unknown" and not attempt_id and _authoring_retry_available(task):
                if allow_paid is not True:
                    raise TaskError("LLM retry may be charged again; confirm it")
                original = _unclosed_paid_operation(task)
                # The explicit attempt gets its own id and keeps the link
                # to the operation whose delivery stayed unknown.
                task["authoringRetry"] = {
                    "retryId": uuid.uuid4().hex,
                    "retryOf": (original or {}).get("operationId"),
                    "original": original,
                    "allowPaid": True,
                    "requestedAt": _now(),
                }
                task["authoringOperation"] = None
                task["state"] = "waiting_agent"
                task["requestedState"] = None
                task["lease"] = None
                task["authoringWorkerId"] = None
                task["authoringStartedAt"] = None
                task["authoringHeartbeatAt"] = None
                task["failureKind"] = None
                task["failureReason"] = None
                task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                task["updatedAt"] = _now()
                self._append_event(
                    task, "authoring_retry_requested",
                    {
                        "allowPaid": True,
                        "reason": reason_text or None,
                        "retryId": task["authoringRetry"]["retryId"],
                        "retryOf": task["authoringRetry"]["retryOf"],
                    },
                )
                self._save(task)
                return self._summary(task)
            if target is None:
                if action == "local_save":
                    raise TaskError(
                        "the received result is no longer available; it cannot be "
                        "saved locally and a retry would call the provider"
                    )
                raise TaskError("no unresolved attempt to recover")
            source_url = str(target.get("sourceUrl") or "")
            if action == "local_save":
                if target.get("status") != "failed" or (
                    (target.get("result") or {}).get("errorKind") != "save_failed"
                ):
                    raise TaskError("attempt has no received payload to save locally")
                stored = target.get("result") or {}
                text = str(stored.get("text") or "")
                raw_text = str(stored.get("rawText") or text)
                if not text:
                    raise TaskError(
                        "received payload is no longer available; retrying would call the provider"
                    )
                try:
                    capture = self.sources.save_capture(
                        project_id=str(task.get("projectId") or ""),
                        page_id=str(task.get("pageId") or ""),
                        task_id=str(task.get("taskId") or ""),
                        attempt_id=str(target.get("attemptId") or ""),
                        input_snapshot_id=str(
                            (task.get("plan") or {}).get("inputSnapshotId") or ""
                        ),
                        requested_url=source_url,
                        provider=str(task.get("provider") or ""),
                        result={
                            "status": stored.get("readerStatus") or "ok",
                            "title": stored.get("title"),
                            "text": text,
                            "raw_text": raw_text,
                            "truncated": stored.get("truncated"),
                            "contentType": stored.get("contentType"),
                            "httpStatus": stored.get("httpStatus"),
                            "finalUrl": stored.get("finalUrl"),
                            "usage": stored.get("usage"),
                        },
                    )
                except (SourceError, OSError) as exc:
                    raise TaskError(f"local save failed again: {exc}") from exc
                target["status"] = (
                    "partial"
                    if str(capture.get("captureStatus") or "") == "partial"
                    else "captured"
                )
                target["finishedAt"] = _now()
                target["result"] = {
                    **stored,
                    "error": None,
                    "errorKind": None,
                    "sourceVersionId": capture.get("sourceVersionId"),
                }
                target.pop("rawText", None)
                task["recovery"] = None
                task["failureReason"] = None
                task["lease"] = None
                task["requestedState"] = None
                task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                task["updatedAt"] = _now()
                self._append_event(
                    task,
                    "capture_recovered",
                    {
                        "attemptId": target.get("attemptId"),
                        "url": source_url,
                        "sourceVersionId": capture.get("sourceVersionId"),
                        "status": target["status"],
                        "localSave": True,
                    },
                )
                task["state"] = "collecting"
                task["phase"] = "capture"
                self._save(task)
                return self._summary(task)
            if action not in ("retry", "retry_unknown", "replace"):
                raise TaskError(f"unsupported recovery action: {action}")
            if action == "retry_unknown":
                if target.get("status") != "unknown":
                    raise TaskError("retry_unknown needs an unknown attempt")
                if not allow_paid:
                    raise TaskError("unknown retry may be charged again; confirm it")
            elif action == "retry":
                if target.get("status") not in ("failed", "partial"):
                    raise TaskError("retry needs a known failed or partial attempt")
                if (target.get("result") or {}).get("errorKind") in (
                    "timeout_unknown",
                    "delivery_unknown",
                ):
                    raise TaskError("unknown delivery requires retry_unknown")
            target_url = source_url
            if action == "replace":
                candidate = _clean_text(candidate_url)
                snapshot_id = str(
                    (task.get("plan") or {}).get("inputSnapshotId") or ""
                )
                snapshot = self.content.read_snapshot(snapshot_id)
                candidates = {
                    str(item.get("url") or "")
                    for item in snapshot.get("candidates") or []
                }
                if not candidate or candidate not in candidates:
                    raise TaskError(
                        "replacement URL is not in the frozen candidate set"
                    )
                if candidate == source_url:
                    raise TaskError("replacement URL is the same; use retry")
                if not allow_paid:
                    raise TaskError("replacement adds a paid request; confirm it")
                target_url = candidate
            same_url = [
                item
                for item in attempts
                if str(item.get("sourceUrl") or "") == target_url
            ]
            if len(same_url) >= 2:
                raise TaskError(
                    "retry limit reached for this URL; prepare an explicit new task"
                )
            task["recovery"] = {
                "action": action,
                "targetUrl": target_url,
                "sourceAttemptId": target.get("attemptId"),
                "allowPaid": bool(allow_paid),
                "requestedAt": _now(),
            }
            task["state"] = "collecting"
            task["phase"] = "capture"
            task["lease"] = None
            task["requestedState"] = None
            task["failureReason"] = None
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            task["updatedAt"] = _now()
            self._append_event(
                task,
                "recovery_requested",
                {
                    "action": action,
                    "attemptId": target.get("attemptId"),
                    "url": target_url,
                    "allowPaid": bool(allow_paid),
                    "reason": reason_text or None,
                },
            )
            self._save(task)
            return self._summary(task)

    def _approve_authoring_version(
        self, task: dict[str, Any], digest: str
    ) -> dict[str, Any]:
        """Record the user decision for one exact version-change report."""
        change = task.get("authoringVersionChange") or {}
        expected = str(change.get("digest") or "")
        if task.get("failureKind") != "version_mismatch" or not expected:
            raise TaskError("this task has no pending version change")
        answered = _clean_text(digest)
        if not answered:
            raise TaskError("version approval needs the reported digest")
        if answered != expected:
            # A stale or foreign digest must not authorise a recompute.
            raise TaskError("version approval does not match the reported digest")
        plan = dict(task.get("plan") or {})
        plan["versionApproval"] = expected
        # The approval is part of the plan inputs, so both digests must describe
        # the approved plan instead of the pre-approval one.
        plan["planDigest"] = _plan_digest(plan)
        task["plan"] = plan
        task["planDigest"] = plan["planDigest"]
        task["authoringVersionApproved"] = {
            "digest": expected,
            "approvedAt": _now(),
            "requiresRecompute": list(change.get("requiresRecompute") or []),
            "reusable": list(change.get("reusable") or []),
        }
        task["authoringVersionChange"] = None
        task["state"] = "waiting_agent"
        task["phase"] = "authoring"
        task["failureKind"] = None
        task["failureReason"] = None
        task["lease"] = None
        task["requestedState"] = None
        # Release the ownership the blocked run held, so any worker may claim
        # this same task and recompute the approved stages.
        task["authoringWorkerId"] = None
        task["authoringStartedAt"] = None
        task["authoringHeartbeatAt"] = None
        task["updatedAt"] = _now()
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        self._append_event(
            task,
            "authoring_version_approved",
            {"digest": expected, "reusable": list(change.get("reusable") or [])},
        )
        self._save(task)
        return self._summary(task)

    def _recover_authoring_local_save(
        self, task: dict[str, Any], task_id: str
    ) -> dict[str, Any]:
        """Write a received-but-unsaved LLM result to the checkpoint (KA-AUTO-06).

        The provider answer was already received and settled before the local
        write failed.  This persists the retained state verbatim, so no provider
        call is made and the known usage is not repeated or zeroed.  Called
        inside ``_task_write``; it only writes the authoring checkpoint.
        """
        from .content_authoring import write_authoring_checkpoint

        retained = (task.get("authoringRecovery") or {}).get("retained")
        if not isinstance(retained, dict) or not retained:
            # volatile answer is gone; retrying would call the provider again.
            raise TaskError(
                "the received authoring result is no longer available; it cannot "
                "be saved locally and a retry would call the provider"
            )
        if str(retained.get("taskId") or "") != task_id:
            raise TaskError("retained authoring result belongs to another task")
        checkpoint = (
            Path(str(self.project.path) + ".content")
            / "authoring"
            / f"{task_id}.json"
        )
        try:
            write_authoring_checkpoint(checkpoint, retained)
        except OSError as exc:
            raise TaskError(f"local save failed again: {exc}") from exc
        task["authoringRecovery"] = None
        task["failureKind"] = None
        task["failureReason"] = None
        task["lease"] = None
        task["requestedState"] = None
        # The retained checkpoint is durable now, so any worker may continue.
        task["authoringWorkerId"] = None
        task["state"] = "waiting_agent"
        task["phase"] = "authoring"
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        task["updatedAt"] = _now()
        self._append_event(task, "authoring_recovered", {"localSave": True})
        self._save(task)
        return self._summary(task)

    def _recover_authoring_payment(
        self, task: dict[str, Any], task_id: str
    ) -> dict[str, Any]:
        """Close the received answer's ledger entry, then apply the answer.

        The provider already answered and the receipt kept the text, so
        this settles exactly that operation once and replays the stored
        text through its own stage parsing.  Only a checkpoint that holds
        the applied result and its mark clears the receipt; anything else
        stays blocked instead of claiming the answer was used.
        Called inside ``_task_write``.
        """
        receipt = task.get("authoringPayment")
        if not isinstance(receipt, dict) or not receipt:
            raise TaskError("no received payment receipt to record")
        operation = str(receipt.get("operationId") or "")
        actual = receipt.get("actual")
        if not operation or type(actual) is not int or actual < 0:
            raise TaskError("payment receipt is incomplete")
        if str(receipt.get("taskId") or "") != task_id:
            raise TaskError("payment receipt belongs to another task")
        try:
            budget = _batch_budget(self.project, self.project.path, task)
            if budget is None:
                raise TaskError("payment receipt has no durable ledger")
            # Idempotent: the same operation and spend are one charge.
            budget.settle(operation, int(actual))
        except (BatchError, OSError) as exc:
            raise TaskError(f"payment recovery failed: {exc}") from exc
        received = _received_answer(self.project.path, task_id, operation)
        applied = _receipt_applied(self.project.path, task_id, operation, received)
        unusable = ""
        rejection = ""
        if received is not None and not applied:
            try:
                self._apply_received_answer(task, received)
            except _AnswerKept:
                # Nothing was learned about the answer: keep the receipt and
                # stay blocked until the local write works again.
                raise
            except TaskError as exc:
                # The stage refused the stored text itself (bad JSON, a
                # failed validation): the answer cannot ever be applied.
                unusable = "rejected"
                rejection = str(exc)
            else:
                applied = _receipt_applied(self.project.path, task_id, operation, received)
                if not applied:
                    # The replay stopped because the stage input changed, so
                    # the stored text no longer answers this input.
                    unusable = "stale"
        task["authoringPayment"] = None
        task["authoringOperation"] = None
        task["lease"] = None
        task["requestedState"] = None
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        task["updatedAt"] = _now()
        if applied:
            task["failureKind"] = None
            task["failureReason"] = None
            task["authoringWorkerId"] = None
            task["authoringStartedAt"] = None
            task["authoringHeartbeatAt"] = None
            task["state"] = "waiting_agent"
            task["phase"] = "authoring"
            self._append_event(
                task,
                "authoring_received_applied",
                {
                    "operationId": operation,
                    "actual": int(actual),
                    "stage": (received or {}).get("stage"),
                    "inputDigest": (received or {}).get("inputDigest"),
                    "localSave": True,
                },
            )
            self._save(task)
            # Only now, after the checkpoint and the task own the result.
            _drop_received_answer(self.project.path, task_id, operation)
            return self._summary(task)
        if unusable:
            # A stored answer that can never be applied must not leave the
            # task without an honest exit.  The spend is already closed above,
            # so the receipt text is dropped and the reason is recorded.
            try:
                _drop_received_answer(self.project.path, task_id, operation)
            except OSError:
                pass
            task["authoringPayment"] = None
            task["authoringOperation"] = None
            task["lease"] = None
            task["requestedState"] = None
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            task["updatedAt"] = _now()
            if unusable == "stale":
                # The input moved on (a new version or plan), and the
                # approved recompute is the honest next step.
                task["failureKind"] = None
                task["failureReason"] = None
                task["state"] = "waiting_agent"
                task["phase"] = "authoring"
                task["authoringWorkerId"] = None
                task["authoringStartedAt"] = None
                task["authoringHeartbeatAt"] = None
                self._append_event(
                    task,
                    "authoring_received_discarded",
                    {"operationId": operation, "actual": int(actual), "why": "stale_input"},
                )
            else:
                task["failureKind"] = "answer_rejected"
                task["failureReason"] = (
                    "the received answer cost is recorded from its receipt, but "
                    f"its stage rejected the stored text: {rejection}. The same "
                    "input will not be sent again automatically; decide how to "
                    "continue."
                )
                task["state"] = "waiting_user"
                task["phase"] = "authoring"
                self._append_event(
                    task,
                    "authoring_received_rejected",
                    {"operationId": operation, "actual": int(actual), "why": rejection},
                )
            self._save(task)
            return self._summary(task)
        # Nothing usable to apply: stay blocked, keep the receipt so the same
        # input is never sent again, and say honestly what was recorded.
        task["failureKind"] = "answer_not_applied"
        task["failureReason"] = (
            "the received answer cost is recorded from its receipt, but the "
            "answer text is unavailable or its stage rejected it; the stage "
            "stays blocked instead of asking or paying again"
        )
        task["state"] = "waiting_user"
        task["phase"] = "authoring"
        self._append_event(
            task,
            "authoring_payment_recorded",
            {"operationId": operation, "actual": int(actual), "localSave": True},
        )
        self._save(task)
        return self._summary(task)

    def _apply_received_answer(
        self, task: dict[str, Any], received: Mapping[str, Any]
    ) -> None:
        """Replay a stored answer through its own stage without a new send.

        The stage keeps its own parsing, validation and checkpoint write, and
        the application mark rides in that same write: a crash can never
        leave a mark without its result or a result without its mark.
        Called inside ``_task_write``.
        """
        from .content_authoring import (
            PROMPT_VERSION,
            AuthoringError,
            AuthoringPipeline,
            AuthoringSaveFailed,
            stage_input_digest,
        )

        operation = str(received.get("operationId") or "")
        transport = _ReceivedReplayTransport(
            received,
            lambda messages: stage_input_digest(PROMPT_VERSION, messages),
        )
        try:
            pipeline = AuthoringPipeline(
                self.project,
                task,
                transport=transport,
                prompt_version=PROMPT_VERSION,
                control=None,
                budget=None,
            )
        except AuthoringError as exc:
            raise TaskError(f"the received answer cannot be applied: {exc}") from exc
        applications = pipeline.state.setdefault("receivedApplications", {})
        mark = {
            "operationId": operation,
            "stage": received.get("stage"),
            "inputDigest": received.get("inputDigest"),
            "actual": received.get("actual"),
            "appliedAt": _now(),
        }
        save = pipeline._save

        def save_with_mark() -> None:
            # Armed only once the stored answer reached its own stage.
            if transport.replayed:
                applications[operation] = mark
                for stale in list(applications)[:-_RECEIVED_APPLICATION_LIMIT]:
                    applications.pop(stale, None)
            save()

        pipeline._save = save_with_mark
        try:
            pipeline.run()
        except _ReceivedReplayStop:
            return
        except AuthoringSaveFailed as exc:
            # A transient local write failure is not a verdict on the answer:
            # keep the receipt so the same stored text can be applied later.
            raise _AnswerKept(f"the received answer was not applied: {exc}") from exc
        except AuthoringError as exc:
            raise TaskError(f"the received answer was not applied: {exc}") from exc

    def _finish_limited(self, task: dict[str, Any], reason: str) -> None:
        task["limitedReason"] = reason
        task["recovery"] = None
        task["requestedState"] = None
        task["lease"] = None
        task["result"] = _limited_result(task, reason)
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        task["updatedAt"] = _now()
        self._append_event(task, "task_limited", task["result"])
        if task.get("goal") in ("brief", "draft"):
            task["state"] = "waiting_agent"
            task["phase"] = "authoring"
        else:
            task["state"] = "succeeded"
            task["phase"] = "done"
            task["finishedAt"] = _now()
        self._save(task)

    # ------------------------------------------------------------------
    # event helpers (also used by the worker)
    # ------------------------------------------------------------------
    @staticmethod
    def _append_event(
        task: dict[str, Any], event_type: str, data: dict[str, Any]
    ) -> dict[str, Any]:
        sequence = int(task.get("eventSequence") or 0) + 1
        event = {
            "sequence": sequence,
            "eventId": uuid.uuid4().hex,
            "type": event_type,
            "at": _now(),
            **data,
        }
        task.setdefault("events", []).append(event)
        task["eventSequence"] = sequence
        return event


class TaskWorker:
    """One local worker for the durable task store.

    The lease is persisted in the task record.  A started attempt without a
    result is never replayed: after a restart it becomes ``waiting_user`` with
    an explicit unknown-delivery reason.
    """

    def __init__(
        self,
        kap_path: str | Path,
        *,
        provider: Any | None = None,
        interval: float = 0.15,
        lease_seconds: float = 15.0,
        llm_transport_factory: Any | None = None,
    ) -> None:
        self.kap_path = Path(kap_path)
        self.tasks_dir = _task_dir(self.kap_path)
        self.sources = SourceStore(self.kap_path)
        # Fake only exists when a test process asks for it explicitly.
        self.provider = provider
        if self.provider is None and _fake_enabled():
            self.provider = FakeReaderProvider()
        self.jina_provider = None
        self.llm_transport_factory = llm_transport_factory
        self.interval = max(0.05, float(interval))
        self.lease_seconds = max(1.0, float(lease_seconds))
        self.worker_id = uuid.uuid4().hex
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_heartbeat = 0.0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        self._write_worker("running")
        self._thread = threading.Thread(
            target=self._loop, name="keyassort-content-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        self._write_worker("stopped")

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._heartbeat()
                for path in _task_files(self.tasks_dir):
                    try:
                        self._process(path)
                    except Exception:
                        # One bad task must not kill the worker.  The task
                        # keeps its last durable state and is retried only if
                        # it is still queued/collecting with no started attempt.
                        continue
                try:
                    self._tick_batches()
                except Exception:
                    continue
            finally:
                self._stop.wait(self.interval)

    def _tick_batches(self) -> None:
        from .content_batch import BatchRunner, BatchStore

        if not BatchStore(self.kap_path).root.exists():
            return
        BatchRunner(self.kap_path).tick()

    def _heartbeat(self) -> None:
        now = time.monotonic()
        if now - self._last_heartbeat >= 2.0:
            self._last_heartbeat = now
            self._write_worker("running")

    def _write_worker(self, status: str) -> None:
        try:
            _atomic_write(
                self.tasks_dir / "_worker.json",
                {
                    "workerId": self.worker_id,
                    "status": status,
                    "startedAt": getattr(self, "_started_at", None) or _now(),
                    "heartbeatAt": _now(),
                },
            )
            self._started_at = getattr(self, "_started_at", None) or _now()
        except OSError:
            pass

    def _process(self, path: Path) -> None:
        self._process_task(path)

    def _process_task(self, path: Path) -> None:
        try:
            initial = _read_json(path)
        except TaskError:
            return
        if isinstance(initial, dict):
            plan = initial.get("plan") or {}
            if plan.get("executionMode") == "auto" and (
                initial.get("state") == "waiting_agent"
                or (
                    initial.get("state") == "running"
                    and initial.get("phase") == "authoring"
                )
            ):
                owner = initial.get("authoringWorkerId")
                if owner and owner != self.worker_id:
                    # KA-AUTO-08: never declare a live owner dead.  Only a
                    # claim that did not refresh within the grace window is
                    # treated as abandoned and marked unknown (no blind replay).
                    if not self._authoring_owner_expired(initial):
                        return
                    self._mark_authoring_unknown(path)
                    return
                self._process_authoring(path)
                return
        while True:
            with _task_write(self.tasks_dir):
                task = _read_json(path)
                if not isinstance(task, dict):
                    return
                state = str(task.get("state") or "")
                if state not in _ACTIVE_STATES and state != "paused":
                    return
                if state == "paused":
                    return
                started_attempt = next(
                    (
                        item
                        for item in task.get("attempts") or []
                        if item.get("status") == "started"
                    ),
                    None,
                )
                if started_attempt is not None:
                    recovered = self.sources.find_by_attempt(
                        str(task.get("taskId") or ""),
                        str(started_attempt.get("attemptId") or ""),
                    )
                    if recovered is not None:
                        self._complete_from_source(task, started_attempt, recovered)
                        if task.get("state") == "waiting_user":
                            return
                        continue
                    self._mark_unknown(task, started_attempt)
                    return
                if state == "pausing" or task.get("requestedState") == "pause":
                    if self._authoring_owner_live(task):
                        return
                    self._ack_pause(task)
                    return
                if state == "cancelling" or task.get("requestedState") == "cancel":
                    if self._authoring_owner_live(task):
                        return
                    self._ack_cancel(task)
                    return
                if state == "queued":
                    self._claim(task)
                if not self._lease_valid(task):
                    self._set_lease(task)
                    self._save(task)
                selected = [
                    str(url)
                    for url in (task.get("plan") or {}).get("selectedUrls") or []
                ]
                recovery = task.get("recovery")
                if recovery:
                    url = str(recovery.get("targetUrl") or "")
                    if not url:
                        task["recovery"] = None
                        self._save(task)
                        continue
                    recovery_of = str(recovery.get("sourceAttemptId") or "")
                    task["recovery"] = None
                else:
                    attempted_urls = {
                        str(item.get("sourceUrl") or "")
                        for item in task.get("attempts") or []
                    }
                    index = next(
                        (
                            position
                            for position, candidate in enumerate(selected)
                            if candidate not in attempted_urls
                        ),
                        None,
                    )
                    if index is None:
                        if self._ack_pending_control(task):
                            return
                        self._finish_success(task)
                        return
                    url = selected[index]
                    recovery_of = ""
                attempt = {
                    "attemptId": uuid.uuid4().hex,
                    "sourceUrl": url,
                    "status": "started",
                    "reservedAt": _now(),
                    "startedAt": _now(),
                    "finishedAt": None,
                    "result": None,
                }
                if recovery_of:
                    attempt["recoveryOf"] = recovery_of
                task.setdefault("attempts", []).append(attempt)
                task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                task["updatedAt"] = _now()
                TaskService._append_event(
                    task,
                    "request_reserved",
                    {
                        "attemptId": attempt["attemptId"],
                        "url": url,
                        "reserved": len(task["attempts"]),
                        "budget": len(selected),
                        **({"recoveryOf": recovery_of} if recovery_of else {}),
                    },
                )
                self._save(task)  # persist before dispatch
                attempt_id = attempt["attemptId"]

            try:
                result = self._provider_for(task).capture(url)
            except ReaderConfigError as exc:
                result = {
                    "status": "failed",
                    "kind": "config_error",
                    "error": str(exc),
                    "title": None,
                    "text": "",
                    "raw_text": "",
                    "truncated": False,
                    "bytes": 0,
                }
            except Exception as exc:  # provider failure is a known outcome here
                result = {
                    "status": "failed",
                    "kind": "provider_exception",
                    "error": f"{exc.__class__.__name__}: {exc}",
                    "title": None,
                    "text": "",
                    "raw_text": "",
                    "truncated": False,
                    "bytes": 0,
                }

            with _task_write(self.tasks_dir):
                task = _read_json(path)
                if not isinstance(task, dict):
                    return
                current = next(
                    (
                        item
                        for item in task.get("attempts") or []
                        if item.get("attemptId") == attempt_id
                    ),
                    None,
                )
                if current is None or current.get("status") != "started":
                    return
                if result.get("status") == "unknown":
                    current["status"] = "unknown"
                    current["finishedAt"] = _now()
                    current["result"] = {
                        "error": result.get("error") or "delivery is unknown",
                        "errorKind": result.get("kind") or "timeout_unknown",
                        "httpStatus": result.get("httpStatus"),
                        "sourceVersionId": None,
                    }
                    task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                    task["updatedAt"] = _now()
                    TaskService._append_event(
                        task,
                        "capture_unknown",
                        {
                            "attemptId": attempt_id,
                            "url": url,
                            "reason": current["result"]["error"],
                        },
                    )
                    task["lease"] = None
                    task["phase"] = "capture"
                    task["failureReason"] = (
                        "a request was dispatched but its delivery is unknown; "
                        "retrying could charge it again"
                    )
                    if self._ack_pending_control(task):
                        return
                    task["state"] = "waiting_user"
                    self._save(task)
                    return

                source_meta = None
                save_error = None
                clean_text = str(result.get("text") or "")
                if clean_text.strip():
                    try:
                        source_meta = self.sources.save_capture(
                            project_id=str(task.get("projectId") or ""),
                            page_id=str(task.get("pageId") or ""),
                            task_id=str(task.get("taskId") or ""),
                            attempt_id=attempt_id,
                            input_snapshot_id=str(
                                (task.get("plan") or {}).get("inputSnapshotId") or ""
                            ),
                            requested_url=url,
                            provider=str(task.get("provider") or ""),
                            result=result,
                        )
                    except (SourceError, OSError) as exc:
                        save_error = f"response received but save failed: {exc}"
                elif result.get("status") in ("ok", "partial"):
                    save_error = "reader returned no body to save"
                if source_meta is not None and result.get("status") == "ok":
                    current["status"] = "captured"
                elif source_meta is not None and result.get("status") == "partial":
                    current["status"] = "partial"
                else:
                    current["status"] = "failed"
                current["finishedAt"] = _now()
                current["result"] = {
                    "title": result.get("title"),
                    "text": clean_text,
                    "bytes": len(clean_text.encode("utf-8")),
                    "truncated": bool(result.get("truncated")),
                    "contentType": result.get("contentType"),
                    "error": save_error or result.get("error"),
                    "errorKind": "save_failed" if save_error else result.get("kind"),
                    "httpStatus": result.get("httpStatus"),
                    "finalUrl": result.get("finalUrl"),
                    "usage": result.get("usage"),
                    "sourceVersionId": (
                        source_meta.get("sourceVersionId") if source_meta else None
                    ),
                }
                if save_error:
                    current["result"]["rawText"] = str(
                        result.get("raw_text") or clean_text
                    )
                    current["result"]["readerStatus"] = str(
                        result.get("status") or "ok"
                    )
                task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                task["updatedAt"] = _now()
                if current["status"] == "captured":
                    TaskService._append_event(
                        task,
                        "capture_saved",
                        {
                            "attemptId": attempt_id,
                            "url": url,
                            "title": current["result"].get("title"),
                            "bytes": current["result"]["bytes"],
                            "truncated": current["result"]["truncated"],
                            "sourceVersionId": current["result"]["sourceVersionId"],
                        },
                    )
                elif current["status"] == "partial":
                    TaskService._append_event(
                        task,
                        "capture_partial",
                        {
                            "attemptId": attempt_id,
                            "url": url,
                            "reason": current["result"].get("error"),
                            "sourceVersionId": current["result"]["sourceVersionId"],
                        },
                    )
                else:
                    TaskService._append_event(
                        task,
                        "capture_failed",
                        {
                            "attemptId": attempt_id,
                            "url": url,
                            "error": current["result"].get("error"),
                            "errorKind": current["result"].get("errorKind"),
                            "httpStatus": current["result"].get("httpStatus"),
                            "sourceVersionId": current["result"]["sourceVersionId"],
                        },
                    )
                task["lease"] = None
                self._save(task)
                if current["status"] != "captured":
                    task["phase"] = "capture"
                    task["failureReason"] = (
                        current["result"].get("error")
                        or "reader returned a non-ok result"
                    )
                    task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                    task["updatedAt"] = _now()
                    if self._ack_pending_control(task):
                        return
                    TaskService._append_event(
                        task,
                        "task_waiting_user",
                        {"reason": task["failureReason"]},
                    )
                    task["state"] = "waiting_user"
                    self._save(task)
                    return
                if (
                    task.get("requestedState") == "cancel"
                    or task.get("state") == "cancelling"
                ):
                    self._ack_cancel(task)
                    return
                if (
                    task.get("requestedState") == "pause"
                    or task.get("state") == "pausing"
                ):
                    self._ack_pause(task)
                    return

    def _authoring_control(self, task_id: str) -> str:
        path = self.tasks_dir / f"{task_id}.json"
        with _TASK_LOCK:
            try:
                task = _read_json(path)
            except TaskError:
                return "stop"
        if task.get("requestedState") == "cancel" or task.get("state") == "cancelling":
            return "cancel"
        if task.get("requestedState") == "pause" or task.get("state") == "pausing":
            return "pause"
        if task.get("state") in (
            "paused",
            "cancelled",
            "succeeded",
            "failed",
            "stale",
            "waiting_user",
        ):
            # KA-AUTO-08: a waiting_user task is not a licence to keep
            # dispatching.  The worker that lost the article must stop issuing
            # new (paid) calls instead of overwriting a takeover decision.
            return "stop"
        if str(task.get("authoringWorkerId") or "") not in ("", self.worker_id):
            # KA-AUTO-08: another worker owns the claim; stop dispatching so two
            # live workers never run the same article twice.
            return "stop"
        self._touch_authoring_heartbeat(task_id)
        return "run"

    def _touch_authoring_heartbeat(self, task_id: str) -> None:
        """Refresh the live owner heartbeat between stages (KA-AUTO-08)."""
        path = self.tasks_dir / f"{task_id}.json"
        with _task_write(self.tasks_dir):
            try:
                task = _read_json(path)
            except TaskError:
                return
            if str(task.get("authoringWorkerId") or "") != self.worker_id:
                return
            task["authoringHeartbeatAt"] = _now()
            self._save(task)

    def _authoring_timeout(self, task: Mapping[str, Any]) -> float:
        profile = (task.get("plan") or {}).get("llmProfile") or {}
        try:
            value = float(profile.get("timeout_seconds") or 0)
        except (TypeError, ValueError):
            value = 0.0
        return value if value > 0 else 120.0

    def _authoring_owner_expired(self, task: Mapping[str, Any]) -> bool:
        """True once an unrefreshed authoring claim may be treated as dead.

        KA-AUTO-08: the window is driven by the live owner heartbeat, never by
        the age of the whole article.  A single request may run up to the
        profile timeout and the pipeline issues several, so the claim must stay
        valid across every stage; only a heartbeat that stopped refreshing may
        be reclaimed.
        """
        heartbeat = str(
            task.get("authoringHeartbeatAt") or task.get("authoringStartedAt") or ""
        )
        if not heartbeat:
            return True
        try:
            parsed = datetime.fromisoformat(heartbeat)
        except ValueError:
            return True
        age = (datetime.now(timezone.utc) - parsed).total_seconds()
        window = max(self.lease_seconds * 4, self._authoring_timeout(task) * 2, 60.0)
        return age > window

    def _mark_authoring_unknown(self, path: Path) -> None:
        """A different worker saw an in-flight authoring task: no blind replay."""
        with _task_write(self.tasks_dir):
            task = _read_json(path)
            if not isinstance(task, dict):
                return
            if task.get("state") not in ("waiting_agent", "running"):
                return
            if not task.get("authoringWorkerId"):
                return
            # KA-AUTO-08: re-check the heartbeat under the write lock.  A live
            # owner refreshes it while its long request runs, so an outer
            # snapshot that merely looked stale must not declare it dead.
            if not self._authoring_owner_expired(task):
                return
            task["state"] = "waiting_user"
            task["phase"] = "authoring"
            task["lease"] = None
            task["failureKind"] = "unknown_delivery"
            task["failureReason"] = (
                "authoring was interrupted; the last LLM delivery is unknown"
            )
            task["updatedAt"] = _now()
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            TaskService._append_event(task, "authoring_interrupted", {})
            self._save(task)

    def _block_authoring(self, path: Path, reason: str) -> None:
        """Stop autonomous authoring before dispatch (KA-AUTO-11)."""
        with _task_write(self.tasks_dir):
            task = _read_json(path)
            if not isinstance(task, dict):
                return
            task["state"] = "waiting_user"
            task["phase"] = "authoring"
            task["lease"] = None
            task["failureKind"] = "budget_missing"
            task["failureReason"] = reason
            task["updatedAt"] = _now()
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            TaskService._append_event(task, "authoring_blocked", {"reason": reason})
            self._save(task)

    def _process_authoring(self, path: Path) -> None:
        from .content_authoring import (
            AuthoringBlocked,
            AuthoringError,
            AuthoringPaused,
            AuthoringPipeline,
            AuthoringSaveFailed,
            AuthoringVersionMismatch,
        )
        from .content_llm import LLMError, OpenAIChatTransport

        with _task_write(self.tasks_dir):
            task = _read_json(path)
            if not isinstance(task, dict):
                return
            if task.get("state") not in ("waiting_agent", "running"):
                return
            # KA-AUTO-08: the claim is only exclusive when the owner is
            # re-checked under the same lock that grants it.  Two workers that
            # both passed the outer owner check must not both begin the same
            # authoring work and issue two identical provider calls.
            owner = task.get("authoringWorkerId")
            if owner and owner != self.worker_id:
                return
            if task.get("state") == "running":
                task["state"] = "waiting_agent"
            task["phase"] = "authoring"
            task["lease"] = None
            task["authoringWorkerId"] = self.worker_id
            task["authoringStartedAt"] = _now()
            # KA-AUTO-08: the heartbeat starts with the claim so the owner is
            # never judged dead by the age of the whole article before the
            # first stage refreshes it.
            task["authoringHeartbeatAt"] = task["authoringStartedAt"]
            # The open-operation marker belongs to the run that writes it;
            # this run re-derives it from its own journal.
            task["authoringOperation"] = None
            task["updatedAt"] = _now()
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            TaskService._append_event(task, "authoring_started", {})
            self._save(task)
        task_id = str(task.get("taskId") or "")
        plan = task.get("plan") or {}
        journal = None
        try:
            from .content_llm import LLMProfile

            profile = LLMProfile(
                **{
                    **(plan.get("llmProfile") or {}),
                    "secret_ref": plan.get("llmSecretRef"),
                }
            ).validate()
            transport = (
                self.llm_transport_factory(profile)
                if self.llm_transport_factory is not None
                else OpenAIChatTransport(profile)
            )
            with KapProject(self.kap_path) as project:
                budget = None
                budget_error = None
                try:
                    from .content_batch import BatchBudget, BatchService, BatchStore

                    service = BatchService(project)
                    page_id = str(task.get("pageId") or "")
                    batch_id = str(plan.get("batchId") or "")
                    if batch_id:
                        budget = BatchBudget(service, batch_id, page_id)
                    else:
                        for record in BatchStore(self.kap_path).list():
                            for page in (record.get("plan") or {}).get("pages") or []:
                                if page.get("taskId") == task_id:
                                    budget = BatchBudget(
                                        service, record["batchId"], page["pageId"]
                                    )
                                    break
                            if budget is not None:
                                break
                        if budget is None:
                            # KA-AUTO-11: a standalone auto run must be accounted
                            # by a durable single-page ledger.  Never fall back to
                            # an unbounded ``budget=None``.
                            single_id = service.ensure_page_batch(
                                page_id=page_id,
                                page_title=plan.get("pageTitle"),
                                snapshot_id=str(plan.get("inputSnapshotId") or ""),
                                page_record_revision=int(
                                    plan.get("pageRecordRevision") or 0
                                ),
                                goal=str(plan.get("goal") or "brief"),
                                provider=str(plan.get("provider") or "jina"),
                                profile=plan.get("llmProfile") or {},
                                profile_digest=str(plan.get("llmProfileDigest") or ""),
                                secret_ref=str(plan.get("llmSecretRef") or ""),
                                max_total_tokens=int(plan.get("maxTotalTokens") or 0),
                                task_id=task_id,
                            )
                            budget = BatchBudget(service, single_id, page_id)
                except (BatchError, OSError) as exc:
                    budget = None
                    budget_error = str(exc)
                if budget is None:
                    # A budget that cannot be established must block before any
                    # dispatch, never run unbounded.
                    self._block_authoring(
                        path,
                        "autonomous authoring has no durable token budget: "
                        + (budget_error or "ledger unavailable"),
                    )
                    return
                journal = _PaidOperationJournal(
                    budget,
                    _payment_receipt_path(self.kap_path, task_id),
                    task_id=task_id,
                    retry_of=str(
                        (task.get("authoringRetry") or {}).get("retryOf") or ""
                    ),
                    retry_id=str(
                        (task.get("authoringRetry") or {}).get("retryId") or ""
                    ),
                )
                pipeline = AuthoringPipeline(
                    project,
                    task,
                    transport=transport,
                    control=lambda: self._authoring_control(task_id),
                    budget=journal,
                )
                result = pipeline.run()
        except AuthoringPaused as exc:
            with _task_write(self.tasks_dir):
                current = _read_json(path)
                if not isinstance(current, dict):
                    return
                # Only the live owner confirms a control, and never
                # over a record another worker already finished.
                if not self._owns_authoring_control(current):
                    return
                current["failureReason"] = str(exc)
                # Keep the open paid call: resuming must not pay twice.
                current["authoringOperation"] = (
                    journal.unclosed() if journal is not None else None
                )
                current["updatedAt"] = _now()
                if (
                    current.get("requestedState") == "cancel"
                    or current.get("state") == "cancelling"
                ):
                    self._ack_cancel(current)
                else:
                    self._ack_pause(current)
            return
        except AuthoringSaveFailed as exc:
            # KA-AUTO-06: ответ получен и разобран, но локальная запись
            # checkpoint не удалась. Удерживаем полученный результат в задаче
            # для local-save recovery; доставка/биллинг уже состоялись и не
            # повторяются молча.
            with _task_write(self.tasks_dir):
                current = _read_json(path)
                if not isinstance(current, dict):
                    return
                if not self._owns_authoring_control(current):
                    return
                current["failureReason"] = str(exc)
                current["failureKind"] = "save_failed"
                current["authoringOperation"] = (
                    journal.unclosed() if journal is not None else None
                )
                current["phase"] = "authoring"
                current["lease"] = None
                current["updatedAt"] = _now()
                current["jobRevision"] = int(current.get("jobRevision") or 0) + 1
                # Keep the retained answer before any control acknowledgement:
                # a pause/cancel that raced this failure must not drop it and
                # force the same chunk to be requested again.
                current["authoringRecovery"] = {
                    "kind": "save_failed",
                    "stage": "authoring",
                    "retained": exc.retained,
                    "receivedAt": _now(),
                }
                TaskService._append_event(
                    current,
                    "authoring_save_failed",
                    {"reason": str(exc)},
                )
                if self._ack_pending_control(current):
                    # _ack_pause/_ack_cancel persist the whole record, including
                    # the retained answer.
                    return
                current["state"] = "waiting_user"
                self._save(current)
            return
        except AuthoringVersionMismatch as exc:
            with _task_write(self.tasks_dir):
                current = _read_json(path)
                if not isinstance(current, dict):
                    return
                if not self._owns_authoring_control(current):
                    return
                # Nothing was sent: the report names the stages to recompute
                # and the digest the user must approve in a new preview.
                current["failureReason"] = str(exc)
                current["failureKind"] = exc.kind
                current["authoringVersionChange"] = {
                    "digest": str(exc.report.get("digest") or ""),
                    "requiresRecompute": list(exc.report.get("requiresRecompute") or []),
                    "reusable": list(exc.report.get("reusable") or []),
                    "reason": exc.reason,
                    "promptVersion": exc.report.get("promptVersion"),
                    "previousPromptVersion": exc.report.get("previousPromptVersion"),
                }
                current["phase"] = "authoring"
                current["lease"] = None
                current["updatedAt"] = _now()
                current["jobRevision"] = int(current.get("jobRevision") or 0) + 1
                TaskService._append_event(
                    current, "authoring_version_change", current["authoringVersionChange"]
                )
                if self._ack_pending_control(current):
                    return
                current["state"] = "waiting_user"
                self._save(current)
            return
        except (
            AuthoringBlocked,
            AuthoringError,
            BatchError,
            BudgetError,
            ContentError,
            LLMError,
            LLMProfileError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
        ) as exc:
            with _task_write(self.tasks_dir):
                current = _read_json(path)
                if not isinstance(current, dict):
                    return
                if not self._owns_authoring_control(current):
                    return
                current["failureReason"] = str(exc)
                current["failureKind"] = getattr(exc, "kind", None) or (
                    "budget_exhausted" if isinstance(exc, BudgetError) else None
                )
                payment = journal.failed_settlement if journal is not None else None
                if payment is not None:
                    # The answer arrived and the provider answered; only
                    # the ledger write failed.  Keep the receipt so
                    # local_save can record the same spend once.
                    current["failureKind"] = "payment_save_failed"
                    current["authoringPayment"] = payment
                elif journal is not None and journal.failed_receipt:
                    # Even the receipt is unwritable: the previous
                    # reservation stays held, so the same stage cannot
                    # be dispatched again for free.
                    current["failureKind"] = "payment_save_failed"
                    current["authoringPayment"] = None
                current["authoringOperation"] = (
                    journal.unclosed() if journal is not None else None
                )
                current["phase"] = "authoring"
                current["lease"] = None
                current["updatedAt"] = _now()
                current["jobRevision"] = int(current.get("jobRevision") or 0) + 1
                TaskService._append_event(
                    current,
                    "authoring_blocked",
                    {"reason": str(exc)},
                )
                if self._ack_pending_control(current):
                    return
                current["state"] = "waiting_user"
                self._save(current)
            return
        with _task_write(self.tasks_dir):
            current = _read_json(path)
            if not isinstance(current, dict):
                return
            if not self._owns_authoring_control(current):
                return
            verdict = str((result.get("checks") or {}).get("result") or "")
            if verdict != "passed":
                # П3: quality never leaves the task without a readable artifact,
                # and never parks it in waiting_user.  The draft and its defect
                # manifest are registered; the task simply stops here.
                defects = (result.get("checks") or {}).get("defects") or []
                current["failureKind"] = "quality_defects"
                current["failureReason"] = (
                    "self-check did not pass; the registered draft carries "
                    f"{len(defects)} recorded defect(s)"
                )
                current["authoringDefects"] = defects
                current["phase"] = "authoring"
                current["lease"] = None
                current["updatedAt"] = _now()
                current["jobRevision"] = int(current.get("jobRevision") or 0) + 1
                TaskService._append_event(
                    current,
                    "authoring_quality_defects",
                    {"result": verdict, "defects": defects[:50]},
                )
                if not self._ack_pending_control(current):
                    current["state"] = "waiting_agent"
                    self._save(current)
                return
            if current.get("state") == "running":
                current["state"] = "waiting_agent"
                current["phase"] = "authoring"
                current["failureReason"] = (
                    "artifacts registered; final receipt is missing"
                )
                current["updatedAt"] = _now()
                self._save(current)

    def _provider_for(self, task: dict[str, Any]) -> Any:
        name = str(task.get("provider") or "")
        if name == "fake":
            if self.provider is None:
                raise ReaderConfigError(
                    "fake reader is test-only; set KEYASSORT_CONTENT_FAKE=1 for tests"
                )
            return self.provider
        if name == "jina":
            if self.jina_provider is None:
                self.jina_provider = JinaReaderProvider.from_env()
            if self.jina_provider is None:
                raise ReaderConfigError("JINA_API_KEY is not configured")
            return self.jina_provider
        raise TaskError(f"unsupported reader provider: {name}")

    def _claim(self, task: dict[str, Any]) -> None:
        task["state"] = "collecting"
        task["phase"] = "capture"
        task["startedAt"] = task.get("startedAt") or _now()
        task["updatedAt"] = _now()
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        TaskService._append_event(task, "worker_started", {"workerId": self.worker_id})
        self._set_lease(task)
        self._save(task)

    def _set_lease(self, task: dict[str, Any]) -> None:
        task["lease"] = {
            "owner": self.worker_id,
            "expiresAt": _now_plus(self.lease_seconds),
        }

    def _lease_valid(self, task: dict[str, Any]) -> bool:
        lease = task.get("lease") or {}
        if lease.get("owner") != self.worker_id:
            return False
        try:
            expires = datetime.fromisoformat(str(lease.get("expiresAt") or ""))
        except ValueError:
            return False
        return expires > datetime.now(timezone.utc)

    def _owns_authoring_control(self, task: Mapping[str, Any]) -> bool:
        """Only the live owner confirms a control; a finished record is final.

        The blocked HTTP answer returns to the worker that sent it, so that
        worker -- not a second one that merely saw ``cancelling`` -- writes
        the terminal state, exactly once.
        """
        if str(task.get("state") or "") in TERMINAL_STATES:
            return False
        owner = str(task.get("authoringWorkerId") or "")
        return not owner or owner == self.worker_id

    def _authoring_owner_live(self, task: Mapping[str, Any]) -> bool:
        """A live authoring owner confirms its own control after its call.

        A second worker that merely sees ``pausing``/``cancelling`` must not
        acknowledge it: the owner still has a provider answer in flight and
        writes the outcome itself.
        """
        owner = str(task.get("authoringWorkerId") or "")
        if not owner or owner == self.worker_id:
            return False
        return not self._authoring_owner_expired(task)

    def _ack_pause(self, task: dict[str, Any]) -> None:
        if str(task.get("state") or "") in TERMINAL_STATES:
            # A pause never overwrites a finished record.
            return
        task["state"] = "paused"
        task["phase"] = (
            "authoring" if task.get("phase") == "authoring" else "capture"
        )
        task["requestedState"] = None
        task["lease"] = None
        task["updatedAt"] = _now()
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        data: dict[str, Any] = {"acknowledged": True}
        if task.get("failureReason"):
            data["reason"] = task["failureReason"]
        TaskService._append_event(task, "task_paused", data)
        self._save(task)

    def _ack_cancel(self, task: dict[str, Any]) -> None:
        task["state"] = "cancelled"
        task["phase"] = "cancelled"
        task["requestedState"] = None
        task["lease"] = None
        task["finishedAt"] = _now()
        task["updatedAt"] = _now()
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        data: dict[str, Any] = {"acknowledged": True}
        if task.get("failureReason"):
            data["reason"] = task["failureReason"]
        TaskService._append_event(task, "task_cancelled", data)
        self._save(task)

    def _ack_pending_control(self, task: dict[str, Any]) -> bool:
        """Apply a pause/cancel that raced with the last response."""
        if (
            task.get("requestedState") == "cancel"
            or task.get("state") == "cancelling"
        ):
            self._ack_cancel(task)
            return True
        if task.get("requestedState") == "pause" or task.get("state") == "pausing":
            self._ack_pause(task)
            return True
        return False

    def _complete_from_source(
        self,
        task: dict[str, Any],
        attempt: dict[str, Any],
        meta: dict[str, Any],
    ) -> None:
        capture_status = str(meta.get("captureStatus") or "failed")
        status = {"ok": "captured", "partial": "partial"}.get(capture_status, "failed")
        attempt["status"] = status
        attempt["finishedAt"] = meta.get("capturedAt") or _now()
        attempt["result"] = {
            "title": meta.get("title"),
            "text": "",
            "bytes": int(meta.get("cleanBytes") or 0),
            "truncated": bool(meta.get("truncated")),
            "contentType": meta.get("contentType"),
            "error": None
            if status == "captured"
            else ("recovered non-ok reader result"),
            "errorKind": meta.get("errorKind"),
            "httpStatus": meta.get("httpStatus"),
            "finalUrl": meta.get("finalUrl"),
            "usage": meta.get("usage"),
            "sourceVersionId": meta.get("sourceVersionId"),
        }
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        task["updatedAt"] = _now()
        task["lease"] = None
        TaskService._append_event(
            task,
            "capture_recovered",
            {
                "attemptId": attempt.get("attemptId"),
                "url": attempt.get("sourceUrl"),
                "sourceVersionId": meta.get("sourceVersionId"),
                "status": status,
            },
        )
        if status != "captured":
            task["phase"] = "capture"
            task["failureReason"] = (
                "recovered a non-ok retained response; review before continuing"
            )
            if self._ack_pending_control(task):
                return
            task["state"] = "waiting_user"
        self._save(task)

    def _mark_unknown(self, task: dict[str, Any], attempt: dict[str, Any]) -> None:
        attempt["status"] = "unknown"
        attempt["finishedAt"] = _now()
        task["phase"] = "capture"
        task["lease"] = None
        task["failureReason"] = (
            "a request was dispatched but no durable response was recorded; "
            "retrying could charge it again"
        )
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        task["updatedAt"] = _now()
        TaskService._append_event(
            task,
            "capture_unknown",
            {
                "attemptId": attempt.get("attemptId"),
                "url": attempt.get("sourceUrl"),
                "reason": task["failureReason"],
            },
        )
        if self._ack_pending_control(task):
            return
        task["state"] = "waiting_user"
        self._save(task)

    def _finish_success(self, task: dict[str, Any]) -> None:
        if self._ack_pending_control(task):
            return
        if task.get("limitedReason"):
            task["requestedState"] = None
            task["lease"] = None
            task["recovery"] = None
            task["result"] = _limited_result(task, str(task["limitedReason"]))
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            task["updatedAt"] = _now()
            TaskService._append_event(task, "task_limited", task["result"])
            if task.get("goal") in ("brief", "draft"):
                task["state"] = "waiting_agent"
                task["phase"] = "authoring"
            else:
                task["state"] = "succeeded"
                task["phase"] = "done"
                task["finishedAt"] = _now()
            self._save(task)
            return
        attempts = task.get("attempts") or []
        captured = [item for item in attempts if item.get("status") == "captured"]
        task["requestedState"] = None
        task["lease"] = None
        task["updatedAt"] = _now()
        if task.get("goal") in ("brief", "draft"):
            task["state"] = "waiting_agent"
            task["phase"] = "authoring"
            task["result"] = {
                "goal": task.get("goal"),
                "goalCompleted": False,
                "requested": len((task.get("plan") or {}).get("selectedUrls") or []),
                "captured": len(captured),
                "note": (
                    "references captured; brief/map and self-check must be "
                    "registered by the server before the goal completes"
                ),
            }
            task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
            TaskService._append_event(task, "authoring_requested", task["result"])
            self._save(task)
            return
        task["state"] = "succeeded"
        task["phase"] = "done"
        task["finishedAt"] = _now()
        task["result"] = {
            "goal": task.get("goal"),
            "goalCompleted": True,
            "requested": len((task.get("plan") or {}).get("selectedUrls") or []),
            "captured": len(captured),
            "failed": len(attempts) - len(captured),
            "note": "references goal completed; reading/brief/draft are separate goals",
        }
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        TaskService._append_event(task, "task_succeeded", task["result"])
        self._save(task)

    def _save(self, task: dict[str, Any]) -> None:
        _atomic_write(self.tasks_dir / f"{task['taskId']}.json", task)


def _now_plus(seconds: float) -> str:
    from datetime import timedelta

    return (
        (datetime.now(timezone.utc) + timedelta(seconds=seconds))
        .replace(microsecond=0)
        .isoformat()
    )
