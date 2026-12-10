"""Resume the real-base run on saved checkpoints after an unusable reading answer."""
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
        save(OUT / f"cont-llm-{len(calls)}.json", {"metadata": row, "text": result.text})
        save(OUT / "cont-calls.json", {"llm": calls})
        emit(row)
        return result

with KapProject(KAP) as project:
    service = TaskService(project)
    pending = [
        item for item in service.list_tasks()["tasks"]
        if item["state"] not in ("succeeded", "cancelled", "failed")
    ]
    assert len(pending) == 1, [item["taskId"] for item in pending]
    task_id = pending[0]["taskId"]
    record = service.get_task(task_id)
    emit({"resume": task_id, "state": record["state"], "reason": record.get("failureReason")})
    service.recover(
        task_id,
        "retry_unknown",
        allow_paid=True,
        expected_job_revision=record["jobRevision"],
        reason="Real run: unusable reading answer; continue from saved checkpoints",
    )

worker = TaskWorker(KAP, llm_transport_factory=LiveTransport)
worker.jina_provider = JinaReaderProvider(os.environ["JINA_API_KEY"])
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
        raise RuntimeError("continue deadline exceeded")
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
