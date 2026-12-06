"""Import/export formats for KeyAssort projects.

This module owns the file formats that are not part of the ``.kap`` database
itself:

* Key Collector 4 ``.kc4`` import (:func:`read_kc4`);
* Key Collector XML export (:func:`write_kc_xml`);
* the vendor three-sheet Excel export (:func:`export_three_sheet`);
* tab-indented site structure import (:func:`import_structure_txt`);
* position-history import from XLSX/CSV (:func:`import_positions`) and
  export back to the same layout (:func:`export_positions`);
* project merge (:func:`merge_projects`);
* SERP CSV export (:func:`export_serp_csv`);
* TOP-by-group XLSX export (:func:`export_top_urls`).

Export schemas verified against KeyAssort 3.2.5 artifacts
--------------------------------------------------------

``D:/Temp/ka-ui-test/marked.xlsx`` (three-sheet export, checked groups and
checked phrases), ``top-4479.xlsx`` (ТОП по группе) and ``serp-top5.csv``
(SERP export) are the oracle.  The three-sheet layout, header styles, column
widths, blank-row pattern, numbering and the TOP-by-group ordering are pinned
by ``tests/test_formats_parity.py``.  The SERP CSV is byte-identical.

The export source is always the right pane (``ResTable``); the vendor dialog
adds two independent filters, ``ExportOnlyChecked`` for groups and phrases
(``KeyAssort.Export.ExportXmlFormatKC`` metadata, ``checkedIds``).

Key Collector 4 container
-------------------------

``tests/data/oracle-export.kc4`` is a real KeyAssort 3.2.5 export (a group
subtree of ``D:/Temp/ka-ui-test/export-test.kc4``), so the XML shape below is
pinned by a fixture.  The repository still does not ship a SQLite ``.kc4``
sample, so that branch was identified from the KeyAssort 3.2.5 assembly
metadata (``docs/dotnet-types.json``):

* ``KeyAssort.Import.ImportKeyCollector.DataAccessLayerKeyCollector`` holds a
  ``System.Data.SQLite.SQLiteConnection`` named ``ConnectionKC`` and reads the
  project with ``GetGroupsDB``, ``GetKeywordsDB``, ``GetSearchEnginesDB`` and
  ``GetParamsFromDB``.  A ``.kc4`` project is therefore a SQLite database.
* The same class has a private ``Decompress(byte[])`` helper and
  ``GetParamsFromDB`` resolves ``TableName``/``DBFieldName`` dynamically, so
  column names and compression vary between Key Collector builds.

Consequently :func:`read_kc4` probes the container (SQLite, ZIP or XML) and
then reads the SQLite schema by introspection instead of hard-coding one
table layout.  Groups are looked up in ``Groups``/``Folders``-like tables,
phrases in ``Keywords``/``Phrases``-like tables, and SERP rows in
``Serp*``/``Urls*`` tables.  Text stored as a BLOB is decompressed with gzip,
zlib or raw deflate before UTF-8/UTF-16 decoding.  Unknown containers and
SQLite files without a keyword table raise :class:`FormatError` with the
observed magic bytes.

Ambiguities that are deliberately documented instead of guessed:

* Key Collector project schemas differ between 4.x builds.  The reader keeps
  every extra keyword column in ``ImportedPhrase.params`` and records the
  tables/columns it used in ``ImportedProject.meta``.
* The Key Collector XML schema is not published.  :func:`write_kc_xml` emits
  the shape implied by ``ExportXmlFormatKC``/``PhraseParamsXML``
  (``groups`` → ``group`` → ``phrases`` → ``phrase`` → ``param`` with
  ``Name``/``Label``/``DataType``).  :func:`read_kc4` accepts that shape and
  a generic ``group``/``phrase``/``keyword`` XML variant.
* The three-sheet export follows ``docs/audit/sources/samples/export.xlsx``
  exactly for the observed two-level structure.  Deeper nesting repeats the
  same block pattern (best effort).  ``(WS)`` maps to ``ParValueImp.P_N2``
  (max volume) and ``"_WS"`` to ``P_N1`` (min volume); the vendor sample has
  ``(WS) >= "_WS"`` on every row.  The sample's "ТОП тематики" uses a
  minimum of 10 phrases per domain; the same threshold is applied here.
"""

from __future__ import annotations

import csv
import gzip
import io
import re
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import quote as _url_quote
from urllib.parse import urlsplit

from . import crypto, db
from .db import CLUSTER_TAB, RESULT_TAB, RESULT_TAB_ID, transaction
from .niche import NicheAnalysis

__all__ = [
    "FormatError",
    "ImportedGroup",
    "ImportedPhrase",
    "ImportedProject",
    "export_positions",
    "export_serp_csv",
    "export_three_sheet",
    "export_top_urls",
    "import_kc4",
    "import_positions",
    "import_structure_groups",
    "import_structure_txt",
    "import_structure_txt_report",
    "inspect_positions",
    "merge_projects",
    "read_kc4",
    "write_kc_xml",
]

#: Marker written at the bottom of the «Структура» sheet by the vendor export.
STRUCTURE_FOOTER = "Отчёт сгенерирован в программе KeyAssort © 2019"

#: Minimum number of phrases a domain needs for the «ТОП тематики» sheet.
TOP_THEMATIC_MIN = 10

#: Лимит глубины дерева при импорте. В оракуле константы нет: ILProtector
#: скрывает тела, а в UI глубина ограничена косвенно (``app.MAX_TREE_DEPTH``).
#: Более глубокие уровни схлопываются в группу лимита, фразы сохраняются.
MAX_IMPORT_DEPTH = 64

_SQLITE_MAGIC = b"SQLite format 3\x00"


class FormatError(ValueError):
    """Raised when an import file cannot be recognised or parsed."""


# ---------------------------------------------------------------------------
# imported project model
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ImportedGroup:
    """A group read from an external project file.

    Attributes:
        id: Source group id (only unique inside the imported project).
        parent_id: Source parent id, ``0`` for a top-level group.
        name: Decrypted group name.
        sort_order: Source sibling order when the file exposes one.
    """

    id: int
    parent_id: int = 0
    name: str = ""
    sort_order: int = 0


@dataclass(slots=True)
class ImportedPhrase:
    """A phrase read from an external project file.

    Attributes:
        text: Phrase text.
        group_id: Source group id, ``0`` when the phrase has no group.
        params: Extra keyword parameters keyed by the source column name.
        serp: SERP URLs per search engine, ordered by position.
        serp_details: SERP rows per engine with ``url``/``position``/``nps``/
            ``prSpectr``/``prNewRes``/``Disabled`` (oracle ``DataRowStruct``).
        source_id: Source keyword id (``Phrases.idKK`` for Key Collector).
    """

    text: str
    group_id: int = 0
    params: dict[str, Any] = field(default_factory=dict)
    serp: dict[str, list[str]] = field(default_factory=dict)
    serp_details: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    source_id: int = 0


@dataclass(slots=True)
class ImportedProject:
    """Result of :func:`read_kc4`.

    Attributes:
        path: Path of the imported file.
        container: Detected container: ``sqlite``, ``zip`` or ``xml``.
        groups: Groups in source order.
        phrases: Phrases in source order.
        engines: Search-engine names found in the file.
        columns: Parameter column descriptors with ``name``/``label``/``type``.
        list_urls: URLs pinned in the source ``ListUrls`` table.
        warnings: Non-fatal findings (missing tables, decompression, ...).
        meta: Tables and columns the reader actually used.
    """

    path: str
    container: str
    groups: list[ImportedGroup] = field(default_factory=list)
    phrases: list[ImportedPhrase] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)
    columns: list[dict[str, str]] = field(default_factory=list)
    list_urls: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def group_paths(self) -> dict[int, str]:
        """Return ``{group_id: "A/B/C"}`` for every imported group."""
        by_id = {group.id: group for group in self.groups}
        paths: dict[int, str] = {}
        for group in self.groups:
            chain: list[str] = []
            current: ImportedGroup | None = group
            guard = 0
            while current is not None and guard < 256:
                chain.append(current.name)
                current = by_id.get(current.parent_id)
                guard += 1
            paths[group.id] = "/".join(reversed(chain))
        return paths


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _as_number(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _excel_number(value: Any) -> int | float:
    """Return an Excel-friendly number: integral floats become ints."""
    number = _as_number(value)
    return int(number) if number.is_integer() else number


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _domain(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if not parts.netloc:
        return ""
    scheme = (parts.scheme or "http").lower()
    return f"{scheme}://{parts.netloc.lower()}"


def _host_key(url: str) -> str:
    """Вернуть хост URL: нижний регистр, без ``www.`` и хвостовой точки."""
    try:
        parts = urlsplit(str(url or ""))
    except ValueError:
        return ""
    host = (parts.hostname or "").casefold().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _collapse_serp_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Схлопнуть SERP-строки: один URL на хост, без повторов URL.

    Строки сортируются по ``position`` (первая позиция остаётся), поэтому
    побеждает лучшая позиция хоста. ``npp`` перенумеровывается 1..N позже.
    """
    ordered = sorted(
        rows,
        key=lambda row: (int(row.get("position") or 0), str(row.get("url") or "")),
    )
    seen_hosts: set[str] = set()
    seen_urls: set[str] = set()
    result: list[dict[str, Any]] = []
    for row in ordered:
        url = str(row.get("url") or "").strip()
        if not url:
            continue
        host = _host_key(url)
        if (host and host in seen_hosts) or url in seen_urls:
            continue
        if host:
            seen_hosts.add(host)
        seen_urls.add(url)
        result.append(
            {
                "url": url,
                "position": int(row.get("position") or 0),
                "nps": int(row.get("nps") or 0),
                "prSpectr": int(row.get("prSpectr") or 0),
                "prNewRes": int(row.get("prNewRes") or 0),
                "Disabled": int(row.get("Disabled") or 0),
            }
        )
    return result


def _decode_plain(data: bytes) -> str | None:
    if b"\x00" in data and len(data) % 2 == 0:
        for encoding in ("utf-16", "utf-16-le"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _decode_blob(data: bytes) -> tuple[str | None, str | None]:
    """Decode a Key Collector text cell.

    Returns ``(text, method)`` where ``method`` is ``None`` for plain text and
    ``"gzip"``/``"zlib"``/``"deflate"``/``"utf-16"`` when a transformation was
    needed.  ``(None, None)`` means the bytes are not text.
    """
    if data[:2] == b"\x1f\x8b":
        try:
            text = _decode_plain(gzip.decompress(data))
        except OSError:
            text = None
        if text is not None:
            return text, "gzip"
    if data[:1] == b"\x78":
        try:
            text = _decode_plain(zlib.decompress(data))
        except zlib.error:
            text = None
        if text is not None:
            return text, "zlib"
    if b"\x00" in data and len(data) % 2 == 0:
        for encoding in ("utf-16", "utf-16-le"):
            try:
                return data.decode(encoding), "utf-16"
            except UnicodeDecodeError:
                continue
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        pass
    try:
        text = _decode_plain(zlib.decompress(data, -zlib.MAX_WBITS))
    except zlib.error:
        text = None
    return (text, "deflate") if text is not None else (None, None)


def _cell_text(value: Any) -> tuple[str | None, str | None]:
    """Return a text representation of a database cell and its decode method."""
    if value is None:
        return None, None
    if isinstance(value, str):
        return value, None
    if isinstance(value, bool):
        return ("1" if value else "0"), None
    if isinstance(value, (int, float)):
        return str(value), None
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _decode_blob(bytes(value))
    return str(value), None


def _sqlite_uri(path: Path, mode: str = "ro") -> str:
    absolute = path.resolve().as_posix()
    return f"file:{_url_quote(absolute, safe='/:')}?mode={mode}"


def _open_sqlite_ro(path: Path) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(_sqlite_uri(path), uri=True, timeout=30.0)
    except sqlite3.Error as exc:
        raise FormatError(f"cannot open {path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn: sqlite3.Connection) -> list[str]:
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    try:
        return [str(row["name"]) for row in conn.execute(f'PRAGMA table_info("{table}")')]
    except sqlite3.Error:
        return []


def _pick_table(tables: Sequence[str], exact: Sequence[str], tokens: Sequence[str]) -> str | None:
    lowered = {name.lower(): name for name in tables}
    for candidate in exact:
        if candidate.lower() in lowered:
            return lowered[candidate.lower()]
    scored: list[tuple[int, int, str]] = []
    for name in tables:
        low = name.lower()
        score = sum(1 for token in tokens if token in low)
        if score:
            scored.append((-score, len(low), name))
    return sorted(scored)[0][2] if scored else None


def _pick_column(columns: Sequence[str], candidates: Sequence[str]) -> str | None:
    lowered = {name.lower(): name for name in columns}
    for candidate in candidates:
        if candidate.lower() in lowered:
            return lowered[candidate.lower()]
    for name in columns:
        low = name.lower()
        if any(candidate.lower() in low for candidate in candidates):
            return name
    return None


def _row_value(row: sqlite3.Row, column: str | None) -> Any:
    if column is None:
        return None
    try:
        return row[column]
    except (IndexError, KeyError):
        return None


# ---------------------------------------------------------------------------
# KC4 reader
# ---------------------------------------------------------------------------


def _looks_like_xml(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return False
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = head.decode("utf-16")
        except UnicodeDecodeError:
            return False
    else:
        text = head.decode("utf-8", errors="ignore")
    return text.lstrip("\ufeff \t\r\n").startswith("<")


def read_kc4(path: str | Path) -> ImportedProject:
    """Read a Key Collector 4 project.

    Args:
        path: ``.kc4`` file.  SQLite, ZIP-wrapped SQLite/XML and plain XML are
            accepted.

    Returns:
        :class:`ImportedProject` with groups, phrases, parameters and SERP
        URLs.  Nothing is written to the target KeyAssort project.

    Raises:
        FormatError: If the file is missing, empty, or its container/layout is
            not recognised.
    """
    target = Path(path).expanduser()
    if not target.exists():
        raise FormatError(f"file not found: {target}")
    if target.is_dir():
        raise FormatError(f"path is a directory: {target}")
    try:
        with target.open("rb") as handle:
            head = handle.read(32)
    except OSError as exc:
        raise FormatError(f"cannot read {target}: {exc}") from exc
    if not head:
        raise FormatError(f"{target.name} is empty")
    if head[:16] == _SQLITE_MAGIC:
        return _read_kc4_sqlite(target, container="sqlite")
    if head[:4] == b"PK\x03\x04":
        return _read_kc4_zip(target)
    if _looks_like_xml(target):
        return _read_kc4_xml(target.read_bytes(), target, container="xml")
    raise FormatError(
        f"unsupported KC4 container {target.name}: magic {head[:8]!r}; "
        "expected SQLite ('SQLite format 3'), a ZIP archive or XML"
    )


def _read_kc4_zip(path: Path) -> ImportedProject:
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise FormatError(f"{path.name} is not a readable ZIP archive: {exc}") from exc
    with archive:
        members = [info for info in archive.infolist() if not info.is_dir()]
        if not members:
            raise FormatError(f"{path.name} is an empty ZIP archive")
        sqlite_members: list[zipfile.ZipInfo] = []
        xml_members: list[zipfile.ZipInfo] = []
        for info in members:
            with archive.open(info) as handle:
                prefix = handle.read(16)
            if prefix[:16] == _SQLITE_MAGIC:
                sqlite_members.append(info)
            elif info.filename.lower().endswith((".xml", ".kcxml")):
                xml_members.append(info)
        if sqlite_members:
            member = max(sqlite_members, key=lambda info: info.file_size)
            with tempfile.TemporaryDirectory(prefix="kc4-") as tmp:
                extracted = Path(tmp) / "project.kc4"
                extracted.write_bytes(archive.read(member))
                imported = _read_kc4_sqlite(extracted, container="zip")
            imported.path = str(path)
            imported.warnings.append(f"read SQLite member {member.filename!r} from ZIP container")
            return imported
        if xml_members:
            member = max(xml_members, key=lambda info: info.file_size)
            imported = _read_kc4_xml(archive.read(member), path, container="zip")
            imported.warnings.append(f"read XML member {member.filename!r} from ZIP container")
            return imported
        # A single unknown payload: probe it as a file.
        if len(members) == 1:
            payload = archive.read(members[0])
            if payload[:16] == _SQLITE_MAGIC:
                with tempfile.TemporaryDirectory(prefix="kc4-") as tmp:
                    extracted = Path(tmp) / "project.kc4"
                    extracted.write_bytes(payload)
                    imported = _read_kc4_sqlite(extracted, container="zip")
                imported.path = str(path)
                return imported
            probe = payload[:4096].decode("utf-8-sig", errors="ignore")
            if probe.lstrip().startswith("<"):
                imported = _read_kc4_xml(payload, path, container="zip")
                imported.warnings.append(f"read XML member {members[0].filename!r} from ZIP container")
                return imported
    raise FormatError(
        f"ZIP container {path.name} has no SQLite or XML member "
        f"(members: {', '.join(info.filename for info in members[:5])})"
    )


def _read_kc4_sqlite(path: Path, container: str) -> ImportedProject:
    conn = _open_sqlite_ro(path)
    try:
        tables = _tables(conn)
        imported = ImportedProject(path=str(path), container=container)
        imported.meta["tables"] = tables
        warned_columns: set[str] = set()

        def warn_compressed(table: str, column: str, method: str) -> None:
            key = f"{table}.{column}"
            if key not in warned_columns:
                warned_columns.add(key)
                imported.warnings.append(f"{key} is compressed ({method})")

        # ponytail: heuristic table/column detection covers the observed KC4
        # builds; ceiling: a future KC4 schema may rename every table; upgrade:
        # add a per-version column map once a real .kc4 corpus is available.

        engine_table = _pick_table(
            tables, ("searchengines", "searchengine", "engines", "engine"), ("engine",)
        )
        engines: dict[int, str] = {}
        if engine_table:
            engine_id = _pick_column(_columns(conn, engine_table), ("id", "engineid"))
            engine_name = _pick_column(_columns(conn, engine_table), ("name", "title"))
            if engine_id and engine_name:
                for row in conn.execute(f'SELECT * FROM "{engine_table}"'):
                    text, _ = _cell_text(_row_value(row, engine_name))
                    if text:
                        engines[_as_int(_row_value(row, engine_id))] = text
                imported.meta["engine_table"] = engine_table
        imported.engines = sorted(engines.values()) or ["Yandex", "Google"]

        group_table = _pick_table(
            tables,
            ("groups", "group", "folders", "folder", "categories", "category"),
            ("group", "folder", "categor"),
        )
        group_id_col = group_parent_col = group_name_col = group_sort_col = None
        if group_table:
            group_columns = _columns(conn, group_table)
            group_id_col = _pick_column(group_columns, ("id", "groupid", "group_id", "folderid"))
            group_parent_col = _pick_column(
                group_columns, ("parentid", "parent_id", "parent", "parentgroupid")
            )
            group_name_col = _pick_column(
                group_columns, ("name", "namegroup", "groupname", "header", "title", "folder")
            )
            group_sort_col = _pick_column(group_columns, ("sortorder", "sort", "position", "order"))
            if group_id_col and group_name_col:
                for row in conn.execute(f'SELECT * FROM "{group_table}"'):
                    name, method = _cell_text(_row_value(row, group_name_col))
                    if method:
                        warn_compressed(group_table, group_name_col, method)
                    if not name:
                        continue
                    imported.groups.append(
                        ImportedGroup(
                            id=_as_int(_row_value(row, group_id_col)),
                            parent_id=_as_int(_row_value(row, group_parent_col)),
                            name=name,
                            sort_order=_as_int(_row_value(row, group_sort_col)),
                        )
                    )
                imported.meta["group_table"] = group_table
                imported.meta["group_columns"] = {
                    "id": group_id_col,
                    "parent": group_parent_col,
                    "name": group_name_col,
                }
            else:
                group_table = None
        if not group_table:
            imported.warnings.append("no group table found; every phrase is imported at the root")

        keyword_table = _pick_table(
            tables,
            ("keywords", "keyword", "phrases", "phrase", "keys", "queries"),
            ("keyword", "phrase", "key"),
        )
        if not keyword_table:
            raise FormatError(
                f"SQLite container {path.name} has no keyword/phrase table "
                f"(tables: {', '.join(tables) or 'none'})"
            )
        keyword_columns = _columns(conn, keyword_table)
        keyword_id = _pick_column(
            keyword_columns, ("id", "keywordid", "keyword_id", "phraseid", "phrase_id")
        )
        keyword_text = _pick_column(
            keyword_columns,
            ("keyword", "keytext", "key", "phrase", "text", "word", "query", "name"),
        )
        keyword_group = _pick_column(
            keyword_columns, ("groupid", "group_id", "folderid", "folder_id", "parentid", "group")
        )
        if not keyword_text:
            raise FormatError(
                f"table {keyword_table} has no text column "
                f"(columns: {', '.join(keyword_columns)})"
            )
        imported.meta["keyword_table"] = keyword_table
        imported.meta["keyword_columns"] = {
            "id": keyword_id,
            "text": keyword_text,
            "group": keyword_group,
        }

        # A keyword/parameter pivot table (KeywordId, Name, Value) is used by
        # some Key Collector builds; merge it into the per-keyword params.
        param_table = _pick_table(
            tables, ("keywordparams", "keyword_params", "params", "parameters"), ("param",)
        )
        param_values: dict[int, dict[str, Any]] = defaultdict(dict)
        if param_table:
            p_cols = _columns(conn, param_table)
            p_key = _pick_column(p_cols, ("keywordid", "keyword_id", "phraseid", "id"))
            p_name = _pick_column(p_cols, ("name", "parametername", "key", "param"))
            p_value = _pick_column(p_cols, ("value", "parametervalue", "val", "data"))
            if p_key and p_name and p_value:
                for row in conn.execute(f'SELECT * FROM "{param_table}"'):
                    name, _ = _cell_text(_row_value(row, p_name))
                    if not name:
                        continue
                    value = _row_value(row, p_value)
                    if isinstance(value, (bytes, bytearray, memoryview)):
                        value, _ = _cell_text(value)
                    param_values[_as_int(_row_value(row, p_key))][name] = value
                imported.meta["param_table"] = param_table

        core_columns = {
            value.lower()
            for value in (keyword_id, keyword_text, keyword_group)
            if value
        }
        param_columns = [
            name for name in keyword_columns if name.lower() not in core_columns
        ]
        imported.columns = [
            {
                "name": name,
                "label": name,
                "type": "numeric" if name.upper().startswith("P_N") else "string",
            }
            for name in param_columns
        ]

        serp_table = _pick_table(
            tables,
            ("serpurls", "serp_urls", "serp", "urls", "url", "results"),
            ("serp", "url"),
        )
        serp_rows: dict[int, dict[str, list[dict[str, Any]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        if serp_table:
            s_cols = _columns(conn, serp_table)
            s_key = _pick_column(
                s_cols, ("keywordid", "keyword_id", "phraseid", "phrase_id", "id_phrase", "id")
            )
            s_url = _pick_column(s_cols, ("url", "link", "href", "address"))
            s_pos = _pick_column(s_cols, ("npp", "position", "pos", "place", "rank"))
            s_engine = _pick_column(
                s_cols, ("searchengineid", "searchengine", "engineid", "engine", "searchsystem")
            )
            s_nps = _pick_column(s_cols, ("nps",))
            s_spectr = _pick_column(s_cols, ("prspectr",))
            s_newres = _pick_column(s_cols, ("prnewres",))
            s_disabled = _pick_column(s_cols, ("disabled",))
            if s_key and s_url:
                order = f' ORDER BY "{s_key}", "{s_pos}"' if s_pos else ""
                for row in conn.execute(f'SELECT * FROM "{serp_table}"{order}'):
                    key = _as_int(_row_value(row, s_key))
                    url, _ = _cell_text(_row_value(row, s_url))
                    if not url:
                        continue
                    engine_value = _row_value(row, s_engine)
                    if isinstance(engine_value, str):
                        engine = engine_value
                    else:
                        engine = engines.get(_as_int(engine_value)) or (
                            "Google" if _as_int(engine_value) == 2 else "Yandex"
                        )
                    position = _as_int(
                        _row_value(row, s_pos), default=len(serp_rows[key][engine]) + 1
                    )
                    serp_rows[key][engine].append(
                        {
                            "url": url,
                            "position": position,
                            "nps": _as_int(_row_value(row, s_nps)),
                            "prSpectr": _as_int(_row_value(row, s_spectr)),
                            "prNewRes": _as_int(_row_value(row, s_newres)),
                            "Disabled": _as_int(_row_value(row, s_disabled)),
                        }
                    )
                imported.meta["serp_table"] = serp_table
                imported.meta["serp_columns"] = {
                    "keyword": s_key,
                    "url": s_url,
                    "position": s_pos,
                    "engine": s_engine,
                    "nps": s_nps,
                    "prSpectr": s_spectr,
                    "prNewRes": s_newres,
                    "Disabled": s_disabled,
                }
            else:
                serp_table = None
        if not serp_table:
            # Fall back to URL1..URL10-style columns on the keyword table.
            url_columns = [
                name
                for name in keyword_columns
                if re.fullmatch(r"url\d*", name.strip(), re.IGNORECASE)
            ]
            if url_columns:
                imported.warnings.append(
                    "no SERP table found; using URL columns " + ", ".join(url_columns)
                )
                imported.meta["serp_columns"] = {"keyword": keyword_id, "urls": url_columns}
            else:
                imported.warnings.append("no SERP data found in the KC4 file")

        # ``ListUrls`` ссылается на ``UrlsAll.id`` (схема KeyAssort); читаем
        # закреплённые URL, чтобы перенести их в целевой проект.
        listurls_table = next((name for name in tables if name.lower() == "listurls"), None)
        urlsall_table = next((name for name in tables if name.lower() == "urlsall"), None)
        if listurls_table and urlsall_table:
            list_col = _pick_column(_columns(conn, listurls_table), ("id_url", "urlid", "id"))
            all_id = _pick_column(_columns(conn, urlsall_table), ("id",))
            all_url = _pick_column(_columns(conn, urlsall_table), ("url", "link"))
            if list_col and all_id and all_url:
                urls = {
                    int(row[0]): str(row[1])
                    for row in conn.execute(
                        f'SELECT "{all_id}", "{all_url}" FROM "{urlsall_table}"'
                    )
                }
                for row in conn.execute(f'SELECT "{list_col}" FROM "{listurls_table}"'):
                    url = urls.get(_as_int(row[0]))
                    if url:
                        imported.list_urls.append(url)
                imported.meta["list_urls_table"] = listurls_table

        group_ids = {group.id for group in imported.groups}
        synthetic_groups: dict[tuple[str, ...], int] = {}

        def ensure_synthetic_group(parts: tuple[str, ...]) -> int:
            if parts in synthetic_groups:
                return synthetic_groups[parts]
            parent = ensure_synthetic_group(parts[:-1]) if len(parts) > 1 else 0
            gid = max((group.id for group in imported.groups), default=0) + 1
            imported.groups.append(
                ImportedGroup(
                    id=gid,
                    parent_id=parent,
                    name=parts[-1],
                    sort_order=sum(1 for group in imported.groups if group.parent_id == parent) + 1,
                )
            )
            synthetic_groups[parts] = gid
            return gid

        for row in conn.execute(f'SELECT * FROM "{keyword_table}"'):
            text, method = _cell_text(_row_value(row, keyword_text))
            if method:
                warn_compressed(keyword_table, keyword_text, method)
            if not text:
                continue
            source_id = _as_int(_row_value(row, keyword_id))
            raw_group = _row_value(row, keyword_group)
            if (
                isinstance(raw_group, str)
                and raw_group.strip()
                and not raw_group.strip().lstrip("-").isdigit()
            ):
                parts = tuple(part for part in re.split(r"[\\/]", raw_group.strip()) if part)
                group_id = ensure_synthetic_group(parts) if parts else 0
            else:
                group_id = _as_int(raw_group)
                if not group_ids or (group_id and group_id not in group_ids):
                    group_id = 0
            params: dict[str, Any] = {}
            for name in param_columns:
                value = _row_value(row, name)
                if isinstance(value, (bytes, bytearray, memoryview)):
                    value, _ = _cell_text(value)
                if value is None or value == "":
                    continue
                params[name] = value
            params.update(param_values.get(source_id, {}))
            serp: dict[str, list[str]] = {}
            serp_details: dict[str, list[dict[str, Any]]] = {}
            if serp_table:
                for engine, values in serp_rows.get(source_id, {}).items():
                    collapsed = _collapse_serp_rows(values)
                    if collapsed:
                        serp[engine] = [row["url"] for row in collapsed]
                        serp_details[engine] = collapsed
            elif keyword_id:
                url_columns = imported.meta.get("serp_columns", {}).get("urls", [])
                fallback: list[dict[str, Any]] = []
                for position, name in enumerate(url_columns, start=1):
                    url, _ = _cell_text(_row_value(row, name))
                    if url:
                        fallback.append({"url": url, "position": position})
                collapsed = _collapse_serp_rows(fallback)
                if collapsed:
                    serp["Google"] = [item["url"] for item in collapsed]
                    serp_details["Google"] = collapsed
            imported.phrases.append(
                ImportedPhrase(
                    text=text,
                    group_id=group_id,
                    params=params,
                    serp=serp,
                    serp_details=serp_details,
                    source_id=source_id if keyword_id else 0,
                )
            )
        if not imported.phrases:
            imported.warnings.append(f"keyword table {keyword_table} is empty")
        return imported
    finally:
        conn.close()


def _read_kc4_xml(data: bytes, path: Path, container: str) -> ImportedProject:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise FormatError(f"cannot decode {path.name} as UTF-16 XML: {exc}") from exc
    else:
        text = data.decode("utf-8-sig", errors="replace")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise FormatError(f"cannot parse {path.name} as XML: {exc}") from exc

    imported = ImportedProject(path=str(path), container=container)
    imported.meta["root_tag"] = root.tag
    groups: list[ImportedGroup] = []
    group_ids: dict[tuple[str, ...], int] = {(): 0}

    def ensure_group(chain: tuple[str, ...]) -> int:
        if chain in group_ids:
            return group_ids[chain]
        parent = ensure_group(chain[:-1])
        gid = len(groups) + 1
        groups.append(
            ImportedGroup(
                id=gid,
                parent_id=parent,
                name=chain[-1],
                sort_order=sum(1 for group in groups if group.parent_id == parent) + 1,
            )
        )
        group_ids[chain] = gid
        return gid

    def tag_of(element: ET.Element) -> str:
        return element.tag.rsplit("}", 1)[-1].strip().lower()

    def element_text(element: ET.Element) -> str:
        for attribute in (
            "text",
            "Text",
            "keyword",
            "Keyword",
            "phrase",
            "Phrase",
            "value",
            "Value",
            "name",
            "Name",
        ):
            if attribute in element.attrib and element.attrib[attribute].strip():
                return element.attrib[attribute].strip()
        for child in element:
            if tag_of(child) in ("text", "keyword", "phrase", "name", "value"):
                value = (child.text or "").strip()
                if value:
                    return value
        if len(element) == 0 and (element.text or "").strip():
            return (element.text or "").strip()
        return ""

    def walk(element: ET.Element, chain: tuple[str, ...]) -> None:
        tag = tag_of(element)
        if tag in ("group", "folder", "category") or tag.endswith("group"):
            name = element_text(element)
            if name:
                new_chain = chain + (name,)
                ensure_group(new_chain)
                for child in element:
                    walk(child, new_chain)
                return
        if tag in ("phrase", "keyword", "key") or tag.endswith("phrase") or tag.endswith("keyword"):
            text = element_text(element)
            if text:
                phrase_chain = chain
                if not phrase_chain:
                    # Some Key Collector XML variants carry the group as a
                    # child element instead of nesting the keyword in it.
                    for child in element:
                        if tag_of(child) in ("group", "folder", "category"):
                            raw = element_text(child)
                            parts = tuple(part for part in re.split(r"[\\/]", raw) if part)
                            if parts:
                                ensure_group(parts)
                                phrase_chain = parts
                            break
                params: dict[str, Any] = {}
                serp: dict[str, list[str]] = {}
                serp_details: dict[str, list[dict[str, Any]]] = {}
                collected: dict[str, list[dict[str, Any]]] = defaultdict(list)
                children: list[ET.Element] = []
                for child in element:
                    child_tag = tag_of(child)
                    if child_tag in ("params", "urls", "parametervalues"):
                        children.extend(list(child))
                    else:
                        children.append(child)
                for child in children:
                    child_tag = tag_of(child)
                    if "param" in child_tag:
                        name = (
                            child.attrib.get("Name")
                            or child.attrib.get("name")
                            or child.attrib.get("key")
                            or ""
                        ).strip()
                        if not name:
                            continue
                        value = (child.text or "").strip() or child.attrib.get("value", "")
                        params[name] = value
                    elif "url" in child_tag:
                        url = (child.text or "").strip() or child.attrib.get("url", "").strip()
                        if not url:
                            continue
                        engine = (
                            child.attrib.get("engine")
                            or child.attrib.get("Engine")
                            or "Google"
                        )
                        collected[engine].append(
                            {
                                "url": url,
                                "position": _as_int(
                                    child.attrib.get("position")
                                    or child.attrib.get("Position")
                                ),
                                "nps": _as_int(child.attrib.get("nps")),
                                "prSpectr": _as_int(child.attrib.get("prSpectr")),
                                "prNewRes": _as_int(child.attrib.get("prNewRes")),
                                "Disabled": _as_int(child.attrib.get("Disabled")),
                            }
                        )
                for engine, rows in collected.items():
                    collapsed = _collapse_serp_rows(rows)
                    if collapsed:
                        serp[engine] = [row["url"] for row in collapsed]
                        serp_details[engine] = collapsed
                imported.phrases.append(
                    ImportedPhrase(
                        text=text,
                        group_id=group_ids.get(phrase_chain, 0),
                        params=params,
                        serp=serp,
                        serp_details=serp_details,
                        source_id=_as_int(
                            element.attrib.get("Id")
                            or element.attrib.get("id")
                            or element.attrib.get("keywordId")
                            or 0
                        ),
                    )
                )
                return
        for child in element:
            walk(child, chain)

    walk(root, ())
    imported.groups = groups
    imported.engines = sorted(
        {engine for phrase in imported.phrases for engine in phrase.serp}
    ) or ["Google"]
    imported.columns = [
        {"name": name, "label": name, "type": "string"}
        for name in sorted({name for phrase in imported.phrases for name in phrase.params})
    ]
    if not imported.phrases:
        imported.warnings.append(
            "XML parsed but no phrase/keyword elements were recognised; "
            f"root tag {root.tag!r}"
        )
    return imported


# ---------------------------------------------------------------------------
# Key Collector XML export
# ---------------------------------------------------------------------------


def _param_labels(project: Any) -> dict[str, str]:
    labels: dict[str, str] = {}
    conn = project.connection
    if db.table_exists(conn, "ColumnsSettings"):
        try:
            for row in conn.execute("SELECT NameIn, ParamName FROM ColumnsSettings"):
                name = str(row["NameIn"] or "")
                label = str(row["ParamName"] or "")
                if name:
                    labels[name] = label or name
        except sqlite3.Error:
            pass
    return labels


def _param_types(project: Any) -> dict[str, str]:
    """Return ``ColumnsSettings.NameIn`` → ``"numeric"``/``"string"``.

    The data-type override dialog stores «числовое»/«строковое» in
    ``ColumnsSettings.ParamType``; exports prefer it over the ``P_N`` prefix.
    """
    types: dict[str, str] = {}
    conn = project.connection
    if db.table_exists(conn, "ColumnsSettings"):
        try:
            for row in conn.execute("SELECT NameIn, ParamType FROM ColumnsSettings"):
                name = str(row["NameIn"] or "")
                raw = str(row["ParamType"] or "").strip().casefold()
                if not name or not raw:
                    continue
                if raw in ("числовое", "numeric", "number", "num"):
                    types[name] = "numeric"
                elif raw in ("строковое", "string", "text", "str"):
                    types[name] = "string"
        except sqlite3.Error:
            pass
    return types


def _param_kind(name: str, types: Mapping[str, str]) -> str:
    """Resolve a parameter type: explicit override first, then the P_N rule."""
    return types.get(name) or (
        "numeric" if name.upper().startswith("P_N") else "string"
    )


def _typed_value(value: Any, kind: str) -> Any:
    """Excel cell value for a parameter type: number or text."""
    if kind == "numeric":
        return _excel_number(value)
    if isinstance(value, (int, float)):
        return str(_excel_number(value))
    return "" if value is None else str(value)


def _marked_phrase_ids(project: Any) -> set[int]:
    """Return ``Phrases.Id`` values whose ``Marker`` is set (IO-20)."""
    conn = project.connection
    if not db.table_exists(conn, "Phrases"):
        return set()
    try:
        return {
            int(row[0])
            for row in conn.execute("SELECT Id FROM Phrases WHERE Marker = 1")
        }
    except sqlite3.Error:
        return set()


def _serp_by_phrase(
    project: Any, top_n: int | None = 10
) -> dict[int, tuple[str, list[str]]]:
    """Return ``{phrase_id: (engine_name, [url, ...])}``.

    Google rows are preferred, then Yandex, matching the vendor sample which
    contains a single engine's results.  URLs are de-duplicated per phrase and
    truncated to ``top_n``; ``None`` keeps every stored position.
    """
    conn = project.connection
    if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
        return {}
    sql = (
        "SELECT s.id_phrase AS phrase_id, s.SearchSystem AS engine, s.npp AS position, "
        "u.url AS url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
        "WHERE u.url <> ''"
    )
    rows = conn.execute(sql + " ORDER BY s.id_phrase, s.SearchSystem, s.npp").fetchall()
    collected: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        phrase_id = int(row["phrase_id"])
        engine = int(row["engine"] or 0)
        url = str(row["url"])
        bucket = collected[phrase_id][engine]
        if url not in bucket and (top_n is None or len(bucket) < int(top_n)):
            bucket.append(url)
    result: dict[int, tuple[str, list[str]]] = {}
    for phrase_id, engines in collected.items():
        engine_id = 2 if engines.get(2) else 1 if engines.get(1) else next(iter(engines))
        name = "Google" if engine_id == 2 else "Yandex" if engine_id == 1 else str(engine_id)
        result[phrase_id] = (name, engines[engine_id])
    return result


def _find_group_node(nodes: Sequence[Any], group_id: int) -> Any | None:
    for node in nodes:
        if int(node.id) == int(group_id):
            return node
        found = _find_group_node(node.children, group_id)
        if found is not None:
            return found
    return None


def _selected_roots(nodes: Sequence[Any], group_ids: Sequence[int]) -> list[Any]:
    """Return the requested subtrees as export roots (IO-20 checked groups).

    A selected group nested inside another selected group is covered by its
    ancestor and is not repeated.  Unknown ids raise :class:`FormatError`
    instead of silently exporting nothing.
    """
    wanted = {int(group_id) for group_id in group_ids}
    known: set[int] = set()

    def walk(items: Sequence[Any]) -> None:
        for node in items:
            known.add(int(node.id))
            walk(node.children)

    walk(nodes)
    unknown = wanted - known
    if unknown:
        raise FormatError(f"group(s) {sorted(unknown)} not found in the results tree")
    selected: list[Any] = []

    def collect(items: Sequence[Any], covered: bool) -> None:
        for node in items:
            hit = int(node.id) in wanted
            if hit and not covered:
                selected.append(node)
            collect(node.children, covered or hit)

    collect(nodes, False)
    return selected


def write_kc_xml(
    project: Any,
    path: str | Path,
    group_id: int | None = None,
    *,
    marked_only: bool = False,
) -> int:
    """Export the results tree as Key Collector XML.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: Destination ``.xml`` file.
        group_id: Export only this group subtree; ``None`` exports the whole
            results tree.
        marked_only: Export only phrases with ``Phrases.Marker = 1`` (IO-20).
            Groups are still written so the structure is preserved.

    Returns:
        Number of phrases written.

    Note:
        The element names follow the shape exposed by
        ``KeyAssort.Export.ExportXmlFormatKC`` (``GetGroups`` plus
        ``PhraseParamsXML {Name, Label, DataType}``).  The structure (root
        ``XMLFieldsKC``, ``groups``/``group name``/``phrases``/``phrase
        text``/``params``/``param``/``urls``/``url engine position``) is
        pinned by the real oracle export fixture
        ``tests/data/oracle-export.kc4``; the writer can read that file back
        through :func:`read_kc4`.
    """
    target = Path(path)
    labels = _param_labels(project)
    types = _param_types(project)
    url_map = _serp_by_phrase(project, top_n=10)
    marked = _marked_phrase_ids(project) if marked_only else None
    root = ET.Element("XMLFieldsKC")
    groups_element = ET.SubElement(root, "groups")
    count = 0

    def group_element(node: Any) -> ET.Element:
        nonlocal count
        element = ET.Element("group", {"name": node.name})
        phrases_element = ET.SubElement(element, "phrases")
        for phrase in project.phrases(group_id=node.id, limit=0):
            if marked is not None and phrase.phrase_id not in marked:
                continue
            phrase_element = ET.SubElement(phrases_element, "phrase", {"text": phrase.text})
            params_element = ET.SubElement(phrase_element, "params")
            for name, value in sorted(phrase.params.items()):
                if value is None or value == "":
                    continue
                data_type = _param_kind(str(name), types)
                param = ET.SubElement(
                    params_element,
                    "param",
                    {
                        "Name": str(name),
                        "Label": labels.get(str(name), str(name)),
                        "DataType": data_type,
                    },
                )
                # Integral numbers are written without the SQLite REAL
                # suffix ("18100", not "18100.0"), matching the XLSX export.
                param.text = str(_excel_number(value)) if isinstance(
                    value, (int, float)
                ) else str(value)
            engine_name, urls = url_map.get(phrase.phrase_id, ("Google", []))
            if urls:
                urls_element = ET.SubElement(phrase_element, "urls")
                for position, url in enumerate(urls, start=1):
                    url_element = ET.SubElement(
                        urls_element,
                        "url",
                        {"engine": engine_name, "position": str(position)},
                    )
                    url_element.text = url
            count += 1
        children_element = ET.SubElement(element, "groups")
        for child in node.children:
            children_element.append(group_element(child))
        return element

    if group_id is None:
        roots = project.tree()
    else:
        node = _find_group_node(project.tree(), group_id)
        if node is None:
            raise FormatError(f"group {group_id} not found in results tree")
        roots = [node]
    for node in roots:
        groups_element.append(group_element(node))
    ET.indent(root, space="  ")
    tree = ET.ElementTree(root)
    try:
        tree.write(target, encoding="utf-8", xml_declaration=True, short_empty_elements=False)
    except OSError as exc:
        raise FormatError(f"cannot write {target}: {exc}") from exc
    return count


# ---------------------------------------------------------------------------
# three-sheet Excel export
# ---------------------------------------------------------------------------


def _header_style(worksheet: Any, columns: int) -> None:
    from openpyxl.styles import Font, PatternFill

    fill = PatternFill("solid", fgColor="C0C0C0")
    for index in range(1, columns + 1):
        cell = worksheet.cell(row=1, column=index)
        cell.font = Font(bold=True)
        cell.fill = fill


def _append(worksheet: Any, values: Sequence[Any], width: int) -> None:
    row = list(values) + [None] * (width - len(values))
    worksheet.append(row[:width])


def export_three_sheet(
    project: Any,
    path: str | Path,
    *,
    marked_only: bool = False,
    group_ids: Sequence[int] | None = None,
) -> int:
    """Write the vendor three-sheet Excel export.

    Sheets and columns match the KeyAssort 3.2.5 oracle
    (``D:/Temp/ka-ui-test/marked.xlsx``):

    * ``Ключевые фразы`` — ``№``, ``Фраза``, ``Категория``,
      ``кол-во фраз в группе``, ``(WS)``, ``"_WS"``, ``CPCYD``;
    * ``Структура`` — ``Фраза``, ``кол-во``, ``(WS)``, ``"_WS"``, ``CPCYD``,
      ``URL1`` … ``URL10``, group headers and the vendor footer;
    * ``ТОП тематики`` — ``№``, ``Домен``, ``Запросов в ТОП``.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: Destination ``.xlsx`` file.
        marked_only: Export only phrases with ``Phrases.Marker = 1`` (IO-20).
            Groups are still written so the structure is preserved.
        group_ids: Export only these results-tree subtrees (IO-20 «checked
            groups»).  ``None`` exports the whole right pane.  A selected
            group nested in another selected group is not repeated.

    Returns:
        Number of phrase rows written to the first sheet.

    Note:
        The export source is the right pane (``ResTable``), never the left
        pane: the menu item is «Экспорт (из правой части)».  The oracle file
        ``marked.xlsx`` contains all 462 groups of the right pane and only the
        checked phrase, so the checked filter applies to phrases while the
        group structure is always written.  ``(WS)`` is ``ParValueImp.P_N2``
        (max volume) and ``"_WS"`` is ``P_N1`` (min volume); ``CPCYD`` is
        ``P_N4`` (CPC).  Category paths use ``/`` as in the oracle file.
        Group aggregate ``_WS`` sums the exported phrases of the subtree.
        «ТОП тематики» counts distinct domains across every stored SERP
        position of the exported phrases (the published sample counts 527 for
        a domain while its ten URL columns only account for 509, so the sheet
        is not limited to URL1..URL10).

        ``group_ids`` is an OSS extension: the vendor Key Collector export
        carries ``ExportOnlyChecked``/``checkedIds`` for checked groups; the
        Excel export only exposes the phrase-level checked filter.
    """
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise FormatError("openpyxl is required to export XLSX files") from exc

    roots = project.tree()
    allowed_groups: set[int] | None = None
    if group_ids is not None:
        roots = _selected_roots(roots, group_ids)
        allowed_groups = set()

        def collect_groups(node: Any) -> None:
            allowed_groups.add(int(node.id))
            for child in node.children:
                collect_groups(child)

        for root in roots:
            collect_groups(root)

    phrases = project.phrases(limit=0)
    if allowed_groups is not None:
        phrases = [
            phrase for phrase in phrases if int(phrase.group_id) in allowed_groups
        ]
    if marked_only:
        marked = _marked_phrase_ids(project)
        phrases = [phrase for phrase in phrases if phrase.phrase_id in marked]
    phrases_by_group: dict[int, list[Any]] = defaultdict(list)
    for phrase in phrases:
        phrases_by_group[int(phrase.group_id)].append(phrase)
    # One read: URL1..URL10 for the sheets and every stored position for the
    # domain statistics of «ТОП тематики».
    url_map = {
        phrase_id: urls
        for phrase_id, (_, urls) in _serp_by_phrase(project, top_n=None).items()
    }

    phrase_by_id = {phrase.phrase_id: phrase for phrase in phrases}
    param_types = _param_types(project)
    subtree_cache: dict[int, list[int]] = {}

    def cell(name: str, value: Any) -> Any:
        """Excel value for a parameter column honouring the data-type override."""
        return _typed_value(value, _param_kind(name, param_types))

    def subtree_phrase_ids(node: Any) -> list[int]:
        cached = subtree_cache.get(int(node.id))
        if cached is not None:
            return cached
        ids = [phrase.phrase_id for phrase in phrases_by_group.get(node.id, [])]
        for child in node.children:
            ids.extend(subtree_phrase_ids(child))
        subtree_cache[int(node.id)] = ids
        return ids

    def subtree_ws(node: Any) -> float:
        return sum(
            _as_number(phrase_by_id[phrase_id].params.get("P_N1"))
            for phrase_id in subtree_phrase_ids(node)
            if phrase_id in phrase_by_id
        )

    def subtree_group_count(node: Any) -> int:
        return sum(1 + subtree_group_count(child) for child in node.children)

    def group_urls(node: Any) -> list[str]:
        counter: Counter[str] = Counter()
        first: dict[str, int] = {}
        for phrase_id in subtree_phrase_ids(node):
            seen: set[str] = set()
            for url in url_map.get(phrase_id, [])[:10]:
                if url in seen:
                    continue
                seen.add(url)
                counter[url] += 1
                first.setdefault(url, len(first))
        ordered = sorted(counter, key=lambda url: (-counter[url], first[url]))
        return ordered[:10]

    workbook = Workbook()
    sheet1 = workbook.active
    sheet1.title = "Ключевые фразы"
    sheet1.append(["№", "Фраза", "Категория", "кол-во фраз в группе", "(WS)", '"_WS"', "CPCYD"])
    _header_style(sheet1, 7)

    sheet2 = workbook.create_sheet("Структура")
    sheet2.append(
        ["Фраза", "кол-во", "(WS)", '"_WS"', "CPCYD"]
        + [f"URL{index}" for index in range(1, 11)]
    )
    _header_style(sheet2, 15)

    sheet3 = workbook.create_sheet("ТОП тематики")
    sheet3.append(["№", "Домен", "Запросов в ТОП"])
    _header_style(sheet3, 3)

    # Sheet 1: every group with direct phrases gets a number; the number is
    # repeated for each phrase, exactly like the vendor sample.
    number = 0
    sheet1_rows = 0

    def write_sheet1(node: Any, chain: list[str]) -> None:
        nonlocal number, sheet1_rows
        direct = phrases_by_group.get(node.id, [])
        current_chain = chain + [node.name]
        if direct:
            number += 1
            path_text = "/".join(current_chain)
            for phrase in direct:
                sheet1.append(
                    [
                        number,
                        phrase.text,
                        path_text,
                        len(direct),
                        cell("P_N2", phrase.params.get("P_N2")),
                        cell("P_N1", phrase.params.get("P_N1")),
                        cell("P_N4", phrase.params.get("P_N4")),
                    ]
                )
                sheet1_rows += 1
        for child in node.children:
            write_sheet1(child, current_chain)

    for root in roots:
        write_sheet1(root, [])

    # Sheet 2: two leading blank rows, then one block per top-level group.
    # ponytail: the vendor sample only demonstrates two nesting levels; deeper
    # trees repeat the same header/phrase/blank block. Ceiling: no observed
    # 3+-level sample; upgrade: compare against a deeper vendor export.
    for _ in range(2):
        sheet2.append([None] * 15)

    def write_structure(node: Any, depth: int) -> None:
        direct = phrases_by_group.get(node.id, [])
        if depth == 0:
            _append(
                sheet2,
                [
                    node.name,
                    f"{subtree_group_count(node)}/{len(subtree_phrase_ids(node))}",
                    None,
                    cell("P_N1", subtree_ws(node)),
                ],
                15,
            )
            sheet2.append([None] * 15)
            for phrase in direct:
                _append(
                    sheet2,
                    [
                        phrase.text,
                        None,
                        cell("P_N2", phrase.params.get("P_N2")),
                        cell("P_N1", phrase.params.get("P_N1")),
                        cell("P_N4", phrase.params.get("P_N4")),
                        *url_map.get(phrase.phrase_id, [])[:10],
                    ],
                    15,
                )
            for child in node.children:
                write_structure(child, 1)
            sheet2.append([None] * 15)
            return
        _append(
            sheet2,
            [
                node.name,
                str(len(direct)),
                None,
                cell("P_N1", subtree_ws(node)),
                None,
                *group_urls(node),
            ],
            15,
        )
        for phrase in direct:
            _append(
                sheet2,
                [
                    phrase.text,
                    None,
                    cell("P_N2", phrase.params.get("P_N2")),
                    cell("P_N1", phrase.params.get("P_N1")),
                    cell("P_N4", phrase.params.get("P_N4")),
                    *url_map.get(phrase.phrase_id, [])[:10],
                ],
                15,
            )
        for child in node.children:
            write_structure(child, depth + 1)
        sheet2.append([None] * 15)

    for root in roots:
        write_structure(root, 0)
    for _ in range(3):
        sheet2.append([None] * 15)
    sheet2.append([STRUCTURE_FOOTER] + [None] * 14)

    # Sheet 3: domain frequency across the exported phrases, minimum 10.
    # The vendor sample counts 527 mentions for a domain whose ten URL columns
    # only account for 509, so every stored SERP position is counted here.
    domain_counter: Counter[str] = Counter()
    for phrase in phrases:
        seen: set[str] = set()
        for url in url_map.get(phrase.phrase_id, []):
            domain = _domain(url)
            if domain:
                seen.add(domain)
        for domain in seen:
            domain_counter[domain] += 1
    ranked = [
        (domain, count)
        for domain, count in domain_counter.items()
        if count >= TOP_THEMATIC_MIN
    ]
    ranked.sort(key=lambda item: (-item[1], item[0]))
    for index, (domain, count) in enumerate(ranked, start=1):
        sheet3.append([index, domain, count])

    # Column widths from the vendor sample.
    for letter, width in (("A", 5), ("B", 60), ("C", 30), ("D", 10)):
        sheet1.column_dimensions[letter].width = width
    # The vendor workbook stores a header-only auto-filter (A1:G1).
    sheet1.auto_filter.ref = "A1:G1"
    sheet2.column_dimensions["A"].width = 60
    for letter, width in (("A", 5), ("B", 40), ("C", 20)):
        sheet3.column_dimensions[letter].width = width

    try:
        workbook.save(Path(path))
    except OSError as exc:
        raise FormatError(f"cannot write {path}: {exc}") from exc
    return sheet1_rows


# ---------------------------------------------------------------------------
# TOP URLs export
# ---------------------------------------------------------------------------


def export_top_urls(
    project: Any,
    path: str | Path,
    *,
    group_id: int | None = None,
    cluster_id: int | None = None,
    engine: str = "google",
    top_n: int = 10,
) -> int:
    """Export the «ТОП по группе» view as XLSX (NIC-06/IO-23).

    Every row is one ``URL``/phrase/position pair; ``Кол-во фраз`` repeats the
    number of phrases the URL ranks for.  The header uses the same grey bold
    style as the three-sheet export.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: Destination ``.xlsx`` file.
        group_id: ``ResTable`` group subtree; mutually exclusive with
            ``cluster_id``.
        cluster_id: ``Clusters`` subtree; mutually exclusive with
            ``group_id``.
        engine: ``"yandex"`` or ``"google"`` (default ``"google"``).
        top_n: SERP depth to include (default 10).

    Returns:
        Number of data rows written (one per phrase-position pair).

    Note:
        ponytail: a flat table instead of the vendor form's per-URL grid;
        ceiling: very broad groups repeat the URL and count on many rows.
        Upgrade: switch to paired phrase/position columns if the UI needs it.
    """
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise FormatError("openpyxl is required to export XLSX files") from exc

    details = NicheAnalysis(project).top_urls_with_phrases(
        group_id=group_id,
        cluster_id=cluster_id,
        engine=engine,
        top_n=top_n,
    )
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "ТОП по группе"
    worksheet.append(["URL", "Кол-во фраз", "Фраза", "Позиция"])
    _header_style(worksheet, 4)
    written = 0
    # ponytail: flat table, vendor form is a per-URL grid; add paired columns
    # only if the UI needs the grid shape.
    for item in details:
        for phrase in item["phrases"]:
            worksheet.append(
                [item["url"], item["count"], phrase["text"], phrase["position"]]
            )
            written += 1
    worksheet.column_dimensions["A"].width = 60
    worksheet.column_dimensions["C"].width = 60
    try:
        workbook.save(Path(path))
    except OSError as exc:
        raise FormatError(f"cannot write {path}: {exc}") from exc
    return written


# ---------------------------------------------------------------------------
# site structure import
# ---------------------------------------------------------------------------


def _decode_text_file(path: Path, encoding: str | None = None) -> str:
    raw = path.read_bytes()
    if encoding:
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError) as exc:
            raise FormatError(f"cannot decode {path.name} as {encoding}: {exc}") from exc
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig")
    for candidate in ("utf-8", "cp1251"):
        try:
            return raw.decode(candidate)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


_GROUP_PATH_SPLIT = re.compile(r"[\\/]+")


def _split_group_path(path: Any) -> list[str]:
    """``Cat/Sub``, ``Cat\\Sub`` -> ``["Cat", "Sub"]`` без пустых сегментов."""
    return [part.strip() for part in _GROUP_PATH_SPLIT.split(str(path or "")) if part.strip()]


def _find_child_group(project: Any, tab: str, parent_id: int, name: str) -> int | None:
    """Найти группу с точным именем среди детей ``parent_id``."""
    conn = project._connection()
    if tab == RESULT_TAB:
        rows = conn.execute(
            "SELECT id, NameGroup FROM ResTable WHERE isGroup = 1 AND parentID = ?",
            (int(parent_id),),
        )
    else:
        rows = conn.execute(
            "SELECT Id AS id, Name AS NameGroup FROM Clusters WHERE ParentID = ?",
            (int(parent_id),),
        )
    for row in rows:
        if crypto.decrypt_cached(str(row[1])) == name:
            return int(row[0])
    return None


def _ensure_group_path(
    project: Any,
    path: Any,
    tab: str,
    parent_id: int = 0,
    *,
    max_depth: int = MAX_IMPORT_DEPTH,
) -> tuple[int, int, int]:
    """Создать/найти путь групп; вернуть ``(leaf_id, created, reused)``.

    Уровни глубже ``max_depth`` схлопываются в группу лимита: фраза всё
    равно получит существующую группу, поэтому не теряется.
    """
    tab = db.normalize_tab(tab)
    parent = int(parent_id)
    created = reused = 0
    depth = 0
    for name in _split_group_path(path):
        if depth >= int(max_depth):
            break
        found = _find_child_group(project, tab, parent, name)
        if found is None:
            found = project._insert_group(name, parent, tab)
            created += 1
        else:
            reused += 1
        parent = found
        depth += 1
    return parent, created, reused


def import_structure_groups(
    project: Any,
    paths: Any,
    *,
    target: str = "right",
    parent_id: int = 0,
    update_on_duplicate: bool = False,
) -> dict[str, Any]:
    """Импортировать пути групп из колонки «Структура».

    ``paths`` — строки ``Cat/Sub`` (или ``Cat\\Sub``), либо пары
    ``(path, phrase)`` / словари ``{"path": ..., "phrase": ...}``.

    Args:
        project: Открытый :class:`keyassort.kap.KapProject`.
        paths: Пути групп; элемент-кортеж дополнительно несёт фразу.
        target: ``left`` -> ``Clusters``, ``right`` -> ``ResTable``.
        parent_id: Родительская группа (``0`` — корень).
        update_on_duplicate: Перенести уже существующую фразу в новую группу.

    Returns:
        Счётчики: ``groups_created``, ``groups_reused``, ``phrases_added``,
        ``phrases_moved``, ``phrases_skipped``, ``empty_paths``.

    Raises:
        FormatError: Неизвестная цель или родитель не существует.
    """
    goal = str(target or "right").strip().casefold()
    if goal in ("left", "clusters", "cluster"):
        tab, left = CLUSTER_TAB, True
    elif goal in ("right", "results", "restable"):
        tab, left = RESULT_TAB, False
    else:
        raise FormatError(f"unknown structure target {target!r}; expected left or right")
    if int(parent_id):
        try:
            project._fetch_group_row(int(parent_id), tab)
        except Exception as exc:
            raise FormatError(f"parent group {parent_id} not found: {exc}") from exc

    conn = project._require_write()
    summary: dict[str, Any] = {
        "groups_created": 0,
        "groups_reused": 0,
        "phrases_added": 0,
        "phrases_moved": 0,
        "phrases_skipped": 0,
        "empty_paths": 0,
    }
    with transaction(conn):
        for item in paths:
            phrase = None
            raw_path = item
            if isinstance(item, Mapping):
                raw_path = item.get("path") or item.get("structure") or ""
                phrase = item.get("phrase")
            elif isinstance(item, (tuple, list)):
                raw_path = item[0] if item else ""
                phrase = item[1] if len(item) > 1 else None
            if not _split_group_path(raw_path):
                summary["empty_paths"] += 1
                continue
            group_id, created, reused = _ensure_group_path(
                project, raw_path, tab, int(parent_id)
            )
            summary["groups_created"] += created
            summary["groups_reused"] += reused
            text = str(phrase or "").strip()
            if not text:
                continue
            encrypted = crypto.encrypt(text)
            row = conn.execute(
                "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,)
            ).fetchone()
            if row is None:
                phrase_id = (
                    int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0])
                    + 1
                )
                if left:
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                "WHERE Cluster = ?",
                                (group_id,),
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, ?, 1, 0, -1, 0, 1, ?)",
                        (phrase_id, encrypted, group_id, sort_order),
                    )
                else:
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, -1, 0, 0, -1, 0, 1, ?)",
                        (phrase_id, encrypted, sort_order),
                    )
                conn.execute(
                    "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                    (phrase_id, encrypted),
                )
                if not left:
                    project._insert_phrase(group_id, text)
                summary["phrases_added"] += 1
            elif update_on_duplicate:
                phrase_id = int(row[0])
                if left:
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                "WHERE Cluster = ?",
                                (group_id,),
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "UPDATE Phrases SET Cluster = ?, Visible = 1, idTab = 1, "
                        "SortOrder = ? WHERE Id = ?",
                        (group_id, sort_order, phrase_id),
                    )
                else:
                    project._move_import_leaf(conn, phrase_id, group_id)
                summary["phrases_moved"] += 1
            else:
                summary["phrases_skipped"] += 1
    return summary


def import_structure_txt(
    project: Any,
    path: str | Path,
    parent_id: int = 0,
    *,
    encoding: str | None = None,
    details: bool = False,
) -> int | dict[str, Any]:
    """Import a tab-indented category tree into the results tab.

    Each line is ``"\\t" * depth + name``.  A depth jump of more than one level
    is clamped to the previous level + 1 so malformed files still import, and
    nesting deeper than :data:`MAX_IMPORT_DEPTH` collapses into the level at
    the limit (names stay as siblings, so no group is lost).  Existing groups
    with the same name under the same parent are reused, so a repeated import
    does not duplicate the tree.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: UTF-8/UTF-16/CP1251 text file.
        parent_id: Existing group that becomes the root of the imported tree;
            ``0`` means the results root.
        encoding: Явная кодировка (``utf-8``/``cp1251``); ``None`` — авто.
        details: Вернуть словарь счётчиков вместо числа созданных групп.

    Returns:
        Number of groups created (or the counter dict when ``details=True``).

    Raises:
        FormatError: If the file is missing/empty, the parent group does not
            exist, or the explicit encoding cannot decode the file.
    """
    target = Path(path)
    if not target.exists():
        raise FormatError(f"file not found: {target}")
    if int(parent_id) != 0:
        try:
            project.group(int(parent_id), tab=RESULT_TAB)
        except Exception as exc:
            raise FormatError(f"parent group {parent_id} not found: {exc}") from exc

    text = _decode_text_file(target, encoding)
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise FormatError(f"{target.name}: файл структуры пуст (нет групп)")
    conn = project._require_write()
    created = reused = 0
    # ``chain[d]`` is the group id at depth ``d``; ``chain[0]`` is the root.
    chain: list[int] = [int(parent_id)]
    previous_depth = -1
    with transaction(conn):
        for raw_line in lines:
            line = raw_line.rstrip("\r\n")
            depth = len(line) - len(line.lstrip("\t"))
            name = line.strip()
            if not name:
                continue
            if previous_depth >= 0 and depth > previous_depth + 1:
                depth = previous_depth + 1
            if depth >= MAX_IMPORT_DEPTH:
                depth = MAX_IMPORT_DEPTH - 1
            if depth >= len(chain):
                depth = len(chain) - 1
            parent = chain[depth]
            found = _find_child_group(project, RESULT_TAB, parent, name)
            if found is None:
                found = project._insert_group(name, parent, RESULT_TAB)
                created += 1
            else:
                reused += 1
            chain = chain[: depth + 1] + [found]
            previous_depth = depth
    if details:
        return {
            "groups_created": created,
            "groups_reused": reused,
            "parent_id": int(parent_id),
        }
    return created


def import_structure_txt_report(
    project: Any,
    path: str | Path,
    parent_id: int = 0,
    *,
    encoding: str | None = None,
) -> dict[str, Any]:
    """Как :func:`import_structure_txt`, но всегда возвращает счётчики."""
    result = import_structure_txt(
        project, path, parent_id, encoding=encoding, details=True
    )
    return dict(result)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# positions import
# ---------------------------------------------------------------------------

_POSITIONS_DDL = """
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
    UrlMatchMode INTEGER DEFAULT 0 NOT NULL)
"""

_POSITIONS_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS Positions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    PhraseId INTEGER DEFAULT 0 NOT NULL,
    NameIn TEXT DEFAULT '' NOT NULL,
    Date TEXT DEFAULT '1900-01-01' NOT NULL,
    Value INTEGER DEFAULT 0 NOT NULL,
    SearchSystems INTEGER DEFAULT 1 NOT NULL,
    URLID INTEGER)
"""

_RELEVANT_URL_DDL = """
CREATE TABLE IF NOT EXISTS RelevantURL(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    PhraseId INTEGER DEFAULT 0 NOT NULL,
    NameIn TEXT DEFAULT '' NOT NULL,
    SearchSystems INTEGER DEFAULT 1 NOT NULL,
    URLID INTEGER,
    Nps INTEGER DEFAULT 0 NOT NULL)
"""

_DATE_RE = re.compile(r"^(\d{1,2})[.](\d{1,2})[.](\d{4})$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _read_table(path: Path) -> list[list[str]]:
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise FormatError("openpyxl is required to import XLSX files") from exc
        try:
            workbook = load_workbook(filename=path, read_only=True, data_only=True)
        except Exception as exc:
            raise FormatError(f"cannot read workbook {path}: {exc}") from exc
        try:
            worksheet = workbook.active
            rows: list[list[str]] = []
            for row in worksheet.iter_rows(values_only=True):
                values: list[str] = []
                for value in row:
                    if value is None:
                        values.append("")
                    elif hasattr(value, "strftime"):
                        values.append(value.strftime("%d.%m.%Y"))
                    elif isinstance(value, float) and value.is_integer():
                        values.append(str(int(value)))
                    else:
                        values.append(str(value))
                rows.append(values)
            return rows
        finally:
            workbook.close()

    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16")
    elif raw[:3] == b"\xef\xbb\xbf":
        text = raw.decode("utf-8-sig")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1251", errors="replace")
    sample = text[:8192]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=";\t,|").delimiter
    except csv.Error:
        delimiter = ";"
    return [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _header_date(value: str) -> str | None:
    value = value.strip()
    match = _DATE_RE.match(value)
    if match:
        day, month, year = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    match = _ISO_DATE_RE.match(value)
    if match:
        return value
    return None


#: Message shown by the reference wizard when no position column is mapped.
POSITION_COLUMNS_REQUIRED = (
    "Необходимо указать как минимум один столбец для импорта"
)

_PHRASE_HEADERS = ("ключевое слово", "фраза", "keyword", "phrase", "ключ")


def _column_letter(index: int) -> str:
    """Return the spreadsheet letter (``A``, ``B``, ... ``AA``) for a column."""
    if index < 0:
        raise FormatError(f"column index must be non-negative, got {index}")
    letters = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _letter_index(value: str) -> int | None:
    """Return a 0-based index for ``A``/``AB``-style text, else ``None``."""
    if not re.fullmatch(r"[A-Za-z]{1,3}", value):
        return None
    index = 0
    for char in value.upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _phrase_column_index(header: Sequence[str]) -> int | None:
    """Return the header index whose name means ``phrase``, if any."""
    for index, value in enumerate(header):
        if value.strip().casefold() in _PHRASE_HEADERS:
            return index
    return None


def _resolve_column_index(
    spec: int | str,
    header: Sequence[str],
    *,
    field: str,
) -> int:
    """Resolve a manual mapping spec against the file header.

    ``spec`` may be a 0-based index, a spreadsheet letter (``A``/``B``/``C``)
    or an exact header name (case-insensitive).  Header names win over the
    letter form only when the letter does not name a column of the file, so
    short headers such as ``TOP`` still resolve by name.
    """
    if isinstance(spec, bool):
        raise FormatError(f"{field}: expected an index, letter or header name")
    if isinstance(spec, int):
        index = spec
    else:
        text = str(spec).strip()
        if not text:
            raise FormatError(f"{field}: empty column specification")
        if text.isdigit():
            index = int(text)
        else:
            letter = _letter_index(text)
            header_names = [value.strip().casefold() for value in header]
            if letter is not None and 0 <= letter < len(header):
                index = letter
            elif text.casefold() in header_names:
                index = header_names.index(text.casefold())
            else:
                raise FormatError(
                    f"{field}: column {text!r} not found in the file header"
                )
    if not 0 <= index < len(header):
        raise FormatError(
            f"{field}: column index {index} is out of range "
            f"(the file has {len(header)} columns)"
        )
    return index


def _position_column_specs(
    spec: int | str | Sequence[int | str],
) -> list[int | str]:
    """Normalize ``position_columns`` into a list of mapping specs."""
    if isinstance(spec, str):
        return [part.strip() for part in re.split(r"[,;]", spec) if part.strip()]
    if isinstance(spec, int) and not isinstance(spec, bool):
        return [spec]
    return [item for item in spec if item is not None and str(item).strip()]


def _default_position_date(value: date | datetime | str | None) -> str:
    """Return the ISO date used for mapped columns without a dated header.

    The mapping wizard cannot invent a snapshot date: the reference tab maps
    only dated file columns, so a column such as ``Позиция 1`` needs an
    explicit import date from the caller.
    """
    if value is None:
        raise FormatError("Для столбцов без даты укажите дату импорта")
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    parsed = _header_date(str(value))
    if parsed is None:
        raise FormatError(
            f"invalid default position date {value!r} "
            "(expected dd.mm.yyyy or YYYY-MM-DD)"
        )
    return parsed


def inspect_positions(path: str | Path) -> dict[str, Any]:
    """Describe a position-history file for the manual mapping wizard.

    Mirrors the reference ``PositionColumns`` tab: every column of the first
    row is listed with its 0-based index, spreadsheet letter, header text and
    a sample from the first data row.  The phrase column and the dated
    position columns are suggested using the same rules as
    :func:`import_positions`; the UI can pre-select them.

    Args:
        path: XLSX/XLSM or CSV file.

    Returns:
        ``{"file": str, "rows": int, "columns": [{"index": int, "letter":
        str, "header": str, "sample": str}], "suggested_phrase_column":
        int | None, "suggested_position_columns": [int]}``.

    Raises:
        FormatError: If the file cannot be read or has no header row.
    """
    target = Path(path)
    if not target.exists():
        raise FormatError(f"file not found: {target}")
    rows = _read_table(target)
    if not rows:
        raise FormatError(f"{target.name} is empty")
    header = rows[0]
    sample_row = rows[1] if len(rows) > 1 else []
    columns = [
        {
            "index": index,
            "letter": _column_letter(index),
            "header": str(value).strip(),
            "sample": (
                str(sample_row[index]).strip() if index < len(sample_row) else ""
            ),
        }
        for index, value in enumerate(header)
    ]
    return {
        "file": target.name,
        "rows": max(0, len(rows) - 1),
        "columns": columns,
        "suggested_phrase_column": _phrase_column_index(header),
        "suggested_position_columns": [
            index for index, value in enumerate(header) if _header_date(value)
        ],
    }


def _column_search_system(conn: sqlite3.Connection, column_name: str) -> int | None:
    """Return the engine stored for a collected-position column.

    KeyAssort registers a position column in ``ColumnsSettings`` with
    ``ColumnType = 3`` and ``ParamName`` ``G()`` (Google) or ``Y()``
    (Yandex); ``PositionColumnsSettings`` itself carries no engine.
    """
    if not db.table_exists(conn, "ColumnsSettings"):
        return None
    row = conn.execute(
        "SELECT ParamName FROM ColumnsSettings WHERE NameIn = ? AND ColumnType = 3 LIMIT 1",
        (column_name,),
    ).fetchone()
    if row is None:
        return None
    prefix = str(row[0] or "").strip().upper()
    if prefix.startswith("G"):
        return 2
    if prefix.startswith("Y"):
        return 1
    return None


def _ensure_phrase(
    conn: sqlite3.Connection, text: str, *, left_pane: bool = False
) -> int:
    """Return the phrase id, creating a row when the text is new.

    ``left_pane=True`` reproduces the reference position import: a new
    phrase is a visible, ungrouped row (``Cluster=0``) on the first tab,
    appended after the current ``Cluster=0`` tail of ``SortOrder``.  The
    legacy branch keeps ``Cluster=-1`` for callers that want a hidden row.
    Existing rows are returned untouched.
    """
    encrypted = crypto.encrypt(text)
    row = conn.execute("SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,)).fetchone()
    if row is not None:
        return int(row[0])
    next_id = int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]) + 1
    if left_pane:
        next_sort = (
            int(
                conn.execute(
                    "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = 0"
                ).fetchone()[0]
            )
            + 1
        )
        conn.execute(
            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
            "Disabled, CntMainPage_Y, CntMainPage_G, idTab, idKK, "
            "idUrlRelevantPage_Y, idUrlRelevantPage_G, SortOrder, GeoMatchesYandex, "
            "GeoMatchesGoogle, TargetURLId) "
            "VALUES (?, ?, 0, 1, 0, -1, 0, 0, 0, 1, 0, 0, -1, ?, 255, 255, -1)",
            (next_id, encrypted, next_sort),
        )
    else:
        next_sort = (
            int(
                conn.execute(
                    "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
                ).fetchone()[0]
            )
            + 1
        )
        conn.execute(
            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled, "
            "idTab, SortOrder) VALUES (?, ?, -1, 1, 0, -1, 0, 1, ?)",
            (next_id, encrypted, next_sort),
        )
    conn.execute("INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)", (next_id, encrypted))
    return next_id


def _ensure_url(conn: sqlite3.Connection, url: str) -> int | None:
    if not url or not db.table_exists(conn, "UrlsAll"):
        return None
    row = conn.execute("SELECT id FROM UrlsAll WHERE url = ? LIMIT 1", (url,)).fetchone()
    if row is not None:
        return int(row[0])
    parts = urlsplit(url)
    cursor = conn.execute(
        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
        (url, parts.netloc, parts.path + (("?" + parts.query) if parts.query else ""), parts.scheme),
    )
    return int(cursor.lastrowid or 0)


def import_positions(
    project: Any,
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
    """Import a position-history table (XLSX or CSV) into one column.

    The vendor samples ``2.xlsx`` and ``1.csv`` define the default header:
    ``Ключевое слово``, ``Теги``, ``Частотность``, one or more ``dd.mm.yyyy``
    columns, ``Целевой URL`` and ``Релевантный URL``.  Every dated column
    becomes a ``Positions.Date`` value under one **existing** position column
    (``column_name``); empty cells are skipped.

    KeyAssort's wizard maps the file onto an existing ``CPS_*`` column
    (``ColumnForImport``) and ``PositionsDAL.AddNewPositions`` writes only
    ``Positions``: no ``RelevantURL``, ``Phrases.TargetURLId`` or
    ``UrlsAll`` rows (Ghidra/ILSpy report 2026-12-04).  The engine comes from
    the column rather than from a free choice: ``ColumnsSettings.ParamName``
    is ``G()`` for Google and ``Y()`` for Yandex.

    The wizard tabs ``Phrase`` and ``PositionColumns`` are exposed as
    ``phrase_column`` and ``position_columns``.  Each spec is a 0-based
    index, a spreadsheet letter (``A``/``B``/``C``) or a header name; when
    omitted, the header is auto-detected exactly as before.  A mapped
    position column whose header is not a date requires ``default_date``:
    the wizard cannot invent a snapshot date, so files with headers such as
    ``Позиция 1`` must name the date explicitly.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: XLSX or CSV file.
        column_name: Existing ``PositionColumnsSettings.NameIn``; the first
            configured column when ``None``.
        search_system: ``1`` for Yandex, ``2`` for Google; inferred from the
            column settings when ``None``.
        phrase_column: Manual phrase-column mapping (index, letter or header
            name); auto-detected when ``None``.
        position_columns: Manual position-column mappings; the dated headers
            are auto-detected when ``None``.
        default_date: Date for mapped position columns whose header is not a
            date (``dd.mm.yyyy``, ``YYYY-MM-DD`` or a ``date``); required when
            at least one mapped header is not a date.
        create_column: Создать ``PositionColumnsSettings``, если колонки нет;
            колонка регистрируется как ``add_column`` (``ColumnsSettings``
            ``ColumnType=3`` + ``ColumnsSettingsByTabs`` + ``ParsingType``),
            иначе она невидима в GUI оракула.
        new_column_name: Имя создаваемой колонки (``Импорт позиций``).
        new_top: ``PositionColumnsSettings.TOP`` новой колонки.
        new_url: ``PositionColumnsSettings.URL`` новой колонки.
        replace: ``Заменить позиции при совпадении фразы и даты``: обновлять
            ``Value`` существующей строки
            ``(PhraseId, NameIn, Date, SearchSystems)``.  По умолчанию снято,
            как в мастере; совпавшая строка тогда остаётся нетронутой.
        remove_old: ``Удалить перед импортом все позиции по всем фразам по
            столбцу``: очистить ``Positions`` выбранного ``NameIn`` в той же
            транзакции до вставки; другие столбцы не затрагиваются.

    Returns:
        Number of ``Positions`` rows inserted or updated.

    Raises:
        FormatError: If no position column is mapped or detected (the
            reference text is ``POSITION_COLUMNS_REQUIRED``), the named
            column does not exist, a mapping spec is invalid, or the project
            has no position columns at all.

    Note:
        Re-importing the same file updates matching
        ``(PhraseId, NameIn, Date, SearchSystems)`` rows instead of duplicating
        them (unless ``replace=False``); only ``Value`` is refreshed, so an
        imported ``URLID`` stays ``NULL`` and a pre-existing check row keeps
        its ``-1``.  ``remove_old=True`` clears every ``Positions`` row of the
        selected column before the insert.  ``Date`` is
        stored as ``YYYY-MM-DD`` without the midnight time (oracle B-import).
        ``Теги``, ``Частотность``, ``Целевой URL`` и ``Релевантный URL`` are
        ignored, matching the reference wizard.  Phrases that do not exist in
        the project are created as visible ungrouped rows (``Cluster=-1``,
        ``Visible=1``, ``idTab=1``, ``SortOrder`` after the current
        ``Cluster=-1`` tail, ``TargetURLId=-1``) with a default
        ``ParValueImp`` row and no ``ResTable`` leaf; existing phrases are not
        modified.
    """
    target = Path(path)
    if not target.exists():
        raise FormatError(f"file not found: {target}")
    rows = _read_table(target)
    if not rows:
        raise FormatError(f"{target.name} is empty")
    header = rows[0]
    if phrase_column is None:
        phrase_index = _phrase_column_index(header)
        if phrase_index is None:
            phrase_index = 0
    else:
        phrase_index = _resolve_column_index(
            phrase_column, header, field="phrase_column"
        )
    if position_columns is None:
        date_columns: list[tuple[int, str]] = []
        for index, value in enumerate(header):
            date = _header_date(value)
            if date:
                date_columns.append((index, date))
        if not date_columns:
            raise FormatError(POSITION_COLUMNS_REQUIRED)
    else:
        specs = _position_column_specs(position_columns)
        if not specs:
            raise FormatError(POSITION_COLUMNS_REQUIRED)
        fallback_date: str | None = None
        date_columns = []
        seen: set[int] = set()
        for spec in specs:
            index = _resolve_column_index(spec, header, field="position_columns")
            if index in seen:
                continue
            seen.add(index)
            date = _header_date(header[index])
            if date is None:
                if fallback_date is None:
                    fallback_date = _default_position_date(default_date)
                date = fallback_date
            date_columns.append((index, date))

    conn = project._require_write()
    # проверка колонки до записи: неизвестное имя → 4xx без изменений БД
    names = (
        [
            str(row[0])
            for row in conn.execute(
                "SELECT NameIn FROM PositionColumnsSettings ORDER BY NameIn"
            )
        ]
        if db.table_exists(conn, "PositionColumnsSettings")
        else []
    )
    if create_column:
        target_name = (column_name or new_column_name or "").strip()
        if not target_name:
            raise FormatError("имя новой колонки позиций не задано")
        if target_name not in names:
            # create → полная регистрация как add_column (ColumnsSettings
            # + ColumnsSettingsByTabs + ParsingType): без неё колонка
            # невидима в GUI оракула
            from .db import KapError as _KapError
            from .positions import PositionColumn, PositionStore

            try:
                PositionStore(project).add_column(
                    PositionColumn(
                        name=target_name,
                        url=str(new_url or ""),
                        top=int(new_top),
                    )
                )
            except _KapError as exc:
                raise FormatError(str(exc)) from exc
            names.append(target_name)
        column_name = target_name
    elif column_name is None:
        if not names:
            raise FormatError(
                "project has no position columns; create one before importing"
            )
        column_name = names[0]
    elif column_name not in names:
        raise FormatError(
            f"position column {column_name!r} not found; existing: "
            + (", ".join(names) or "none")
        )
    # движок импорта — из регистрации колонки (ColumnsSettings G()/Y())
    system = int(search_system or _column_search_system(conn, column_name) or 1)
    if system not in (1, 2):
        system = 1
    written = 0
    with transaction(conn):
        conn.execute(_POSITIONS_TABLE_DDL)
        conn.execute(_POSITIONS_DDL)
        conn.execute(_RELEVANT_URL_DDL)
        if remove_old:
            # точный охват оракула: все фразы выбранного столбца
            conn.execute("DELETE FROM Positions WHERE NameIn = ?", (column_name,))
        for row in rows[1:]:
            if not row:
                continue
            text = row[phrase_index].strip() if phrase_index < len(row) else ""
            if not text:
                continue
            phrase_id = _ensure_phrase(conn, text, left_pane=False)
            for index, date in date_columns:
                if index >= len(row) or not row[index].strip():
                    continue
                value = _as_int(row[index], default=-1)
                if value < 0:
                    continue
                existing = conn.execute(
                    "SELECT id FROM Positions WHERE PhraseId = ? AND NameIn = ? "
                    "AND SearchSystems = ? AND substr(Date, 1, 10) = ? LIMIT 1",
                    (phrase_id, column_name, system, date),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
                        "VALUES (?, ?, ?, ?, ?, NULL)",
                        (phrase_id, column_name, date, value, system),
                    )
                    written += 1
                elif replace:
                    conn.execute(
                        "UPDATE Positions SET Value = ? WHERE id = ?",
                        (value, int(existing[0])),
                    )
                    written += 1
    return written


def export_positions(
    project: Any,
    path: str | Path,
    *,
    column_name: str | None = None,
    search_system: int | None = None,
) -> int:
    """Export a position history as XLSX (IO-19).

    The header mirrors the vendor import samples ``1.csv``/``2.xlsx`` so the
    file can be re-imported by :func:`import_positions`:
    ``Ключевое слово``, ``Теги``, ``Частотность``, one ``dd.mm.yyyy`` column
    per stored date (newest first), ``Целевой URL``, ``Релевантный URL``.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: Destination ``.xlsx`` file.
        column_name: ``Positions.NameIn`` to export; the first stored column
            when ``None``.
        search_system: ``1`` for Yandex, ``2`` for Google; inferred from the
            selected column when ``None``.

    Returns:
        Number of phrase rows written.

    Note:
        The vendor ``ExportPositions`` report uses ``ColumnSettings.ColumnKA``
        and a visibility coefficient ``GetK(position)``; no oracle report file
        exists on disk, so this writer keeps the import schema (round-trip
        verified) and leaves the coefficient columns for a later wave.
        ``Теги`` is always empty because the OSS model has no tag table.
    """
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise FormatError("openpyxl is required to export XLSX files") from exc

    conn = project.connection
    positions_exists = db.table_exists(conn, "Positions")
    chosen_name = column_name
    chosen_engine = search_system
    if positions_exists:
        if chosen_name is None:
            row = conn.execute(
                "SELECT NameIn, SearchSystems FROM Positions ORDER BY NameIn, SearchSystems LIMIT 1"
            ).fetchone()
            if row is not None:
                chosen_name = str(row[0])
                if chosen_engine is None:
                    chosen_engine = int(row[1])
        elif chosen_engine is None:
            row = conn.execute(
                "SELECT SearchSystems FROM Positions WHERE NameIn = ? LIMIT 1",
                (chosen_name,),
            ).fetchone()
            if row is not None:
                chosen_engine = int(row[0])
    if chosen_engine is None:
        chosen_engine = 1

    dates: list[str] = []
    if positions_exists and chosen_name is not None:
        dates = [
            str(row[0])[:10]
            for row in conn.execute(
                "SELECT DISTINCT Date FROM Positions WHERE NameIn = ? AND SearchSystems = ? "
                "ORDER BY Date DESC",
                (chosen_name, chosen_engine),
            )
        ]

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Позиции"
    header = ["Ключевое слово", "Теги", "Частотность"]
    header += [_header_date_text(date) for date in dates]
    header += ["Целевой URL", "Релевантный URL"]
    worksheet.append(header)
    _header_style(worksheet, len(header))

    written = 0
    if positions_exists and chosen_name is not None:
        relevant_column = "idUrlRelevantPage_Y" if chosen_engine == 1 else "idUrlRelevantPage_G"
        rows = conn.execute(
            "SELECT pos.PhraseId AS pid, pos.Date AS date, pos.Value AS value, "
            "p.Phrase AS cipher, v.P_N1 AS freq, tu.url AS target, ru.url AS relevant "
            "FROM Positions pos JOIN Phrases p ON p.Id = pos.PhraseId "
            "LEFT JOIN ParValueImp v ON v.ID = pos.PhraseId "
            "LEFT JOIN UrlsAll tu ON tu.id = p.TargetURLId "
            f"LEFT JOIN RelevantURL r ON r.id = p.{relevant_column} "
            "LEFT JOIN UrlsAll ru ON ru.id = r.URLID "
            "WHERE pos.NameIn = ? AND pos.SearchSystems = ? "
            "ORDER BY pos.PhraseId, pos.Date",
            (chosen_name, chosen_engine),
        ).fetchall()
        by_phrase: dict[int, dict[str, Any]] = {}
        for row in rows:
            item = by_phrase.setdefault(
                int(row["pid"]),
                {
                    "text": crypto.decrypt_cached(str(row["cipher"] or "")),
                    "freq": row["freq"],
                    "target": row["target"] or "",
                    "relevant": row["relevant"] or "",
                    "values": {},
                },
            )
            item["values"][str(row["date"])[:10]] = row["value"]
        for item in by_phrase.values():
            values = [
                _excel_number(item["values"].get(date, ""))
                if item["values"].get(date) not in (None, "")
                else None
                for date in dates
            ]
            worksheet.append(
                [
                    item["text"],
                    "",
                    _excel_number(item["freq"]),
                    *values,
                    item["target"],
                    item["relevant"],
                ]
            )
            written += 1

    worksheet.column_dimensions["A"].width = 60
    try:
        workbook.save(Path(path))
    except OSError as exc:
        raise FormatError(f"cannot write {path}: {exc}") from exc
    return written


def _header_date_text(value: str) -> str:
    """Return ``dd.mm.yyyy`` for an ISO ``yyyy-mm-dd`` position date."""
    match = _ISO_DATE_RE.match(str(value).strip())
    if not match:
        return str(value)
    year, month, day = match.groups()
    return f"{day}.{month}.{year}"


# ---------------------------------------------------------------------------
# project merge
# ---------------------------------------------------------------------------


def _apply_params(
    conn: sqlite3.Connection,
    phrase_id: int,
    params: Mapping[str, Any],
    mapping: Mapping[str, str],
    *,
    overwrite: bool = False,
) -> int:
    row = conn.execute("SELECT * FROM ParValueImp WHERE ID = ?", (phrase_id,)).fetchone()
    if row is None:
        return 0
    available = set(row.keys())
    updates: dict[str, Any] = {}
    # Explicit mappings win over identity copies of the same destination
    # (for example {"P_N1": "P_N3"} while the source also has P_N3 = 0).
    items = sorted(params.items(), key=lambda item: 0 if item[0] in mapping else 1)
    for source, value in items:
        destination = mapping.get(source, source)
        if not destination or destination not in available or destination in updates:
            continue
        current = row[destination]
        if not overwrite and (
            current not in (None, "", 0, 0.0)
            and not (isinstance(current, str) and current.startswith("1900-01-01"))
        ):
            continue
        if value is None or value == "":
            continue
        updates[destination] = value
    if not updates:
        return 0
    assignments = ", ".join(f'"{name}" = ?' for name in updates)
    conn.execute(
        f"UPDATE ParValueImp SET {assignments} WHERE ID = ?",
        (*updates.values(), phrase_id),
    )
    return len(updates)


def _source_serp_engine(source: Any) -> int:
    """Движок SERP из настроек источника (``Properties.SearchSystem``).

    Оракул берёт движок из ``GlobalParams.dataCollectionSettings``; в ``.kap``
    это ключ ``SearchSystem`` (1 Yandex / 2 Google). Без ключа — Google.
    """
    conn = source.connection
    if db.table_exists(conn, "Properties"):
        row = conn.execute(
            "SELECT PropertyValue FROM Properties WHERE PropertyName = 'SearchSystem'"
        ).fetchone()
        if row is not None and _as_int(row[0]) in (1, 2):
            return _as_int(row[0])
    return 2


def _copy_serp(
    source: Any,
    target: Any,
    phrase_map: Mapping[int, int],
    summary: dict[str, Any],
) -> None:
    source_conn = source.connection
    target_conn = target.connection
    if not (
        db.table_exists(source_conn, "SprUrls")
        and db.table_exists(source_conn, "UrlsAll")
        and db.table_exists(target_conn, "SprUrls")
        and db.table_exists(target_conn, "UrlsAll")
    ):
        return
    source_engine = _source_serp_engine(source)
    summary["serp_engine"] = source_engine
    url_cache: dict[str, int] = {}
    for row in target_conn.execute("SELECT id, url FROM UrlsAll"):
        url_cache[str(row["url"])] = int(row["id"])
    seen_hosts: dict[tuple[int, int], set[str]] = defaultdict(set)
    seen_urls: dict[tuple[int, int], set[str]] = defaultdict(set)
    source_ids = list(phrase_map)
    for start in range(0, len(source_ids), 400):
        chunk = source_ids[start : start + 400]
        placeholders = ",".join("?" * len(chunk))
        rows = source_conn.execute(
            "SELECT s.id_phrase AS phrase_id, s.npp AS npp, s.nps AS nps, "
            "s.prSpectr AS prSpectr, s.prNewRes AS prNewRes, s.Disabled AS Disabled, "
            "s.SearchSystem AS engine, u.url AS url, u.host AS host, "
            "u.LocalPath AS LocalPath, u.Protocol AS Protocol "
            "FROM SprUrls s LEFT JOIN UrlsAll u ON u.id = s.id_url "
            f"WHERE s.id_phrase IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in rows:
            new_phrase = phrase_map.get(int(row["phrase_id"]))
            url = str(row["url"] or "")
            if new_phrase is None or not url:
                continue
            engine = _as_int(row["engine"])
            if engine not in (1, 2):
                engine = source_engine
            key = (new_phrase, engine)
            host = str(row["host"] or "").strip().casefold() or _host_key(url)
            if host and host in seen_hosts[key]:
                continue
            if url in seen_urls[key]:
                continue
            host_key = host[4:] if host.startswith("www.") else host
            if host_key in seen_hosts[key]:
                continue
            url_id = url_cache.get(url)
            if url_id is None:
                cursor = target_conn.execute(
                    "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
                    (
                        url,
                        str(row["host"] or ""),
                        str(row["LocalPath"] or ""),
                        str(row["Protocol"] or ""),
                    ),
                )
                url_id = int(cursor.lastrowid or 0)
                url_cache[url] = url_id
            exists = target_conn.execute(
                "SELECT 1 FROM SprUrls WHERE id_phrase = ? AND npp = ? AND SearchSystem = ? LIMIT 1",
                (new_phrase, int(row["npp"]), engine),
            ).fetchone()
            if exists is not None:
                continue
            target_conn.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, prNewRes, "
                "Disabled, SearchSystem) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_phrase,
                    int(row["npp"]),
                    url_id,
                    int(row["nps"] or 0),
                    int(row["prSpectr"] or 0),
                    int(row["prNewRes"] or 0),
                    int(row["Disabled"] or 0),
                    engine,
                ),
            )
            seen_hosts[key].add(host_key)
            seen_urls[key].add(url)
            summary["serp_rows_added"] += 1


def _copy_phrase_params(
    source_conn: sqlite3.Connection,
    target_conn: sqlite3.Connection,
    source_phrase_id: int,
    target_phrase_id: int,
    mapping: Mapping[str, str],
    overwrite: bool,
) -> int:
    row = source_conn.execute(
        "SELECT * FROM ParValueImp WHERE ID = ?", (int(source_phrase_id),)
    ).fetchone()
    if row is None:
        return 0
    params: dict[str, Any] = {}
    for key in row.keys():
        if key in ("ID", "Phrase"):
            continue
        value = row[key]
        if value in (None, "", 0, 0.0) or value == "1900-01-01 00:00:00":
            continue
        params[key] = value
    return _apply_params(target_conn, target_phrase_id, params, mapping, overwrite=overwrite)


def _merge_selected_tabs(
    target: Any,
    source: Any,
    tabs: Sequence[int],
    mapping: Mapping[str, str],
    update_params: bool,
) -> dict[str, Any]:
    """Перенести выбранные ``Tabs`` с ремапом idTab/Clusters/ResTable/Phrases."""
    source_conn = source.connection
    conn = target._require_write()
    available = {int(tab["id"]): tab for tab in source.tabs()}
    chosen = [int(value) for value in tabs]
    missing = [value for value in chosen if value not in available]
    if missing:
        raise FormatError(
            "source tab(s) not found: " + ", ".join(str(value) for value in missing)
        )
    summary: dict[str, Any] = {
        "tabs_added": 0,
        "groups_added": 0,
        "clusters_added": 0,
        "phrases_added": 0,
        "phrases_reused": 0,
        "cluster_phrases_added": 0,
        "params_updated": 0,
        "serp_rows_added": 0,
        "mapping": dict(mapping),
        "tabs": {},
    }
    phrase_map: dict[int, int] = {}
    with transaction(conn):
        for source_tab_id in chosen:
            info = available[source_tab_id]
            name = str(info["name"] or "Вкладка")
            new_tab = target.create_tab(name=name, type_tab=int(info["type"]))
            conn.execute(
                "UPDATE Tabs SET URLforClustering = ?, Disabled = ?, Position = ? WHERE id = ?",
                ("", int(bool(info.get("disabled"))), int(info.get("position", 0)), new_tab),
            )
            summary["tabs_added"] += 1
            summary["tabs"][source_tab_id] = new_tab
            if int(info["type"]) == 0:  # Tabs.TypeTab = 0 -> Clusters
                cluster_map: dict[int, int] = {-1: -1}
                rows = source_conn.execute(
                    "SELECT * FROM Clusters WHERE idTab = ? ORDER BY ParentID, SortOrder, Id",
                    (source_tab_id,),
                ).fetchall()
                for row in rows:
                    old_id = int(row["Id"])
                    if old_id == -1:
                        continue
                    parent = cluster_map.get(int(row["ParentID"]), 0)
                    new_id = target._insert_group(
                        crypto.decrypt_cached(str(row["Name"])), parent, CLUSTER_TAB
                    )
                    conn.execute(
                        "UPDATE Clusters SET Visible = ?, StrongClustering = ?, SortOrder = ?, "
                        "idTab = ?, BackColor = ?, Disabled = ? WHERE Id = ?",
                        (
                            int(row["Visible"] or 0),
                            int(row["StrongClustering"] or 0),
                            int(row["SortOrder"] or 0),
                            new_tab,
                            int(row["BackColor"] or -1),
                            int(row["Disabled"] or 0),
                            new_id,
                        ),
                    )
                    cluster_map[old_id] = new_id
                    summary["clusters_added"] += 1
                cluster_ids = [value for value in cluster_map if value > 0]
                if cluster_ids:
                    marks = ",".join("?" * len(cluster_ids))
                    phrase_rows = source_conn.execute(
                        f"SELECT * FROM Phrases WHERE Cluster IN ({marks}) "
                        "ORDER BY Cluster, SortOrder, Id",
                        cluster_ids,
                    ).fetchall()
                else:
                    phrase_rows = []
                for row in phrase_rows:
                    old_cluster = int(row["Cluster"])
                    new_cluster = cluster_map.get(old_cluster, 0)
                    encrypted = str(row["Phrase"] or "")
                    existing = conn.execute(
                        "SELECT Id, Cluster FROM Phrases WHERE Phrase = ? LIMIT 1",
                        (encrypted,),
                    ).fetchone()
                    if existing is not None and int(existing["Cluster"]) in (
                        -1,
                        0,
                        new_cluster,
                    ):
                        phrase_id = int(existing["Id"])
                        conn.execute(
                            "UPDATE Phrases SET Cluster = ?, Visible = ?, idTab = ?, SortOrder = ? "
                            "WHERE Id = ?",
                            (
                                new_cluster,
                                int(row["Visible"] or 0),
                                new_tab,
                                int(row["SortOrder"] or 0),
                                phrase_id,
                            ),
                        )
                        summary["phrases_reused"] += 1
                    else:
                        phrase_id = (
                            int(
                                conn.execute(
                                    "SELECT COALESCE(MAX(Id), 0) FROM Phrases"
                                ).fetchone()[0]
                            )
                            + 1
                        )
                        conn.execute(
                            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, "
                            "BackColor, Disabled, idTab, SortOrder, TargetURLId) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                phrase_id,
                                encrypted,
                                new_cluster,
                                int(row["Visible"] or 0),
                                int(row["Marker"] or 0),
                                int(row["BackColor"] or -1),
                                int(row["Disabled"] or 0),
                                new_tab,
                                int(row["SortOrder"] or 0),
                                int(row["TargetURLId"] if row["TargetURLId"] is not None else -1),
                            ),
                        )
                        conn.execute(
                            "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                            (phrase_id, encrypted),
                        )
                        summary["cluster_phrases_added"] += 1
                    phrase_map[int(row["Id"])] = phrase_id
                    summary["params_updated"] += _copy_phrase_params(
                        source_conn,
                        conn,
                        int(row["Id"]),
                        phrase_id,
                        mapping,
                        update_params,
                    )
                # Несгруппированные фразы выбранной левой вкладки (Cluster=0).
                for row in source_conn.execute(
                    "SELECT * FROM Phrases WHERE idTab = ? AND Cluster = 0 "
                    "ORDER BY SortOrder, Id",
                    (source_tab_id,),
                ).fetchall():
                    encrypted = str(row["Phrase"] or "")
                    if not encrypted:
                        continue
                    existing = conn.execute(
                        "SELECT Id, Cluster FROM Phrases WHERE Phrase = ? LIMIT 1",
                        (encrypted,),
                    ).fetchone()
                    if existing is not None and int(existing["Cluster"]) in (-1, 0):
                        phrase_id = int(existing["Id"])
                        conn.execute(
                            "UPDATE Phrases SET Cluster = 0, Visible = ?, idTab = ?, "
                            "SortOrder = ? WHERE Id = ?",
                            (
                                int(row["Visible"] or 0),
                                new_tab,
                                int(row["SortOrder"] or 0),
                                phrase_id,
                            ),
                        )
                        summary["phrases_reused"] += 1
                    else:
                        phrase_id = (
                            int(
                                conn.execute(
                                    "SELECT COALESCE(MAX(Id), 0) FROM Phrases"
                                ).fetchone()[0]
                            )
                            + 1
                        )
                        conn.execute(
                            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, "
                            "BackColor, Disabled, idTab, SortOrder, TargetURLId) "
                            "VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                phrase_id,
                                encrypted,
                                int(row["Visible"] or 0),
                                int(row["Marker"] or 0),
                                int(row["BackColor"] or -1),
                                int(row["Disabled"] or 0),
                                new_tab,
                                int(row["SortOrder"] or 0),
                                int(row["TargetURLId"] if row["TargetURLId"] is not None else -1),
                            ),
                        )
                        conn.execute(
                            "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                            (phrase_id, encrypted),
                        )
                        summary["cluster_phrases_added"] += 1
                    phrase_map[int(row["Id"])] = phrase_id
                    summary["params_updated"] += _copy_phrase_params(
                        source_conn,
                        conn,
                        int(row["Id"]),
                        phrase_id,
                        mapping,
                        update_params,
                    )
            else:
                group_map: dict[int, int] = {0: 0}
                groups = source_conn.execute(
                    "SELECT * FROM ResTable WHERE isGroup = 1 AND idTab = ? "
                    "ORDER BY ParentID, SortOrder, id",
                    (source_tab_id,),
                ).fetchall()
                for row in groups:
                    old_id = int(row["id"])
                    parent = group_map.get(int(row["parentID"]), 0)
                    new_id = target._insert_group(
                        crypto.decrypt_cached(str(row["NameGroup"])), parent, RESULT_TAB
                    )
                    conn.execute(
                        "UPDATE ResTable SET SortOrder = ?, idTab = ?, BackColor = ?, "
                        "Disabled = ?, Comment = ? WHERE id = ?",
                        (
                            int(row["SortOrder"] or 0),
                            new_tab,
                            int(row["BackColor"] or -1),
                            int(row["Disabled"] or 0),
                            str(row["Comment"] or ""),
                            new_id,
                        ),
                    )
                    group_map[old_id] = new_id
                    summary["groups_added"] += 1
                leaves = source_conn.execute(
                    "SELECT * FROM ResTable WHERE isGroup = 0 AND idTab = ? "
                    "ORDER BY ParentID, SortOrder, id",
                    (source_tab_id,),
                ).fetchall()
                for row in leaves:
                    encrypted = str(row["Phrase"] or "")
                    if not encrypted:
                        master = source_conn.execute(
                            "SELECT Phrase FROM Phrases WHERE Id = ?",
                            (int(row["PhraseID"] or 0),),
                        ).fetchone()
                        encrypted = str(master[0]) if master is not None else ""
                    if not encrypted:
                        continue
                    existing = conn.execute(
                        "SELECT Id, Cluster FROM Phrases WHERE Phrase = ? LIMIT 1",
                        (encrypted,),
                    ).fetchone()
                    if existing is not None and int(existing["Cluster"]) in (-1, 0):
                        phrase_id = int(existing["Id"])
                        conn.execute(
                            "UPDATE Phrases SET Visible = 0 WHERE Id = ?", (phrase_id,)
                        )
                        summary["phrases_reused"] += 1
                    else:
                        phrase_id = (
                            int(
                                conn.execute(
                                    "SELECT COALESCE(MAX(Id), 0) FROM Phrases"
                                ).fetchone()[0]
                            )
                            + 1
                        )
                        sort_order = (
                            int(
                                conn.execute(
                                    "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                    "WHERE Cluster = -1"
                                ).fetchone()[0]
                            )
                            + 1
                        )
                        conn.execute(
                            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, "
                            "BackColor, Disabled, idTab, SortOrder) "
                            "VALUES (?, ?, -1, 0, 0, -1, 0, 1, ?)",
                            (phrase_id, encrypted, sort_order),
                        )
                        conn.execute(
                            "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                            (phrase_id, encrypted),
                        )
                        summary["phrases_added"] += 1
                    parent = group_map.get(int(row["parentID"]), 0)
                    conn.execute(
                        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                        "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                        "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
                        (
                            parent,
                            encrypted,
                            phrase_id,
                            int(row["SortOrder"] or 0),
                            new_tab,
                        ),
                    )
                    phrase_map[int(row["PhraseID"] or 0)] = phrase_id
                    if int(row["PhraseID"] or 0):
                        summary["params_updated"] += _copy_phrase_params(
                            source_conn,
                            conn,
                            int(row["PhraseID"]),
                            phrase_id,
                            mapping,
                            update_params,
                        )
        _copy_serp(source, target, phrase_map, summary)
    return summary


def merge_projects(
    target: Any,
    source: Any,
    mapping: dict[str, str] | None = None,
    *,
    tabs: Sequence[int] | None = None,
    update_params: bool = False,
    flatten: bool = False,
) -> dict[str, Any]:
    """Merge one KeyAssort project into another.

    The results tree, cluster tree, phrases, parameters and SERP rows of
    ``source`` are copied into ``target``.  Source ids are remapped; phrase
    texts already present in ``target`` are reused instead of duplicated.
    SERP rows keep their engine, duplicate hosts collapse per phrase/engine,
    and rows with an unknown engine fall back to the source project's
    ``Properties.SearchSystem`` (``summary["serp_engine"]``).

    Args:
        target: Open read/write :class:`keyassort.kap.KapProject`.
        source: Open :class:`keyassort.kap.KapProject`.
        mapping: Optional parameter mapping ``{source_column: target_column}``
            (for example ``{"P_N1": "P_N2"}``).  A destination of ``None`` or
            ``""`` skips the column.
        tabs: Source ``Tabs.id`` values to copy as separate tabs.  Without it
            the legacy behaviour flattens both trees into the target (the CLI
            contract).
        update_params: Перезаписывать непустые целевые ``ParValueImp``.
        flatten: Явно схлопнуть деревья в существующие вкладки цели; при
            ``True`` выбор ``tabs`` игнорируется (legacy-поведение).

    Returns:
        Summary with ``groups_added``, ``clusters_added``, ``phrases_added``,
        ``phrases_reused``, ``cluster_phrases_added``, ``params_updated``,
        ``serp_rows_added``, ``tabs_added`` and ``mapping``.

    Note:
        With ``tabs=[...]`` the selected tabs are copied as new ``Tabs`` rows
        and ``Clusters``/``ResTable``/``Phrases.idTab`` are remapped, so tabs
        are not collapsed.  ``tabs=None`` keeps the legacy flattening for CLI
        compatibility; pass ``flatten=True`` with ``tabs`` to collapse chosen
        tabs on purpose.  Cluster ``StrongClustering`` is preserved; other
        per-cluster flags are reset by the normal group insert.
    """
    conn = target._require_write()
    param_mapping = {
        str(key): str(value) if value else ""
        for key, value in (mapping or {}).items()
    }
    if tabs is not None and not flatten:
        return _merge_selected_tabs(
            target, source, tabs=tabs, mapping=param_mapping, update_params=update_params
        )
    summary: dict[str, Any] = {
        "groups_added": 0,
        "clusters_added": 0,
        "phrases_added": 0,
        "phrases_reused": 0,
        "cluster_phrases_added": 0,
        "params_updated": 0,
        "serp_rows_added": 0,
        "tabs_added": 0,
        "mapping": dict(param_mapping),
    }
    group_map: dict[int, int] = {0: 0}
    cluster_map: dict[int, int] = {0: 0}
    phrase_map: dict[int, int] = {}
    existing_ciphertexts = {
        str(row[0]) for row in conn.execute("SELECT Phrase FROM Phrases")
    }
    strong_by_cluster = {int(cluster.id): int(cluster.strong_clustering) for cluster in source.clusters()}

    with transaction(conn):
        def merge_group(node: Any, new_parent: int) -> None:
            new_id = target._insert_group(node.name, new_parent, RESULT_TAB)
            group_map[int(node.id)] = new_id
            summary["groups_added"] += 1
            for child in node.children:
                merge_group(child, new_id)

        for root in source.tree(RESULT_TAB):
            merge_group(root, 0)

        def merge_cluster(node: Any, new_parent: int) -> None:
            if int(node.id) == -1:
                for child in node.children:
                    merge_cluster(child, new_parent)
                return
            new_id = target._insert_group(node.name, new_parent, CLUSTER_TAB)
            cluster_map[int(node.id)] = new_id
            summary["clusters_added"] += 1
            target.connection.execute(
                "UPDATE Clusters SET StrongClustering = ? WHERE Id = ?",
                (strong_by_cluster.get(int(node.id), 0), new_id),
            )
            for child in node.children:
                merge_cluster(child, new_id)

        for root in source.tree(CLUSTER_TAB):
            merge_cluster(root, 0)

        for phrase in source.phrases(limit=0):
            new_group = group_map.get(int(phrase.group_id), 0)
            encrypted = crypto.encrypt(phrase.text)
            if encrypted in existing_ciphertexts:
                summary["phrases_reused"] += 1
            existing_ciphertexts.add(encrypted)
            phrase_id = target._ensure_phrase(phrase.text)
            sort_order = target._next_phrase_sort(new_group)
            conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
                (new_group, encrypted, phrase_id, sort_order, RESULT_TAB_ID),
            )
            summary["phrases_added"] += 1
            phrase_map[int(phrase.phrase_id)] = phrase_id
            summary["params_updated"] += _apply_params(
                conn, phrase_id, phrase.params, param_mapping, overwrite=update_params
            )

        for phrase in source.cluster_phrases(limit=0):
            encrypted = crypto.encrypt(phrase.text)
            row = conn.execute(
                "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,)
            ).fetchone()
            if row is not None:
                phrase_id = int(row[0])
                conn.execute(
                    "UPDATE Phrases SET Cluster = ? WHERE Id = ? AND (Cluster = -1 OR Cluster = 0)",
                    (cluster_map.get(int(phrase.group_id), -1), phrase_id),
                )
                summary["phrases_reused"] += 1
                existing_ciphertexts.add(encrypted)
            else:
                phrase_id = phrase_map.get(int(phrase.phrase_id))
                if phrase_id is None:
                    phrase_id = (
                        int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0])
                        + 1
                    )
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, ?, 1, 0, -1, 0, 1, ?)",
                        (
                            phrase_id,
                            encrypted,
                            cluster_map.get(int(phrase.group_id), -1),
                            sort_order,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                        (phrase_id, encrypted),
                    )
                summary["cluster_phrases_added"] += 1
            phrase_map[int(phrase.phrase_id)] = phrase_id
            summary["params_updated"] += _apply_params(
                conn, phrase_id, phrase.params, param_mapping, overwrite=update_params
            )

        _copy_serp(source, target, phrase_map, summary)
    return summary


# ---------------------------------------------------------------------------
# SERP CSV export
# ---------------------------------------------------------------------------


def export_serp_csv(
    project: Any,
    path: str | Path,
    group_id: int | None = None,
    *,
    top_n: int | None = None,
) -> int:
    """Export collected SERP data as CSV.

    The oracle file ``D:/Temp/ka-ui-test/serp-top5.csv`` is UTF-8 with BOM,
    comma-delimited, CRLF, header ``phrase,position,url,engine`` and repeats
    the phrase on every row; :meth:`keyassort.serp.SerpRepository.export_csv`
    reproduces it byte for byte.

    Args:
        project: Open :class:`keyassort.kap.KapProject`.
        path: Destination CSV file.
        group_id: Restrict to a results-tree subtree.
        top_n: Export only SERP positions ``1..top_n``; ``None`` exports every
            stored position.  The reference setting «ТОП для экспорта
            поисковой выдачи» defaults to 100 and is passed explicitly.

    Returns:
        Number of CSV data rows written.

    Note:
        The call is delegated to :class:`keyassort.serp.SerpRepository`.  When
        that module cannot be imported (a stripped-down install) the local
        fallback below issues the same query and writes the same layout, so
        the two paths are byte-identical.
    """
    if top_n is not None and int(top_n) < 1:
        raise FormatError("top_n must be >= 1")
    try:
        from .serp import SerpRepository
    except ImportError:  # pragma: no cover - serp.py ships with the package
        SerpRepository = None  # type: ignore[assignment]
    if SerpRepository is not None:
        return int(SerpRepository(project).export_csv(path, group_id=group_id, top_n=top_n))

    conn = project.connection
    target = Path(path)
    if not (db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll")):
        target.write_bytes(b"")
        return 0
    sql = (
        "SELECT p.Phrase AS phrase, s.npp AS position, u.url AS url, "
        "s.SearchSystem AS engine FROM SprUrls s "
        "JOIN UrlsAll u ON u.id = s.id_url "
        "LEFT JOIN Phrases p ON p.Id = s.id_phrase WHERE u.url <> ''"
    )
    params: list[Any] = []
    if group_id not in (None, 0):
        sql += (
            " AND s.id_phrase IN (WITH RECURSIVE tree(id) AS ("
            "SELECT ? UNION ALL SELECT r.id FROM ResTable r JOIN tree t "
            "ON r.parentID = t.id WHERE r.isGroup = 1) "
            "SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0 "
            "AND parentID IN (SELECT id FROM tree))"
        )
        params.append(int(group_id))
    if top_n is not None:
        sql += " AND s.npp <= ?"
        params.append(int(top_n))
    sql += " ORDER BY s.id_phrase, s.SearchSystem, s.npp, s.rowid"
    written = 0
    try:
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["phrase", "position", "url", "engine"])
            for row in conn.execute(sql, params):
                written += 1
                writer.writerow(
                    [
                        crypto.decrypt_cached(str(row["phrase"] or "")),
                        int(row["position"]),
                        str(row["url"]),
                        {1: "yandex", 2: "google"}.get(int(row["engine"] or 0), str(row["engine"])),
                    ]
                )
    except OSError as exc:
        raise FormatError(f"cannot write {target}: {exc}") from exc
    return written


_KC4_ENGINE_IDS = {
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


def _param_value_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip() or value == "1900-01-01 00:00:00"
    return value == 0


def import_kc4(
    project: Any,
    path: str | Path,
    parent_id: int = 0,
    *,
    mode: str = "right",
    group_ids: Sequence[int] | None = None,
    engine_map: Mapping[str, str] | None = None,
    update_params: bool = False,
    update_serp: bool = False,
) -> dict[str, Any]:
    """Import a Key Collector 4 project into a ``.kap`` project.

    The parser is :func:`read_kc4`; this function writes the parsed groups,
    phrases, parameters and SERP rows.  Three import shapes are supported:

    * ``one_list`` - только ``Phrases`` + ``ParValueImp`` в левую вкладку;
    * ``left`` - ``Clusters`` + ``Phrases.Cluster`` (``Visible=1``);
    * ``right`` (default) - ``ResTable`` группы/листья, ``Cluster=-1``.

    Existing phrases are reused by text, groups are reused by name under the
    same parent, so importing twice is idempotent.  SERP rows are written with
    the oracle ``nps``/``prSpectr``/``prNewRes``/``Disabled`` fields per
    ``DataRowStruct``; duplicate hosts collapse to the best position and the
    previous engine block is deleted before the insert (``cmdDelUrls``), so a
    re-import never accumulates rows.  ``ListUrls`` pins are copied too.

    Args:
        project: Open read/write :class:`keyassort.kap.KapProject`.
        path: ``.kc4`` file (SQLite, ZIP or XML container).
        parent_id: Group that receives top-level imported groups (``Clusters``
            for ``left``, ``ResTable`` otherwise).
        mode: ``right``, ``left`` or ``one_list``.
        group_ids: Import only these groups and their descendants; ``None``
            imports every group.
        engine_map: Key Collector engine name -> ``yandex``/``google``.
        update_params: Перезаписывать непустые ``ParValueImp``.
        update_serp: Оставлен для совместимости: оракул (``cmdDelUrls``)
            всегда чистит старые ``SprUrls`` импортируемых фраз.

    Returns:
        Summary with ``mode``, ``groups``, ``phrases``, ``phrases_added``,
        ``phrases_reused``, ``phrases_moved``, ``serp_rows``, ``params`` and
        ``warnings``.

    Raises:
        FormatError: Неизвестный режим или родительская группа не найдена.
    """
    goal = str(mode or "right").strip().casefold().replace("-", "_")
    if goal in ("right", "right_groups", "results"):
        goal = "right"
    elif goal in ("left", "left_groups", "clusters"):
        goal = "left"
    elif goal in ("one_list", "onelist", "list", "only_phrases"):
        goal = "one_list"
    else:
        raise FormatError(
            f"unknown KC4 import mode {mode!r}; expected right, left or one_list"
        )

    imported = read_kc4(path)
    conn = project._require_write()
    summary: dict[str, Any] = {
        "mode": goal,
        "groups": 0,
        "phrases": 0,
        "phrases_added": 0,
        "phrases_reused": 0,
        "phrases_moved": 0,
        "serp_rows": 0,
        "params": 0,
        "list_urls": 0,
        "warnings": list(imported.warnings),
    }
    tab = CLUSTER_TAB if goal == "left" else RESULT_TAB
    if goal != "one_list" and int(parent_id):
        try:
            project._fetch_group_row(int(parent_id), tab)
        except Exception as exc:
            raise FormatError(f"parent group {parent_id} not found: {exc}") from exc

    by_id = {int(group.id): group for group in imported.groups}
    selected: set[int] | None = None
    if group_ids is not None:
        wanted = {int(value) for value in group_ids}
        for missing in sorted(wanted - set(by_id)):
            summary["warnings"].append(f"KC4 group {missing} not found")
        children: dict[int, list[int]] = defaultdict(list)
        for group in imported.groups:
            children[int(group.parent_id)].append(int(group.id))
        selected = set()
        stack = [value for value in wanted if value in by_id]
        while stack:
            gid = stack.pop()
            if gid in selected:
                continue
            selected.add(gid)
            stack.extend(children.get(gid, []))

    column_names = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(ParValueImp)")
    }
    phrase_has_idkk = "idKK" in {
        str(row[1]) for row in conn.execute("PRAGMA table_info(Phrases)")
    }
    engines = {
        str(key).strip().casefold(): str(value).strip().casefold()
        for key, value in (engine_map or {}).items()
    }

    def engine_code(name: str) -> int | None:
        raw = str(name or "").strip().casefold()
        mapped = engines.get(raw, raw)
        code = _KC4_ENGINE_IDS.get(mapped)
        if code is None:
            summary["warnings"].append(
                f"unknown search engine {name!r}; use engine_map to map it"
            )
        return code

    def write_params(phrase_id: int, params: Mapping[str, Any], overwrite: bool) -> int:
        row = conn.execute(
            "SELECT * FROM ParValueImp WHERE ID = ?", (int(phrase_id),)
        ).fetchone()
        if row is None:
            return 0
        updates: dict[str, Any] = {}
        for key, value in params.items():
            column = str(key).strip()
            if column not in column_names or column in ("ID", "Phrase"):
                continue
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            if not overwrite and not _param_value_empty(row[column]):
                continue
            updates[column] = value
        if not updates:
            return 0
        assignments = ", ".join(f'"{name}" = ?' for name in updates)
        conn.execute(
            f"UPDATE ParValueImp SET {assignments} WHERE ID = ?",
            (*updates.values(), int(phrase_id)),
        )
        return len(updates)

    def write_serp(phrase_id: int, item: ImportedPhrase) -> None:
        blocks = item.serp_details or {
            engine: [
                {"url": url, "position": position}
                for position, url in enumerate(urls, start=1)
            ]
            for engine, urls in item.serp.items()
        }
        for engine, values in blocks.items():
            code = engine_code(engine)
            if code is None:
                continue
            collapsed = _collapse_serp_rows(values)
            if not collapsed:
                continue
            # Оракул (cmdDelUrls) чистит блок движка всегда: переимпорт не копит дубли.
            conn.execute(
                "DELETE FROM SprUrls WHERE id_phrase = ? AND SearchSystem = ?",
                (phrase_id, code),
            )
            for position, row in enumerate(collapsed, start=1):
                url_id = _ensure_url(conn, row["url"])
                if url_id is None:
                    continue
                conn.execute(
                    "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, "
                    "prNewRes, Disabled, SearchSystem) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        phrase_id,
                        position,
                        url_id,
                        int(row.get("nps") or 0),
                        int(row.get("prSpectr") or 0),
                        int(row.get("prNewRes") or 0),
                        int(row.get("Disabled") or 0),
                        code,
                    ),
                )
                summary["serp_rows"] += 1

    with transaction(conn):
        group_map: dict[int, int] = {0: int(parent_id)}
        if goal != "one_list":
            placing: set[int] = set()
            depth_of: dict[int, int] = {0: 0}
            clamp_of: dict[int, int] = {0: int(parent_id)}

            def place_group(gid: int, parent_new: int | None = None) -> None:
                if gid in group_map or gid not in by_id:
                    return
                if gid in placing:
                    return
                placing.add(gid)
                group = by_id[gid]
                source_parent = int(group.parent_id)
                if source_parent in by_id and source_parent != 0:
                    if selected is None or source_parent in selected:
                        place_group(source_parent)
                if source_parent in group_map:
                    new_parent = group_map[source_parent]
                elif parent_new is not None:
                    new_parent = parent_new
                else:
                    new_parent = int(parent_id)
                depth = depth_of.get(source_parent, 0) + 1
                depth_of[gid] = depth
                if depth > MAX_IMPORT_DEPTH:
                    new_parent = clamp_of.get(source_parent, int(parent_id))
                    clamp_of[gid] = new_parent
                else:
                    clamp_of[gid] = gid
                found = _find_child_group(project, tab, new_parent, group.name)
                if found is None:
                    found = project._insert_group(group.name, new_parent, tab)
                    summary["groups"] += 1
                group_map[gid] = found
                placing.discard(gid)

            order = sorted(
                (
                    group
                    for group in imported.groups
                    if selected is None or int(group.id) in selected
                ),
                key=lambda group: (int(group.parent_id), int(group.sort_order), int(group.id)),
            )
            for group in order:
                place_group(int(group.id))

        for item in imported.phrases:
            text = (item.text or "").strip()
            if not text:
                continue
            if selected is not None and int(item.group_id) not in selected:
                continue
            encrypted = crypto.encrypt(text)
            row = conn.execute(
                "SELECT Id, Cluster FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,)
            ).fetchone()
            summary["phrases"] += 1
            if goal == "one_list":
                if row is None:
                    phrase_id = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(Id), 0) FROM Phrases"
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                "WHERE Cluster = 0"
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, 0, 1, 0, -1, 0, 1, ?)",
                        (phrase_id, encrypted, sort_order),
                    )
                    conn.execute(
                        "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                        (phrase_id, encrypted),
                    )
                    summary["phrases_added"] += 1
                else:
                    phrase_id = int(row[0])
                    summary["phrases_reused"] += 1
            elif goal == "left":
                cluster_id = group_map.get(int(item.group_id), 0)
                if row is None:
                    phrase_id = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(Id), 0) FROM Phrases"
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    sort_order = (
                        int(
                            conn.execute(
                                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases "
                                "WHERE Cluster = ?",
                                (cluster_id,),
                            ).fetchone()[0]
                        )
                        + 1
                    )
                    conn.execute(
                        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
                        "Disabled, idTab, SortOrder) VALUES (?, ?, ?, 1, 0, -1, 0, 1, ?)",
                        (phrase_id, encrypted, cluster_id, sort_order),
                    )
                    conn.execute(
                        "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                        (phrase_id, encrypted),
                    )
                    summary["phrases_added"] += 1
                else:
                    phrase_id = int(row[0])
                    if int(row["Cluster"]) != cluster_id:
                        conn.execute(
                            "UPDATE Phrases SET Cluster = ?, Visible = 1, idTab = 1 WHERE Id = ?",
                            (cluster_id, phrase_id),
                        )
                        summary["phrases_moved"] += 1
                    summary["phrases_reused"] += 1
            else:
                group_target = group_map.get(int(item.group_id), int(parent_id))
                if row is None:
                    project._insert_phrase(group_target, text)
                    phrase_id = int(
                        conn.execute(
                            "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (encrypted,)
                        ).fetchone()[0]
                    )
                    summary["phrases_added"] += 1
                else:
                    phrase_id = int(row[0])
                    summary["phrases_reused"] += 1
                    leaf = conn.execute(
                        "SELECT 1 FROM ResTable WHERE isGroup = 0 AND PhraseID = ? "
                        "AND parentID = ? LIMIT 1",
                        (phrase_id, group_target),
                    ).fetchone()
                    if leaf is None:
                        project._insert_phrase(group_target, text)
            if phrase_has_idkk and int(item.source_id or 0) > 0:
                conn.execute(
                    "UPDATE Phrases SET idKK = ? WHERE Id = ? AND (idKK IS NULL OR idKK = 0)",
                    (int(item.source_id), phrase_id),
                )
            summary["params"] += write_params(phrase_id, item.params, update_params)
            write_serp(phrase_id, item)
        if imported.list_urls and db.table_exists(conn, "ListUrls"):
            known = {
                int(row[0]) for row in conn.execute("SELECT id_url FROM ListUrls")
            }
            for url in imported.list_urls:
                url_id = _ensure_url(conn, url)
                if url_id is None or url_id in known:
                    continue
                conn.execute("INSERT INTO ListUrls (id_url) VALUES (?)", (url_id,))
                known.add(url_id)
                summary["list_urls"] += 1
    return summary
