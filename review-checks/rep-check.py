import json, re, sys
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
seen = {}
for sid, sec in (st.get("sections") or {}).items():
    for s in re.split(r"(?<=[.!?])\s+", sec.get("text") or ""):
        key = " ".join(s.split()).casefold()
        if len(key) > 80:
            seen.setdefault(key, []).append(sid)
for key, sids in seen.items():
    if len(sids) > 1:
        print("DUP across", sids, ":", key[:180])
print("checked sections:", len(st.get("sections") or {}))
