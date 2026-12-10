import json, sys, pathlib
sys.path.insert(0, str(pathlib.Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")))
from keyassort.content_authoring import _chunks, _markdown_free

run = pathlib.Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
task = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
order = []
for a in task.get("attempts") or []:
    r = a.get("result") or {}
    if r.get("text"):
        for c in _chunks(r["text"]):
            order.append((r.get("finalUrl"), c["index"], _markdown_free(c["text"])[0]))

for n in range(1, 10):
    f = run / f"llm-response-{n}.json"
    if not f.exists(): continue
    txt = (json.loads(f.read_text(encoding="utf-8")).get("text") or "").strip()
    i = txt.find("{")
    obj, _ = json.JSONDecoder().raw_decode(txt[i:])
    for item in obj.get("evidence") or []:
        q = str(item.get("quote") or "")
        cand = _markdown_free(q)[0]
        hits = [(k, u, ci) for k, (u, ci, ft) in enumerate(order) if cand and cand in ft]
        expected = order[n-1] if n-1 < len(order) else None
        inside = any(cand and cand in order[n-1][2] for _ in [0]) if expected else False
        if not inside:
            print(f"resp{n} url={expected[0] if expected else None} chunkIdx={expected[1] if expected else None}")
            print("   quote:", repr(q[:140]))
            print("   hits:", [(k, u.split('//')[-1][:26], ci) for k, u, ci in hits][:6])
