import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
t = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("reason:", str(t.get("failureReason"))[:400])
print("kind:", t.get("failureKind"))
calls = json.loads((run / "cont-calls.json").read_text(encoding="utf-8"))["llm"]
for c in calls:
    print(" ", c["stage"], c["status"], c.get("finishReason"), "in:", c.get("inputTokens"), "out:", c.get("outputTokens"))
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("phases:", len(st.get("selfCheckPhases") or {}))
