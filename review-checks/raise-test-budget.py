"""Raise the test-stand token budget on a copy; product code is untouched."""
import json
import sys
from pathlib import Path

BASE = Path(sys.argv[1])
TASK = sys.argv[2]
NEW = int(sys.argv[3])
sidecar = Path(str(BASE) + ".content")

def bump(path: Path, keys):
    data = json.loads(path.read_text(encoding="utf-8"))
    touched = []
    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in keys and isinstance(value, int):
                    node[key] = NEW
                    touched.append(key)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return touched

print("task", bump(sidecar / "tasks" / f"{TASK}.json", {"maxTotalTokens"}))
for batch in sorted((sidecar / "batches").glob("*.json")):
    print("batch", batch.name, bump(batch, {"maxTotalTokens"}))
