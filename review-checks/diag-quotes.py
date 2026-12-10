import json, sys, pathlib
sys.path.insert(0, str(pathlib.Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")))
from keyassort.content_authoring import _chunks, _markdown_free, CHUNK_CHARS

run = pathlib.Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
task = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("CHUNK_CHARS =", CHUNK_CHARS)
bodies = []
for a in task.get("attempts") or []:
    r = a.get("result") or {}
    if r.get("text"):
        bodies.append((r.get("finalUrl"), r.get("text")))
print("bodies:", [(u, len(t)) for u, t in bodies])
allchunks = []
for u, t in bodies:
    cs = _chunks(t)
    print(u, "chunks:", len(cs))
    for c in cs:
        allchunks.append((u, c))

ok = bad = 0
for f in sorted(run.glob("cont-llm-*.json")):
    data = json.loads(f.read_text(encoding="utf-8"))
    txt = data.get("text") or ""
    s = txt.strip().strip("`")
    i = s.find("{")
    if i < 0: continue
    try:
        obj, _ = json.JSONDecoder().raw_decode(s[i:])
    except Exception as e:
        print(f.name, "not json", e); bad += 1; continue
    for item in obj.get("evidence") or []:
        q = str(item.get("quote") or "")
        cand = _markdown_free(q)[0]
        where = [(u, c["index"]) for u, c in allchunks if cand and cand in _markdown_free(c["text"])[0]]
        if where:
            ok += 1
        else:
            bad += 1
            print(f.name, "MISS:", repr(q[:160]))
print("ok:", ok, "miss:", bad)
