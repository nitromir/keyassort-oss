"""Integrity checks for ``.kap`` projects.

``validate()`` on :class:`keyassort.kap.KapProject` delegates here.  The checks
mirror the metrics used by the reference maintenance scripts plus the
KeyAssort row invariants documented in ``docs/architecture.md``.

Structural problems (corruption, broken references) make the report
``ok = False``.  Cosmetic deviations (for example a user-set ``BackColor``)
are reported as warnings so that real projects written by KeyAssort itself do
not fail validation.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

__all__ = ["validate_database"]

_MAX_LISTED = 100


def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


def _count(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> int:
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row is not None else 0


def validate_database(conn: sqlite3.Connection, path: str | None = None) -> dict[str, Any]:
    """Run integrity and invariant checks against an open project database.

    Args:
        conn: Connection to the ``.kap`` database.
        path: Optional project path, echoed in the report.

    Returns:
        A report dictionary with ``ok``, ``problems``, ``warnings``,
        ``counts``, ``integrity_check``, ``foreign_key_check``,
        ``dangling_parents``, ``invalid_phrase_ids`` and ``empty_groups``.
    """
    report: dict[str, Any] = {
        "ok": False,
        "path": path,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "integrity_check": "",
        "foreign_key_check": [],
        "dangling_parents": 0,
        "dangling_clusters": 0,
        "invalid_phrase_ids": 0,
        "empty_groups": 0,
        "counts": {},
        "invariants": {},
        "problems": [],
        "warnings": [],
        "dangling_parent_ids": [],
        "dangling_cluster_ids": [],
        "empty_group_ids": [],
    }
    problems: list[str] = report["problems"]
    warnings: list[str] = report["warnings"]

    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        report["integrity_check"] = str(integrity[0]) if integrity else "unknown"
    except sqlite3.Error as exc:
        report["integrity_check"] = f"error: {exc}"
    if report["integrity_check"] != "ok":
        problems.append(f"integrity_check: {report['integrity_check']}")

    try:
        fk_rows = _rows(conn, "PRAGMA foreign_key_check")
    except sqlite3.Error as exc:
        fk_rows = []
        problems.append(f"foreign_key_check failed: {exc}")
    report["foreign_key_check"] = [dict(row) for row in fk_rows]
    if fk_rows:
        problems.append(f"foreign_key_check: {len(fk_rows)} violation(s)")

    counts = report["counts"]
    counts["groups"] = _count(conn, "SELECT count(*) FROM ResTable WHERE isGroup = 1")
    counts["phrases"] = _count(conn, "SELECT count(*) FROM ResTable WHERE isGroup = 0")
    counts["clusters"] = _count(conn, "SELECT count(*) FROM Clusters")
    counts["phrases_table"] = _count(conn, "SELECT count(*) FROM Phrases")
    counts["par_value_imp"] = _count(conn, "SELECT count(*) FROM ParValueImp")
    counts["urls"] = _count(conn, "SELECT count(*) FROM UrlsAll") if _has_table(conn, "UrlsAll") else 0

    dangling_groups = _rows(
        conn,
        "SELECT r.id, r.parentID FROM ResTable r WHERE r.parentID <> 0 AND NOT EXISTS ("
        "SELECT 1 FROM ResTable p WHERE p.id = r.parentID AND p.isGroup = 1)",
    )
    dangling_clusters = _rows(
        conn,
        "SELECT c.Id, c.ParentID FROM Clusters c WHERE c.ParentID <> 0 AND NOT EXISTS ("
        "SELECT 1 FROM Clusters p WHERE p.Id = c.ParentID)",
    )
    report["dangling_parents"] = len(dangling_groups) + len(dangling_clusters)
    report["dangling_parent_ids"] = [int(row[0]) for row in dangling_groups[: _MAX_LISTED]]
    report["dangling_cluster_ids"] = [int(row[0]) for row in dangling_clusters[: _MAX_LISTED]]
    if report["dangling_parents"]:
        problems.append(f"dangling parents: {report['dangling_parents']}")

    report["invalid_phrase_ids"] = _count(
        conn,
        "SELECT count(*) FROM ResTable r WHERE r.isGroup = 0 AND ("
        "r.PhraseID IS NULL OR r.PhraseID <= 0 OR NOT EXISTS ("
        "SELECT 1 FROM Phrases p WHERE p.Id = r.PhraseID))",
    )
    if report["invalid_phrase_ids"]:
        problems.append(f"invalid PhraseID: {report['invalid_phrase_ids']}")

    report["dangling_clusters"] = _count(
        conn,
        "SELECT count(*) FROM Phrases p WHERE p.Cluster <> -1 AND NOT EXISTS ("
        "SELECT 1 FROM Clusters c WHERE c.Id = p.Cluster)",
    )
    if report["dangling_clusters"]:
        problems.append(f"Phrases.Cluster references a missing cluster: {report['dangling_clusters']}")

    empty_rows = _rows(
        conn,
        "SELECT g.id FROM ResTable g WHERE g.isGroup = 1 AND NOT EXISTS ("
        "SELECT 1 FROM ResTable c WHERE c.parentID = g.id)",
    )
    report["empty_groups"] = len(empty_rows)
    report["empty_group_ids"] = [int(row[0]) for row in empty_rows[: _MAX_LISTED]]
    if empty_rows:
        warnings.append(f"empty groups: {len(empty_rows)}")

    invariants: dict[str, Any] = {
        "results_idtab_not_2": _count(conn, "SELECT count(*) FROM ResTable WHERE idTab <> 2"),
        "clusters_idtab_not_1": _count(conn, "SELECT count(*) FROM Clusters WHERE idTab <> 1"),
        "back_color_not_minus_one": _count(
            conn, "SELECT count(*) FROM ResTable WHERE BackColor <> -1"
        ),
        "disabled_not_zero": _count(conn, "SELECT count(*) FROM ResTable WHERE Disabled <> 0"),
        "idurlsite_not_minus_one": _count(
            conn, "SELECT count(*) FROM ResTable WHERE idUrlSite <> -1"
        ),
        "group_sort_order_below_one": _count(
            conn, "SELECT count(*) FROM ResTable WHERE isGroup = 1 AND SortOrder < 1"
        ),
        "phrase_sort_order_negative": _count(
            conn, "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND SortOrder < 0"
        ),
        "group_rows_with_phrase_id": _count(
            conn, "SELECT count(*) FROM ResTable WHERE isGroup = 1 AND PhraseID <> 0"
        ),
        "phrase_visible_mismatch": _count(
            conn,
            "SELECT count(*) FROM Phrases p WHERE ("
            "p.Id IN (SELECT PhraseID FROM ResTable WHERE isGroup = 0) AND p.Visible <> 0) "
            "OR (p.Id NOT IN (SELECT PhraseID FROM ResTable WHERE isGroup = 0) AND p.Visible <> 1)",
        ),
    }
    invariants["ok"] = not any(value for key, value in invariants.items() if key != "ok")
    report["invariants"] = invariants
    for key, value in invariants.items():
        if key != "ok" and value:
            warnings.append(f"invariant {key}: {value}")

    orphan_phrases = _count(
        conn,
        "SELECT count(*) FROM Phrases p WHERE NOT EXISTS ("
        "SELECT 1 FROM ResTable r WHERE r.PhraseID = p.Id)",
    )
    counts["orphan_phrases"] = orphan_phrases
    if orphan_phrases:
        warnings.append(f"phrases not referenced by ResTable: {orphan_phrases}")

    missing_meta = _count(
        conn,
        "SELECT count(*) FROM Phrases p WHERE NOT EXISTS ("
        "SELECT 1 FROM ParValueImp v WHERE v.ID = p.Id)",
    )
    counts["phrases_without_metadata"] = missing_meta
    if missing_meta:
        warnings.append(f"phrases without ParValueImp row: {missing_meta}")

    orphan_meta = _count(
        conn,
        "SELECT count(*) FROM ParValueImp v WHERE NOT EXISTS ("
        "SELECT 1 FROM Phrases p WHERE p.Id = v.ID)",
    )
    counts["metadata_without_phrase"] = orphan_meta
    if orphan_meta:
        warnings.append(f"ParValueImp rows without Phrases row: {orphan_meta}")

    report["ok"] = not problems
    return report


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1", (name,)
    ).fetchone()
    return row is not None
