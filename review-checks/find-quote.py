import json,re,sys,unicodedata
from pathlib import Path
quote=sys.argv[1]
def norm(v):
    v=unicodedata.normalize("NFKC",v)
    v=v.replace("\u2019","'").replace("\u2018","'").replace("\u2014","-").replace("\u2013","-").replace("\u00a0"," ")
    return re.sub(r"\s+"," ",v).strip().casefold()
root=Path(sys.argv[2])
n=norm(quote)
for src in sorted(root.glob("*/clean.md")):
    t=norm(src.read_text(encoding="utf-8"))
    i=t.find(n)
    print(src.parent.name,"found",i)