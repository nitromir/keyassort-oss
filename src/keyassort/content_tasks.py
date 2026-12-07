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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .content import ContentError, ContentService
from .content_reader import JinaReaderProvider, ReaderConfigError
from .content_sources import SourceError, SourceStore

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


def _fake_enabled() -> bool:
    return os.environ.get("KEYASSORT_CONTENT_FAKE", "").strip().lower() in (
        "1",
        "true",
        "on",
        "yes",
    )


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
                "commissionDraft": bool(plan.get("commissionDraft")),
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
                "remaining": max(
                    0,
                    len(plan.get("selectedUrls") or []) - len(attempts),
                ),
            },
            "captures": captures,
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
    ) -> dict[str, Any]:
        if goal not in SUPPORTED_GOALS:
            raise TaskError(f"unsupported task goal: {goal}")
        if provider not in SUPPORTED_PROVIDERS:
            raise TaskError(f"unsupported reader provider: {provider}")
        if provider == "fake" and not _fake_enabled():
            raise TaskError(
                "fake reader is test-only; set KEYASSORT_CONTENT_FAKE=1 for tests"
            )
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
        reader_ready = provider == "fake" or JinaReaderProvider.from_env() is not None
        blocked = None
        if goal == "draft" and not commission_draft:
            blocked = "draft requires a separate commission"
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
            # No LLM is started by the application.  Files produced by an
            # external author are accepted only through validated registration.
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
    ) -> dict[str, Any]:
        with _TASK_LOCK:
            return self._start(
                page_id,
                goal=goal,
                provider=provider,
                commission_draft=commission_draft,
                idempotency_key=idempotency_key,
            )

    def _start(
        self,
        page_id: str,
        *,
        goal: str = "references",
        provider: str = "jina",
        commission_draft: bool = False,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        prepared = self.prepare(
            page_id,
            goal=goal,
            provider=provider,
            commission_draft=commission_draft,
        )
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
        with _TASK_LOCK:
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
        if task.get("state") == "waiting_agent":
            raise TaskError("task waits for authoring registration")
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
        self.sources = SourceStore(self.kap_path)
        # Fake only exists when a test process asks for it explicitly.
        self.provider = provider
        if self.provider is None and _fake_enabled():
            self.provider = FakeReaderProvider()
        self.jina_provider = None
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
                    task["state"] = "waiting_user"
                    task["phase"] = "capture"
                    task["failureReason"] = (
                        "a request was dispatched but its delivery is unknown; "
                        "retrying could charge it again"
                    )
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
                    task["state"] = "waiting_user"
                    task["phase"] = "capture"
                    task["failureReason"] = (
                        current["result"].get("error")
                        or "reader returned a non-ok result"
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
            task["state"] = "waiting_user"
            task["phase"] = "capture"
            task["failureReason"] = (
                "recovered a non-ok retained response; review before continuing"
            )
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
