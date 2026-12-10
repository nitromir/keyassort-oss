import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
files = sorted(run.glob("cont-llm-*.json"), key=lambda p: int(p.stem.split("-")[-1]))
for f in files:
    d = json.loads(f.read_text(encoding="utf-8"))
    if "self_check" in d["metadata"].get("stage", ""):
        t = d["text"]
        print(f.name, json.dumps(d["metadata"])[:160])
        print("chars:", len(t))
        print("HEAD:", t[:700].replace("\n", " "))
        print("TAIL:", t[-400:].replace("\n", " "))
