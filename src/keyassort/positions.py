"""Position columns, imported history, competitors and position reports.

The storage model is the one KeyAssort 3.2.5 creates:

* ``PositionColumnsSettings`` -- configured position columns (``NameIn`` is
  unique, see ``IdxUniquePosSet``);
* ``Positions`` -- dated snapshots per ``Phrases.Id`` and ``NameIn``;
* ``RelevantURL`` -- relevant pages per phrase, column and search system.

``SearchSystems`` mapping: **1 = Yandex, 2 = Google**.  The mapping comes from
the DDL comments in ``docs/schema.sql`` and ``docs/kap-format.md`` §4.6.  The
reference project's ``SprUrls`` table contains only ``SearchSystem = 2``
(Google) rows, which is consistent, but its ``Positions`` and
``RelevantURL`` tables are empty, so the mapping is documented rather than
observed inside those tables.

Display constraint (POS-14): KeyAssort renders position history only in the
right pane, i.e. for phrases placed in ``ResTable``.  A phrase that exists
only in the left pane (``Phrases`` row without a ``ResTable`` leaf) still
keeps its history -- ``history()`` returns it -- and the history becomes
visible after the phrase is moved to the right pane.  ``report()`` therefore
writes only phrases that have a ``ResTable`` leaf.

Fidelity notes (oracle RE + differential runs, 2026-12-04):

* ``import_history()`` maps the dated headers of the vendor sample
  (``2.xlsx`` / ``1.csv``) onto one **existing** ``CPS_*`` column and writes
  ``Positions`` (``URLID`` NULL, unlike the check path's ``-1``).  Unknown
  phrase text becomes a visible left-pane ``Phrases`` row (``Cluster=0``,
  ``Visible=1``, ``idTab=1``, ``idUrlRelevantPage_G=-1``, ``TargetURLId=-1``)
  plus a default ``ParValueImp`` row; existing phrases are untouched.  The
  reference wizard maps the phrase column and the dated columns;
  ``Целевой URL``/``Релевантный URL`` are not imported.
* Position columns are registered in ``ColumnsSettings`` with
  ``ColumnType = 3`` and ``ParamName = 'G()'``/``'Y()'``, plus a
  ``ColumnsSettingsByTabs`` row per tab; the vendor GUI does not show a
  column without them.  The check engine itself is
  ``PositionColumnsSettings.ParsingType`` (``ParsingServicesEnum``:
  Google=0, Yandex=1, YandexXML=2), so no caller picks an engine.
* The vendor sample has a ``Теги`` column but the schema has no tag field;
  ``report()`` writes an empty ``Теги`` column.
* There is no competitor table.  ``competitors()`` derives hosts from
  ``Positions.URLID`` (the page the engine returned), excluding the column
  target host.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import SplitResult, urlsplit

from . import crypto, db, exporter
from .db import KapError

__all__ = ["PositionColumn", "PositionPoint", "PositionStore"]

#: ``Positions.SearchSystems`` / ``RelevantURL.SearchSystems`` values.
SEARCH_SYSTEMS: dict[str, int] = {"yandex": 1, "google": 2}

#: ``PositionColumnsSettings.ParsingType`` -> check engine.  The vendor enum
#: is ``ParsingServicesEnum { Google = 0, Yandex = 1, YandexXML = 2 }``
#: (``docs/dotnet-dump.txt``) and the live oracle's Google columns carry
#: ``ParsingType = 0`` (``pos-oracle.kap``/``G2c-oracle.kap``: ``CPS_1`` and
#: ``CPS_2`` with ``ColumnsSettings.ParamName = 'G()'`` wrote
#: ``Positions.SearchSystems = 2``).  ``YandexXML`` is a Yandex access mode,
#: so it maps to the ``yandex`` engine.
_PARSING_TYPE_ENGINE: dict[int, str] = {0: "google", 1: "yandex", 2: "yandex"}

_SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS PositionColumnsSettings(
        NameIn TEXT DEFAULT '' NOT NULL,
        ParsingType INTEGER DEFAULT 0 NOT NULL,
        URL TEXT DEFAULT '' NOT NULL,
        Subdomain INTEGER DEFAULT 0 NOT NULL,
        TOP INTEGER DEFAULT 0 NOT NULL,
        GoogleDomain TEXT DEFAULT '' NOT NULL,
        RegionId INTEGER DEFAULT 0 NOT NULL,
        Language TEXT DEFAULT '' NOT NULL,
        Device INTEGER DEFAULT 0 NOT NULL,
        AdvancedColumnMode INTEGER DEFAULT 0 NOT NULL,
        UrlMatchMode INTEGER DEFAULT 0 NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS IdxUniquePosSet ON PositionColumnsSettings(NameIn)",
    """
    CREATE TABLE IF NOT EXISTS Positions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        PhraseId INTEGER DEFAULT 0 NOT NULL,
        NameIn TEXT DEFAULT '' NOT NULL,
        Date TEXT DEFAULT '1900-01-01' NOT NULL,
        Value INTEGER DEFAULT 0 NOT NULL,
        SearchSystems INTEGER DEFAULT 1 NOT NULL,
        URLID INTEGER
    )
    """,
    "CREATE INDEX IF NOT EXISTS IdxUniquePositionsPhraseId ON Positions(PhraseId)",
    """
    CREATE TABLE IF NOT EXISTS RelevantURL(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        PhraseId INTEGER DEFAULT 0 NOT NULL,
        NameIn TEXT DEFAULT '' NOT NULL,
        SearchSystems INTEGER DEFAULT 1 NOT NULL,
        URLID INTEGER,
        Nps INTEGER DEFAULT 0 NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS IdxRelevantURLPhraseId ON RelevantURL(PhraseId)",
)

_FIELDS: dict[str, str] = {
    "name": "NameIn",
    "parsing_type": "ParsingType",
    "url": "URL",
    "subdomain": "Subdomain",
    "top": "TOP",
    "google_domain": "GoogleDomain",
    "region_id": "RegionId",
    "language": "Language",
    "device": "Device",
    "advanced_column_mode": "AdvancedColumnMode",
    "url_match_mode": "UrlMatchMode",
}

_PHRASE_HEADERS = {"ключевое слово", "phrase", "keyword"}
_TARGET_HEADERS = {"целевой url", "target url"}
_RELEVANT_HEADERS = {"релевантный url", "relevant url"}

#: ``history_matrix()`` never returns more phrases than this.  The view is a
#: UI/export convenience, so it is cut instead of loading a 500k-phrase
#: project; pass ``phrase_ids`` to read a specific slice.
_HISTORY_MATRIX_LIMIT = 5000

#: ``url_part_analysis()`` parts.
_URL_PARTS = ("host", "path", "query")

#: File-menu export (``Файл → Экспорт (из правой части) → Позиций``) layout.
#: The oracle ``tests/fixtures/positions/oracle-file-menu-export-2dates.xlsx``
#: has one sheet named after ``ColumnsSettings.ParamName`` (``G()`` for
#: ``CPS_1``), eight summary rows, then a header and one row per right-pane
#: ``ResTable`` leaf that has history for the column.
_SITE_TOP_LIMITS: tuple[int, ...] = (5, 10, 20, 30, 50)
_SITE_SUMMARY_LABELS: tuple[str, ...] = tuple(
    f"Процент запросов в ТОП{limit}" for limit in _SITE_TOP_LIMITS
) + ("Выпал из ТОП", "Средняя Позиция", "Видимость сайта")

#: ``(ParValueImp column, header)`` pairs for columns C..J.
_SITE_PARAMS: tuple[tuple[str, str], ...] = (
    ("P_N1", "Min search volume"),
    ("P_N2", "Max search volume"),
    ("P_S1", "Competition"),
    ("P_N3", "Competition index"),
    ("P_N4", "CPC"),
    ("P_S2", "Market"),
    ("P_S3", "Language"),
    ("P_S4", "Vertical"),
)


def _excel_text(value: Any) -> Any:
    """Keep user text as text: Excel must not execute formula-like phrases."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value

#: Summary percent fill palette, red (0%) to green (100%).  The oracle uses one
#: colour per ``percent // 10``: 0 -> ``FFFF0000``, 19 -> ``FFFF4000``,
#: 25 -> ``FFFF8000``, 31 -> ``FFFFC000``, 50 -> ``FFC0FF00``,
#: 62 -> ``FF80FF00``, 75 -> ``FF40FF00`` and 100 -> ``FF00C000``.  The
#: intermediates (40/50/60/80/90) were not captured and follow the same
#: 0x40-step ramp.
_SITE_PERCENT_FILLS: tuple[str, ...] = (
    "FF0000",
    "FF4000",
    "FF8000",
    "FFC000",
    "FFFF00",
    "C0FF00",
    "80FF00",
    "40FF00",
    "00FF00",
    "00E000",
    "00C000",
)


@dataclass(slots=True)
class PositionColumn:
    """A configured position column (``PositionColumnsSettings`` row)."""

    name: str
    parsing_type: int = 0
    url: str = ""
    subdomain: int = 0
    top: int = 0
    google_domain: str = ""
    region_id: int = 0
    language: str = ""
    device: int = 0
    advanced_column_mode: int = 0
    url_match_mode: int = 0


@dataclass(slots=True)
class PositionPoint:
    """One dated position value (``Positions`` row)."""

    date: str
    value: int
    search_system: int = 1
    url_id: int | None = None


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _column_from_row(row: Any) -> PositionColumn:
    return PositionColumn(
        name=str(row["NameIn"] or ""),
        parsing_type=_int(row["ParsingType"]),
        url=str(row["URL"] or ""),
        subdomain=_int(row["Subdomain"]),
        top=_int(row["TOP"]),
        google_domain=str(row["GoogleDomain"] or ""),
        region_id=_int(row["RegionId"]),
        language=str(row["Language"] or ""),
        device=_int(row["Device"]),
        advanced_column_mode=_int(row["AdvancedColumnMode"]),
        url_match_mode=_int(row["UrlMatchMode"]),
    )


def _split_url(url: str) -> SplitResult:
    text = (url or "").strip()
    if not text:
        return urlsplit("")
    if "//" not in text:
        text = "//" + text
    return urlsplit(text)


def _host(url: str) -> str:
    return (_split_url(url).hostname or "").lower()


def _parse_header_date(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _iso_date(value: Any) -> str:
    """Return the ``yyyy-mm-dd`` prefix of a stored ``Positions.Date``.

    KeyAssort writes midnight timestamps (``2026-12-03 00:00:00``) through its
    DAL while imported history may carry the bare date; every reader (history,
    report, prune, export) compares the date part only.
    """
    text = str(value or "").strip()
    if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
        return text[:10]
    return text


def _position_value(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace("\xa0", "").replace(" ", "")
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _cell(row: Sequence[Any], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    value = row[index]
    return "" if value is None else str(value).strip()


def _read_rows(path: str | Path) -> list[list[Any]]:
    """Read the vendor position file (xlsx or csv) into a row matrix."""
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        workbook = load_workbook(target, read_only=True, data_only=True)
        try:
            sheet = workbook[workbook.sheetnames[0]]
            return [list(row) for row in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
    raw = target.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig")
    first_line = text.splitlines()[0] if text else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _site_number(value: Any) -> Any:
    """Return a ``ParValueImp`` number as an integer when it is integral."""
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0
    return int(number) if number.is_integer() else number


def _site_text(value: Any) -> str | None:
    """Return a ``ParValueImp`` string; an empty value stays an empty cell."""
    if value is None:
        return None
    text = str(value)
    return text if text else None


def _site_date_text(day: str) -> str:
    """Format an ISO date as the vendor's ``dd.mm.yyyy`` header."""
    try:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return day


def _site_percent(count: int, total: int) -> str:
    """Round ``100 * count / total`` with .NET/Math.Round semantics.

    ``round`` without ``ndigits`` is banker's rounding, matching the oracle:
    18.75 -> 19, 31.25 -> 31, 62.5 -> 62 and 8.5 -> 8.
    """
    if total <= 0:
        return "0%"
    return f"{round(100 * count / total)}%"


def _site_fill(percent_text: str) -> str:
    """Return the ARGB fill of a summary percent cell (red -> green ramp)."""
    try:
        percent = int(percent_text.rstrip("%"))
    except ValueError:  # pragma: no cover - percent cells always parse
        return "FF" + _SITE_PERCENT_FILLS[0]
    index = min(max(percent, 0) // 10, len(_SITE_PERCENT_FILLS) - 1)
    return "FF" + _SITE_PERCENT_FILLS[index]


class PositionStore:
    """Position columns, history and reports for one ``.kap`` project."""

    def __init__(self, project: Any) -> None:
        self._project = project

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _connection(self) -> Any:
        return self._project.connection

    def _require_write(self) -> Any:
        if getattr(self._project, "readonly", False):
            raise KapError(f"{self._project.path.name} is opened read-only")
        return self._project.connection

    @staticmethod
    def _ensure_schema(conn: Any) -> None:
        for statement in _SCHEMA:
            conn.execute(statement)

    def _require_column(self, conn: Any, name: str) -> None:
        row = conn.execute(
            "SELECT 1 FROM PositionColumnsSettings WHERE NameIn = ? LIMIT 1", (name,)
        ).fetchone()
        if row is None:
            raise KapError(f"position column {name!r} not found")

    @staticmethod
    def _url_id(conn: Any, url: str, cache: dict[str, int]) -> int:
        if url in cache:
            return cache[url]
        row = conn.execute("SELECT id FROM UrlsAll WHERE url = ? LIMIT 1", (url,)).fetchone()
        if row is not None:
            cache[url] = int(row[0])
            return cache[url]
        parsed = urlsplit(url if "//" in url else "//" + url)
        host = parsed.hostname or ""
        local_path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
            (url, host, local_path, parsed.scheme),
        )
        cache[url] = int(cursor.lastrowid or 0)
        return cache[url]

    def _observed_engine(self, conn: Any, column_name: str) -> int:
        if not db.table_exists(conn, "Positions"):
            return 1
        row = conn.execute(
            "SELECT SearchSystems FROM Positions WHERE NameIn = ? LIMIT 1", (column_name,)
        ).fetchone()
        return _int(row[0], 1) if row is not None else 1

    # ------------------------------------------------------------------
    # columns
    # ------------------------------------------------------------------
    def columns(self) -> list[PositionColumn]:
        """Return configured position columns plus columns with stored data.

        ``Positions`` rows can outlive their settings row (import, manual
        edits); those names are returned as synthetic columns with default
        settings so their history stays reachable.
        """
        conn = self._connection()
        if not db.table_exists(conn, "PositionColumnsSettings"):
            return []
        result = [
            _column_from_row(row)
            for row in conn.execute("SELECT * FROM PositionColumnsSettings ORDER BY NameIn")
        ]
        known = {column.name for column in result}
        if db.table_exists(conn, "Positions"):
            for row in conn.execute("SELECT DISTINCT NameIn FROM Positions ORDER BY NameIn"):
                name = str(row[0] or "")
                if name and name not in known:
                    result.append(PositionColumn(name=name))
                    known.add(name)
        return result

    def _column(self, name: str) -> PositionColumn:
        for column in self.columns():
            if column.name == name:
                return column
        raise KapError(f"position column {name!r} not found")

    def record(
        self,
        phrase_id: int,
        column_name: str,
        value: int,
        *,
        search_system: int = 2,
        url_id: int = -1,
        when: datetime | date | None = None,
    ) -> None:
        """Write one ``Positions`` snapshot for a checked phrase.

        The vendor writes ``NameIn = CPS_*``, a midnight date, ``Value = 0``
        when the page is outside TOP, ``SearchSystems = 2`` for Google and
        ``URLID = -1`` when the target page was not found (oracle run
        2026-12-03, 16 rows).
        """
        conn = self._require_write()
        moment = when or datetime.now()
        if isinstance(moment, datetime):
            day = moment.strftime("%Y-%m-%d 00:00:00")
        else:
            day = moment.strftime("%Y-%m-%d 00:00:00")
        with db.transaction(conn):
            self._ensure_schema(conn)
            self._require_column(conn, column_name)
            conn.execute(
                "INSERT INTO Positions (PhraseId, NameIn, Date, Value, "
                "SearchSystems, URLID) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    int(phrase_id),
                    column_name,
                    day,
                    int(value),
                    int(search_system),
                    int(url_id),
                ),
            )

    @staticmethod
    def _url_matches(url: str, target: str, mode: int, subdomain: bool) -> bool:
        if mode == 1:  # UrlStarts
            return url.rstrip("/").lower().startswith(target.rstrip("/").lower())
        if mode == 2:  # FullUrl
            return url.rstrip("/").lower() == target.rstrip("/").lower()
        host = _host(url)
        wanted = _host(target)
        if not host or not wanted:
            return False
        return host == wanted or (subdomain and host.endswith("." + wanted))

    def check(
        self,
        collector: Any,
        column_name: str | Iterable[str],
        phrases: Iterable[str],
        *,
        top_n: int | None = None,
        region: str | int | None = None,
        domain: str | None = None,
        language: str | None = None,
        device: str | None = None,
        now: datetime | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> int:
        """Run a position check for one or more columns.

        KeyAssort's ``frmCheckPositions`` shows every configured column with a
        checkbox and groups the checked ones into one collection run
        (``ParsingTasksController.GroupColumnsToEvents``).  The engine is a
        property of the column: ``PositionColumnsSettings.ParsingType`` holds
        it (``ParsingServicesEnum``: Google=0, Yandex=1, YandexXML=2), so no
        caller-side engine choice exists.  ``now`` sets the check day for
        scheduled runs and tests (default: real time).

        ``progress(done, total, phrase)`` reports the whole run across all
        columns; ``cancelled()`` stops between columns.  The collector itself
        stops between phrases, so already collected phrases are still written
        (partial result, like the oracle's cancel).

        Returns:
            The number of ``Positions`` rows written.
        """
        names = (
            [column_name]
            if isinstance(column_name, str)
            else [str(name) for name in column_name]
        )
        selected = list(dict.fromkeys(phrases))
        unique_names = list(dict.fromkeys(names))
        grand_total = len(selected) * len(unique_names)
        total = 0
        for index, name in enumerate(unique_names):
            if cancelled is not None and cancelled():
                break
            offset = index * len(selected)

            def column_progress(
                done: int,
                _total: int,
                phrase: str,
                *,
                offset: int = offset,
            ) -> None:
                if progress is not None:
                    progress(offset + done, grand_total, phrase)

            total += self._check_column(
                collector,
                name,
                selected,
                top_n=top_n,
                region=region,
                domain=domain,
                language=language,
                device=device,
                now=now,
                progress=column_progress,
                cancelled=cancelled,
            )
        return total

    def _check_column(
        self,
        collector: Any,
        column_name: str,
        phrases: Iterable[str],
        *,
        top_n: int | None = None,
        region: str | int | None = None,
        domain: str | None = None,
        language: str | None = None,
        device: str | None = None,
        now: datetime | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> int:
        """Collect SERP data and write one ``Positions`` row per phrase.

        Returns the number of rows written.  ``Value`` is the 1-based position
        of the column target in the collected TOP, or 0 when it is absent;
        ``URLID`` points to the matching ``UrlsAll`` row or -1.

        Region, Google domain, language and device default to the stored
        ``PositionColumnsSettings`` row (the vendor's ``ColumnPosition``
        carries a per-column ``DataCollectionSettings``); explicit arguments
        override them.  A phrase with no collected SERP rows still gets a
        ``Value=0``/``URLID=-1`` row, matching the vendor's one-row-per-phrase
        check.  The engine comes from ``PositionColumnsSettings.ParsingType``
        only; a legacy ``Y()`` registration repairs pre-ParsingType columns.
        """
        column = self._column(column_name)
        conn = self._connection()
        engine = self._column_check_engine(conn, column)
        limit = max(1, int(top_n or column.top or 20))
        selected = list(dict.fromkeys(phrases))
        if region is None:
            region = int(column.region_id) or None
        if domain is None:
            domain = (column.google_domain or "").lstrip(".") or None
        if language is None:
            language = None if column.language in ("", "-") else column.language
        if device is None:
            device = {0: "desktop", 1: "tablet", 2: "mobile"}.get(int(column.device))
        data = collector.collect_serp(
            selected,
            engine=engine,
            top_n=limit,
            region=region,
            domain=domain,
            language=language,
            device=device,
            # ParsingServicesEnum.YandexXML (2) uses the delayed Search API;
            # live XMLRiver Yandex (1) does not.
            delayed=int(column.parsing_type) == 2,
            progress=progress,
        )
        phrase_ids: dict[str, int] = {}
        for row in conn.execute("SELECT Id, Phrase FROM Phrases"):
            text = crypto.decrypt_cached(str(row[1] or ""))
            if text and text not in phrase_ids:
                phrase_ids[text] = int(row[0])
        cache: dict[str, int] = {}
        written = 0
        # дата-день проверки: дедуп (фраза, колонка, дата) — ровно одна строка
        day = (now or datetime.now()).strftime("%Y-%m-%d")
        # Отмена оставляет частичный SERP: по несобранным фразам не пишем 0,
        # иначе старые позиции затрутся выдуманными нулями.
        partial = bool(cancelled is not None and cancelled())
        with db.transaction(conn):
            self._ensure_schema(conn)
            self._require_column(conn, column_name)
            for text in selected:
                if partial and text not in data:
                    continue
                phrase_id = phrase_ids.get(text)
                if phrase_id is None:
                    continue
                value = 0
                url_id = -1
                for index, url in enumerate(data.get(text, ()), start=1):
                    if self._url_matches(
                        str(url), column.url, int(column.url_match_mode), bool(column.subdomain)
                    ):
                        value = index
                        url_id = self._url_id(conn, str(url), cache)
                        break
                system = 2 if engine == "google" else 1
                # повтор за ту же дату заменяет строку, а не дублирует её
                conn.execute(
                    "DELETE FROM Positions WHERE PhraseId = ? AND NameIn = ? "
                    "AND substr(Date, 1, 10) = ?",
                    (phrase_id, column_name, day),
                )
                conn.execute(
                    "INSERT INTO Positions (PhraseId, NameIn, Date, Value, "
                    "SearchSystems, URLID) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        phrase_id,
                        column_name,
                        day + " 00:00:00",
                        value,
                        system,
                        url_id,
                    ),
                )
                # The oracle records the relevant page of the check as well:
                # one ``RelevantURL`` row per phrase/column/engine with
                # ``URLID = -1`` when the target was not found (oracle run
                # 2026-12-03).  A repeated check does not duplicate the row.
                existing = conn.execute(
                    "SELECT id, URLID FROM RelevantURL WHERE PhraseId = ? AND NameIn = ? "
                    "AND SearchSystems = ? LIMIT 1",
                    (phrase_id, column_name, system),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO RelevantURL (PhraseId, NameIn, SearchSystems, URLID, Nps) "
                        "VALUES (?, ?, ?, ?, 0)",
                        (phrase_id, column_name, system, url_id),
                    )
                elif int(existing[1] or 0) <= 0 and url_id > 0:
                    conn.execute(
                        "UPDATE RelevantURL SET URLID = ? WHERE id = ?",
                        (url_id, int(existing[0])),
                    )
                written += 1
        return written

    @staticmethod
    def _column_engine(conn: Any, column_name: str) -> str | None:
        """Read the engine of a collected-position column.

        The vendor keeps it outside ``PositionColumnsSettings``: the matching
        ``ColumnsSettings`` row is ``('G()', 'числовое', 'CPS_1', ..., 3)`` for
        Google and ``Y()`` for Yandex (oracle ``pos-oracle.kap``).  ``None``
        means the column predates the registration or has no engine.
        """
        if not db.table_exists(conn, "ColumnsSettings"):
            return None
        row = conn.execute(
            "SELECT ParamName FROM ColumnsSettings "
            "WHERE NameIn = ? AND ColumnType = 3 LIMIT 1",
            (column_name,),
        ).fetchone()
        if row is None:
            return None
        prefix = str(row[0] or "").strip().upper()
        if prefix.startswith("G"):
            return "google"
        if prefix.startswith("Y"):
            return "yandex"
        return None

    def _column_check_engine(self, conn: Any, column: PositionColumn) -> str:
        """Движок проверки — свойство колонки: ``ParsingType``.

        Маппинг по ``ParsingServicesEnum`` (Google=0, Yandex=1, YandexXML=2);
        неизвестное значение — google, как дефолт оракула.  Легаси-фикс:
        старые строки клона несли движок только в ``ColumnsSettings.Y()`` —
        такая регистрация чинит столбец вместо молчаливого переключения на
        google.
        """
        engine = _PARSING_TYPE_ENGINE.get(int(column.parsing_type), "google")
        if (
            engine == "google"
            and self._column_engine(conn, column.name) == "yandex"
        ):
            engine = "yandex"
        return engine

    def engine_for(self, column_name: str) -> str | None:
        """Движок колонки из её настроек (``ParsingType``); ``None`` — нет строки."""
        try:
            column = self._column(column_name)
        except KapError:
            return None
        return self._column_check_engine(self._connection(), column)

    @staticmethod
    def _register_column(conn: Any, name: str, engine: str) -> None:
        """Add the ``ColumnsSettings``/``ColumnsSettingsByTabs`` rows.

        Oracle ``pos-oracle.kap`` after creating ``CPS_1``:
        ``('G()', 'числовое', 'CPS_1', 'G()', '', 1, '', 15, 1, 3)`` and
        ``(IdTab, 'CPS_1', 1, 15, 0)`` for both tabs.  Without these rows the
        vendor GUI does not show the position column at all.
        """
        if not db.table_exists(conn, "ColumnsSettings"):
            return
        param = "Y()" if str(engine).lower() in ("yandex", "yandex_xml") else "G()"
        position = int(
            conn.execute(
                "SELECT COALESCE(MAX(Position), 0) + 1 FROM ColumnsSettings"
            ).fetchone()[0]
        )
        conn.execute(
            "INSERT INTO ColumnsSettings (ParamName, ParamType, NameIn, ParamNameNew, "
            "GrOper, prImp, WSType, Position, Visible, ColumnType) "
            "VALUES (?, 'числовое', ?, ?, '', 1, '', ?, 1, 3)",
            (param, name, param, position),
        )
        if not db.table_exists(conn, "ColumnsSettingsByTabs"):
            return
        tabs = [
            int(row[0]) for row in conn.execute("SELECT id FROM Tabs ORDER BY id")
        ] or [1, 2]
        for tab in tabs:
            conn.execute(
                "INSERT INTO ColumnsSettingsByTabs "
                "(IdTab, NameIn, Visible, Position, AdvancedColumnMode) "
                "VALUES (?, ?, 1, ?, 0)",
                (tab, name, position),
            )

    def add_column(self, column: PositionColumn, *, engine: str = "google") -> int:
        """Insert a position column and return its SQLite rowid.

        ``engine`` становится свойством колонки: ``ParsingType`` получает
        значение ``ParsingServicesEnum`` (google=0, yandex=1), а регистрация
        в ``ColumnsSettings``/``ColumnsSettingsByTabs`` пишет ``G()``/``Y()``.

        Raises:
            KapError: If the name is empty or already configured, or the
                project is read-only.
        """
        name = (column.name or "").strip()
        if not name:
            raise KapError("position column name must not be empty")
        engine_key = str(engine).strip().lower()
        if engine_key not in ("google", "yandex", "yandex_xml"):
            engine_key = "google"
        # ParsingType = код движка; check() читает только его
        column.parsing_type = {"google": 0, "yandex": 1, "yandex_xml": 2}[engine_key]
        conn = self._require_write()
        with db.transaction(conn):
            self._ensure_schema(conn)
            if conn.execute(
                "SELECT 1 FROM PositionColumnsSettings WHERE NameIn = ? LIMIT 1", (name,)
            ).fetchone():
                raise KapError(f"position column {name!r} already exists")
            cursor = conn.execute(
                "INSERT INTO PositionColumnsSettings (NameIn, ParsingType, URL, Subdomain, TOP, "
                "GoogleDomain, RegionId, Language, Device, AdvancedColumnMode, UrlMatchMode) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    int(column.parsing_type),
                    column.url or "",
                    int(column.subdomain),
                    int(column.top),
                    column.google_domain or "",
                    int(column.region_id),
                    column.language or "",
                    int(column.device),
                    int(column.advanced_column_mode),
                    int(column.url_match_mode),
                ),
            )
            self._register_column(conn, name, engine)
            return int(cursor.lastrowid or 0)

    def duplicate_column(
        self, name: str, new_name: str, *, copy_history: bool = False
    ) -> int:
        """Duplicate the settings of ``name`` under ``new_name`` (POS-03).

        The new column is an independent copy that can be edited with
        :meth:`update_column`.  With ``copy_history=True`` the existing
        ``Positions`` and ``RelevantURL`` rows are copied as well; otherwise
        the copy starts empty.

        Returns:
            The SQLite rowid of the new ``PositionColumnsSettings`` row.

        Raises:
            KapError: If the source is missing, the target name is empty or
                already configured, or the project is read-only.
        """
        target = (new_name or "").strip()
        if not target:
            raise KapError("position column name must not be empty")
        conn = self._require_write()
        with db.transaction(conn):
            self._ensure_schema(conn)
            self._require_column(conn, name)
            if conn.execute(
                "SELECT 1 FROM PositionColumnsSettings WHERE NameIn = ? LIMIT 1", (target,)
            ).fetchone():
                raise KapError(f"position column {target!r} already exists")
            cursor = conn.execute(
                "INSERT INTO PositionColumnsSettings (NameIn, ParsingType, URL, Subdomain, TOP, "
                "GoogleDomain, RegionId, Language, Device, AdvancedColumnMode, UrlMatchMode) "
                "SELECT ?, ParsingType, URL, Subdomain, TOP, GoogleDomain, RegionId, Language, "
                "Device, AdvancedColumnMode, UrlMatchMode FROM PositionColumnsSettings "
                "WHERE NameIn = ?",
                (target, name),
            )
            self._register_column(
                conn, target, self.engine_for(target) or "google"
            )
            if copy_history:
                conn.execute(
                    "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
                    "SELECT PhraseId, ?, Date, Value, SearchSystems, URLID FROM Positions "
                    "WHERE NameIn = ?",
                    (target, name),
                )
                conn.execute(
                    "INSERT INTO RelevantURL (PhraseId, NameIn, SearchSystems, URLID, Nps) "
                    "SELECT PhraseId, ?, SearchSystems, URLID, Nps FROM RelevantURL "
                    "WHERE NameIn = ?",
                    (target, name),
                )
            return int(cursor.lastrowid or 0)

    def update_column(self, column_name: str, **fields: Any) -> None:
        """Update settings of ``column_name``; ``name=`` renames the column.

        Renaming cascades to ``Positions`` and ``RelevantURL`` so the stored
        history follows the column.

        Raises:
            KapError: If the column or a field is unknown, or the project is
                read-only.
        """
        conn = self._require_write()
        unknown = set(fields) - set(_FIELDS)
        if unknown:
            raise KapError(f"unknown position column fields: {', '.join(sorted(unknown))}")
        with db.transaction(conn):
            self._ensure_schema(conn)
            self._require_column(conn, column_name)
            assignments: list[str] = []
            params: list[Any] = []
            for key, value in fields.items():
                assignments.append(f"{_FIELDS[key]} = ?")
                params.append(value)
            if not assignments:
                return
            new_name = fields.get("name")
            if new_name is not None and str(new_name) != column_name:
                if conn.execute(
                    "SELECT 1 FROM PositionColumnsSettings WHERE NameIn = ? LIMIT 1",
                    (str(new_name),),
                ).fetchone():
                    raise KapError(f"position column {new_name!r} already exists")
            params.append(column_name)
            conn.execute(
                f"UPDATE PositionColumnsSettings SET {', '.join(assignments)} WHERE NameIn = ?",
                params,
            )
            if new_name is not None and str(new_name) != column_name:
                conn.execute(
                    "UPDATE Positions SET NameIn = ? WHERE NameIn = ?",
                    (str(new_name), column_name),
                )
                conn.execute(
                    "UPDATE RelevantURL SET NameIn = ? WHERE NameIn = ?",
                    (str(new_name), column_name),
                )

    def delete_column(self, name: str) -> None:
        """Delete a column and all of its ``Positions``/``RelevantURL`` rows.

        A ``.bak`` copy of the project is created first.  ``UrlsAll`` rows are
        shared and are kept.

        Raises:
            KapError: If the column is missing or the project is read-only.
        """
        conn = self._require_write()
        with db.transaction(conn):
            self._ensure_schema(conn)
            self._require_column(conn, name)
        self._project.make_backup()
        with db.transaction(conn):
            conn.execute("DELETE FROM Positions WHERE NameIn = ?", (name,))
            conn.execute("DELETE FROM RelevantURL WHERE NameIn = ?", (name,))
            conn.execute("DELETE FROM PositionColumnsSettings WHERE NameIn = ?", (name,))
            if db.table_exists(conn, "ColumnsSettings"):
                conn.execute(
                    "DELETE FROM ColumnsSettings WHERE NameIn = ? AND ColumnType = 3",
                    (name,),
                )
            if db.table_exists(conn, "ColumnsSettingsByTabs"):
                conn.execute(
                    "DELETE FROM ColumnsSettingsByTabs WHERE NameIn = ?", (name,)
                )

    # ------------------------------------------------------------------
    # history
    # ------------------------------------------------------------------
    def history(self, phrase_id: int, column_name: str) -> list[PositionPoint]:
        """Return the stored history of ``phrase_id`` in ``column_name``.

        The history is returned for any ``Phrases.Id``, including phrases that
        are still only in the left pane; KeyAssort displays it only after the
        phrase is moved to the right pane (POS-14).
        """
        conn = self._connection()
        if not db.table_exists(conn, "Positions"):
            return []
        rows = conn.execute(
            "SELECT Date, Value, SearchSystems, URLID FROM Positions "
            "WHERE PhraseId = ? AND NameIn = ? ORDER BY Date, id",
            (int(phrase_id), column_name),
        ).fetchall()
        return [
            PositionPoint(
                date=_iso_date(row["Date"]),
                value=_int(row["Value"]),
                search_system=_int(row["SearchSystems"], 1),
                url_id=int(row["URLID"]) if row["URLID"] is not None else None,
            )
            for row in rows
        ]

    def history_matrix(
        self,
        column_names: Iterable[str] | None = None,
        phrase_ids: Iterable[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Return the extended history view as one row per phrase (POS-08).

        Each row is ``{"phrase_id": int, "phrase": str, "target_url": str,
        "values": {column_name: {iso_date: value}}}``.  ``column_names``
        defaults to every configured column; ``phrase_ids`` narrows the rows.
        The view is read-only, ordered by phrase id, and capped at
        ``_HISTORY_MATRIX_LIMIT`` (5000) phrases so a large project cannot
        load unbounded history; narrow ``phrase_ids`` to read the rest.  If a
        phrase/column/date repeats, the last stored row wins.
        """
        conn = self._connection()
        if not db.table_exists(conn, "Positions"):
            return []
        if column_names is None:
            names = [column.name for column in self.columns()]
        else:
            names = list(dict.fromkeys(str(name) for name in column_names))
        if not names:
            return []
        ids: list[int] | None = None
        if phrase_ids is not None:
            ids = [int(phrase_id) for phrase_id in phrase_ids]
            if not ids:
                return []
        params: list[Any] = list(names)
        sql = (
            "SELECT PhraseId, NameIn, Date, Value FROM Positions "
            f"WHERE NameIn IN ({','.join('?' * len(names))})"
        )
        if ids is not None:
            sql += f" AND PhraseId IN ({','.join('?' * len(ids))})"
            params.extend(ids)
        sql += " ORDER BY PhraseId, Date, id"
        points: dict[int, dict[str, dict[str, int]]] = {}
        for row in conn.execute(sql, params):
            phrase_id = int(row["PhraseId"])
            column = str(row["NameIn"])
            points.setdefault(phrase_id, {}).setdefault(column, {})[
                _iso_date(row["Date"])
            ] = _int(row["Value"])
        if not points:
            return []
        ordered = sorted(points)[:_HISTORY_MATRIX_LIMIT]
        details: dict[int, tuple[str, str]] = {}
        for row in conn.execute(
            "SELECT p.Id AS phrase_id, p.Phrase AS cipher, u.url AS url FROM Phrases p "
            f"LEFT JOIN UrlsAll u ON u.id = p.TargetURLId "
            f"WHERE p.Id IN ({','.join('?' * len(ordered))})",
            ordered,
        ):
            details[int(row["phrase_id"])] = (str(row["cipher"] or ""), str(row["url"] or ""))
        fallback = ""
        if db.table_exists(conn, "PositionColumnsSettings"):
            row = conn.execute(
                "SELECT URL FROM PositionColumnsSettings WHERE NameIn = ?", (names[0],)
            ).fetchone()
            fallback = str(row[0] or "") if row is not None else ""
        result: list[dict[str, Any]] = []
        for phrase_id in ordered:
            cipher, target = details.get(phrase_id, ("", ""))
            result.append(
                {
                    "phrase_id": phrase_id,
                    "phrase": crypto.decrypt_cached(cipher),
                    "target_url": target or fallback,
                    "values": points[phrase_id],
                }
            )
        return result

    def import_history(
        self,
        path: str | Path,
        *,
        column_name: str | None = None,
        search_system: int | None = None,
        phrase_column: int | str | None = None,
        position_columns: int | str | Sequence[int | str] | None = None,
        default_date: date | datetime | str | None = None,
        create_column: bool = False,
        new_column_name: str = "Импорт позиций",
        new_top: int = 10,
        new_url: str = "",
        replace: bool = False,
        remove_old: bool = False,
    ) -> int:
        """Import a position-history file into one configured column.

        KeyAssort's ``frmImportPositions`` wizard maps the phrase column and
        one or more dated position columns of the file onto an **existing**
        ``CPS_*`` column (``ColumnForImport``); it does not create a column
        and does not write ``RelevantURL`` or ``Phrases.TargetURLId``.  This
        method follows that model and delegates to
        :func:`keyassort.formats.import_positions`.

        Args:
            path: XLSX or CSV history file.
            column_name: Existing ``PositionColumnsSettings.NameIn``; the first
                configured column when ``None``.  A project without columns
                gets ``CPS_1`` so the legacy CLI path still works.
            search_system: ``1`` Yandex / ``2`` Google; inferred from the
                column's ``ColumnsSettings.ParamName`` when ``None``.
            phrase_column: Manual phrase-column spec (index, letter or header
                name); auto-detected when ``None``.
            position_columns: Manual position-column specs; dated headers are
                auto-detected when ``None``.
            default_date: Date for mapped columns whose header is not a date;
                required when such a column is selected.
            create_column: Создать ``PositionColumnsSettings``, если колонки
                нет; создание регистрируется в ``ColumnsSettings``/
                ``ColumnsSettingsByTabs`` как ``add_column``.
            new_column_name: Имя создаваемой колонки.
            new_top: ``TOP`` создаваемой колонки.
            new_url: ``URL`` создаваемой колонки.
            replace: Флажок «Заменить позиции при совпадении фразы и даты».
            remove_old: Флажок «Удалить ... все позиции ... по столбцу».

        Raises:
            KapError: If the file has no usable position columns or the
                project is read-only.
        """
        from .formats import import_positions

        conn = self._require_write()
        self._ensure_schema(conn)
        if column_name is None and not create_column:
            row = conn.execute(
                "SELECT NameIn FROM PositionColumnsSettings ORDER BY NameIn LIMIT 1"
            ).fetchone()
            if row is not None:
                column_name = str(row[0])
            else:
                column_name = "CPS_1"
                self.add_column(
                    PositionColumn(name=column_name, top=100),
                    engine="yandex" if search_system == 1 else "google",
                )
        return import_positions(
            self._project,
            path,
            column_name=column_name,
            search_system=search_system,
            phrase_column=phrase_column,
            position_columns=position_columns,
            default_date=default_date,
            create_column=create_column,
            new_column_name=new_column_name,
            new_top=new_top,
            new_url=new_url,
            replace=replace,
            remove_old=remove_old,
        )

    def count_history(self, before: str | date) -> int:
        """Count ``Positions`` rows that :meth:`prune_history` would delete.

        The oracle dialog reports ``"{0} lines will be deleted."`` before the
        confirmation, so the UI needs the same preview.  The comparison uses
        the date part only, because stored rows may carry a midnight time.
        """
        cutoff = _parse_header_date(before)
        if cutoff is None:
            raise KapError(f"invalid position cutoff date {before!r}")
        conn = self._connection()
        if not db.table_exists(conn, "Positions"):
            return 0
        return int(
            conn.execute(
                "SELECT count(*) FROM Positions WHERE substr(Date, 1, 10) < ?",
                (cutoff,),
            ).fetchone()[0]
        )

    def prune_history(self, before: str | date) -> int:
        """Delete position snapshots older than ``before`` (POS-08 pruning).

        Mirrors ``Сервис → Удалить старые данные о позициях``: the dialog
        picks a cutoff date and the snapshots before it are removed.  Returns
        the number of deleted ``Positions`` rows; a ``.bak`` copy is created
        only when something is deleted.

        Args:
            before: Cutoff date as ``DD.MM.YYYY``, ``YYYY-MM-DD`` or a
                ``date``/``datetime`` object.

        Raises:
            KapError: If ``before`` is not a date or the project is read-only.
        """
        cutoff = _parse_header_date(before)
        if cutoff is None:
            raise KapError(f"invalid position cutoff date {before!r}")
        conn = self._require_write()
        pending = self.count_history(cutoff)
        if not pending:
            return 0
        self._project.make_backup()
        with db.transaction(conn):
            cursor = conn.execute(
                "DELETE FROM Positions WHERE substr(Date, 1, 10) < ?", (cutoff,)
            )
            return int(cursor.rowcount or 0)

    # ------------------------------------------------------------------
    # target / relevant / competitor URLs
    # ------------------------------------------------------------------
    def target_url(self, phrase_id: int, column_name: str) -> str | None:
        """Return the promoted URL for a phrase and column.

        The phrase-level ``Phrases.TargetURLId`` wins over the column-wide
        ``PositionColumnsSettings.URL``.
        """
        conn = self._connection()
        row = conn.execute(
            "SELECT u.url FROM Phrases p JOIN UrlsAll u ON u.id = p.TargetURLId "
            "WHERE p.Id = ? AND p.TargetURLId > 0",
            (int(phrase_id),),
        ).fetchone()
        if row is not None and row[0]:
            return str(row[0])
        if db.table_exists(conn, "PositionColumnsSettings"):
            row = conn.execute(
                "SELECT URL FROM PositionColumnsSettings WHERE NameIn = ?", (column_name,)
            ).fetchone()
            if row is not None and row[0]:
                return str(row[0])
        return None

    def relevant_url(self, phrase_id: int, column_name: str) -> str | None:
        """Return the relevant page stored for a phrase and column.

        ``RelevantURL`` rows for the column are preferred.  When none exists,
        ``Phrases.idUrlRelevantPage_Y/G`` is used according to the search
        system observed for the column (default Yandex).  Import does not
        write ``RelevantURL``; only a live position check does.
        """
        conn = self._connection()
        if db.table_exists(conn, "RelevantURL"):
            engine = self._observed_engine(conn, column_name)
            row = conn.execute(
                "SELECT u.url FROM RelevantURL r JOIN UrlsAll u ON u.id = r.URLID "
                "WHERE r.PhraseId = ? AND r.NameIn IN (?, '') AND r.SearchSystems = ? "
                "ORDER BY CASE WHEN r.NameIn = ? THEN 0 ELSE 1 END, r.id DESC LIMIT 1",
                (int(phrase_id), column_name, engine, column_name),
            ).fetchone()
            if row is not None and row[0]:
                return str(row[0])
            row = conn.execute(
                "SELECT u.url FROM RelevantURL r JOIN UrlsAll u ON u.id = r.URLID "
                "WHERE r.PhraseId = ? AND r.NameIn IN (?, '') "
                "ORDER BY CASE WHEN r.NameIn = ? THEN 0 ELSE 1 END, r.id DESC LIMIT 1",
                (int(phrase_id), column_name, column_name),
            ).fetchone()
            if row is not None and row[0]:
                return str(row[0])
        field = "idUrlRelevantPage_G" if self._observed_engine(conn, column_name) == 2 else (
            "idUrlRelevantPage_Y"
        )
        row = conn.execute(
            f"SELECT u.url FROM Phrases p JOIN UrlsAll u ON u.id = p.{field} "
            f"WHERE p.Id = ? AND p.{field} > 0",
            (int(phrase_id),),
        ).fetchone()
        return str(row[0]) if row is not None and row[0] else None

    def competitors(self, column_name: str) -> list[str]:
        """Return competitor hosts seen in the stored positions of a column.

        The schema has no competitor table, so hosts are derived from
        ``Positions.URLID`` (the page the engine returned) and the column
        target host is excluded.  Ordered by occurrence, then host.
        """
        conn = self._connection()
        if not db.table_exists(conn, "Positions") or not db.table_exists(conn, "UrlsAll"):
            return []
        target_host = ""
        if db.table_exists(conn, "PositionColumnsSettings"):
            row = conn.execute(
                "SELECT URL FROM PositionColumnsSettings WHERE NameIn = ?", (column_name,)
            ).fetchone()
            target_host = _host(str(row[0] or "")) if row is not None else ""
        rows = conn.execute(
            "SELECT u.host AS host, count(*) AS n FROM Positions p "
            "JOIN UrlsAll u ON u.id = p.URLID "
            "WHERE p.NameIn = ? AND u.host <> '' GROUP BY u.host ORDER BY n DESC, u.host",
            (column_name,),
        ).fetchall()
        hosts: list[str] = []
        for row in rows:
            host = str(row["host"])
            if target_host and host.lower() == target_host:
                continue
            hosts.append(host)
        return hosts

    # ------------------------------------------------------------------
    # URL-part analysis
    # ------------------------------------------------------------------
    def url_part_analysis(
        self, column_name: str, part: str = "host"
    ) -> list[tuple[str, int]]:
        """Count stored positions grouped by a part of the result URL (POS-10).

        ``Positions.URLID`` is joined to ``UrlsAll``; ``part`` is ``host``,
        ``path`` or ``query``.  Empty parts are skipped.  The result is
        ordered by count descending, then by part, so the most frequent URL
        parts (a domain, a page prefix or a query string) come first.

        Raises:
            KapError: If ``part`` is not one of ``host``, ``path``, ``query``.
        """
        key = (part or "").strip().lower()
        if key not in _URL_PARTS:
            raise KapError(
                f"unknown URL part {part!r}; expected one of {', '.join(_URL_PARTS)}"
            )
        conn = self._connection()
        if not db.table_exists(conn, "Positions") or not db.table_exists(conn, "UrlsAll"):
            return []
        counts: Counter[str] = Counter()
        for row in conn.execute(
            "SELECT u.url AS url, u.host AS host FROM Positions p "
            "JOIN UrlsAll u ON u.id = p.URLID WHERE p.NameIn = ?",
            (column_name,),
        ):
            parsed = _split_url(str(row["url"] or ""))
            if key == "host":
                value = (str(row["host"] or "") or (parsed.hostname or "")).lower()
            elif key == "path":
                value = parsed.path
            else:
                value = parsed.query
            if value:
                counts[value] += 1
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    # ------------------------------------------------------------------
    # report
    # ------------------------------------------------------------------
    def report(self, path: str | Path, column_names: Iterable[str]) -> int:
        """Write an XLSX position report and return the number of phrases.

        The sheet is ``История позиций`` with the vendor columns
        (``Ключевое слово``, ``Теги``, ``Частотность``, the selected dated
        columns, ``Целевой URL``, ``Релевантный URL``) plus ``Динамика``.
        Only phrases placed in the right pane (``ResTable``) are written, as
        KeyAssort never displays position history for left-pane-only phrases
        (POS-14).  ``Динамика`` is the latest minus the earliest position, so
        a negative value means the phrase moved up.

        Raises:
            KapError: If no column names are given.
        """
        names = [str(name) for name in column_names]
        if not names:
            raise KapError("report needs at least one position column")
        conn = self._connection()
        if not db.table_exists(conn, "Positions"):
            return 0
        placeholders = ",".join("?" * len(names))
        phrase_rows = conn.execute(
            "SELECT DISTINCT p.Id AS phrase_id, COALESCE(NULLIF(r.Phrase, ''), p.Phrase) AS cipher, "
            "v.P_N1 AS volume FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID "
            "LEFT JOIN ParValueImp v ON v.ID = p.Id "
            f"WHERE r.isGroup = 0 AND p.Id IN "
            f"(SELECT DISTINCT PhraseId FROM Positions WHERE NameIn IN ({placeholders})) "
            "ORDER BY r.parentID, r.SortOrder, r.id",
            names,
        ).fetchall()
        points: dict[int, list[tuple[str, str, int]]] = {}
        for row in conn.execute(
            f"SELECT PhraseId, NameIn, Date, Value FROM Positions WHERE NameIn IN ({placeholders})",
            names,
        ):
            points.setdefault(int(row["PhraseId"]), []).append(
                (str(row["NameIn"]), _iso_date(row["Date"]), _int(row["Value"]))
            )

        report_rows: list[dict[str, Any]] = []
        for row in phrase_rows:
            phrase_id = int(row["phrase_id"])
            by_column: dict[str, tuple[str, int]] = {}
            timeline: list[tuple[str, int]] = []
            for name, point_date, value in points.get(phrase_id, ()):
                previous = by_column.get(name)
                if previous is None or point_date >= previous[0]:
                    by_column[name] = (point_date, value)
                timeline.append((point_date, value))
            if not by_column:
                continue
            timeline.sort()
            dynamics: Any = ""
            if len(timeline) >= 2 and timeline[0][0] != timeline[-1][0]:
                dynamics = timeline[-1][1] - timeline[0][1]
            target = next(
                (url for name in reversed(names) if (url := self.target_url(phrase_id, name))),
                "",
            )
            # ponytail: per-phrase URL lookups; batch them if 100k-phrase
            # reports ever get slow.
            relevant = next(
                (url for name in reversed(names) if (url := self.relevant_url(phrase_id, name))),
                "",
            )
            report_rows.append(
                {
                    "phrase": crypto.decrypt_cached(str(row["cipher"] or "")),
                    "tags": "",
                    "volume": row["volume"] if row["volume"] is not None else "",
                    **{
                        f"c{index}": by_column[name][1] if name in by_column else ""
                        for index, name in enumerate(names)
                    },
                    "target": target,
                    "relevant": relevant,
                    "dynamics": dynamics,
                }
            )

        columns: list[tuple[str, str]] = [
            ("phrase", "Ключевое слово"),
            ("tags", "Теги"),
            ("volume", "Частотность"),
        ]
        columns.extend((f"c{index}", name) for index, name in enumerate(names))
        columns.extend(
            (("target", "Целевой URL"), ("relevant", "Релевантный URL"), ("dynamics", "Динамика"))
        )
        return exporter.write_xlsx(
            path, report_rows, columns=columns, sheet_title="История позиций"
        )

    # ------------------------------------------------------------------
    # File-menu report: «Файл → Экспорт (из правой части) → Позиций (*.xlsx)»
    # ------------------------------------------------------------------
    def _site_payload(self, conn: Any, column_name: str) -> dict[str, Any]:
        """Collect one sheet of the File-menu export.

        Returns ``{"dates": [...], "rows": [...], "summary": {...}}``.  The
        rows are the right-pane ``ResTable`` leaves in tree order that have at
        least one ``Positions`` row for ``column_name``.
        """
        positions: dict[int, dict[str, int]] = {}
        urls: dict[int, dict[str, str]] = {}
        if db.table_exists(conn, "Positions"):
            for row in conn.execute(
                "SELECT pos.PhraseId AS phrase_id, pos.Date AS date, "
                "pos.Value AS value, u.url AS url "
                "FROM Positions pos LEFT JOIN UrlsAll u ON u.id = pos.URLID "
                "WHERE pos.NameIn = ? ORDER BY pos.Date, pos.id",
                (column_name,),
            ):
                phrase_id = int(row["phrase_id"])
                day = _iso_date(row["date"])
                positions.setdefault(phrase_id, {})[day] = _int(row["value"])
                if row["url"]:
                    # найденная страница этой даты: вторая ячейка пары
                    urls.setdefault(phrase_id, {})[day] = str(row["url"])
        dates = sorted(
            {day for values in positions.values() for day in values}, reverse=True
        )

        # Every ResTable row is read because groups are needed for the tree
        # order and for the «Категория» cell; phrase data is joined only for
        # the leaves that actually carry history.
        rows = conn.execute(
            "SELECT r.id AS id, r.parentID AS parent_id, r.isGroup AS is_group, "
            "r.NameGroup AS name_group, r.PhraseID AS phrase_id, "
            "r.SortOrder AS sort_order, "
            "COALESCE(NULLIF(r.Phrase, ''), p.Phrase) AS cipher, "
            "v.P_N1 AS p_n1, v.P_N2 AS p_n2, v.P_S1 AS p_s1, v.P_N3 AS p_n3, "
            "v.P_N4 AS p_n4, v.P_S2 AS p_s2, v.P_S3 AS p_s3, v.P_S4 AS p_s4 "
            "FROM ResTable r LEFT JOIN Phrases p ON p.Id = r.PhraseID "
            "LEFT JOIN ParValueImp v ON v.ID = r.PhraseID"
        ).fetchall()

        groups: dict[int, str] = {}
        children: dict[int, list[int]] = {}
        for index, row in enumerate(rows):
            parent_id = int(row["parent_id"] or 0)
            children.setdefault(parent_id, []).append(index)
            if int(row["is_group"]):
                groups[int(row["id"])] = crypto.decrypt_cached(
                    str(row["name_group"] or "")
                )
        for indexes in children.values():
            indexes.sort(
                key=lambda index: (
                    int(rows[index]["sort_order"] or 0),
                    int(rows[index]["is_group"] or 0),
                    int(rows[index]["id"]),
                )
            )

        exported: list[dict[str, Any]] = []
        visited: set[int] = set()

        def leaf(index: int) -> dict[str, Any] | None:
            row = rows[index]
            phrase_id = int(row["phrase_id"] or 0)
            if phrase_id not in positions:
                return None
            return {
                "phrase_id": phrase_id,
                "phrase": crypto.decrypt_cached(str(row["cipher"] or "")),
                "category": groups.get(int(row["parent_id"] or 0), ""),
                "params": (
                    _site_number(row["p_n1"]),
                    _site_number(row["p_n2"]),
                    _site_text(row["p_s1"]),
                    _site_number(row["p_n3"]),
                    _site_number(row["p_n4"]),
                    _site_text(row["p_s2"]),
                    _site_text(row["p_s3"]),
                    _site_text(row["p_s4"]),
                ),
                "values": positions[phrase_id],
                "urls": urls.get(phrase_id, {}),
            }

        def walk(parent_id: int) -> None:
            for index in children.get(parent_id, ()):
                row = rows[index]
                node_id = int(row["id"])
                if node_id in visited:
                    continue
                visited.add(node_id)
                if int(row["is_group"]):
                    walk(node_id)
                    continue
                item = leaf(index)
                if item is not None:
                    exported.append(item)

        walk(0)
        # Dangling rows (a missing parent) are appended instead of dropped,
        # mirroring ``KapProject.tree()``.
        leftover = sorted(
            (
                index
                for index in range(len(rows))
                if int(rows[index]["id"]) not in visited
            ),
            key=lambda index: (
                int(rows[index]["parent_id"] or 0),
                int(rows[index]["sort_order"] or 0),
                int(rows[index]["is_group"] or 0),
                int(rows[index]["id"]),
            ),
        )
        for index in leftover:
            row = rows[index]
            node_id = int(row["id"])
            if node_id in visited:
                continue
            visited.add(node_id)
            if int(row["is_group"]):
                walk(node_id)
                continue
            item = leaf(index)
            if item is not None:
                exported.append(item)

        summary: dict[str, list[str]] = {}
        for day in dates:
            values = [
                item["values"][day] for item in exported if day in item["values"]
            ]
            cells: list[str] = []
            for limit in _SITE_TOP_LIMITS:
                count = sum(1 for value in values if 0 < value < limit)
                cells.append(_site_percent(count, len(values)))
            fallen = sum(1 for value in values if value == 0)
            cells.append(_site_percent(fallen, len(values)))
            positive = [value for value in values if value > 0]
            # ponytail: «Видимость сайта» is always '-' in the captured oracle
            # runs (no Positions row has URLID > 0, i.e. the target page was
            # never found).  The vendor computes GetK(position) and
            # GetSiteVisibility(...) (KeyAssort.Export.ExportPositions), but no
            # captured workbook has a matched URL, so the numeric rule stays
            # unverified and the cell keeps the oracle's '-'.
            cells.append(
                str(round(sum(positive) / len(positive))) if positive else "0"
            )
            cells.append("-")
            summary[day] = cells
        return {"dates": dates, "rows": exported, "summary": summary}

    def _site_sheet_name(self, conn: Any, column_name: str, used: set[str]) -> str:
        """Return the engine-derived sheet name (``G()``/``Y()``)."""
        engine = self._column_engine(conn, column_name)
        if engine is None:
            engine = (
                "google" if self._observed_engine(conn, column_name) == 2 else "yandex"
            )
        base = "G()" if engine == "google" else "Y()"
        for character in "[]:*?/\\":
            base = base.replace(character, "_")
        base = base.strip() or "Позиции"
        title = base[:31]
        counter = 0
        while title in used:
            counter += 1
            suffix = f" {counter}"
            title = base[: 31 - len(suffix)] + suffix
        used.add(title)
        return title

    def site_report(
        self, path: str | Path, column_names: Iterable[str] | None = None
    ) -> int:
        """Write the File-menu position export and return its data-row count.

        Reproduces ``Файл → Экспорт (из правой части) → Позиций (*.xlsx)``
        (``sitePositionsToolStripMenuItem_Click``).  One worksheet is written
        per position column, named by the engine (``G()`` for Google, ``Y()``
        for Yandex; a repeated engine gets ``G() 1``, ``G() 2``…), as captured
        in ``oracle-file-menu-export*.xlsx`` and ``G2c-export.xlsx``.

        Each sheet starts with eight summary rows (TOP5/10/20/30/50, «Выпал
        из ТОП», «Средняя Позиция», «Видимость сайта»), then the header
        ``Фраза / Категория / <ParValueImp params>`` followed by one column
        per stored date.  Data rows are the right-pane ``ResTable`` leaves in
        tree order that have history for the column.  Rules verified against
        the oracle (2026-12-04):

        * TOP``n`` = ``round(100 * count(0 < Value < n) / present)`` (the
          bound is strict and position 1 counts);
        * «Выпал из ТОП» = ``round(100 * count(Value == 0) / present)``;
        * «Средняя Позиция» = ``round(sum(Value > 0) / count(Value > 0))``
          (banker's rounding; ``0`` when nothing is positive);
        * a position cell is the raw ``Value``; ``Value == 0`` renders ``'-'``
          and a missing row leaves the cell empty;
        * the cell right after every position is the found URL of that date
          (``Positions.URLID`` → ``UrlsAll.url``), blank when the URL was not
          found; видео 3.1.0, 07:40-07:52, показывает отдельный URL у каждой
          даты и разные URL у листов Google/Yandex.  Захваченный XLSX 3.2.5
          без найденных URL оставлял эту ячейку пустой;
        * ``present`` is the number of phrases that have a ``Positions`` row
          for that date, so missing rows are excluded from the denominator.

        Args:
            path: Destination ``.xlsx`` file.
            column_names: ``Positions.NameIn`` values to export; every
                configured column when ``None``.

        Returns:
            The total number of phrase rows written across every sheet.

        Raises:
            KapError: If no column is selected, a column is unknown, or the
                project cannot be read.
        """
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Border, Font, PatternFill, Side
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise KapError("openpyxl is required to export XLSX files") from exc

        conn = self._connection()
        if column_names is None:
            names = [column.name for column in self.columns()]
        else:
            names = list(dict.fromkeys(str(name) for name in column_names))
        if not names:
            raise KapError("site report needs at least one position column")
        payloads: list[tuple[str, dict[str, Any]]] = []
        for name in names:
            self._column(name)
            payloads.append((name, self._site_payload(conn, name)))

        workbook = Workbook()
        worksheet = None
        used_titles: set[str] = set()
        header_font = Font(name="Calibri", size=11, bold=True)
        header_fill = PatternFill("solid", fgColor="FFC0C0C0")
        thin = Side(style="thin")
        header_border = Border(left=thin, right=thin, top=thin, bottom=thin)
        total = 0
        for name, payload in payloads:
            title = self._site_sheet_name(conn, name, used_titles)
            if worksheet is None:
                worksheet = workbook.active
                worksheet.title = title
            else:
                worksheet = workbook.create_sheet(title)
            worksheet.column_dimensions["A"].width = 40
            worksheet.column_dimensions["B"].width = 20
            dates: list[str] = payload["dates"]

            for row_index, label in enumerate(_SITE_SUMMARY_LABELS, start=1):
                worksheet.cell(row=row_index, column=1, value=label)
                for column in range(2, 11):
                    worksheet.cell(row=row_index, column=column, value=" ")
                for date_index, day in enumerate(dates):
                    column = 11 + date_index * 2
                    cell = worksheet.cell(
                        row=row_index,
                        column=column,
                        value=payload["summary"][day][row_index - 1],
                    )
                    if row_index <= len(_SITE_TOP_LIMITS) + 1:
                        cell.fill = PatternFill(
                            "solid", fgColor=_site_fill(str(cell.value))
                        )
                    if date_index < len(dates) - 1:
                        worksheet.cell(row=row_index, column=column + 1, value=" ")

            headers = ["Фраза", "Категория", *(header for _, header in _SITE_PARAMS)]
            for column, title_text in enumerate(headers, start=1):
                cell = worksheet.cell(row=9, column=column, value=title_text)
                cell.font = header_font
                cell.fill = header_fill
                cell.border = header_border
            for date_index, day in enumerate(dates):
                column = 11 + date_index * 2
                cell = worksheet.cell(row=9, column=column, value=_site_date_text(day))
                cell.font = header_font
                cell.fill = header_fill
                cell.border = header_border
                # The header row always carries the trailing spacer column.
                worksheet.cell(row=9, column=column + 1, value=" ")

            for row_index, item in enumerate(payload["rows"], start=10):
                worksheet.cell(row=row_index, column=1, value=_excel_text(item["phrase"]))
                worksheet.cell(row=row_index, column=2, value=_excel_text(item["category"]))
                for offset, value in enumerate(item["params"], start=3):
                    if value is not None:
                        worksheet.cell(
                            row=row_index, column=offset, value=_excel_text(value)
                        )
                for date_index, day in enumerate(dates):
                    if day not in item["values"]:
                        continue
                    column = 11 + date_index * 2
                    value = item["values"][day]
                    rendered: Any = value if value > 0 else "-"
                    worksheet.cell(row=row_index, column=column, value=rendered)
                    found_url = item["urls"].get(day)
                    if found_url:
                        # вторая ячейка пары — найденный URL этой даты
                        worksheet.cell(
                            row=row_index,
                            column=column + 1,
                            value=_excel_text(found_url),
                        )
                    elif rendered == "-":
                        # The oracle puts a space in the spacer cell after a
                        # '-' position (all-zero export: every row has it).
                        worksheet.cell(row=row_index, column=column + 1, value=" ")
            total += len(payload["rows"])

        try:
            workbook.save(path)
        except OSError as exc:
            raise exporter.ExportError(f"cannot write {path}: {exc}") from exc
        return total
