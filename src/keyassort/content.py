"""Content sidecar: planned pages, assignments and frozen input snapshots.

The registry lives next to the project as ``<project.kap>.content/``.  It is
deliberately separate from the vendor ``.kap`` database: no native table,
comments, ``P_S5`` or relevant URL is used as page identity.  A snapshot
freezes the resolved results membership and stored SERP candidates; remote
readers are not part of this slice.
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
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit

from . import crypto
from .niche import NicheAnalysis

__all__ = ["ContentError", "ContentService", "SCHEMA_VERSION"]

SCHEMA_VERSION = 1
PAGE_TYPES = ("product-landing", "editorial-article", "comparison", "category", "other")
_LOCK = threading.RLock()
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class ContentError(Exception):
    """Invalid registry, scope or snapshot request."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def replace_retrying(temporary: str | Path, target: str | Path) -> None:
    """Atomically move *temporary* onto *target*, tolerating Windows busies.

    Windows can transiently deny ``os.replace`` with ``WinError 5`` while a
    concurrent unlocked reader (a worker/UI poll) still holds the destination
    open.  The read side already retries that window, so the writer must too
    rather than leaking a spurious ``PermissionError`` that callers misread as
    a save failure.
    """
    for attempt in range(10):
        try:
            os.replace(temporary, target)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01 * (attempt + 1))


def _atomic_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".tmp-", suffix=".json"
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
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ContentError(f"cannot read content sidecar {path.name}: {exc}") from exc


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _validate_target(target_url: str) -> tuple[str, str, str]:
    """Return ``(targetUrl, normalizedKey, origin)`` for one planned page."""
    raw = _clean_text(target_url)
    if not raw:
        raise ContentError("target URL is required")
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ContentError("target URL must be an absolute HTTP(S) URL")
    if parts.username or parts.password:
        raise ContentError("target URL must not contain credentials")
    if parts.fragment:
        raise ContentError("target URL must not contain a fragment")
    origin = f"{parts.scheme}://{parts.netloc.lower()}"
    normalized = urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, "")
    )
    return raw, normalized, origin


class ContentService:
    """Read/write the content sidecar for one open project."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self.kap_path = Path(project.path)
        self.directory = Path(str(self.kap_path) + ".content")
        self.registry_path = self.directory / "registry.json"
        self.snapshots_dir = self.directory / "snapshots"

    # ------------------------------------------------------------------
    # registry
    # ------------------------------------------------------------------
    def _empty_registry(self) -> dict[str, Any]:
        return {
            "schemaVersion": SCHEMA_VERSION,
            "projectId": None,
            "binding": {"kapFileName": self.kap_path.name},
            "registryRevision": 0,
            "sites": [],
            "pages": [],
            "snapshots": [],
        }

    def read_registry(self) -> dict[str, Any]:
        if not self.registry_path.exists():
            return self._empty_registry()
        value = _read_json(self.registry_path)
        if not isinstance(value, dict) or value.get("schemaVersion") != SCHEMA_VERSION:
            raise ContentError("unsupported content registry schema")
        if not value.get("projectId"):
            raise ContentError("content registry has no project binding")
        value.setdefault("sites", [])
        value.setdefault("pages", [])
        value.setdefault("snapshots", [])
        return value

    def _save_registry(self, registry: dict[str, Any]) -> None:
        registry["registryRevision"] = int(registry.get("registryRevision") or 0) + 1
        _atomic_write(self.registry_path, registry)

    def _mutate(self, callback: Any) -> Any:
        # ponytail: one process-wide lock, sidecar is local; add cross-process
        # locking when offline and web writers must cooperate.
        with _LOCK:
            registry = self.read_registry()
            result = callback(registry)
            if result is not False:
                self._save_registry(registry)
            return result

    def list_pages(self) -> dict[str, Any]:
        registry = self.read_registry()
        snapshots = registry.get("snapshots") or []
        pages = []
        for page in registry.get("pages") or []:
            latest = next(
                (
                    item
                    for item in reversed(snapshots)
                    if item.get("pageId") == page.get("pageId")
                ),
                None,
            )
            pages.append(
                {
                    **page,
                    "latestSnapshot": latest,
                }
            )
        return {
            "schemaVersion": SCHEMA_VERSION,
            "projectId": registry.get("projectId"),
            "registryRevision": int(registry.get("registryRevision") or 0),
            "pages": pages,
        }

    def preview_native_targets(self) -> dict[str, Any]:
        """Read-only preview of ``ResTable.idUrlSite`` associations.

        This is migration evidence only: neither the .kap nor the registry is
        written.  Comments, ``P_S5`` and relevant-page links are not read as
        ownership, exactly as the registry specification requires.
        """
        registry = self.read_registry()
        pages_by_key: dict[str, list[str]] = {}
        for page in registry.get("pages") or []:
            if page.get("planningState") == "archived":
                continue
            key = str(page.get("normalizedTargetKey") or "")
            pages_by_key.setdefault(key, []).append(str(page.get("pageId") or ""))
        conn = self.project.connection
        rows = conn.execute(
            "SELECT r.id, r.isGroup, r.parentID, r.NameGroup, r.Phrase, "
            "r.idTab, u.url, t.TypeTab FROM ResTable r "
            "JOIN UrlsAll u ON u.id = r.idUrlSite "
            "LEFT JOIN Tabs t ON t.id = r.idTab "
            "WHERE r.idUrlSite > 0 AND trim(u.url) <> '' "
            "ORDER BY r.idTab, r.id"
        ).fetchall()
        associations = []
        for row in rows:
            url = str(row[6] or "")
            try:
                _, normalized, _ = _validate_target(url)
                issue = None
            except ContentError as exc:
                normalized = None
                issue = str(exc)
            is_group = bool(row[1])
            label = crypto.decrypt_cached(str((row[3] if is_group else row[4]) or ""))
            associations.append(
                {
                    "rowId": int(row[0]),
                    "scope": "group" if is_group else "leaf",
                    "parentGroupId": int(row[2] or 0) if not is_group else None,
                    "label": label,
                    "tabId": int(row[5] or 0),
                    "pane": "results" if int(row[7] or 0) == 1 else "other",
                    "url": url,
                    "normalizedTargetKey": normalized,
                    "matchingPageIds": pages_by_key.get(normalized or "", []),
                    "issue": issue,
                }
            )
        missing = conn.execute(
            "SELECT COUNT(*) FROM ResTable r "
            "LEFT JOIN UrlsAll u ON u.id = r.idUrlSite "
            "WHERE r.idUrlSite > 0 AND (u.id IS NULL OR trim(u.url) = '')"
        ).fetchone()
        return {
            "schemaVersion": SCHEMA_VERSION,
            "projectId": registry.get("projectId"),
            "nativeRevision": None,
            "readonly": True,
            "associationCount": len(associations),
            "missingUrlCount": int((missing or [0])[0] or 0),
            "associations": associations,
        }

    def get_page(self, page_id: str) -> dict[str, Any]:
        registry = self.read_registry()
        page = self._page(registry, page_id)
        if page is None:
            raise ContentError("planned page not found")
        latest = next(
            (
                item
                for item in reversed(registry.get("snapshots") or [])
                if item.get("pageId") == page_id
            ),
            None,
        )
        return {
            **page,
            "projectId": registry.get("projectId"),
            "registryRevision": int(registry.get("registryRevision") or 0),
            "latestSnapshot": latest,
        }

    @staticmethod
    def _page(registry: dict[str, Any], page_id: str) -> dict[str, Any] | None:
        return next(
            (
                page
                for page in registry.get("pages") or []
                if page.get("pageId") == page_id
            ),
            None,
        )

    def create_page(
        self,
        *,
        title: str,
        target_url: str,
        language: str,
        page_type: str = "editorial-article",
    ) -> dict[str, Any]:
        name = _clean_text(title)
        if not name:
            raise ContentError("page title is required")
        language = _clean_text(language)
        if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z]{2,4})?", language):
            raise ContentError("language must be a short code such as en or en-GB")
        if page_type not in PAGE_TYPES:
            raise ContentError(f"unknown page type: {page_type}")
        target, normalized, origin = _validate_target(target_url)

        def create(registry: dict[str, Any]) -> dict[str, Any]:
            if not registry.get("projectId"):
                registry["projectId"] = uuid.uuid4().hex
            site = next(
                (
                    item
                    for item in registry["sites"]
                    if item.get("canonicalOrigin") == origin
                ),
                None,
            )
            if site is None:
                site = {
                    "siteId": uuid.uuid4().hex,
                    "canonicalOrigin": origin,
                    "defaultLanguage": language,
                    "allowedLanguages": [language],
                    "urlPolicy": "exact-path-v1",
                }
                registry["sites"].append(site)
            duplicate = next(
                (
                    item
                    for item in registry["pages"]
                    if item.get("siteId") == site["siteId"]
                    and item.get("language") == language
                    and item.get("normalizedTargetKey") == normalized
                    and item.get("planningState") != "archived"
                ),
                None,
            )
            if duplicate is not None:
                raise ContentError("a page with this target URL and language exists")
            now = _now()
            page = {
                "pageId": uuid.uuid4().hex,
                "siteId": site["siteId"],
                "targetUrl": target,
                "normalizedTargetKey": normalized,
                "language": language,
                "workingTitle": name,
                "pageType": page_type,
                "mainReaderJob": "",
                "intentBoundary": "",
                "planningState": "planned",
                "recordRevision": 1,
                "createdAt": now,
                "updatedAt": now,
                "assignments": [],
            }
            registry["pages"].append(page)
            return page

        return self._mutate(create)

    def assign_group(
        self, page_id: str, group_id: int, *, tab_id: int | None = None
    ) -> dict[str, Any]:
        group = self._result_group(int(group_id), tab_id)

        def assign(registry: dict[str, Any]) -> dict[str, Any]:
            page = self._page(registry, page_id)
            if page is None:
                raise ContentError("planned page not found")
            existing = next(
                (
                    item
                    for item in page.setdefault("assignments", [])
                    if item.get("groupId") == int(group_id)
                    and item.get("membershipMode") == "result-group-subtree"
                ),
                None,
            )
            if existing is not None:
                return page
            page["assignments"].append(
                {
                    "assignmentId": uuid.uuid4().hex,
                    "projectId": registry["projectId"],
                    "pageId": page_id,
                    "tab": "results",
                    "tabId": group["tabId"],
                    "groupId": int(group_id),
                    "membershipMode": "result-group-subtree",
                    "resultRowIds": [],
                    "reason": "",
                }
            )
            page["recordRevision"] = int(page.get("recordRevision") or 0) + 1
            page["updatedAt"] = _now()
            return page

        return self._mutate(assign)

    def assign_rows(
        self, page_id: str, row_ids: Iterable[int], *, reason: str = ""
    ) -> dict[str, Any]:
        rows = sorted({int(value) for value in row_ids if int(value) > 0})
        if not rows:
            raise ContentError("at least one result row is required")
        payload = json.dumps(rows)
        conn = self.project.connection
        found = conn.execute(
            "SELECT r.id, r.idTab FROM ResTable r JOIN Tabs t ON t.id = r.idTab "
            "WHERE r.isGroup = 0 AND t.TypeTab = 1 AND t.Disabled = 0 "
            "AND r.id IN (SELECT value FROM json_each(?))",
            (payload,),
        ).fetchall()
        if len(found) != len(rows):
            raise ContentError("result row not found in a results tab")
        tab_ids = {int(row[1]) for row in found}
        if len(tab_ids) != 1:
            raise ContentError("result rows must belong to one results tab")

        def assign(registry: dict[str, Any]) -> dict[str, Any]:
            page = self._page(registry, page_id)
            if page is None:
                raise ContentError("planned page not found")
            page["assignments"].append(
                {
                    "assignmentId": uuid.uuid4().hex,
                    "projectId": registry["projectId"],
                    "pageId": page_id,
                    "tab": "results",
                    "tabId": next(iter(tab_ids)),
                    "groupId": None,
                    "membershipMode": "explicit-result-rows",
                    "resultRowIds": rows,
                    "reason": _clean_text(reason),
                }
            )
            page["recordRevision"] = int(page.get("recordRevision") or 0) + 1
            page["updatedAt"] = _now()
            return page

        return self._mutate(assign)

    def _result_group(self, group_id: int, tab_id: int | None) -> dict[str, Any]:
        row = self.project.connection.execute(
            "SELECT r.id, r.idTab FROM ResTable r JOIN Tabs t ON t.id = r.idTab "
            "WHERE r.id = ? AND r.isGroup = 1 AND t.TypeTab = 1 AND t.Disabled = 0",
            (group_id,),
        ).fetchone()
        if row is None:
            raise ContentError("results group not found")
        actual_tab = int(row[1])
        if tab_id is not None and int(tab_id) != actual_tab:
            raise ContentError("results group belongs to another tab")
        return {"tabId": actual_tab}

    # ------------------------------------------------------------------
    # snapshots
    # ------------------------------------------------------------------
    def _resolve_rows(
        self, page: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        group_assignments = [
            item
            for item in page.get("assignments") or []
            if item.get("membershipMode") == "result-group-subtree"
        ]
        row_assignments = [
            item
            for item in page.get("assignments") or []
            if item.get("membershipMode") == "explicit-result-rows"
        ]
        group_ids = [int(item["groupId"]) for item in group_assignments]
        rows: dict[tuple[int, int], dict[str, Any]] = {}
        groups: list[dict[str, Any]] = []
        conn = self.project.connection
        if group_ids:
            payload = json.dumps(group_ids)
            found = conn.execute(
                "SELECT r.id, r.idTab FROM ResTable r JOIN Tabs t ON t.id = r.idTab "
                "WHERE r.isGroup = 1 AND t.TypeTab = 1 AND t.Disabled = 0 "
                "AND r.id IN (SELECT value FROM json_each(?))",
                (payload,),
            ).fetchall()
            if len(found) != len(set(group_ids)):
                raise ContentError("assigned results group is missing")
            found_tabs = {int(row[0]): int(row[1]) for row in found}
            for item in group_assignments:
                expected = int(item.get("tabId") or 0)
                actual = found_tabs[int(item["groupId"])]
                if expected and expected != actual:
                    raise ContentError("assigned results group moved to another tab")
            groups = [
                {
                    "groupId": int(item["groupId"]),
                    "tabId": int(item.get("tabId") or 0),
                    "assignmentId": str(item.get("assignmentId") or ""),
                }
                for item in group_assignments
            ]
            resolved = conn.execute(
                "WITH RECURSIVE subtree(id) AS ("
                "  SELECT id FROM ResTable WHERE isGroup = 1 "
                "  AND id IN (SELECT value FROM json_each(?))"
                "  UNION ALL"
                "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
                "  WHERE r.isGroup = 1"
                ") "
                "SELECT leaf.id, leaf.PhraseID, leaf.Phrase, p.Phrase, "
                "leaf.parentID, leaf.idTab, leaf.Disabled FROM ResTable leaf "
                "JOIN subtree ON subtree.id = leaf.parentID "
                "LEFT JOIN Phrases p ON p.Id = leaf.PhraseID "
                "WHERE leaf.isGroup = 0 AND leaf.PhraseID > 0 "
                "ORDER BY leaf.idTab, leaf.id, leaf.PhraseID",
                (payload,),
            ).fetchall()
            for row in resolved:
                item = self._row_payload(row)
                rows[(item["rowId"], item["phraseId"])] = item
        for assignment in row_assignments:
            row_ids = [int(value) for value in assignment.get("resultRowIds") or []]
            if not row_ids:
                continue
            payload = json.dumps(row_ids)
            resolved = conn.execute(
                "SELECT leaf.id, leaf.PhraseID, leaf.Phrase, p.Phrase, "
                "leaf.parentID, leaf.idTab, leaf.Disabled FROM ResTable leaf "
                "JOIN Tabs t ON t.id = leaf.idTab "
                "LEFT JOIN Phrases p ON p.Id = leaf.PhraseID "
                "WHERE leaf.isGroup = 0 AND leaf.PhraseID > 0 "
                "AND t.TypeTab = 1 AND t.Disabled = 0 "
                "AND leaf.id IN (SELECT value FROM json_each(?)) "
                "ORDER BY leaf.idTab, leaf.id, leaf.PhraseID",
                (payload,),
            ).fetchall()
            if len(resolved) != len(row_ids):
                raise ContentError("assigned result row is missing")
            expected = int(assignment.get("tabId") or 0)
            if expected and any(int(row[5] or 0) != expected for row in resolved):
                raise ContentError("assigned result row moved to another tab")
            for row in resolved:
                item = self._row_payload(row)
                rows[(item["rowId"], item["phraseId"])] = item
        return sorted(
            rows.values(), key=lambda item: (item["rowId"], item["phraseId"])
        ), groups

    @staticmethod
    def _row_payload(row: Any) -> dict[str, Any]:
        row_id = int(row[0])
        phrase_id = int(row[1])
        row_text = crypto.decrypt_cached(str(row[2] or ""))
        master_text = crypto.decrypt_cached(str(row[3] or ""))
        return {
            "rowId": row_id,
            "phraseId": phrase_id,
            "groupId": int(row[4] or 0),
            "tab": "results",
            "tabId": int(row[5] or 0),
            "text": row_text or master_text,
            "masterText": master_text,
            "disabled": bool(row[6]),
        }

    def build_snapshot(
        self,
        page_id: str,
        *,
        engine: str = "google",
        depth: int = 20,
        references: int = 10,
    ) -> dict[str, Any]:
        depth_value = int(depth)
        if depth_value <= 0:
            raise ContentError("SERP depth must be positive")
        references_value = int(references)
        if not 5 <= references_value <= 15:
            raise ContentError("references must be between 5 and 15")
        registry = self.read_registry()
        page = self._page(registry, page_id)
        if page is None:
            raise ContentError("planned page not found")
        rows, groups = self._resolve_rows(page)
        if not rows:
            return {
                "status": "BLOCKED_NO_SEMANTICS",
                "pageId": page_id,
                "engine": engine,
                "depth": depth_value,
                "referencesRequested": references_value,
                "rows": [],
                "candidates": [],
            }
        phrase_ids = sorted({int(item["phraseId"]) for item in rows})
        candidates = NicheAnalysis(self.project).scan_urls(
            phrase_ids, engine, depth_value
        )
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "projectId": registry["projectId"],
            "pageId": page_id,
            "pageRecordRevision": int(page.get("recordRevision") or 0),
            "nativeRevision": None,
            "scope": {"kind": "planned-page", "tab": "results"},
            "groups": groups,
            "rows": rows,
            "masterPhraseIds": phrase_ids,
            "engine": engine,
            "depth": depth_value,
            "referencesRequested": references_value,
            "candidates": candidates,
        }
        digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
        snapshot_id = digest[:32]
        path = self.snapshots_dir / f"{snapshot_id}.json"
        if path.exists():
            existing = _read_json(path)
            existing.setdefault("status", "ready")
            self._remember_snapshot(self._snapshot_metadata(existing))
            return existing
        snapshot = {
            **payload,
            "inputSnapshotId": snapshot_id,
            "createdAt": _now(),
            "status": "ready",
        }
        _atomic_write(path, snapshot)
        self._remember_snapshot(self._snapshot_metadata(snapshot))
        return snapshot

    @staticmethod
    def _snapshot_metadata(snapshot: dict[str, Any]) -> dict[str, Any]:
        return {
            "inputSnapshotId": snapshot["inputSnapshotId"],
            "pageId": snapshot["pageId"],
            "pageRecordRevision": int(snapshot.get("pageRecordRevision") or 0),
            "engine": snapshot["engine"],
            "depth": int(snapshot["depth"]),
            "referencesRequested": int(snapshot.get("referencesRequested") or 10),
            "createdAt": snapshot["createdAt"],
            "rowCount": len(snapshot.get("rows") or []),
            "masterPhraseCount": len(snapshot.get("masterPhraseIds") or []),
            "candidateCount": len(snapshot.get("candidates") or []),
        }

    def _remember_snapshot(self, metadata: dict[str, Any]) -> None:
        def remember(registry: dict[str, Any]) -> bool:
            known = any(
                item.get("inputSnapshotId") == metadata["inputSnapshotId"]
                for item in registry.get("snapshots") or []
            )
            if known:
                return False
            registry["snapshots"].append(metadata)
            return True

        self._mutate(remember)

    def read_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        if not _ID_RE.fullmatch(str(snapshot_id or "")):
            raise ContentError("invalid snapshot id")
        path = self.snapshots_dir / f"{snapshot_id}.json"
        if not path.exists():
            raise ContentError("snapshot not found")
        value = _read_json(path)
        if isinstance(value, dict):
            value.setdefault("status", "ready")
        return value

    def latest_snapshot(self, page_id: str) -> dict[str, Any] | None:
        registry = self.read_registry()
        if self._page(registry, page_id) is None:
            raise ContentError("planned page not found")
        latest = next(
            (
                item
                for item in reversed(registry.get("snapshots") or [])
                if item.get("pageId") == page_id
            ),
            None,
        )
        if latest is None:
            return None
        return self.read_snapshot(str(latest.get("inputSnapshotId") or ""))
