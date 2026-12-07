"""Durable content jobs and the local fake reference reader.

The task store is another sidecar namespace, ``<project.kap>.content/tasks``.
It is deliberately boring JSON: one record per task, one local worker, explicit
persisted attempts.  The worker never touches the network in this slice; the
fake provider only proves the lifecycle, reservations and crash handling.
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .content import ContentError, ContentService

__all__ = [
    "FakeReaderProvider",
    "TaskError",
    "TaskService",
    "TaskWorker",
    "TASK_SCHEMA_VERSION",
]

TASK_SCHEMA_VERSION = 1
SUPPORTED_GOALS = ("references",)
SUPPORTED_PROVIDERS = ("fake",)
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


class TaskError(ContentError):
    """Invalid task request or impossible lifecycle transition."""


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
        os.replace(temporary, path)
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


def _task_files(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(
        path for path in directory.glob("*.json") if _TASK_FILE_RE.fullmatch(path.name)
    )


def _task_dir(kap_path: str | Path) -> Path:
    return Path(str(Path(kap_path)) + ".content") / "tasks"


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _is_terminal(task: dict[str, Any]) -> bool:
    return task.get("state") in TERMINAL_STATES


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
            "truncated": False,
            "contentType": "text/plain",
        }


class TaskService:
    """Prepare/start/status/events/control for one open project."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self.content = ContentService(project)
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
        captured = [
            {
                "url": item.get("sourceUrl"),
                "title": (item.get("result") or {}).get("title"),
                "bytes": (item.get("result") or {}).get("bytes"),
                "truncated": bool((item.get("result") or {}).get("truncated")),
            }
            for item in attempts
            if item.get("status") == "captured"
        ]
        in_flight = sum(1 for item in attempts if item.get("status") == "started")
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
            "plan": {
                "inputSnapshotId": plan.get("inputSnapshotId"),
                "engine": plan.get("engine"),
                "depth": plan.get("depth"),
                "referencesRequested": plan.get("referencesRequested"),
                "candidateCount": plan.get("candidateCount"),
                "requestBudget": plan.get("requestBudget"),
                "selectedUrls": plan.get("selectedUrls") or [],
            },
            "progress": {
                "selected": len(plan.get("selectedUrls") or []),
                "reserved": len(attempts),
                "captured": len(captured),
                "inFlight": in_flight,
                "remaining": max(
                    0,
                    len(plan.get("selectedUrls") or []) - len(captured) - in_flight,
                ),
            },
            "captures": captured,
            "result": task.get("result"),
            "failureReason": task.get("failureReason"),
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
    def prepare(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "fake",
    ) -> dict[str, Any]:
        if goal not in SUPPORTED_GOALS:
            raise TaskError(f"unsupported task goal: {goal}")
        if provider not in SUPPORTED_PROVIDERS:
            raise TaskError(f"unsupported reader provider: {provider}")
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
        }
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
        return {
            "projectId": project_id,
            "pageId": page_id,
            "goal": goal,
            "provider": provider,
            "canStart": bool(selected) and active is None,
            "blockedReason": (
                "input candidate set is empty"
                if not selected
                else (
                    "a nonterminal task already exists for this page"
                    if active
                    else None
                )
            ),
            "existingTaskId": active.get("taskId") if active else None,
            "capabilities": {
                "reader": provider,
                "network": False,
                "executor": False,
                "paidRequests": 0,
            },
            "plan": plan,
        }

    def start(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "fake",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        with _TASK_LOCK:
            return self._start(
                page_id,
                goal=goal,
                provider=provider,
                idempotency_key=idempotency_key,
            )

    def _start(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "fake",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        prepared = self.prepare(page_id, goal=goal, provider=provider)
        plan = prepared.get("plan")
        if plan is None or not prepared.get("canStart"):
            if plan is None:
                raise TaskError(prepared.get("blockedReason") or "cannot start task")
            if not plan.get("selectedUrls"):
                raise TaskError("input candidate set is empty")
            existing_id = prepared.get("existingTaskId")
            if existing_id:
                existing = self._load(str(existing_id))
                if existing.get("planDigest") == plan["planDigest"]:
                    return self._summary(existing)
                raise TaskError(
                    "a nonterminal task with another plan exists for this page"
                )
            raise TaskError(prepared.get("blockedReason") or "cannot start task")
        digest = str(plan["planDigest"])
        key = _clean_text(idempotency_key) or digest
        tasks = self._all_tasks()
        for task in tasks:
            if task.get("idempotencyKey") == key:
                if task.get("planDigest") != digest:
                    raise TaskError("idempotency key is bound to another payload")
                return self._summary(task)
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

    # ------------------------------------------------------------------
    # controls
    # ------------------------------------------------------------------
    def request_pause(self, task_id: str) -> dict[str, Any]:
        with _TASK_LOCK:
            return self._request_pause(task_id)

    def _request_pause(self, task_id: str) -> dict[str, Any]:
        task = self._load(task_id)
        if _is_terminal(task):
            raise TaskError("task is already terminal")
        if task.get("requestedState") == "cancel":
            raise TaskError("cancellation is already requested")
        if task.get("state") == "paused":
            return self._summary(task)
        if task.get("state") in ("waiting_user", "failed", "stale"):
            raise TaskError("task waits for an explicit user decision")
        task["requestedState"] = "pause"
        task["updatedAt"] = _now()
        self._append_event(task, "pause_requested", {})
        if task.get("state") in ("queued", "collecting"):
            task["state"] = "pausing"
        self._save(task)
        return self._summary(task)

    def request_cancel(self, task_id: str) -> dict[str, Any]:
        with _TASK_LOCK:
            return self._request_cancel(task_id)

    def _request_cancel(self, task_id: str) -> dict[str, Any]:
        task = self._load(task_id)
        if _is_terminal(task):
            raise TaskError("task is already terminal")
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
        with _TASK_LOCK:
            return self._resume(task_id)

    def _resume(self, task_id: str) -> dict[str, Any]:
        task = self._load(task_id)
        if task.get("state") != "paused":
            raise TaskError("only a paused task can resume")
        if task.get("requestedState"):
            raise TaskError("pause/cancel request is still pending")
        task["state"] = "collecting" if task.get("phase") == "capture" else "queued"
        task["lease"] = None
        task["updatedAt"] = _now()
        self._append_event(task, "task_resumed", {"state": task["state"]})
        self._save(task)
        return self._summary(task)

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
    ) -> None:
        self.kap_path = Path(kap_path)
        self.tasks_dir = _task_dir(self.kap_path)
        self.provider = provider or FakeReaderProvider()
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
            finally:
                self._stop.wait(self.interval)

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
        while True:
            with _TASK_LOCK:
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
                    self._mark_unknown(task, started_attempt)
                    return
                if state == "pausing" or task.get("requestedState") == "pause":
                    self._ack_pause(task)
                    return
                if state == "cancelling" or task.get("requestedState") == "cancel":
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
                if len(task.get("attempts") or []) >= len(selected):
                    self._finish_success(task)
                    return
                index = len(task.get("attempts") or [])
                url = selected[index]
                attempt = {
                    "attemptId": uuid.uuid4().hex,
                    "sourceUrl": url,
                    "status": "started",
                    "reservedAt": _now(),
                    "startedAt": _now(),
                    "finishedAt": None,
                    "result": None,
                }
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
                    },
                )
                self._save(task)  # persist before dispatch
                attempt_id = attempt["attemptId"]

            try:
                result = self.provider.capture(url)
            except Exception as exc:  # provider failure is a known outcome here
                result = {
                    "status": "failed",
                    "error": f"{exc.__class__.__name__}: {exc}",
                    "title": None,
                    "text": "",
                    "truncated": False,
                    "bytes": 0,
                }

            with _TASK_LOCK:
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
                current["status"] = (
                    "captured" if result.get("status") == "ok" else "failed"
                )
                current["finishedAt"] = _now()
                current["result"] = {
                    "title": result.get("title"),
                    "text": result.get("text") or "",
                    "bytes": len(str(result.get("text") or "").encode("utf-8")),
                    "truncated": bool(result.get("truncated")),
                    "contentType": result.get("contentType"),
                    "error": result.get("error"),
                }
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
                        },
                    )
                task["lease"] = None
                self._save(task)
                if current["status"] != "captured":
                    task["state"] = "waiting_user"
                    task["phase"] = "capture"
                    task["failureReason"] = current["result"].get("error") or (
                        "reader returned a failed response"
                    )
                    task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
                    task["updatedAt"] = _now()
                    TaskService._append_event(
                        task,
                        "task_waiting_user",
                        {"reason": task["failureReason"]},
                    )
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

    def _ack_pause(self, task: dict[str, Any]) -> None:
        task["state"] = "paused"
        task["phase"] = "capture"
        task["requestedState"] = None
        task["lease"] = None
        task["updatedAt"] = _now()
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        TaskService._append_event(task, "task_paused", {"acknowledged": True})
        self._save(task)

    def _ack_cancel(self, task: dict[str, Any]) -> None:
        task["state"] = "cancelled"
        task["phase"] = "cancelled"
        task["requestedState"] = None
        task["lease"] = None
        task["finishedAt"] = _now()
        task["updatedAt"] = _now()
        task["jobRevision"] = int(task.get("jobRevision") or 0) + 1
        TaskService._append_event(task, "task_cancelled", {"acknowledged": True})
        self._save(task)

    def _mark_unknown(self, task: dict[str, Any], attempt: dict[str, Any]) -> None:
        attempt["status"] = "unknown"
        attempt["finishedAt"] = _now()
        task["state"] = "waiting_user"
        task["phase"] = "capture"
        task["requestedState"] = None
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
        self._save(task)

    def _finish_success(self, task: dict[str, Any]) -> None:
        attempts = task.get("attempts") or []
        captured = [item for item in attempts if item.get("status") == "captured"]
        task["state"] = "succeeded"
        task["phase"] = "done"
        task["requestedState"] = None
        task["lease"] = None
        task["finishedAt"] = _now()
        task["updatedAt"] = _now()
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
