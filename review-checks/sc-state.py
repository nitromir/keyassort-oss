import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("phases cached:", len(st.get("selfCheckPhases") or {}))
print("selfCheck:", (st.get("selfCheck") or {}).get("result"))
d = json.loads((run / "fast-calls.json").read_text(encoding="utf-8"))
print("total calls:", len(d["llm"]))
for c in d["llm"]:
    print("  ", c["stage"], c["status"], c.get("finishReason"), "in:", c.get("inputTokens"), "out:", c.get("outputTokens"))
