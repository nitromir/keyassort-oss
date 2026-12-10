import json, re, sys
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from pathlib import Path
from keyassort.content_authoring import _PRODUCT_PROMISE_RE
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
draft = st.get("draft") or ""
print("draft chars:", len(draft))
for m in re.finditer(r"[^\n]{0,100}(?:The software can|the software support)[^\n]{0,140}", draft):
    print("HIT:", m.group().strip()[:260])
print("--- sections ---")
for sid, sec in (st.get("sections") or {}).items():
    t = sec.get("text") or ""
    long_sents = [s for s in re.split(r"(?<=[.!?])\s+", t) if len(s) > 120]
    for s in long_sents[:2]:
        print(sid, "LONG:", s[:150])
