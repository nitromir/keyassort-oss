"""Immutable retained reader responses under the content sidecar.

One source version is a directory with the exact received raw payload, a clean
markdown body and metadata.  Version ids are content digests, so a later
capture with the same provider/URL/raw/clean bytes reuses the existing files
instead of overwriting history.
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

from .content import ContentError, replace_retrying

__all__ = ["SourceError", "SourceStore", "SOURCE_SCHEMA_VERSION"]

SOURCE_SCHEMA_VERSION = 1
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class SourceError(ContentError):
    """Invalid source id or unsafe source-store operation."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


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
        raise SourceError(f"cannot read source metadata {path.name}: {exc}") from exc


class SourceStore:
    """Content-addressed retained bodies and their metadata."""

    def __init__(self, kap_path: str | Path) -> None:
        self.kap_path = Path(kap_path)
        self.root = Path(str(self.kap_path) + ".content") / "sources"

    def _dir(self, source_id: str) -> Path:
        if not _ID_RE.fullmatch(str(source_id or "")):
            raise SourceError("invalid source version id")
        return self.root / source_id

    def _captures_dir(self, source_id: str) -> Path:
        return self._dir(source_id) / "captures"

    def _capture_path(self, source_id: str, attempt_id: str) -> Path:
        if not _ID_RE.fullmatch(str(attempt_id or "")):
            raise SourceError("invalid capture attempt id")
        return self._captures_dir(source_id) / f"{attempt_id}.json"

    @staticmethod
    def _membership_fields() -> tuple[str, ...]:
        return (
            "projectId",
            "pageId",
            "taskId",
            "attemptId",
            "inputSnapshotId",
            "provider",
            "requestedUrl",
            "capturedAt",
            "finalUrl",
            "title",
            "captureStatus",
            "errorKind",
            "httpStatus",
            "contentType",
            "truncated",
            "usage",
        )

    def _merged(self, version: dict[str, Any], capture: dict[str, Any]) -> dict[str, Any]:
        """Version bytes plus one attempt's ownership and diagnostics."""
        merged = dict(version)
        for key in self._membership_fields():
            if key in capture:
                merged[key] = capture[key]
        merged["sourceVersionId"] = version["sourceVersionId"]
        merged["capturedAt"] = capture.get("capturedAt", version.get("capturedAt"))
        return merged

    def memberships(self, source_id: str) -> list[dict[str, Any]]:
        """Return every attempt that captured this immutable version.

        The version's own ``meta.json`` is the commit marker and stays
        immutable.  New captures add one receipt per attempt under
        ``captures/``; an old source without receipts falls back to the owner
        fields stored in its original meta.
        """
        version = self.get_meta(source_id)
        receipts: list[dict[str, Any]] = []
        seen: set[str] = set()
        directory = self._captures_dir(source_id)
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                try:
                    capture = _read_json(path)
                except SourceError:
                    continue
                if capture.get("sourceVersionId") != source_id:
                    continue
                attempt = str(capture.get("attemptId") or "")
                if attempt:
                    seen.add(attempt)
                receipts.append(capture)
        legacy_attempt = str(version.get("attemptId") or "")
        if legacy_attempt and legacy_attempt not in seen:
            receipts.append(
                {
                    key: version.get(key)
                    for key in self._membership_fields()
                    if key in version
                }
            )
        if not receipts:
            receipts.append(
                {
                    key: version.get(key)
                    for key in self._membership_fields()
                    if key in version
                }
            )
        return [self._merged(version, capture) for capture in receipts]

    def membership(
        self,
        source_id: str,
        *,
        page_id: str = "",
        input_snapshot_id: str = "",
        task_id: str = "",
    ) -> dict[str, Any] | None:
        for capture in self.memberships(source_id):
            if page_id and capture.get("pageId") != page_id:
                continue
            if input_snapshot_id and capture.get("inputSnapshotId") != input_snapshot_id:
                continue
            if task_id and capture.get("taskId") != task_id:
                continue
            return capture
        return None

    def save_capture(
        self,
        *,
        project_id: str,
        page_id: str,
        task_id: str,
        attempt_id: str,
        input_snapshot_id: str,
        requested_url: str,
        provider: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        clean_text = str(result.get("text") or "")
        raw_text = str(result.get("raw_text") or clean_text)
        raw_bytes = raw_text.encode("utf-8")
        clean_bytes = clean_text.encode("utf-8")
        raw_sha = hashlib.sha256(raw_bytes).hexdigest()
        clean_sha = hashlib.sha256(clean_bytes).hexdigest()
        source_id = hashlib.sha256(
            (f"{provider}\0{requested_url}\0{raw_sha}\0{clean_sha}").encode("utf-8")
        ).hexdigest()[:32]
        directory = self.root / source_id
        meta_path = directory / "meta.json"
        capture = {
            "attemptId": attempt_id,
            "capturedAt": _now(),
            "contentType": result.get("contentType"),
            "errorKind": result.get("kind"),
            "finalUrl": result.get("finalUrl") or requested_url,
            "httpStatus": result.get("httpStatus"),
            "inputSnapshotId": input_snapshot_id,
            "pageId": page_id,
            "projectId": project_id,
            "provider": provider,
            "requestedUrl": requested_url,
            "sourceVersionId": source_id,
            "taskId": task_id,
            "title": result.get("title"),
            "truncated": bool(result.get("truncated")),
            "usage": result.get("usage"),
            "captureStatus": result.get("status") or "ok",
        }
        if meta_path.exists():
            version = _read_json(meta_path)
            _atomic_json(self._capture_path(source_id, attempt_id), capture)
            return self._merged(version, capture)
        directory.mkdir(parents=True, exist_ok=True)
        raw_path = directory / "raw.txt"
        clean_path = directory / "clean.md"
        if not raw_path.exists():
            _atomic_write(raw_path, raw_bytes)
        if not clean_path.exists():
            _atomic_write(clean_path, clean_bytes)
        meta = {
            "schemaVersion": SOURCE_SCHEMA_VERSION,
            "sourceVersionId": source_id,
            "projectId": project_id,
            "pageId": page_id,
            "taskId": task_id,
            "attemptId": attempt_id,
            "inputSnapshotId": input_snapshot_id,
            "provider": provider,
            "requestedUrl": requested_url,
            "finalUrl": result.get("finalUrl") or requested_url,
            "title": result.get("title"),
            "captureStatus": result.get("status") or "ok",
            "errorKind": result.get("kind"),
            "httpStatus": result.get("httpStatus"),
            "contentType": result.get("contentType"),
            "truncated": bool(result.get("truncated")),
            "usage": result.get("usage"),
            "rawSha256": raw_sha,
            "cleanSha256": clean_sha,
            "rawBytes": len(raw_bytes),
            "cleanBytes": len(clean_bytes),
            "capturedAt": capture["capturedAt"],
            "language": None,
            "assessment": None,
        }
        # meta.json is the commit marker: it is written last.
        _atomic_json(meta_path, meta)
        _atomic_json(self._capture_path(source_id, attempt_id), capture)
        return self._merged(meta, capture)

    def get_meta(self, source_id: str) -> dict[str, Any]:
        path = self._dir(source_id) / "meta.json"
        if not path.exists():
            raise SourceError("source version not found")
        return _read_json(path)

    def find_by_attempt(self, task_id: str, attempt_id: str) -> dict[str, Any] | None:
        """Recover a body written before its task attempt was committed."""
        if not self.root.exists():
            return None
        for path in self.root.glob("*/captures/*.json"):
            source_id = path.parent.parent.name
            if not _ID_RE.fullmatch(source_id):
                continue
            try:
                capture = _read_json(path)
                if (
                    capture.get("taskId") == task_id
                    and capture.get("attemptId") == attempt_id
                ):
                    return self._merged(self.get_meta(source_id), capture)
            except SourceError:
                continue
        # Old sidecars have no receipts; their meta is the only record.
        for path in self.root.glob("*/meta.json"):
            if not _ID_RE.fullmatch(path.parent.name):
                continue
            try:
                meta = _read_json(path)
            except SourceError:
                continue
            if meta.get("taskId") == task_id and meta.get("attemptId") == attempt_id:
                return meta
        return None

    def list_sources(
        self,
        *,
        page_id: str = "",
        task_id: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit_value = max(1, min(int(limit), 200))
        offset_value = max(0, int(offset))
        if not self.root.exists():
            return {
                "schemaVersion": SOURCE_SCHEMA_VERSION,
                "total": 0,
                "limit": limit_value,
                "offset": offset_value,
                "sources": [],
            }
        captures = []
        for path in sorted(self.root.glob("*/meta.json")):
            source_id = path.parent.name
            if not _ID_RE.fullmatch(source_id):
                continue
            try:
                for capture in self.memberships(source_id):
                    if page_id and capture.get("pageId") != page_id:
                        continue
                    if task_id and capture.get("taskId") != task_id:
                        continue
                    captures.append(capture)
            except SourceError:
                continue
        captures.sort(
            key=lambda item: (
                str(item.get("capturedAt") or ""),
                item["sourceVersionId"],
                str(item.get("attemptId") or ""),
            ),
            reverse=True,
        )
        window = captures[offset_value : offset_value + limit_value]
        return {
            "schemaVersion": SOURCE_SCHEMA_VERSION,
            "total": len(captures),
            "limit": limit_value,
            "offset": offset_value,
            "sources": [self._summary(capture) for capture in window],
        }

    @staticmethod
    def _summary(meta: dict[str, Any]) -> dict[str, Any]:
        return {
            key: meta.get(key)
            for key in (
                "sourceVersionId",
                "pageId",
                "taskId",
                "attemptId",
                "inputSnapshotId",
                "provider",
                "requestedUrl",
                "finalUrl",
                "title",
                "captureStatus",
                "errorKind",
                "httpStatus",
                "truncated",
                "rawBytes",
                "cleanBytes",
                "capturedAt",
                "language",
            )
        }

    def read_chunk(
        self, source_id: str, *, offset: int = 0, limit: int = 4000
    ) -> dict[str, Any]:
        meta = self.get_meta(source_id)
        path = self._dir(source_id) / "clean.md"
        if not path.exists():
            raise SourceError("source body not found")
        try:
            text = path.read_bytes().decode("utf-8")
        except OSError as exc:
            raise SourceError(f"cannot read source body: {exc}") from exc
        offset_value = max(0, int(offset))
        limit_value = max(500, min(int(limit), 10000))
        chunk = text[offset_value : offset_value + limit_value]
        next_offset = offset_value + len(chunk)
        return {
            "sourceVersionId": source_id,
            "meta": meta,
            "offset": offset_value,
            "limit": limit_value,
            "totalChars": len(text),
            "content": chunk,
            "nextOffset": next_offset if next_offset < len(text) else None,
            "done": next_offset >= len(text),
        }
