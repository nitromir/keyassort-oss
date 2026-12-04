"""SERP snapshot storage for KeyAssort ``.kap`` projects.

Tables owned by this module: ``SprUrls`` (collected positions), ``UrlsAll``
(URL directory) and ``ListUrls`` (pinned URLs).

``SprUrls.SearchSystem`` mapping, verified against the reference project
``bozzone.kap`` (KeyAssort 3.2.5):

======  ======
value   engine
======  ======
1       Yandex
2       Google
======  ======

``bozzone.kap`` contains 278,000 ``SprUrls`` rows, all ``SearchSystem = 2``
(Google), ``npp`` 1..20, 20 rows per phrase; no Yandex rows were collected.
The ``1 = Yandex`` half of the mapping comes from ``docs/schema.sql`` and the
separate Google/Yandex tabs in the KeyAssort UI
(``docs/audit/keyassort-ui-map.md``).

Import accepts the KeyAssort "С данными о поисковой выдаче" shape (a phrase
column plus ``URL1..URLn``) and the long shape written by
:meth:`SerpRepository.export_csv` (``phrase, position, url, engine``).

Conscious deviations, kept explicit:

* ``import_csv`` always skips invalid URLs and collapses repeated hosts per
  phrase.  IO-13 ("Ignore invalid URLs") is a UI toggle; this layer has one
  mode.
* ``export_csv`` writes every stored position by default.  The UI setting
  "ТОП для экспорта поисковой выдачи" defaults to 100; pass ``top_n=100`` to
  match it.
* New phrases created by an import are ``Visible = 1`` and ``Cluster = -1``:
  they are not placed in ``ResTable``, so KeyAssort shows them in the cluster
  tab (``docs/kap-format.md`` §5.2 item 16).
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlsplit, urlunsplit

from . import crypto, db, exporter
from .db import KapError, transaction

__all__ = [
    "ENGINE_IDS",
    "SerpError",
    "SerpRepository",
    "import_serp_urls",
    "inspect_serp_file",
    "read_serp_rows",
]

#: ``SprUrls.SearchSystem`` values used by KeyAssort.
ENGINE_IDS: dict[str, int] = {"yandex": 1, "google": 2}
_ENGINE_NAMES = {value: name for name, value in ENGINE_IDS.items()}
_ENGINE_ALIASES = {
    "yandex": 1,
    "яндекс": 1,
    "ya": 1,
    "y": 1,
    "1": 1,
    "google": 2,
    "гугл": 2,
    "g": 2,
    "2": 2,
}

_EXPORT_COLUMNS = (
    ("phrase", "phrase"),
    ("position", "position"),
    ("url", "url"),
    ("engine", "engine"),
)

_PHRASE_HEADERS = {
    "phrase",
    "phrases",
    "keyword",
    "keywords",
    "key",
    "запрос",
    "фраза",
    "фразы",
    "ключ",
    "ключевое слово",
    "ключевая фраза",
    "поисковый запрос",
    "кластер/фраза",
    "cluster/phrase",
}
_URL_HEADER = re.compile(
    r"^(?:url|link|ссылка|позиция|top|поз)\.?\s*[_\-]?\s*(\d+)$", re.IGNORECASE
)
_LONG_URL_HEADERS = {"url", "link", "ссылка", "адрес", "address"}
_POSITION_HEADERS = {"position", "позиция", "позиция в выдаче", "npp", "поз"}
_ENGINE_HEADERS = {
    "engine",
    "searchsystem",
    "search system",
    "поисковая система",
    "пс",
    "система",
}
_META_HEADERS = {
    "group",
    "group_id",
    "group_path",
    "group_name",
    "cluster",
    "language",
    "region",
    "volume",
    "phrase_id",
    "sort_order",
    "comment",
    "группа",
    "язык",
    "регион",
    "частотность",
    "комментарий",
    "кластер",
}
_SKIP_URLS = {"", "-", "—", "–", "n/a", "na", "none", "нет"}


class SerpError(KapError):
    """Raised for SERP data problems (bad engine, missing tables, bad file)."""


def _engine_id(engine: str | int) -> int:
    key = str(engine).strip().casefold()
    try:
        return _ENGINE_ALIASES[key]
    except KeyError:
        raise SerpError(
            f"unknown SERP engine {engine!r}; expected 'yandex' or 'google'"
        ) from None


def _engine_name(value: int) -> str:
    return _ENGINE_NAMES.get(int(value), str(value))


def _clean_cell(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("\u00a0", " ").strip()


def _chunks(values: Sequence[Any], size: int) -> list[Sequence[Any]]:
    return [values[start : start + size] for start in range(0, len(values), size)]


def _read_table(path: str | Path) -> list[list[str]]:
    """Read a CSV/TSV/XLSX file into rows of strings."""
    target = Path(path)
    if target.suffix.lower() in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - declared dependency
            raise SerpError("openpyxl is required to import XLSX SERP files") from exc
        try:
            workbook = load_workbook(target, read_only=True, data_only=True)
        except Exception as exc:
            raise SerpError(f"cannot read workbook {target}: {exc}") from exc
        try:
            return [
                [_clean_cell(cell) for cell in row]
                for row in workbook.active.iter_rows(values_only=True)
            ]
        finally:
            workbook.close()
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise SerpError(f"cannot read {target}: {exc}") from exc
    # ponytail: two encodings, whole file in memory; add chardet/streaming
    # only if million-row SERP imports become a real workload.
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise SerpError(f"cannot decode {target} as utf-8 or cp1251")
    try:
        delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    return [
        [_clean_cell(cell) for cell in row]
        for row in csv.reader(io.StringIO(text), delimiter=delimiter)
        if any(_clean_cell(cell) for cell in row)
    ]


def _header_layout(cells: Sequence[str]) -> tuple[Any, ...]:
    names = [_clean_cell(cell).casefold() for cell in cells]
    phrase = next((i for i, name in enumerate(names) if name in _PHRASE_HEADERS), None)
    numbered = [
        (int(match.group(1)), i)
        for i, name in enumerate(names)
        if (match := _URL_HEADER.match(name))
    ]
    long_url = next((i for i, name in enumerate(names) if name in _LONG_URL_HEADERS), None)
    position = next((i for i, name in enumerate(names) if name in _POSITION_HEADERS), None)
    engine = next((i for i, name in enumerate(names) if name in _ENGINE_HEADERS), None)
    is_header = phrase is not None or bool(numbered) or long_url is not None
    return is_header, phrase, numbered, long_url, position, engine


def _cell(row: Sequence[str], index: int) -> str:
    return _clean_cell(row[index]) if 0 <= index < len(row) else ""


def _collect_blocks(
    rows: Sequence[Sequence[str]], engine: int, top_n: int
) -> dict[tuple[str, int], dict[int, str]]:
    """Turn import rows into ``{(phrase, search_system): {position: url}}``."""
    if not rows:
        return {}
    header, phrase_col, numbered, long_url, position_col, engine_col = _header_layout(
        rows[0]
    )
    data = rows[1:] if header else rows
    blocks: dict[tuple[str, int], dict[int, str]] = {}
    if long_url is not None and not numbered:
        for row in data:
            phrase = _cell(row, phrase_col or 0)
            url = _cell(row, long_url)
            if not phrase or not url:
                continue
            search_system = engine
            if engine_col is not None:
                raw_engine = _cell(row, engine_col)
                if raw_engine:
                    search_system = _engine_id(raw_engine)
            position = 0
            if position_col is not None:
                try:
                    position = int(float(_cell(row, position_col)))
                except ValueError:
                    position = 0
            block = blocks.setdefault((phrase, search_system), {})
            if position > top_n:
                continue
            block.setdefault(position if position > 0 else len(block) + 1, url)
        return blocks

    if numbered:
        url_columns = [(pos, index) for pos, index in numbered if 1 <= pos <= top_n]
    else:
        width = max((len(row) for row in rows), default=0)
        phrase_index = phrase_col or 0
        candidates = [index for index in range(width) if index != phrase_index]
        if header:
            candidates = [
                index
                for index in candidates
                if _clean_cell(rows[0][index]).casefold() not in _META_HEADERS
            ]
        url_columns = [(pos, index) for pos, index in enumerate(candidates, 1) if pos <= top_n]
    for row in data:
        phrase = _cell(row, phrase_col or 0)
        if not phrase:
            continue
        block = blocks.setdefault((phrase, engine), {})
        for pos, index in url_columns:
            value = _cell(row, index)
            if value:
                block.setdefault(pos, value)
    return blocks


def _normalize_url(value: str) -> tuple[str, str, str, str] | None:
    """Return ``(url, host, local_path, protocol)`` or ``None`` when invalid."""
    text = _clean_cell(value).strip("\"'")
    if text.casefold() in _SKIP_URLS:
        return None
    if text.startswith("//"):
        text = "https:" + text
    elif "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = parts.hostname or ""
    if scheme not in {"http", "https"} or not host or " " in host:
        return None
    url = urlunsplit((scheme, parts.netloc, parts.path, parts.query, parts.fragment))
    local_path = parts.path + (f"?{parts.query}" if parts.query else "")
    return url, host, local_path, scheme


def _host_key(host: str) -> str:
    # ponytail: www-stripped host key, not a PSL registrable domain; switch if
    # subdomains of one site must also collapse.
    return host.casefold().rstrip(".").removeprefix("www.")


def _block_urls(block: dict[int, str], top_n: int) -> list[tuple[str, str, str, str]]:
    seen_hosts: set[str] = set()
    seen_urls: set[str] = set()
    result: list[tuple[str, str, str, str]] = []
    for _, raw in sorted(block.items()):
        normalized = _normalize_url(raw)
        if normalized is None:
            continue
        url, host, _, _ = normalized
        host_key = _host_key(host)
        if host_key in seen_hosts or url in seen_urls:
            continue
        seen_hosts.add(host_key)
        seen_urls.add(url)
        result.append(normalized)
        if len(result) >= top_n:
            break
    return result


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return db.table_exists(conn, table) and column in db.table_columns(conn, table)


class SerpRepository:
    """Read/write access to the SERP tables of a ``.kap`` project.

    Args:
        project: Open :class:`keyassort.kap.KapProject`; its connection is
            used directly and ``kap.py`` is not modified.
    """

    def __init__(self, project: Any) -> None:
        self.project = project
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _require_write(self) -> sqlite3.Connection:
        if getattr(self.project, "readonly", False):
            raise KapError(f"{self.project.path.name} is opened read-only")
        return self.project.connection

    def _has_serp(self) -> bool:
        conn = self.project.connection
        return db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")

    def _scope_sql(self, group_id: int | None) -> tuple[str, list[Any]]:
        if group_id in (None, 0):
            return "", []
        gid = int(group_id)
        conn = self.project.connection
        row = conn.execute(
            "SELECT 1 FROM ResTable WHERE id = ? AND isGroup = 1", (gid,)
        ).fetchone()
        if row is None:
            raise SerpError(f"group {gid} not found in the results tree")
        sql = (
            " AND s.id_phrase IN (WITH RECURSIVE tree(id) AS ("
            "SELECT ? UNION ALL SELECT r.id FROM ResTable r JOIN tree t "
            "ON r.parentID = t.id WHERE r.isGroup = 1) "
            "SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0 "
            "AND parentID IN (SELECT id FROM tree))"
        )
        return sql, [gid]

    def _phrase_ids(self, conn: sqlite3.Connection, texts: Sequence[str]) -> dict[str, int]:
        unique = list(dict.fromkeys(text for text in texts if text))
        cipher = {text: crypto.encrypt(text) for text in unique}
        ids: dict[str, int] = {}
        for chunk in _chunks(list(cipher.values()), 400):
            marks = ",".join("?" * len(chunk))
            for row in conn.execute(
                f"SELECT Id, Phrase FROM Phrases WHERE Phrase IN ({marks})", chunk
            ):
                ids[str(row["Phrase"])] = int(row["Id"])
        missing = [text for text in unique if cipher[text] not in ids]
        if missing:
            # ponytail: MAX(Id)+1 scan plus a Python loop; use a staging table
            # if million-row imports ever matter.
            next_id = int(
                conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]
            ) + 1
            next_sort = int(
                conn.execute(
                    "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
                ).fetchone()[0]
            ) + 1
            conn.executemany(
                "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                "Disabled, idTab, SortOrder) VALUES (?, ?, -1, 1, 0, -1, 0, 1, ?)",
                [
                    (next_id + offset, cipher[text], next_sort + offset)
                    for offset, text in enumerate(missing)
                ],
            )
            for offset, text in enumerate(missing):
                ids[cipher[text]] = next_id + offset
        # Keep the 1:1 Phrases/ParValueImp invariant for reused and new rows.
        conn.executemany(
            "INSERT OR IGNORE INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
            [(ids[cipher[text]], cipher[text]) for text in unique],
        )
        return {text: ids[cipher[text]] for text in unique}

    def _url_ids(
        self, conn: sqlite3.Connection, urls: Sequence[tuple[str, str, str, str]]
    ) -> dict[str, int]:
        unique: dict[str, tuple[str, str, str, str]] = {}
        for item in urls:
            unique.setdefault(item[0], item)
        values = list(unique.values())
        existing: dict[str, int] = {}
        for chunk in _chunks(values, 400):
            marks = ",".join("?" * len(chunk))
            for row in conn.execute(
                f"SELECT id, url FROM UrlsAll WHERE url IN ({marks})",
                [item[0] for item in chunk],
            ):
                existing[str(row["url"])] = int(row["id"])
        missing = [item for item in values if item[0] not in existing]
        if missing:
            conn.executemany(
                "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
                missing,
            )
        ids: dict[str, int] = {}
        for chunk in _chunks(values, 400):
            marks = ",".join("?" * len(chunk))
            for row in conn.execute(
                f"SELECT id, url FROM UrlsAll WHERE url IN ({marks})",
                [item[0] for item in chunk],
            ):
                ids[str(row["url"])] = int(row["id"])
        return ids

    def _gc_urls(self, conn: sqlite3.Connection) -> None:
        """Delete ``UrlsAll`` rows no longer referenced anywhere.

        Pinned (``ListUrls``), target, relevant and position URLs, and the
        empty placeholder row, are kept.
        """
        references = ["SELECT 1 FROM SprUrls WHERE SprUrls.id_url = UrlsAll.id"]
        if _column_exists(conn, "ListUrls", "id_url"):
            references.append("SELECT 1 FROM ListUrls WHERE ListUrls.id_url = UrlsAll.id")
        if _column_exists(conn, "Phrases", "TargetURLId"):
            references.append("SELECT 1 FROM Phrases WHERE Phrases.TargetURLId = UrlsAll.id")
        if _column_exists(conn, "Clusters", "idUrlSite"):
            references.append("SELECT 1 FROM Clusters WHERE Clusters.idUrlSite = UrlsAll.id")
        if _column_exists(conn, "ResTable", "idUrlSite"):
            references.append("SELECT 1 FROM ResTable WHERE ResTable.idUrlSite = UrlsAll.id")
        if _column_exists(conn, "RelevantURL", "URLID"):
            references.append("SELECT 1 FROM RelevantURL WHERE RelevantURL.URLID = UrlsAll.id")
        if _column_exists(conn, "Positions", "URLID"):
            references.append("SELECT 1 FROM Positions WHERE Positions.URLID = UrlsAll.id")
        where = " AND ".join(f"NOT EXISTS ({sql})" for sql in references)
        # ponytail: one unbatched DELETE; chunk by id range if URL tables grow
        # past a few million rows.
        conn.execute(f"DELETE FROM UrlsAll WHERE url <> '' AND {where}")

    # ------------------------------------------------------------------
    # read
    # ------------------------------------------------------------------
    def engines(self) -> list[str]:
        """Return the SERP engines KeyAssort supports.

        Both engines are always returned; KeyAssort exposes Google and Yandex
        tabs regardless of which data was collected.  The reference project
        only contains Google rows.
        """
        return list(ENGINE_IDS)

    def phrase_urls(
        self, phrase_id: int, engine: str, top_n: int = 10
    ) -> list[str]:
        """Return collected URLs for ``phrase_id`` ordered by position.

        Disabled rows are skipped: KeyAssort excludes them from analysis.
        Positions that point at the empty ``UrlsAll`` placeholder are skipped
        as well (the reference project stores missing results that way).
        """
        search_system = _engine_id(engine)
        limit = int(top_n)
        if limit < 1 or not self._has_serp():
            return []
        rows = self.project.connection.execute(
            "SELECT u.url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
            "WHERE s.id_phrase = ? AND s.SearchSystem = ? "
            "AND s.npp BETWEEN 1 AND ? AND s.Disabled = 0 "
            "ORDER BY s.npp, s.rowid",
            (int(phrase_id), search_system, limit),
        )
        return [str(row[0]) for row in rows if row[0]]

    def collected_phrase_ids(
        self,
        engine: str,
        tab_id: int | None = None,
        visible_only: bool = True,
    ) -> set[int]:
        """Return phrase ids that have ``SprUrls`` rows for exactly ``engine``.

        Args:
            engine: ``"yandex"`` or ``"google"``.
            tab_id: Restrict to ``Phrases.idTab``; ``None`` means every tab.
            visible_only: Keep the left-pane working set
                (``Phrases.Visible = 1``), the oracle's collected counter.

        The filter is one ``SearchSystem = ?`` predicate; engines are never
        unioned.
        """
        search_system = _engine_id(engine)
        if not self._has_serp():
            return set()
        sql = (
            "SELECT DISTINCT s.id_phrase FROM SprUrls s "
            "JOIN Phrases p ON p.Id = s.id_phrase "
            "WHERE s.SearchSystem = ?"
        )
        params: list[Any] = [search_system]
        if tab_id is not None:
            sql += " AND p.idTab = ?"
            params.append(int(tab_id))
        if visible_only:
            sql += " AND p.Visible = 1"
        return {
            int(row[0])
            for row in self.project.connection.execute(sql, params)
        }

    def count_collected(
        self,
        engine: str,
        tab_id: int | None = None,
        visible_only: bool = True,
    ) -> int:
        """Count phrases collected for exactly ``engine`` (same scope as ids)."""
        return len(self.collected_phrase_ids(engine, tab_id, visible_only))

    def has_rows(self, phrase_id: int, engine: str) -> bool:
        """Return True when ``phrase_id`` has SERP rows for exactly ``engine``."""
        search_system = _engine_id(engine)
        if not self._has_serp():
            return False
        row = self.project.connection.execute(
            "SELECT 1 FROM SprUrls WHERE id_phrase = ? AND SearchSystem = ? LIMIT 1",
            (int(phrase_id), search_system),
        ).fetchone()
        return row is not None

    def set_phrase_urls(
        self,
        phrase_id: int,
        engine: str,
        urls: Sequence[str],
        top_n: int | None = None,
        *,
        append: bool = False,
    ) -> int:
        """Write one phrase's SERP rows for ``engine`` from ``urls``.

        This is the write path used by the collector.  By default existing
        rows for the same phrase and engine are deleted first, so a
        re-collection replaces the snapshot.  ``append=True`` (the ``add``
        collection mode) keeps the previous rows and appends only URLs that
        are not stored yet; ``npp`` continues after the current maximum.
        """
        conn = self._require_write()
        code = _engine_id(engine)
        limit = len(urls) if top_n is None else max(1, int(top_n))
        normalized: list[tuple[str, str, str, str]] = []
        seen: set[str] = set()
        for raw in urls[:limit]:
            item = _normalize_url(str(raw))
            if item is None or item[0] in seen:
                continue
            seen.add(item[0])
            normalized.append(item)
        with self._lock, transaction(conn):
            if append:
                existing = {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT u.url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
                        "WHERE s.id_phrase = ? AND s.SearchSystem = ?",
                        (int(phrase_id), code),
                    )
                }
                start = int(
                    conn.execute(
                        "SELECT COALESCE(MAX(npp), 0) FROM SprUrls "
                        "WHERE id_phrase = ? AND SearchSystem = ?",
                        (int(phrase_id), code),
                    ).fetchone()[0]
                ) + 1
                fresh = [item for item in normalized if item[0] not in existing]
                if not fresh:
                    return 0
                ids = self._url_ids(conn, fresh)
                rows = [
                    (int(phrase_id), start + offset, ids[item[0]], code)
                    for offset, item in enumerate(fresh)
                ]
                conn.executemany(
                    "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
                    "VALUES (?, ?, ?, ?)",
                    rows,
                )
                return len(rows)
            conn.execute(
                "DELETE FROM SprUrls WHERE id_phrase = ? AND SearchSystem = ?",
                (int(phrase_id), code),
            )
            if not normalized:
                return 0
            ids = self._url_ids(conn, normalized)
            rows = [
                (int(phrase_id), position, ids[item[0]], code)
                for position, item in enumerate(normalized, start=1)
            ]
            conn.executemany(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
                "VALUES (?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def collect_targets(
        self,
        phrase_ids: Sequence[int],
        engine: str,
        mode: str = "new",
    ) -> list[int]:
        """Return phrase ids the collector must write for ``engine``.

        Mirrors the oracle ``TypeOfDataCollection`` modes:

        * ``"new"`` (default) - skip phrases that already have ``SprUrls``
          rows for the engine; nothing is deleted.
        * ``"all"`` - keep every phrase and delete only this engine's rows
          before the write; the other engine's block is untouched.
        * ``"add"`` - keep every phrase; the write appends new URLs to the
          existing block instead of replacing it.
        * ``"checked"`` - only the phrases the caller marked (the ``ids``
          list); this repository returns them unchanged.

        Raises:
            SerpError: For an unknown mode or engine.
            KapError: If ``"all"`` runs on a read-only project.
        """
        value = str(mode).strip().lower()
        if value not in {"new", "all", "add", "checked"}:
            raise SerpError(
                f"unknown collection mode {mode!r}; expected new, all, add or checked"
            )
        search_system = _engine_id(engine)
        ids = list(dict.fromkeys(int(phrase_id) for phrase_id in phrase_ids))
        if value in {"add", "checked"}:
            return ids
        if not ids or not self._has_serp():
            return ids
        if value == "new":
            existing: set[int] = set()
            for chunk in _chunks(ids, 900):
                marks = ",".join("?" * len(chunk))
                existing.update(
                    int(row[0])
                    for row in self.project.connection.execute(
                        f"SELECT DISTINCT id_phrase FROM SprUrls "
                        f"WHERE SearchSystem = ? AND id_phrase IN ({marks})",
                        [search_system, *chunk],
                    )
                )
            return [phrase_id for phrase_id in ids if phrase_id not in existing]

        # "all": удалить только блок целевого движка перед записью.
        conn = self._require_write()
        with self._lock, transaction(conn):
            for chunk in _chunks(ids, 900):
                marks = ",".join("?" * len(chunk))
                conn.execute(
                    f"DELETE FROM SprUrls WHERE SearchSystem = ? "
                    f"AND id_phrase IN ({marks})",
                    [search_system, *chunk],
                )
        return ids

    def list_urls(self) -> list[str]:
        """Return the URLs pinned in ``ListUrls`` (the placeholder is skipped)."""
        if not self._has_serp():
            return []
        conn = self.project.connection
        if not db.table_exists(conn, "ListUrls"):
            return []
        rows = conn.execute(
            "SELECT u.url FROM ListUrls l JOIN UrlsAll u ON u.id = l.id_url "
            "WHERE u.url <> '' ORDER BY u.url"
        )
        return [str(row[0]) for row in rows]

    def top_urls(
        self,
        group_id: int | None = None,
        limit: int = 100,
        *,
        engine: str | None = None,
        by_host: bool = False,
    ) -> list[tuple[str, int]]:
        """Aggregate URLs (or hosts) by the number of phrases they rank for.

        Args:
            group_id: Restrict to a results-tree subtree; ``None`` or ``0``
                means the whole project.
            limit: Maximum rows; ``0`` or negative means no limit.
            engine: Optional ``"yandex"``/``"google"`` filter.
            by_host: Aggregate by ``UrlsAll.host`` instead of the full URL
                (the "Топ тематики" view counts sites).

        Returns:
            ``(url_or_host, phrase_count)`` ordered by count descending.
        """
        if not self._has_serp():
            return []
        column = "u.host" if by_host else "u.url"
        params: list[Any] = []
        sql = (
            f"SELECT {column} AS value, COUNT(DISTINCT s.id_phrase) AS n "
            "FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
            f"WHERE {column} <> '' AND s.Disabled = 0"
        )
        if engine is not None:
            sql += " AND s.SearchSystem = ?"
            params.append(_engine_id(engine))
        scope, scope_params = self._scope_sql(group_id)
        sql += scope
        params.extend(scope_params)
        sql += f" GROUP BY {column} ORDER BY n DESC, value ASC"
        if limit and int(limit) > 0:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [
            (str(row[0]), int(row[1]))
            for row in self.project.connection.execute(sql, params)
        ]

    # ------------------------------------------------------------------
    # write
    # ------------------------------------------------------------------
    def import_csv(self, path: str | Path, engine: str, top_n: int = 10) -> int:
        """Import SERP data from CSV/XLSX and return the rows written.

        The file must contain a phrase column and either ``URL1..URLn``
        columns or the long ``phrase, position, url, engine`` shape produced
        by :meth:`export_csv`.  Existing SERP rows of an imported phrase and
        engine are replaced.  Invalid URLs are skipped and repeated hosts are
        collapsed per phrase; positions are stored 1-based and contiguous.

        Raises:
            SerpError: If the engine is unknown, the file cannot be parsed or
                the project has no SERP tables.
            KapError: If the project is read-only.
        """
        search_system = _engine_id(engine)
        limit = int(top_n)
        if limit < 1:
            raise SerpError("top_n must be >= 1")
        with self._lock:
            conn = self._require_write()
            if not self._has_serp():
                raise SerpError("project has no SprUrls/UrlsAll tables")
            blocks = _collect_blocks(_read_table(path), search_system, limit)
            prepared: dict[tuple[str, int], list[tuple[str, str, str, str]]] = {}
            for key, block in blocks.items():
                urls = _block_urls(block, limit)
                if urls:
                    prepared[key] = urls
            if not prepared:
                return 0
            with transaction(conn):
                phrase_ids = self._phrase_ids(
                    conn, [phrase for phrase, _ in prepared]
                )
                url_ids = self._url_ids(
                    conn, [url for urls in prepared.values() for url in urls]
                )
                for phrase, search_system_value in prepared:
                    conn.execute(
                        "DELETE FROM SprUrls WHERE id_phrase = ? AND SearchSystem = ?",
                        (phrase_ids[phrase], search_system_value),
                    )
                rows = [
                    (phrase_ids[phrase], npp, url_ids[url[0]], search_system_value)
                    for (phrase, search_system_value), urls in prepared.items()
                    for npp, url in enumerate(urls, 1)
                ]
                for chunk in _chunks(rows, 900):
                    conn.executemany(
                        "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, "
                        "prNewRes, Disabled, SearchSystem) "
                        "VALUES (?, ?, ?, 0, 0, 0, 0, ?)",
                        chunk,
                    )
            return len(rows)

    def export_csv(
        self,
        path: str | Path,
        group_id: int | None = None,
        *,
        top_n: int | None = None,
    ) -> int:
        """Export collected SERP rows as ``phrase, position, url, engine`` CSV.

        Args:
            path: Destination file.
            group_id: Restrict to a results-tree subtree; ``None`` exports the
                whole project.
            top_n: Maximum position to export; ``None`` exports every stored
                position (the KeyAssort UI setting defaults to 100).

        Returns:
            Number of data rows written.  Positions that point at the empty
            ``UrlsAll`` placeholder (``url = ''``) are not written.
        """
        conn = self.project.connection
        if not self._has_serp():
            return exporter.write_csv(path, [], _EXPORT_COLUMNS)
        scope, params = self._scope_sql(group_id)
        sql = (
            "SELECT p.Phrase AS phrase, s.npp AS position, u.url AS url, "
            "s.SearchSystem AS engine FROM SprUrls s "
            "JOIN UrlsAll u ON u.id = s.id_url "
            "LEFT JOIN Phrases p ON p.Id = s.id_phrase WHERE u.url <> ''"
        )
        sql += scope
        if top_n is not None:
            if int(top_n) < 1:
                raise SerpError("top_n must be >= 1")
            sql += " AND s.npp <= ?"
            params.append(int(top_n))
        sql += " ORDER BY s.id_phrase, s.SearchSystem, s.npp, s.rowid"

        def rows() -> Any:
            for row in conn.execute(sql, params):
                yield {
                    "phrase": crypto.decrypt_cached(str(row["phrase"] or "")),
                    "position": int(row["position"]),
                    "url": str(row["url"]),
                    "engine": _engine_name(int(row["engine"])),
                }

        return exporter.write_csv(path, rows(), _EXPORT_COLUMNS)

    def clear(self, engine: str | None = None) -> int:
        """Delete collected SERP rows and return the number removed.

        Args:
            engine: ``"yandex"``/``"google"`` to clear one engine; ``None``
                clears every engine.

        Unreferenced ``UrlsAll`` rows are garbage-collected; pinned
        (``ListUrls``), target, relevant, position and placeholder URLs stay.

        Raises:
            KapError: If the project is read-only.
        """
        search_system = None if engine is None else _engine_id(engine)
        with self._lock:
            conn = self._require_write()
            if not self._has_serp():
                return 0
            with transaction(conn):
                if search_system is None:
                    deleted = int(conn.execute("DELETE FROM SprUrls").rowcount or 0)
                else:
                    deleted = int(
                        conn.execute(
                            "DELETE FROM SprUrls WHERE SearchSystem = ?",
                            (search_system,),
                        ).rowcount
                        or 0
                    )
                self._gc_urls(conn)
            return deleted


# ---------------------------------------------------------------------------
# «С данными о поисковой выдаче»: phrase+URL file import
# ---------------------------------------------------------------------------


def _read_serp_table(
    path: str | Path,
    *,
    delimiter: str | None = ";",
    encoding: str = "utf-8-sig",
) -> list[list[str]]:
    """Прочитать CSV (``;``) или XLSX (первый лист) строками строк."""
    target = Path(path)
    if not target.exists():
        raise SerpError(f"file not found: {target}")
    if target.suffix.lower() in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - declared dependency
            raise SerpError("openpyxl is required to import XLSX SERP files") from exc
        try:
            workbook = load_workbook(target, read_only=True, data_only=True)
        except Exception as exc:
            raise SerpError(f"cannot read workbook {target}: {exc}") from exc
        try:
            worksheet = workbook.worksheets[0]  # оракул читает первый лист
            return [
                [_clean_cell(cell) for cell in row]
                for row in worksheet.iter_rows(values_only=True)
            ]
        finally:
            workbook.close()
    try:
        text = target.read_text(encoding=encoding)
    except UnicodeDecodeError as exc:
        raise SerpError(f"cannot decode {target} as {encoding}: {exc}") from exc
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ";"
    return [
        [_clean_cell(cell) for cell in row]
        for row in csv.reader(io.StringIO(text), delimiter=delimiter)
        if any(_clean_cell(cell) for cell in row)
    ]


def _serp_column_index(spec: int | str, header: Sequence[str], field: str) -> int:
    """Индекс колонки по номеру/имени/букве Excel."""
    if isinstance(spec, bool):
        raise SerpError(f"{field}: expected an index, letter or header name")
    if isinstance(spec, int):
        index = spec
    else:
        text = str(spec).strip()
        if not text:
            raise SerpError(f"{field}: empty column specification")
        if text.isdigit():
            index = int(text)
        elif re.fullmatch(r"[A-Za-z]{1,3}", text):
            index = 0
            for char in text.upper():
                index = index * 26 + (ord(char) - ord("A") + 1)
            index -= 1
        else:
            names = [value.strip().casefold() for value in header]
            if text.casefold() not in names:
                raise SerpError(f"{field}: column {text!r} not found in the file header")
            index = names.index(text.casefold())
    if not 0 <= index < len(header):
        raise SerpError(
            f"{field}: column index {index} is out of range ({len(header)} columns)"
        )
    return index


def inspect_serp_file(
    path: str | Path,
    *,
    delimiter: str | None = ";",
    encoding: str = "utf-8-sig",
    header: bool = True,
) -> dict[str, Any]:
    """Описать файл «С данными о поисковой выдаче» для мастера."""
    rows = _read_serp_table(path, delimiter=delimiter, encoding=encoding)
    if not rows:
        raise SerpError(f"{Path(path).name} is empty")
    header_row = rows[0] if header else [f"Column{i + 1}" for i in range(len(rows[0]))]
    data = rows[1:] if header else rows
    sample = data[0] if data else []
    columns: list[dict[str, Any]] = []
    for index, name in enumerate(header_row):
        columns.append(
            {
                "index": index,
                "letter": _column_letter_simple(index),
                "header": str(name),
                "sample": _cell(sample, index),
            }
        )
    phrase = next(
        (i for i, name in enumerate(header_row) if name.strip().casefold() in _PHRASE_HEADERS),
        0 if header_row else None,
    )
    numbered = sorted(
        (
            int(match.group(1)),
            index,
        )
        for index, name in enumerate(header_row)
        if (match := _URL_HEADER.match(name.strip()))
    )
    long_url = next(
        (i for i, name in enumerate(header_row) if name.strip().casefold() in _LONG_URL_HEADERS),
        None,
    )
    return {
        "file": Path(path).name,
        "rows": len(data),
        "columns": columns,
        "suggested_phrase_column": phrase,
        "suggested_url_column": long_url,
        "url_columns": [index for _, index in numbered],
        "sheet": None,
    }


def _column_letter_simple(index: int) -> str:
    letters = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def read_serp_rows(
    path: str | Path,
    *,
    phrase_column: int | str = 0,
    url_column: int | str | None = None,
    delimiter: str | None = ";",
    encoding: str = "utf-8-sig",
    header: bool = True,
) -> list[dict[str, Any]]:
    """Прочитать фразы и URL-ы; ``{"phrase": str, "urls": [...]}``."""
    rows = _read_serp_table(path, delimiter=delimiter, encoding=encoding)
    if not rows:
        raise SerpError(f"{Path(path).name} is empty")
    header_row = rows[0] if header else [f"Column{i + 1}" for i in range(len(rows[0]))]
    data = rows[1:] if header else rows
    phrase_index = _serp_column_index(phrase_column, header_row, "phrase_column")
    if url_column is not None:
        url_indices = [_serp_column_index(url_column, header_row, "url_column")]
    else:
        numbered = sorted(
            (int(match.group(1)), index)
            for index, name in enumerate(header_row)
            if (match := _URL_HEADER.match(name.strip()))
        )
        if numbered:
            url_indices = [index for _, index in numbered]
        else:
            long_url = next(
                (
                    i
                    for i, name in enumerate(header_row)
                    if name.strip().casefold() in _LONG_URL_HEADERS
                ),
                None,
            )
            if long_url is not None:
                url_indices = [long_url]
            else:
                url_indices = [
                    index for index in range(len(header_row)) if index != phrase_index
                ]
    result: list[dict[str, Any]] = []
    by_phrase: dict[str, dict[str, Any]] = {}
    for row in data:
        phrase = _cell(row, phrase_index)
        if not phrase:
            continue
        urls = [_cell(row, index) for index in url_indices]
        urls = [url for url in urls if url]
        if not urls:
            continue
        entry = by_phrase.get(phrase)
        if entry is None:
            entry = {"phrase": phrase, "urls": []}
            by_phrase[phrase] = entry
            result.append(entry)
        entry["urls"].extend(urls)
    return result


def import_serp_urls(
    project: Any,
    path: str | Path,
    *,
    phrase_column: int | str = 0,
    url_column: int | str | None = None,
    engine: str = "google",
    replace: bool = False,
    delimiter: str | None = ";",
    encoding: str = "utf-8-sig",
    header: bool = True,
    top_n: int | None = None,
) -> dict[str, Any]:
    """Импортировать фразы+URL в ``SprUrls``/``UrlsAll``.

    Новые фразы пишутся в левую вкладку (``Cluster=0``, ``Visible=1``,
    ``idTab=1``) вместе с ``ParValueImp``.  ``replace=True`` удаляет блок
    только выбранного движка; без него уже собранные фразы пропускаются.
    Хосты схлопываются как в ``formats.write_serp``: остаётся лучшая позиция
    хоста (первая в файле), повторы URL отбрасываются.  ``npp`` идёт 1..N
    после схлопывания; ``nps``/``prSpectr``/``prNewRes`` пишутся нулями, как
    в файле без этих полей.

    Raises:
        SerpError: Плохой движок/файл или нет таблиц SERP.
        KapError: Проект read-only.
    """
    search_system = _engine_id(engine)
    limit = None if top_n is None else max(1, int(top_n))
    rows = read_serp_rows(
        path,
        phrase_column=phrase_column,
        url_column=url_column,
        delimiter=delimiter,
        encoding=encoding,
        header=header,
    )
    if not rows:
        raise SerpError(f"{Path(path).name}: нет строк с фразой и URL")
    conn = project._require_write()
    if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
        raise SerpError("project has no SprUrls/UrlsAll tables")
    repo = SerpRepository(project)
    summary: dict[str, Any] = {
        "engine": _engine_name(search_system),
        "phrases_added": 0,
        "phrases_existing": 0,
        "serp_rows": 0,
        "urls_added": 0,
        "invalid_urls": 0,
        "skipped_rows": 0,
        "replaced_rows": 0,
    }
    with transaction(conn):
        cipher = {entry["phrase"]: crypto.encrypt(entry["phrase"]) for entry in rows}
        existing: dict[str, int] = {}
        for chunk in _chunks(list(cipher.values()), 400):
            marks = ",".join("?" * len(chunk))
            for row in conn.execute(
                f"SELECT Id, Phrase FROM Phrases WHERE Phrase IN ({marks})", chunk
            ):
                existing[str(row["Phrase"])] = int(row["Id"])
        missing = [
            entry["phrase"] for entry in rows if cipher[entry["phrase"]] not in existing
        ]
        if missing:
            next_id = int(
                conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]
            ) + 1
            next_sort = int(
                conn.execute(
                    "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = 0"
                ).fetchone()[0]
            ) + 1
            for offset, text in enumerate(missing):
                conn.execute(
                    "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                    "Disabled, idTab, SortOrder) VALUES (?, ?, 0, 1, 0, -1, 0, 1, ?)",
                    (next_id + offset, cipher[text], next_sort + offset),
                )
                existing[cipher[text]] = next_id + offset
            conn.executemany(
                "INSERT OR IGNORE INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                [(existing[cipher[text]], cipher[text]) for text in missing],
            )
            summary["phrases_added"] = len(missing)
        summary["phrases_existing"] = len(rows) - len(missing)
        for entry in rows:
            phrase_id = existing[cipher[entry["phrase"]]]
            normalized: list[tuple[str, str, str, str]] = []
            seen_hosts: set[str] = set()
            seen_urls: set[str] = set()
            for raw in entry["urls"]:
                item = _normalize_url(raw)
                if item is None:
                    summary["invalid_urls"] += 1
                    continue
                host_key = _host_key(item[1])
                if item[0] in seen_urls or (host_key and host_key in seen_hosts):
                    continue
                seen_urls.add(item[0])
                if host_key:
                    seen_hosts.add(host_key)
                normalized.append(item)
                if limit is not None and len(normalized) >= limit:
                    break
            previous = int(
                conn.execute(
                    "SELECT count(*) FROM SprUrls WHERE id_phrase = ? AND SearchSystem = ?",
                    (phrase_id, search_system),
                ).fetchone()[0]
            )
            if previous and not replace:
                summary["skipped_rows"] += previous
                continue
            if previous:
                deleted = int(
                    conn.execute(
                        "DELETE FROM SprUrls WHERE id_phrase = ? AND SearchSystem = ?",
                        (phrase_id, search_system),
                    ).rowcount
                    or 0
                )
                summary["replaced_rows"] += deleted
            if not normalized:
                continue
            known_urls: set[str] = set()
            for chunk in _chunks([item[0] for item in normalized], 400):
                marks = ",".join("?" * len(chunk))
                known_urls.update(
                    str(row[0])
                    for row in conn.execute(
                        f"SELECT url FROM UrlsAll WHERE url IN ({marks})", chunk
                    )
                )
            summary["urls_added"] += sum(
                1 for item in normalized if item[0] not in known_urls
            )
            url_ids = repo._url_ids(conn, normalized)
            conn.executemany(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, prNewRes, "
                "Disabled, SearchSystem) VALUES (?, ?, ?, 0, 0, 0, 0, ?)",
                [
                    (phrase_id, position, url_ids[item[0]], search_system)
                    for position, item in enumerate(normalized, start=1)
                ],
            )
            summary["serp_rows"] += len(normalized)
    return summary
  
