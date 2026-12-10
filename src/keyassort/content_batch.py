"""Durable ordered content batch and its shared token ledger.

A batch is a small JSON record in the content sidecar.  It references child
tasks by id; it does not duplicate task attempts, sources or artifacts.  One
page and one LLM call are active at a time.  Budget reservations are durable
before dispatch and unknown deliveries keep their reservation.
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

from .content import ContentError, ContentService, replace_retrying

__all__ = [
    "BatchError",
    "BatchService",
    "BatchStore",
    "BudgetError",
    "TokenLedger",
    "BATCH_SCHEMA_VERSION",
]

BATCH_SCHEMA_VERSION = 1
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_BATCH_LOCK = threading.RLock()

# KA-AUTO-02 / D5: only a provider-wide failure pauses the whole batch.  A
# page-local failure (a checkpoint write, an unknown delivery, a missing budget
# for one page) keeps that page paused and frees the queue for the rest.
_GLOBAL_FAILURE_KINDS = frozenset({"auth", "quota", "rate_limit", "budget_exhausted"})


class BatchError(ContentError):
    """Invalid batch transition, binding or concurrent writer."""


class BudgetError(BatchError):
    """A reservation cannot fit the confirmed token budget."""


class _PlanStale(BatchError):
    """The frozen batch page binding no longer matches the live page.

    Raised before any reader/LLM dispatch so a page whose input snapshot or
    assignments changed after the batch was confirmed is parked for a new
    preview instead of being silently re-targeted to the newer snapshot.
    """


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _atomic_json(path: Path, payload: Any) -> None:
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


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Exclusive writer lock across processes (Windows-compatible)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + 10
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise BatchError("batch store is locked by another writer")
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


class BatchStore:
    """One JSON record per batch under ``<kap>.content/batches``."""

    def __init__(self, kap_path: str | Path) -> None:
        self.root = Path(str(Path(kap_path)) + ".content") / "batches"

    def _path(self, batch_id: str) -> Path:
        if not _ID_RE.fullmatch(str(batch_id or "")):
            raise BatchError("invalid batch id")
        return self.root / f"{batch_id}.json"

    def load(self, batch_id: str) -> dict[str, Any]:
        path = self._path(batch_id)
        payload = None
        for attempt in range(20):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                break
            except FileNotFoundError as exc:
                raise BatchError("batch not found") from exc
            except PermissionError:
                # Windows can deny a read for the moment an atomic replace
                # swaps the file; retry the same path, never a stale copy.
                if attempt == 19:
                    raise BatchError("cannot read batch: file is busy")
                time.sleep(0.01)
            except (OSError, json.JSONDecodeError) as exc:
                raise BatchError(f"cannot read batch: {exc}") from exc
        if payload is None:
            raise BatchError("cannot read batch")
        if not isinstance(payload, dict):
            raise BatchError("batch record must be an object")
        if payload.get("schemaVersion") != BATCH_SCHEMA_VERSION:
            raise BatchError("unsupported batch schema")
        return payload

    def save(self, batch: Mapping[str, Any]) -> None:
        _atomic_json(self._path(str(batch["batchId"])), dict(batch))

    def list(self) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        result = []
        for path in sorted(self.root.glob("*.json")):
            if not _ID_RE.fullmatch(path.stem):
                continue
            try:
                result.append(self.load(path.stem))
            except BatchError:
                continue
        return result

    def lock(self) -> Any:
        return _file_lock(self.root / ".lock")


class TokenLedger:
    """Reserve, settle and expose one shared token budget."""

    def __init__(self, max_total_tokens: int, entries: Mapping[str, Any] | None = None) -> None:
        self.max_total_tokens = int(max_total_tokens)
        if self.max_total_tokens <= 0:
            raise BatchError("maxTotalTokens must be a positive integer")
        self.entries: dict[str, dict[str, Any]] = {
            str(key): dict(value) for key, value in (entries or {}).items()
        }

    def reserve(
        self,
        *,
        page_id: str,
        stage: str,
        amount: int,
        operation_id: str = "",
    ) -> str:
        amount = int(amount)
        if amount <= 0:
            raise BudgetError("token reservation must be positive")
        used, held = self.totals()
        if used + held + amount > self.max_total_tokens:
            raise BudgetError(
                "token budget exhausted: need "
                f"{used + held + amount}, have {self.max_total_tokens}"
            )
        operation = operation_id or uuid.uuid4().hex
        if operation in self.entries:
            raise BatchError("operation already exists")
        self.entries[operation] = {
            "operationId": operation,
            "pageId": page_id,
            "stage": stage,
            "state": "reserved",
            "reserved": amount,
            "actual": None,
            "createdAt": _now(),
            "settledAt": None,
        }
        return operation

    def settle(
        self,
        operation_id: str,
        *,
        actual: int | None,
        unknown: bool = False,
    ) -> dict[str, Any]:
        entry = self.entries.get(operation_id)
        if entry is None:
            raise BatchError("unknown token operation")
        if entry["state"] == "settled" and not unknown and actual is not None:
            # A retained receipt may be applied twice after a failed write;
            # the same operation with the same spend is one charge, not two.
            if int(actual) == int(entry.get("actual") or 0):
                return entry
        if entry["state"] not in ("reserved", "unknown"):
            raise BatchError("token operation is already settled")
        if unknown or actual is None:
            entry["state"] = "unknown"
            entry["actual"] = None
            entry["settledAt"] = _now()
            return entry
        value = int(actual)
        if value < 0:
            raise BatchError("actual token usage is invalid")
        if value > int(entry["reserved"]):
            entry["state"] = "violation"
            entry["actual"] = value
            entry["settledAt"] = _now()
            raise BudgetError(
                "provider usage exceeds the confirmed upper reservation"
            )
        entry["state"] = "settled"
        entry["actual"] = value
        entry["settledAt"] = _now()
        return entry

    def totals(self) -> tuple[int, int]:
        used = 0
        held = 0
        for entry in self.entries.values():
            if entry["state"] == "settled":
                used += int(entry.get("actual") or 0)
            elif entry["state"] in ("reserved", "unknown"):
                held += int(entry.get("reserved") or 0)
            elif entry["state"] == "violation":
                used += int(entry.get("actual") or 0)
        return used, held

    def snapshot(self) -> dict[str, Any]:
        used, held = self.totals()
        return {
            "maxTotalTokens": self.max_total_tokens,
            "used": used,
            "held": held,
            "remaining": max(0, self.max_total_tokens - used - held),
            "unknown": sum(
                1 for entry in self.entries.values() if entry["state"] == "unknown"
            ),
            "violations": sum(
                1 for entry in self.entries.values() if entry["state"] == "violation"
            ),
            "entries": sorted(
                self.entries.values(), key=lambda item: item["createdAt"]
            ),
        }


class BatchService:
    """Prepare, start and control one ordered page batch."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self.content = ContentService(project)
        self.store = BatchStore(project.path)

    def _project_id(self) -> str:
        registry = self.content.read_registry()
        project_id = str(registry.get("projectId") or "")
        if not project_id:
            raise BatchError("content registry has no project binding")
        return project_id

    def prepare(
        self,
        pages: list[dict[str, Any]],
        *,
        goal: str = "draft",
        provider: str = "jina",
        profile_digest: str,
        secret_ref: str,
        max_total_tokens: int,
        commission_draft: bool = False,
        idempotency_key: str = "",
        profile: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if goal not in ("references", "brief", "draft"):
            raise BatchError("unsupported batch goal")
        if not pages:
            raise BatchError("batch needs at least one page")
        if int(max_total_tokens) <= 0:
            raise BatchError("maxTotalTokens must be positive")
        if not re.fullmatch(r"[0-9a-f]{32}", str(profile_digest or "")):
            raise BatchError("profile digest is invalid")
        if not str(secret_ref or "").strip():
            raise BatchError("secret reference is required")
        if goal == "draft" and not commission_draft:
            raise BatchError("draft batch needs an explicit commission")
        seen: set[str] = set()
        entries = []
        for index, item in enumerate(pages):
            page_id = str(item.get("pageId") or "")
            if not _ID_RE.fullmatch(page_id):
                raise BatchError("invalid page id in batch")
            if page_id in seen:
                raise BatchError("batch pages must be unique")
            seen.add(page_id)
            snapshot_id = str(item.get("inputSnapshotId") or "")
            if not _ID_RE.fullmatch(snapshot_id):
                raise BatchError("batch page needs a frozen snapshot")
            snapshot = self.content.read_snapshot(snapshot_id)
            if snapshot.get("pageId") != page_id:
                raise BatchError("snapshot belongs to another page")
            entries.append(
                {
                    "order": index,
                    "pageId": page_id,
                    "pageTitle": item.get("pageTitle"),
                    "inputSnapshotId": snapshot_id,
                    "pageRecordRevision": int(
                        item.get("pageRecordRevision")
                        or snapshot.get("pageRecordRevision")
                        or 0
                    ),
                    "goal": goal,
                    "commissionDraft": bool(commission_draft),
                    "taskId": None,
                    "state": "pending",
                    "reason": None,
                }
            )
        core = {
            "schemaVersion": BATCH_SCHEMA_VERSION,
            "projectId": self._project_id(),
            "goal": goal,
            "provider": provider,
            "profileDigest": profile_digest,
            "secretRef": secret_ref,
            "maxTotalTokens": int(max_total_tokens),
            "commissionDraft": bool(commission_draft),
            "pages": entries,
        }
        if profile is not None:
            from .content_llm import profile_digest as _digest
            from .content_llm import profile_from_mapping

            pinned = profile_from_mapping(
                {**dict(profile), "secret_ref": secret_ref}
            )
            if _digest(pinned) != str(profile_digest):
                raise BatchError("profile does not match its digest")
            core["llmProfile"] = pinned.nonsecret()
        # volatile fields stay out of digest: preview/start must match
        core["planDigest"] = hashlib.sha256(_canonical(core).encode("utf-8")).hexdigest()[:32]
        core["idempotencyKey"] = _clean(idempotency_key)
        core["preparedAt"] = _now()
        return {
            "canStart": True,
            "plan": core,
            "capabilities": {
                "pages": len(entries),
                "oneActivePage": True,
                "oneActiveCall": True,
                "maxTotalTokens": int(max_total_tokens),
                "budgetAccounting": "utf8-byte-upper-bound",
                "budgetAccountingStatus": "conservative",
            },
        }

    def start(
        self,
        plan: Mapping[str, Any],
        *,
        expected_plan_digest: str,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        digest = str(expected_plan_digest or "")
        if digest != str(plan.get("planDigest") or ""):
            raise BatchError("batch plan digest is stale")
        if str(plan.get("projectId") or "") != self._project_id():
            raise BatchError("batch plan belongs to another project")
        key = _clean(idempotency_key) or _clean(plan.get("idempotencyKey"))
        with _BATCH_LOCK, self.store.lock():
            for existing in self.store.list():
                if key and existing.get("idempotencyKey") == key:
                    if existing.get("plan", {}).get("planDigest") != digest:
                        raise BatchError("idempotency key is bound to another batch")
                    return self.summary(existing)
                if existing.get("planDigest") == digest and not _terminal(existing):
                    return self.summary(existing)
                if not _terminal(existing):
                    self._reject_shared_pages(plan, existing)
            self._validate_live_plan(plan)
            batch = {
                "schemaVersion": BATCH_SCHEMA_VERSION,
                "batchId": uuid.uuid4().hex,
                "projectId": plan["projectId"],
                "plan": dict(plan),
                "planDigest": digest,
                "idempotencyKey": key,
                "state": "queued",
                "phase": "queued",
                "requestedState": None,
                "revision": 1,
                "createdAt": _now(),
                "updatedAt": _now(),
                "events": [],
                "ledger": {
                    "maxTotalTokens": int(plan["maxTotalTokens"]),
                    "entries": {},
                },
                "currentPageId": None,
            }
            self.store.save(batch)
            return self.summary(batch)

    def _validate_live_plan(self, plan: Mapping[str, Any]) -> None:
        from .content_tasks import TaskService

        tasks = TaskService(self.project)
        for page in plan.get("pages") or []:
            page_id = str(page.get("pageId") or "")
            snapshot_id = str(page.get("inputSnapshotId") or "")
            snapshot = self.content.read_snapshot(snapshot_id)
            if snapshot.get("pageId") != page_id:
                raise BatchError("batch plan snapshot changed")
            try:
                latest = self.content.latest_snapshot(page_id)
            except ContentError:
                latest = None
            if latest and latest.get("inputSnapshotId") not in (None, snapshot_id):
                raise BatchError(f"page has a newer snapshot: {page_id}")
            for task in tasks.list_tasks(page_id).get("tasks") or []:
                if not _task_terminal(task):
                    raise BatchError(f"page is already running in another task: {page_id}")

    @staticmethod
    def _reject_shared_pages(
        plan: Mapping[str, Any], existing: Mapping[str, Any]
    ) -> None:
        planned = {
            str(page.get("pageId")) for page in plan.get("pages") or []
        }
        owned = {
            str(page.get("pageId"))
            for page in (existing.get("plan") or {}).get("pages") or []
            if str(page.get("state")) in ("pending", "running", "paused")
        }
        shared = planned & owned
        if shared:
            raise BatchError(
                "page is already owned by another active batch: "
                + ", ".join(sorted(shared))
            )

    def get(self, batch_id: str) -> dict[str, Any]:
        batch = self.store.load(batch_id)
        if str(batch.get("projectId") or "") != self._project_id():
            raise BatchError("batch belongs to another project")
        return self.summary(batch)

    def list(self) -> dict[str, Any]:
        batches = [self.summary(item) for item in self.store.list()]
        return {
            "schemaVersion": BATCH_SCHEMA_VERSION,
            "total": len(batches),
            "batches": sorted(
                batches, key=lambda item: item["createdAt"], reverse=True
            ),
        }

    def pause(self, batch_id: str, reason: str = "paused by operator") -> dict[str, Any]:
        return self._request(batch_id, "pause", reason=reason)

    def cancel(self, batch_id: str) -> dict[str, Any]:
        return self._request(batch_id, "cancel")

    def resume(self, batch_id: str) -> dict[str, Any]:
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            if batch.get("state") != "paused":
                raise BatchError("only a paused batch can resume")
            # KA-AUTO-02: return operator-paused pages to an executable state so
            # resume continues the same child task instead of skipping the page.
            resumed: str | None = None
            resumed_task: str = ""
            for page in batch["plan"]["pages"]:
                if page.get("state") == "paused" and page.get("resumable"):
                    page["state"] = "running"
                    page["reason"] = None
                    page["resumable"] = False
                    if resumed is None:
                        resumed = str(page["pageId"])
                        resumed_task = str(page.get("taskId") or "")
            batch["state"] = "queued"
            batch["phase"] = "queued"
            batch["requestedState"] = None
            batch["pauseReason"] = None
            if resumed is not None:
                batch["currentPageId"] = resumed
                # KA-AUTO-02: the durable resume intent is the only thing that
                # lets the runner continue a paused child.  A page paused
                # individually (outside a batch command) carries no such intent
                # and must not be silently resumed by a runner tick.
                batch["resumeIntent"] = {"pageId": resumed, "taskId": resumed_task}
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self._event(batch, "batch_resumed", {})
            self.store.save(batch)
            return self.summary(batch)

    def consume_resume_intent(
        self, batch_id: str, page_id: str, task_id: str
    ) -> bool:
        """Confirm and clear a durable batch-resume intent for one child.

        KA-AUTO-02: the runner may continue a paused child only when the batch
        itself was resumed for exactly that page/task.  An individual page pause
        leaves no intent, so its child stays paused.  The intent is consumed
        atomically so a later, unrelated individual pause is never resumed.
        """
        if not task_id:
            return False
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            intent = batch.get("resumeIntent") or {}
            if (
                str(intent.get("pageId") or "") != page_id
                or str(intent.get("taskId") or "") != task_id
            ):
                return False
            batch["resumeIntent"] = None
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self.store.save(batch)
            return True

    def _request(self, batch_id: str, action: str, reason: str = "") -> dict[str, Any]:
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            if _terminal(batch):
                raise BatchError("batch is already terminal")
            if batch.get("requestedState") == action:
                return self.summary(batch)
            batch["requestedState"] = action
            if action == "pause":
                batch["pauseReason"] = _clean(reason) or "paused by operator"
            batch["updatedAt"] = _now()
            self._event(batch, f"{action}_requested", {"reason": reason})
            self.store.save(batch)
            return self.summary(batch)

    def acknowledge(self, batch_id: str, action: str) -> dict[str, Any]:
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            if batch.get("requestedState") != action:
                raise BatchError("no matching pending command")
            batch["state"] = "cancelled" if action == "cancel" else "paused"
            batch["phase"] = batch["state"]
            batch["requestedState"] = None
            batch["currentPageId"] = None
            for page in batch["plan"]["pages"]:
                if action == "cancel" and page["state"] in ("pending", "running"):
                    page["state"] = "skipped"
                    page["reason"] = "batch cancelled"
                    page["resumable"] = False
                elif action == "pause" and page["state"] == "running":
                    page["state"] = "paused"
                    page["reason"] = batch.get("pauseReason") or "paused by operator"
                    # KA-AUTO-02: a resume must continue this page's child task
                    # (only then is the page resumable), not skip it.
                    page["resumable"] = bool(page.get("taskId"))
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self._event(batch, f"batch_{batch['state']}", {"acknowledged": True})
            self.store.save(batch)
            return self.summary(batch)

    def finish(self, batch_id: str) -> dict[str, Any]:
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            if _terminal(batch):
                return self.summary(batch)
            if any(
                page["state"] in ("pending", "running")
                for page in batch["plan"]["pages"]
            ):
                raise BatchError("batch still has pending pages")
            batch["state"] = "succeeded"
            batch["phase"] = "done"
            batch["currentPageId"] = None
            batch["requestedState"] = None
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self._event(batch, "batch_finished", {})
            self.store.save(batch)
            return self.summary(batch)

    def ledger(self, batch_id: str) -> TokenLedger:
        batch = self.store.load(batch_id)
        return TokenLedger(
            int((batch.get("ledger") or {}).get("maxTotalTokens") or 1),
            (batch.get("ledger") or {}).get("entries") or {},
        )

    def save_ledger(self, batch_id: str, ledger: TokenLedger) -> dict[str, Any]:
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            batch["ledger"] = {
                "maxTotalTokens": ledger.max_total_tokens,
                "entries": ledger.entries,
            }
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self.store.save(batch)
            return self.summary(batch)

    def ensure_page_batch(
        self,
        *,
        page_id: str,
        page_title: Any,
        snapshot_id: str,
        page_record_revision: int,
        goal: str,
        provider: str,
        profile: Mapping[str, Any],
        profile_digest: str,
        secret_ref: str,
        max_total_tokens: int,
        task_id: str,
    ) -> str:
        """Durable single-page ledger for a standalone auto task (KA-AUTO-11).

        A standalone autonomous run must be accounted by the same durable token
        ledger as a batch, so an external auto-start can never dispatch with an
        unbounded ``budget=None`` fallback.  Returns the batch id; the page is
        already bound to ``task_id`` so the runner waits instead of dispatching
        the same page twice.
        """
        for record in self.store.list():
            for page in (record.get("plan") or {}).get("pages") or []:
                if page.get("taskId") == task_id:
                    return str(record["batchId"])
        plan: dict[str, Any] = {
            "schemaVersion": BATCH_SCHEMA_VERSION,
            "projectId": self._project_id(),
            "goal": goal,
            "provider": provider,
            "profileDigest": str(profile_digest or ""),
            "secretRef": str(secret_ref or ""),
            "maxTotalTokens": int(max_total_tokens),
            "commissionDraft": goal == "draft",
            "pages": [
                {
                    "order": 0,
                    "pageId": page_id,
                    "pageTitle": page_title,
                    "inputSnapshotId": snapshot_id,
                    "pageRecordRevision": int(page_record_revision or 0),
                    "goal": goal,
                    "commissionDraft": goal == "draft",
                    "taskId": task_id,
                    "state": "running",
                    "reason": None,
                }
            ],
            "llmProfile": dict(profile or {}),
        }
        plan["planDigest"] = hashlib.sha256(
            _canonical(plan).encode("utf-8")
        ).hexdigest()[:32]
        plan["preparedAt"] = _now()
        batch = {
            "schemaVersion": BATCH_SCHEMA_VERSION,
            "batchId": uuid.uuid4().hex,
            "projectId": plan["projectId"],
            "plan": plan,
            "planDigest": plan["planDigest"],
            "idempotencyKey": f"single:{task_id}",
            "state": "running",
            "phase": "running",
            "requestedState": None,
            "revision": 1,
            "createdAt": _now(),
            "updatedAt": _now(),
            "events": [],
            "ledger": {
                "maxTotalTokens": int(max_total_tokens),
                "entries": {},
            },
            "currentPageId": page_id,
        }
        with _BATCH_LOCK, self.store.lock():
            self.store.save(batch)
        return str(batch["batchId"])

    def reserve(
        self,
        batch_id: str,
        *,
        page_id: str,
        stage: str,
        amount: int,
    ) -> str:
        """Durable reservation before dispatch, atomic across writers."""
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            ledger = self._ledger_from(batch)
            operation = ledger.reserve(
                page_id=page_id, stage=stage, amount=amount
            )
            batch["ledger"] = {
                "maxTotalTokens": ledger.max_total_tokens,
                "entries": ledger.entries,
            }
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self.store.save(batch)
            return operation

    def settle(
        self,
        batch_id: str,
        operation_id: str,
        *,
        actual: int | None,
        unknown: bool = False,
    ) -> dict[str, Any]:
        """Persist settlement, including a budget violation, then report it."""
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            ledger = self._ledger_from(batch)
            error: BudgetError | None = None
            try:
                ledger.settle(operation_id, actual=actual, unknown=unknown)
            except BudgetError as exc:
                error = exc
            batch["ledger"] = {
                "maxTotalTokens": ledger.max_total_tokens,
                "entries": ledger.entries,
            }
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self.store.save(batch)
            if error is not None:
                raise error
            return self.summary(batch)

    @staticmethod
    def _ledger_from(batch: Mapping[str, Any]) -> TokenLedger:
        return TokenLedger(
            int((batch.get("ledger") or {}).get("maxTotalTokens") or 1),
            (batch.get("ledger") or {}).get("entries") or {},
        )

    def next_page(self, batch_id: str) -> dict[str, Any] | None:
        batch = self.store.load(batch_id)
        if batch.get("state") not in ("queued", "running"):
            return None
        if batch.get("requestedState"):
            return None
        current = batch.get("currentPageId")
        if current:
            for page in batch["plan"]["pages"]:
                if page["pageId"] == current:
                    return page if page["state"] == "running" else None
        for page in batch["plan"]["pages"]:
            if page["state"] == "pending":
                return page
        return None

    def mark_page(
        self,
        batch_id: str,
        page_id: str,
        *,
        state: str,
        reason: str = "",
        task_id: str = "",
    ) -> dict[str, Any]:
        if state not in ("pending", "running", "paused", "succeeded", "failed", "skipped"):
            raise BatchError("unsupported page state")
        with _BATCH_LOCK, self.store.lock():
            batch = self.store.load(batch_id)
            page = next(
                (item for item in batch["plan"]["pages"] if item["pageId"] == page_id),
                None,
            )
            if page is None:
                raise BatchError("page is not in this batch")
            if page["state"] in ("succeeded", "failed", "skipped") and state != page["state"]:
                raise BatchError("completed page cannot change state")
            if state == "running":
                owner = batch.get("currentPageId")
                if owner and owner != page_id:
                    raise BatchError("another page is already running")
            page["state"] = state
            page["reason"] = _clean(reason) or None
            if task_id:
                page["taskId"] = task_id
            if state == "running":
                batch["state"] = "running"
                batch["phase"] = "running"
                batch["currentPageId"] = page_id
            elif state != "pending":
                if batch.get("currentPageId") == page_id:
                    batch["currentPageId"] = None
            batch["revision"] = int(batch.get("revision") or 0) + 1
            batch["updatedAt"] = _now()
            self._event(
                batch,
                f"page_{state}",
                {"pageId": page_id, "reason": page.get("reason"), "taskId": page["taskId"]},
            )
            self.store.save(batch)
            return self.summary(batch)

    @staticmethod
    def _event(batch: dict[str, Any], event_type: str, data: dict[str, Any]) -> None:
        batch.setdefault("events", []).append(
            {
                "sequence": len(batch.get("events") or []) + 1,
                "type": event_type,
                "at": _now(),
                **data,
            }
        )

    def summary(self, batch: Mapping[str, Any]) -> dict[str, Any]:
        batch = dict(batch)
        pages = (batch.get("plan") or {}).get("pages") or []
        counts: dict[str, int] = {}
        for page in pages:
            counts[str(page.get("state"))] = counts.get(str(page.get("state")), 0) + 1
        ledger = TokenLedger(
            int((batch.get("ledger") or {}).get("maxTotalTokens") or 1),
            (batch.get("ledger") or {}).get("entries") or {},
        ).snapshot()
        state = str(batch.get("state") or "")
        if state == "cancelled":
            outcome = "cancelled"
        elif counts.get("pending") or counts.get("running"):
            outcome = "in_progress"
        elif state == "paused":
            outcome = "completed_with_limits"
        elif counts.get("failed") or counts.get("paused"):
            outcome = "completed_with_limits"
        else:
            outcome = "all_ready"
        return {
            "batchId": batch.get("batchId"),
            "schemaVersion": batch.get("schemaVersion"),
            "state": state,
            "phase": batch.get("phase"),
            "outcome": outcome,
            "pauseReason": batch.get("pauseReason"),
            "requestedState": batch.get("requestedState"),
            "revision": int(batch.get("revision") or 0),
            "planDigest": batch.get("planDigest"),
            "idempotencyKey": batch.get("idempotencyKey"),
            "createdAt": batch.get("createdAt"),
            "updatedAt": batch.get("updatedAt"),
            "currentPageId": batch.get("currentPageId"),
            "plan": batch.get("plan"),
            "progress": {
                "total": len(pages),
                "pending": counts.get("pending", 0),
                "running": counts.get("running", 0),
                "paused": counts.get("paused", 0),
                "succeeded": counts.get("succeeded", 0),
                "failed": counts.get("failed", 0),
                "skipped": counts.get("skipped", 0),
            },
            "ledger": ledger,
            "events": batch.get("events") or [],
        }


def _clean(value: Any) -> str:
    return str(value or "").strip()


class BatchBudget:
    """Durable per-operation reservations for one batch page."""

    def __init__(self, service: BatchService, batch_id: str, page_id: str) -> None:
        self.service = service
        self.batch_id = batch_id
        self.page_id = page_id

    def reserve(self, stage: str, amount: int) -> str:
        return self.service.reserve(
            self.batch_id, page_id=self.page_id, stage=stage, amount=int(amount)
        )

    def settle(self, operation_id: str, actual: int | None) -> None:
        self.service.settle(
            self.batch_id,
            operation_id,
            actual=actual,
            unknown=actual is None,
        )


class BatchRunner:
    """Advance batches: one page, one child task, one LLM call at a time."""

    def __init__(self, kap_path: str | Path) -> None:
        self.kap_path = Path(kap_path)

    def tick(self) -> None:
        store = BatchStore(self.kap_path)
        for batch in store.list():
            if _terminal(batch):
                continue
            try:
                self.advance(batch["batchId"])
            except (BatchError, ContentError, OSError):
                # One broken batch must not stop the rest.  Its last durable
                # state still shows the failure on the next read.
                continue

    def advance(self, batch_id: str) -> None:
        from .content_tasks import TaskService, TaskError
        from .kap import KapProject

        with KapProject(self.kap_path) as project:
            service = BatchService(project)
            batch = service.store.load(batch_id)
            if _terminal(batch) or (
                batch.get("state") == "paused" and not batch.get("requestedState")
            ):
                return
            tasks = TaskService(project)
            request = batch.get("requestedState")
            current_page = self._current(batch)
            current_task = None
            if current_page and current_page.get("taskId"):
                try:
                    current_task = tasks.get_task(current_page["taskId"])
                except TaskError:
                    current_task = None
            if request:
                if current_page and current_task and not _task_terminal(current_task):
                    state = str(current_task.get("state") or "")
                    if request == "pause":
                        # A child that has already come to rest (paused, or
                        # waiting on a decision) has stopped dispatching work,
                        # so the batch pause is confirmed and can be
                        # acknowledged.  Only an in-flight or still-pausing
                        # child keeps the request open.
                        if state in ("paused", "waiting_user"):
                            service.acknowledge(batch_id, request)
                            return
                        if state != "pausing":
                            tasks.request_pause(current_task["taskId"])
                        return
                    if state != "cancelling":
                        tasks.request_cancel(current_task["taskId"])
                    return
                service.acknowledge(batch_id, request)
                return
            if current_page and current_task is not None:
                child_state = str(current_task.get("state") or "")
                if child_state == "paused":
                    # KA-AUTO-02: continue the same child only for a durable
                    # batch-resume intent.  An individual page pause carries no
                    # intent: keep it and free the queue for the other pages
                    # (D5) instead of silently resuming it here.
                    if service.consume_resume_intent(
                        batch_id,
                        str(current_page["pageId"]),
                        str(current_task.get("taskId") or ""),
                    ):
                        try:
                            tasks.resume(current_task["taskId"])
                        except TaskError:
                            pass
                        return
                    self._settle_page(service, batch_id, current_page, current_task)
                    return
                if not _task_terminal(current_task) and child_state not in (
                    "paused",
                    "waiting_user",
                ):
                    return
                self._settle_page(service, batch_id, current_page, current_task)
                return
            if current_page and current_task is None:
                service.mark_page(
                    batch_id,
                    current_page["pageId"],
                    state="paused",
                    reason="child task is missing",
                )
                return
            if not any(
                page["state"] == "pending" for page in batch["plan"]["pages"]
            ):
                self._finish(service, batch)
                return
            ledger = service.ledger(batch_id).snapshot()
            if ledger["remaining"] <= 0:
                if batch.get("state") != "paused":
                    service.pause(batch_id, reason="budget_exhausted")
                return
            page = service.next_page(batch_id)
            if page is None:
                return
            adopted = self._owned_task(
                tasks, batch_id, page["pageId"], page["inputSnapshotId"]
            )
            if adopted is not None:
                service.mark_page(
                    batch_id,
                    page["pageId"],
                    state="running",
                    task_id=adopted["taskId"],
                )
                return
            if self._page_busy(tasks, page["pageId"]):
                service.mark_page(
                    batch_id,
                    page["pageId"],
                    state="paused",
                    reason="page is owned by another active task",
                )
                return
            try:
                task = self._start_task(service, tasks, batch, page, ledger["remaining"])
            except _PlanStale as exc:
                # The frozen page binding changed after the batch was confirmed:
                # park the page for a new preview without any reader/LLM call.
                service.mark_page(
                    batch_id,
                    page["pageId"],
                    state="paused",
                    reason=str(exc),
                )
                return
            except BatchError:
                raise
            except (TaskError, ValueError) as exc:
                service.mark_page(
                    batch_id,
                    page["pageId"],
                    state="paused" if getattr(exc, "stale", False) else "failed",
                    reason=str(exc),
                )
                return
            service.mark_page(
                batch_id,
                page["pageId"],
                state="running",
                task_id=task["taskId"],
            )

    @staticmethod
    def _current(batch: Mapping[str, Any]) -> dict[str, Any] | None:
        page_id = batch.get("currentPageId")
        if not page_id:
            return None
        return next(
            (
                page
                for page in batch["plan"]["pages"]
                if page["pageId"] == page_id
            ),
            None,
        )

    def _settle_page(
        self,
        service: BatchService,
        batch_id: str,
        page: Mapping[str, Any],
        task: Mapping[str, Any],
    ) -> None:
        state = str(task.get("state") or "")
        if state == "succeeded":
            service.mark_page(batch_id, page["pageId"], state="succeeded")
        elif state == "failed":
            service.mark_page(
                batch_id,
                page["pageId"],
                state="failed",
                reason=str(task.get("failureReason") or "task failed"),
            )
        else:
            service.mark_page(
                batch_id,
                page["pageId"],
                state="paused",
                reason=str(task.get("failureReason") or state or "needs a decision"),
            )
        if str(task.get("failureKind") or "") in _GLOBAL_FAILURE_KINDS and (
            state != "succeeded"
        ):
            # KA-AUTO-02/D5: a provider-wide failure (auth/quota/rate-limit or
            # a shared token exhaustion) stops the whole batch.  A page-local
            # failure keeps this page paused and lets the queue continue.
            service.pause(
                batch_id,
                reason=f"provider_stop:{task['failureKind']}",
            )

    def _finish(self, service: BatchService, batch: Mapping[str, Any]) -> None:
        pending = [
            page
            for page in batch["plan"]["pages"]
            if page["state"] in ("pending", "running")
        ]
        if pending or _terminal(batch):
            return
        service.finish(batch["batchId"])

    @staticmethod
    def _owned_task(
        tasks: Any, batch_id: str, page_id: str, snapshot_id: str
    ) -> dict[str, Any] | None:
        for item in tasks.list_tasks(page_id).get("tasks") or []:
            if _task_terminal(item):
                continue
            task = tasks.get_task(item["taskId"])
            plan = task.get("plan") or {}
            if (
                str(plan.get("batchId") or "") == batch_id
                and str(plan.get("inputSnapshotId") or "") == snapshot_id
            ):
                return task
        return None

    @staticmethod
    def _page_busy(tasks: Any, page_id: str) -> bool:
        return any(
            not _task_terminal(item)
            for item in tasks.list_tasks(page_id).get("tasks") or []
        )

    @staticmethod
    def _start_task(
        service: BatchService,
        tasks: Any,
        batch: Mapping[str, Any],
        page: Mapping[str, Any],
        remaining: int,
    ) -> dict[str, Any]:
        plan = batch["plan"]
        profile = dict(plan.get("llmProfile") or {})
        if not profile:
            raise BatchError("batch has no pinned LLM profile")
        profile["secret_ref"] = plan["secretRef"]
        goal = str(plan.get("goal") or "brief")
        frozen_snapshot = str(page.get("inputSnapshotId") or "")
        frozen_revision = int(page.get("pageRecordRevision") or 0)
        prepared = tasks.prepare(
            page["pageId"],
            provider=plan.get("provider") or "jina",
            goal=goal,
            commission_draft=bool(plan.get("commissionDraft")),
            execution_mode="auto",
            llm_profile=profile,
            max_total_tokens=max(1, int(remaining)),
            commission_reason="batch-commissioned article",
            batch_id=str(batch["batchId"]),
        )
        if not prepared.get("canStart"):
            raise BatchError(str(prepared.get("blockedReason") or "task cannot start"))
        confirmed = prepared["plan"]
        # The live page binding must still match what the batch was frozen with.
        # If it drifted (a newer snapshot or page revision appeared after Start)
        # the child task would adopt input the operator never confirmed, so park
        # the page for a fresh preview instead of silently re-targeting it.
        if (
            str(confirmed.get("inputSnapshotId") or "") != frozen_snapshot
            or int(confirmed.get("pageRecordRevision") or 0) != frozen_revision
        ):
            raise _PlanStale(
                "input snapshot changed after the batch was confirmed; "
                "prepare a new batch preview"
            )
        return tasks.start(
            page["pageId"],
            provider=plan.get("provider") or "jina",
            goal=goal,
            commission_draft=bool(plan.get("commissionDraft")),
            execution_mode="auto",
            llm_profile=profile,
            max_total_tokens=max(1, int(remaining)),
            commission_reason="batch-commissioned article",
            batch_id=str(batch["batchId"]),
            expected_plan_digest=confirmed["planDigest"],
            expected_input_snapshot_id=frozen_snapshot,
            expected_page_record_revision=frozen_revision,
        )


def _task_terminal(task: Mapping[str, Any]) -> bool:
    return str(task.get("state")) in ("succeeded", "failed", "cancelled", "stale")


def _terminal(batch: Mapping[str, Any]) -> bool:
    return batch.get("state") in ("succeeded", "failed", "cancelled")
