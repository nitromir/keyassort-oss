import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
files = sorted(run.glob("cont-llm-*.json"), key=lambda p: int(p.stem.split("-")[-1]))
d = json.loads(files[-1].read_text(encoding="utf-8"))
print("meta:", json.dumps(d["metadata"]))
t = d.get("text") or ""
print("chars:", len(t))
print("HEAD:", t[:500].replace("\n", " "))
