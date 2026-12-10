"""Resume the real-base run after an unknown reader delivery, then finish it."""
import json
import os
import sys
import time
import zipfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keyassort.content_artifacts import ArtifactService
from keyassort.content_export import ExportService
from keyassort.content_llm import OpenAIChatTransport
from keyassort.content_reader import JinaReaderProvider
from keyassort.content_tasks import TaskService, TaskWorker
from keyassort.kap import KapProject

RUN = sys.argv[1] if len(sys.argv) > 1 else "r3"
OUT = ROOT.parent / f"vikna-apk/review-checks/real-base-e2e/{RUN}"
KAP = OUT / "real-base.kap"
os.environ.update(
    KEYASSORT_CONTENT_FAKE="0",
    KEYASSORT_AUTOCHECK_DAEMON="0",
    KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK="1",
    KEYASSORT_LIVE_LLM_KEY="none",
)

def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)

def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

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
        save(OUT / f"resume-llm-{len(calls)}.json", {"metadata": row, "text": result.text})
        save(OUT / "resume-calls.json", {"llm": calls})
        emit(row)
        return result

class LiveReader(JinaReaderProvider):
    def capture(self, url):
        result = super().capture(url)
        emit({"kind": "jina", "url": url, "httpStatus": result.get("httpStatus"), "chars": len(result.get("text") or "")})
        return result

with KapProject(KAP) as project:
    service = TaskService(project)
    tasks = [
        item for item in service.list_tasks()["tasks"]
        if item["state"] not in ("succeeded", "cancelled", "failed")
    ]
    assert len(tasks) == 1, [item["taskId"] for item in tasks]
    task_id = tasks[0]["taskId"]
    record = service.get_task(task_id)
    emit({"resuming": task_id, "state": record["state"], "revision": record["jobRevision"]})
    unknown = [
        item for item in record.get("attempts") or []
        if item.get("status") == "unknown"
    ]
    for attempt in unknown:
        service.recover(
            task_id,
            "retry_unknown",
            attempt_id=attempt["attemptId"],
            allow_paid=True,
            expected_job_revision=service.get_task(task_id)["jobRevision"],
            reason="Real run: retry an unknown reader delivery, keep the held reservation",
        )
        emit({"retried_unknown": attempt.get("sourceUrl")})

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
        raise RuntimeError("resume deadline exceeded")
finally:
    worker.stop()

with KapProject(KAP) as project:
    current = TaskService(project).get_task(task_id)
    page_id = current["pageId"]
    artifacts = ArtifactService(project).read_page(page_id, task_id=task_id)
    result = {
        "taskId": task_id,
        "pageId": page_id,
        "state": current["state"],
        "failureReason": current.get("failureReason"),
        "failureKind": current.get("failureKind"),
        "readiness": artifacts["readiness"],
        "calls": calls,
        "captures": current.get("captures"),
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
