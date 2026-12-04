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
"""

from __future__ import annotations

from typing import Any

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

        ``origin`` is the vendor's site key, ``scheme://host`` (for example
        ``https://play.google.com``).  KeyAssort groups by that key, so the
        same host over http and https is two rows; see the module notes.

        Args:
            min_occurrences: Minimum number of SERP mentions (default 10, as
                KeyAssort only shows sites encountered 10 or more times).
            limit: Maximum number of sites; ``0`` or negative means no limit.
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
        joins = ["JOIN UrlsAll u ON u.id = s.id_url"]
        where = ["s.Disabled = 0", "u.host <> ''", "instr(u.url, '://') > 0"]
        params: list[Any] = []
        cte = ""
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
            where.append(
                "EXISTS (SELECT 1 FROM ResTable leaf "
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
            joins.append("JOIN Phrases p ON p.Id = s.id_phrase")
            where.append("p.Cluster IN (SELECT id FROM tree)")
        if engine is not None:
            where.append("s.SearchSystem = ?")
            params.append(_engine_id(engine))
        sql = (
            cte
            + "SELECT lower(substr(u.url, 1, instr(u.url, '://') + 2)) || lower(u.host) "
            "AS origin, count(*) AS mentions, "
            "count(DISTINCT s.id_phrase) AS phrases FROM SprUrls s "
            + " ".join(joins)
            + f" WHERE {' AND '.join(where)} "
            "GROUP BY origin HAVING mentions >= ? "
            "ORDER BY mentions DESC, origin"
        )
        params.append(max(1, int(min_occurrences)))
        if limit and int(limit) > 0:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [
            (str(row["origin"]), int(row["mentions"]), int(row["phrases"]))
            for row in conn.execute(sql, params)
        ]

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
        conn = self._connection()
        if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
            return []
        rows = conn.execute(
            "WITH RECURSIVE subtree(id) AS ("
            "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
            "  UNION ALL"
            "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
            "  WHERE r.isGroup = 1"
            ") "
            "SELECT u.url AS url, count(DISTINCT s.id_phrase) AS n FROM SprUrls s "
            "JOIN UrlsAll u ON u.id = s.id_url "
            "JOIN ResTable leaf ON leaf.PhraseID = s.id_phrase AND leaf.isGroup = 0 "
            "JOIN subtree ON subtree.id = leaf.parentID "
            "WHERE s.SearchSystem = ? AND s.npp BETWEEN 1 AND ? "
            "AND s.Disabled = 0 AND u.url <> '' "
            "GROUP BY u.url ORDER BY n DESC, u.url",
            (int(group_id), _engine_id(engine), max(1, int(top_n))),
        ).fetchall()
        return [(str(row["url"]), int(row["n"])) for row in rows]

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
        conn = self._connection()
        if not (
            db.table_exists(conn, "SprUrls")
            and db.table_exists(conn, "UrlsAll")
            and db.table_exists(conn, "Clusters")
            and db.table_exists(conn, "Phrases")
        ):
            return []
        rows = conn.execute(
            "WITH RECURSIVE tree(id) AS ("
            "  SELECT Id FROM Clusters WHERE Id = ?"
            "  UNION ALL"
            "  SELECT c.Id FROM Clusters c JOIN tree t ON c.ParentID = t.id"
            ") "
            "SELECT u.url AS url, count(DISTINCT s.id_phrase) AS n FROM SprUrls s "
            "JOIN UrlsAll u ON u.id = s.id_url "
            "JOIN Phrases p ON p.Id = s.id_phrase "
            "WHERE p.Cluster IN (SELECT id FROM tree) "
            "AND s.SearchSystem = ? AND s.npp BETWEEN 1 AND ? "
            "AND s.Disabled = 0 AND u.url <> '' "
            "GROUP BY u.url ORDER BY n DESC, u.url",
            (int(cluster_id), _engine_id(engine), max(1, int(top_n))),
        ).fetchall()
        return [(str(row["url"]), int(row["n"])) for row in rows]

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
            if not db.table_exists(conn, "ResTable"):
                return []
            rows = conn.execute(
                "WITH RECURSIVE subtree(id) AS ("
                "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
                "  UNION ALL"
                "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
                "  WHERE r.isGroup = 1"
                ") "
                "SELECT u.url AS url, s.id_phrase AS phrase_id, s.npp AS npp, "
                "p.Phrase AS cipher FROM SprUrls s "
                "JOIN UrlsAll u ON u.id = s.id_url "
                "JOIN ResTable leaf ON leaf.PhraseID = s.id_phrase AND leaf.isGroup = 0 "
                "JOIN subtree ON subtree.id = leaf.parentID "
                "LEFT JOIN Phrases p ON p.Id = s.id_phrase "
                "WHERE s.SearchSystem = ? AND s.npp BETWEEN 1 AND ? "
                "AND s.Disabled = 0 AND u.url <> '' "
                "ORDER BY u.url, s.npp, s.id_phrase",
                (int(group_id), _engine_id(engine), max(1, int(top_n))),
            ).fetchall()
        else:
            if not db.table_exists(conn, "Clusters"):
                return []
            rows = conn.execute(
                "WITH RECURSIVE tree(id) AS ("
                "  SELECT Id FROM Clusters WHERE Id = ?"
                "  UNION ALL"
                "  SELECT c.Id FROM Clusters c JOIN tree t ON c.ParentID = t.id"
                ") "
                "SELECT u.url AS url, s.id_phrase AS phrase_id, s.npp AS npp, "
                "p.Phrase AS cipher FROM SprUrls s "
                "JOIN UrlsAll u ON u.id = s.id_url "
                "JOIN Phrases p ON p.Id = s.id_phrase "
                "WHERE p.Cluster IN (SELECT id FROM tree) "
                "AND s.SearchSystem = ? AND s.npp BETWEEN 1 AND ? "
                "AND s.Disabled = 0 AND u.url <> '' "
                "ORDER BY u.url, s.npp, s.id_phrase",
                (int(cluster_id), _engine_id(engine), max(1, int(top_n))),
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
