import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
files = sorted(run.glob("cont-llm-*.json"), key=lambda p: int(p.stem.split("-")[-1]))
print("files:", [f.name for f in files])
for f in files[-4:]:
    d = json.loads(f.read_text(encoding="utf-8"))
    print(f.name, d["metadata"].get("stage"), d["metadata"].get("finishReason"), d["metadata"].get("outputTokens"), "chars:", len(d.get("text") or ""))
