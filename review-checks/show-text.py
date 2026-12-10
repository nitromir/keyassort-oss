import json, re
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
draft = st.get("draft") or ""
print("chars:", len(draft))
for m in re.finditer(r"[^`\n]{0,120}the tool can[^`\n]{0,160}", draft, re.I):
    print("MATCH:", m.group().strip()[:280])
print("--- first 1200 ---")
print(draft[:1200])
