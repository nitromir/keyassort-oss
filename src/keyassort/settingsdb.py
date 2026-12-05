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
import urllib.parse
from pathlib import Path
from typing import Any, Iterable, Mapping

from keyassort import crypto, db

#: ``ProxyList.TypeProxy`` values (vendor enum ``ProxyType``).  Type 1
#: (HTTPS) is still addressed over plain HTTP CONNECT, like the vendor client.
_PROXY_SCHEMES = {0: "http", 1: "http", 2: "socks4", 3: "socks5"}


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
    requests through it.  The web settings panel shows the pool size, while
    :func:`collection_proxies` builds the actual URLs for the collector.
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


def collection_proxies(
    path: str | Path, *, include_socks: bool = False
) -> list[str]:
    """Return usable proxy URLs for the collector, in ``ProxyList`` order.

    The vendor rotates the pool through ``XMLRiver.GetProxyGoogle()`` /
    ``GetProxyYandex()`` (decompiled.cs 33425/33437) and passes one
    ``Proxy in_proxy`` into every parser request (77248, 77581, 79807).
    ``DataCollectionSettings.ProxyIdFor* = -1`` means automatic selection.

    ``TypeProxy`` follows the vendor enum ``ProxyType`` (HTTP, HTTPS,
    SOCKS4, SOCKS5).  Only rows with ``isWorking = 1`` are returned; SOCKS
    entries are skipped because Python's stdlib transport has no SOCKS
    client (pass ``include_socks=True`` for a custom transport).
    """
    conn = connect(path)
    if conn is None:
        return []
    try:
        if not db.table_exists(conn, "ProxyList"):
            return []
        rows = conn.execute(
            "SELECT IP, Port, Login, Password, TypeProxy FROM ProxyList "
            "WHERE isWorking = 1 ORDER BY ID"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    result: list[str] = []
    for ip, port, login, password, type_proxy in rows:
        host = str(ip or "").strip()
        port_text = str(port or "").strip()
        if not host or not port_text:
            continue
        try:
            scheme = _PROXY_SCHEMES.get(int(type_proxy or 0), "http")
        except (TypeError, ValueError):
            scheme = "http"
        if scheme.startswith("socks") and not include_socks:
            continue
        auth = ""
        user = str(login or "").strip()
        if user:
            auth = urllib.parse.quote(user, safe="")
            if password:
                auth += ":" + urllib.parse.quote(str(password), safe="")
            auth += "@"
        result.append(f"{scheme}://{auth}{host}:{port_text}")
    return result


def proxy_enabled(path: str | Path) -> bool:
    """Return the vendor ``prUseProxy`` switch from ``Params``."""
    value = read_params(path, ["prUseProxy"]).get("prUseProxy", "")
    return str(value).strip().lower() not in ("", "0", "false", "no", "off")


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
