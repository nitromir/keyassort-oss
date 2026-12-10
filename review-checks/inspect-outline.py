import json, glob, os
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
files = sorted(run.glob("cont-llm-*.json"), key=lambda p: int(p.stem.split("-")[-1]))
last = json.loads(files[-1].read_text(encoding="utf-8"))
print("meta:", json.dumps(last["metadata"])[:300])
txt = last["text"]
print("chars:", len(txt))
print("head:", txt[:300].replace("\n", " "))
print("tail:", txt[-300:].replace("\n", " "))
# count rows disposed
import re
ids = re.findall(r'"rowId"\s*:\s*(\d+)', txt)
print("rowIds seen:", len(ids), "unique:", len(set(ids)))
state = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
snap_id = None
task = json.loads((run / "real-base.kap.content/tasks/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("plan snapshot:", (task.get("plan") or {}).get("inputSnapshotId"))
print("evidence count:", len(state.get("evidence") or []))
