"""Full real E2E on a copy of the working base: real group, real Jina, real LLM."""
import json
import os
import shutil
import sys
import time
import zipfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_export import ExportService
from keyassort.content_llm import OpenAIChatTransport
from keyassort.content_reader import JinaReaderProvider
from keyassort.content_tasks import TaskService, TaskWorker
from keyassort.kap import KapProject

RUN = sys.argv[3] if len(sys.argv) > 3 else "r1"
OUT = ROOT.parent / f"vikna-apk/review-checks/real-base-e2e/{RUN}"
OUT.mkdir(parents=True, exist_ok=True)
SOURCE_KAP = ROOT.parent / "vikna-apk/docs/keyword-research/bozzone.kap"
KAP = OUT / "real-base.kap"
GROUP = int(sys.argv[1]) if len(sys.argv) > 1 else 276
TARGET = sys.argv[2] if len(sys.argv) > 2 else "https://acceptance.example/appointment-scheduling-software"

os.environ.update(
    KEYASSORT_CONTENT_FAKE="0",
    KEYASSORT_AUTOCHECK_DAEMON="0",
    KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK="1",
    KEYASSORT_LIVE_LLM_KEY="none",
)

def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)

if not KAP.exists():
    shutil.copy2(SOURCE_KAP, KAP)
assert KAP.exists()

calls = []
class LiveTransport(OpenAIChatTransport):
    def __init__(self, profile):
        super().__init__(replace(profile, max_output_tokens=32768, timeout_seconds=1800))

    def complete(self, messages, *, max_output_tokens=None):
        stage = messages[-1]["content"].splitlines()[0]
        row = {"stage": stage, "maxOutputTokens": max_output_tokens, "status": "dispatched"}
        calls.append(row)
        emit(row)
        result = super().complete(messages, max_output_tokens=max_output_tokens)
        row.update(
            status="received",
            finishReason=result.finish_reason,
            inputTokens=result.input_tokens,
            outputTokens=result.output_tokens,
            totalTokens=result.total_tokens,
        )
        save(OUT / f"llm-response-{len(calls)}.json", {"metadata": row, "text": result.text})
        emit(row)
        save(OUT / "provider-calls.json", {"llm": calls})
        return result

with KapProject(KAP) as project:
    content = ContentService(project)
    existing = [
        page for page in content.list_pages()["pages"]
        if page.get("targetUrl") == TARGET
    ]
    if existing:
        page_id = existing[0]["pageId"]
    else:
        page = content.create_page(
            title="Appointment scheduling software",
            target_url=TARGET,
            language="en",
        )
        page_id = page["pageId"]
        content.assign_group(page_id, GROUP)
    snapshot = content.build_snapshot(page_id, engine="google", depth=20, references=int(sys.argv[4]) if len(sys.argv) > 4 else 5)
    assert snapshot.get("status") == "ready", snapshot.get("status")
    rows = snapshot.get("rows") or []
    candidates = snapshot.get("candidates") or []
    save(OUT / "snapshot-summary.json", {
        "inputSnapshotId": snapshot["inputSnapshotId"],
        "rowCount": len(rows),
        "candidates": len(candidates),
        "sampleRows": [row["text"] for row in rows[:5]],
    })
    if not rows or not candidates:
        raise SystemExit("real group produced no rows or no candidates")

    tasks = TaskService(project)
    profile = {
        "base_url": "http://127.0.0.1:18888/v1",
        "model": "DeepSeek-v4.1-Flash-EXL3",
        "secret_ref": "env:KEYASSORT_LIVE_LLM_KEY",
        "allow_loopback": True,
        "timeout_seconds": 1800,
        "context_window_tokens": 250000,
    }
    args = dict(
        provider="jina",
        goal="draft",
        commission_draft=True,
        execution_mode="auto",
        llm_profile=profile,
        max_total_tokens=int(sys.argv[5]) if len(sys.argv) > 5 else 4000000,
        commission_reason="User-authorized real run on a copy of the working base",
    )
    prepared = tasks.prepare(page_id, **args)
    if not prepared.get("canStart"):
        raise SystemExit("cannot start: " + str(prepared.get("blockedReason")))
    plan = prepared["plan"]
    save(OUT / "plan-binding.json", {
        "groupId": GROUP,
        "pageId": page_id,
        "selectedUrls": plan["selectedUrls"],
        "referenceCount": len(plan["selectedUrls"]),
    })
    task = tasks.start(
        page_id,
        **args,
        expected_plan_digest=plan["planDigest"],
        expected_input_snapshot_id=plan["inputSnapshotId"],
        expected_page_record_revision=plan["pageRecordRevision"],
    )
    task_id = task["taskId"]

class LiveReader(JinaReaderProvider):
    def capture(self, url):
        result = super().capture(url)
        emit({"kind": "jina", "url": url, "httpStatus": result.get("httpStatus"), "chars": len(result.get("text") or "")})
        return result

worker = TaskWorker(KAP, llm_transport_factory=LiveTransport)
worker.jina_provider = LiveReader(os.environ["JINA_API_KEY"])
worker.start()
last = None
try:
    deadline = time.monotonic() + 9000
    while time.monotonic() < deadline:
        with KapProject(KAP) as project:
            current = TaskService(project).get_task(task_id)
        status = (current["state"], current.get("phase"))
        if status != last:
            emit({"kind": "state", "state": status[0], "phase": status[1]})
            last = status
        if current["state"] in ("succeeded", "waiting_user", "failed", "cancelled", "paused"):
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("real-base E2E deadline exceeded")
finally:
    worker.stop()

with KapProject(KAP) as project:
    current = TaskService(project).get_task(task_id)
    artifacts = ArtifactService(project).read_page(page_id, task_id=task_id)
    result = {
        "taskId": task_id,
        "pageId": page_id,
        "state": current["state"],
        "failureReason": current.get("failureReason"),
        "readiness": artifacts["readiness"],
        "calls": calls,
    }
    if current["state"] == "succeeded":
        result["export"] = ExportService(project).export_page(
            page_id, str(OUT / "real-page-pack.zip"), mode="full", task_id=task_id
        )
        with zipfile.ZipFile(OUT / "real-page-pack.zip") as archive:
            result["zipEntries"] = archive.namelist()
    save(OUT / "result.json", result)
emit({"state": current["state"], "readiness": artifacts["readiness"], "calls": len(calls)})
sys.exit(0 if current["state"] == "succeeded" else 1)
