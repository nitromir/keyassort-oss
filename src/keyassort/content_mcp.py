"""Scoped MCP server for content sidecar reads and private export.

Run ``ka-content-mcp <project.kap>``.  The process is bound to one project and
speaks JSON-RPC over stdio (one JSON object per line).  Every tool is a thin
wrapper over the same services used by the HTTP routes and the CLI.  Reads are
always available; task/batch mutations exist behind the explicit
``--allow-mutations`` opt-in because a read tool must never spend money.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, BinaryIO

from . import __version__
from .content import ContentService
from .content_artifacts import ArtifactService
from .content_export import ExportService
from .content_sources import SourceStore
from .content_tasks import TaskService
from .kap import KapProject

__all__ = ["MUTATION_TOOLS", "main", "serve", "TOOLS"]

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "content_pages",
        "description": "List planned pages and their latest frozen snapshots.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "content_artifacts",
        "description": "Read registered brief/map/draft/self-check state for one page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "input_snapshot_id": {"type": "string"},
                "task_id": {"type": "string"},
            },
            "required": ["page_id"],
        },
    },
    {
        "name": "content_sources",
        "description": "List retained source versions, optionally by page or task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "task_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0},
            },
        },
    },
    {
        "name": "content_source",
        "description": "Read a bounded chunk of one retained source body.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_id": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10000},
            },
            "required": ["source_id"],
        },
    },
    {
        "name": "content_artifact",
        "description": "Read a bounded chunk of one registered artifact body.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_version_id": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10000},
            },
            "required": ["artifact_version_id"],
        },
    },
    {
        "name": "content_tasks",
        "description": "List durable content tasks and their last known state.",
        "inputSchema": {
            "type": "object",
            "properties": {"page_id": {"type": "string"}},
        },
    },
    {
        "name": "content_task",
        "description": "Read one durable content task.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {
        "name": "content_task_events",
        "description": "Read bounded task events after a sequence number.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "after": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "content_exports",
        "description": "List durable export receipts.",
        "inputSchema": {
            "type": "object",
            "properties": {"page_id": {"type": "string"}},
        },
    },
    {
        "name": "content_batches",
        "description": "List durable content batches and their bounded progress.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "content_batch",
        "description": "Read one durable content batch, its pages and token ledger.",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "string"}},
            "required": ["batch_id"],
        },
    },
    {
        "name": "content_llm_profile",
        "description": (
            "Read the saved nonsecret LLM profile reference. "
            "The secret value is never returned."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "content_export",
        "description": (
            "Write a private zip from registered page data only. "
            "Task start/stop and KAP writes are not exposed through MCP."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "destination": {"type": "string"},
                "mode": {"type": "string", "enum": ["metadata", "full"]},
                "task_id": {"type": "string"},
                "input_snapshot_id": {"type": "string"},
            },
            "required": ["page_id", "destination"],
        },
    },
]


MUTATION_TOOLS: list[dict[str, Any]] = [
    {
        "name": "content_task_prepare",
        "description": "Preview a task plan and its confirmed digest (spends nothing).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "goal": {"type": "string", "enum": ["references", "brief", "draft"]},
                "provider": {"type": "string", "enum": ["fake", "jina"]},
                "commission": {"type": "boolean"},
                "execution_mode": {"type": "string", "enum": ["manual", "auto"]},
                "max_total_tokens": {"type": "integer", "minimum": 0},
                "commission_reason": {"type": "string"},
            },
            "required": ["page_id"],
        },
    },
    {
        "name": "content_task_start",
        "description": (
            "Start a task. Requires the confirmed plan digest from prepare; "
            "this may spend money."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "plan_digest": {"type": "string"},
                "goal": {"type": "string", "enum": ["references", "brief", "draft"]},
                "provider": {"type": "string", "enum": ["fake", "jina"]},
                "commission": {"type": "boolean"},
                "idempotency_key": {"type": "string"},
                "input_snapshot_id": {"type": "string"},
                "page_record_revision": {"type": "integer"},
                "execution_mode": {"type": "string", "enum": ["manual", "auto"]},
                "max_total_tokens": {"type": "integer", "minimum": 0},
                "commission_reason": {"type": "string"},
            },
            "required": ["page_id", "plan_digest"],
        },
    },
    {
        "name": "content_task_control",
        "description": "Pause, cancel, resume or recover a task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "action": {
                    "type": "string",
                    "enum": ["pause", "cancel", "resume", "recover"],
                },
                "recover_action": {"type": "string"},
                "attempt_id": {"type": "string"},
                "candidate_url": {"type": "string"},
                "reason": {"type": "string"},
                "allow_paid": {"type": "boolean"},
                "expected_job_revision": {"type": "integer"},
            },
            "required": ["task_id", "action"],
        },
    },
    {
        "name": "content_batch_prepare",
        "description": "Preview a batch plan and its confirmed digest (spends nothing).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_ids": {"type": "array", "items": {"type": "string"}},
                "goal": {"type": "string", "enum": ["references", "brief", "draft"]},
                "provider": {"type": "string", "enum": ["fake", "jina"]},
                "max_total_tokens": {"type": "integer", "minimum": 1},
                "commission": {"type": "boolean"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["page_ids", "max_total_tokens"],
        },
    },
    {
        "name": "content_batch_start",
        "description": (
            "Start a batch. Requires the confirmed plan digest from prepare; "
            "this may spend money."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_ids": {"type": "array", "items": {"type": "string"}},
                "plan_digest": {"type": "string"},
                "goal": {"type": "string", "enum": ["references", "brief", "draft"]},
                "provider": {"type": "string", "enum": ["fake", "jina"]},
                "max_total_tokens": {"type": "integer", "minimum": 1},
                "commission": {"type": "boolean"},
                "idempotency_key": {"type": "string"},
            },
            "required": ["page_ids", "plan_digest", "max_total_tokens"],
        },
    },
    {
        "name": "content_batch_control",
        "description": "Pause, cancel or resume a batch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "batch_id": {"type": "string"},
                "action": {"type": "string", "enum": ["pause", "cancel", "resume"]},
            },
            "required": ["batch_id", "action"],
        },
    },
    {
        "name": "content_llm_profile_set",
        "description": (
            "Store the nonsecret LLM profile. Only an env:NAME or os:NAME "
            "secret reference is accepted; a raw key is rejected."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_url": {"type": "string"},
                "model": {"type": "string"},
                "secret_ref": {"type": "string"},
                "timeout_seconds": {"type": "number"},
                "max_output_tokens": {"type": "integer"},
                "context_window_tokens": {"type": "integer"},
                "temperature": {"type": "number"},
                "allow_loopback": {"type": "boolean"},
                "input_token_bound": {"type": "integer"},
            },
            "required": ["base_url", "model"],
        },
    },
]

_MUTATION_NAMES = {tool["name"] for tool in MUTATION_TOOLS}


def _tools(allow_mutations: bool) -> list[dict[str, Any]]:
    return TOOLS + MUTATION_TOOLS if allow_mutations else TOOLS


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class ToolError(Exception):
    pass


def _require(args: dict[str, Any], name: str) -> str:
    value = str(args.get(name) or "").strip()
    if not value:
        raise ToolError(f"{name} is required")
    return value


def _optional(args: dict[str, Any], name: str) -> str:
    return str(args.get(name) or "").strip()


def _int(args: dict[str, Any], name: str, default: int) -> int:
    value = args.get(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{name} must be an integer") from exc


def _int_or_none(args: dict[str, Any], name: str) -> int | None:
    value = args.get(name)
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{name} must be an integer") from exc


def _float_or_none(args: dict[str, Any], name: str) -> float | None:
    value = args.get(name)
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{name} must be a number") from exc


def _flag(args: dict[str, Any], name: str) -> bool:
    value = args.get(name)
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "on", "yes")


def _page_ids(args: dict[str, Any]) -> list[str]:
    value = args.get("page_ids")
    if isinstance(value, str):
        value = [item.strip() for item in value.split(",")]
    if not isinstance(value, list):
        raise ToolError("page_ids must be a list of page ids")
    ids = [str(item).strip() for item in value if str(item).strip()]
    if not ids:
        raise ToolError("page_ids is required")
    return ids


def _llm_profile() -> dict[str, Any] | None:
    from .content_llm_store import LLMProfileStore

    return LLMProfileStore().load()


def _batch_prepare(project_path: str, args: dict[str, Any]) -> Any:
    from .content_batch import BatchService
    from .content_llm import LLMProfileError, profile_digest, profile_from_mapping

    raw = _llm_profile()
    if raw is None:
        raise ToolError("LLM profile is not configured")
    try:
        profile = profile_from_mapping(raw)
    except LLMProfileError as exc:
        raise ToolError(str(exc)) from exc
    content = ContentService
    pages = []
    with KapProject(project_path, readonly=True) as project:
        service = content(project)
        for page_id in _page_ids(args):
            snapshot = service.latest_snapshot(page_id)
            if snapshot is None:
                raise ToolError(f"no input snapshot for page {page_id}")
            page = service.get_page(page_id)
            pages.append(
                {
                    "pageId": page_id,
                    "pageTitle": page.get("workingTitle"),
                    "inputSnapshotId": snapshot.get("inputSnapshotId"),
                    "pageRecordRevision": snapshot.get("pageRecordRevision"),
                }
            )
        return BatchService(project).prepare(
            pages,
            goal=_optional(args, "goal") or "draft",
            provider=_optional(args, "provider") or "jina",
            profile_digest=profile_digest(profile),
            secret_ref=profile.secret_ref,
            max_total_tokens=_int(args, "max_total_tokens", 0),
            commission_draft=_flag(args, "commission"),
            idempotency_key=_optional(args, "idempotency_key"),
            profile=profile.nonsecret(),
        )


def _call_tool(
    project_path: str,
    name: str,
    args: dict[str, Any],
    allow_mutations: bool = False,
) -> Any:
    if name in _MUTATION_NAMES and not allow_mutations:
        raise ToolError(
            "mutations are disabled; restart the server with --allow-mutations"
        )
    if name == "content_pages":
        with KapProject(project_path, readonly=True) as project:
            return ContentService(project).list_pages()
    if name == "content_artifacts":
        with KapProject(project_path, readonly=True) as project:
            return ArtifactService(project).read_page(
                _require(args, "page_id"),
                input_snapshot_id=_optional(args, "input_snapshot_id"),
                task_id=_optional(args, "task_id"),
            )
    if name == "content_sources":
        with KapProject(project_path, readonly=True) as project:
            return SourceStore(project.path).list_sources(
                page_id=_optional(args, "page_id"),
                task_id=_optional(args, "task_id"),
                limit=_int(args, "limit", 50),
                offset=_int(args, "offset", 0),
            )
    if name == "content_source":
        with KapProject(project_path, readonly=True) as project:
            return SourceStore(project.path).read_chunk(
                _require(args, "source_id"),
                offset=_int(args, "offset", 0),
                limit=_int(args, "limit", 4000),
            )
    if name == "content_artifact":
        with KapProject(project_path, readonly=True) as project:
            return ArtifactService(project).read_content(
                _require(args, "artifact_version_id"),
                offset=_int(args, "offset", 0),
                limit=_int(args, "limit", 4000),
            )
    if name == "content_tasks":
        with KapProject(project_path, readonly=True) as project:
            return TaskService(project).list_tasks(_optional(args, "page_id") or None)
    if name == "content_task":
        with KapProject(project_path, readonly=True) as project:
            return TaskService(project).get_task(_require(args, "task_id"))
    if name == "content_task_events":
        with KapProject(project_path, readonly=True) as project:
            return TaskService(project).read_events(
                _require(args, "task_id"),
                after=_int(args, "after", 0),
                limit=_int(args, "limit", 200),
            )
    if name == "content_exports":
        with KapProject(project_path, readonly=True) as project:
            return ExportService(project).list_exports(_optional(args, "page_id"))
    if name == "content_batches":
        from .content_batch import BatchService

        with KapProject(project_path, readonly=True) as project:
            return BatchService(project).list()
    if name == "content_batch":
        from .content_batch import BatchService

        with KapProject(project_path, readonly=True) as project:
            return BatchService(project).get(_require(args, "batch_id"))
    if name == "content_llm_profile":
        from .content_llm_store import LLMProfileStore

        stored = LLMProfileStore().load()
        return {"configured": stored is not None, "profile": stored}
    if name == "content_export":
        with KapProject(project_path, readonly=False) as project:
            return ExportService(project).export_page(
                _require(args, "page_id"),
                _require(args, "destination"),
                mode=_optional(args, "mode") or "full",
                task_id=_optional(args, "task_id"),
                input_snapshot_id=_optional(args, "input_snapshot_id"),
            )
    if name == "content_task_prepare":
        with KapProject(project_path, readonly=True) as project:
            return TaskService(project).prepare(
                _require(args, "page_id"),
                goal=_optional(args, "goal") or "references",
                provider=_optional(args, "provider") or "jina",
                commission_draft=_flag(args, "commission"),
                execution_mode=_optional(args, "execution_mode") or "manual",
                llm_profile=_llm_profile(),
                max_total_tokens=_int(args, "max_total_tokens", 0),
                commission_reason=_optional(args, "commission_reason"),
            )
    if name == "content_task_start":
        with KapProject(project_path, readonly=False) as project:
            return TaskService(project).start(
                _require(args, "page_id"),
                goal=_optional(args, "goal") or "references",
                provider=_optional(args, "provider") or "jina",
                commission_draft=_flag(args, "commission"),
                idempotency_key=_optional(args, "idempotency_key"),
                expected_plan_digest=_require(args, "plan_digest"),
                expected_input_snapshot_id=_optional(args, "input_snapshot_id"),
                expected_page_record_revision=_int_or_none(
                    args, "page_record_revision"
                ),
                execution_mode=_optional(args, "execution_mode") or "manual",
                llm_profile=_llm_profile(),
                max_total_tokens=_int(args, "max_total_tokens", 0),
                commission_reason=_optional(args, "commission_reason"),
            )
    if name == "content_task_control":
        action = _require(args, "action")
        with KapProject(project_path, readonly=False) as project:
            service = TaskService(project)
            if action == "recover":
                return service.recover(
                    _require(args, "task_id"),
                    _require(args, "recover_action"),
                    attempt_id=_optional(args, "attempt_id"),
                    candidate_url=_optional(args, "candidate_url"),
                    reason=_optional(args, "reason"),
                    allow_paid=_flag(args, "allow_paid"),
                    expected_job_revision=_int_or_none(args, "expected_job_revision"),
                )
            method = {
                "pause": service.request_pause,
                "cancel": service.request_cancel,
                "resume": service.resume,
            }.get(action)
            if method is None:
                raise ToolError("unknown task action")
            return method(_require(args, "task_id"))
    if name == "content_batch_prepare":
        return _batch_prepare(project_path, args)
    if name == "content_batch_start":
        from .content_batch import BatchService

        preview = _batch_prepare(project_path, args)
        with KapProject(project_path, readonly=False) as project:
            return BatchService(project).start(
                preview["plan"],
                expected_plan_digest=_require(args, "plan_digest"),
                idempotency_key=_optional(args, "idempotency_key"),
            )
    if name == "content_batch_control":
        from .content_batch import BatchService

        action = _require(args, "action")
        if action not in ("pause", "cancel", "resume"):
            raise ToolError("unknown batch action")
        with KapProject(project_path, readonly=False) as project:
            return getattr(BatchService(project), action)(_require(args, "batch_id"))
    if name == "content_llm_profile_set":
        from .content_llm import LLMProfileError, profile_from_mapping
        from .content_llm_store import LLMProfileStore, LLMProfileStoreError

        profile = {
            "base_url": _require(args, "base_url"),
            "model": _require(args, "model"),
            "secret_ref": _optional(args, "secret_ref"),
            "timeout_seconds": _float_or_none(args, "timeout_seconds") or 120.0,
            "max_output_tokens": _int(args, "max_output_tokens", 4096),
            "context_window_tokens": _int_or_none(args, "context_window_tokens"),
            "temperature": _float_or_none(args, "temperature"),
            "allow_loopback": _flag(args, "allow_loopback"),
            "input_token_bound": _int_or_none(args, "input_token_bound"),
        }
        try:
            validated = profile_from_mapping(profile)
            saved = LLMProfileStore().save(validated.to_dict())
        except (LLMProfileError, LLMProfileStoreError) as exc:
            raise ToolError(str(exc)) from exc
        return {"ok": True, "profile": saved}
    raise ToolError(f"unknown tool: {name}")


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _handle(
    project_path: str,
    request: Any,
    allow_mutations: bool = False,
) -> dict[str, Any] | None:
    if not isinstance(request, dict):
        return _error(None, -32600, "invalid request")
    request_id = request.get("id")
    method = request.get("method")
    if not isinstance(method, str):
        return _error(request_id, -32600, "invalid request")
    if request_id is None and method.startswith("notifications/"):
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "keyassort-content",
                    "version": __version__,
                },
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": _tools(allow_mutations)},
        }
    if method == "tools/call":
        params = request.get("params") or {}
        if not isinstance(params, dict):
            return _error(request_id, -32602, "invalid params")
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(request_id, -32602, "arguments must be an object")
        try:
            payload = _call_tool(project_path, name, arguments, allow_mutations)
            result = {
                "content": [{"type": "text", "text": _text(payload)}],
                "isError": False,
            }
        except Exception as exc:
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": _text({"error": f"{exc.__class__.__name__}: {exc}"}),
                    }
                ],
                "isError": True,
            }
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    if request_id is None:
        return None
    return _error(request_id, -32601, f"method not found: {method}")


def serve(
    project_path: str | Path,
    in_stream: BinaryIO,
    out_stream: BinaryIO,
    allow_mutations: bool = False,
) -> None:
    path = str(Path(project_path))
    for raw in in_stream:
        if not raw.strip():
            continue
        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            response = _error(None, -32700, f"parse error: {exc}")
        else:
            try:
                if isinstance(request, list):
                    items = [
                        item
                        for item in (
                            _handle(path, entry, allow_mutations)
                            for entry in request
                        )
                        if item is not None
                    ]
                    response = items or None
                else:
                    response = _handle(path, request, allow_mutations)
            except Exception as exc:  # keep the protocol alive on a bad call
                response = _error(
                    request.get("id") if isinstance(request, dict) else None,
                    -32603,
                    f"internal error: {exc.__class__.__name__}: {exc}",
                )
        if response is None:
            continue
        out_stream.write(_text(response).encode("utf-8") + b"\n")
        out_stream.flush()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    allow_mutations = "--allow-mutations" in args
    args = [arg for arg in args if arg != "--allow-mutations"]
    project = args[0] if args else ""
    if not project:
        print(
            "usage: ka-content-mcp [--allow-mutations] <project.kap>",
            file=sys.stderr,
        )
        return 2
    if not Path(project).is_file():
        print(f"project not found: {project}", file=sys.stderr)
        return 2
    serve(
        project,
        sys.stdin.buffer,
        sys.stdout.buffer,
        allow_mutations=allow_mutations,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
