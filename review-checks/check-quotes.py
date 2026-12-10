import sys, unicodedata, re
from pathlib import Path
q = [
 "Now a part of Squarespace, Acuity Scheduling is the appointment scheduling app to choose when you aren't tech-savvy but still need to customize your booking process to a fine degree.",
 "You can choose to let clients reschedule or cancel their appointments—or not—and change the interval for start times of appointments, which is by default every 15 minutes.",
 "I found Acuity's blend of flexibility and ease of use truly impressive.",
 "Paid plans from $16/month for 1 bookable calendar and standard features",
]
def norm(v):
    v = unicodedata.normalize("NFKD", v)
    v = v.replace("\u2019","'").replace("\u2018","'").replace("\u201c",'"').replace("\u201d",'"')
    v = v.replace("\u2014","-").replace("\u2013","-").replace("\u00a0"," ")
    return re.sub(r"\s+", " ", v).strip().casefold()
root = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/review-checks/real-base-e2e/r3/real-base.kap.content/sources")
for src in sorted(root.glob("*/clean.md")):
    text = src.read_text(encoding="utf-8")
    folded = norm(text)
    hits = [i for i, item in enumerate(q) if norm(item) in folded]
    print(src.parent.name, "len", len(text), "hits", hits)
