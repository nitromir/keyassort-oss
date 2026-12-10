import sys
from pathlib import Path
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from keyassort.content_authoring import _markdown_free
root=Path(sys.argv[1])
pages={}
for src in sorted(root.glob("*/clean.md")):
    pages[src.parent.name]=_markdown_free(src.read_text(encoding="utf-8"))[0]
for q in sys.argv[2:]:
    cand=_markdown_free(q)[0].lstrip()
    hits=[k for k,t in pages.items() if cand and cand in t]
    print(hits, repr(cand[:60]))