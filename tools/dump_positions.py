"""Dump position-related tables of a ``.kap`` project as JSON.

Usage::

    PYTHONPATH=src python tools/dump_positions.py project.kap out.json

Used to diff the oracle project before and after an import/check experiment.
"""

from __future__ import annotations

import json
import sys

from keyassort.kap import KapProject


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    with KapProject(sys.argv[1], readonly=True) as project:
        conn = project.connection

        def rows(sql: str) -> list[list[object]]:
            return [list(row) for row in conn.execute(sql)]

        dump = {
            "columns": rows(
                "SELECT NameIn, ParsingType, URL, Subdomain, TOP, GoogleDomain, "
                "RegionId, Language, Device, AdvancedColumnMode, UrlMatchMode "
                "FROM PositionColumnsSettings ORDER BY NameIn"
            ),
            "positions": rows(
                "SELECT PhraseId, NameIn, Date, Value, SearchSystems, URLID "
                "FROM Positions ORDER BY PhraseId, NameIn, Date, id"
            ),
            "relevant": rows(
                "SELECT PhraseId, NameIn, SearchSystems, URLID, Nps "
                "FROM RelevantURL ORDER BY PhraseId, NameIn, id"
            ),
            "targets": rows(
                "SELECT Id, TargetURLId, idUrlRelevantPage_Y, idUrlRelevantPage_G "
                "FROM Phrases WHERE TargetURLId > 0 OR idUrlRelevantPage_Y > 0 "
                "OR idUrlRelevantPage_G > 0 ORDER BY Id"
            ),
            "volumes": rows(
                "SELECT ID, P_N1, P_N2, P_N3, P_N4 FROM ParValueImp "
                "WHERE P_N1 IS NOT NULL AND P_N1 <> '' ORDER BY ID"
            ),
            "counts": rows(
                "SELECT (SELECT count(*) FROM UrlsAll), "
                "(SELECT count(*) FROM Positions), "
                "(SELECT count(*) FROM PositionColumnsSettings)"
            ),
        }
    with open(sys.argv[2], "w", encoding="utf-8") as handle:
        json.dump(dump, handle, ensure_ascii=False, indent=1)
    print(
        f"columns={len(dump['columns'])} positions={len(dump['positions'])} "
        f"relevant={len(dump['relevant'])} -> {sys.argv[2]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
