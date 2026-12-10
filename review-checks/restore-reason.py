import json
from pathlib import Path
path = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json")
t = json.loads(path.read_text(encoding="utf-8"))
if t.get("state") == "waiting_user" and not t.get("failureReason"):
    t["failureReason"] = "self-check did not pass; review the registered artifacts"
    t["failureKind"] = None
    path.write_text(json.dumps(t, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print("state:", t["state"], "| reason:", str(t.get("failureReason"))[:80])
