import json, sys
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from pathlib import Path
run = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r5")
st = json.loads((run / "real-base.kap.content/authoring/a0376cf7f7f6421993b4454ab2967953.json").read_text(encoding="utf-8"))
print("confirmed product facts sample:")
for item in (st.get("evidence") or []):
    if item.get("claimType") == "product_fact" or item.get("declaredClaimType") == "product_fact":
        print("  ", item.get("evidenceId"), item.get("claimType"), item.get("demotionReason"))
print("total product_fact-declared:", sum(1 for i in (st.get("evidence") or []) if i.get("declaredClaimType") == "product_fact"))
print("brief mentions own product:", "our product" in (st.get("briefText") or "").lower())
print("page:", st.get("pageId"))
