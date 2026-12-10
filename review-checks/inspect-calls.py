import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
calls = json.loads((run / "cont-calls.json").read_text(encoding="utf-8"))["llm"]
print("total:", len(calls))
for c in calls[-8:]:
    print(c["stage"], "|", c["status"], "|", c.get("finishReason"), "| in:", c.get("inputTokens"), "out:", c.get("outputTokens"))
