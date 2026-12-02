"""Build a small, valid KeyAssort ``.kap`` fixture from a reference project.

The full 51 MB project makes oracle experiments and tests slow.  This tool
copies the schema and settings, keeps a controlled subset of phrases with their
SERP rows, removes the rest and resets the clustering state.  The result is a
normal SQLite project with the same schema; KeyAssort can open it.

Usage::

    python tools/make_fixture.py base.kap fixture.kap --phrases 300
    python tools/make_fixture.py base.kap fixture.kap --phrases 300 --keep-results

The selection prefers ``Phrases.Visible=1`` (the left-pane working set) and
fills the rest from clustered phrases so the fixture still has URL overlap.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

TABLES_BY_PHRASE = (
    ("ParValueImp", "ID"),
    ("SprUrls", "id_phrase"),
    ("PhrasesWordstat", "Id"),
    ("Positions", "PhraseId"),
    ("RelevantURL", "PhraseId"),
    ("PhraseYandexIds", "PhraseId"),
)


def _select_phrases(conn: sqlite3.Connection, limit: int, keep_results: bool = False) -> list[int]:
    visible = [
        int(row[0])
        for row in conn.execute(
            "SELECT DISTINCT p.Id FROM Phrases p JOIN SprUrls s ON s.id_phrase = p.Id "
            "WHERE p.Visible = 1 ORDER BY p.Id"
        )
    ]
    assigned = [
        int(row[0])
        for row in conn.execute(
            "SELECT DISTINCT p.Id FROM Phrases p JOIN SprUrls s ON s.id_phrase = p.Id "
            "JOIN ResTable r ON r.PhraseID = p.Id AND r.isGroup = 0 "
            "WHERE p.Visible = 0 ORDER BY p.Id"
        )
    ]
    clustered = [
        int(row[0])
        for row in conn.execute(
            "SELECT DISTINCT p.Id FROM Phrases p JOIN SprUrls s ON s.id_phrase = p.Id "
            "WHERE p.Visible = 0 AND p.Cluster <> -1 ORDER BY p.Id"
        )
    ]
    sources = (visible, assigned, clustered) if keep_results else (visible, clustered)
    selected: list[int] = []
    seen: set[int] = set()
    quotas = [limit]
    if keep_results:
        quotas = [max(1, limit // 2), limit - max(1, limit // 2), limit]
    for source, quota in zip(sources, quotas):
        taken = 0
        for phrase_id in source:
            if phrase_id in seen:
                continue
            selected.append(phrase_id)
            seen.add(phrase_id)
            taken += 1
            if len(selected) >= limit:
                return selected
            if taken >= quota:
                break
    for source in sources:
        for phrase_id in source:
            if phrase_id in seen:
                continue
            selected.append(phrase_id)
            seen.add(phrase_id)
            if len(selected) >= limit:
                return selected
    return selected


def build(source: Path, target: Path, limit: int, keep_results: bool) -> dict[str, int]:
    shutil.copy2(source, target)
    conn = sqlite3.connect(target)
    try:
        selected = _select_phrases(conn, limit, keep_results)
        if not selected:
            raise SystemExit("no phrases with SERP rows found")
        marks = ",".join("?" * len(selected))
        conn.execute("BEGIN")
        for table, column in TABLES_BY_PHRASE:
            conn.execute(f"DELETE FROM {table} WHERE {column} NOT IN ({marks})", selected)
        conn.execute(f"DELETE FROM Phrases WHERE Id NOT IN ({marks})", selected)
        if not keep_results:
            conn.execute("DELETE FROM ResTable")
        else:
            conn.execute("DELETE FROM ResTable WHERE isGroup = 0 AND PhraseID NOT IN (%s)" % marks, selected)
            conn.execute(
                "DELETE FROM ResTable WHERE isGroup = 1 AND id NOT IN "
                "(SELECT DISTINCT parentID FROM ResTable WHERE isGroup = 0)"
            )
        conn.execute("DELETE FROM Clusters WHERE Id <> -1")
        conn.execute("UPDATE Clusters SET Visible = 1 WHERE Id = -1")
        if keep_results:
            conn.execute(
                "UPDATE Phrases SET Cluster = -1, Visible = CASE WHEN Id IN "
                "(SELECT PhraseID FROM ResTable WHERE isGroup = 0) THEN 0 ELSE 1 END"
            )
        else:
            conn.execute("UPDATE Phrases SET Cluster = -1, Visible = 1")
        conn.execute("DELETE FROM ListUrls WHERE id_url NOT IN (SELECT id_url FROM SprUrls)")
        conn.execute("DELETE FROM UrlsAll WHERE id NOT IN (SELECT id_url FROM SprUrls)")
        conn.commit()
        conn.execute("VACUUM")
        counts = {
            "phrases": conn.execute("SELECT count(*) FROM Phrases").fetchone()[0],
            "serp_rows": conn.execute("SELECT count(*) FROM SprUrls").fetchone()[0],
            "urls": conn.execute("SELECT count(*) FROM UrlsAll").fetchone()[0],
            "clusters": conn.execute("SELECT count(*) FROM Clusters").fetchone()[0],
            "res_rows": conn.execute("SELECT count(*) FROM ResTable").fetchone()[0],
        }
        return counts
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--phrases", type=int, default=300)
    parser.add_argument("--keep-results", action="store_true")
    args = parser.parse_args()
    if not args.source.is_file():
        print(f"missing source: {args.source}", file=sys.stderr)
        return 2
    counts = build(args.source, args.target, max(1, args.phrases), args.keep_results)
    print(f"wrote {args.target} {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
