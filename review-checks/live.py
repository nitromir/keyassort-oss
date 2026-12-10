import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
calls = json.loads((run / "cont-calls.json").read_text(encoding="utf-8"))["llm"]
from collections import Counter
print("calls:", len(calls), Counter(c["stage"] for c in calls))
for c in calls[-6:]:
    print(" ", c["stage"], c["status"], c.get("finishReason"), "out:", c.get("outputTokens"))
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("revisionNotes:", len(st.get("revisionNotes") or []), "| selfCheck:", (st.get("selfCheck") or {}).get("result"))
