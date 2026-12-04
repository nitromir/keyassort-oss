"""Read-only access to the vendor's global settings database.

KeyAssort keeps everything that is not project-state in
``%LOCALAPPDATA%/KeyAssort/Settings/SettingsDB.db``: collector credentials
(``Params``), the proxy pool (``ProxyList``) and the notification archive
(``Notice``).  The project ``.kap`` file does not contain those tables.

This module is intentionally small and dependency-free.  Every function
tolerates a missing file or a missing table and returns an empty result, which
is what the web UI needs on a machine that never ran the vendor application.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from keyassort import crypto, db


def connect(path: str | Path, *, readonly: bool = True) -> sqlite3.Connection | None:
    """Open ``SettingsDB.db``; ``None`` when the file does not exist.

    The vendor database is a plain SQLite file with no encryption, so the
    standard library is enough.  Read-only connections use ``mode=ro`` and
    never create the file as a side effect.
    """
    database = Path(path)
    if not database.is_file():
        return None
    try:
        if readonly:
            return sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
        return sqlite3.connect(database)
    except sqlite3.Error:
        return None


def close(conn: sqlite3.Connection | None) -> None:
    if conn is not None:
        conn.close()


def proxy_pool(path: str | Path) -> list[dict[str, Any]]:
    """Return the proxies stored in ``ProxyList`` without their passwords.

    The vendor settings dialog edits this table and its collectors route
    requests through it.  The web client does not use the pool today, but
    showing its real size keeps the Proxy settings panel honest instead of
    pretending that no pool exists.
    """
    conn = connect(path)
    if conn is None:
        return []
    try:
        if not db.table_exists(conn, "ProxyList"):
            return []
        rows = conn.execute(
            "SELECT ID, IP, Port, TypeProxy, isWorking, cntCaptchas, ReasonOff "
            "FROM ProxyList ORDER BY ID"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [
        {
            "id": int(row[0]),
            "ip": str(row[1] or ""),
            "port": str(row[2] or ""),
            "type": int(row[3] or 0),
            "working": bool(row[4]),
            "captchas": int(row[5] or 0),
            "reason_off": str(row[6] or ""),
        }
        for row in rows
    ]


def proxy_summary(path: str | Path) -> dict[str, Any]:
    """Compact proxy status for the settings dialog."""
    pool = proxy_pool(path)
    return {
        "available": Path(path).is_file(),
        "count": len(pool),
        "working": sum(1 for item in pool if item["working"]),
        "used_by_web": False,
    }


def write_params(
    path: str | Path,
    values: Mapping[str, Any],
    *,
    encrypt: bool = True,
) -> bool:
    """Mirror parameters into ``SettingsDB.Params`` like ``Parameter.SaveToDb``.

    The vendor's ``Parameter<T>.SaveToDb`` writes the value both to the
    project ``Properties`` table and to the global settings database.  Values
    in ``Params`` are encrypted with the same cipher as project text (see
    ``crypto.encrypt``), so the vendor application can read them back.

    Returns ``False`` when the database or the ``Params`` table does not
    exist; the caller must not treat that as a project-save failure.
    """
    conn = connect(path, readonly=False)
    if conn is None:
        return False
    try:
        if not db.table_exists(conn, "Params"):
            return False
        for name, value in values.items():
            text = "" if value is None else str(value)
            stored = crypto.encrypt(text) if encrypt else text
            conn.execute(
                "INSERT OR REPLACE INTO Params (ParamName, ParamValue) VALUES (?, ?)",
                (str(name), stored),
            )
        conn.commit()
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return True


def read_params(path: str | Path, names: Iterable[str]) -> dict[str, str]:
    """Decrypt the requested ``Params`` rows, tolerating missing rows."""
    conn = connect(path)
    if conn is None:
        return {}
    wanted = [str(name) for name in names]
    if not wanted:
        return {}
    try:
        if not db.table_exists(conn, "Params"):
            return {}
        marks = ",".join("?" for _ in wanted)
        rows = conn.execute(
            f"SELECT ParamName, ParamValue FROM Params WHERE ParamName IN ({marks})",
            wanted,
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {
        str(name): crypto.decrypt_text(str(value)) for name, value in rows
    }
