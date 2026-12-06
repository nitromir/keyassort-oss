"""High level read/write API for KeyAssort ``.kap`` projects.

``KapProject`` is the single entry point used by the CLI and the web UI.  It
implements the contract from ``docs/architecture.md``:

* reading the results tree (``ResTable``) and the cluster tree (``Clusters``);
* reading phrases together with their ``ParValueImp`` metadata;
* creating, renaming, moving and deleting groups and phrases;
* CSV/XLSX import and export;
* language detection, language grouping and mixed-language splitting;
* integrity validation and vacuuming.

Safety model:

* every write runs inside a transaction and is rolled back on error;
* destructive operations (delete, split, language grouping, vacuum) first
  create a ``<kap>.bak-<timestamp>`` copy of the project;
* a project opened with ``readonly=True`` refuses all writes.

Invariants preserved on write (see ``docs/architecture.md``):

* group ``SortOrder`` is 1-based and contiguous within a parent;
* phrase ``SortOrder`` is 0-based and contiguous within a group;
* ``PhraseID`` always points at a real ``Phrases`` row;
* ``ResTable.idTab`` is ``2``, ``BackColor`` is ``-1``, ``Disabled`` is ``0``
  and ``idUrlSite`` is ``-1``.
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence
from urllib.parse import urlsplit

from . import crypto, db, exporter, importer, languages, project_seed
from .db import (
    CLUSTER_TAB,
    CLUSTER_TAB_ID,
    RESULT_TAB,
    RESULT_TAB_ID,
    KapDatabaseError,
    KapError,
    transaction,
)
from .models import Cluster, Group, Phrase, ProjectInfo
from .validate import validate_database

__all__ = [
    "KapProject",
    "KapError",
    "KapDatabaseError",
    "TAB_TYPE_CLUSTERS",
    "TAB_TYPE_RESULTS",
]

_RESULT_GROUP_SQL = (
    "SELECT id, parentID, NameGroup, Phrase, PhraseID, SortOrder, BackColor, Disabled, "
    "Comment, idTab FROM ResTable WHERE isGroup = 1"
)
_RESULT_GROUP_ORDER = " ORDER BY parentID, SortOrder, id"
_CLUSTER_GROUP_SQL = (
    "SELECT Id AS id, ParentID AS parentID, Name AS NameGroup, SortOrder, Visible, "
    "StrongClustering, BackColor, Disabled, idTab FROM Clusters"
)
_CLUSTER_GROUP_ORDER = " ORDER BY ParentID, SortOrder, Id"
#: ``Tabs.TypeTab`` value of the clusters (left) pane.
#: ``docs/dotnet-api.md`` decompiles the enum as ``LeftTab = 0``,
#: ``RightTab = 1``.  Do not confuse this with ``idTab``: ``idTab`` is a
#: ``Tabs.id`` row reference (1 and 2 in the reference project), not the kind.
TAB_TYPE_CLUSTERS = 0
#: ``Tabs.TypeTab`` value of the results (right) pane.
TAB_TYPE_RESULTS = 1
_PARAM_PREFIX = "P_"
#: Cached-read sentinel; ``None`` is a valid cached value.
_CACHE_MISS = object()
#: Maximum number of ``IN (?)`` parameters used for one FTS-assisted query.
#: SQLite's default ``SQLITE_MAX_VARIABLE_NUMBER`` is 32766; staying at 5000
#: keeps the ephemeral IN index small and bounds the chunked fallback.
_FTS_INLINE_LIMIT = 5000
#: Suffix of the plaintext search sidecar next to the ``.kap`` file.
_FTS_SUFFIX = ".fts"
#: Разрешённые имена параметров импорта: ``P_S1..P_S10`` / ``P_N1..P_N10``.
_IMPORT_PARAM_RE = re.compile(r"^P_([SN])(\d{1,2})$")
#: Значение «пусто» в ParValueImp: дата, которую оракул пишет по умолчанию.
_PARAM_EMPTY_DATE = "1900-01-01 00:00:00"


@dataclass(slots=True)
class _GroupNode:
    """Mutable tree node used while assembling :meth:`KapProject.tree`."""

    group: Group
    children: list["_GroupNode"]


class KapProject:
    """Read/write access to a KeyAssort ``.kap`` project.

    Args:
        path: Path to the ``.kap`` file.
        readonly: Open the database with ``mode=ro`` and reject writes.

    Raises:
        KapDatabaseError: If the file is missing or is not a ``.kap`` project.

    Example:
        >>> with KapProject("project.kap") as project:  # doctest: +SKIP
        ...     for group in project.tree():
        ...         print(group.name, group.phrase_count)
    """

    @classmethod
    def create(
        cls,
        path: str | os.PathLike[str],
        *,
        overwrite: bool = False,
    ) -> "KapProject":
        """Create a new vendor-compatible ``.kap`` project and open it.

        The database is built from the full vendor schema (21 tables,
        16 non-auto indexes) plus the seed rows a freshly created KeyAssort
        project contains (``oracle-empty.kap``): ``Properties`` (24 rows,
        ``CntTOP=10``), ``ColumnsSettings`` (7), ``ColumnsSettingsByTabs``
        (7 × 2 tabs), two ``Tabs`` and the single root result group
        ``Новая категория``.  A fresh project has **no** ``Clusters``
        sentinel, ``UrlsAll`` row or ``ListUrls`` entry; the reference creates
        those on demand (clustering / URL collection), so ``create`` leaves
        them out as well.

        Args:
            path: Destination ``.kap`` path; parent directories are created.
            overwrite: Replace an existing file.  Without it an existing path
                raises :class:`KapError` instead of being touched.

        Raises:
            KapError: If the target exists and ``overwrite`` is false.
        """
        target = Path(path).expanduser().resolve()
        if target.exists():
            if not overwrite:
                raise KapError(f"project already exists: {target}")
            target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        schema_sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        conn = sqlite3.connect(str(target))
        try:
            conn.executescript(schema_sql)
            conn.executemany(
                "INSERT INTO Properties (PropertyName, PropertyValue, Description) "
                "VALUES (?, ?, ?)",
                project_seed.PROPERTIES,
            )
            conn.executemany(
                "INSERT INTO ColumnsSettings (ParamName, ParamType, NameIn, ParamNameNew, "
                "GrOper, prImp, WSType, Position, Visible, ColumnType) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                project_seed.COLUMNS_SETTINGS,
            )
            conn.executemany(
                "INSERT INTO ColumnsSettingsByTabs (IdTab, NameIn, Visible, Position, "
                "AdvancedColumnMode) VALUES (?, ?, ?, ?, ?)",
                project_seed.COLUMNS_SETTINGS_BY_TABS,
            )
            conn.executemany(
                "INSERT INTO Tabs (id, Name, TypeTab, URLforClustering, Disabled, Position) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                project_seed.TABS,
            )
            conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (0, 1, ?, '', 0, -1, 0, 1, -1, 2, '')",
                (crypto.encrypt(project_seed.ROOT_GROUP[2]),),
            )
            conn.commit()
        except BaseException:
            conn.close()
            with contextlib.suppress(OSError):
                target.unlink()
            raise
        conn.close()
        return cls(target)

    def __init__(self, path: str | os.PathLike[str], readonly: bool = False) -> None:
        self.path = Path(path).expanduser().resolve()
        self.readonly = bool(readonly)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = db.open_connection(self.path, readonly=self.readonly)
        #: ``{(key): (total_changes, value)}`` read cache.  ``total_changes``
        #: is the invalidation token: every INSERT/UPDATE/DELETE on this
        #: connection (from any module, including raw SQL) bumps it, so a
        #: cached value is only reused while the database is unchanged.
        self._cache: dict[str, tuple[int, Any]] = {}
        self._fts_conn: sqlite3.Connection | None = None
        self._fts_token: int | None = None
        self._fts_stamp: str | None = None
        self._fts_disabled = False
        try:
            missing = db.missing_tables(self._conn)
            if missing:
                raise KapDatabaseError(
                    f"{self.path.name} is not a KeyAssort project; missing tables: "
                    + ", ".join(missing)
                )
            self._param_columns = [
                name
                for name in db.table_columns(self._conn, "ParValueImp")
                if name.startswith(_PARAM_PREFIX)
            ]
            self._tables: set[str] | None = None
        except Exception:
            self._conn.close()
            self._closed = True
            raise

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def close(self) -> None:
        """Close the database connection.  Safe to call more than once."""
        with self._lock:
            if self._closed:
                return
            self._fts_close()
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            self._conn.close()
            self._closed = True

    def __enter__(self) -> "KapProject":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        mode = "read-only" if self.readonly else "read-write"
        return f"KapProject({str(self.path)!r}, {mode})"

    @property
    def connection(self) -> sqlite3.Connection:
        """Return the underlying connection (read-only use is recommended)."""
        return self._connection()

    def _connection(self) -> sqlite3.Connection:
        if self._closed:
            raise KapError("project is closed")
        return self._conn

    def _require_write(self) -> sqlite3.Connection:
        conn = self._connection()
        if self.readonly:
            raise KapError(f"{self.path.name} is opened read-only")
        return conn

    def make_backup(self, tag: str = "") -> Path:
        """Create a ``.bak`` copy of the project and return its path.

        Args:
            tag: Optional label inserted into the backup file name.
        """
        self._connection()
        return db.make_backup(self.path, tag)

    # ------------------------------------------------------------------
    # internal: read cache and plaintext search sidecar
    # ------------------------------------------------------------------
    def _cache_get(self, key: str) -> Any:
        """Return a cached value, or :data:`_CACHE_MISS` when it is stale."""
        entry = self._cache.get(key)
        if entry is not None and entry[0] == self._conn.total_changes:
            return entry[1]
        return _CACHE_MISS

    def _cache_put(self, key: str, value: Any) -> Any:
        self._cache[key] = (self._conn.total_changes, value)
        return value

    def _fts_path(self) -> Path:
        return self.path.with_name(self.path.name + _FTS_SUFFIX)

    def _source_stamp(self) -> str:
        """Fingerprint of the ``.kap`` file used to detect outside writes."""
        try:
            stat = self.path.stat()
        except OSError:
            return ""
        return f"{stat.st_mtime_ns}:{stat.st_size}"

    def _fts_close(self) -> None:
        if self._fts_conn is not None:
            with contextlib.suppress(sqlite3.Error):
                self._fts_conn.close()
        self._fts_conn = None
        self._fts_token = None
        self._fts_stamp = None

    def _fts_sidecar(self) -> sqlite3.Connection | None:
        """Return a current FTS5 sidecar, rebuilding it when needed.

        The sidecar is ``<kap>.fts`` next to the project file, so the vendor
        file itself is never touched.  It is rebuilt when this connection has
        written since the last build (``total_changes`` changed) or when the
        ``.kap`` file was modified by another process (mtime/size changed).

        Returns:
            An open sidecar connection, or ``None`` when FTS5 is unavailable
            and callers must fall back to the decrypting scan.
        """
        if self._fts_disabled:
            return None
        # ponytail: a write invalidates the whole sidecar and the next search
        # rebuilds it (13.5 s at 500k). Ceiling: one rebuild per write burst.
        # Upgrade path: track changed Phrases ids and update the FTS rows
        # incrementally instead of rebuilding the file.
        token = self._conn.total_changes
        stamp = self._source_stamp()
        if (
            self._fts_conn is not None
            and self._fts_token == token
            and self._fts_stamp == stamp
        ):
            return self._fts_conn
        self._fts_close()
        try:
            conn = self._build_fts(stamp)
        except (sqlite3.Error, OSError):
            # No FTS5 module, read-only directory, locked sidecar, ...
            # One failed attempt disables the sidecar for this session; the
            # scan fallback keeps search correct, only slower.
            self._fts_disabled = True
            return None
        self._fts_conn = conn
        self._fts_token = token
        self._fts_stamp = stamp
        return conn

    def _build_fts(self, stamp: str) -> sqlite3.Connection:
        """Build the sidecar from scratch and atomically replace the old one."""
        target = self._fts_path()
        # Unique temp name: two processes may rebuild the same project at once.
        temp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        with contextlib.suppress(OSError):
            temp.unlink()
        side = sqlite3.connect(str(temp))
        try:
            # Disposable data: a crash mid-build leaves a stale stamp, so the
            # file is rebuilt on the next search.  The journal is not needed.
            side.execute("PRAGMA journal_mode=OFF")
            side.execute("PRAGMA synchronous=OFF")
            side.execute(
                "CREATE VIRTUAL TABLE phrases USING fts5("
                "phrase_id UNINDEXED, text, tokenize='trigram')"
            )
            side.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            batch: list[tuple[int, str]] = []
            for row in self._conn.execute("SELECT Id, Phrase FROM Phrases"):
                batch.append((int(row[0]), crypto.decrypt_cached(str(row[1] or ""))))
                if len(batch) >= 5000:
                    side.executemany("INSERT INTO phrases (phrase_id, text) VALUES (?, ?)", batch)
                    batch.clear()
            if batch:
                side.executemany("INSERT INTO phrases (phrase_id, text) VALUES (?, ?)", batch)
            side.execute("INSERT INTO meta (key, value) VALUES ('stamp', ?)", (stamp,))
            side.commit()
        except BaseException:
            side.close()
            with contextlib.suppress(OSError):
                temp.unlink()
            raise
        side.close()
        os.replace(temp, target)
        conn = sqlite3.connect(str(target))
        # The sidecar is a read-only search index; a page cache and a memory
        # map keep MATCH queries in the low milliseconds (measured 5.6 -> 2.3
        # ms for a 226-hit query on a 500k project).
        conn.execute("PRAGMA cache_size=-65536")
        conn.execute("PRAGMA mmap_size=268435456")
        return conn

    def _fts_phrase_ids(self, needle: str) -> list[int] | None:
        """Return ``Phrases.Id`` values whose text contains ``needle``.

        The sidecar uses the FTS5 ``trigram`` tokenizer, which folds case and
        matches substrings of three or more characters, so it preserves the
        documented substring semantics of :meth:`phrases` for normal queries.

        Returns:
            The matching ids, or ``None`` when the FTS index cannot answer the
            query and the caller must run the decrypting scan.  That happens
            for needles shorter than three characters (trigram cannot index
            them) and when FTS5 is unavailable.

        Note:
            Divergences from the scan path, both documented in
            ``docs/audit/stack-fit.md``: the sidecar indexes
            ``Phrases.Phrase`` (the scan reads ``ResTable.Phrase``, which
            invariant 10 keeps identical), and matching uses the trigram
            tokenizer's Unicode case folding instead of Python ``casefold``
            (identical for ASCII, Cyrillic and Latin-1 accents).
        """
        if len(needle) < 3:
            # ponytail: trigram cannot index 1-2 character needles, so those
            # searches keep the decrypting scan (37 s at 500k). Ceiling: only
            # very short queries are slow. Upgrade path: keep a decrypted
            # text cache for short needles, or add a unicode61 prefix index.
            return None
        side = self._fts_sidecar()
        if side is None:
            return None
        query = '"' + needle.replace('"', '""') + '"'
        try:
            rows = side.execute(
                "SELECT phrase_id FROM phrases WHERE phrases MATCH ?", (query,)
            ).fetchall()
        except sqlite3.Error:
            self._fts_close()
            self._fts_disabled = True
            return None
        return [int(row[0]) for row in rows]

    # ------------------------------------------------------------------
    # read: project level
    # ------------------------------------------------------------------
    def info(self) -> ProjectInfo:
        """Return a summary of the project (counts, tabs, version, languages)."""
        conn = self._connection()
        stat = self.path.stat()
        properties: dict[str, str] = {}
        try:
            for row in conn.execute(
                "SELECT PropertyName, PropertyValue FROM Properties WHERE PropertyName IN "
                "('VersionProjectDB', 'CntTOP', 'WDevice', 'ydxRegion')"
            ):
                properties[str(row[0])] = str(row[1])
        except sqlite3.Error:
            properties = {}
        tabs: list[dict[str, Any]] = []
        if db.table_exists(conn, "Tabs"):
            for row in conn.execute("SELECT id, Name, TypeTab, Position, Disabled FROM Tabs ORDER BY id"):
                tabs.append(
                    {
                        "id": int(row["id"]),
                        "name": str(row["Name"]),
                        "type": int(row["TypeTab"]),
                        "position": int(row["Position"]),
                        "disabled": bool(row["Disabled"]),
                    }
                )
        counts = {
            "groups": self._count("SELECT count(*) FROM ResTable WHERE isGroup = 1"),
            "phrases": self._count("SELECT count(*) FROM ResTable WHERE isGroup = 0"),
            "clusters": self._count("SELECT count(*) FROM Clusters"),
            "phrases_table": self._count("SELECT count(*) FROM Phrases"),
            "urls": self._count("SELECT count(*) FROM UrlsAll") if db.table_exists(conn, "UrlsAll") else 0,
        }
        return ProjectInfo(
            path=str(self.path),
            name=self.path.name,
            size_bytes=int(stat.st_size),
            modified=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            readonly=self.readonly,
            version=properties.get("VersionProjectDB", ""),
            tabs=tabs,
            counts=counts,
            languages=self._language_totals(),
            properties=properties,
        )

    def stats(self) -> dict[str, Any]:
        """Return aggregate statistics used by the CLI and the web dashboard."""
        conn = self._connection()
        groups = self.groups(tab=RESULT_TAB)
        clusters = self.groups(tab=CLUSTER_TAB)
        empty_groups = self._count(
            "SELECT count(*) FROM ResTable g WHERE g.isGroup = 1 AND NOT EXISTS ("
            "SELECT 1 FROM ResTable c WHERE c.parentID = g.id)"
        )
        return {
            "path": str(self.path),
            "name": self.path.name,
            "readonly": self.readonly,
            "size_bytes": int(self.path.stat().st_size),
            "groups": len(groups),
            "top_level_groups": sum(1 for group in groups if group.parent_id == 0),
            "empty_groups": empty_groups,
            "max_depth": max((group.depth for group in groups), default=0),
            "phrases": self._count("SELECT count(*) FROM ResTable WHERE isGroup = 0"),
            "clusters": len(clusters),
            "cluster_phrases": self._count("SELECT count(*) FROM Phrases WHERE Cluster <> 0"),
            "clustered_phrases": self._count("SELECT count(*) FROM Phrases WHERE Cluster > 0"),
            "unclustered_phrases": self._count("SELECT count(*) FROM Phrases WHERE Cluster = -1"),
            "phrases_table": self._count("SELECT count(*) FROM Phrases"),
            "urls": self._count("SELECT count(*) FROM UrlsAll") if db.table_exists(conn, "UrlsAll") else 0,
            "languages": self._language_totals(),
            "tabs": [
                {"name": RESULT_TAB, "table": "ResTable", "groups": len(groups)},
                {"name": CLUSTER_TAB, "table": "Clusters", "groups": len(clusters)},
            ],
        }

    def pane_counts(self, tab: str = CLUSTER_TAB) -> dict[str, int]:
        """Return the row counts the original workspace pane displays.

        The left pane (``"clusters"``) shows the working set only:
        ``Phrases.Visible = 1`` phrases and ``Clusters.Visible = 1`` rows.
        The ``Clusters.Id = -1`` sentinel ("not grouped") is always counted.
        In the reference project that is 1,643 phrases and 203 rows.

        The right pane (``"results"``) has no visibility column and shows every
        ``ResTable`` row: 12,246 phrases and 462 groups in the reference
        project.

        Args:
            tab: ``"clusters"`` (left pane) or ``"results"`` (right pane).

        Returns:
            ``{"phrases": n, "groups": n}``.
        """
        with self._lock:
            tab = db.normalize_tab(tab)
            if tab == RESULT_TAB:
                return {
                    "phrases": self._count(
                        "SELECT count(*) FROM ResTable WHERE isGroup = 0"
                    ),
                    "groups": self._count(
                        "SELECT count(*) FROM ResTable WHERE isGroup = 1"
                    ),
                }
            return {
                "phrases": self._count(
                    "SELECT count(*) FROM Phrases WHERE Visible = 1"
                ),
                "groups": self._count(
                    "SELECT count(*) FROM Clusters WHERE Visible = 1 OR Id = -1"
                ),
            }

    def _count(self, sql: str, params: Sequence[Any] = ()) -> int:
        row = self._connection().execute(sql, tuple(params)).fetchone()
        return int(row[0]) if row is not None else 0

    def _language_totals(self) -> dict[str, int]:
        cached = self._cache_get("language_totals")
        if cached is not _CACHE_MISS:
            return cached
        totals: dict[str, int] = {}
        try:
            # ``NOT INDEXED`` forces a table scan: the idxParID index-order
            # plan is 20x slower because every hit becomes a random row fetch.
            # The ``Phrases`` join of the original query was redundant
            # (``r.PhraseID`` already is ``Phrases.Id``).
            rows = self._connection().execute(
                "SELECT v.P_S3 AS language, count(*) AS n FROM ResTable r NOT INDEXED "
                "LEFT JOIN ParValueImp v ON v.ID = r.PhraseID "
                "WHERE r.isGroup = 0 GROUP BY v.P_S3 ORDER BY n DESC"
            ).fetchall()
        except sqlite3.Error:
            return self._cache_put("language_totals", totals)
        for row in rows:
            code = str(row["language"] or "")
            if code:
                totals[code] = int(row["n"])
        return self._cache_put("language_totals", totals)

    # ------------------------------------------------------------------
    # read: groups
    # ------------------------------------------------------------------
    def _load_group_rows(
        self, tab: str, *, visible_only: bool = False
    ) -> list[sqlite3.Row]:
        key = f"group_rows:{tab}:{int(bool(visible_only))}"
        cached = self._cache_get(key)
        if cached is not _CACHE_MISS:
            return cached
        conn = self._connection()
        if tab == RESULT_TAB:
            sql = _RESULT_GROUP_SQL + _RESULT_GROUP_ORDER
        else:
            sql = _CLUSTER_GROUP_SQL
            if visible_only:
                # The left pane shows ``Clusters.Visible = 1`` rows only.  The
                # ``Id = -1`` sentinel is the "not grouped" bucket and must stay
                # visible even if a caller clears its flag.
                sql += " WHERE (Visible = 1 OR Id = -1)"
            sql += _CLUSTER_GROUP_ORDER
        return self._cache_put(key, conn.execute(sql).fetchall())

    def _direct_phrase_counts(
        self, tab: str, *, visible_only: bool = False
    ) -> dict[int, int]:
        key = f"direct_phrase_counts:{tab}:{int(bool(visible_only))}"
        cached = self._cache_get(key)
        if cached is not _CACHE_MISS:
            return cached
        conn = self._connection()
        if tab == RESULT_TAB:
            rows = conn.execute(
                "SELECT parentID AS gid, count(*) AS n FROM ResTable WHERE isGroup = 0 "
                "GROUP BY parentID"
            ).fetchall()
        else:
            # ``Phrases.Visible = 1`` is the left-pane working set; 0 means the
            # phrase was placed into ``ResTable`` (right pane).
            sql = (
                "SELECT Cluster AS gid, count(*) AS n FROM Phrases WHERE Cluster <> 0"
            )
            if visible_only:
                sql += " AND Visible = 1"
            rows = conn.execute(sql + " GROUP BY Cluster").fetchall()
        return self._cache_put(
            key, {int(row["gid"]): int(row["n"]) for row in rows}
        )

    def _group_language_counts(self) -> dict[int, dict[str, int]]:
        """Return ``{group_id: {language: phrase_count}}`` for result groups.

        Cached per project; the cache is invalidated by any write on the
        connection (see :meth:`_cache_get`).  The aggregation itself avoids
        the two measured traps from ``docs/audit/stack-fit.md`` §5.2: the
        redundant ``Phrases`` join and the ``idxParID`` index-order scan that
        turns the join into random row fetches.
        """
        cached = self._cache_get("group_language_counts")
        if cached is not _CACHE_MISS:
            return cached
        conn = self._connection()
        rows = conn.execute(
            "SELECT r.parentID AS gid, v.P_S3 AS language, count(*) AS n "
            "FROM ResTable r NOT INDEXED "
            "LEFT JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0 AND r.parentID > 0 GROUP BY r.parentID, v.P_S3"
        ).fetchall()
        counts: dict[int, dict[str, int]] = defaultdict(dict)
        for row in rows:
            code = str(row["language"] or "")
            if code:
                counts[int(row["gid"])][code] = int(row["n"])
        return self._cache_put("group_language_counts", counts)

    def _language_category_ids(self) -> dict[str, int]:
        """Return ``{language_code: group_id}`` for top-level language groups."""
        categories: dict[str, int] = {}
        for row in self._load_group_rows(RESULT_TAB):
            if int(row["parentID"]) != 0:
                continue
            name = crypto.decrypt_cached(str(row["NameGroup"])) or crypto.decrypt_cached(
                str(row["Phrase"])
            )
            code = languages.is_language_category(name)
            if code and code not in categories:
                categories[code] = int(row["id"])
        return categories

    def _group_languages(self) -> dict[int, str]:
        """Return the effective language code for every result group."""
        rows = self._load_group_rows(RESULT_TAB)
        counts = self._group_language_counts()
        categories = self._language_category_ids()
        parents = {int(row["id"]): int(row["parentID"]) for row in rows}
        result: dict[int, str] = {}
        for row in rows:
            gid = int(row["id"])
            name = self._row_name(row)
            parent = parents.get(gid, 0)
            parent_code = None
            seen = 0
            while parent and seen < 64:
                if parent in categories.values():
                    parent_code = next(code for code, cid in categories.items() if cid == parent)
                    break
                parent = parents.get(parent, 0)
                seen += 1
            result[gid] = parent_code or languages.detect_language(name, counts.get(gid, {}))
        return result

    @staticmethod
    def _row_name(row: sqlite3.Row) -> str:
        keys = row.keys()
        name = crypto.decrypt_cached(str(row["NameGroup"] or ""))
        if not name and "Phrase" in keys:
            name = crypto.decrypt_cached(str(row["Phrase"] or ""))
        return name

    def _group_models(
        self,
        tab: str,
        rows: Sequence[sqlite3.Row] | None = None,
        *,
        visible_only: bool = False,
    ) -> tuple[dict[int, Group], dict[int, list[int]]]:
        """Build flat group models plus a parent to children index."""
        tab = db.normalize_tab(tab)
        rows = list(
            rows
            if rows is not None
            else self._load_group_rows(tab, visible_only=visible_only)
        )
        counts = self._direct_phrase_counts(tab, visible_only=visible_only)
        languages_map = self._group_languages() if tab == RESULT_TAB else {}
        parents = {int(row["id"]): int(row["parentID"]) for row in rows}
        children: dict[int, list[int]] = defaultdict(list)
        for gid, parent in parents.items():
            children[parent].append(gid)

        models: dict[int, Group] = {}
        for row in rows:
            gid = int(row["id"])
            model = Group(
                id=gid,
                name=self._row_name(row),
                parent_id=int(row["parentID"]),
                sort_order=int(row["SortOrder"]),
                tab=tab,
                phrase_count=counts.get(gid, 0),
                child_count=len(children.get(gid, ())),
                language=languages_map.get(gid),
                back_color=int(row["BackColor"]),
                disabled=bool(row["Disabled"]),
                comment=str(row["Comment"]) if "Comment" in row.keys() else "",
            )
            models[gid] = model

        # depth and path
        for gid, model in models.items():
            chain: list[Group] = []
            current = gid
            guard = 0
            while current in models and guard < 256:
                node = models[current]
                chain.append(node)
                current = node.parent_id
                guard += 1
            chain.reverse()
            model.depth = max(0, len(chain) - 1)
            model.path = " / ".join(node.name for node in chain)

        # subtree phrase totals
        totals = {gid: 0 for gid in models}
        for gid, model in models.items():
            current = gid
            guard = 0
            while current in models and guard < 256:
                totals[current] = totals.get(current, 0) + model.phrase_count
                current = models[current].parent_id
                guard += 1
        for gid, model in models.items():
            model.total_phrase_count = totals.get(gid, model.phrase_count)

        return models, children

    def tree(self, tab: str = RESULT_TAB, *, visible_only: bool = False) -> list[Group]:
        """Return the full group tree for ``tab``.

        Args:
            tab: ``"results"`` (``ResTable``) or ``"clusters"`` (``Clusters``).
            visible_only: For ``"clusters"``, return only ``Clusters.Visible = 1``
                rows and count only ``Phrases.Visible = 1`` phrases, matching
                the original left pane.  The ``Id = -1`` sentinel is always
                kept.  For ``"results"`` the flag is a no-op: the right pane
                has no visibility column.

        Returns:
            Top-level groups with populated ``children`` lists, ordered by
            ``SortOrder``.  Groups whose parent is missing (dangling rows) are
            appended at the end of the top level so nothing disappears.
        """
        with self._lock:
            tab = db.normalize_tab(tab)
            models, children = self._group_models(tab, visible_only=visible_only)
            roots: list[Group] = []
            visited: set[int] = set()

            def attach(group_id: int) -> Group | None:
                if group_id in visited:
                    return None
                visited.add(group_id)
                model = models[group_id]
                for child_id in sorted(
                    children.get(group_id, ()),
                    key=lambda cid: (models[cid].sort_order, models[cid].id),
                ):
                    child = attach(child_id)
                    if child is not None:
                        model.children.append(child)
                return model

            for group_id in sorted(
                children.get(0, ()), key=lambda gid: (models[gid].sort_order, models[gid].id)
            ):
                node = attach(group_id)
                if node is not None:
                    roots.append(node)
            orphans = [gid for gid in models if gid not in visited]
            for group_id in sorted(orphans, key=lambda gid: (models[gid].parent_id, models[gid].id)):
                node = attach(group_id)
                if node is not None:
                    roots.append(node)
            return roots

    def groups(
        self,
        parent_id: int | None = None,
        tab: str = RESULT_TAB,
        *,
        language: str | None = None,
        visible_only: bool = False,
    ) -> list[Group]:
        """Return groups as a flat list.

        Args:
            parent_id: Only return direct children of this group; ``None``
                returns every group.
            tab: ``"results"`` or ``"clusters"``.
            language: Optional language code filter (results tab only).
            visible_only: For ``"clusters"``, only ``Clusters.Visible = 1``
                rows (plus the ``-1`` sentinel); no effect on ``"results"``.

        Returns:
            Groups ordered by parent, ``SortOrder`` and id.
        """
        with self._lock:
            tab = db.normalize_tab(tab)
            models, children = self._group_models(tab, visible_only=visible_only)
            if parent_id is None:
                selected = list(models.values())
            else:
                selected = [models[gid] for gid in children.get(int(parent_id), ()) if gid in models]
            if language:
                wanted = language.strip().lower()
                selected = [
                    group for group in selected if (group.language or "").lower() == wanted
                ]
            selected.sort(key=lambda group: (group.parent_id, group.sort_order, group.id))
            return selected

    def group(self, group_id: int, tab: str = RESULT_TAB) -> Group:
        """Return a single group.

        Args:
            group_id: Row id of the group.
            tab: ``"results"`` or ``"clusters"``.

        Raises:
            KapError: If the group does not exist in ``tab``.
        """
        with self._lock:
            tab = db.normalize_tab(tab)
            models, _ = self._group_models(tab)
            model = models.get(int(group_id))
            if model is None:
                raise KapError(f"group {group_id} not found in {tab}")
            return model

    def group_path(self, group_id: int, tab: str = RESULT_TAB) -> str:
        """Return the ``"A / B / C"`` path of a group."""
        return self.group(group_id, tab=tab).path

    def clusters(self, *, visible_only: bool = False) -> list[Cluster]:
        """Return all clusters as a flat list with phrase counts.

        The cluster tree is read-only in the MVP; phrases are attached to a
        cluster through ``Phrases.Cluster``.

        Args:
            visible_only: Mirror the original left pane: only
                ``Clusters.Visible = 1`` rows (the ``-1`` sentinel is always
                kept) and only ``Phrases.Visible = 1`` phrases are counted.
        """
        with self._lock:
            conn = self._connection()
            models, _ = self._group_models(CLUSTER_TAB, visible_only=visible_only)
            counts = self._direct_phrase_counts(CLUSTER_TAB, visible_only=visible_only)
            extra = {
                int(row["Id"]): (bool(row["Visible"]), int(row["StrongClustering"]))
                for row in conn.execute("SELECT Id, Visible, StrongClustering FROM Clusters")
            }
            result: list[Cluster] = []
            for gid in sorted(
                models, key=lambda item: (models[item].parent_id, models[item].sort_order, item)
            ):
                model = models[gid]
                visible, strong = extra.get(gid, (True, 0))
                result.append(
                    Cluster(
                        id=gid,
                        name=model.name,
                        parent_id=model.parent_id,
                        sort_order=model.sort_order,
                        visible=visible,
                        strong_clustering=strong,
                        phrase_count=counts.get(gid, 0),
                        path=model.path,
                    )
                )
            return result

    def _descendant_ids(self, group_id: int, tab: str) -> list[int]:
        """Return ``group_id`` and all of its descendant ids.

        A recursive CTE replaces the previous "load every group model, then
        walk the children map" approach: it does not decrypt group names and
        does not trigger the language aggregation.
        """
        if tab == RESULT_TAB:
            sql = (
                "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT r.id FROM ResTable r "
                "JOIN sub ON r.parentID = sub.id WHERE r.isGroup = 1) SELECT id FROM sub"
            )
        else:
            sql = (
                "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT c.Id FROM Clusters c "
                "JOIN sub ON c.ParentID = sub.id) SELECT id FROM sub"
            )
        return [
            int(row[0]) for row in self._connection().execute(sql, (int(group_id),)).fetchall()
        ]

    # ------------------------------------------------------------------
    # read: phrases
    # ------------------------------------------------------------------
    def _phrase_select(self) -> str:
        params = ", ".join(f"v.{name} AS {name}" for name in self._param_columns)
        return (
            "SELECT r.id AS row_id, r.PhraseID AS phrase_id, "
            "COALESCE(NULLIF(r.Phrase, ''), p.Phrase) AS cipher, "
            "r.parentID AS group_id, r.SortOrder AS sort_order, "
            f"{params} FROM ResTable r "
            "LEFT JOIN Phrases p ON p.Id = r.PhraseID "
            "LEFT JOIN ParValueImp v ON v.ID = p.Id "
            "WHERE r.isGroup = 0"
        )

    def _phrase_from_row(self, row: sqlite3.Row) -> Phrase:
        params: dict[str, Any] = {}
        for name in self._param_columns:
            value = row[name]
            if value not in (None, ""):
                params[name] = value
        volume = row["P_N1"] if "P_N1" in row.keys() else None
        language = row["P_S3"] if "P_S3" in row.keys() else None
        return Phrase(
            row_id=int(row["row_id"]),
            phrase_id=int(row["phrase_id"] or 0),
            text=crypto.decrypt_cached(str(row["cipher"] or "")),
            group_id=int(row["group_id"]),
            sort_order=int(row["sort_order"] or 0),
            tab=RESULT_TAB,
            language=str(language) if language else None,
            volume=float(volume) if isinstance(volume, (int, float)) else None,
            params=params,
        )

    def phrases(
        self,
        group_id: int | None = None,
        search: str | None = None,
        limit: int = 500,
        offset: int = 0,
        *,
        language: str | None = None,
        recursive: bool = False,
        tab: str = RESULT_TAB,
        visible_only: bool = False,
    ) -> list[Phrase]:
        """Return phrases, optionally filtered by group, text or language.

        Phrase texts are encrypted in the database, so ``search`` is evaluated
        in Python after decryption.  Without ``search`` the query is paged in
        SQL and stays cheap on large projects.

        Args:
            group_id: Restrict to a group.  With ``recursive=True`` the whole
                subtree is included.
            search: Case-insensitive substring of the decrypted phrase.
            limit: Maximum number of phrases to return; ``0`` or negative
                means "no limit".
            offset: Number of matching phrases to skip.
            language: Restrict to a ``ParValueImp.P_S3`` language code.
            recursive: Include descendant groups of ``group_id``.
            tab: ``"results"`` or ``"clusters"``.
            visible_only: For ``"clusters"``, only ``Phrases.Visible = 1``
                rows; no effect on ``"results"``.

        Returns:
            Phrases ordered by group, ``SortOrder`` and row id.
        """
        with self._lock:
            tab = db.normalize_tab(tab)
            if tab == CLUSTER_TAB:
                return self.cluster_phrases(
                    group_id,
                    search=search,
                    limit=limit,
                    offset=offset,
                    recursive=recursive,
                    visible_only=visible_only,
                )
            sql = self._phrase_select()
            params: list[Any] = []
            if group_id is not None:
                ids = self._descendant_ids(int(group_id), RESULT_TAB) if recursive else [int(group_id)]
                if not ids:
                    return []
                placeholders = ",".join("?" * len(ids))
                sql += f" AND r.parentID IN ({placeholders})"
                params.extend(ids)
            if language:
                sql += " AND lower(coalesce(v.P_S3, '')) = ?"
                params.append(language.strip().lower())
            if search is None:
                sql += " ORDER BY r.parentID, r.SortOrder, r.id"
                if limit and limit > 0:
                    sql += " LIMIT ? OFFSET ?"
                    params.extend([int(limit), max(0, int(offset))])
                elif offset:
                    sql += " LIMIT -1 OFFSET ?"
                    params.append(max(0, int(offset)))
                rows = self._connection().execute(sql, params).fetchall()
                return [self._phrase_from_row(row) for row in rows]

            needle = search.strip().casefold()
            if not needle:
                return self.phrases(
                    group_id,
                    None,
                    limit,
                    offset,
                    language=language,
                    recursive=recursive,
                    tab=tab,
                    visible_only=visible_only,
                )
            hit_ids = self._fts_phrase_ids(needle)
            if hit_ids is not None:
                return self._phrases_by_phrase_ids(hit_ids, sql, params, limit, offset)
            # Fallback (FTS5 unavailable or needle shorter than 3 characters):
            # decrypt every candidate row and filter in Python.
            sql += " ORDER BY r.parentID, r.SortOrder, r.id"
            results: list[Phrase] = []
            skipped = 0
            for row in self._connection().execute(sql, params):
                phrase = self._phrase_from_row(row)
                if needle not in phrase.text.casefold():
                    continue
                if skipped < max(0, int(offset)):
                    skipped += 1
                    continue
                results.append(phrase)
                if limit and limit > 0 and len(results) >= int(limit):
                    break
            return results

    def _phrases_by_phrase_ids(
        self,
        phrase_ids: Sequence[int],
        base_sql: str,
        base_params: Sequence[Any],
        limit: int,
        offset: int,
    ) -> list[Phrase]:
        """Return rows whose ``PhraseID`` is in ``phrase_ids``.

        ``base_sql`` is the caller's filtered select (it ends with the
        ``WHERE r.isGroup = 0`` clause and any group/language filters), so the
        result is identical to the scan path: same columns, ordering and
        paging.  Up to :data:`_FTS_INLINE_LIMIT` ids are resolved in one
        statement; larger hit sets are fetched in chunks and merged.
        """
        conn = self._connection()
        order = " ORDER BY r.parentID, r.SortOrder, r.id"
        rows: list[sqlite3.Row] = []
        if len(phrase_ids) <= _FTS_INLINE_LIMIT:
            sql = base_sql + f" AND r.PhraseID IN ({','.join('?' * len(phrase_ids))})" + order
            params: list[Any] = [*base_params, *phrase_ids]
            if limit and limit > 0:
                sql += " LIMIT ? OFFSET ?"
                params.extend([int(limit), max(0, int(offset))])
            elif offset:
                sql += " LIMIT -1 OFFSET ?"
                params.append(max(0, int(offset)))
            rows = conn.execute(sql, params).fetchall()
        else:
            # ponytail: more than _FTS_INLINE_LIMIT hits are merged in Python,
            # so a very common token materialises all matching rows. Ceiling:
            # ~100k hits at 500k. Upgrade path: a temp hit table joined in SQL.
            for start in range(0, len(phrase_ids), _FTS_INLINE_LIMIT):
                chunk = phrase_ids[start : start + _FTS_INLINE_LIMIT]
                sql = base_sql + f" AND r.PhraseID IN ({','.join('?' * len(chunk))})" + order
                rows.extend(conn.execute(sql, [*base_params, *chunk]).fetchall())
            rows.sort(key=lambda row: (row["group_id"], row["sort_order"], row["row_id"]))
            begin = max(0, int(offset))
            if limit and limit > 0:
                rows = rows[begin : begin + int(limit)]
            elif begin:
                rows = rows[begin:]
        return [self._phrase_from_row(row) for row in rows]

    def search_phrases(self, query: str, limit: int = 100) -> list[Phrase]:
        """Convenience wrapper around :meth:`phrases` with ``search``."""
        return self.phrases(search=query, limit=limit)

    def cluster_phrases(
        self,
        cluster_id: int | None = None,
        search: str | None = None,
        limit: int = 500,
        offset: int = 0,
        *,
        recursive: bool = False,
        visible_only: bool = False,
    ) -> list[Phrase]:
        """Return phrases assigned to a cluster (``Phrases.Cluster``).

        Args:
            cluster_id: Cluster id; ``None`` returns phrases of every cluster.
            search: Case-insensitive substring of the decrypted phrase.
            limit: Maximum number of phrases; ``0`` means no limit.
            offset: Number of matches to skip.
            recursive: Include descendant clusters.
            visible_only: Only ``Phrases.Visible = 1`` rows, the original
                left-pane working set.
        """
        params: list[Any] = []
        sql = (
            "SELECT p.Id AS phrase_id, p.Phrase AS cipher, p.Cluster AS group_id, "
            "p.SortOrder AS sort_order FROM Phrases p"
        )
        if cluster_id is None:
            # ``Clusters.Id = -1`` is KeyAssort's "not grouped" bucket; when no
            # cluster is requested only real clusters are listed.
            sql += " WHERE p.Cluster > 0"
        else:
            ids = (
                self._descendant_ids(int(cluster_id), CLUSTER_TAB)
                if recursive
                else [int(cluster_id)]
            )
            if not ids:
                return []
            sql += f" WHERE p.Cluster IN ({','.join('?' * len(ids))})"
            params.extend(ids)
        if visible_only:
            sql += " AND p.Visible = 1"
        needle = search.strip().casefold() if search else None
        if needle:
            hit_ids = self._fts_phrase_ids(needle)
            if hit_ids is not None:
                return self._cluster_phrases_by_ids(hit_ids, sql, params, limit, offset)
        sql += " ORDER BY p.Cluster, p.SortOrder, p.Id"
        results: list[Phrase] = []
        skipped = 0
        for row in self._connection().execute(sql, params):
            text = crypto.decrypt_cached(str(row["cipher"] or ""))
            if needle and needle not in text.casefold():
                continue
            if skipped < max(0, int(offset)):
                skipped += 1
                continue
            results.append(
                Phrase(
                    row_id=int(row["phrase_id"]),
                    phrase_id=int(row["phrase_id"]),
                    text=text,
                    group_id=int(row["group_id"]),
                    sort_order=int(row["sort_order"] or 0),
                    tab=CLUSTER_TAB,
                )
            )
            if limit and limit > 0 and len(results) >= int(limit):
                break
        return results

    def _cluster_phrases_by_ids(
        self,
        phrase_ids: Sequence[int],
        base_sql: str,
        base_params: Sequence[Any],
        limit: int,
        offset: int,
    ) -> list[Phrase]:
        """FTS-assisted variant of the ``cluster_phrases`` scan path."""
        conn = self._connection()
        order = " ORDER BY p.Cluster, p.SortOrder, p.Id"
        rows: list[sqlite3.Row] = []
        if len(phrase_ids) <= _FTS_INLINE_LIMIT:
            sql = base_sql + f" AND p.Id IN ({','.join('?' * len(phrase_ids))})" + order
            params: list[Any] = [*base_params, *phrase_ids]
            if limit and limit > 0:
                sql += " LIMIT ? OFFSET ?"
                params.extend([int(limit), max(0, int(offset))])
            elif offset:
                sql += " LIMIT -1 OFFSET ?"
                params.append(max(0, int(offset)))
            rows = conn.execute(sql, params).fetchall()
        else:
            for start in range(0, len(phrase_ids), _FTS_INLINE_LIMIT):
                chunk = phrase_ids[start : start + _FTS_INLINE_LIMIT]
                sql = base_sql + f" AND p.Id IN ({','.join('?' * len(chunk))})" + order
                rows.extend(conn.execute(sql, [*base_params, *chunk]).fetchall())
            rows.sort(key=lambda row: (row["group_id"], row["sort_order"], row["phrase_id"]))
            begin = max(0, int(offset))
            if limit and limit > 0:
                rows = rows[begin : begin + int(limit)]
            elif begin:
                rows = rows[begin:]
        return [
            Phrase(
                row_id=int(row["phrase_id"]),
                phrase_id=int(row["phrase_id"]),
                text=crypto.decrypt_cached(str(row["cipher"] or "")),
                group_id=int(row["group_id"]),
                sort_order=int(row["sort_order"] or 0),
                tab=CLUSTER_TAB,
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # write: internal helpers
    # ------------------------------------------------------------------
    def _fetch_group_row(self, group_id: int, tab: str) -> sqlite3.Row:
        conn = self._connection()
        if tab == RESULT_TAB:
            row = conn.execute(
                "SELECT id, parentID, SortOrder FROM ResTable WHERE id = ? AND isGroup = 1",
                (int(group_id),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT Id AS id, ParentID AS parentID, SortOrder FROM Clusters WHERE Id = ?",
                (int(group_id),),
            ).fetchone()
        if row is None:
            raise KapError(f"group {group_id} not found in {tab}")
        return row

    def _next_group_sort(self, tab: str, parent_id: int) -> int:
        conn = self._connection()
        if tab == RESULT_TAB:
            row = conn.execute(
                "SELECT COALESCE(MAX(SortOrder), 0) FROM ResTable WHERE isGroup = 1 AND parentID = ?",
                (int(parent_id),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COALESCE(MAX(SortOrder), 0) FROM Clusters WHERE ParentID = ?",
                (int(parent_id),),
            ).fetchone()
        return int(row[0]) + 1

    def _next_phrase_sort(self, group_id: int) -> int:
        row = self._connection().execute(
            "SELECT COALESCE(MAX(SortOrder), -1) FROM ResTable WHERE isGroup = 0 AND parentID = ?",
            (int(group_id),),
        ).fetchone()
        return int(row[0]) + 1

    def _renumber_groups(self, tab: str, parent_id: int) -> None:
        conn = self._connection()
        if tab == RESULT_TAB:
            rows = conn.execute(
                "SELECT id FROM ResTable WHERE isGroup = 1 AND parentID = ? "
                "ORDER BY SortOrder, id",
                (int(parent_id),),
            ).fetchall()
            for index, row in enumerate(rows, start=1):
                conn.execute(
                    "UPDATE ResTable SET SortOrder = ? WHERE id = ?", (index, int(row["id"]))
                )
        else:
            rows = conn.execute(
                "SELECT Id FROM Clusters WHERE ParentID = ? ORDER BY SortOrder, Id",
                (int(parent_id),),
            ).fetchall()
            for index, row in enumerate(rows, start=1):
                conn.execute("UPDATE Clusters SET SortOrder = ? WHERE Id = ?", (index, int(row["Id"])))

    def _renumber_phrases(self, group_id: int) -> None:
        conn = self._connection()
        rows = conn.execute(
            "SELECT id FROM ResTable WHERE isGroup = 0 AND parentID = ? ORDER BY SortOrder, id",
            (int(group_id),),
        ).fetchall()
        for index, row in enumerate(rows):
            conn.execute("UPDATE ResTable SET SortOrder = ? WHERE id = ?", (index, int(row["id"])))

    def _insert_group(self, name: str, parent_id: int, tab: str) -> int:
        conn = self._connection()
        encrypted = crypto.encrypt(name)
        sort_order = self._next_group_sort(tab, parent_id)
        if tab == RESULT_TAB:
            cursor = conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
                "Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (?, 1, ?, '', 0, -1, 0, ?, -1, ?, '')",
                (int(parent_id), encrypted, sort_order, RESULT_TAB_ID),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO Clusters (ParentID, Name, Visible, BackColor, PhraseID, Disabled, "
                "idUrlSite, idTab, StrongClustering, SortOrder) "
                "VALUES (?, ?, 1, -1, 0, 0, -1, ?, 0, ?)",
                (int(parent_id), encrypted, CLUSTER_TAB_ID, sort_order),
            )
        return int(cursor.lastrowid or 0)

    def _next_phrase_store_sort(self) -> int:
        """Return the next ``Phrases.SortOrder`` inside the ungrouped bucket."""
        row = self._connection().execute(
            "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
        ).fetchone()
        return int(row[0]) + 1

    def _ensure_phrase(self, text: str) -> int:
        """Return the ``Phrases.Id`` for ``text``, creating the row if needed.

        New master rows follow the KeyAssort invariants: ``Cluster = -1``
        (not grouped) and ``Visible = 0`` (the phrase is placed in
        ``ResTable`` right after this call).  A reused row is hidden the same
        way, because KeyAssort only shows ``Visible = 1`` phrases in the
        cluster tab.
        """
        conn = self._connection()
        encrypted = crypto.encrypt(text)
        row = conn.execute("SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,)).fetchone()
        if row is not None:
            phrase_id = int(row[0])
            conn.execute(
                "UPDATE Phrases SET Visible = 0 WHERE Id = ? AND Visible <> 0", (phrase_id,)
            )
            return phrase_id
        next_id = int(
            conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]
        ) + 1
        conn.execute(
            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled, "
            "idTab, SortOrder) VALUES (?, ?, -1, 0, 0, -1, 0, 1, ?)",
            (next_id, encrypted, self._next_phrase_store_sort()),
        )
        has_meta = conn.execute(
            "SELECT 1 FROM ParValueImp WHERE ID = ? LIMIT 1", (next_id,)
        ).fetchone()
        if has_meta is None:
            conn.execute(
                "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)", (next_id, encrypted)
            )
        return next_id

    def _existing_tables(self) -> set[str]:
        """Return the table names present in the project (cached)."""
        if self._tables is None:
            self._tables = {
                str(row[0])
                for row in self._connection().execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        return self._tables

    def _purge_phrases(self, phrase_ids: Iterable[int]) -> int:
        """Delete master ``Phrases`` rows and every table that references them.

        Mirrors ``kap_delete_groups.py``: ``SprUrls``, ``ResTable`` leaves,
        ``PhrasesWordstat`` (edges where the phrase is the child or the
        parent), ``PhraseYandexIds``, ``RelevantURL``, ``Positions``,
        ``ParValueImp`` and ``Phrases`` are cleaned together so no orphan
        rows are left behind.

        Returns:
            Number of ``Phrases`` rows removed.
        """
        conn = self._connection()
        ids = sorted({int(value) for value in phrase_ids if value})
        if not ids:
            return 0
        tables = self._existing_tables()
        purged = 0
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" * len(chunk))
            if "SprUrls" in tables:
                conn.execute(f"DELETE FROM SprUrls WHERE id_phrase IN ({placeholders})", chunk)
            conn.execute(
                f"DELETE FROM ResTable WHERE isGroup = 0 AND PhraseID IN ({placeholders})", chunk
            )
            if "PhrasesWordstat" in tables:
                conn.execute(f"DELETE FROM PhrasesWordstat WHERE Id IN ({placeholders})", chunk)
                conn.execute(
                    f"DELETE FROM PhrasesWordstat WHERE ParentId IN ({placeholders})", chunk
                )
            if "PhraseYandexIds" in tables:
                conn.execute(
                    f"DELETE FROM PhraseYandexIds WHERE PhraseId IN ({placeholders})", chunk
                )
            if "RelevantURL" in tables:
                conn.execute(f"DELETE FROM RelevantURL WHERE PhraseId IN ({placeholders})", chunk)
            if "Positions" in tables:
                conn.execute(f"DELETE FROM Positions WHERE PhraseId IN ({placeholders})", chunk)
            conn.execute(f"DELETE FROM ParValueImp WHERE ID IN ({placeholders})", chunk)
            purged += int(
                conn.execute(f"DELETE FROM Phrases WHERE Id IN ({placeholders})", chunk).rowcount
                or 0
            )
        return purged

    def _release_phrases(self, phrase_ids: Iterable[int]) -> dict[str, int]:
        """Unhide master rows that are still used, purge the ones that are not.

        A master ``Phrases`` row survives when another ``ResTable`` row still
        points at it, or when it belongs to a real cluster (``Cluster > 0``).
        Only ungrouped rows that lost their last ``ResTable`` leaf are purged,
        together with their ``ParValueImp`` and SERP rows.

        Args:
            phrase_ids: ``Phrases.Id`` values whose ``ResTable`` leaves were
                just deleted.

        Returns:
            ``{"released": n, "purged": n}``.
        """
        conn = self._connection()
        ids = sorted({int(value) for value in phrase_ids if value})
        if not ids:
            return {"released": 0, "purged": 0}
        referenced: set[int] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" * len(chunk))
            referenced.update(
                int(row[0])
                for row in conn.execute(
                    f"SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0 "
                    f"AND PhraseID IN ({placeholders})",
                    chunk,
                )
            )
        orphaned = [value for value in ids if value not in referenced]
        clustered: set[int] = set()
        for start in range(0, len(orphaned), 500):
            chunk = orphaned[start : start + 500]
            placeholders = ",".join("?" * len(chunk))
            clustered.update(
                int(row[0])
                for row in conn.execute(
                    f"SELECT Id FROM Phrases WHERE Cluster > 0 AND Id IN ({placeholders})", chunk
                )
            )
        survivors = sorted(referenced | clustered)
        released = 0
        for start in range(0, len(survivors), 500):
            chunk = survivors[start : start + 500]
            placeholders = ",".join("?" * len(chunk))
            released += int(
                conn.execute(
                    f"UPDATE Phrases SET Visible = 1 WHERE Id IN ({placeholders})", chunk
                ).rowcount
                or 0
            )
        purge = [value for value in orphaned if value not in clustered]
        return {"released": released, "purged": self._purge_phrases(purge)}

    def _insert_phrase(self, group_id: int, text: str) -> int:
        conn = self._connection()
        phrase_id = self._ensure_phrase(text)
        sort_order = self._next_phrase_sort(group_id)
        cursor = conn.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
            "Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
            (int(group_id), crypto.encrypt(text), phrase_id, sort_order, RESULT_TAB_ID),
        )
        return int(cursor.lastrowid or 0)

    def _assert_parent_ok(self, parent_id: int, tab: str) -> None:
        if int(parent_id) == 0:
            return
        self._fetch_group_row(int(parent_id), tab)

    # ------------------------------------------------------------------
    # write: groups
    # ------------------------------------------------------------------
    def create_group(self, name: str, parent_id: int = 0, tab: str = RESULT_TAB) -> int:
        """Create a group and return its id.

        Args:
            name: Group name (stored encrypted).
            parent_id: Parent group id; ``0`` creates a top-level group.
            tab: ``"results"`` or ``"clusters"``.

        Raises:
            KapError: If the name is empty, the parent is missing, or the
                project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            tab = db.normalize_tab(tab)
            clean = (name or "").strip()
            if not clean:
                raise KapError("group name must not be empty")
            self._assert_parent_ok(int(parent_id), tab)
            with transaction(conn):
                return self._insert_group(clean, int(parent_id), tab)

    def rename_group(self, group_id: int, name: str, tab: str = RESULT_TAB) -> None:
        """Rename a group.

        Raises:
            KapError: If the group is missing, the name is empty, or the
                project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            tab = db.normalize_tab(tab)
            clean = (name or "").strip()
            if not clean:
                raise KapError("group name must not be empty")
            self._fetch_group_row(int(group_id), tab)
            encrypted = crypto.encrypt(clean)
            with transaction(conn):
                if tab == RESULT_TAB:
                    conn.execute(
                        "UPDATE ResTable SET NameGroup = ? WHERE id = ? AND isGroup = 1",
                        (encrypted, int(group_id)),
                    )
                else:
                    conn.execute(
                        "UPDATE Clusters SET Name = ? WHERE Id = ?", (encrypted, int(group_id))
                    )

    def move_group(
        self,
        group_id: int,
        new_parent_id: int,
        tab: str = RESULT_TAB,
        compact: bool = True,
    ) -> None:
        """Move a group under another parent, appending it as the last child.

        With ``compact=True`` the group is renumbered together with its old and
        new siblings so that ``SortOrder`` stays 1-based and contiguous.  The
        oracle's drag-and-drop only appends the moved row (``max + 1``) and
        leaves a gap in the old parent, so the web UI passes ``compact=False``.

        Raises:
            KapError: If the group or the new parent is missing, if the move
                would create a cycle, or if the project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            tab = db.normalize_tab(tab)
            group_id = int(group_id)
            new_parent_id = int(new_parent_id)
            row = self._fetch_group_row(group_id, tab)
            if new_parent_id == group_id:
                raise KapError("cannot move a group into itself")
            self._assert_parent_ok(new_parent_id, tab)
            if new_parent_id != 0:
                models, _ = self._group_models(tab)
                current = new_parent_id
                guard = 0
                while current and guard < 512:
                    if current == group_id:
                        raise KapError(
                            f"cannot move group {group_id} into its own descendant {new_parent_id}"
                        )
                    current = models[current].parent_id if current in models else 0
                    guard += 1
            old_parent = int(row["parentID"])
            with transaction(conn):
                sort_order = self._next_group_sort(tab, new_parent_id)
                if tab == RESULT_TAB:
                    conn.execute(
                        "UPDATE ResTable SET parentID = ?, SortOrder = ? WHERE id = ? AND isGroup = 1",
                        (new_parent_id, sort_order, group_id),
                    )
                else:
                    conn.execute(
                        "UPDATE Clusters SET ParentID = ?, SortOrder = ? WHERE Id = ?",
                        (new_parent_id, sort_order, group_id),
                    )
                if compact:
                    self._renumber_groups(tab, old_parent)
                    self._renumber_groups(tab, new_parent_id)

    def delete_group(
        self,
        group_id: int,
        recursive: bool = False,
        tab: str = RESULT_TAB,
    ) -> None:
        """Delete a group.

        Args:
            group_id: Group id.
            recursive: Delete the whole subtree.  With ``False`` a group that
                still has children or phrases is refused.
            tab: ``"results"`` or ``"clusters"``.

        Raises:
            KapError: If the group is missing, is not empty and ``recursive``
                is ``False``, or if the project is read-only.

        Note:
            A ``.bak`` copy of the project is created before deletion.  Master
            ``Phrases`` rows that are no longer referenced by any ``ResTable``
            row are purged together with their ``ParValueImp`` and SERP rows;
            rows that are still used elsewhere are only made visible again.
        """
        with self._lock:
            conn = self._require_write()
            tab = db.normalize_tab(tab)
            group_id = int(group_id)
            row = self._fetch_group_row(group_id, tab)
            if tab == CLUSTER_TAB and group_id == -1:
                raise KapError(
                    "cluster -1 is KeyAssort's 'not grouped' sentinel and cannot be deleted"
                )
            if tab == RESULT_TAB:
                children = self._count(
                    "SELECT count(*) FROM ResTable WHERE parentID = ? AND isGroup = 1", (group_id,)
                )
                phrases = self._count(
                    "SELECT count(*) FROM ResTable WHERE parentID = ? AND isGroup = 0", (group_id,)
                )
            else:
                children = self._count("SELECT count(*) FROM Clusters WHERE ParentID = ?", (group_id,))
                phrases = self._count("SELECT count(*) FROM Phrases WHERE Cluster = ?", (group_id,))
            if not recursive and (children or phrases):
                raise KapError(
                    f"group {group_id} is not empty ({children} subgroup(s), {phrases} phrase(s)); "
                    "use recursive=True to delete the subtree"
                )
            self.make_backup()
            ids = self._descendant_ids(group_id, tab) if recursive else [group_id]
            placeholders = ",".join("?" * len(ids))
            parent = int(row["parentID"])
            with transaction(conn):
                if tab == RESULT_TAB:
                    phrase_ids = [
                        int(item[0])
                        for item in conn.execute(
                            f"SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0 "
                            f"AND parentID IN ({placeholders})",
                            ids,
                        )
                    ]
                    conn.execute(
                        f"DELETE FROM ResTable WHERE isGroup = 0 AND parentID IN ({placeholders})",
                        ids,
                    )
                    conn.execute(
                        f"DELETE FROM ResTable WHERE isGroup = 1 AND id IN ({placeholders})", ids
                    )
                    self._release_phrases(phrase_ids)
                else:
                    conn.execute(
                        f"UPDATE Phrases SET Cluster = -1 WHERE Cluster IN ({placeholders})", ids
                    )
                    conn.execute(f"DELETE FROM Clusters WHERE Id IN ({placeholders})", ids)
                self._renumber_groups(tab, parent)

    # ------------------------------------------------------------------
    # write: phrases
    # ------------------------------------------------------------------
    def add_phrase(self, group_id: int, text: str) -> int:
        """Add a phrase to a group and return the new ``ResTable`` row id.

        The keyword is linked to an existing ``Phrases`` row when the same
        text is already known to the project, otherwise a ``Phrases`` and a
        ``ParValueImp`` row are created.

        Raises:
            KapError: If the group is missing, the text is empty, or the
                project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            group_id = int(group_id)
            self._fetch_group_row(group_id, RESULT_TAB)
            clean = (text or "").strip()
            if not clean:
                raise KapError("phrase text must not be empty")
            with transaction(conn):
                return self._insert_phrase(group_id, clean)

    def add_phrases(self, group_id: int, texts: Iterable[str]) -> dict[str, Any]:
        """Bulk add phrases, skipping duplicates already present in the group.

        Args:
            group_id: Target group.
            texts: Phrase candidates.

        Returns:
            ``{"added": n, "added_row_ids": [...], "skipped": n, "skipped_texts": [...]}``.
        """
        with self._lock:
            conn = self._require_write()
            group_id = int(group_id)
            self._fetch_group_row(group_id, RESULT_TAB)
            existing = {
                crypto.decrypt_cached(str(row[0]))
                for row in conn.execute(
                    "SELECT COALESCE(NULLIF(Phrase, ''), '') FROM ResTable "
                    "WHERE isGroup = 0 AND parentID = ?",
                    (group_id,),
                )
            }
            added: list[int] = []
            skipped: list[str] = []
            with transaction(conn):
                for raw in texts:
                    clean = (raw or "").strip()
                    if not clean:
                        continue
                    if clean in existing:
                        skipped.append(clean)
                        continue
                    added.append(self._insert_phrase(group_id, clean))
                    existing.add(clean)
            return {
                "added": len(added),
                "added_row_ids": added,
                "skipped": len(skipped),
                "skipped_texts": skipped[:50],
            }

    def delete_phrase(self, phrase_row_id: int) -> None:
        """Delete a phrase row from ``ResTable``.

        The remaining phrases in the group are renumbered so ``SortOrder``
        stays 0-based and contiguous.  A ``.bak`` copy is created first.

        The master ``Phrases`` row is purged together with ``ParValueImp``,
        ``SprUrls`` and other phrase-level tables when no other ``ResTable``
        row references it; otherwise it is only made visible again so the
        cluster tab keeps showing it.

        Raises:
            KapError: If the row is missing or the project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            row = conn.execute(
                "SELECT id, parentID, PhraseID FROM ResTable WHERE id = ? AND isGroup = 0",
                (int(phrase_row_id),),
            ).fetchone()
            if row is None:
                raise KapError(f"phrase row {phrase_row_id} not found")
            group_id = int(row["parentID"])
            phrase_id = int(row["PhraseID"] or 0)
            self.make_backup()
            with transaction(conn):
                conn.execute("DELETE FROM ResTable WHERE id = ? AND isGroup = 0", (int(phrase_row_id),))
                self._renumber_phrases(group_id)
                if phrase_id:
                    self._release_phrases([phrase_id])

    def delete_phrases(self, phrase_ids: Iterable[int]) -> dict[str, int]:
        """Delete master phrases and every row that references them.

        This is the context-menu «Удалить» path of the Find&Replace window.
        The oracle collects ``phrasesToRemoveId`` (a ``HashSet<long>``) and
        removes those rows, so this is a hard ``DELETE``, not
        ``Phrases.Visible = 0``.  A phrase can be linked to several
        ``ResTable`` groups; every leaf of every deleted phrase is removed.

        Repacking: ``ResTable.SortOrder`` of the remaining leaves is
        recalculated in every affected group (0-based and contiguous).  Groups
        that lose their last phrase are kept together with their
        ``SortOrder``/``parentID`` (the oracle diff that would justify pruning
        is not proven; the design default is "leave empty groups as is"), so
        the ``Clusters`` tree is not rebuilt.

        A ``.bak`` copy is created first.  Unknown ids are ignored.

        Args:
            phrase_ids: ``Phrases.Id`` values to delete.

        Returns:
            ``{"deleted": n, "rows": n, "empty_groups": n}`` where ``deleted``
            is the number of removed ``Phrases`` rows, ``rows`` the number of
            removed ``ResTable`` leaves and ``empty_groups`` the affected
            groups left without children.
        """
        with self._lock:
            conn = self._require_write()
            ids = sorted({int(value) for value in phrase_ids if int(value) > 0})
            if not ids:
                return {"deleted": 0, "rows": 0, "empty_groups": 0}
            existing: list[int] = []
            parents: set[int] = set()
            leaves = 0
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                placeholders = ",".join("?" * len(chunk))
                existing.extend(
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT Id FROM Phrases WHERE Id IN ({placeholders})", chunk
                    )
                )
                parents.update(
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT DISTINCT parentID FROM ResTable "
                        f"WHERE isGroup = 0 AND PhraseID IN ({placeholders})",
                        chunk,
                    )
                )
                leaves += int(
                    conn.execute(
                        f"SELECT count(*) FROM ResTable WHERE isGroup = 0 "
                        f"AND PhraseID IN ({placeholders})",
                        chunk,
                    ).fetchone()[0]
                )
            if not existing:
                return {"deleted": 0, "rows": 0, "empty_groups": 0}
            self.make_backup()
            with transaction(conn):
                purged = self._purge_phrases(existing)
                if "Clusters" in self._existing_tables():
                    for start in range(0, len(existing), 500):
                        chunk = existing[start : start + 500]
                        placeholders = ",".join("?" * len(chunk))
                        conn.execute(
                            f"UPDATE Clusters SET PhraseID = 0 WHERE PhraseID IN ({placeholders})",
                            chunk,
                        )
                for parent_id in sorted(parents):
                    self._renumber_phrases(parent_id)
                empty_groups = 0
                for parent_id in sorted(parents):
                    row = conn.execute(
                        "SELECT isGroup, EXISTS(SELECT 1 FROM ResTable WHERE parentID = ?) "
                        "FROM ResTable WHERE id = ?",
                        (parent_id, parent_id),
                    ).fetchone()
                    if row is not None and int(row[0] or 0) and not int(row[1] or 0):
                        empty_groups += 1
            return {"deleted": purged, "rows": leaves, "empty_groups": empty_groups}

    def move_phrase(self, phrase_row_id: int, new_group_id: int) -> None:
        """Move a phrase row to another group, appending it at the end.

        Raises:
            KapError: If the phrase or the target group is missing, or if the
                project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            row = conn.execute(
                "SELECT id, parentID FROM ResTable WHERE id = ? AND isGroup = 0",
                (int(phrase_row_id),),
            ).fetchone()
            if row is None:
                raise KapError(f"phrase row {phrase_row_id} not found")
            new_group_id = int(new_group_id)
            self._fetch_group_row(new_group_id, RESULT_TAB)
            old_group = int(row["parentID"])
            if old_group == new_group_id:
                return
            with transaction(conn):
                sort_order = self._next_phrase_sort(new_group_id)
                conn.execute(
                    "UPDATE ResTable SET parentID = ?, SortOrder = ? WHERE id = ? AND isGroup = 0",
                    (new_group_id, sort_order, int(phrase_row_id)),
                )
                self._renumber_phrases(old_group)
                self._renumber_phrases(new_group_id)

    # ------------------------------------------------------------------
    # write: batch group operations (right/left context menus)
    # ------------------------------------------------------------------

    def reset_target_urls(self, phrase_ids: Iterable[int]) -> int:
        """Обнулить ``Phrases.TargetURLId`` у фраз.

        Оракул пишет ``-1`` (``NOT NULL DEFAULT -1``); если схема проекта
        допускает NULL, пишется NULL — как в спецификации group-operations.
        """
        with self._lock:
            conn = self._require_write()
            ids = sorted({int(value) for value in phrase_ids if int(value or 0)})
            if not ids:
                return 0
            info = {
                str(row[1]): row
                for row in conn.execute("PRAGMA table_info(Phrases)")
            }
            column = info.get("TargetURLId")
            if column is None:
                raise KapError("Phrases.TargetURLId not found")
            value = None if not int(column[3] or 0) else -1
            updated = 0
            with transaction(conn):
                for start in range(0, len(ids), 500):
                    chunk = ids[start : start + 500]
                    marks = ",".join("?" * len(chunk))
                    updated += int(
                        conn.execute(
                            f"UPDATE Phrases SET TargetURLId = ? WHERE Id IN ({marks})",
                            (value, *chunk),
                        ).rowcount
                        or 0
                    )
            return updated

    def set_target_urls(self, phrase_ids: Iterable[int], url: str) -> int:
        """Set the oracle target URL (``Phrases.TargetURLId`` and ``P_S5``).

        ``UrlsAll`` is shared by all phrases, so an existing row with the same
        URL is reused; the vendor keeps the URL text in ``ParValueImp.P_S5``
        in sync with the reference id.
        """
        clean = (url or "").strip()
        if not clean:
            raise KapError("target URL must not be empty")
        if "://" not in clean:
            clean = "https://" + clean
        parsed = urlsplit(clean)
        if not parsed.hostname:
            raise KapError("invalid target URL")
        with self._lock:
            conn = self._require_write()
            ids = sorted({int(value) for value in phrase_ids if int(value or 0)})
            if not ids:
                return 0
            updated = 0
            with transaction(conn):
                row = conn.execute(
                    "SELECT id FROM UrlsAll WHERE url = ? ORDER BY id LIMIT 1",
                    (clean,),
                ).fetchone()
                url_id = int(row[0]) if row else int(
                    conn.execute(
                        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
                        "VALUES (?, ?, ?, ?)",
                        (
                            clean,
                            parsed.hostname,
                            parsed.path or "",
                            parsed.scheme,
                        ),
                    ).lastrowid
                    or 0
                )
                for start in range(0, len(ids), 500):
                    chunk = ids[start : start + 500]
                    marks = ",".join("?" * len(chunk))
                    updated += int(
                        conn.execute(
                            f"UPDATE Phrases SET TargetURLId = ? WHERE Id IN ({marks})",
                            (url_id, *chunk),
                        ).rowcount
                        or 0
                    )
                    conn.execute(
                        f"UPDATE ParValueImp SET P_S5 = ? WHERE ID IN ({marks})",
                        (clean, *chunk),
                    )
            return updated

    def reset_cluster_subtrees(self, cluster_ids: Iterable[int]) -> dict[str, int]:
        """Сбросить кластеризацию поддеревьев: ``Cluster = -1``, строки удалить.

        Фразы не теряются: остаются в левой вкладке как «НЕ СГРУППИРОВАНО».
        Родительские уровни перепаковываются (SortOrder без дыр).
        """
        with self._lock:
            conn = self._require_write()
            roots = sorted({int(value) for value in cluster_ids if int(value or 0) > 0})
            if not roots:
                return {"clusters": 0, "phrases": 0}
            ids: set[int] = set(roots)
            frontier = list(roots)
            while frontier:
                marks = ",".join("?" * len(frontier))
                children = [
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT Id FROM Clusters WHERE ParentID IN ({marks})", frontier
                    )
                ]
                frontier = [child for child in children if child not in ids]
                ids.update(frontier)
            ordered = sorted(ids)
            parents: set[int] = set()
            for start in range(0, len(ordered), 500):
                chunk = ordered[start : start + 500]
                marks = ",".join("?" * len(chunk))
                parents.update(
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT ParentID FROM Clusters WHERE Id IN ({marks})", chunk
                    )
                )
            phrases = 0
            clusters = 0
            with transaction(conn):
                for start in range(0, len(ordered), 500):
                    chunk = ordered[start : start + 500]
                    marks = ",".join("?" * len(chunk))
                    phrases += int(
                        conn.execute(
                            f"UPDATE Phrases SET Cluster = -1 WHERE Cluster IN ({marks})",
                            chunk,
                        ).rowcount
                        or 0
                    )
                    clusters += int(
                        conn.execute(
                            f"DELETE FROM Clusters WHERE Id IN ({marks})", chunk
                        ).rowcount
                        or 0
                    )
                for parent in sorted(parents - ids):
                    self._renumber_groups(CLUSTER_TAB, parent)
            return {"clusters": clusters, "phrases": phrases}

    def _ensure_ungrouped_cluster(self, conn: sqlite3.Connection) -> None:
        if conn.execute("SELECT 1 FROM Clusters WHERE Id = -1").fetchone() is None:
            conn.execute(
                "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, "
                "PhraseID, Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
                "VALUES (-1, 0, ?, 1, -1, 0, 0, -1, ?, 0, 1)",
                (crypto.encrypt("НЕ СГРУППИРОВАНО"), CLUSTER_TAB_ID),
            )

    def _renumber_cluster_phrases(self, cluster_id: int) -> None:
        conn = self._connection()
        rows = conn.execute(
            "SELECT Id FROM Phrases WHERE Cluster = ? ORDER BY SortOrder, Id",
            (int(cluster_id),),
        ).fetchall()
        for index, row in enumerate(rows):
            conn.execute(
                "UPDATE Phrases SET SortOrder = ? WHERE Id = ?", (index, int(row["Id"]))
            )

    def _next_cluster_phrase_sort(self, cluster_id: int) -> int:
        row = self._connection().execute(
            "SELECT COALESCE(MAX(SortOrder), -1) FROM Phrases WHERE Cluster = ?",
            (int(cluster_id),),
        ).fetchone()
        return int(row[0]) + 1

    def _mirror_result_group_to_clusters(
        self, conn: sqlite3.Connection, group_id: int, parent_cluster: int
    ) -> tuple[int, int]:
        """Скопировать поддерево ResTable в Clusters и убрать правое поддерево."""
        row = conn.execute(
            "SELECT id, parentID, NameGroup, BackColor FROM ResTable "
            "WHERE id = ? AND isGroup = 1",
            (int(group_id),),
        ).fetchone()
        if row is None:
            return (0, 0)
        sort_order = self._next_group_sort(CLUSTER_TAB, parent_cluster)
        cursor = conn.execute(
            "INSERT INTO Clusters (ParentID, Name, Visible, BackColor, PhraseID, "
            "Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
            "VALUES (?, ?, 1, ?, 0, 0, -1, ?, 0, ?)",
            (
                int(parent_cluster),
                row["NameGroup"],
                int(row["BackColor"] if row["BackColor"] is not None else -1),
                CLUSTER_TAB_ID,
                sort_order,
            ),
        )
        new_id = int(cursor.lastrowid or 0)
        clusters = 1
        phrases = 0
        for child in conn.execute(
            "SELECT id FROM ResTable WHERE isGroup = 1 AND parentID = ? ORDER BY SortOrder, id",
            (int(group_id),),
        ).fetchall():
            added, moved = self._mirror_result_group_to_clusters(
                conn, int(child["id"]), new_id
            )
            clusters += added
            phrases += moved
        for leaf in conn.execute(
            "SELECT id, PhraseID FROM ResTable WHERE isGroup = 0 AND parentID = ? "
            "ORDER BY SortOrder, id",
            (int(group_id),),
        ).fetchall():
            phrase_id = int(leaf["PhraseID"] or 0)
            if not phrase_id:
                continue
            conn.execute(
                "UPDATE Phrases SET Cluster = ?, Visible = 1, SortOrder = ? WHERE Id = ?",
                (new_id, self._next_cluster_phrase_sort(new_id), phrase_id),
            )
            phrases += 1
        conn.execute(
            "DELETE FROM ResTable WHERE isGroup = 0 AND parentID = ?", (int(group_id),)
        )
        conn.execute("DELETE FROM ResTable WHERE id = ? AND isGroup = 1", (int(group_id),))
        return (clusters, phrases)

    def _mirror_cluster_group_to_results(
        self, conn: sqlite3.Connection, cluster_id: int, parent_group: int
    ) -> tuple[int, int]:
        """Скопировать поддерево Clusters в ResTable и убрать левое поддерево."""
        row = conn.execute(
            "SELECT Id, Name, BackColor FROM Clusters WHERE Id = ?", (int(cluster_id),)
        ).fetchone()
        if row is None:
            return (0, 0)
        sort_order = self._next_group_sort(RESULT_TAB, parent_group)
        cursor = conn.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
            "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (?, 1, ?, '', 0, ?, 0, ?, -1, ?, '')",
            (
                int(parent_group),
                row["Name"],
                int(row["BackColor"] if row["BackColor"] is not None else -1),
                sort_order,
                RESULT_TAB_ID,
            ),
        )
        new_id = int(cursor.lastrowid or 0)
        clusters = 1
        phrases = 0
        for child in conn.execute(
            "SELECT Id FROM Clusters WHERE ParentID = ? ORDER BY SortOrder, Id",
            (int(cluster_id),),
        ).fetchall():
            added, moved = self._mirror_cluster_group_to_results(
                conn, int(child["Id"]), new_id
            )
            clusters += added
            phrases += moved
        members = conn.execute(
            "SELECT Id, Phrase FROM Phrases WHERE Cluster = ? ORDER BY SortOrder, Id",
            (int(cluster_id),),
        ).fetchall()
        for member in members:
            phrase_id = int(member["Id"])
            conn.execute(
                "UPDATE Phrases SET Cluster = -1, Visible = 0, SortOrder = ? WHERE Id = ?",
                (self._next_phrase_store_sort(), phrase_id),
            )
            conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
                (
                    new_id,
                    member["Phrase"],
                    phrase_id,
                    self._next_phrase_sort(new_id),
                    RESULT_TAB_ID,
                ),
            )
            phrases += 1
        conn.execute("DELETE FROM Clusters WHERE Id = ?", (int(cluster_id),))
        return (clusters, phrases)

    def _ancestors_include(
        self, conn: sqlite3.Connection, tab: str, start: int, needle: int
    ) -> bool:
        """True, если ``needle`` — предок ``start`` (защита от циклов)."""
        current = int(start)
        guard = 0
        while current and guard < 512:
            if current == int(needle):
                return True
            if tab == RESULT_TAB:
                row = conn.execute(
                    "SELECT parentID FROM ResTable WHERE id = ? AND isGroup = 1",
                    (current,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT ParentID FROM Clusters WHERE Id = ?", (current,)
                ).fetchone()
            if row is None:
                return False
            current = int(row[0] or 0)
            guard += 1
        return False

    def transfer_nodes(
        self,
        entries: Iterable[Mapping[str, Any]],
        target_tab: str,
        target_id: int = 0,
    ) -> dict[str, int]:
        """Перенести узлы между панелями/группами (cut/paste, «Перенести влево»).

        ``entries``: ``{"tab", "kind", "id", "phrase_id"}``; ``tab`` — исходная
        панель, ``id`` — ResTable-строка (правая фраза), Cluster (левая группа)
        или Phrases.Id (левая фраза).  Перепаковка ``SortOrder`` — на выходе.
        """
        target = db.normalize_tab(target_tab)
        with self._lock:
            conn = self._require_write()
            items = [dict(item) for item in entries or []]
            counters = {"moved": 0, "skipped": 0, "clusters": 0, "phrases": 0}
            with transaction(conn):
                result_target = int(target_id or 0)
                if target == RESULT_TAB and result_target <= 0:
                    row = conn.execute(
                        "SELECT id FROM ResTable WHERE isGroup = 1 AND parentID = 0 "
                        "ORDER BY SortOrder, id LIMIT 1"
                    ).fetchone()
                    result_target = (
                        int(row[0])
                        if row is not None
                        else self._insert_group("Новая группа", 0, RESULT_TAB)
                    )
                cluster_target = int(target_id or 0)
                if cluster_target <= 0:
                    self._ensure_ungrouped_cluster(conn)
                    cluster_target = -1
                group_parent_cluster = max(0, int(target_id or 0))
                for item in items:
                    source = db.normalize_tab(str(item.get("tab") or target))
                    kind = str(item.get("kind") or "phrase")
                    node_id = int(item.get("id") or 0)
                    if not node_id:
                        counters["skipped"] += 1
                        continue
                    if kind == "group":
                        if source == target:
                            if target == RESULT_TAB:
                                row = conn.execute(
                                    "SELECT parentID FROM ResTable WHERE id = ? AND isGroup = 1",
                                    (node_id,),
                                ).fetchone()
                            else:
                                row = conn.execute(
                                    "SELECT ParentID FROM Clusters WHERE Id = ?", (node_id,)
                                ).fetchone()
                            if row is None or node_id == int(target_id or 0):
                                counters["skipped"] += 1
                                continue
                            if int(target_id or 0) and self._ancestors_include(
                                conn, source, int(target_id or 0), node_id
                            ):
                                counters["skipped"] += 1
                                continue
                            old_parent = int(row[0] or 0)
                            new_parent = int(target_id or 0)
                            sort_order = self._next_group_sort(source, new_parent)
                            if source == RESULT_TAB:
                                conn.execute(
                                    "UPDATE ResTable SET parentID = ?, SortOrder = ? "
                                    "WHERE id = ? AND isGroup = 1",
                                    (new_parent, sort_order, node_id),
                                )
                            else:
                                conn.execute(
                                    "UPDATE Clusters SET ParentID = ?, SortOrder = ? "
                                    "WHERE Id = ?",
                                    (new_parent, sort_order, node_id),
                                )
                            self._renumber_groups(source, old_parent)
                            self._renumber_groups(source, new_parent)
                        elif source == RESULT_TAB:
                            added, moved = self._mirror_result_group_to_clusters(
                                conn, node_id, group_parent_cluster
                            )
                            if not added:
                                counters["skipped"] += 1
                                continue
                            counters["clusters"] += added
                            counters["phrases"] += moved
                        else:
                            added, moved = self._mirror_cluster_group_to_results(
                                conn, node_id, int(target_id or 0)
                            )
                            if not added:
                                counters["skipped"] += 1
                                continue
                            counters["clusters"] += added
                            counters["phrases"] += moved
                        counters["moved"] += 1
                        continue
                    if source == RESULT_TAB:
                        row = conn.execute(
                            "SELECT id, parentID, PhraseID FROM ResTable "
                            "WHERE id = ? AND isGroup = 0",
                            (node_id,),
                        ).fetchone()
                        if row is None:
                            counters["skipped"] += 1
                            continue
                        phrase_id = int(row["PhraseID"] or 0)
                        old_parent = int(row["parentID"] or 0)
                        if target == RESULT_TAB:
                            new_parent = result_target
                            if old_parent != new_parent:
                                conn.execute(
                                    "UPDATE ResTable SET parentID = ?, SortOrder = ? "
                                    "WHERE id = ? AND isGroup = 0",
                                    (new_parent, self._next_phrase_sort(new_parent), node_id),
                                )
                                self._renumber_phrases(old_parent)
                        else:
                            if phrase_id and conn.execute(
                                "SELECT 1 FROM Phrases WHERE Id = ?", (phrase_id,)
                            ).fetchone():
                                conn.execute(
                                    "UPDATE Phrases SET Cluster = ?, Visible = 1, "
                                    "SortOrder = ? WHERE Id = ?",
                                    (
                                        cluster_target,
                                        self._next_cluster_phrase_sort(cluster_target),
                                        phrase_id,
                                    ),
                                )
                                self._renumber_cluster_phrases(cluster_target)
                            conn.execute(
                                "DELETE FROM ResTable WHERE id = ? AND isGroup = 0",
                                (node_id,),
                            )
                            self._renumber_phrases(old_parent)
                    else:
                        row = conn.execute(
                            "SELECT Id, Phrase, Cluster FROM Phrases WHERE Id = ?",
                            (node_id,),
                        ).fetchone()
                        if row is None:
                            counters["skipped"] += 1
                            continue
                        old_cluster = int(row["Cluster"] or 0)
                        if target == CLUSTER_TAB:
                            if old_cluster != cluster_target:
                                conn.execute(
                                    "UPDATE Phrases SET Cluster = ?, Visible = 1, "
                                    "SortOrder = ? WHERE Id = ?",
                                    (
                                        cluster_target,
                                        self._next_cluster_phrase_sort(cluster_target),
                                        node_id,
                                    ),
                                )
                                self._renumber_cluster_phrases(old_cluster)
                        else:
                            conn.execute(
                                "UPDATE Phrases SET Cluster = -1, Visible = 0, "
                                "SortOrder = ? WHERE Id = ?",
                                (self._next_phrase_store_sort(), node_id),
                            )
                            conn.execute(
                                "INSERT INTO ResTable (parentID, isGroup, NameGroup, "
                                "Phrase, PhraseID, BackColor, Disabled, SortOrder, "
                                "idUrlSite, idTab, Comment) "
                                "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
                                (
                                    result_target,
                                    row["Phrase"],
                                    node_id,
                                    self._next_phrase_sort(result_target),
                                    RESULT_TAB_ID,
                                ),
                            )
                            self._renumber_cluster_phrases(old_cluster)
                    counters["moved"] += 1
                    counters["phrases"] += 1
            return counters

    # ------------------------------------------------------------------
    # write: visibility
    # ------------------------------------------------------------------
    def set_cluster_visible(self, cluster_id: int, visible: bool) -> None:
        """Set ``Clusters.Visible`` for one cluster.

        This is the original left-pane eye toggle (``SetClustersVisible`` in
        ``LeftTabDAL``).  Hiding a cluster removes it from the visible tree;
        the sentinel ``-1`` may be flagged too, but
        :meth:`tree`/:meth:`clusters`/:meth:`pane_counts` always keep it.

        Raises:
            KapError: If the cluster is missing or the project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            self._fetch_group_row(int(cluster_id), CLUSTER_TAB)
            with transaction(conn):
                conn.execute(
                    "UPDATE Clusters SET Visible = ? WHERE Id = ?",
                    (1 if visible else 0, int(cluster_id)),
                )

    def set_phrase_visible(self, phrase_id: int, visible: bool) -> None:
        """Set ``Phrases.Visible`` for one master phrase.

        ``Visible = 1`` is the left-pane working set; ``Visible = 0`` means the
        phrase is shown in the right pane (``ResTable``).  Pane moves
        (:meth:`add_phrase`, :meth:`delete_phrase`, :meth:`_release_phrases`)
        keep the flag consistent with ``ResTable`` membership; this setter is
        the explicit toggle for callers that only want to hide or show a row.

        Raises:
            KapError: If the phrase is missing or the project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            row = conn.execute(
                "SELECT Id FROM Phrases WHERE Id = ?", (int(phrase_id),)
            ).fetchone()
            if row is None:
                raise KapError(f"phrase {phrase_id} not found")
            with transaction(conn):
                conn.execute(
                    "UPDATE Phrases SET Visible = ? WHERE Id = ?",
                    (1 if visible else 0, int(phrase_id)),
                )

    # ------------------------------------------------------------------
    # tabs
    # ------------------------------------------------------------------
    def tabs(self) -> list[dict[str, Any]]:
        """Return the ``Tabs`` registry ordered by ``Position`` and id.

        Each item has ``id``, ``name``, ``type`` (``TAB_TYPE_CLUSTERS`` or
        ``TAB_TYPE_RESULTS``), ``position`` and ``disabled``.  A tab is a view
        bound to the same project; it does not duplicate rows.
        """
        with self._lock:
            conn = self._connection()
            if not db.table_exists(conn, "Tabs"):
                return []
            return [
                {
                    "id": int(row["id"]),
                    "name": str(row["Name"]),
                    "type": int(row["TypeTab"]),
                    "position": int(row["Position"]),
                    "disabled": bool(row["Disabled"]),
                }
                for row in conn.execute(
                    "SELECT id, Name, TypeTab, Position, Disabled FROM Tabs "
                    "ORDER BY Position, id"
                )
            ]

    def _fetch_tab_row(self, tab_id: int) -> sqlite3.Row:
        conn = self._connection()
        if not db.table_exists(conn, "Tabs"):
            raise KapError("project has no Tabs table")
        row = conn.execute(
            "SELECT id, Name, TypeTab, Disabled FROM Tabs WHERE id = ?",
            (int(tab_id),),
        ).fetchone()
        if row is None:
            raise KapError(f"tab {tab_id} not found")
        return row

    def _next_tab_name(self) -> str:
        """Return ``Вкладка``, ``Вкладка2``, ... like the original ``+``."""
        names = {
            str(row[0]) for row in self._connection().execute("SELECT Name FROM Tabs")
        }
        base = "Вкладка"
        if base not in names:
            return base
        index = 2
        while f"{base}{index}" in names:
            index += 1
        return f"{base}{index}"

    def create_tab(
        self,
        name: str | None = None,
        type_tab: int = TAB_TYPE_CLUSTERS,
    ) -> int:
        """Create an empty tab and return its id.

        The original ``+`` button inserts a row into ``Tabs`` with the next
        ``Position``; the tab is bound to the same project and shows an empty
        list because no ``ResTable``/``Clusters``/``Phrases`` rows carry its
        ``idTab`` yet.

        Args:
            name: Tab caption; defaults to ``Вкладка`` or ``ВкладкаN``.
            type_tab: ``TAB_TYPE_CLUSTERS`` (0) or ``TAB_TYPE_RESULTS`` (1).

        Raises:
            KapError: If the type is unknown, the name is empty, or the project
                is read-only.
        """
        with self._lock:
            conn = self._require_write()
            if int(type_tab) not in (TAB_TYPE_CLUSTERS, TAB_TYPE_RESULTS):
                raise KapError(
                    f"unknown tab type {type_tab}; expected {TAB_TYPE_CLUSTERS} "
                    f"or {TAB_TYPE_RESULTS}"
                )
            if not db.table_exists(conn, "Tabs"):
                raise KapError("project has no Tabs table")
            clean = (name or "").strip() or self._next_tab_name()
            position = int(
                conn.execute("SELECT COALESCE(MAX(Position), -1) + 1 FROM Tabs").fetchone()[0]
            )
            with transaction(conn):
                cursor = conn.execute(
                    "INSERT INTO Tabs (Name, TypeTab, URLforClustering, Disabled, Position) "
                    "VALUES (?, ?, '', 0, ?)",
                    (clean, int(type_tab), position),
                )
                new_id = int(cursor.lastrowid or 0)
                # The original ``+`` also materialises the default column set
                # for the new tab (``ColumnsSettingsByTabs``); the reference
                # project has the same 15 columns for tabs 1, 2 and the extra
                # tab 3.  Copying the template of the same pane reproduces that
                # without hard-coding a version-specific column list.
                if db.table_exists(conn, "ColumnsSettingsByTabs"):
                    template = conn.execute(
                        "SELECT IdTab FROM ColumnsSettingsByTabs WHERE IdTab IN "
                        "(SELECT id FROM Tabs WHERE TypeTab = ? AND id <> ?) LIMIT 1",
                        (int(type_tab), new_id),
                    ).fetchone()
                    if template is not None:
                        conn.execute(
                            "INSERT INTO ColumnsSettingsByTabs "
                            "(IdTab, NameIn, Visible, Position, AdvancedColumnMode) "
                            "SELECT ?, NameIn, Visible, Position, AdvancedColumnMode "
                            "FROM ColumnsSettingsByTabs WHERE IdTab = ?",
                            (new_id, int(template[0])),
                        )
                return new_id

    def rename_tab(self, tab_id: int, name: str) -> None:
        """Rename a tab (``TabsDAL.RenameTab``).

        Raises:
            KapError: If the tab is missing, the name is empty, or the project
                is read-only.
        """
        with self._lock:
            conn = self._require_write()
            clean = (name or "").strip()
            if not clean:
                raise KapError("tab name must not be empty")
            self._fetch_tab_row(int(tab_id))
            with transaction(conn):
                conn.execute(
                    "UPDATE Tabs SET Name = ? WHERE id = ?", (clean, int(tab_id))
                )

    def delete_tab(self, tab_id: int, *, hard: bool = False) -> None:
        """Delete a tab.

        The original ``Удалить`` menu action is a soft delete: the reference
        project keeps a third ``Вкладка2`` row with ``Disabled = 1``
        (``TabsDAL.TabDisable``).  By default this method sets that flag.
        ``hard=True`` removes the row (``TabsDAL.RemoveTab``) and refuses when
        data rows still reference the tab or when it is the last tab of its
        type.

        Raises:
            KapError: If the tab is missing, the project is read-only, or a
                hard delete would orphan rows or remove the last tab.
        """
        with self._lock:
            conn = self._require_write()
            tab_id = int(tab_id)
            row = self._fetch_tab_row(tab_id)
            if not hard:
                with transaction(conn):
                    conn.execute(
                        "UPDATE Tabs SET Disabled = 1 WHERE id = ?", (tab_id,)
                    )
                return
            used = 0
            for table in ("ResTable", "Clusters", "Phrases"):
                if db.table_exists(conn, table):
                    used += self._count(
                        f"SELECT count(*) FROM {table} WHERE idTab = ?", (tab_id,)
                    )
            if used:
                raise KapError(
                    f"tab {tab_id} still owns {used} row(s); move or purge them first"
                )
            remaining = self._count(
                "SELECT count(*) FROM Tabs WHERE TypeTab = ? AND id <> ?",
                (int(row["TypeTab"]), tab_id),
            )
            if remaining == 0:
                raise KapError(
                    f"cannot remove tab {tab_id}: it is the last tab of type "
                    f"{int(row['TypeTab'])}"
                )
            with transaction(conn):
                if db.table_exists(conn, "ColumnsSettingsByTabs"):
                    conn.execute(
                        "DELETE FROM ColumnsSettingsByTabs WHERE IdTab = ?", (tab_id,)
                    )
                conn.execute("DELETE FROM Tabs WHERE id = ?", (tab_id,))

    # ------------------------------------------------------------------
    # bulk: export / import
    # ------------------------------------------------------------------
    def _export_group_paths(self) -> dict[int, tuple[str, str]]:
        """Return ``{group_id: (path, name)}`` for the export rows.

        The export needs group names and paths only; building the full group
        models would run the language aggregation for nothing.
        """
        rows = self._connection().execute(
            "SELECT id, parentID, NameGroup, Phrase FROM ResTable WHERE isGroup = 1"
        ).fetchall()
        names = {int(row["id"]): self._row_name(row) for row in rows}
        parents = {int(row["id"]): int(row["parentID"]) for row in rows}
        result: dict[int, tuple[str, str]] = {}
        for gid in names:
            chain: list[str] = []
            current = gid
            guard = 0
            while current in names and guard < 256:
                chain.append(names[current])
                current = parents[current]
                guard += 1
            chain.reverse()
            result[gid] = (" / ".join(chain), names[gid])
        return result

    def _export_phrase_sql(self) -> str:
        """Select only the columns the export layout needs.

        ``_phrase_select()`` returns all ``ParValueImp`` columns and joins
        ``Phrases`` for every row; the export uses five metadata columns and
        only needs ``Phrases.Phrase`` when ``ResTable.Phrase`` is empty, which
        the CASE fallback does without a per-row join.  Measured at 500k:
        22.9 s -> 20.2 s for the SQL side (``docs/audit/stack-fit.md`` §5.4).
        """
        columns = []
        for name in ("P_S1", "P_S2", "P_S3", "P_S4", "P_N1"):
            if name in self._param_columns:
                columns.append(f"v.{name} AS {name}")
            else:  # pragma: no cover - the reference schema has all of them
                columns.append(f"NULL AS {name}")
        return (
            "SELECT r.parentID AS group_id, r.PhraseID AS phrase_id, "
            "CASE WHEN r.Phrase <> '' THEN r.Phrase ELSE ("
            "SELECT p.Phrase FROM Phrases p WHERE p.Id = r.PhraseID) END AS cipher, "
            "r.SortOrder AS sort_order, "
            + ", ".join(columns)
            + " FROM ResTable r LEFT JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0"
        )

    def _export_rows(self, group_id: int | None = None, recursive: bool = True) -> Iterator[dict[str, Any]]:
        """Yield export rows straight from a cursor.

        No ``Phrase`` objects and no row list are materialised: rows are
        decrypted and formatted in batches of 1000 as they come off the
        cursor, so peak memory stays flat regardless of project size.
        """
        conn = self._connection()
        paths = self._export_group_paths()
        sql = self._export_phrase_sql()
        params: list[Any] = []
        if group_id is not None:
            ids = self._descendant_ids(int(group_id), RESULT_TAB) if recursive else [int(group_id)]
            if not ids:
                return
            sql += f" AND r.parentID IN ({','.join('?' * len(ids))})"
            params.extend(ids)
        sql += " ORDER BY r.parentID, r.SortOrder, r.id"
        cursor = conn.execute(sql, params)
        while True:
            batch = cursor.fetchmany(1000)
            if not batch:
                break
            for row in batch:
                gid = int(row["group_id"])
                path, name = paths.get(gid, ("", ""))
                volume = row["P_N1"]
                yield {
                    "group_id": gid,
                    "group_path": path,
                    "group_name": name,
                    "phrase": crypto.decrypt_cached(str(row["cipher"] or "")),
                    "language": row["P_S3"] or "",
                    "region": row["P_S2"] or "",
                    "intent": row["P_S1"] or "",
                    "topic": row["P_S4"] or "",
                    "volume": volume if volume is not None else "",
                    "phrase_id": int(row["phrase_id"] or 0),
                    "sort_order": int(row["sort_order"] or 0),
                }

    @contextlib.contextmanager
    def _export_cache(self) -> Iterator[sqlite3.Connection]:
        """Temporarily enlarge the page cache for a bulk export.

        16 MB is the measured knee for a sequential export (500k CSV: 20.2 s
        with the default cache, 10.4 s at 16 MB, no further gain at 64 MB) and
        keeps peak RSS around 75 MB, well under the 150 MB budget.
        """
        conn = self._connection()
        previous = conn.execute("PRAGMA cache_size").fetchone()[0]
        conn.execute("PRAGMA cache_size=-16384")
        try:
            yield conn
        finally:
            conn.execute(f"PRAGMA cache_size={int(previous)}")

    def export_csv(
        self,
        path: str | os.PathLike[str],
        group_id: int | None = None,
        *,
        recursive: bool = True,
    ) -> int:
        """Export phrases to CSV and return the number of rows written.

        Rows are streamed from a cursor, so memory stays flat.

        Args:
            path: Destination file.
            group_id: Restrict the export to a group subtree.
            recursive: Include descendant groups of ``group_id``.
        """
        with self._lock, self._export_cache():
            return exporter.write_csv(path, self._export_rows(group_id, recursive))

    def export_xlsx(
        self,
        path: str | os.PathLike[str],
        group_id: int | None = None,
        *,
        recursive: bool = True,
    ) -> int:
        """Export phrases to XLSX and return the number of rows written.

        The workbook uses openpyxl's write-only mode, so memory is bounded by
        the cache, not by the number of rows.
        """
        with self._lock, self._export_cache():
            return exporter.write_xlsx(path, self._export_rows(group_id, recursive))

    def import_csv(
        self,
        path: str | os.PathLike[str],
        group_id: int,
        column: str | int = 0,
    ) -> int:
        """Import phrases from a CSV file into ``group_id``.

        Args:
            path: CSV file path.
            group_id: Target group.
            column: Zero-based index or header name of the phrase column.

        Returns:
            Number of phrases added (duplicates are skipped).
        """
        with self._lock:
            self._require_write()
            phrases = importer.read_phrases(path, column=column, fmt="csv")
            result = self.add_phrases(group_id, phrases)
            return int(result["added"])

    def import_xlsx(
        self,
        path: str | os.PathLike[str],
        group_id: int,
        column: str | int = 0,
        sheet: str | None = None,
    ) -> int:
        """Import phrases from an XLSX workbook into ``group_id``.

        Returns:
            Number of phrases added (duplicates are skipped).
        """
        with self._lock:
            self._require_write()
            phrases = importer.read_phrases(path, column=column, fmt="xlsx", sheet=sheet)
            result = self.add_phrases(group_id, phrases)
            return int(result["added"])

    def add_left_phrases(
        self,
        texts: Iterable[str],
        *,
        clear: bool = False,
        tab_id: int | None = None,
        group_id: int | None = None,
    ) -> dict[str, Any]:
        """Import phrases into the left pane (unclustered bucket).

        The reference ``Файл → Импорт → Список фраз`` writes only ``Phrases``
        and ``ParValueImp``: ``Cluster = 0`` (unclustered), ``Visible = 1``,
        ``idTab = 1``, ``SortOrder`` 1..N and no ``ResTable`` leaf
        (``oracle-filled.kap``, 3 imported phrases).

        ``tab_id`` выбирает левую вкладку-получатель (оракул спрашивает её
        в «Сбор подсказок»); по умолчанию первая вкладка проекта.

        Args:
            texts: Phrase lines; blank lines are ignored.
            clear: Delete every phrase of the active left tab first (the
                oracle's «Да» answer in the pre-import prompt).
            tab_id: Target clusters tab; must exist and be a left tab.
            group_id: Целевой кластер слева (подсказки с «Группа:фраза»);
                ``None`` — корень вкладки.

        Returns:
            ``{"added": n, "added_row_ids": [...], "skipped": n,
            "skipped_texts": [...]}``, like :meth:`add_phrases`.
        """
        with self._lock:
            conn = self._require_write()
            target_tab = int(tab_id or 1)
            tab_row = conn.execute(
                "SELECT TypeTab FROM Tabs WHERE id = ?", (target_tab,)
            ).fetchone()
            if tab_row is None:
                raise KapError(f"tab {target_tab} not found")
            if int(tab_row[0]) != TAB_TYPE_CLUSTERS:
                raise KapError(f"tab {target_tab} is not a clusters tab")
            target_cluster = int(group_id or 0)
            if target_cluster:
                self._fetch_group_row(target_cluster, CLUSTER_TAB)
            existing = {
                crypto.decrypt_cached(str(row[0]))
                for row in conn.execute("SELECT Phrase FROM Phrases")
            }
            added: list[int] = []
            skipped: list[str] = []
            with transaction(conn):
                if clear:
                    ids = [
                        int(row[0])
                        for row in conn.execute(
                            "SELECT Id FROM Phrases WHERE idTab = ?", (target_tab,)
                        ).fetchall()
                    ]
                    self._purge_phrases(ids)
                    existing = {
                        crypto.decrypt_cached(str(row[0]))
                        for row in conn.execute("SELECT Phrase FROM Phrases")
                    }
                for raw in texts:
                    clean = (raw or "").strip()
                    if not clean:
                        continue
                    if clean in existing:
                        skipped.append(clean)
                        continue
                    encrypted = crypto.encrypt(clean)
                    next_id = (
                        int(
                            conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]
                        )
                        + 1
                    )
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                "WHERE Cluster = ? AND idTab = ?",
                                (target_cluster, target_tab),
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, "
                        "BackColor, Disabled, idTab, SortOrder) "
                        "VALUES (?, ?, ?, 1, 0, -1, 0, ?, ?)",
                        (next_id, encrypted, target_cluster, target_tab, sort_order),
                    )
                    conn.execute(
                        "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                        (next_id, encrypted),
                    )
                    existing.add(clean)
                    added.append(next_id)
            return {
                "added": len(added),
                "added_row_ids": added,
                "skipped": len(skipped),
                "skipped_texts": skipped[:50],
            }

    @staticmethod
    def _param_is_empty(value: Any) -> bool:
        """Пустое/дефолтное значение ParValueImp, которое можно перезаписать."""
        if value is None:
            return True
        if isinstance(value, str):
            return not value.strip() or value == _PARAM_EMPTY_DATE
        return value == 0

    def _write_import_params(
        self,
        conn: sqlite3.Connection,
        phrase_id: int,
        params: Mapping[str, Any],
        *,
        only_empty: bool,
        clear_columns: Iterable[str] | None = None,
    ) -> int:
        """Записать P_* в ParValueImp; ``only_empty`` не трогает непустые.

        ``clear_columns`` — clear-append оракула (``ParamsImport.IsRemoveOld``):
        перед записью новые значения колонок обнуляются до дефолта.
        """
        row = conn.execute("SELECT * FROM ParValueImp WHERE ID = ?", (int(phrase_id),)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                (int(phrase_id), crypto.encrypt(str(params.get("__phrase__", "")))),
            )
            row = conn.execute(
                "SELECT * FROM ParValueImp WHERE ID = ?", (int(phrase_id),)
            ).fetchone()
        available = set(row.keys())
        clears: dict[str, Any] = {}
        for name in clear_columns or ():
            name = str(name).strip().upper()
            if name not in available or name in ("ID", "PHRASE"):
                continue
            if name.endswith("Date"):
                clears[name] = _PARAM_EMPTY_DATE
            elif name.startswith("P_N"):
                clears[name] = 0.0
            else:
                clears[name] = ""
        if clears:
            assignments = ", ".join(f'"{name}" = ?' for name in clears)
            conn.execute(
                f"UPDATE ParValueImp SET {assignments} WHERE ID = ?",
                (*clears.values(), int(phrase_id)),
            )
        updates: dict[str, Any] = {}
        for name, value in params.items():
            name = str(name).strip().upper()
            if name not in available or name in ("ID", "PHRASE"):
                continue
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if only_empty and not self._param_is_empty(row[name]):
                continue
            updates[name] = float(value) if name.startswith("P_N") and not name.endswith("Date") else value
        if not updates:
            return 0
        assignments = ", ".join(f'"{name}" = ?' for name in updates)
        conn.execute(
            f"UPDATE ParValueImp SET {assignments} WHERE ID = ?",
            (*updates.values(), int(phrase_id)),
        )
        return len(updates)

    def import_param_rows(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        target: str = "left",
        group_id: int | None = None,
        pr_update_params: bool = False,
        structure: Sequence[str | None] | None = None,
        update_structure_on_duplicate: bool = False,
        param_names: Mapping[str, str] | None = None,
        param_types: Mapping[str, str] | None = None,
        clear_append: bool = False,
        clear_columns: Iterable[str] | None = None,
        update_param_types: bool = False,
    ) -> dict[str, Any]:
        """Записать «Файл с параметрами» в проект одной транзакцией.

        ``rows`` — результат :func:`keyassort.importer.read_param_rows`:
        ``{"phrase": str, "params": {"P_N1": 5, "P_S3": "en"}}``.  Для
        ``ColumnsSettings`` можно передать ``param_names`` (``NameIn -> имя
        колонки файла``) и ``param_types`` (``нормальное/числовое``).

        Args:
            rows: Строки файла: ``phrase``, ``params``, необязательный
                ``structure``/``path``.
            target: ``left`` — левая вкладка (``Clusters``), ``right`` —
                правая (``ResTable``).
            group_id: Кластер (левая) или группа (правая); ``None`` — корень.
            pr_update_params: Обновлять только пустые/дефолтные P_* при
                дубликате фразы.
            structure: Пути групп по строкам файла (``Cat/Sub``); если ``None``,
                берётся ключ ``structure``/``path`` самой строки.
            update_structure_on_duplicate: Перенести существующую фразу в
                группу/кластер из ``structure``.
            param_names: Имя колонки файла для каждого ``P_*``.
            param_types: Тип колонки (``строковое``/``числовое``/``STR``/``NUM``).
            clear_append: Очистить прежние значения импортируемых колонок
                перед записью (clear-append, оракульный ``IsRemoveOld``).
            clear_columns: Колонки для очистки; по умолчанию — все
                задействованные в файле.
            update_param_types: Обновить ``ColumnsSettings.ParamType`` у
                существующих колонок (data-type override из диалога).

        Returns:
            Счётчики: ``added``, ``skipped``, ``duplicates``, ``empty``,
            ``defective``, ``updated_params``, ``columns_added``,
            ``groups_created``, ``moved``.

        Raises:
            KapError: Неизвестная цель, группа не найдена или проект read-only.
        """
        goal = str(target or "left").strip().casefold()
        if goal in ("left", "clusters", "cluster", "левая"):
            goal = "left"
        elif goal in ("right", "results", "restable", "правая"):
            goal = "right"
        else:
            raise KapError(f"unknown import target {target!r}; expected 'left' or 'right'")

        raw_rows = list(rows)
        prepared: list[dict[str, Any]] = []
        seen: dict[str, dict[str, Any]] = {}
        used_columns: set[str] = set()
        names: dict[str, str] = {
            str(key): str(value)
            for key, value in (getattr(rows, "param_names", None) or {}).items()
        }
        kinds: dict[str, str] = {
            str(key): str(value)
            for key, value in (getattr(rows, "param_types", None) or {}).items()
        }
        names.update({str(key): str(value) for key, value in (param_names or {}).items()})
        kinds.update({str(key): str(value) for key, value in (param_types or {}).items()})
        counters: dict[str, Any] = {
            "added": 0,
            "skipped": 0,
            "duplicates": 0,
            "empty": 0,
            "defective": 0,
            "updated_params": 0,
            "columns_added": 0,
            "groups_created": 0,
            "moved": 0,
        }
        for index, item in enumerate(raw_rows):
            if isinstance(item, str):
                item = {"phrase": item, "params": {}}
            if not isinstance(item, Mapping):
                counters["defective"] += 1
                continue
            # Метаданные колонок могут ехать в самой строке (web/CLI).
            for key in ("param_names", "column_names"):
                extra = item.get(key)
                if isinstance(extra, Mapping):
                    names.update({str(k): str(v) for k, v in extra.items()})
            text = str(item.get("phrase") or "").strip()
            if not text:
                counters["empty"] += 1
                continue
            clean: dict[str, Any] = {}
            defective = False
            for key, value in dict(item.get("params") or {}).items():
                name = str(key).strip().upper()
                match = _IMPORT_PARAM_RE.match(name)
                if match is None or not 1 <= int(match.group(2)) <= 10:
                    if name not in ("ID", "PHRASE"):
                        defective = True
                    continue
                if name not in self._param_columns:
                    counters["defective"] += 1
                    continue
                used_columns.add(name)
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                clean[name] = value
            if defective:
                counters["defective"] += 1
            path = None
            if structure is not None and index < len(structure):
                path = structure[index]
            if path is None:
                path = item.get("structure") or item.get("path")
            path = str(path).strip() if path is not None else ""
            if text in seen:
                counters["duplicates"] += 1
                if pr_update_params:
                    for key, value in clean.items():
                        seen[text]["params"].setdefault(key, value)
                continue
            entry = {"phrase": text, "params": clean, "structure": path}
            seen[text] = entry
            prepared.append(entry)

        conn = self._require_write()
        wipe_columns = sorted(
            {
                str(name).strip().upper()
                for name in (clear_columns or (used_columns if clear_append else ()))
                if str(name).strip()
            }
        )
        with transaction(conn):
            self._register_import_columns(
                conn,
                used_columns,
                names,
                kinds,
                counters,
                update_existing=update_param_types,
            )
            if goal == "left":
                base_id = int(group_id) if group_id is not None else 0
                if base_id:
                    self._fetch_group_row(base_id, CLUSTER_TAB)
            else:
                if group_id is None:
                    row = conn.execute(
                        "SELECT id FROM ResTable WHERE isGroup = 1 AND parentID = 0 "
                        "ORDER BY SortOrder, id LIMIT 1"
                    ).fetchone()
                    base_id = int(row[0]) if row is not None else self._insert_group(
                        "Новая категория", 0, RESULT_TAB
                    )
                else:
                    base_id = int(group_id)
                    self._fetch_group_row(base_id, RESULT_TAB)
            for entry in prepared:
                phrase_id = conn.execute(
                    "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1",
                    (crypto.encrypt(entry["phrase"]),),
                ).fetchone()
                existing = int(phrase_id[0]) if phrase_id is not None else None
                target_group = base_id
                if entry["structure"]:
                    from .formats import _ensure_group_path

                    tab = CLUSTER_TAB if goal == "left" else RESULT_TAB
                    target_group, created, _ = _ensure_group_path(
                        self, entry["structure"], tab, base_id
                    )
                    counters["groups_created"] += created
                if existing is not None:
                    counters["skipped"] += 1
                    if pr_update_params or clear_append:
                        params = dict(entry["params"])
                        params["__phrase__"] = entry["phrase"]
                        counters["updated_params"] += self._write_import_params(
                            conn,
                            existing,
                            params,
                            only_empty=pr_update_params and not clear_append,
                            clear_columns=wipe_columns if clear_append else None,
                        )
                    if update_structure_on_duplicate and entry["structure"]:
                        if goal == "left":
                            next_sort = (
                                int(
                                    conn.execute(
                                        "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                        "WHERE Cluster = ?",
                                        (target_group,),
                                    ).fetchone()[0]
                                )
                                + 1
                            )
                            moved = conn.execute(
                                "UPDATE Phrases SET Cluster = ?, Visible = 1, idTab = 1, "
                                "SortOrder = ? WHERE Id = ? AND (Cluster <> ? OR Visible <> 1)",
                                (target_group, next_sort, existing, target_group),
                            ).rowcount
                            counters["moved"] += max(0, int(moved or 0))
                        else:
                            counters["moved"] += self._move_import_leaf(
                                conn, existing, target_group
                            )
                    continue

                phrase_id = (
                    int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0])
                    + 1
                )
                encrypted = crypto.encrypt(entry["phrase"])
                if goal == "left":
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = ?",
                                (target_group,),
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, ?, 1, 0, -1, 0, 1, ?)",
                        (phrase_id, encrypted, target_group, sort_order),
                    )
                else:
                    sort_order = self._next_phrase_store_sort()
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, -1, 0, 0, -1, 0, 1, ?)",
                        (phrase_id, encrypted, sort_order),
                    )
                conn.execute(
                    "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                    (phrase_id, encrypted),
                )
                params = dict(entry["params"])
                params["__phrase__"] = entry["phrase"]
                counters["updated_params"] += self._write_import_params(
                    conn,
                    phrase_id,
                    params,
                    only_empty=False,
                    clear_columns=wipe_columns if clear_append else None,
                )
                if goal == "right":
                    leaf_sort = self._next_phrase_sort(target_group)
                    conn.execute(
                        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                        "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                        "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
                        (target_group, encrypted, phrase_id, leaf_sort, RESULT_TAB_ID),
                    )
                counters["added"] += 1
        counters["structure_groups"] = counters["groups_created"]
        return counters

    def _move_import_leaf(
        self, conn: sqlite3.Connection, phrase_id: int, group_id: int
    ) -> int:
        """Перенести правый лист фразы в группу, пересчитав SortOrder."""
        row = conn.execute(
            "SELECT id, parentID FROM ResTable WHERE isGroup = 0 AND PhraseID = ? "
            "AND idTab = ? ORDER BY id LIMIT 1",
            (int(phrase_id), RESULT_TAB_ID),
        ).fetchone()
        if row is None:
            sort_order = self._next_phrase_sort(group_id)
            conn.execute(
                "UPDATE Phrases SET Visible = 0 WHERE Id = ?", (int(phrase_id),)
            )
            conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
                (
                    int(group_id),
                    crypto.encrypt(
                        crypto.decrypt_cached(
                            str(
                                conn.execute(
                                    "SELECT Phrase FROM Phrases WHERE Id = ?", (int(phrase_id),)
                                ).fetchone()[0]
                            )
                        )
                    ),
                    int(phrase_id),
                    sort_order,
                    RESULT_TAB_ID,
                ),
            )
            return 1
        old_group = int(row["parentID"])
        conn.execute(
            "UPDATE Phrases SET Visible = 0 WHERE Id = ?", (int(phrase_id),)
        )
        if old_group == int(group_id):
            return 0
        sort_order = self._next_phrase_sort(group_id)
        conn.execute(
            "UPDATE ResTable SET parentID = ?, SortOrder = ? WHERE id = ?",
            (int(group_id), sort_order, int(row["id"])),
        )
        self._renumber_phrases(old_group)
        self._renumber_phrases(int(group_id))
        return 1

    def _register_import_columns(
        self,
        conn: sqlite3.Connection,
        columns: Iterable[str],
        names: Mapping[str, str],
        kinds: Mapping[str, str],
        counters: dict[str, Any],
        *,
        update_existing: bool = False,
    ) -> None:
        """Добавить новые P_* в ColumnsSettings и ColumnsSettingsByTabs.

        ``update_existing`` — data-type override: переписать ``ParamType``
        существующих колонок по типам из диалога импорта.
        """
        if not columns:
            return
        if not db.table_exists(conn, "ColumnsSettings"):
            conn.execute(
                "CREATE TABLE IF NOT EXISTS ColumnsSettings ("
                "ParamName TEXT NOT NULL, ParamType TEXT NOT NULL, NameIn TEXT NOT NULL, "
                "ParamNameNew TEXT DEFAULT '' NOT NULL, GrOper TEXT DEFAULT '' NOT NULL, "
                "prImp BOOLEAN DEFAULT 1 NOT NULL, WSType TEXT DEFAULT '' NOT NULL, "
                "Position INTEGER NOT NULL DEFAULT 0, Visible INTEGER NOT NULL DEFAULT 1, "
                "ColumnType INTEGER NOT NULL DEFAULT 0)"
            )
        if not db.table_exists(conn, "ColumnsSettingsByTabs"):
            conn.execute(
                "CREATE TABLE IF NOT EXISTS ColumnsSettingsByTabs ("
                "IdTab INTEGER, NameIn TEXT NOT NULL, Visible INTEGER NOT NULL DEFAULT 1, "
                "Position INTEGER NOT NULL DEFAULT 0, "
                "AdvancedColumnMode INTEGER DEFAULT 0 NOT NULL)"
            )
        existing = {
            str(row[0]) for row in conn.execute("SELECT NameIn FROM ColumnsSettings")
        }
        position = int(
            conn.execute("SELECT COALESCE(MAX(Position), 0) FROM ColumnsSettings").fetchone()[0]
        )
        tab_ids = [
            int(row[0]) for row in conn.execute("SELECT id FROM Tabs ORDER BY id")
        ] if db.table_exists(conn, "Tabs") else []
        for name in sorted(columns):
            raw_type = str(kinds.get(name, "")).strip().casefold()
            if raw_type in ("числовое", "num", "numeric", "number"):
                param_type = "числовое"
            elif raw_type in ("строковое", "str", "string", "text"):
                param_type = "строковое"
            else:
                param_type = "числовое" if name.startswith("P_N") else "строковое"
            if name in existing:
                if update_existing:
                    conn.execute(
                        "UPDATE ColumnsSettings SET ParamType = ? WHERE NameIn = ?",
                        (param_type, name),
                    )
                continue
            position += 1
            display = str(names.get(name) or name)
            conn.execute(
                "INSERT INTO ColumnsSettings (ParamName, ParamType, NameIn, ParamNameNew, "
                "GrOper, prImp, WSType, Position, Visible, ColumnType) "
                "VALUES (?, ?, ?, ?, '', 1, '', ?, 1, 0)",
                (display, param_type, name, display, position),
            )
            for tab_id in tab_ids:
                conn.execute(
                    "INSERT INTO ColumnsSettingsByTabs (IdTab, NameIn, Visible, Position, "
                    "AdvancedColumnMode) VALUES (?, ?, 1, ?, 0)",
                    (tab_id, name, position),
                )
            existing.add(name)
            counters["columns_added"] += 1

    def import_phrases(
        self,
        path: str | os.PathLike[str],
        group_id: int | None = None,
        column: str | int = 0,
        fmt: str | None = None,
        sheet: str | None = None,
        *,
        encoding: str = "utf-8-sig",
        clear: bool = False,
    ) -> dict[str, Any]:
        """Import phrases from TXT/CSV/XLSX and return a detailed summary.

        Args:
            path: Source file.
            group_id: Right-pane group to receive the phrases; ``None``
                imports into the left pane (``add_left_phrases``), matching
                ``Файл → Импорт → Список фраз``.
            column: Column index or header name holding the phrase text.
            fmt: ``csv``/``tsv``/``txt``/``xlsx`` override (default: by suffix).
            sheet: Worksheet name for XLSX.
            encoding: Text encoding for TXT/CSV (oracle asks UTF-8/Win-1251).
            clear: Replace the phrases of the active left tab first.
        """
        with self._lock:
            self._require_write()
            phrases = importer.read_phrases(
                path, column=column, fmt=fmt, sheet=sheet, encoding=encoding
            )
            if group_id is None:
                return self.add_left_phrases(phrases, clear=clear)
            return self.add_phrases(int(group_id), phrases)

    # ------------------------------------------------------------------
    # languages
    # ------------------------------------------------------------------
    def _language_groups_info(self) -> tuple[list[languages.GroupLanguageInfo], dict[str, int]]:
        categories = self._language_category_ids()
        category_ids = set(categories.values())
        counts = self._group_language_counts()
        rows = self._load_group_rows(RESULT_TAB)
        parents = {int(row["id"]): int(row["parentID"]) for row in rows}
        infos: list[languages.GroupLanguageInfo] = []
        for row in rows:
            gid = int(row["id"])
            if gid in category_ids:
                continue
            name = self._row_name(row)
            parent = parents.get(gid, 0)
            assigned = None
            for code, cid in categories.items():
                if cid == parent:
                    assigned = code
                    break
            infos.append(
                languages.GroupLanguageInfo(
                    id=gid,
                    name=name,
                    parent_id=parent,
                    assigned=assigned,
                    counts=counts.get(gid, {}),
                )
            )
        return infos, categories

    def split_mixed_languages(self, min_phrases: int = 5) -> dict[str, Any]:
        """Split groups that mix several languages into per-language subgroups.

        This is a port of ``kap_split_mixed_groups.py``.  A subgroup is only
        created when it would hold at least ``min_phrases`` phrases and the
        source group keeps at least ``min_phrases`` phrases in its own
        language; small slices stay where they are.

        When the project already uses top-level language categories
        (``АНГЛИЙСКИЙ`` …), the new subgroups are placed under the matching
        category and missing categories are created.  Otherwise the subgroups
        are created next to the source group.

        Args:
            min_phrases: Minimum size of a created or remaining group.

        Returns:
            A summary with ``groups_split``, ``groups_created``,
            ``phrases_moved`` and the executed ``plans``.

        Raises:
            KapError: If a post-condition fails (the transaction is rolled
                back) or the project is read-only.
        """
        with self._lock:
            conn = self._require_write()
            if min_phrases < 1:
                raise KapError("min_phrases must be >= 1")
            infos, categories = self._language_groups_info()
            plans = languages.plan_split(infos, min_phrases=min_phrases)
            summary: dict[str, Any] = {
                "min_phrases": int(min_phrases),
                "groups_examined": len(infos),
                "groups_split": len(plans),
                "groups_created": 0,
                "phrases_moved": 0,
                "created_categories": {},
                "plans": [plan.to_dict() for plan in plans],
            }
            if not plans:
                return summary

            use_categories = bool(categories)
            before_phrases = self._count("SELECT count(*) FROM ResTable WHERE isGroup = 0")
            backup = self.make_backup()
            summary["backup"] = str(backup)

            new_groups: dict[tuple[int, str], int] = {}
            with transaction(conn):
                if use_categories:
                    needed = {
                        code for plan in plans for code in plan.targets if code not in categories
                    }
                    for code in languages.LANG_ORDER:
                        if code not in needed:
                            continue
                        created = self._insert_group(languages.language_label(code), 0, RESULT_TAB)
                        categories[code] = created
                        summary["created_categories"][code] = created
                for plan in plans:
                    source_row = self._fetch_group_row(plan.group_id, RESULT_TAB)
                    source_parent = int(source_row["parentID"])
                    for code, expected in plan.targets.items():
                        target_parent = categories.get(code) if use_categories else None
                        if target_parent is None:
                            target_parent = source_parent
                        key = (target_parent, code, plan.group_id)
                        if key not in new_groups:
                            new_groups[key] = self._insert_group(
                                plan.new_group_name(code), target_parent, RESULT_TAB
                            )
                            summary["groups_created"] += 1
                        new_id = new_groups[key]
                        row_ids = [
                            int(row[0])
                            for row in conn.execute(
                                "SELECT r.id FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID "
                                "LEFT JOIN ParValueImp v ON v.ID = p.Id "
                                "WHERE r.isGroup = 0 AND r.parentID = ? AND v.P_S3 = ?",
                                (plan.group_id, code),
                            )
                        ]
                        for start in range(0, len(row_ids), 500):
                            chunk = row_ids[start : start + 500]
                            conn.execute(
                                f"UPDATE ResTable SET parentID = ? WHERE id IN "
                                f"({','.join('?' * len(chunk))})",
                                [new_id, *chunk],
                            )
                        summary["phrases_moved"] += len(row_ids)
                        if len(row_ids) != expected:
                            raise KapError(
                                f"split of group {plan.group_id}: expected {expected} {code} phrases, "
                                f"moved {len(row_ids)}"
                            )
                        self._renumber_phrases(new_id)
                    self._renumber_phrases(plan.group_id)

                after_phrases = self._count("SELECT count(*) FROM ResTable WHERE isGroup = 0")
                if after_phrases != before_phrases:
                    raise KapError(
                        f"phrase count changed during split: {before_phrases} -> {after_phrases}"
                    )
                for plan in plans:
                    remaining = self._count(
                        "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND parentID = ?",
                        (plan.group_id,),
                    )
                    if remaining < min_phrases:
                        raise KapError(
                            f"group {plan.group_id} left with {remaining} phrases "
                            f"(< {min_phrases}) after split"
                        )
            summary["backup"] = str(backup)
            return summary

    def organize_by_language(self, dry_run: bool = False) -> dict[str, Any]:
        """Group top-level result groups by language.

        This is a port of ``kap_language_groups.py``: every top-level group
        that is not already a language category is moved under the category of
        its detected language, creating missing categories.

        Args:
            dry_run: Only compute the plan and do not write anything.

        Returns:
            A summary with the planned and performed moves.
        """
        with self._lock:
            tab = RESULT_TAB
            categories = self._language_category_ids()
            rows = self._load_group_rows(tab)
            counts = self._group_language_counts()
            moves: list[dict[str, Any]] = []
            for row in rows:
                gid = int(row["id"])
                if int(row["parentID"]) != 0 or gid in categories.values():
                    continue
                name = self._row_name(row)
                code = languages.detect_language(name, counts.get(gid, {}))
                moves.append(
                    {
                        "group_id": gid,
                        "name": name,
                        "language": code,
                        "label": languages.language_label(code),
                    }
                )
            distribution: dict[str, int] = defaultdict(int)
            for move in moves:
                distribution[move["language"]] += 1
            summary: dict[str, Any] = {
                "dry_run": bool(dry_run),
                "groups": len(moves),
                "distribution": dict(distribution),
                "missing_categories": [
                    code for code in languages.LANG_ORDER if code not in categories
                ],
                "moves": moves,
            }
            if dry_run or not moves:
                return summary

            conn = self._require_write()
            backup = self.make_backup()
            summary["backup"] = str(backup)
            created: dict[str, int] = {}
            with transaction(conn):
                for code in languages.LANG_ORDER:
                    if code in categories:
                        continue
                    created[code] = self._insert_group(
                        languages.language_label(code), 0, RESULT_TAB
                    )
                    categories[code] = created[code]
                for index, code in enumerate(languages.LANG_ORDER, start=1):
                    conn.execute(
                        "UPDATE ResTable SET SortOrder = ? WHERE id = ? AND isGroup = 1",
                        (index, categories[code]),
                    )
                per_language: dict[str, int] = defaultdict(int)
                for move in moves:
                    code = move["language"]
                    per_language[code] += 1
                    conn.execute(
                        "UPDATE ResTable SET parentID = ?, SortOrder = ? WHERE id = ? AND isGroup = 1",
                        (categories[code], per_language[code], move["group_id"]),
                    )
                for parent in categories.values():
                    self._renumber_groups(RESULT_TAB, parent)
            summary["created_categories"] = created
            summary["moved"] = len(moves)
            return summary

    # ------------------------------------------------------------------
    # maintenance
    # ------------------------------------------------------------------
    def validate(self) -> dict[str, Any]:
        """Run integrity and invariant checks and return the report."""
        with self._lock:
            return validate_database(self._connection(), path=str(self.path))

    def vacuum(self) -> None:
        """Rebuild the database file, reclaiming free pages.

        A ``.bak`` copy is created first.  ``VACUUM`` cannot run inside a
        transaction, so any open transaction is committed beforehand.

        Raises:
            KapError: If the project is read-only or ``VACUUM`` fails.
        """
        with self._lock:
            conn = self._require_write()
            if conn.in_transaction:
                conn.execute("COMMIT")
            self.make_backup()
            try:
                conn.execute("VACUUM")
            except sqlite3.Error as exc:
                raise KapError(f"vacuum failed: {exc}") from exc
