"""Scoped MCP server for content sidecar reads and private export.

Run ``ka-content-mcp <project.kap>``.  The process is bound to one project and
speaks JSON-RPC over stdio (one JSON object per line).  Every tool is a thin
wrapper over the same services used by the HTTP routes and the CLI; task
mutation and KAP writes are intentionally not exposed here.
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

__all__ = ["main", "serve", "TOOLS"]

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


def _call_tool(project_path: str, name: str, args: dict[str, Any]) -> Any:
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
    raise ToolError(f"unknown tool: {name}")


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _handle(project_path: str, request: Any) -> dict[str, Any] | None:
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
            "result": {"tools": TOOLS},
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
            payload = _call_tool(project_path, name, arguments)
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
                        for item in (_handle(path, entry) for entry in request)
                        if item is not None
                    ]
                    response = items or None
                else:
                    response = _handle(path, request)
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
    project = args[0] if args else ""
    if not project:
        print("usage: ka-content-mcp <project.kap>", file=sys.stderr)
        return 2
    if not Path(project).is_file():
        print(f"project not found: {project}", file=sys.stderr)
        return 2
    serve(project, sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
