"""Real Jina + OSS authoring smoke; separate synthetic project, no mock providers."""
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT.parent / "vikna-apk/review-checks/content-live-20261208/full-e2e-r3"
HERE.mkdir(exist_ok=True)
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

key = os.environ.get("JINA_API_KEY", "").strip()
assert key, "Jina credential must be supplied in the process environment"
os.environ.update(JINA_API_KEY=key, KEYASSORT_CONTENT_FAKE="0", KEYASSORT_AUTOCHECK_DAEMON="0", KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK="1", KEYASSORT_LIVE_LLM_KEY="none")
from _kap_fixture import build_project, _add_group, _add_phrase
from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_batch import BatchService
from keyassort.content_export import ExportService
from keyassort.content_llm import LLMProfile, OpenAIChatTransport, LLMError
from keyassort.content_reader import JinaReaderProvider
from keyassort.content_tasks import TaskService, TaskWorker
from keyassort.kap import KapProject

SOURCE = "https://www.iana.org/help/example-domains"
KAP = HERE / "live-example-domains.kap"
assert not KAP.exists(), "Never replay an already-started live run"

def clean(value):
    if isinstance(value, str):
        return value.replace(key, "[redacted]")
    if isinstance(value, dict):
        return {k:clean(v) for k,v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value

def save(name, value):
    (HERE / name).write_text(json.dumps(clean(value), ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")

stats = {"jina":[], "llm":[]}
def event(kind, value):
    print(json.dumps(clean({"kind":kind, **value}), ensure_ascii=False), flush=True)
    save("provider-calls.json", stats)

class LiveReader(JinaReaderProvider):
    def capture(self, url):
        start = time.monotonic()
        result = clean(super().capture(url))
        row = {"url":url,"status":result.get("status"),"httpStatus":result.get("httpStatus"),"chars":len(result.get("text") or ""),"usage":result.get("usage"),"elapsedSeconds":round(time.monotonic()-start,2)}
        stats["jina"].append(row)
        event("jina_result", row)
        return result

class LiveTransport(OpenAIChatTransport):
    def complete(self, messages, *, max_output_tokens=None):
        start = time.monotonic()
        row = {"stage":messages[-1]["content"].splitlines()[0],"maxOutputTokens":max_output_tokens,"status":"dispatched"}
        stats["llm"].append(row)
        event("llm_dispatch", row)
        try:
            result = super().complete(messages, max_output_tokens=max_output_tokens)
        except LLMError as exc:
            row.update(status="failed",kind=exc.kind,dispatched=exc.dispatched,deliveryUncertain=exc.delivery_uncertain,httpStatus=exc.http_status,usage=exc.total_tokens,elapsedSeconds=round(time.monotonic()-start,2))
            event("llm_error", row)
            raise
        row.update(status="received",responseModel=result.model,finishReason=result.finish_reason,inputTokens=result.input_tokens,outputTokens=result.output_tokens,totalTokens=result.total_tokens,elapsedSeconds=round(time.monotonic()-start,2))
        save("llm-response-" + str(len(stats["llm"])) + ".json", {"metadata":row,"text":result.text})
        event("llm_result", row)
        return result

previous_reserved = 0
for previous in (HERE.parent / "live-example-domains.kap", HERE.parent / "profile-driven/live-example-domains.kap", HERE.parent / "full-e2e/live-example-domains.kap", HERE.parent / "full-e2e-r2/live-example-domains.kap"):
    with KapProject(previous, readonly=True) as project:
        earlier = BatchService(project).list()["batches"]
        previous_reserved += sum(b["ledger"]["used"] + b["ledger"]["held"] for b in earlier)
budget = 200000 - previous_reserved
assert budget > 0
save("prior-usage.json", {"usedOrHeld":previous_reserved, "remainingSmokeBudget":budget})
build_project(KAP)
with sqlite3.connect(KAP) as conn:
    group_id = _add_group(conn, "Live example domains", 0, 50)
    phrases = ["example domains", "example.com documentation", "can I register example.org"]
    phrase_ids = [_add_phrase(conn, group_id, text, i, language="en")[1] for i,text in enumerate(phrases)]
    cursor = conn.execute("INSERT INTO UrlsAll (url,host,LocalPath,Protocol) VALUES (?,?,'','https')", (SOURCE,"www.iana.org"))
    url_id = cursor.lastrowid
    conn.executemany("INSERT INTO SprUrls (id_phrase,npp,id_url,Disabled,SearchSystem) VALUES (?,1,?,0,2)", [(pid,url_id) for pid in phrase_ids])
    conn.commit()
profile = LLMProfile(base_url="http://127.0.0.1:18888/v1",model="DeepSeek-v4.1-Flash-EXL3",secret_ref="env:KEYASSORT_LIVE_LLM_KEY",allow_loopback=True,timeout_seconds=1800,max_output_tokens=32768,context_window_tokens=250000)
with KapProject(KAP) as project:
    content = ContentService(project)
    page = content.create_page(title="Example domains: documentation and registration",target_url="https://acceptance.example/example-domains",language="en")
    page_id = page["pageId"]
    content.assign_group(page_id, group_id)
    content.build_snapshot(page_id, engine="google", depth=20, references=5)
    tasks = TaskService(project)
    args = dict(provider="jina",goal="draft",commission_draft=True,execution_mode="auto",llm_profile=profile.to_dict(),max_total_tokens=budget,commission_reason="User-authorized isolated real-provider smoke")
    prepared = tasks.prepare(page_id, **args)
    assert prepared["canStart"], clean(prepared.get("blockedReason"))
    plan = prepared["plan"]
    assert plan["selectedUrls"] == [SOURCE]
    task = tasks.start(page_id, **args, expected_plan_digest=plan["planDigest"],expected_input_snapshot_id=plan["inputSnapshotId"],expected_page_record_revision=plan["pageRecordRevision"])
    task_id = task["taskId"]
    save("run-binding.json", {"taskId":task_id,"pageId":page_id,"source":SOURCE,"model":profile.model,"profileMaxOutputTokens":profile.max_output_tokens,"timeoutSeconds":profile.timeout_seconds,"tokenBudget":budget,"sampleLimit":"one real public source, explicitly limited research sample"})
worker = TaskWorker(KAP, llm_transport_factory=LiveTransport)
worker.jina_provider = LiveReader(key)
worker.start()
last = None
try:
    deadline = time.monotonic() + 10000
    while time.monotonic() < deadline:
        with KapProject(KAP) as project:
            current = TaskService(project).get_task(task_id)
        status = (current["state"],current.get("phase"),current.get("failureReason"))
        if status != last:
            event("task_state", {"state":status[0],"phase":status[1],"failureReason":status[2]})
            last = status
        if current["state"] in ("succeeded","waiting_user","failed","cancelled","paused"):
            break
        time.sleep(.5)
    else:
        raise RuntimeError("Live smoke deadline exceeded; no retry was issued")
finally:
    worker.stop()
with KapProject(KAP) as project:
    current = TaskService(project).get_task(task_id)
    artifacts = ArtifactService(project).read_page(page_id,task_id=task_id)
    output = {"task":current,"readiness":artifacts.get("readiness"),"latest":artifacts.get("latest"),"calls":stats}
    if current["state"] == "succeeded":
        output["export"] = ExportService(project).export_page(page_id,str(HERE / "live-page-pack.zip"),mode="full",task_id=task_id)
    save("live-result.json", output)
event("final", {"state":current["state"],"failureReason":current.get("failureReason"),"readiness":artifacts.get("readiness")})
sys.exit(0 if current["state"] == "succeeded" else 1)
