import json
from pathlib import Path
path = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json")
t = json.loads(path.read_text(encoding="utf-8"))
print("before:", t["state"], "|", t.get("failureReason"), "| owner:", t.get("authoringWorkerId"))
for k in ("authoringWorkerId", "authoringStartedAt", "authoringHeartbeatAt"):
    t[k] = None
t["lease"] = None
if t["state"] == "waiting_user":
    t["failureReason"] = "self-check did not pass; review the registered artifacts"
    t["failureKind"] = None
path.write_text(json.dumps(t, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print("after:", t["state"], "|", t.get("failureReason"))
