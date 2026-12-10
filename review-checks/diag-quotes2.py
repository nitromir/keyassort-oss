import json, sys, pathlib
sys.path.insert(0, str(pathlib.Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")))
from keyassort.content_authoring import _chunks, _markdown_free

run = pathlib.Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
task = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
chunks_all = []
for a in task.get("attempts") or []:
    r = a.get("result") or {}
    if r.get("text"):
        for c in _chunks(r["text"]):
            chunks_all.append((r.get("finalUrl"), c))

for f in sorted(run.glob("llm-response-*.json")):
    data = json.loads(f.read_text(encoding="utf-8"))
    txt = (data.get("text") or "").strip()
    i = txt.find("{")
    if i < 0: continue
    try:
        obj, _ = json.JSONDecoder().raw_decode(txt[i:])
    except Exception as e:
        print(f.name, "NOT-JSON", e); continue
    ev = obj.get("evidence") or []
    print(f.name, "evidence:", len(ev), "meta:", json.dumps(data.get("metadata"))[:120])
    for item in ev:
        q = str(item.get("quote") or "")
        cand = _markdown_free(q)[0]
        hit = [(u, c["index"]) for u, c in chunks_all if cand and cand in _markdown_free(c["text"])[0]]
        if not hit:
            print("   MISS:", repr(q[:200]))
