"""Niche-leader analysis: top thematic sites and top URLs.

The data comes from the collected SERP snapshot (``SprUrls`` joined with
``UrlsAll``).  ``SprUrls.SearchSystem`` uses **1 = Yandex, 2 = Google**; the
mapping is documented in ``docs/schema.sql`` and ``docs/kap-format.md`` §4.6
and matches the reference project, where every ``SprUrls`` row is
``SearchSystem = 2`` (Google).

Fidelity notes:

* ``top_thematic()`` returns both raw SERP mentions and distinct phrases per
  site, matching the vendor columns «Упоминаний в ТОП» and «Запросов в ТОП».
  The ten-occurrence threshold applies to mentions, as the vendor text says
  sites must be encountered 10 or more times.
* Sites are keyed by ``scheme://host`` exactly as KeyAssort does, not by the
  bare host: the window's URL column shows ``https://play.google.com`` and the
  vendor export ``docs/audit/sources/samples/export.xlsx`` lists
  ``https://www.youtube.com`` and ``http://www.youtube.com`` as two separate
  domains.  The same host over http and https is therefore two rows.  This is
  verified on the reference project: the full top-20 matches the oracle
  screenshot row-for-row, including ``https://sourceforge.net`` 2,062 / 1,393
  (the single ``http://`` row of that host falls below the threshold).
* Hosts are used as stored in ``UrlsAll.host`` (lowercased); there is no
  eTLD+1 normalisation (no extra dependency).  Subdomains therefore count
  separately.
* ``top_urls(..., top_n=N)`` treats ``top_n`` as the SERP depth to consider,
  matching ``top_urls_for_phrase``; the returned list is ordered by the number
  of phrases the URL ranks for.
* ``top_urls_with_phrases()`` is the «ТОП выдачи по группе» view: for every
  URL it returns the phrases that rank for it with decrypted text and SERP
  position, so a UI can mark phrases directly (NIC-04).
* Content scope: ``resolve_group_phrases``/``resolve_cluster_phrases`` freeze
  explicit pane membership, and ``scan_urls`` is the one shared aggregation
  for one or many groups.  It sorts by distinct master hits descending, then
  exact URL ascending; depth is separate from the reference count.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from . import crypto, db
from .db import KapError

__all__ = ["NicheAnalysis", "SEARCH_SYSTEMS"]

#: ``SprUrls.SearchSystems`` values.
SEARCH_SYSTEMS: dict[str, int] = {"yandex": 1, "google": 2}


def _engine_id(engine: str | int) -> int:
    if isinstance(engine, int):
        if engine in (1, 2):
            return engine
    else:
        value = SEARCH_SYSTEMS.get(str(engine).strip().lower())
        if value is not None:
            return value
    raise KapError(f"unknown search engine {engine!r}; expected 'yandex' or 'google'")


def _phrase_join(conn: Any) -> tuple[str, str]:
    """Return ``(FROM, WHERE)`` fragments binding a phrase set to ``SprUrls s``.

    The first bound parameter is the JSON id list, the second the engine.
    A plain ``JOIN json_each`` rescans the whole list for every SERP row: on a
    one-engine project the engine index matches every row, so the cost is
    rows x phrases and a request spins for minutes.  With an index on
    ``id_phrase`` the list drives one index seek per phrase; ``CROSS JOIN``
    pins that order and the unary ``+`` keeps the engine index out of the
    plan.  Without the index the ``IN`` form stays a single pass over a
    materialised list.
    """
    indexed = any(
        re.search(r"\(\s*id_phrase\b", str(row[0] or ""), re.IGNORECASE)
        for row in conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = 'SprUrls'"
        )
    )
    if indexed:
        return (
            "json_each(?) pj CROSS JOIN SprUrls s ON s.id_phrase = pj.value "
            "JOIN UrlsAll u ON u.id = s.id_url",
            "+s.SearchSystem = ?",
        )
    return (
        "SprUrls s JOIN UrlsAll u ON u.id = s.id_url",
        "s.id_phrase IN (SELECT value FROM json_each(?)) AND s.SearchSystem = ?",
    )


class NicheAnalysis:
    """Top thematic sites and top URLs for one ``.kap`` project."""

    def __init__(self, project: Any) -> None:
        self._project = project

    def _connection(self) -> Any:
        return self._project.connection

    def top_thematic(
        self,
        min_occurrences: int = 10,
        limit: int = 100,
        *,
        engine: str | None = None,
        cluster_id: int | None = None,
        group_id: int | None = None,
    ) -> list[tuple[str, int, int]]:
        """Return ``(origin, mentions, phrase_count)`` for frequent sites.

        ``origin`` is the vendor's site key, ``Protocol || '://' || Host``
        (for example ``https://play.google.com``), preserved exactly as stored
        by the original query.  KeyAssort groups by that key, so the same host
        over http and https is two rows; see the module notes.

        Args:
            min_occurrences: Minimum number of SERP mentions (default 10, as
                KeyAssort only shows sites encountered 10 or more times).
                Counts are filtered by ``s.Disabled = 0`` only; phrase
                visibility flags do not participate, matching the original.
            limit: Maximum number of sites; ``0`` or negative means no limit
                (the original window has no LIMIT).
            engine: Optional ``"yandex"`` or ``"google"`` filter.  ``None``
                counts both engines, matching a combined view.
            cluster_id: Optional ``Clusters.Id``; the whole cluster subtree is
                included, matching the left-pane tree.  ``None`` keeps the
                project-wide view.  ``Phrases.Visible`` is not filtered: the
                global query does not filter it either, and clustering only
                assigns visible phrases.
            group_id: Optional right-pane ``ResTable`` group id; its whole
                subtree is included, matching ``UrlTreeKind`` of the original
                ``frmTop``.  When both ``group_id`` and ``cluster_id`` are
                given, ``group_id`` wins.
        """
        conn = self._connection()
        if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
            return []
        params: list[Any] = []
        cte = ""
        scope_join = ""
        scope_where = ""
        if group_id is not None:
            if not db.table_exists(conn, "ResTable"):
                return []
            cte = (
                "WITH RECURSIVE subtree(id) AS ("
                "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
                "  UNION ALL"
                "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
                "  WHERE r.isGroup = 1"
                ") "
            )
            params.append(int(group_id))
            scope_where = (
                " AND EXISTS (SELECT 1 FROM ResTable leaf "
                "JOIN subtree ON subtree.id = leaf.parentID "
                "WHERE leaf.PhraseID = s.id_phrase AND leaf.isGroup = 0)"
            )
        elif cluster_id is not None:
            if not db.table_exists(conn, "Clusters") or not db.table_exists(conn, "Phrases"):
                return []
            cte = (
                "WITH RECURSIVE tree(id) AS ("
                "  SELECT Id FROM Clusters WHERE Id = ?"
                "  UNION ALL"
                "  SELECT c.Id FROM Clusters c JOIN tree t ON c.ParentID = t.id"
                ") "
            )
            params.append(int(cluster_id))
            scope_join = " JOIN Phrases p ON p.Id = s.id_phrase"
            scope_where = " AND p.Cluster IN (SELECT id FROM tree)"
        engine_id = _engine_id(engine) if engine is not None else None
        engine_where = " AND s.SearchSystem = ?" if engine_id is not None else ""
        minimum = max(1, int(min_occurrences))
        key = "u.Protocol || '://' || u.Host"
        # Mirrors the original CreateTreeForAll SQL: the threshold branch feeds
        # site mentions, the phrase branch only adds distinct phrase counts for
        # those sites (the outer SUM(cnt) > 0 drops the phrase-only rows).
        sql = (
            cte
            + "SELECT url, SUM(cnt) AS mentions, SUM(cntTOP) AS phrases FROM ("
            "  SELECT " + key + " AS url, COUNT(*) AS cnt, 0 AS cntTOP"
            "  FROM UrlsAll u JOIN SprUrls s ON s.id_url = u.id" + scope_join +
            "  WHERE s.Disabled = 0 AND u.Protocol != ''" + engine_where + scope_where +
            "  GROUP BY u.Protocol, u.Host HAVING COUNT(*) >= ?"
            "  UNION ALL"
            "  SELECT url, 0, COUNT(*) FROM ("
            "    SELECT MIN(s.id_phrase) AS id, " + key + " AS url, s.id_phrase"
            "    FROM UrlsAll u JOIN SprUrls s ON s.id_url = u.id" + scope_join +
            "    WHERE s.Disabled = 0 AND u.Protocol != ''" + engine_where + scope_where +
            "    GROUP BY u.Protocol, u.Host, s.id_phrase"
            "  ) tt GROUP BY url"
            ") a GROUP BY url HAVING SUM(cnt) > 0 "
            "ORDER BY SUM(cnt) DESC, url"
        )
        if engine_id is not None:
            params.append(engine_id)
        params.append(minimum)
        if engine_id is not None:
            params.append(engine_id)
        if limit and int(limit) > 0:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [
            (str(row["url"]), int(row["mentions"]), int(row["phrases"]))
            for row in conn.execute(sql, params)
        ]

    def resolve_group_phrases(
        self, group_ids: Iterable[int], *, tab_id: int | None = None
    ) -> list[int]:
        """Resolve results groups to distinct master phrase IDs.

        One page may own several right-pane groups.  Membership is frozen
        before any SERP aggregation: the recursive subtrees are unioned and
        ``Phrases.Id`` is deduplicated, so a master present in two groups gets
        one vote.  ``tab_id`` rejects a group from another workspace tab.
        """
        roots = sorted({int(value) for value in group_ids if int(value) > 0})
        if not roots:
            return []
        conn = self._connection()
        if not db.table_exists(conn, "ResTable"):
            return []
        payload = json.dumps(roots)
        tab_where = " AND idTab = ?" if tab_id is not None else ""
        params: list[Any] = [payload]
        if tab_id is not None:
            params.append(int(tab_id))
        found = {
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM ResTable WHERE isGroup = 1 "
                "AND id IN (SELECT value FROM json_each(?))" + tab_where,
                params,
            )
        }
        missing = [value for value in roots if value not in found]
        if missing:
            where = f" in tab {int(tab_id)}" if tab_id is not None else ""
            raise KapError(
                "results group not found" + where + ": "
                + ", ".join(str(value) for value in missing)
            )
        rows = conn.execute(
            "WITH RECURSIVE subtree(id) AS ("
            "  SELECT id FROM ResTable WHERE isGroup = 1 "
            "  AND id IN (SELECT value FROM json_each(?))"
            "  UNION ALL"
            "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
            "  WHERE r.isGroup = 1"
            ") "
            "SELECT DISTINCT leaf.PhraseID FROM ResTable leaf "
            "JOIN subtree ON subtree.id = leaf.parentID "
            "WHERE leaf.isGroup = 0 AND leaf.PhraseID > 0",
            (payload,),
        ).fetchall()
        return sorted({int(row[0]) for row in rows})

    def resolve_cluster_phrases(self, cluster_ids: Iterable[int]) -> list[int]:
        """Resolve left-pane clusters to distinct ``Phrases.Id`` values."""
        roots = sorted({int(value) for value in cluster_ids})
        if not roots:
            return []
        conn = self._connection()
        if not (
            db.table_exists(conn, "Clusters")
            and db.table_exists(conn, "Phrases")
        ):
            return []
        rows = conn.execute(
            "WITH RECURSIVE tree(id) AS ("
            "  SELECT Id FROM Clusters WHERE Id IN (SELECT value FROM json_each(?))"
            "  UNION ALL"
            "  SELECT c.Id FROM Clusters c JOIN tree t ON c.ParentID = t.id"
            ") "
            "SELECT DISTINCT p.Id FROM Phrases p "
            "WHERE p.Cluster IN (SELECT id FROM tree)",
            (json.dumps(roots),),
        ).fetchall()
        return sorted({int(row[0]) for row in rows})

    def scan_urls(
        self,
        phrase_ids: Iterable[int],
        engine: str,
        depth: int | None = None,
    ) -> list[dict[str, Any]]:
        """Aggregate stored SERP over an explicit master-phrase set.

        ``depth`` is the SERP cutoff (``s.npp <= depth``); ``None`` keeps every
        stored position, which is the legacy row-tops behaviour.  Each phrase
        contributes its best position per exact stored URL; URL variants are
        never merged.  Rows sort by distinct phrase hits descending, then exact
        URL ascending; mean position is descriptive only.
        """
        ids = sorted({int(value) for value in phrase_ids if int(value) > 0})
        if not ids:
            return []
        conn = self._connection()
        if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
            return []
        depth_sql = ""
        scope_from, scope_where = _phrase_join(conn)
        params: list[Any] = [json.dumps(ids), _engine_id(engine)]
        if depth is not None:
            depth_sql = " AND s.npp BETWEEN 1 AND ?"
            params.append(max(1, int(depth)))
        rows = conn.execute(
            "SELECT url, COUNT(*) AS phrases, MIN(npp) AS npp, "
            "SUM(hits) AS cnt, SUM(top_hits) AS cnt_top, "
            "AVG(npp) AS avg_position FROM ("
            "  SELECT u.url AS url, s.id_phrase AS phrase_id, "
            "    MIN(s.npp) AS npp, COUNT(*) AS hits, "
            "    SUM(CASE WHEN s.npp <= 10 THEN 1 ELSE 0 END) AS top_hits "
            f"  FROM {scope_from} "
            f"  WHERE {scope_where}" + depth_sql +
            "  AND s.Disabled = 0 AND u.url <> '' "
            "  GROUP BY u.url, s.id_phrase"
            ") GROUP BY url ORDER BY phrases DESC, url",
            params,
        ).fetchall()
        return [
            {
                "url": str(row["url"]),
                "phrases": int(row["phrases"]),
                "npp": int(row["npp"]),
                "cnt": int(row["cnt"]),
                "cnt_top": int(row["cnt_top"] or 0),
                "avg_position": round(float(row["avg_position"]), 2),
            }
            for row in rows
        ]

    def select_reference_candidates(
        self,
        phrase_ids: Iterable[int],
        *,
        engine: str,
        depth: int,
        references_requested: int = 10,
    ) -> list[dict[str, Any]]:
        """Rank candidates for a content pack; depth and N stay separate."""
        requested = int(references_requested)
        if not 5 <= requested <= 15:
            raise KapError("references_requested must be between 5 and 15")
        return self.scan_urls(phrase_ids, engine, int(depth))[:requested]

    def top_urls(
        self, group_id: int, engine: str, top_n: int = 10
    ) -> list[tuple[str, int]]:
        """Return ``(url, phrase_count)`` for a group subtree.

        Only SERP positions ``1..top_n`` are considered.  Phrases are matched
        through their ``ResTable`` leaves so orphan ``SprUrls`` rows do not
        leak into the result.

        Args:
            group_id: ``ResTable`` group id; its whole subtree is included.
            engine: ``"yandex"`` or ``"google"``.
            top_n: SERP depth (default 10).
        """
        phrase_ids = self.resolve_group_phrases([group_id])
        return [
            (row["url"], row["phrases"])
            for row in self.scan_urls(phrase_ids, engine, top_n)
        ]

    def top_urls_for_cluster(
        self, cluster_id: int, engine: str, top_n: int = 10
    ) -> list[tuple[str, int]]:
        """Return ``(url, phrase_count)`` for a cluster subtree.

        Clusters are the left-pane tree (``Clusters`` / ``Phrases.Cluster``),
        not the right-pane ``ResTable`` structure.  The whole subtree is
        included, so a parent cluster also counts its children.

        Args:
            cluster_id: ``Clusters.Id`` (``-1`` is the not-grouped bucket).
            engine: ``"yandex"`` or ``"google"``.
            top_n: SERP depth (default 10).
        """
        phrase_ids = self.resolve_cluster_phrases([cluster_id])
        return [
            (row["url"], row["phrases"])
            for row in self.scan_urls(phrase_ids, engine, top_n)
        ]

    def top_urls_for_phrase(
        self, phrase_id: int, engine: str, top_n: int = 10
    ) -> list[tuple[str, int]]:
        """Return ``(url, position)`` for one phrase, ordered by position.

        Args:
            phrase_id: ``Phrases.Id``.
            engine: ``"yandex"`` or ``"google"``.
            top_n: SERP depth (default 10).
        """
        conn = self._connection()
        if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
            return []
        rows = conn.execute(
            "SELECT u.url AS url, s.npp AS npp FROM SprUrls s "
            "JOIN UrlsAll u ON u.id = s.id_url "
            "WHERE s.id_phrase = ? AND s.SearchSystem = ? AND s.npp BETWEEN 1 AND ? "
            "AND s.Disabled = 0 AND u.url <> '' ORDER BY s.npp LIMIT ?",
            (int(phrase_id), _engine_id(engine), max(1, int(top_n)), max(1, int(top_n))),
        ).fetchall()
        return [(str(row["url"]), int(row["npp"])) for row in rows]

    def top_urls_with_phrases(
        self,
        *,
        group_id: int | None = None,
        cluster_id: int | None = None,
        engine: str = "google",
        top_n: int = 10,
    ) -> list[dict[str, Any]]:
        """Return per-URL phrase details for a results group or cluster subtree.

        Each item is ``{"url": str, "count": int, "phrases": [{"id": int,
        "text": str, "position": int}]}``, ordered by phrase count descending
        and then URL.  ``text`` is decrypted, so the «ТОП выдачи по группе»
        window can mark phrases directly (NIC-04).

        Args:
            group_id: ``ResTable`` group id; its whole subtree is included.
            cluster_id: ``Clusters.Id``; its whole subtree is included.
            engine: ``"yandex"`` or ``"google"`` (default ``"google"``).
            top_n: SERP depth (default 10).

        Raises:
            KapError: If not exactly one of ``group_id`` or ``cluster_id`` is
                given.
        """
        if (group_id is None) == (cluster_id is None):
            raise KapError("pass exactly one of group_id or cluster_id")
        conn = self._connection()
        if not (
            db.table_exists(conn, "SprUrls")
            and db.table_exists(conn, "UrlsAll")
            and db.table_exists(conn, "Phrases")
        ):
            return []
        if group_id is not None:
            phrase_ids = self.resolve_group_phrases([group_id])
        else:
            phrase_ids = self.resolve_cluster_phrases([cluster_id])
        if not phrase_ids:
            return []
        scope_from, scope_where = _phrase_join(conn)
        rows = conn.execute(
            "SELECT u.url AS url, s.id_phrase AS phrase_id, s.npp AS npp, "
            "p.Phrase AS cipher FROM " + scope_from + " "
            "LEFT JOIN Phrases p ON p.Id = s.id_phrase "
            f"WHERE {scope_where} AND s.npp BETWEEN 1 AND ? "
            "AND s.Disabled = 0 AND u.url <> '' "
            "ORDER BY u.url, s.npp, s.id_phrase",
            (
                json.dumps(phrase_ids),
                _engine_id(engine),
                max(1, int(top_n)),
            ),
        ).fetchall()

        by_url: dict[str, dict[int, dict[str, Any]]] = {}
        for row in rows:
            phrase_id = int(row["phrase_id"])
            details = by_url.setdefault(str(row["url"]), {})
            if phrase_id in details:
                continue
            details[phrase_id] = {
                "id": phrase_id,
                "text": crypto.decrypt_cached(str(row["cipher"] or "")),
                "position": int(row["npp"]),
            }
        result = [
            {
                "url": url,
                "count": len(details),
                "phrases": sorted(
                    details.values(), key=lambda item: (item["position"], item["id"])
                ),
            }
            for url, details in by_url.items()
        ]
        result.sort(key=lambda item: (-item["count"], item["url"]))
        return result
