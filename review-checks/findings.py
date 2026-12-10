import json
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5/")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
sc = st.get("selfCheck") or {}
print("result:", sc.get("result"))
print("phases:", sc.get("phases"), "| duration:", sc.get("durationMs"))
for i, issue in enumerate(sc.get("issues") or []):
    print(f"{i+1}. {issue[:300]}")
det = (sc.get("deterministic") or {})
print("deterministic ok:", det.get("ok"))
for i, issue in enumerate((det.get("issues") or [])[:10]):
    print("  D:", str(issue)[:200])
