import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
t = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("state:", t["state"], "| kind:", t.get("failureKind"), "| reason:", str(t.get("failureReason"))[:150])
print("recovery:", json.dumps(t.get("recovery"))[:200])
print("authoringRecovery:", json.dumps(t.get("authoringRecovery"))[:200])
print("jobRevision:", t.get("jobRevision"))
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("draft chars:", len(st.get("draft") or ""), "| brief chars:", len(st.get("briefText") or ""))
print("selfCheckPhases:", len(st.get("selfCheckPhases") or {}))
print("artifacts:", list((st.get("artifacts") or {}).keys())[:8])
