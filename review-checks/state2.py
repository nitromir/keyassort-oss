import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("promptVersion:", st.get("promptVersion"))
print("checkpoints:", len(st.get("checkpoints") or {}))
print("evidence:", len(st.get("evidence") or []))
print("outline:", bool(st.get("outline")), "| draft:", len(st.get("draft") or ""))
print("sections:", len(st.get("sections") or {}))
print("selfCheck result:", (st.get("selfCheck") or {}).get("result"))
print("rowDispositions:", len(st.get("rowDispositions") or []))
