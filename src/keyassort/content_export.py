"""Private, allow-listed export of a page pack.

The zip contains only registered sidecar data: the frozen snapshot, the
current validated artifacts and, in full mode, the immutable source bodies.
No path is taken from a client filename; every entry is rebuilt from a checked
identifier.  The archive is written to a temporary file and renamed only after
the complete zip and its durable receipt are on disk.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .content import ContentError, ContentService, replace_retrying
from .content_artifacts import ArtifactService
from .content_sources import SourceError, SourceStore

__all__ = ["ExportError", "ExportService", "EXPORT_SCHEMA_VERSION"]

EXPORT_SCHEMA_VERSION = 1
EXPORT_MODES = ("metadata", "full")
_ID_RE_LEN = 32


class ExportError(ContentError):
    """Destination, binding or source file is not safe to export."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_file(root: Path, *parts: str) -> bytes:
    """Read a regular file that resolves inside ``root`` without symlinks."""
    if any(not part or part in (".", "..") for part in parts):
        raise ExportError("unsafe export path")
    path = root.joinpath(*parts)
    if path.is_symlink():
        raise ExportError("export refuses a symlinked source")
    try:
        resolved = path.resolve(strict=True)
        base = root.resolve(strict=True)
    except OSError as exc:
        raise ExportError(f"export source is missing: {path.name}") from exc
    if not resolved.is_file():
        raise ExportError("export source is not a regular file")
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ExportError("export source escapes its sidecar directory") from exc
    try:
        return resolved.read_bytes()
    except OSError as exc:
        raise ExportError(f"cannot read export source: {exc}") from exc


class ExportService:
    """Build a page pack from registered data only."""

    def __init__(self, project: Any) -> None:
        self.project = project
        self.content = ContentService(project)
        self.artifacts = ArtifactService(project)
        self.sources = SourceStore(project.path)
        self.sidecar = Path(str(project.path) + ".content")
        self.exports_dir = self.sidecar / "exports"

    def export_page(
        self,
        page_id: str,
        destination: str,
        *,
        mode: str = "full",
        task_id: str = "",
        input_snapshot_id: str = "",
    ) -> dict[str, Any]:
        if mode not in EXPORT_MODES:
            raise ExportError(f"unsupported export mode: {mode}")
        state = self.artifacts.read_page(
            page_id,
            input_snapshot_id=input_snapshot_id,
            task_id=task_id,
        )
        snapshot_id = str(state["inputSnapshotId"])
        snapshot = self.content.read_snapshot(snapshot_id)
        registry = self.content.read_registry()
        target = self._destination(destination)
        sidecar = self.sidecar.resolve(strict=False)
        if target == sidecar or sidecar in target.parents:
            raise ExportError("export destination must be outside the content sidecar")
        entries: dict[str, bytes] = {}
        source_records = []
        for source_id in state["pack"]["sourceVersionIds"]:
            try:
                meta = self.sources.membership(
                    source_id,
                    page_id=page_id,
                    input_snapshot_id=snapshot_id,
                    task_id=task_id,
                )
            except SourceError as exc:
                raise ExportError(f"source receipt is missing: {source_id}") from exc
            if meta is None:
                raise ExportError("source belongs to another page or snapshot")
            source_records.append(self._source_record(meta))
            if mode != "full":
                continue
            raw = _safe_file(self.sources.root, source_id, "raw.txt")
            clean = _safe_file(self.sources.root, source_id, "clean.md")
            if _sha256(raw) != meta.get("rawSha256"):
                raise ExportError("retained raw body does not match its receipt")
            if _sha256(clean) != meta.get("cleanSha256"):
                raise ExportError("retained clean body does not match its receipt")
            entries[f"sources/{source_id}/raw.txt"] = raw
            entries[f"sources/{source_id}/clean.md"] = clean
            entries[f"sources/{source_id}/meta.json"] = _json_bytes(meta)
        artifact_records = []
        self_check_state = state.get("selfCheck") or {}
        current_check = self_check_state.get("current")
        for kind in ("brief", "map", "draft", "self_check"):
            if kind == "self_check":
                # KA-AUTO-28: only the *current* (matching) check may be exported
                # as the article's self-check.  A stale or blocked check must
                # never be shipped as a passed check for a newer draft.
                version = current_check
            else:
                version = (state.get("latest") or {}).get(kind)
            if not version:
                continue
            record = {
                "kind": kind,
                "artifactVersionId": version["artifactVersionId"],
                "file": version["file"],
                "contentDigest": version["contentDigest"],
                "bytes": version["bytes"],
                "registeredAt": version["registeredAt"],
            }
            artifact_records.append(record)
            if mode != "full":
                continue
            data = self._artifact_bytes(page_id, snapshot_id, version)
            if _sha256(data) != version["contentDigest"]:
                raise ExportError("artifact body does not match its receipt")
            entries[
                f"artifacts/{kind}/{version['artifactVersionId']}/{version['file']}"
            ] = data
        manifest = {
            "schemaVersion": EXPORT_SCHEMA_VERSION,
            "projectId": registry.get("projectId"),
            "pageId": page_id,
            "pageTitle": state.get("pageTitle"),
            "targetUrl": (self.content.get_page(page_id) or {}).get("targetUrl"),
            "language": state.get("language"),
            "inputSnapshotId": snapshot_id,
            "pageRecordRevision": state.get("pageRecordRevision"),
            "engine": snapshot.get("engine"),
            "depth": snapshot.get("depth"),
            "referencesRequested": snapshot.get("referencesRequested"),
            "taskId": task_id or None,
            "goal": state.get("goal"),
            "pack": state.get("pack"),
            "sources": source_records,
            "artifacts": artifact_records,
            "selfCheck": {
                "state": self_check_state.get("state"),
                "current": current_check is not None,
                "artifactVersionId": (current_check or {}).get("artifactVersionId"),
            },
            "mode": mode,
            "notes": [
                "only registered sidecar data is included",
                "publication and delivery are not part of this export",
            ],
        }
        entries["manifest.json"] = _json_bytes(manifest)
        entries["snapshot.json"] = _json_bytes(snapshot)
        digest, size = self._write_zip(target, entries)
        receipt = {
            "schemaVersion": EXPORT_SCHEMA_VERSION,
            "exportId": uuid.uuid4().hex[:32],
            "pageId": page_id,
            "mode": mode,
            "taskId": task_id or None,
            "inputSnapshotId": snapshot_id,
            "path": str(target),
            "sha256": digest,
            "bytes": size,
            "entryCount": len(entries),
            "createdAt": _now(),
            "manifest": manifest,
        }
        _atomic_json(self.exports_dir / f"{receipt['exportId']}.json", receipt)
        return receipt

    def list_exports(self, page_id: str = "") -> dict[str, Any]:
        records = []
        if self.exports_dir.is_dir():
            for path in self.exports_dir.glob("*.json"):
                if len(path.stem) != _ID_RE_LEN:
                    continue
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if page_id and payload.get("pageId") != page_id:
                    continue
                records.append(
                    {
                        key: payload.get(key)
                        for key in (
                            "exportId",
                            "pageId",
                            "mode",
                            "taskId",
                            "inputSnapshotId",
                            "path",
                            "sha256",
                            "bytes",
                            "entryCount",
                            "createdAt",
                        )
                    }
                )
        records.sort(key=lambda item: str(item.get("createdAt") or ""), reverse=True)
        return {"total": len(records), "exports": records}

    @staticmethod
    def _destination(destination: str) -> Path:
        raw = str(destination or "").strip()
        if not raw:
            raise ExportError("export destination is empty")
        target = Path(raw).expanduser()
        if target.suffix.lower() != ".zip":
            raise ExportError("export destination must be a .zip file")
        if target.is_symlink() or target.parent.is_symlink():
            raise ExportError("export destination must not be a symlink")
        resolved = target.resolve(strict=False)
        if resolved.is_symlink():
            raise ExportError("export destination must not be a symlink")
        if not resolved.parent.is_dir():
            raise ExportError("export destination directory does not exist")
        return resolved

    def _artifact_bytes(
        self, page_id: str, snapshot_id: str, version: dict[str, Any]
    ) -> bytes:
        root = self.artifacts.root / page_id / snapshot_id / str(version["kind"])
        return _safe_file(
            root,
            str(version["artifactVersionId"]),
            str(version["file"]),
        )

    @staticmethod
    def _source_record(meta: dict[str, Any]) -> dict[str, Any]:
        return {
            key: meta.get(key)
            for key in (
                "sourceVersionId",
                "provider",
                "requestedUrl",
                "finalUrl",
                "captureStatus",
                "errorKind",
                "httpStatus",
                "truncated",
                "rawSha256",
                "cleanSha256",
                "rawBytes",
                "cleanBytes",
                "capturedAt",
                "language",
            )
        }

    @staticmethod
    def _write_zip(target: Path, entries: dict[str, bytes]) -> tuple[str, int]:
        fd, temporary = tempfile.mkstemp(
            dir=str(target.parent), prefix=".tmp-export-", suffix=".tmp"
        )
        os.close(fd)
        try:
            with zipfile.ZipFile(
                temporary, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for name in sorted(entries):
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o600 << 16
                    archive.writestr(info, entries[name])
            with open(temporary, "rb+") as handle:
                os.fsync(handle.fileno())
            data = Path(temporary).read_bytes()
            digest = _sha256(data)
            replace_retrying(temporary, target)
            return digest, len(data)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
