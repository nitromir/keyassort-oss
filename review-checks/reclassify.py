"""Reclassify a recorded provider failure by the corrected transient rule."""
import json, sys
from pathlib import Path

path = Path(sys.argv[1])
record = json.loads(path.read_text(encoding="utf-8"))
print("before:", record.get("failureKind"), "|", str(record.get("failureReason"))[:80])
print("state:", record.get("state"), "phase:", record.get("phase"),
      "mode:", (record.get("plan") or {}).get("executionMode"),
      "recovery:", record.get("authoringRecovery"))
record["failureKind"] = "transport"
path.write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print("after:", record.get("failureKind"))
