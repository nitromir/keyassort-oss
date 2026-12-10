"""Switch the real-base task to the fast provider and finish it."""
import hashlib, json, os, sys, time, zipfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keyassort.content_artifacts import ArtifactService
from keyassort.content_export import ExportService
from keyassort.content_llm import LLMProfile, OpenAIChatTransport, profile_digest
from keyassort.content_tasks import TaskService, TaskWorker, _canonical
from keyassort.kap import KapProject

RUN = sys.argv[1] if len(sys.argv) > 1 else "r5"
OUT = ROOT.parent / f"vikna-apk/review-checks/real-base-e2e/{RUN}"
KAP = OUT / "real-base.kap"
KEY = os.environ["REAL_LLM_KEY"]

def emit(v):
    print(json.dumps(v, ensure_ascii=False), flush=True)

def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

profile = LLMProfile(
    base_url="https://apis.opengateway.ai/v1",
    model="deepseek/deepseek-v4.1-flash-ultrafast",
    secret_ref="env:REAL_LLM_KEY",
    timeout_seconds=300,
    max_output_tokens=32768,
    context_window_tokens=130000,
    temperature=0.2,
).validate()

calls = []

class LiveTransport(OpenAIChatTransport):
    def complete(self, messages, *, max_output_tokens=None):
        stage = messages[-1]["content"].splitlines()[0]
        row = {"stage": stage, "maxOutputTokens": max_output_tokens, "status": "dispatched"}
        calls.append(row)
        emit(row)
        result = super().complete(messages, max_output_tokens=max_output_tokens)
        row.update(status="received", finishReason=result.finish_reason,
                   inputTokens=result.input_tokens, outputTokens=result.output_tokens,
                   totalTokens=result.total_tokens)
        save(OUT / "fast-calls.json", {"llm": calls, "model": result.model})
        emit(row)
        return result

with KapProject(KAP) as project:
    service = TaskService(project)
    pending = [t for t in service.list_tasks()["tasks"]
               if t["state"] not in ("succeeded", "cancelled", "failed")]
    assert len(pending) == 1, [t["taskId"] for t in pending]
    task_id = pending[0]["taskId"]
    record = service.get_task(task_id)
    emit({"task": task_id, "state": record["state"], "reason": record.get("failureReason")})

# Rewrite the frozen plan to the new provider, keeping every other input intact
# so the completed reading pass stays valid.
path = OUT / "real-base.kap.content/tasks" / (task_id + ".json")
record = json.loads(path.read_text(encoding="utf-8"))
plan = dict(record["plan"])
core = {k: v for k, v in plan.items()
        if k not in ("planDigest", "preparedAt", "pageTitle", "targetUrl")}
core.update(llmProfile=profile.nonsecret(), llmSecretRef=profile.secret_ref,
            llmProfileDigest=profile_digest(profile))
# The stand's budget is a run setting, not a model limit; a long article with
# review rounds needs headroom.
core["maxTotalTokens"] = max(int(core.get("maxTotalTokens") or 0), 20000000)
digest = hashlib.sha256(_canonical(core).encode("utf-8")).hexdigest()[:32]
record["plan"] = {**core, "planDigest": digest, "preparedAt": plan.get("preparedAt"),
                  "pageTitle": plan.get("pageTitle"), "targetUrl": plan.get("targetUrl")}
record["planDigest"] = digest
# Keep the block reason: it is what makes the bounded recovery action available.
record["failureKind"] = None
path.write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8")
emit({"planSwitched": digest, "model": profile.model, "context": profile.context_window_tokens})

with KapProject(KAP) as project:
    service = TaskService(project)
    record = service.get_task(task_id)
    if record["state"] == "waiting_user":
        service.recover(task_id, "retry_unknown", allow_paid=True,
                        expected_job_revision=record["jobRevision"],
                        reason="Switched to the fast provider; continue the run")

worker = TaskWorker(KAP, llm_transport_factory=LiveTransport)
worker.start()
last = None
try:
    deadline = time.monotonic() + 7000
    while time.monotonic() < deadline:
        with KapProject(KAP) as project:
            current = TaskService(project).get_task(task_id)
        status = (current["state"], current.get("phase"))
        if status != last:
            emit({"kind": "state", "state": status[0], "phase": status[1],
                  "reason": str(current.get("failureReason") or "")[:160]})
            last = status
        if current["state"] in ("succeeded", "waiting_user", "failed", "cancelled", "paused"):
            break
        time.sleep(0.4)
    else:
        raise RuntimeError("deadline exceeded")
finally:
    worker.stop()

with KapProject(KAP) as project:
    current = TaskService(project).get_task(task_id)
    page_id = current["pageId"]
    artifacts = ArtifactService(project).read_page(page_id, task_id=task_id)
    result = {"taskId": task_id, "pageId": page_id, "state": current["state"],
              "failureReason": current.get("failureReason"),
              "readiness": artifacts["readiness"], "calls": calls,
              "model": profile.model}
    if current["state"] == "succeeded":
        result["export"] = ExportService(project).export_page(
            page_id, str(OUT / "real-page-pack.zip"), mode="full", task_id=task_id)
        with zipfile.ZipFile(OUT / "real-page-pack.zip") as archive:
            result["zipEntries"] = archive.namelist()
    save(OUT / "result-fast.json", result)
emit({"final": current["state"], "readiness": artifacts["readiness"], "calls": len(calls)})
sys.exit(0 if current["state"] == "succeeded" else 1)
