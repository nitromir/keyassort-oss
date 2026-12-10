"""Run the direct authoring pass on the real r5 inputs."""
import json, os, sys, time, zipfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from keyassort.content import ContentService
from keyassort.content_direct import DirectAuthoring
from keyassort.content_llm import LLMProfile, OpenAIChatTransport
from keyassort.content_tasks import TaskService
from keyassort.kap import KapProject

RUN = ROOT.parent / "vikna-apk/review-checks/real-base-e2e/r5"
KAP = RUN / "real-base.kap"
KEY = os.environ["REAL_LLM_KEY"]
TASK_ID = "a0376cf7f7f6421993b4454ab2967953"

def emit(v):
    print(json.dumps(v, ensure_ascii=False), flush=True)

profile = LLMProfile(
    base_url="https://apis.opengateway.ai/v1",
    model="deepseek/deepseek-v4.1-flash-ultrafast",
    secret_ref="env:REAL_LLM_KEY",
    timeout_seconds=600,
    max_output_tokens=32768,
    context_window_tokens=130000,
    temperature=0.2,
).validate()
transport = OpenAIChatTransport(profile)
calls = []
started = time.monotonic()

def complete(messages, *, max_output_tokens=None):
    stage = messages[-1]["content"].splitlines()[0]
    row = {"stage": stage, "status": "dispatched", "at": round(time.monotonic() - started, 1)}
    calls.append(row)
    result = transport.complete(messages, max_output_tokens=max_output_tokens)
    row.update(status="received", finishReason=result.finish_reason,
               inputTokens=result.input_tokens, outputTokens=result.output_tokens,
               at=round(time.monotonic() - started, 1))
    emit(row)
    return result

with KapProject(KAP) as project:
    task = TaskService(project).get_task(TASK_ID)
    snapshot = ContentService(project).read_snapshot(task["plan"]["inputSnapshotId"])
    rows = snapshot.get("rows") or []
    bodies = {}
    for attempt in task.get("attempts") or []:
        sid = attempt.get("sourceVersionId") or (attempt.get("result") or {}).get("sourceVersionId")
        if not sid:
            continue
        path = RUN / "real-base.kap.content" / "sources" / sid / "clean.md"
        if path.exists():
            bodies[sid] = path.read_text(encoding="utf-8")
    page = ContentService(project).get_page(task["pageId"])
    emit({"rows": len(rows), "sources": len(bodies),
          "corpusChars": sum(len(b) for b in bodies.values()),
          "page": {k: page.get(k) for k in ("targetUrl", "language", "pageType", "mainReaderJob", "intentBoundary")}})

    pipeline = DirectAuthoring(complete=complete, rows=rows, bodies=bodies, page=page)
    brief = pipeline.read()
    emit({"step": "read", "facts": len(brief["facts"]), "criteria": len(brief.get("criteria") or []),
          "readerQuestion": brief.get("readerQuestion")})
    plan = pipeline.plan_article()
    emit({"step": "plan", "sections": len(plan["sections"]), "h1": plan.get("h1")})
    section_ids = [str(item["sectionId"]) for item in plan["sections"]]
    order = section_ids
    article = pipeline.write(order)
    emit({"step": "write", "chars": len(article)})
    review = pipeline.review()
    emit({"step": "review", "result": review.get("result"), "issues": len(review.get("issues") or [])})
    if review.get("result") != "passed":
        article = pipeline.fix(review.get("issues") or [])
        again = pipeline.review()
        emit({"step": "rereview", "result": again.get("result"), "issues": len(again.get("issues") or [])})
        review = again

    out = RUN / "direct"
    out.mkdir(exist_ok=True)
    (out / "draft.md").write_text(pipeline.article, encoding="utf-8")
    (out / "brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "self-check.json").write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "calls.json").write_text(json.dumps(calls, ensure_ascii=False, indent=2), encoding="utf-8")
    pack = RUN / "direct-page-pack.zip"
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("draft.md", "brief.json", "plan.json", "self-check.json", "calls.json"):
            archive.write(out / name, name)
    emit({"pack": str(pack), "articleChars": len(pipeline.article),
          "review": review.get("result"), "calls": len(calls),
          "elapsedSeconds": round(time.monotonic() - started, 1)})
