"""Validated brief, map, draft and self-check artifacts.

Artifacts are stored beside the project in ``<project.kap>.content/artifacts``.
Registration is the only write path: the server checks the file bytes, the
artifact schema, the page/snapshot/pack binding and the referenced immutable
source versions before it records a receipt.  Old versions are never replaced;
a correction creates a new version and makes an older self-check stale.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .content import ContentError, ContentService, replace_retrying
from .content_sources import SourceError, SourceStore
from .content_tasks import TaskService

__all__ = ["ArtifactError", "ArtifactService", "ARTIFACT_SCHEMA_VERSION"]

ARTIFACT_SCHEMA_VERSION = 1
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
KINDS = {
    "brief": "brief.md",
    "map": "map.json",
    "draft": "draft.md",
    "self_check": "self-check.json",
}
AUTHORING_GOALS = ("brief", "draft")
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_HEADING_RE = re.compile(r"^#{1,3} \S", re.MULTILINE)


def _row_identity(row: Any) -> tuple[int, int, int]:
    return (
        int(row.get("rowId") or 0),
        int(row.get("phraseId") or 0),
        int(row.get("tabId") or 0),
    )


def _row_namespace(row: Any) -> str:
    """The namespace a snapshot result row actually lives in (its tab)."""
    return str(row.get("tab") or "").strip()


_NAMESPACE_KEYS = ("namespace", "tab", "pane")


def _declared_namespaces(item: Any) -> list[str]:
    """Every namespace a query explicitly states (namespace/tab/pane)."""
    return [
        str(item.get(key)).strip()
        for key in _NAMESPACE_KEYS
        if item.get(key) not in (None, "")
    ]


def validate_row_dispositions(
    snapshot: dict[str, Any],
    queries: Any,
    sections: Any,
) -> list[dict[str, Any]]:
    """KA-AUTO-05: nothing but the qualified row identity disposes a result row.

    A snapshot can hold several result rows that share one master ``phraseId``
    with different display text, so coverage by ``masterPhraseIds`` alone is not
    proof that every row was considered.  Each row must be disposed exactly once
    by its qualified identity (``rowId`` alongside its own ``phraseId`` and, when
    supplied, ``tabId``), with a strict disposition: ``excluded`` plus a reason
    or ``section:<known id>``.  A missing, duplicated, foreign or tab-mismatched
    row, a missing section or an unknown disposition raises ``ValueError``.

    A snapshot without resolved leaf rows (cluster-only scope) disposes nothing
    and never invents a row id for the cluster namespace.  Returns the
    normalised query list; the input is not mutated.
    """
    rows = snapshot.get("rows") or []
    if not rows:
        return [dict(item) for item in queries or [] if isinstance(item, dict)]
    by_row = {
        _row_identity(row)[0]: row
        for row in rows
        if isinstance(row, dict)
    }
    section_choices = {
        f"section:{item.get('sectionId')}"
        for item in sections or []
        if isinstance(item, dict) and item.get("sectionId")
    }
    seen: set[int] = set()
    normalised: list[dict[str, Any]] = []
    for item in queries or []:
        if not isinstance(item, dict):
            raise ValueError("outline query must be an object")
        try:
            row_id = int(item.get("rowId"))
        except (TypeError, ValueError) as exc:
            raise ValueError("outline query has no result rowId") from exc
        row = by_row.get(row_id)
        if row is None:
            raise ValueError("outline query is not a snapshot result row")
        identity = _row_identity(row)
        # A stated identity must agree with the snapshot; an absent one is read
        # from the row itself, so an answer that only decides never fails here.
        if item.get("phraseId") not in (None, ""):
            if int(item.get("phraseId") or 0) != identity[1]:
                raise ValueError("outline query phraseId does not match its row")
        if item.get("tabId") not in (None, ""):
            if int(item.get("tabId") or 0) != identity[2]:
                raise ValueError("outline query tabId does not match its row")
        # KA-AUTO-05: a qualified identity is not enough; a query may not claim a
        # foreign namespace (tab/pane) that the snapshot row does not live in.
        # Every explicitly stated namespace field is checked, so a query cannot
        # pass by naming the matching namespace while contradicting it elsewhere.
        row_namespace = _row_namespace(row)
        if row_namespace and any(
            value != row_namespace for value in _declared_namespaces(item)
        ):
            raise ValueError("outline query namespace does not match its row")
        if row_id in seen:
            raise ValueError("outline disposes the same result row twice")
        disposition = str(item.get("disposition") or "").strip()
        if disposition == "excluded":
            if not str(item.get("reason") or "").strip():
                raise ValueError("excluded query needs a reason")
        elif disposition.startswith("section:"):
            if disposition not in section_choices:
                raise ValueError("outline query points at a missing section")
        else:
            raise ValueError("outline query has an unknown disposition")
        seen.add(row_id)
        normalised.append(
            {**item, "rowId": row_id, "phraseId": identity[1], "disposition": disposition}
        )
    if set(by_row) - seen:
        raise ValueError("outline does not dispose every result row")
    return normalised


class ArtifactError(ContentError):
    """Artifact bytes, schema or binding are not acceptable."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".tmp-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        replace_retrying(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _atomic_json(path: Path, payload: Any) -> None:
    _atomic_write(
        path,
        (
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8"),
    )


def _read_json(path: Path) -> Any:
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"cannot read artifact {path.name}: {exc}") from exc


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _version_summary(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        key: meta.get(key)
        for key in (
            "artifactVersionId",
            "kind",
            "file",
            "originalName",
            "pageId",
            "inputSnapshotId",
            "taskId",
            "packId",
            "packVersion",
            "contentDigest",
            "bytes",
            "registeredAt",
            "sourceVersionIds",
            "commission",
            "result",
            "artifactVersionIds",
            # Без этих ключей манифест экспорта всегда отдаёт пустые defects и
            # молчит о причине блокировки.
            "defects",
            "issues",
        )
    }


class ArtifactService:
    """Immutable, version-bound registration of authoring results."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self.content = ContentService(project)
        self.sources = SourceStore(project.path)
        self.tasks = TaskService(project)
        self.root = Path(str(project.path) + ".content") / "artifacts"

    # ------------------------------------------------------------------
    # read
    # ------------------------------------------------------------------
    def read_page(
        self,
        page_id: str,
        *,
        input_snapshot_id: str = "",
        task_id: str = "",
    ) -> dict[str, Any]:
        page = self.content.get_page(page_id)
        snapshot = self._snapshot(page_id, input_snapshot_id)
        task = self.tasks.get_task(task_id) if task_id else None
        if task is not None:
            if task.get("pageId") != page_id:
                raise ArtifactError("task belongs to another page")
            if task.get("plan", {}).get("inputSnapshotId") != snapshot.get(
                "inputSnapshotId"
            ):
                raise ArtifactError("task belongs to another input snapshot")
        source_ids = self._source_ids(page_id, snapshot, task)
        versions = self._versions(
            page_id, str(snapshot.get("inputSnapshotId")), task_id
        )
        latest = {
            kind: (items[0] if items else None) for kind, items in versions.items()
        }
        expected = (
            ["brief", "map", "draft"]
            if task is not None and task.get("goal") == "draft"
            else ["brief", "map"]
        )
        check = self._current_check(latest, expected)
        stale = int(page.get("recordRevision") or 0) != int(
            snapshot.get("pageRecordRevision") or 0
        )
        return {
            "schemaVersion": ARTIFACT_SCHEMA_VERSION,
            "pageId": page_id,
            "pageTitle": page.get("workingTitle"),
            "language": page.get("language"),
            "inputSnapshotId": snapshot.get("inputSnapshotId"),
            "pageRecordRevision": snapshot.get("pageRecordRevision"),
            "stale": stale,
            "taskId": task_id or None,
            "goal": task.get("goal") if task else None,
            "pack": {
                "packId": self._pack_id(task, str(snapshot.get("inputSnapshotId"))),
                "packVersion": 1,
                "sourceVersionIds": source_ids,
            },
            "versions": versions,
            "latest": latest,
            "selfCheck": check,
            "readiness": {
                "brief": bool(latest["brief"] and latest["map"]),
                "draft": bool(latest["draft"]),
                # A refusal still ships its text, but it is not a completed
                # goal: only a passing or defect-bearing check is.
                "selfCheckPassed": check["state"] in ("passed", "defects"),
                "goalCompleted": bool(
                    check["state"] in ("passed", "defects")
                    and latest["brief"]
                    and latest["map"]
                    and (
                        (task is None or task.get("goal") != "draft") or latest["draft"]
                    )
                ),
            },
        }

    def read_content(
        self, version_id: str, *, offset: int = 0, limit: int = 4000
    ) -> dict[str, Any]:
        meta = self._meta(version_id)
        path = self._version_dir(meta) / str(meta["file"])
        if not path.exists():
            raise ArtifactError("artifact body is missing")
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ArtifactError(f"cannot read artifact body: {exc}") from exc
        offset_value = max(0, int(offset))
        limit_value = max(500, min(int(limit), 10000))
        chunk = text[offset_value : offset_value + limit_value]
        next_offset = offset_value + len(chunk)
        return {
            "artifactVersionId": version_id,
            "meta": meta,
            "offset": offset_value,
            "limit": limit_value,
            "totalChars": len(text),
            "content": chunk,
            "nextOffset": next_offset if next_offset < len(text) else None,
            "done": next_offset >= len(text),
        }

    # ------------------------------------------------------------------
    # register
    # ------------------------------------------------------------------
    def register(
        self,
        page_id: str,
        kind: str,
        filename: str,
        content: bytes | str,
        *,
        input_snapshot_id: str = "",
        task_id: str = "",
        commission: str = "",
    ) -> dict[str, Any]:
        if kind not in KINDS:
            raise ArtifactError(f"unsupported artifact kind: {kind}")
        page = self.content.get_page(page_id)
        snapshot = self._snapshot(page_id, input_snapshot_id)
        if snapshot.get("status") != "ready":
            raise ArtifactError("input snapshot is not ready")
        try:
            snapshot_id = str(snapshot["inputSnapshotId"])
        except KeyError as exc:
            raise ArtifactError("input snapshot has no identity") from exc
        task = self.tasks.get_task(task_id) if task_id else None
        if task is not None and task.get("pageId") != page_id:
            raise ArtifactError("task belongs to another page")
        if (
            task is not None
            and task.get("plan", {}).get("inputSnapshotId") != snapshot_id
        ):
            raise ArtifactError("task belongs to another input snapshot")
        source_ids = self._source_ids(page_id, snapshot, task)
        if kind == "draft":
            self._require_draft_commission(task, commission)
        elif task is not None and kind in ("brief", "map", "self_check"):
            if task.get("goal") not in AUTHORING_GOALS:
                raise ArtifactError("task goal does not include authoring")
        raw, text = self._decode(content)
        parsed: Any = None
        if kind == "brief":
            self._require_heading(text, "brief.md")
            self._validate_brief_dependencies(
                page, snapshot, task, source_ids, snapshot_id
            )
        elif kind == "map":
            parsed = self._validate_map(
                text, page_id, snapshot_id, snapshot, task, source_ids
            )
        elif kind == "draft":
            if not text.strip():
                raise ArtifactError("draft.md is empty")
        else:
            parsed = self._validate_self_check(
                text, page, snapshot_id, task, source_ids
            )
        digest = hashlib.sha256(raw).hexdigest()
        version_id = hashlib.sha256(
            (f"{kind}\0{page_id}\0{snapshot_id}\0{digest}\0{task_id}").encode("utf-8")
        ).hexdigest()[:32]
        directory = self.root / page_id / snapshot_id / kind / version_id
        meta_path = directory / "meta.json"
        if meta_path.exists():
            existing = _read_json(meta_path)
            completed_task = None
            if (
                kind == "self_check"
                and existing.get("result") == "passed"
                and task_id
                and self.tasks.get_task(task_id).get("state") == "waiting_agent"
            ):
                completed_task = self.tasks.complete_authoring(
                    task_id,
                    existing.get("artifactVersionIds") or [],
                    version_id,
                )
            return {
                "artifact": existing,
                "page": self.read_page(
                    page_id,
                    input_snapshot_id=snapshot_id,
                    task_id=task_id,
                ),
                "task": completed_task
                or (self.tasks.get_task(task_id) if task_id else None),
            }
        file_name = KINDS[kind]
        _atomic_write(directory / file_name, raw)
        safe_name = Path(str(filename or file_name)).name[:128] or file_name
        meta = {
            "schemaVersion": ARTIFACT_SCHEMA_VERSION,
            "artifactVersionId": version_id,
            "kind": kind,
            "file": file_name,
            "originalName": safe_name,
            "pageId": page_id,
            "inputSnapshotId": snapshot_id,
            "taskId": task_id,
            "packId": self._pack_id(task, snapshot_id),
            "packVersion": 1,
            "sourceVersionIds": source_ids,
            "contentDigest": digest,
            "bytes": len(raw),
            "registeredAt": _now(),
            "commission": _clean_text(commission) or None,
            "result": parsed.get("result") if isinstance(parsed, dict) else None,
            "artifactVersionIds": (
                parsed.get("artifactVersionIds") if isinstance(parsed, dict) else None
            ),
            # The defect manifest travels with the receipt so an export can
            # ship it beside the text instead of inventing it later.
            "defects": (
                parsed.get("defects") if isinstance(parsed, dict) else None
            ),
            # A refusal names its reasons the same way.
            "issues": parsed.get("issues") if isinstance(parsed, dict) else None,
        }
        # meta.json is the commit marker: content is durable before the receipt.
        _atomic_json(meta_path, meta)
        completed_task = None
        if (
            kind == "self_check"
            and meta.get("result") == "passed"
            and task_id
            and self.tasks.get_task(task_id).get("state") == "waiting_agent"
        ):
            completed_task = self.tasks.complete_authoring(
                task_id,
                parsed.get("artifactVersionIds") or [],
                version_id,
            )
        return {
            "artifact": meta,
            "page": self.read_page(
                page_id,
                input_snapshot_id=snapshot_id,
                task_id=task_id,
            ),
            "task": completed_task
            or (self.tasks.get_task(task_id) if task_id else None),
        }

    # ------------------------------------------------------------------
    # binding helpers
    # ------------------------------------------------------------------
    def _snapshot(self, page_id: str, snapshot_id: str) -> dict[str, Any]:
        if snapshot_id:
            snapshot = self.content.read_snapshot(snapshot_id)
        else:
            snapshot = self.content.latest_snapshot(page_id)
        if snapshot is None:
            raise ArtifactError("input snapshot is missing")
        if snapshot.get("pageId") != page_id:
            raise ArtifactError("input snapshot belongs to another page")
        return snapshot

    @staticmethod
    def _pack_id(task: dict[str, Any] | None, snapshot_id: str) -> str:
        if task is not None:
            return str(task.get("planDigest") or task.get("taskId") or snapshot_id)
        return f"snapshot:{snapshot_id}"

    @staticmethod
    def _task_sources(task: dict[str, Any] | None) -> list[str]:
        if task is None:
            return []
        return sorted(
            {
                str(item.get("sourceVersionId"))
                for item in task.get("captures") or []
                if item.get("sourceVersionId")
            }
        )

    def _source_ids(
        self,
        page_id: str,
        snapshot: dict[str, Any],
        task: dict[str, Any] | None,
    ) -> list[str]:
        if task is not None:
            return self._task_sources(task)
        listed = self.sources.list_sources(page_id=page_id, limit=200)
        snapshot_id = str(snapshot.get("inputSnapshotId") or "")
        found = []
        for item in listed["sources"]:
            if item.get("inputSnapshotId") != snapshot_id:
                continue
            found.append(str(item["sourceVersionId"]))
        return sorted(set(found))

    def _versions(
        self, page_id: str, snapshot_id: str, task_id: str
    ) -> dict[str, list[dict[str, Any]]]:
        versions: dict[str, list[dict[str, Any]]] = {kind: [] for kind in KINDS}
        base = self.root / page_id / snapshot_id
        if not base.is_dir():
            return versions
        for kind in KINDS:
            directory = base / kind
            if not directory.is_dir():
                continue
            for path in directory.glob("*/meta.json"):
                if not _ID_RE.fullmatch(path.parent.name):
                    continue
                try:
                    meta = _read_json(path)
                except ArtifactError:
                    continue
                if task_id and meta.get("taskId") != task_id:
                    continue
                versions[kind].append(_version_summary(meta))
        for items in versions.values():
            items.sort(
                key=lambda item: (
                    str(item.get("registeredAt") or ""),
                    str(item.get("artifactVersionId") or ""),
                ),
                reverse=True,
            )
        return versions

    def _current_check(
        self, latest: dict[str, Any], expected: list[str]
    ) -> dict[str, Any]:
        check = latest.get("self_check")
        if check is None:
            return {"current": None, "state": "missing"}
        ids = {str(value) for value in check.get("artifactVersionIds") or []}
        wanted = {
            str(latest[kind]["artifactVersionId"])
            for kind in expected
            if latest.get(kind)
        }
        verdict = str(check.get("result") or "")
        if verdict not in ("passed", "passed_with_defects", "blocked"):
            return {"current": None, "state": "blocked", "version": check}
        if len(wanted) != len(expected) or ids != wanted:
            # A check of other versions is stale: it never describes this text.
            return {"current": None, "state": "stale", "version": check}
        if verdict == "passed_with_defects":
            return {"current": check, "state": "defects", "version": check}
        if verdict == "blocked":
            # The text still ships; the refusal ships with it.
            return {"current": check, "state": "blocked", "version": check}
        return {"current": check, "state": "passed", "version": check}

    def _meta(self, version_id: str) -> dict[str, Any]:
        if not _ID_RE.fullmatch(str(version_id or "")):
            raise ArtifactError("invalid artifact version id")
        if not self.root.exists():
            raise ArtifactError("artifact version not found")
        for path in self.root.glob(f"*/*/*/{version_id}/meta.json"):
            version = path.parent
            kind = version.parent
            snapshot = kind.parent
            page = snapshot.parent
            if version.name != version_id or kind.name not in KINDS:
                continue
            if not _ID_RE.fullmatch(page.name) or not _ID_RE.fullmatch(snapshot.name):
                continue
            return _read_json(path)
        raise ArtifactError("artifact version not found")

    def _version_dir(self, meta: dict[str, Any]) -> Path:
        return (
            self.root
            / str(meta["pageId"])
            / str(meta["inputSnapshotId"])
            / str(meta["kind"])
            / str(meta["artifactVersionId"])
        )

    # ------------------------------------------------------------------
    # validation
    # ------------------------------------------------------------------
    @staticmethod
    def _decode(content: bytes | str) -> tuple[bytes, str]:
        if isinstance(content, str):
            raw = content.encode("utf-8")
        elif isinstance(content, (bytes, bytearray)):
            raw = bytes(content)
        else:
            raise ArtifactError("artifact content must be text")
        if not raw:
            raise ArtifactError("artifact file is empty")
        if len(raw) > MAX_ARTIFACT_BYTES:
            raise ArtifactError("artifact file is too large")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ArtifactError("artifact file is not valid UTF-8") from exc
        if "\x00" in text:
            raise ArtifactError("artifact file contains NUL bytes")
        return raw, text

    @staticmethod
    def _require_heading(text: str, name: str) -> None:
        if not text.strip():
            raise ArtifactError(f"{name} is empty")
        if _HEADING_RE.search(text) is None:
            raise ArtifactError(f"{name} has no H1/H2/H3 heading")

    def _require_draft_commission(
        self, task: dict[str, Any] | None, commission: str
    ) -> None:
        if task is None:
            raise ArtifactError("draft.md requires a commissioned draft task")
        if task.get("goal") != "draft":
            raise ArtifactError("draft.md requires a separately commissioned draft")
        if not (task.get("plan") or {}).get("commissionDraft"):
            raise ArtifactError("draft.md was not commissioned by this task")
        if not _clean_text(commission):
            raise ArtifactError("draft commission reason is required")

    def _require_source(
        self, source_id: str, page_id: str, snapshot_id: str
    ) -> dict[str, Any]:
        try:
            capture = self.sources.membership(
                source_id, page_id=page_id, input_snapshot_id=snapshot_id
            )
        except SourceError as exc:
            raise ArtifactError(f"unknown source version: {source_id}") from exc
        if capture is None:
            if self.sources.membership(source_id) is None:
                raise ArtifactError(f"unknown source version: {source_id}")
            raise ArtifactError(
                "source version belongs to another page or input snapshot"
            )
        return capture

    def _validate_map(
        self,
        text: str,
        page_id: str,
        snapshot_id: str,
        snapshot: dict[str, Any],
        task: dict[str, Any] | None,
        source_ids: list[str],
    ) -> dict[str, Any]:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArtifactError(f"map.json is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ArtifactError("map.json must be an object")
        if payload.get("schemaVersion") != ARTIFACT_SCHEMA_VERSION:
            raise ArtifactError("map.json schemaVersion is unsupported")
        if payload.get("pageId") != page_id:
            raise ArtifactError("map.json belongs to another page")
        if payload.get("inputSnapshotId") != snapshot_id:
            raise ArtifactError("map.json belongs to another input snapshot")
        reads = payload.get("reads")
        if not isinstance(reads, list):
            raise ArtifactError("map.json reads must be a list")
        for item in reads:
            if not isinstance(item, dict):
                raise ArtifactError("map.json read entry must be an object")
            source_id = str(item.get("sourceVersionId") or "")
            if not source_id:
                raise ArtifactError("map.json read has no sourceVersionId")
            self._require_source(source_id, page_id, snapshot_id)
        assessments = payload.get("assessments") or []
        if not isinstance(assessments, list):
            raise ArtifactError("map.json assessments must be a list")
        for item in assessments:
            if not isinstance(item, dict):
                raise ArtifactError("map.json assessment must be an object")
            self._require_source(
                str(item.get("sourceVersionId") or ""), page_id, snapshot_id
            )
        queries = payload.get("queries") or []
        if not isinstance(queries, list):
            raise ArtifactError("map.json queries must be a list")
        # KA-AUTO-05: an autonomous map must dispose every snapshot row by its
        # qualified identity before it is written.  The mode comes from the task
        # (schema), never from the submitted fields, so a map that simply omits
        # every rowId cannot downgrade to the lenient master-phrase check.
        is_auto = bool(task) and str(
            (task.get("plan") or {}).get("executionMode") or ""
        ) == "auto"
        if is_auto:
            try:
                payload["queries"] = validate_row_dispositions(
                    snapshot, queries, payload.get("sections")
                )
            except ValueError as exc:
                raise ArtifactError(
                    f"map.json query disposition is invalid: {exc}"
                ) from exc
        else:
            # Legacy manual map without qualified identities keeps the lenient
            # per-query shape check for backward compatibility.
            for item in queries:
                if not isinstance(item, dict) or not item.get("disposition"):
                    raise ArtifactError("map.json query needs a disposition")
                try:
                    int(item.get("phraseId"))
                except (TypeError, ValueError) as exc:
                    raise ArtifactError("map.json query has no phraseId") from exc
        limitations = payload.get("limitations") or []
        if not isinstance(limitations, list):
            raise ArtifactError("map.json limitations must be a list")
        for item in limitations:
            if not isinstance(item, dict) or not _clean_text(item.get("reason")):
                raise ArtifactError("map.json limitation needs a reason")
            # text-quality 3.1/3.3: срез секции и вендорский корпус — тоже причины.
            if item.get("kind") not in (
                "transport",
                "language",
                "comparability",
                "empty-section",
                "source-diversity",
            ):
                raise ArtifactError("map.json limitation kind is unsupported")
        return payload

    def _validate_brief_dependencies(
        self,
        page: dict[str, Any],
        snapshot: dict[str, Any],
        task: dict[str, Any] | None,
        source_ids: list[str],
        snapshot_id: str,
    ) -> None:
        versions = self._versions(
            str(snapshot["pageId"]),
            snapshot_id,
            str(task.get("taskId") or "") if task else "",
        )
        maps = versions["map"]
        if not maps:
            raise ArtifactError(
                "map.json checkpoint must be registered before brief.md"
            )
        meta = self._meta(str(maps[0]["artifactVersionId"]))
        path = self._version_dir(meta) / str(meta["file"])
        payload = self._read_map(path)
        reads = {
            str(item.get("sourceVersionId")): item
            for item in payload.get("reads") or []
            if item.get("complete") is True
        }
        assessments = {
            str(item.get("sourceVersionId")): item
            for item in payload.get("assessments") or []
        }
        for source_id in source_ids:
            if source_id not in reads:
                raise ArtifactError(
                    "brief.md requires a complete reading checkpoint for every saved source"
                )
            if source_id not in assessments:
                raise ArtifactError(
                    "brief.md requires a separate assessment for every saved source"
                )
            self._require_source(source_id, str(snapshot["pageId"]), snapshot_id)
            blocks = reads[source_id].get("blocks")
            if not isinstance(blocks, list) or not blocks:
                raise ArtifactError(
                    "reading checkpoint needs at least one resolved source block"
                )
            body_path = self.sources.root / source_id / "clean.md"
            try:
                body = body_path.read_bytes().decode("utf-8")
            except OSError as exc:
                raise ArtifactError("retained source body is unreadable") from exc
            for block in blocks:
                if not isinstance(block, str) or not block.strip():
                    raise ArtifactError("reading checkpoint block is empty")
                if block not in body:
                    raise ArtifactError(
                        "reading checkpoint block does not resolve in the source body"
                    )
        queries = [
            item for item in payload.get("queries") or [] if isinstance(item, dict)
        ]
        # KA-AUTO-05: the strict validator is chosen by the task type/schema, not
        # by whether this particular map happens to carry a rowId.  An auto map
        # that simply omits every rowId must not fall back to the lenient
        # master-phrase check; a legacy manual map without qualified identities
        # keeps that compatibility check.
        is_auto = bool(task) and str(
            (task.get("plan") or {}).get("executionMode") or ""
        ) == "auto"
        if is_auto or any(item.get("rowId") is not None for item in queries):
            try:
                validate_row_dispositions(snapshot, queries, payload.get("sections"))
            except ValueError as exc:
                raise ArtifactError(
                    f"map.json query disposition is invalid: {exc}"
                ) from exc
        else:
            # Legacy map without qualified identities: keep the master-phrase
            # coverage check.  It is stored for compatibility but is not proof
            # of per-row completeness.
            master_ids = {
                int(value) for value in snapshot.get("masterPhraseIds") or []
            }
            disposed = {
                int(item.get("phraseId"))
                for item in queries
                if item.get("phraseId") is not None
            }
            if master_ids - disposed:
                raise ArtifactError("map.json does not dispose every result row")
        comparable = 0
        target_language = 0
        language = str(page.get("language") or "")
        for item in assessments.values():
            if str(item.get("language") or "") == language:
                target_language += 1
                if item.get("comparable") is True:
                    comparable += 1
        limitations = payload.get("limitations") or []
        if target_language < 5 and not any(
            item.get("kind") == "language" for item in limitations
        ):
            raise ArtifactError(
                "fewer than five target-language bodies need a language limitation"
            )
        if comparable < 5 and not any(
            item.get("kind") == "comparability" for item in limitations
        ):
            raise ArtifactError(
                "fewer than five comparable bodies need a comparability limitation"
            )
        selected = (
            len((task.get("plan") or {}).get("selectedUrls") or []) if task else 0
        )
        if (
            task is not None
            and len(source_ids) < selected
            and not any(item.get("kind") == "transport" for item in limitations)
        ):
            raise ArtifactError(
                "a transport shortfall needs a separate transport limitation reason"
            )

    @staticmethod
    def _read_map(path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactError(f"cannot read map.json checkpoint: {exc}") from exc
        if not isinstance(payload, dict):
            raise ArtifactError("map.json checkpoint is not an object")
        return payload

    def _validate_self_check(
        self,
        text: str,
        page: dict[str, Any],
        snapshot_id: str,
        task: dict[str, Any] | None,
        source_ids: list[str],
    ) -> dict[str, Any]:
        if task is None:
            raise ArtifactError("self-check requires an authoring task")
        if task.get("state") not in ("waiting_agent", "succeeded"):
            raise ArtifactError("self-check requires a task waiting for authoring")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArtifactError(f"self-check.json is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ArtifactError("self-check.json must be an object")
        if payload.get("schemaVersion") != ARTIFACT_SCHEMA_VERSION:
            raise ArtifactError("self-check.json schemaVersion is unsupported")
        if payload.get("pageId") != page.get("pageId"):
            raise ArtifactError("self-check.json belongs to another page")
        if payload.get("inputSnapshotId") != snapshot_id:
            raise ArtifactError("self-check.json belongs to another input snapshot")
        if payload.get("result") not in ("passed", "passed_with_defects", "blocked"):
            raise ArtifactError(
                "self-check.json result must be passed, passed_with_defects or blocked"
            )
        ids = payload.get("artifactVersionIds")
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise ArtifactError("self-check.json artifactVersionIds must be a list")
        if not _clean_text(payload.get("note")):
            raise ArtifactError("self-check.json needs a note")
        expected_kinds = ["brief", "map"]
        referenced = set(ids or [])
        draft_now = [
            item
            for item in self._versions(
                str(page["pageId"]), snapshot_id, str(task.get("taskId") or "")
            )["draft"]
        ]
        text_ships = any(item["artifactVersionId"] in referenced for item in draft_now)
        if task.get("goal") == "draft" and (
            payload.get("result") != "blocked" or text_ships
        ):
            # A refusal with no readable body ships the materials and its
            # reason; it must not pretend a draft exists.
            expected_kinds.append("draft")
        versions = self._versions(
            str(page["pageId"]), snapshot_id, str(task.get("taskId") or "")
        )
        wanted = []
        for kind in expected_kinds:
            if not versions[kind]:
                raise ArtifactError(f"self-check requires a registered {KINDS[kind]}")
            wanted.append(versions[kind][0]["artifactVersionId"])
        if sorted(ids) != sorted(wanted):
            raise ArtifactError(
                "self-check does not reference the current artifact versions"
            )
        for version_id in ids:
            meta = self._meta(version_id)
            if meta.get("taskId") != task.get("taskId"):
                raise ArtifactError("self-check references another task's artifact")
            if meta.get("sourceVersionIds") != source_ids:
                raise ArtifactError("self-check references another pack's sources")
        return payload
