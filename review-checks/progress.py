import json
from pathlib import Path
from collections import Counter
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
calls = json.loads((run / "cont-calls.json").read_text(encoding="utf-8"))["llm"]
print("calls:", len(calls), Counter(c["stage"] for c in calls))
print("last:", [(c["stage"], c["status"], c.get("finishReason"), c.get("outputTokens")) for c in calls[-3:]])
auth = run / "real-base.kap.content" / "authoring" / "a0376cf7f7f6421993b4454ab2967953.json"
st = json.loads(auth.read_text(encoding="utf-8"))
print("rowDispositions:", len(st.get("rowDispositions") or []))
print("outline:", "yes" if st.get("outline") else "no", "| sections:", len((st.get("outline") or {}).get("sections") or []))
t = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("task:", t["state"], "|", str(t.get("failureReason"))[:120])
