"""MCP stdio adapter: real JSON-RPC and the same content services."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from keyassort.content import ContentService
from keyassort.kap import KapProject

ROOT = Path(__file__).resolve().parents[1]


def _group(project: KapProject, name: str) -> int:
    for node in project.tree("results"):
        if node.name == name:
            return int(node.id)
        for child in node.children or []:
            if child.name == name:
                return int(child.id)
    raise AssertionError(f"group {name!r} not found")


def _page(kap_path: Path) -> str:
    with KapProject(kap_path) as project:
        service = ContentService(project)
        page = service.create_page(
            title="MCP page",
            target_url="https://example.com/mcp-page",
            language="en",
        )
        service.assign_group(page["pageId"], _group(project, "agency"))
        service.build_snapshot(page["pageId"], engine="google", depth=20, references=5)
        return str(page["pageId"])


def _run(
    kap_path: Path, messages: list[dict], allow_mutations: bool = False
) -> list[dict]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    argv = [sys.executable, "-m", "keyassort.content_mcp"]
    if allow_mutations:
        argv.append("--allow-mutations")
    argv.append(str(kap_path))
    process = subprocess.run(
        argv,
        input="\n".join(json.dumps(item, ensure_ascii=False) for item in messages)
        + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
    )
    assert process.returncode == 0, process.stderr
    return [json.loads(line) for line in process.stdout.splitlines() if line.strip()]


def test_mcp_tools_use_the_shared_services(kap_path: Path, tmp_path: Path) -> None:
    page_id = _page(kap_path)
    destination = tmp_path / "mcp-pack.zip"
    responses = _run(
        kap_path,
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "content_pages", "arguments": {}},
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "content_artifacts",
                    "arguments": {"page_id": page_id},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "content_export",
                    "arguments": {
                        "page_id": page_id,
                        "destination": str(destination),
                        "mode": "metadata",
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "content_exports",
                    "arguments": {"page_id": page_id},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "content_missing", "arguments": {}},
            },
        ],
    )
    by_id = {item["id"]: item for item in responses}
    assert len(responses) == 7
    assert by_id[1]["result"]["protocolVersion"] == "2024-11-05"
    assert by_id[1]["result"]["capabilities"]["tools"]["listChanged"] is False
    tools = {item["name"] for item in by_id[2]["result"]["tools"]}
    assert {
        "content_pages",
        "content_artifacts",
        "content_sources",
        "content_export",
        "content_exports",
        "content_task",
    } <= tools
    pages = json.loads(by_id[3]["result"]["content"][0]["text"])
    assert [item["pageId"] for item in pages["pages"]] == [page_id]
    state = json.loads(by_id[4]["result"]["content"][0]["text"])
    assert state["pageId"] == page_id
    assert state["inputSnapshotId"]
    exported = json.loads(by_id[5]["result"]["content"][0]["text"])
    assert exported["manifest"]["pageId"] == page_id
    assert destination.is_file()
    listed = json.loads(by_id[6]["result"]["content"][0]["text"])
    assert listed["total"] == 1
    assert by_id[7]["result"]["isError"] is True
    assert "unknown tool" in by_id[7]["result"]["content"][0]["text"]


def test_mcp_requires_a_real_project() -> None:
    process = subprocess.run(
        [sys.executable, "-m", "keyassort.content_mcp", "D:/missing/project.kap"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 2
    assert "project not found" in process.stderr


def test_mcp_mutations_are_opt_in(kap_path: Path) -> None:
    """P2-9: read-only by default; --allow-mutations unlocks the write tools."""
    page_id = _page(kap_path)
    prepare_call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "content_task_prepare",
            "arguments": {"page_id": page_id, "provider": "fake"},
        },
    }
    readonly = _run(
        kap_path,
        [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, prepare_call],
    )
    readonly_by_id = {item["id"]: item for item in readonly}
    listed = {item["name"] for item in readonly_by_id[1]["result"]["tools"]}
    assert "content_task_prepare" not in listed
    denied = readonly_by_id[2]["result"]
    assert denied["isError"] is True
    assert "mutations are disabled" in denied["content"][0]["text"]

    allowed = _run(
        kap_path,
        [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, prepare_call],
        allow_mutations=True,
    )
    allowed_by_id = {item["id"]: item for item in allowed}
    unlocked = {item["name"] for item in allowed_by_id[1]["result"]["tools"]}
    assert {"content_task_prepare", "content_task_start"} <= unlocked
    payload = json.loads(allowed_by_id[2]["result"]["content"][0]["text"])
    assert payload["pageId"] == page_id
    assert payload["plan"] is not None
