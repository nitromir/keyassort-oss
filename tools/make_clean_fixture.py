"""Add a controlled cleaning block to a KeyAssort ``.kap`` fixture.

The block is designed for the CLN-01..CLN-12 oracle experiments in
``docs/behavior/cleaning.md``: it contains word-form pairs (``услуга`` /
``услуги`` / ``микроуслуга`` / ``услуга под ключ`` in two orders), duplicate
pairs (case, word order, inflection), phrases on the left working set
(``Phrases.Visible=1``) and on the right assigned structure (``ResTable``),
a group name that contains the search token, and a cluster whose name also
contains it.  Every controlled row starts with ``zzq`` so it is easy to find.

Usage::

    PYTHONPATH=src python tools/make_clean_fixture.py \
        D:/Temp/ka-ui-test/fixture-300-res.kap \
        D:/Temp/ka-ui-test/clean-fixture.kap

The source must already contain phrases; the script only appends rows and
never rewrites existing ones.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keyassort import crypto  # noqa: E402

#: ``(group name, [(phrase, volume), ...])`` for the right assigned structure.
RESULT_GROUPS = [
    (
        "zzclean",
        [
            ("zzq купить дом", 100),
            ("zzq дом купить", 50),
            ("zzq купить дома", 20),
            ("zzq Купить Дом", 10),
            ("zzq купить квартиру", 5),
            ("zzq crm for agency", 0),
            ("zzq crm agency", 0),
            ("zzq crm для agency", 0),
            ("zzq услуга под ключ", 0),
            ("zzq под ключ услуга", 0),
            ("zzq услуги для бизнеса", 0),
            ("zzq услуга", 0),
            ("zzq микроуслуга", 0),
            ("zzq old year 2024", 0),
            ("zzq OLD YEAR 2024", 0),
        ],
    ),
    ("zzq group crm", [("zzq inside group crm", 0)]),
]

#: Phrases on the left working set: ``Visible=1``, not in ``ResTable``.
LEFT_PHRASES = [
    ("zzq left купить дом", 100),
    ("zzq left дом купить", 50),
    ("zzq left Купить Дом", 10),
    ("zzq left купить дома", 20),
    ("zzq left услуга под ключ", 0),
    ("zzq left под ключ услуга", 0),
    ("zzq left услуги для бизнеса", 0),
    ("zzq left услуга", 0),
    ("zzq left микроуслуга", 0),
    ("zzq left old year 2024", 0),
    ("zzq left old year 2024", 0),
    ("zzq left crm only", 0),
    ("zzq left маркетинг", 0),
]


def _enc(text: str) -> str:
    return crypto.encrypt(text)


def _next_id(conn: sqlite3.Connection, table: str, column: str) -> int:
    return int(conn.execute(f"SELECT COALESCE(MAX({column}), 0) FROM {table}").fetchone()[0]) + 1


def _add_phrase(conn: sqlite3.Connection, text: str, volume: float, *, visible: int, cluster: int) -> int:
    phrase_id = _next_id(conn, "Phrases", "Id")
    sort_order = int(conn.execute("SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases").fetchone()[0]) + 1
    conn.execute(
        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled, "
        "idTab, SortOrder) VALUES (?, ?, ?, ?, 0, -1, 0, 1, ?)",
        (phrase_id, _enc(text), cluster, visible, sort_order),
    )
    conn.execute(
        "INSERT INTO ParValueImp (ID, Phrase, P_N1) VALUES (?, ?, ?)",
        (phrase_id, _enc(text), float(volume)),
    )
    return phrase_id


def _add_result_group(conn: sqlite3.Connection, name: str, parent_id: int = 0) -> int:
    sort_order = int(
        conn.execute(
            "SELECT COALESCE(MAX(SortOrder), 0) FROM ResTable WHERE isGroup = 1 AND parentID = ?",
            (parent_id,),
        ).fetchone()[0]
    ) + 1
    cursor = conn.execute(
        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
        "Disabled, SortOrder, idUrlSite, idTab, Comment) "
        "VALUES (?, 1, ?, ?, 0, -1, 0, ?, -1, 2, '')",
        (parent_id, _enc(name), _enc(name), sort_order),
    )
    return int(cursor.lastrowid or 0)


def _add_leaf(conn: sqlite3.Connection, group_id: int, phrase_id: int, text: str) -> None:
    sort_order = int(
        conn.execute(
            "SELECT COALESCE(MAX(SortOrder), 0) FROM ResTable WHERE isGroup = 0 AND parentID = ?",
            (group_id,),
        ).fetchone()[0]
    ) + 1
    conn.execute(
        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
        "Disabled, SortOrder, idUrlSite, idTab, Comment) "
        "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, 2, '')",
        (group_id, _enc(text), phrase_id, sort_order),
    )


def build(source: Path, target: Path) -> dict[str, int]:
    target.write_bytes(source.read_bytes())
    conn = sqlite3.connect(target)
    try:
        conn.execute("BEGIN")
        for group_name, phrases in RESULT_GROUPS:
            group_id = _add_result_group(conn, group_name)
            for text, volume in phrases:
                phrase_id = _add_phrase(conn, text, volume, visible=0, cluster=-1)
                _add_leaf(conn, group_id, phrase_id, text)

        cluster_id = _next_id(conn, "Clusters", "Id")
        sort_order = int(conn.execute("SELECT COALESCE(MAX(SortOrder), 0) FROM Clusters").fetchone()[0]) + 1
        conn.execute(
            "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, Disabled, "
            "idUrlSite, idTab, StrongClustering, SortOrder) "
            "VALUES (?, 0, ?, 1, -1, 0, 0, -1, 1, 0, ?)",
            (cluster_id, _enc("zzq cluster crm"), sort_order),
        )
        for index, (text, volume) in enumerate(LEFT_PHRASES):
            cluster = cluster_id if index == 0 else -1
            _add_phrase(conn, text, volume, visible=1, cluster=cluster)
        conn.commit()
        return {
            "phrases": conn.execute("SELECT count(*) FROM Phrases").fetchone()[0],
            "visible": conn.execute("SELECT count(*) FROM Phrases WHERE Visible = 1").fetchone()[0],
            "res_leaves": conn.execute("SELECT count(*) FROM ResTable WHERE isGroup = 0").fetchone()[0],
            "res_groups": conn.execute("SELECT count(*) FROM ResTable WHERE isGroup = 1").fetchone()[0],
            "clusters": conn.execute("SELECT count(*) FROM Clusters").fetchone()[0],
        }
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    if not args.source.is_file():
        print(f"missing source: {args.source}", file=sys.stderr)
        return 2
    print(f"wrote {args.target} {build(args.source, args.target)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
