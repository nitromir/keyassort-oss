import json
from pathlib import Path
root = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/real-base.kap.content")
LIMIT = 20000000
tasks = root / "tasks" / "a0376cf7f7f6421993b4454ab2967953.json"
t = json.loads(tasks.read_text(encoding="utf-8"))
t["plan"]["maxTotalTokens"] = LIMIT
t["failureReason"] = "self-check did not pass; review the registered artifacts"
t["failureKind"] = None
tasks.write_text(json.dumps(t, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print("task budget:", t["plan"]["maxTotalTokens"])

for f in (root / "batches").glob("*.json"):
    b = json.loads(f.read_text(encoding="utf-8"))
    led = b.get("ledger") or {}
    if led:
        led["maxTotalTokens"] = LIMIT
        b["ledger"] = led
        f.write_text(json.dumps(b, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("batch", f.name, "used:", led.get("used"), "-> limit", LIMIT)
