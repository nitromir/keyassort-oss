import json, sys
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from pathlib import Path
from keyassort.content_tasks import _authoring_retry_available
path = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json")
t = json.loads(path.read_text(encoding="utf-8"))
print("state:", t.get("state"))
print("phase:", t.get("phase"))
print("mode:", (t.get("plan") or {}).get("executionMode"))
print("failureKind:", t.get("failureKind"))
print("failureReason:", str(t.get("failureReason"))[:120])
print("authoringRecovery:", t.get("authoringRecovery"))
print("available:", _authoring_retry_available(t))
