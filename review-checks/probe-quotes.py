import sys,unicodedata
from pathlib import Path
sys.path.insert(0,"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from keyassort.content_authoring import _markdown_free
text=Path(sys.argv[1]).read_text(encoding="utf-8")
folded,pos=_markdown_free(text)
for q in sys.argv[2:]:
    cand=_markdown_free(q)[0].lstrip()
    print(folded.find(cand), repr(cand[:70]))