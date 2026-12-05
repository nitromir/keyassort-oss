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

import re
import sqlite3
import urllib.parse
from pathlib import Path
from typing import Any, Iterable, Mapping

from keyassort import crypto, db

#: Global stop-word lists live in ``SettingsDB`` (vendor ``StopWordsDAL``
#: uses ``SettingsDAL.ConnectionSettings`` when ``StopWordsGlobal`` is on).
#: The project keeps its local copies in the same two tables.
_STOP_WORDS_TAB_DDL = (
    "CREATE TABLE IF NOT EXISTS StopWordsTab ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,"
    " Name TEXT NOT NULL)"
)
_STOP_WORDS_DDL = (
    "CREATE TABLE IF NOT EXISTS StopWords ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,"
    " TabId INTEGER NOT NULL,"
    " Name TEXT NOT NULL,"
    " FOREIGN KEY (TabId) REFERENCES StopWordsTab(id) ON DELETE CASCADE)"
)
_WORD_SPLIT_RE = re.compile(r"[\r\n,;]+")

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


# ---------------------------------------------------------------------------
# global stop-word lists (vendor ``StopWordsDAL`` over ``SettingsDB``)
# ---------------------------------------------------------------------------


def _split_words(words: str | Iterable[str]) -> list[str]:
    if isinstance(words, str):
        return [item.strip() for item in _WORD_SPLIT_RE.split(words) if item.strip()]
    return [str(item).strip() for item in words if str(item).strip()]


def _stop_connection(path: str | Path) -> sqlite3.Connection:
    conn = connect(path, readonly=False)
    if conn is None:
        raise ValueError("SettingsDB не найден")
    conn.execute(_STOP_WORDS_TAB_DDL)
    conn.execute(_STOP_WORDS_DDL)
    return conn


def stop_word_lists(path: str | Path) -> list[dict[str, Any]]:
    """Return global lists from ``SettingsDB`` with their words."""
    conn = connect(path)
    if conn is None:
        return []
    try:
        if not db.table_exists(conn, "StopWordsTab"):
            return []
        words: dict[int, list[str]] = {}
        if db.table_exists(conn, "StopWords"):
            for row in conn.execute("SELECT TabId, Name FROM StopWords ORDER BY id"):
                words.setdefault(int(row[0]), []).append(str(row[1]))
        return [
            {
                "id": int(row[0]),
                "name": str(row[1]),
                "count": len(words.get(int(row[0]), [])),
                "words": words.get(int(row[0]), []),
            }
            for row in conn.execute("SELECT id, Name FROM StopWordsTab ORDER BY id")
        ]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def create_stop_word_list(path: str | Path, name: str) -> int:
    """Create a global stop-word list; return its id."""
    clean = (name or "").strip()
    if not clean:
        raise ValueError("Имя списка пустое")
    conn = _stop_connection(path)
    try:
        cursor = conn.execute("INSERT INTO StopWordsTab (Name) VALUES (?)", (clean,))
        conn.commit()
        return int(cursor.lastrowid or 0)
    finally:
        conn.close()


def delete_stop_word_list(path: str | Path, list_id: int) -> int:
    """Delete a global list with its words; return rows removed."""
    conn = _stop_connection(path)
    try:
        conn.execute("DELETE FROM StopWords WHERE TabId = ?", (int(list_id),))
        removed = conn.execute(
            "DELETE FROM StopWordsTab WHERE id = ?", (int(list_id),)
        ).rowcount
        conn.commit()
        return int(removed or 0)
    finally:
        conn.close()


def add_stop_words(path: str | Path, list_id: int, words: str | Iterable[str]) -> int:
    """Add words to a global list, skipping case-insensitive duplicates."""
    batch = _split_words(words)
    if not batch:
        return 0
    conn = _stop_connection(path)
    try:
        if conn.execute(
            "SELECT 1 FROM StopWordsTab WHERE id = ? LIMIT 1", (int(list_id),)
        ).fetchone() is None:
            raise ValueError(f"Список {list_id} не найден")
        existing = {
            str(row[0]).casefold()
            for row in conn.execute(
                "SELECT Name FROM StopWords WHERE TabId = ?", (int(list_id),)
            )
        }
        added = 0
        for word in batch:
            key = word.casefold()
            if key in existing:
                continue
            conn.execute(
                "INSERT INTO StopWords (TabId, Name) VALUES (?, ?)",
                (int(list_id), word),
            )
            existing.add(key)
            added += 1
        conn.commit()
        return added
    finally:
        conn.close()


def remove_stop_words(
    path: str | Path, list_id: int, words: str | Iterable[str]
) -> int:
    """Remove words from a global list; return the number of rows deleted."""
    wanted = {word.casefold() for word in _split_words(words)}
    if not wanted:
        return 0
    conn = _stop_connection(path)
    try:
        ids = [
            int(row[0])
            for row in conn.execute(
                "SELECT id, Name FROM StopWords WHERE TabId = ?", (int(list_id),)
            )
            if str(row[1]).casefold() in wanted
        ]
        deleted = 0
        for word_id in ids:
            deleted += int(
                conn.execute("DELETE FROM StopWords WHERE id = ?", (word_id,)).rowcount
                or 0
            )
        conn.commit()
        return deleted
    finally:
        conn.close()
