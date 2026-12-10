import json
from pathlib import Path
from collections import Counter
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
f = run / "fast-calls.json"
if f.exists():
    d = json.loads(f.read_text(encoding="utf-8"))
    calls = d["llm"]
    print("model:", d.get("model"), "| calls:", len(calls), Counter(c["stage"] for c in calls))
    for c in calls[-4:]:
        print("  ", c["stage"], c["status"], c.get("finishReason"), "out:", c.get("outputTokens"))
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("sections:", len(st.get("sections") or {}), "| selfCheck:", (st.get("selfCheck") or {}).get("result"))
t = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("task:", t["state"], "|", str(t.get("failureReason"))[:100])
