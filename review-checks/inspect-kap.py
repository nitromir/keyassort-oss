import sys
from pathlib import Path
ROOT = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss")
sys.path.insert(0, str(ROOT / "src"))
from keyassort.kap import KapProject
from keyassort.content import ContentService
src = Path(r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/vikna-apk/docs/keyword-research/bozzone.kap")
with KapProject(src, readonly=True) as project:
    nodes = {n.name: n for n in project.tree("results")}
    eng = nodes["АНГЛИЙСКИЙ"]
    wanted = {"agency crm", "appointment scheduling software", "ats software"}
    for node in eng.children or []:
        if node.name not in wanted:
            continue
        rows = project.connection.execute(
            "select count(*) from ResTable where parentID=? and isGroup=0", (node.id,)
        ).fetchone()[0]
        urls = project.connection.execute(
            "select count(distinct s.id_url) from ResTable r join SprUrls s on s.id_phrase=r.PhraseID where r.parentID=? and r.isGroup=0",
            (node.id,),
        ).fetchone()[0]
        print(node.id, repr(node.name), "phrases", rows, "urls", urls)
        for (p,) in project.connection.execute(
            "select Phrase from ResTable where parentID=? and isGroup=0 order by SortOrder limit 6", (node.id,)
        ):
            print("    ", p)
