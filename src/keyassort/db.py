"""Low-level SQLite helpers for KeyAssort ``.kap`` databases.

The module owns the parts of the storage layer that are independent of the
KeyAssort domain model: opening connections (read-only or read/write),
creating timestamped backups, running transactions and introspecting the
schema.  Everything domain specific lives in :mod:`keyassort.kap`.
"""

from __future__ import annotations

import contextlib
import itertools
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Sequence
from urllib.parse import quote as _url_quote

__all__ = [
    "CLUSTER_TAB",
    "CLUSTER_TAB_ID",
    "PERFORMANCE_INDEXES",
    "RESULT_TAB",
    "RESULT_TAB_ID",
    "REQUIRED_TABLES",
    "KapDatabaseError",
    "KapError",
    "backup_path",
    "ensure_performance_indexes",
    "make_backup",
    "normalize_tab",
    "open_connection",
    "scalar",
    "table_columns",
    "table_exists",
    "table_for_tab",
    "tab_id_for_tab",
    "transaction",
]

#: Tab name for the results tree (``ResTable``).
RESULT_TAB = "results"
#: Tab name for the cluster tree (``Clusters``).
CLUSTER_TAB = "clusters"
#: ``ResTable.idTab`` value used by KeyAssort for result rows.
RESULT_TAB_ID = 2
#: ``Clusters.idTab`` value used by KeyAssort for cluster rows.
CLUSTER_TAB_ID = 1

_TABLE_FOR_TAB = {RESULT_TAB: "ResTable", CLUSTER_TAB: "Clusters"}
_TAB_ID_FOR_TAB = {RESULT_TAB: RESULT_TAB_ID, CLUSTER_TAB: CLUSTER_TAB_ID}

#: Tables that must exist for a file to be treated as a ``.kap`` project.
REQUIRED_TABLES: tuple[str, ...] = (
    "ResTable",
    "Phrases",
    "ParValueImp",
    "Clusters",
    "Properties",
)

#: Additive indexes that make the library's import and read paths linear.
#:
#: ``Phrases(Phrase)`` turns the per-row duplicate lookup in ``_ensure_phrase``
#: from a full table scan into an index seek; the two composite indexes turn
#: the per-row ``MAX(SortOrder)`` probes and the ordered group/pagination
#: queries into index scans.  Measured in ``docs/audit/stack-fit.md`` §4.3:
#: the import path goes from 4.4 to ~13,000 rows/s at 500k phrases.
#:
#: The ``ka_`` prefix keeps them distinguishable from KeyAssort's own indexes
#: (``idxParID``, ``ind_cluster``, ...).  They are **not** created on open:
#: writing them into a vendor file changes its ``sqlite_master`` and breaks
#: byte-level parity.  Call :func:`ensure_performance_indexes` explicitly for
#: bulk imports when throughput matters more than a vendor-identical file.
PERFORMANCE_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ka_phrases_phrase", "Phrases", "Phrase"),
    ("ka_phrases_cluster_sort", "Phrases", "Cluster, SortOrder"),
    ("ka_res_parent_sort", "ResTable", "parentID, SortOrder"),
)

_SAVEPOINT_COUNTER = itertools.count()
_SAVEPOINT_LOCK = threading.Lock()


class KapError(Exception):
    """Base error for all keyassort-oss operations."""


class KapDatabaseError(KapError):
    """Raised for schema, connection and transaction problems."""


def normalize_tab(tab: str | None) -> str:
    """Validate and normalize a tab selector.

    Args:
        tab: ``"results"``, ``"clusters"`` or ``None`` (defaults to results).

    Returns:
        Either ``"results"`` or ``"clusters"``.

    Raises:
        KapDatabaseError: If ``tab`` is not a supported selector.
    """
    value = (tab or RESULT_TAB).strip().lower()
    aliases = {
        "results": RESULT_TAB,
        "result": RESULT_TAB,
        "restable": RESULT_TAB,
        "res": RESULT_TAB,
        "clusters": CLUSTER_TAB,
        "cluster": CLUSTER_TAB,
    }
    try:
        return aliases[value]
    except KeyError:
        raise KapDatabaseError(f"unknown tab {tab!r}; expected 'results' or 'clusters'") from None


def table_for_tab(tab: str) -> str:
    """Return the SQLite table backing ``tab``."""
    return _TABLE_FOR_TAB[normalize_tab(tab)]


def tab_id_for_tab(tab: str) -> int:
    """Return the ``idTab`` value KeyAssort uses for ``tab``."""
    return _TAB_ID_FOR_TAB[normalize_tab(tab)]


def _file_uri(path: Path, mode: str) -> str:
    absolute = path.resolve().as_posix()
    return f"file:{_url_quote(absolute, safe='/:')}?mode={mode}"


def open_connection(path: str | os.PathLike[str], readonly: bool = False) -> sqlite3.Connection:
    """Open a SQLite connection to a ``.kap`` database.

    Args:
        path: Path to the ``.kap`` file.
        readonly: Open with ``mode=ro`` so the file cannot be modified.

    Returns:
        A connection in autocommit mode (``isolation_level=None``) with
        ``sqlite3.Row`` rows, foreign keys enabled and a busy timeout.
        Transactions must be started explicitly with :func:`transaction`.

    Raises:
        KapDatabaseError: If the file does not exist or cannot be opened.
    """
    target = Path(path).expanduser()
    if not target.exists():
        raise KapDatabaseError(f"project not found: {target}")
    if target.is_dir():
        raise KapDatabaseError(f"project path is a directory: {target}")
    try:
        if readonly:
            conn = sqlite3.connect(
                _file_uri(target, "ro"),
                uri=True,
                timeout=30.0,
                isolation_level=None,
                check_same_thread=False,
            )
        else:
            conn = sqlite3.connect(
                str(target),
                timeout=30.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.execute("PRAGMA journal_mode=DELETE")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        # 8 MB page cache instead of the 2 MB default: the FTS-assisted search
        # and the paginated read paths do many small row lookups, and at 500k
        # rows the default cache turns them into file reads (measured 14.4 ms
        # -> 7.5 ms for a warm search, +8 MB RSS).
        conn.execute("PRAGMA cache_size=-8192")
    except sqlite3.Error as exc:
        raise KapDatabaseError(f"cannot open {target}: {exc}") from exc
    return conn


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    """Return ``True`` when ``name`` exists as a table or view."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ? LIMIT 1",
        (name,),
    ).fetchone()
    return row is not None


def table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    """Return the column names of ``table`` in declaration order."""
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [str(row["name"]) for row in rows]


def missing_tables(conn: sqlite3.Connection, required: Sequence[str] = REQUIRED_TABLES) -> list[str]:
    """Return the tables from ``required`` that are absent from the database."""
    return [name for name in required if not table_exists(conn, name)]


def ensure_performance_indexes(conn: sqlite3.Connection) -> list[str]:
    """Create the additive :data:`PERFORMANCE_INDEXES` that are still missing.

    Explicit opt-in: :class:`~keyassort.kap.KapProject` no longer calls this on
    open, because the extra ``ka_*`` indexes change a vendor file's
    ``sqlite_master``.  Bulk import paths may call it themselves.  Each index
    is created with ``IF NOT EXISTS``, so the call is idempotent.

    Args:
        conn: Writable connection to a ``.kap`` database.

    Returns:
        Names of the indexes created by this call (empty when all existed).

    Raises:
        sqlite3.Error: If an index cannot be created (for example when the
            file is locked by another writer past the busy timeout).
    """
    existing = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }
    created: list[str] = []
    for name, table, columns in PERFORMANCE_INDEXES:
        if name in existing or not table_exists(conn, table):
            continue
        conn.execute(f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}" ({columns})')
        created.append(name)
    return created


def backup_path(path: str | os.PathLike[str], tag: str = "") -> Path:
    """Build a unique ``<kap>.bak[-tag]-<timestamp>`` path next to ``path``."""
    target = Path(path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = f".bak-{tag}-{stamp}" if tag else f".bak-{stamp}"
    candidate = target.with_name(target.name + suffix)
    counter = 1
    while candidate.exists():
        candidate = target.with_name(f"{target.name}{suffix}-{counter}")
        counter += 1
    return candidate


def make_backup(path: str | os.PathLike[str], tag: str = "") -> Path:
    """Copy the project file to a timestamped ``.bak`` sibling.

    Args:
        path: Path of the ``.kap`` file to back up.
        tag: Optional label inserted into the backup name (for example
            ``"split"`` or ``"vacuum"``).

    Returns:
        The path of the created backup.

    Raises:
        KapDatabaseError: If the copy fails.
    """
    source = Path(path)
    destination = backup_path(source, tag)
    try:
        shutil.copy2(source, destination)
    except OSError as exc:
        raise KapDatabaseError(f"cannot create backup {destination}: {exc}") from exc
    return destination


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    """Run a block inside a transaction, rolling back on any exception.

    Nested use is supported through savepoints, so high-level operations can
    call each other without managing transaction state.

    Args:
        conn: Open connection created by :func:`open_connection`.
        immediate: Use ``BEGIN IMMEDIATE`` (default) so write locks are taken
            up front and concurrent writers fail fast instead of deadlocking.

    Yields:
        The same connection.

    Raises:
        KapDatabaseError: If the transaction cannot be started or committed.
    """
    if conn.in_transaction:
        with _SAVEPOINT_LOCK:
            savepoint = f"ka_sp_{next(_SAVEPOINT_COUNTER)}"
        conn.execute(f"SAVEPOINT {savepoint}")
        try:
            yield conn
        except BaseException:
            conn.execute(f"ROLLBACK TO {savepoint}")
            conn.execute(f"RELEASE {savepoint}")
            raise
        else:
            conn.execute(f"RELEASE {savepoint}")
        return

    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    except sqlite3.Error as exc:
        raise KapDatabaseError(f"cannot start transaction: {exc}") from exc
    try:
        yield conn
    except BaseException:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise
    try:
        conn.execute("COMMIT")
    except sqlite3.Error as exc:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise KapDatabaseError(f"cannot commit transaction: {exc}") from exc


def scalar(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> Any:
    """Execute ``sql`` and return the first column of the first row."""
    row = conn.execute(sql, tuple(params)).fetchone()
    return None if row is None else row[0]
