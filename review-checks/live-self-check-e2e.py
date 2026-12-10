"""One real, checkpoint-resuming E2E on the isolated acceptance KAP."""
import json
import os
import sys
import time
import zipfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keyassort.content_artifacts import ArtifactService
from keyassort.content_batch import BatchService
from keyassort.content_export import ExportService
from keyassort.content_llm import LLMError, OpenAIChatTransport
from keyassort.content_tasks import TaskService, TaskWorker
from keyassort.kap import KapProject

HERE = ROOT.parent / "vikna-apk/review-checks/content-live-20261208/profile-driven"
KAP = HERE / "live-example-domains.kap"
TASK = "821f62ca96414c91a066bfe5daf15254"
PAGE = "88674d6004e04cc581b2f55190176474"
TASK_FILE = Path(str(KAP) + ".content/tasks") / (TASK + ".json")
CHECKPOINT = Path(str(KAP) + ".content/authoring") / (TASK + ".json")
OUTPUT = HERE / "self-check-e2e"
OUTPUT.mkdir(exist_ok=True)
os.environ.update(KEYASSORT_CONTENT_FAKE="0", KEYASSORT_AUTOCHECK_DAEMON="0", KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK="1")
# The user-supplied local endpoint does not require authentication.
os.environ["KEYASSORT_LIVE_LLM_KEY"] = "none"

def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def emit(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)

before_checkpoint = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
assert before_checkpoint["draft"] and before_checkpoint["sections"]
assert before_checkpoint.get("selfCheck") is None
record = json.loads(TASK_FILE.read_text(encoding="utf-8"))
assert record["taskId"] == TASK and record["pageId"] == PAGE
assert record["state"] == "waiting_user" and record["phase"] == "authoring"
assert record["plan"]["llmProfile"]["model"] == "DeepSeek-v4.1-Flash-EXL3"
assert record["plan"]["llmProfile"]["base_url"] == "http://127.0.0.1:18888/v1"
provider_path = HERE / "provider-calls.json"
stats = json.loads(provider_path.read_text(encoding="utf-8"))
prior_jina = list(stats["jina"])
new_calls = []
with KapProject(KAP) as project:
    old_ledger = BatchService(project).list()["batches"][0]["ledger"]
old_entries = {entry["operationId"]: entry for entry in old_ledger["entries"]}

class LiveTransport(OpenAIChatTransport):
    def __init__(self, profile):
        # Test-only allowance, not a model specification or a changed frozen plan.
        super().__init__(replace(profile, max_output_tokens=32768, timeout_seconds=1800))
        save(OUTPUT / "effective-profile.json", {"profile": self.profile.to_dict(), "frozenPlanUnchanged": True})

    def complete(self, messages, *, max_output_tokens=None):
        stage = messages[-1]["content"].splitlines()[0]
        assert stage == "Stage: self_check", "Unexpected earlier-stage dispatch"
        assert not new_calls, "Only one new request is authorized by this runner"
        row = {"stage": stage, "model": self.profile.model, "maxOutputTokens": max_output_tokens, "status": "dispatched", "startedAt": datetime.now(timezone.utc).isoformat()}
        new_calls.append(row)
        stats["llm"].append(row)
        save(provider_path, stats)
        emit(row)
        start = time.monotonic()
        try:
            result = super().complete(messages, max_output_tokens=max_output_tokens)
        except LLMError as exc:
            row.update(status="failed", kind=exc.kind, dispatched=exc.dispatched, deliveryUncertain=exc.delivery_uncertain, totalTokens=exc.total_tokens, elapsedSeconds=round(time.monotonic()-start, 2))
            save(provider_path, stats)
            emit(row)
            raise
        row.update(status="received", responseModel=result.model, finishReason=result.finish_reason, inputTokens=result.input_tokens, outputTokens=result.output_tokens, totalTokens=result.total_tokens, elapsedSeconds=round(time.monotonic()-start, 2))
        save(OUTPUT / "response.json", {"metadata": row, "text": result.text})
        save(provider_path, stats)
        emit(row)
        return result

with KapProject(KAP) as project:
    service = TaskService(project)
    result = service.recover(TASK, "retry_unknown", allow_paid=True, expected_job_revision=record["jobRevision"], reason="User requested real end-to-end completion; resume saved artifacts after malformed self-check")
    assert result["state"] == "waiting_agent"
worker = TaskWorker(KAP, llm_transport_factory=LiveTransport)
worker._process_authoring(TASK_FILE)
with KapProject(KAP) as project:
    task = TaskService(project).get_task(TASK)
    artifacts = ArtifactService(project).read_page(PAGE, task_id=TASK)
    ledger = BatchService(project).list()["batches"][0]["ledger"]
    latest = artifacts.get("latest") or {}
    status = {"taskId": TASK, "state": task["state"], "phase": task.get("phase"), "readiness": artifacts["readiness"], "latest": latest, "ledger": ledger, "failureReason": task.get("failureReason"), "failureKind": task.get("failureKind"), "jobRevision": task["jobRevision"]}
    save(HERE / "current-status.json", status)
    save(OUTPUT / "result.json", {"status": status, "newCalls": new_calls})
    after_checkpoint = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
    for field in ("checkpoints", "assessments", "evidence", "sections", "draft"):
        assert after_checkpoint[field] == before_checkpoint[field], "Re-generated checkpoint: " + field
    assert stats["jina"] == prior_jina
    assert len(new_calls) == 1 and new_calls[0]["stage"] == "Stage: self_check"
    new_entries = {entry["operationId"]: entry for entry in ledger["entries"]}
    assert all(new_entries[op] == entry for op, entry in old_entries.items())
    assert len(new_entries) == len(old_entries) + 1
    assert task["state"] == "succeeded" and artifacts["readiness"]["goalCompleted"] is True, status["failureReason"]
    assert artifacts["readiness"]["selfCheckPassed"] is True
    exported = ExportService(project).export_page(PAGE, str(OUTPUT / "live-page-pack.zip"), mode="full", task_id=TASK)
    archive = OUTPUT / "live-page-pack.zip"
    with zipfile.ZipFile(archive) as zipped:
        assert zipped.testzip() is None
        names = zipped.namelist()
        assert any("self" in name and name.endswith(".json") for name in names)
        assert any(name.endswith("draft.md") for name in names)
    save(OUTPUT / "acceptance.json", {"state": task["state"], "readiness": artifacts["readiness"], "newProviderCalls": 1, "repeatedJinaCalls": 0, "previousCheckpointFieldsUnchanged": True, "previousLedgerEntriesUnchanged": True, "export": exported, "zipEntries": names})
    emit({"result": "passed", "state": task["state"], "readiness": artifacts["readiness"], "export": str(archive)})
