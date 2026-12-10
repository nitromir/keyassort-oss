"""Local-only web UI for KeyAssort ``.kap`` projects.

The application is a thin, server-rendered front-end over the public
:class:`keyassort.kap.KapProject` API.  It never talks to SQLite directly and
never calls anything that is not documented in ``docs/architecture.md``.

Design notes
------------
* One project per process, no authentication: the server is meant to be bound
  to the loopback interface and used by a single operator.
* Every mutating request is a ``POST`` that answers with ``303 See Other``
  (POST/Redirect/GET), so a page refresh never repeats a write.
* A ``KapProject`` handle is opened per request and closed afterwards.  This
  keeps the UI free of long-lived locks and makes read-only mode a property of
  the factory rather than of the process.
* No external assets: the UI works completely offline.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime
import dataclasses
import hmac
import itertools
import json
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException

from keyassort import KapError, crypto, db, formats
from keyassort import autocheck, importer, notices, serp, settingsdb
from keyassort.cleaning import CleaningTools
from keyassort.clustering import ClusterEngine, apply_clusters
from keyassort.collect import (
    CollectError,
    CollectionSettings,
    CollectionWriter,
    XmlRiverCollector,
)
from keyassort.content import ContentError, ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_batch import BatchService
from keyassort.content_export import ExportService
from keyassort.content_llm_store import LLMProfileStore
from keyassort.content_sources import SourceStore
from keyassort.content_tasks import TaskService, TaskWorker
from keyassort.kap import KapProject
from keyassort.niche import NicheAnalysis
from keyassort.positions import PositionColumn, PositionStore
from keyassort.serp import SerpRepository

__all__ = ["create_app", "main"]

PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"

TABS = ("results", "clusters")
TAB_LABELS = {"results": "Результаты", "clusters": "Кластеры"}

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500
SEARCH_LIMIT = 200
FLASH_COOKIE = "ka_flash"
MAX_TREE_DEPTH = 64

#: SET-18 sort scopes accepted by the tree and phrase listings.
SORT_KEYS = ("name", "count", "sort_order")

#: SET-05..SET-07: clustering defaults live in ``Properties`` under these keys.
CLUSTER_MODES = ("soft", "middle", "hard")
SETTINGS_KEYS = {
    "mode": "OSS.ClusteringMode",
    "strength": "OSS.ClusteringStrength",
    "top_n": "OSS.TopN",
    "migration": "OSS.Migration",
    "site_clustering": "OSS.ClusteringSite",
    "extend_semantic": "OSS.ClusteringExtendSemantic",
    "use_markers": "OSS.ClusteringMarkers",
    "exclude_yandex_services": "OSS.ClusteringExcludeYandexServices",
    "exclude_main_pages": "OSS.ClusteringExcludeMainPages",
    "exclude_nps": "OSS.ClusteringExcludeNPS",
    "exclude_spectr": "OSS.ClusteringExcludeSpectr",
    "exclude_new_results": "OSS.ClusteringExcludeNewResults",
    "exclude_list_urls": "OSS.ClusteringExcludeListUrls",
    "custom_urls": "OSS.ClusteringCustomUrls",
}
SETTINGS_DEFAULTS: dict[str, Any] = {
    # Оракул: диалог «Настройки кластеризации» открывается на Soft + миграция
    # снята (frmClusteringSettings, KeyAssort.decompiled.cs:18952-18956).
    "mode": "soft",
    "strength": 2,
    "top_n": 20,
    "migration": False,
    "site_clustering": False,
    "extend_semantic": False,
    "use_markers": False,
    "exclude_yandex_services": False,
    "exclude_main_pages": False,
    "exclude_nps": False,
    "exclude_spectr": False,
    "exclude_new_results": False,
    "exclude_list_urls": False,
    "custom_urls": "",
}
SETTINGS_BOOL_KEYS = tuple(
    key
    for key in SETTINGS_KEYS
    if key not in ("mode", "strength", "top_n", "custom_urls")
)

#: 3.1 verdict: the oracle keeps the active engine only in the static
#: ``GlobalParams.dataCollectionSettings.SearchSystem`` (decompiled.cs:11327,
#: initialised at :12089); no ``Properties`` key was found in the vendor
#: autosave diff (only ``WidthLeft_*`` keys).  The clone therefore persists it
#: explicitly in ``Properties`` with the documented default storage.
ACTIVE_ENGINE_KEY = "OSS.ActiveEngine"
COLLECT_ENGINE_SUFFIX = {"google": "Google", "yandex": "Yandex"}
COLLECT_DEFAULTS = {"top_n": 20, "region": "-1"}


# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------


class WebError(Exception):
    """An error that is shown to the operator instead of a traceback."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


# Exception types the core library is expected to raise.  The list is
# deliberately defensive: the UI must degrade to a readable message, never to
# an unhandled 500.
_CORE_ERRORS: tuple[type[BaseException], ...] = (
    ContentError,
    sqlite3.Error,
    OSError,
    ValueError,
    KeyError,
    RuntimeError,
)

_KapError: type[BaseException] | None = None
for _module_name in ("keyassort.kap", "keyassort.db"):  # pragma: no cover
    try:
        _module = __import__(_module_name, fromlist=["KapError"])
        _KapError = getattr(_module, "KapError", None)
    except ImportError:
        _KapError = None
    if _KapError is not None:
        break
if _KapError is not None:  # pragma: no cover - depends on the core build
    _CORE_ERRORS = (_KapError,) + _CORE_ERRORS


def _error_text(exc: BaseException) -> str:
    text = str(exc).strip()
    name = exc.__class__.__name__
    return f"{name}: {text}" if text else name


def _call(func, *args, **kwargs):
    """Call into the core library and turn failures into :class:`WebError`."""
    try:
        return func(*args, **kwargs)
    except WebError:
        raise
    except _CORE_ERRORS as exc:
        raise WebError(_error_text(exc), 400) from exc


@contextlib.contextmanager
def _open(project_path: Path, readonly: bool) -> Iterator[KapProject]:
    project = KapProject(str(project_path), readonly=readonly)
    try:
        yield project
    finally:
        with contextlib.suppress(Exception):
            project.close()


# ---------------------------------------------------------------------------
# undo/redo stack (P2b 4.1)
#
# Простой стек команд в памяти процесса.  Для отката каждой операции
# сохраняются строки затронутых таблиц: полные (INSERT OR REPLACE) или
# только изменяемые колонки (UPDATE).  В .kap стек не пишется.
# ---------------------------------------------------------------------------

UNDO_LIMIT = 20

#: Таблицы уровня фразы, которые чистит ``KapProject._purge_phrases``.
_PHRASE_TABLES: tuple[tuple[str, str], ...] = (
    ("SprUrls", "id_phrase"),
    ("ResTable", "PhraseID"),
    ("PhrasesWordstat", "Id"),
    ("PhrasesWordstat", "ParentId"),
    ("PhraseYandexIds", "PhraseId"),
    ("RelevantURL", "PhraseId"),
    ("Positions", "PhraseId"),
    ("ParValueImp", "ID"),
    ("Phrases", "Id"),
)


@dataclasses.dataclass
class _UndoStep:
    """Снимок before/after одной таблицы."""

    table: str
    key: str
    before: list[dict[str, Any]]
    after: list[dict[str, Any]]
    columns: tuple[str, ...] | None = None


@dataclasses.dataclass
class _UndoAction:
    """Одна отменяемая операция: вид, подпись и снимки таблиц."""

    kind: str
    label: str
    steps: list[_UndoStep] = dataclasses.field(default_factory=list)
    _pending: list[tuple[str, str, str, tuple[Any, ...], tuple[str, ...] | None, list]] = (
        dataclasses.field(default_factory=list)
    )

    def capture(
        self,
        conn: sqlite3.Connection,
        table: str,
        where: str = "1 = 1",
        params: Sequence[Any] = (),
        *,
        key: str = "id",
        columns: Sequence[str] | None = None,
    ) -> None:
        cols = tuple(columns) if columns else None
        query_cols = cols
        if cols is not None and key not in cols:
            query_cols = (key, *cols)
        before = _snapshot_rows(conn, table, where, params, query_cols)
        self._pending.append((table, key, where, tuple(params), cols, before))

    def finish(self, conn: sqlite3.Connection) -> None:
        for table, key, where, params, cols, before in self._pending:
            query_cols = cols
            if cols is not None and key not in cols:
                query_cols = (key, *cols)
            after = _snapshot_rows(conn, table, where, params, query_cols)
            if cols is not None:
                # Для колоночных снимков храним только реально изменённые строки.
                before_map = {row[key]: row for row in before}
                after_map = {row[key]: row for row in after}
                changed = [
                    item
                    for item in before_map
                    if before_map[item] != after_map.get(item)
                ]
                before = [before_map[item] for item in changed]
                after = [after_map[item] for item in changed if item in after_map]
            self.steps.append(_UndoStep(table, key, before, after, cols))
        self._pending.clear()


def _snapshot_rows(
    conn: sqlite3.Connection,
    table: str,
    where: str,
    params: Sequence[Any],
    columns: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    selected = ", ".join(columns) if columns else "*"
    cursor = conn.execute(f"SELECT {selected} FROM {table} WHERE {where}", tuple(params))
    names = [str(item[0]) for item in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone() is not None


def _group_subtree_ids(conn: sqlite3.Connection, tab: str, group_id: int) -> list[int]:
    if tab == "results":
        sql = (
            "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT r.id FROM ResTable r "
            "JOIN sub ON r.parentID = sub.id WHERE r.isGroup = 1) SELECT id FROM sub"
        )
    else:
        sql = (
            "WITH RECURSIVE sub(id) AS (SELECT ? UNION SELECT c.Id FROM Clusters c "
            "JOIN sub ON c.ParentID = sub.id) SELECT id FROM sub"
        )
    return [int(row[0]) for row in conn.execute(sql, (int(group_id),))]


def _apply_undo_action(
    conn: sqlite3.Connection, action: _UndoAction, *, undo: bool
) -> None:
    """Восстановить before (undo) или after (redo) по снимкам действия."""
    steps = list(reversed(action.steps)) if undo else action.steps
    for step in steps:
        rows = step.before if undo else step.after
        keys = sorted(
            {
                row[step.key]
                for row in (*step.before, *step.after)
                if step.key in row
            }
        )
        if step.columns is None:
            for start in range(0, len(keys), 500):
                chunk = keys[start : start + 500]
                marks = ",".join("?" for _ in chunk)
                conn.execute(
                    f"DELETE FROM {step.table} WHERE {step.key} IN ({marks})", chunk
                )
            for row in rows:
                names = list(row)
                marks = ",".join("?" for _ in names)
                conn.execute(
                    f"INSERT OR REPLACE INTO {step.table} "
                    f"({', '.join(names)}) VALUES ({marks})",
                    [row[name] for name in names],
                )
        else:
            sets = ", ".join(f"{name} = ?" for name in step.columns)
            for row in rows:
                conn.execute(
                    f"UPDATE {step.table} SET {sets} WHERE {step.key} = ?",
                    [row.get(name) for name in step.columns] + [row[step.key]],
                )


class _UndoStack:
    """Стек undo/redo с ограничением глубины."""

    def __init__(self, limit: int = UNDO_LIMIT) -> None:
        self.limit = max(1, int(limit))
        self._undo: list[_UndoAction] = []
        self._redo: list[_UndoAction] = []
        self._lock = threading.Lock()

    def push(self, action: _UndoAction) -> None:
        if not action.steps:
            return
        with self._lock:
            self._undo.append(action)
            if len(self._undo) > self.limit:
                del self._undo[: len(self._undo) - self.limit]
            self._redo.clear()

    def pop_undo(self) -> _UndoAction | None:
        with self._lock:
            if not self._undo:
                return None
            action = self._undo.pop()
            self._redo.append(action)
            return action

    def pop_redo(self) -> _UndoAction | None:
        with self._lock:
            if not self._redo:
                return None
            action = self._redo.pop()
            self._undo.append(action)
            return action

    def restore_undo(self, action: _UndoAction) -> None:
        with self._lock:
            if self._redo and self._redo[-1] is action:
                self._redo.pop()
            self._undo.append(action)

    def restore_redo(self, action: _UndoAction) -> None:
        with self._lock:
            if self._undo and self._undo[-1] is action:
                self._undo.pop()
            self._redo.append(action)

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {"undo": len(self._undo), "redo": len(self._redo)}


def _capture_phrase_bundle(
    action: _UndoAction, conn: sqlite3.Connection, phrase_ids: Iterable[int]
) -> None:
    """Снимки фразы и всех таблиц, которые чистит ``_purge_phrases``."""
    ids = sorted({int(value) for value in phrase_ids if int(value or 0) > 0})
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    for table, column in _PHRASE_TABLES:
        if not _table_exists(conn, table):
            continue
        key = "id" if table == "ResTable" else column
        action.capture(conn, table, f"{column} IN ({marks})", ids, key=key)


def _push_undo(request: Request, action: _UndoAction) -> None:
    request.app.state.undo_stack.push(action)


# ---------------------------------------------------------------------------
# tolerant model access
#
# docs/architecture.md fixes the KapProject method signatures but not the
# attribute names of Group/Phrase/ProjectInfo.  The helpers below accept the
# plausible spellings so the UI keeps working across core revisions.
# ---------------------------------------------------------------------------

_MISSING = object()

_GROUP_ID_FIELDS = ("id", "group_id", "groupid", "Id", "ID", "rowid")
_GROUP_NAME_FIELDS = ("name", "title", "Name", "group_name", "label")
_GROUP_PARENT_FIELDS = (
    "parent_id",
    "parentid",
    "parentID",
    "parent",
    "parent_group_id",
    "ParentID",
)
_GROUP_COUNT_FIELDS = (
    "phrase_count",
    "phrases_count",
    "count",
    "phrases",
    "size",
    "total",
)
_GROUP_CHILDREN_FIELDS = ("children", "subgroups", "items", "nodes", "childs")
_GROUP_TAB_FIELDS = ("tab", "tab_name", "table", "kind")

_PHRASE_ROW_FIELDS = ("row_id", "id", "phrase_row_id", "Id", "ID", "rowid")
_PHRASE_TEXT_FIELDS = ("text", "phrase", "Phrase", "value", "name")
_PHRASE_GROUP_FIELDS = ("group_id", "cluster_id", "parent_id", "group", "GroupID")
_PHRASE_FREQ_FIELDS = ("volume", "frequency", "freq", "wordstat", "weight", "count")
_PHRASE_URL_FIELDS = ("url", "target_url", "Url", "URL", "site")

_LABELS = {
    "path": "Путь",
    "file": "Файл",
    "name": "Название",
    "size": "Размер",
    "size_bytes": "Размер, байт",
    "created": "Создан",
    "modified": "Изменён",
    "version": "Версия",
    "schema_version": "Версия схемы",
    "tables": "Таблицы",
    "groups": "Группы",
    "group_count": "Группы",
    "phrases": "Фразы",
    "phrase_count": "Фразы",
    "clusters": "Кластеры",
    "cluster_count": "Кластеры",
    "results": "Результаты",
    "total": "Всего",
    "tabs": "Вкладки",
    "readonly": "Только чтение",
    "ok": "Состояние",
    "valid": "Состояние",
    "healthy": "Состояние",
    "integrity_check": "integrity_check",
    "foreign_key_check": "foreign_key_check",
    "errors": "Ошибки",
    "problems": "Проблемы",
    "issues": "Проблемы",
    "failures": "Ошибки",
    "warnings": "Предупреждения",
    "checks": "Проверки",
    "dangling_parents": "Осиротевшие группы",
    "empty_groups": "Пустые группы",
    "counts": "Счётчики",
    "language": "Язык",
    "languages": "Языки",
}


def _get(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        value = getattr(obj, name, _MISSING)
        if value is not _MISSING:
            return value
    return default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _as_mapping(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, Mapping):
        return dict(obj)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        with contextlib.suppress(Exception):
            return dataclasses.asdict(obj)
    data = getattr(obj, "__dict__", None)
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if not k.startswith("_")}
    return {}


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "да" if value else "нет"
    if value is None:
        return "—"
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        return ", ".join(f"{k}={_fmt(v)}" for k, v in value.items()) or "—"
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_fmt(item) for item in list(value)[:10]]
        if len(value) > 10:
            items.append(f"… (+{len(value) - 10})")
        return "; ".join(items) if items else "—"
    text = str(value)
    return text if len(text) <= 240 else text[:237] + "…"


def _fmt_number(value: Any) -> str:
    number = _as_int(value, -1)
    if number < 0:
        return _fmt(value)
    return f"{number:,}".replace(",", "\u2009")


def _rows(data: Mapping[str, Any]) -> list[dict[str, str]]:
    rows = []
    for key, value in data.items():
        if key.startswith("_"):
            continue
        rows.append({"key": str(key), "label": _LABELS.get(str(key), str(key)), "value": _fmt(value)})
    return rows


def _group_view(group: Any, parent_id: int | None = None, tab: str = "results") -> dict[str, Any]:
    declared_parent = _get(group, *_GROUP_PARENT_FIELDS, default=None)
    if declared_parent is None:
        resolved_parent = parent_id or 0
    else:
        resolved_parent = _as_int(declared_parent, 0)
    return {
        "id": _as_int(_get(group, *_GROUP_ID_FIELDS, default=0)),
        "name": _as_str(_get(group, *_GROUP_NAME_FIELDS, default="")),
        "parent_id": resolved_parent,
        "count": _as_int(_get(group, *_GROUP_COUNT_FIELDS, default=0)),
        "child_count": _as_int(
            _get(group, "child_count", "children_count", default=0)
        ),
        "sort_order": _as_int(_get(group, "sort_order", "SortOrder", "order", default=0)),
        "tab": _as_str(_get(group, *_GROUP_TAB_FIELDS, default=tab), tab),
        "language": _as_str(_get(group, "language", "lang", default="")),
        "children": [],
    }


def _flatten_tree(
    items: Iterable[Any] | None,
    tab: str,
    parent_id: int = 0,
    seen: set[int] | None = None,
    depth: int = 0,
) -> list[dict[str, Any]]:
    """Flatten a (possibly nested) tree into a list of group views."""
    if not items or depth > MAX_TREE_DEPTH:
        return []
    if seen is None:
        seen = set()
    result: list[dict[str, Any]] = []
    for item in items:
        view = _group_view(item, parent_id, tab)
        if view["id"]:
            if view["id"] in seen:
                continue
            seen.add(view["id"])
        result.append(view)
        children = _get(item, *_GROUP_CHILDREN_FIELDS, default=None)
        if children:
            result.extend(_flatten_tree(children, tab, view["id"], seen, depth + 1))
    return result


def _assemble(nodes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rebuild the parent/child structure from ``parent_id`` links."""
    by_id = {node["id"]: node for node in nodes if node["id"]}
    children: dict[int, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for node in nodes:
        parent = node["parent_id"]
        if parent and parent in by_id and parent != node["id"]:
            children.setdefault(parent, []).append(node)
        else:
            roots.append(node)
    for node in nodes:
        node["children"] = children.get(node["id"], [])
        node["total"] = node.get("count", 0)

    def add_totals(node: dict[str, Any]) -> int:
        total = node.get("count", 0)
        for child in node.get("children") or []:
            total += add_totals(child)
        node["total"] = total
        return total

    for root in roots:
        add_totals(root)
    return roots


def _tree(project: KapProject, tab: str) -> list[dict[str, Any]]:
    """Return the assembled group tree for ``tab`` using only public methods."""
    items: Any = None
    with contextlib.suppress(Exception):
        items = project.tree(tab)
    if not items:
        with contextlib.suppress(Exception):
            items = project.groups(None, tab)
    return _assemble(_flatten_tree(items, tab))


def _check_sort(sort: str) -> str:
    """Validate a SET-18 sort scope; an empty value keeps the stored order."""
    value = (sort or "").strip()
    if value and value not in SORT_KEYS:
        raise WebError(f"Неизвестная сортировка: {value}", 400)
    return value


def _node_order(node: Mapping[str, Any], sort: str) -> tuple[Any, ...]:
    name = _as_str(node.get("name")).casefold()
    if sort == "count":
        return (-_as_int(node.get("count")), name, _as_int(node.get("id")))
    if sort == "sort_order":
        return (_as_int(node.get("sort_order")), _as_int(node.get("id")))
    return (name, _as_int(node.get("id")))


def _sort_nodes(nodes: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    """Sort group lists at every level (web-layer only, SET-18)."""
    for node in nodes:
        node["children"] = _sort_nodes(node.get("children") or [], sort)
    return sorted(nodes, key=lambda node: _node_order(node, sort))


def _sort_phrases(phrases: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    """Sort the phrases of one page; ``sort_order`` is the stored default."""
    # ponytail: sorting is page-local because KapProject.phrases() only takes
    # limit/offset. Ceiling: a globally sorted page needs an order_by argument.
    if sort == "name":
        return sorted(phrases, key=lambda item: (item["text"].casefold(), item["id"]))
    if sort == "count":
        return sorted(
            phrases,
            key=lambda item: (
                -_as_int(item.get("frequency"), 0),
                item["text"].casefold(),
                item["id"],
            ),
        )
    return phrases


# ---------------------------------------------------------------------------
# workspace scope: tabs, visible working set, columns
#
# The original left pane is the *unassigned working set*: only
# ``Phrases.Visible = 1`` rows, grouped by ``Phrases.Cluster``.  The right pane
# is the site structure in ``ResTable``.  Every workspace read is scoped to one
# row of the ``Tabs`` table through ``Phrases.idTab`` / ``ResTable.idTab``, so
# a tab created with ``+`` starts empty exactly like the oracle.
# ---------------------------------------------------------------------------

TAB_TYPES = {"clusters": 0, "results": 1}

#: Columns the workspace can render, in the order of ``ColumnsSettings``.
#: ``Phrase`` and the aggregate ``Sum`` are fixed and not offered by the
#: column manager, matching the reference dialog.
COLUMN_KEYS = (
    "CountItems",
    "GeoMatchesYandex",
    "GeoMatchesGoogle",
    "CntMainPage",
    "RelevantPage",
    "Comment",
    "P_N1",
    "P_N2",
    "P_S1",
    "P_N3",
    "P_N4",
    "P_S2",
    "P_S3",
    "P_S4",
    "P_S5",
)
COLUMN_LABELS = {
    "CountItems": "кол-во",
    "GeoMatchesYandex": "Я - Geo",
    "GeoMatchesGoogle": "G - Geo",
    "CntMainPage": "Гл-х Страниц Яндекс",
    "RelevantPage": "Релевантная страница",
    "Comment": "URL",
    "P_N1": "Min search volume",
    "P_N2": "Max search volume",
    "P_S1": "Competition",
    "P_N3": "Competition index",
    "P_N4": "CPC",
    "P_S2": "Market",
    "P_S3": "Language",
    "P_S4": "Vertical",
    "P_S5": "URL",
}
DEFAULT_COLUMNS = ("CountItems", "P_N1", "P_S3", "P_S4")
PALETTE_SIZE = 8


def _position_column_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Rows of ``PositionColumnsSettings`` as plain dictionaries."""
    if not db.table_exists(conn, "PositionColumnsSettings"):
        return []
    try:
        rows = conn.execute(
            "SELECT NameIn, ParsingType, URL, Subdomain, TOP, GoogleDomain, "
            "RegionId, Language, Device FROM PositionColumnsSettings ORDER BY NameIn"
        ).fetchall()
    except sqlite3.Error:
        return []
    return [dict(row) for row in rows]


def _position_column_label(row: Mapping[str, Any]) -> str:
    """The oracle's compact profile caption shown in the column manager."""
    parsing = int(row.get("ParsingType") or 0)
    engine = {0: "Google", 1: "Yandex", 2: "Yandex XML"}.get(parsing, "Google")
    provider = "Yandex XML" if parsing == 2 else "XMLRiver.com"
    domain = str(row.get("GoogleDomain") or "").lstrip(".")
    domain_label = f"*.{domain}" if domain else ""
    device = {0: "desktop", 1: "tablet", 2: "mobile"}.get(
        int(row.get("Device") or 0), ""
    )
    return (
        f"{engine}({row.get('URL') or ''}, {provider}, "
        f"TOP {int(row.get('TOP') or 0)}, {domain_label}, , "
        f"{int(row.get('RegionId') or 0)}, {device})"
    )


def _managed_column_keys(conn: sqlite3.Connection) -> list[str]:
    """Fixed catalogue plus every configured position column."""
    keys = list(COLUMN_KEYS)
    for row in _position_column_rows(conn):
        name = str(row.get("NameIn") or "")
        if name and name not in keys:
            keys.append(name)
    return keys


def _next_position_column_name(conn: sqlite3.Connection) -> str:
    used = {str(row.get("NameIn") or "") for row in _position_column_rows(conn)}
    index = 1
    while f"CPS_{index}" in used:
        index += 1
    return f"CPS_{index}"

#: Group operations offered by the per-column Σ dialog of the reference
#: (``frmColumnGroupOperations``: Сумма / Среднее / Минимум / Максимум).
#: The value is stored in ``ColumnsSettings.GrOper``; ``""`` means "no
#: aggregate", which is also the reference default.
COLUMN_OPERATIONS = {
    "sum": "SUM",
    "avg": "AVG",
    "min": "MIN",
    "max": "MAX",
}


def _decrypt(value: Any) -> str:
    try:
        return crypto.decrypt_cached(str(value or ""))
    except Exception:  # pragma: no cover - defensive, decrypt is total in practice
        return str(value or "")


#: Операторы панельного фильтра (совпадают с режимами UI).
FILTER_OPS = ("contains", "not-contains", "equals")


def _text_filter(
    needle: str, op: str = "contains", words: int = 0
) -> Any:
    """Собрать предикат панельного фильтра по тексту фразы.

    Тексты в ``.kap`` зашифрованы, поэтому LIKE по шифротексту невозможен:
    строки читаются SQL-выборкой и расшифровываются, как в
    ``CleaningTools.find_rows``.  ``None`` — фильтр не активен.
    """
    text = str(needle or "").strip().casefold()
    minimum = max(0, int(words or 0))
    if not text and not minimum:
        return None
    mode = op if op in FILTER_OPS else "contains"

    def match(candidate: str) -> bool:
        haystack = str(candidate or "").casefold()
        ok = True
        if text:
            if mode == "not-contains":
                ok = text not in haystack
            elif mode == "equals":
                ok = haystack.strip() == text
            else:
                ok = text in haystack
        if ok and minimum:
            ok = len(str(candidate or "").split()) >= minimum
        return ok

    return match


def _workspace_filter_counts(
    project: KapProject,
    tab: str,
    tab_id: int | None,
    include_hidden: bool,
    match: Any,
) -> dict[int, int]:
    """Число совпавших фраз по группам для серверного фильтра дерева."""
    conn = project.connection
    counts: dict[int, int] = {}
    if tab == "clusters":
        scope, params = _tab_sql("p", tab_id)
        visible_sql = "" if include_hidden else " AND p.Visible = 1"
        rows = conn.execute(
            "SELECT p.Phrase, p.Cluster FROM Phrases p WHERE 1 = 1"
            + visible_sql
            + scope,
            params,
        )
        for row in rows:
            if match(_decrypt(row[0])):
                cluster = int(row[1] or 0)
                group = -1 if cluster == 0 else cluster
                counts[group] = counts.get(group, 0) + 1
    else:
        scope, params = _tab_sql("r", tab_id)
        disabled_sql = "" if include_hidden else " AND r.Disabled = 0"
        rows = conn.execute(
            "SELECT COALESCE(NULLIF(r.Phrase, ''), p.Phrase) AS Phrase, r.parentID "
            "FROM ResTable r LEFT JOIN Phrases p ON p.Id = r.PhraseID "
            "WHERE r.isGroup = 0" + disabled_sql + scope,
            params,
        )
        for row in rows:
            if match(_decrypt(row[0])):
                group = int(row[1] or 0)
                counts[group] = counts.get(group, 0) + 1
    return counts


def _filter_tree_nodes(
    nodes: dict[int, dict[str, Any]],
    counts: Mapping[int, int],
    match: Any,
    match_groups: bool,
) -> dict[int, dict[str, Any]]:
    """Оставить группы с совпавшими фразами и их предков.

    ``count`` заменяется числом совпадений; группа, совпавшая только по
    названию, остаётся с нулём (как в клиентском ``filterNodes``).
    """
    children: dict[int, list[int]] = {}
    for node_id, node in nodes.items():
        parent = int(node.get("parent_id") or 0)
        if parent != node_id:
            children.setdefault(parent, []).append(node_id)
    memo: dict[int, bool] = {}
    busy: set[int] = set()

    def walk(node_id: int) -> bool:
        if node_id in memo:
            return memo[node_id]
        if node_id in busy:
            return False
        busy.add(node_id)
        node = nodes[node_id]
        own = int(counts.get(node_id, 0))
        name_hit = bool(match_groups and match(node.get("name") or ""))
        node["count"] = own
        node["total"] = own
        descendants = [
            child
            for child in children.get(node_id, [])
            if child in nodes and walk(child)
        ]
        busy.discard(node_id)
        memo[node_id] = bool(own or name_hit or descendants)
        return memo[node_id]

    kept = {node_id for node_id in nodes if walk(node_id)}
    return {node_id: nodes[node_id] for node_id in kept}


def _form_text(value: str) -> str:
    """Normalize a form field that may arrive as cp1251-as-latin-1 text.

    The oracle differential run stored ``Èìïîðò ïîçèöèé`` in a column name:
    the client sent cp1251 bytes and multipart decoded them as latin-1.  When
    the round trip produces Cyrillic and the original has none, keep the
    repaired text; otherwise return the input unchanged.
    """
    text = str(value or "").strip()
    if not text:
        return text
    try:
        repaired = text.encode("latin-1").decode("cp1251")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text

    def cyrillic(candidate: str) -> bool:
        return any(
            "а" <= char.lower() <= "я" or char.lower() == "ё" for char in candidate
        )

    return repaired if cyrillic(repaired) and not cyrillic(text) else text


def _parse_cutoff(value: str) -> datetime.date:
    raw = _form_text(value)
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    raise WebError("Дата должна быть в формате ГГГГ-ММ-ДД", 400)


# ---------------------------------------------------------------------------
# import file helpers (T-04/T-08/T-09/T-10/T-11)
# ---------------------------------------------------------------------------


def _import_encoding(value: str) -> str:
    """Форма -> кодек для CSV/TXT (оракул спрашивает UTF-8/Win-1251)."""
    text = str(value or "").strip().casefold()
    if text in ("cp1251", "win-1251", "windows-1251", "1251"):
        return "cp1251"
    if text in ("utf-16", "utf16", "unicode"):
        return "utf-16"
    return "utf-8-sig"


def _import_delimiter(value: str) -> str | None:
    """Форма -> разделитель CSV; пусто/``auto`` включает sniff."""
    text = str(value or "").strip()
    if not text or text.casefold() == "auto":
        return None
    if text in ("\\t", "tab", "\\x09"):
        return "\t"
    return text[0]


def _resolve_project_path(base: Path, raw: str) -> Path:
    """Путь из формы: абсолютный или относительный от папки проекта."""
    text = str(raw or "").strip().strip('"')
    if not text:
        raise WebError("Укажите путь к файлу", 400)
    target = Path(text).expanduser()
    if not target.is_absolute():
        target = base / target
    return target.resolve()


def _import_target(value: str) -> str:
    """``left``/``right`` из формы (принимает русские подписи)."""
    text = str(value or "").strip().casefold()
    if not text or text in ("left", "clusters", "cluster", "левая", "лево"):
        return "left"
    if text in ("right", "results", "restable", "правая", "право"):
        return "right"
    raise WebError("Неизвестная цель импорта: ожидается левая или правая вкладка", 400)


def _parameter_columns(project: KapProject) -> list[dict[str, Any]]:
    """Список параметрических колонок проекта (без столбцов позиций)."""
    try:
        rows = project.connection.execute(
            "SELECT ParamName, ParamType, NameIn, ParamNameNew, Visible, Position, "
            "ColumnType FROM ColumnsSettings ORDER BY Position, NameIn"
        ).fetchall()
    except sqlite3.Error:
        return []
    result: list[dict[str, Any]] = []
    for row in rows:
        try:
            column_type = int(row[6])
        except (TypeError, ValueError):
            column_type = 0
        if column_type == 3:
            continue
        result.append(
            {
                "name": str(row[2] or ""),
                "label": str(row[0] or ""),
                "type": str(row[1] or ""),
                "visible": bool(row[4]),
                "position": int(row[5] or 0),
            }
        )
    return result


async def _save_upload(
    upload: UploadFile | None, prefix: str, allowed: Sequence[str]
) -> Path:
    """Сохранить upload во временный файл; проверка расширения."""
    suffix = Path(upload.filename or "").suffix.lower() if upload else ""
    if suffix not in allowed:
        raise WebError("Неподдерживаемый формат файла", 400)
    fd, name = tempfile.mkstemp(prefix=prefix, suffix=suffix)
    os.close(fd)
    target = Path(name)
    target.write_bytes(await upload.read())
    return target


@contextlib.asynccontextmanager
async def _import_source(
    base: Path,
    upload: UploadFile | None,
    raw_path: str,
    *,
    prefix: str,
    allowed: Sequence[str],
):
    """Принять либо upload, либо путь с диска и вернуть читаемый файл.

    Временный файл удаляется на выходе; путь пользователя не трогаем.
    """
    if upload is not None and (upload.filename or "").strip():
        temp = await _save_upload(upload, prefix, allowed)
        try:
            yield temp
        finally:
            with contextlib.suppress(OSError):
                temp.unlink()
        return
    target = _resolve_project_path(base, raw_path)
    if not target.is_file():
        raise WebError(f"Файл не найден: {target}", 400)
    if target.suffix.lower() not in allowed:
        raise WebError("Неподдерживаемый формат файла", 400)
    yield target


def _tab_rows(conn: sqlite3.Connection, pane: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT id, Name, TypeTab, Position, Disabled FROM Tabs"
    params: list[Any] = []
    if pane:
        sql += " WHERE TypeTab = ?"
        params.append(TAB_TYPES[pane])
    sql += " ORDER BY Position, id"
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    return [
        {
            "id": int(row[0]),
            "name": str(row[1] or ""),
            "type": int(row[2]),
            "position": int(row[3] or 0),
            "disabled": bool(row[4]),
        }
        for row in rows
    ]


def _resolve_tab_id(conn: sqlite3.Connection, pane: str, tab_id: int | None) -> int | None:
    """Return the active tab id of ``pane``; ``None`` means "no tab filter"."""
    rows = [row for row in _tab_rows(conn, pane) if not row["disabled"]]
    if tab_id is not None:
        for row in rows:
            if row["id"] == int(tab_id):
                return int(tab_id)
    return int(rows[0]["id"]) if rows else None


def _tab_sql(alias: str, tab_id: int | None) -> tuple[str, list[Any]]:
    if tab_id is None:
        return "", []
    return f" AND {alias}.idTab = ?", [int(tab_id)]


#: Наборы символов перебора подсказок (п.3 аудита).
_TIPS_ALPHABETS: dict[str, str] = {
    "digits": "0123456789",
    "latin": "abcdefghijklmnopqrstuvwxyz",
    "cyrillic": "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
}

#: Порядок вариантов перебора в выдаче — как в окне «Общие».
_TIPS_POSITIONS: tuple[str, ...] = (
    "space_end",
    "no_space_end",
    "start_space",
    "start_nospace",
)


def _tips_variants(
    phrase: str,
    positions: Iterable[str] = (),
    alphabets: Iterable[str] = (),
    custom: str = "",
    depth: int = 1,
) -> list[str]:
    """Чистая генерация вариантов перебора подсказок (3.2).

    Четыре позиции оракула: ``space_end`` / ``no_space_end`` — токен после
    фразы с пробелом / слитно; ``start_space`` / ``start_nospace`` — перед
    фразой. Наборы: цифры, латиница, кириллица и свой набор; ``depth`` —
    длина токена (1 — один символ, 2 — пара и т.д.). Без позиций или
    наборов остаётся сама фраза.
    """
    text = str(phrase).strip()
    if not text:
        return []
    position_set = set(positions or ())
    alphabet_set = set(alphabets or ())
    chars: list[str] = []
    for name in ("digits", "latin", "cyrillic"):
        if name in alphabet_set:
            chars.extend(_TIPS_ALPHABETS[name])
    if "custom" in alphabet_set:
        chars.extend(ch for ch in str(custom or "") if not ch.isspace())
    chars = list(dict.fromkeys(chars))
    if not chars or not position_set:
        return [text]
    step = max(1, min(int(depth or 1), 3))
    tokens = ["".join(item) for item in itertools.product(chars, repeat=step)]
    result = [text]
    for position in _TIPS_POSITIONS:
        if position not in position_set:
            continue
        for token in tokens:
            if position == "start_space":
                result.append(f"{token} {text}")
            elif position == "start_nospace":
                result.append(f"{token}{text}")
            elif position == "space_end":
                result.append(f"{text} {token}")
            elif position == "no_space_end":
                result.append(f"{text}{token}")
    return list(dict.fromkeys(result))


def _collect_scope_ids(
    conn: sqlite3.Connection,
    scope: str,
    tab: str,
    tab_id: int | None,
    group_id: int = 0,
    group_ids: Mapping[str, Sequence[int]] | None = None,
) -> list[int]:
    """Return the phrase ids of a collection scope.

    ``selected`` is handled by the caller; ``pane`` means the given ``tab``,
    while ``left``/``right``/``both`` map to the clusters and results panes
    (or their union), mirroring the oracle's left/right/both collection
    dialog.  ``group_id`` restricts ``results`` to one right-pane group and
    ``clusters`` to one cluster.

    ``group_ids`` is the «Где собирать?» mark set: maps ``"clusters"`` /
    ``"results"`` to marked group ids.  Every phrase of the group subtrees is
    returned (recursive walk), not just the direct children.
    """
    marked = {
        str(key): [int(item) for item in values]
        for key, values in (group_ids or {}).items()
        if values
    }
    value = str(scope or "pane").strip().lower()
    if value in ("selected", ""):
        return []
    if value == "pane":
        panes = [tab if tab in TABS else "clusters"]
    elif value in ("left", "clusters"):
        panes = ["clusters"]
    elif value in ("right", "results"):
        panes = ["results"]
    elif value == "both":
        panes = ["clusters", "results"]
    else:
        raise WebError(f"Неизвестная область сбора: {scope}", 400)
    ids: list[int] = []
    seen: set[int] = set()
    for pane in panes:
        resolved = _resolve_tab_id(conn, pane, tab_id if pane == tab else None)
        pane_marks = marked.get(pane) or []
        if pane == "clusters":
            suffix, params = _tab_sql("p", resolved)
            if pane_marks:
                marks = ",".join("?" * len(pane_marks))
                sql = (
                    "WITH RECURSIVE sub(id) AS ("
                    f"SELECT Id FROM Clusters WHERE Id IN ({marks}) "
                    "UNION SELECT c.Id FROM Clusters c JOIN sub ON c.ParentID = sub.id"
                    ") SELECT p.Id FROM Phrases p WHERE p.Visible = 1"
                    + suffix
                    + " AND p.Cluster IN (SELECT id FROM sub)"
                )
                params = [*pane_marks, *params]
            else:
                sql = "SELECT p.Id FROM Phrases p WHERE p.Visible = 1" + suffix
                if group_id > 0:
                    sql += " AND p.Cluster = ?"
                    params = [*params, int(group_id)]
            sql += " ORDER BY p.SortOrder, p.Id"
        else:
            suffix, params = _tab_sql("r", resolved)
            if pane_marks:
                marks = ",".join("?" * len(pane_marks))
                sql = (
                    "WITH RECURSIVE sub(id) AS ("
                    f"SELECT id FROM ResTable WHERE isGroup = 1 AND id IN ({marks}) "
                    "UNION SELECT r.id FROM ResTable r JOIN sub ON r.parentID = sub.id "
                    "WHERE r.isGroup = 1"
                    ") SELECT r.PhraseID FROM ResTable r WHERE r.isGroup = 0 "
                    "AND r.Disabled = 0" + suffix +
                    " AND r.parentID IN (SELECT id FROM sub)"
                )
                params = [*pane_marks, *params]
            else:
                sql = (
                    "SELECT r.PhraseID FROM ResTable r WHERE r.isGroup = 0 "
                    "AND r.Disabled = 0" + suffix
                )
                if group_id > 0:
                    sql += " AND r.parentID = ?"
                    params = [*params, int(group_id)]
            sql += " ORDER BY r.SortOrder, r.id"
        for row in conn.execute(sql, params):
            phrase_id = int(row[0] or 0)
            if phrase_id and phrase_id not in seen:
                seen.add(phrase_id)
                ids.append(phrase_id)
    return ids


def _workspace_cluster_tree(
    project: KapProject,
    tab_id: int | None = None,
    include_hidden: bool = False,
    filter_counts: Mapping[int, int] | None = None,
    filter_match: Any = None,
    match_groups: bool = True,
) -> list[dict[str, Any]]:
    """Return the cluster tree of the visible working set.

    Only ``Phrases.Visible = 1`` phrases are counted.  Clusters with
    ``Clusters.Visible = 0`` are omitted unless ``include_hidden`` is set; the
    ``-1`` "НЕ СГРУППИРОВАНО" bucket is always kept.
    """
    conn = project.connection
    phrase_scope, phrase_params = _tab_sql("ph", tab_id)
    cluster_scope, cluster_params = _tab_sql("c", tab_id)
    visible_sql = "" if include_hidden else " AND (c.Visible = 1 OR c.Id = -1)"
    sql = (
        "SELECT c.Id, c.ParentID, c.Name, c.Visible, c.StrongClustering, c.SortOrder, "
        "c.BackColor, COALESCE(p.cnt, 0), COALESCE(p.vol, 0), COALESCE(p.mn, 0) "
        "FROM Clusters c LEFT JOIN ("
        "SELECT CASE WHEN ph.Cluster = 0 THEN -1 ELSE ph.Cluster END AS cid, "
        "count(*) AS cnt, COALESCE(SUM(v.P_N1), 0) AS vol, "
        "COALESCE(MIN(v.P_N1), 0) AS mn FROM Phrases ph "
        "LEFT JOIN ParValueImp v ON v.ID = ph.Id "
        "WHERE ph.Visible = 1" + phrase_scope + " GROUP BY cid"
        ") p ON p.cid = c.Id WHERE 1 = 1" + cluster_scope + visible_sql
    )
    rows = conn.execute(sql, list(phrase_params) + list(cluster_params)).fetchall()
    nodes: dict[int, dict[str, Any]] = {}
    for row in rows:
        nodes[int(row[0])] = {
            "id": int(row[0]),
            "name": _decrypt(row[2]),
            "parent_id": int(row[1] or 0),
            "count": int(row[7] or 0),
            "total": int(row[7] or 0),
            "volume": float(row[8] or 0),
            "min_volume": float(row[9] or 0),
            "sort_order": int(row[5] or 0),
            "strength": int(row[4] or 0),
            "visible": bool(row[3]),
            "back_color": int(row[6] if row[6] is not None else -1),
            "language": "",
            "vertical": "",
            "children": [],
        }
    _attach_child_counts(nodes)
    if filter_counts is not None:
        nodes = _filter_tree_nodes(nodes, filter_counts, filter_match, match_groups)
    return _assemble_workspace(nodes)


def _workspace_result_tree(
    project: KapProject,
    tab_id: int | None = None,
    include_hidden: bool = False,
    filter_counts: Mapping[int, int] | None = None,
    filter_match: Any = None,
    match_groups: bool = True,
) -> list[dict[str, Any]]:
    """Return the right-pane group tree of one results tab.

    ``ResTable.Disabled = 1`` is the right-pane eye state: disabled rows are
    omitted unless ``include_hidden`` is set, and a disabled group hides its
    whole subtree.
    """
    conn = project.connection
    group_scope, group_params = _tab_sql("g", tab_id)
    leaf_scope, leaf_params = _tab_sql("r", tab_id)
    if not include_hidden:
        leaf_scope += " AND r.Disabled = 0"
    groups = conn.execute(
        "SELECT g.id, g.parentID, g.NameGroup, g.Phrase, g.SortOrder, g.BackColor, "
        "g.Disabled FROM ResTable g WHERE g.isGroup = 1" + group_scope,
        group_params,
    ).fetchall()
    counts = {
        int(row[0]): (int(row[1] or 0), float(row[2] or 0), float(row[3] or 0))
        for row in conn.execute(
            "SELECT r.parentID, count(*), COALESCE(SUM(v.P_N1), 0), "
            "COALESCE(MIN(v.P_N1), 0) FROM ResTable r "
            "LEFT JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0" + leaf_scope + " GROUP BY r.parentID",
            leaf_params,
        )
    }
    nodes: dict[int, dict[str, Any]] = {}
    operations = {
        key: str(meta.get("operation") or "")
        for key, meta in _column_settings(conn).items()
        if str(meta.get("operation") or "") in COLUMN_OPERATIONS
        and int(meta.get("column_type", 0)) == 0
        and meta.get("param_type") == "числовое"
    }
    aggregates = {
        key: _group_aggregates(conn, key, operation, leaf_scope, leaf_params)
        for key, operation in operations.items()
        if key in COLUMN_KEYS
    }
    for row in groups:
        group_id = int(row[0])
        count, volume, min_volume = counts.get(group_id, (0, 0.0, 0.0))
        nodes[group_id] = {
            "id": group_id,
            "name": _decrypt(row[2]) or _decrypt(row[3]),
            "parent_id": int(row[1] or 0),
            "count": count,
            "total": count,
            "volume": volume,
            "min_volume": min_volume,
            "sort_order": int(row[4] or 0),
            "strength": 0,
            "visible": True,
            "disabled": bool(row[6]),
            "back_color": int(row[5] if row[5] is not None else -1),
            "language": "",
            "vertical": "",
            "children": [],
            "agg": {
                key: values[group_id]
                for key, values in aggregates.items()
                if group_id in values
            },
        }
    nodes = _apply_disabled_visibility(nodes, include_hidden)
    _attach_child_counts(nodes)
    if filter_counts is not None:
        nodes = _filter_tree_nodes(nodes, filter_counts, filter_match, match_groups)
    return _assemble_workspace(nodes, operations)


def _apply_disabled_visibility(
    nodes: Mapping[int, dict[str, Any]], include_hidden: bool
) -> dict[int, dict[str, Any]]:
    """Apply ``ResTable.Disabled`` to a group tree.

    Without ``include_hidden`` disabled groups and their subtrees are removed
    (a disabled parent must not promote its children to roots).  With it they
    stay in the tree and are marked ``visible = False`` for the dimmed render.
    """
    children: dict[int, list[int]] = {}
    for node in nodes.values():
        children.setdefault(int(node["parent_id"]), []).append(int(node["id"]))
    roots = [
        node_id
        for node_id, node in nodes.items()
        if int(node["parent_id"]) not in nodes or int(node["parent_id"]) == node_id
    ]
    kept: set[int] = set()
    visited: set[int] = set()

    def walk(node_id: int, blocked: bool) -> None:
        if node_id in visited:
            return
        visited.add(node_id)
        node = nodes[node_id]
        hidden = blocked or bool(node.get("disabled"))
        node["visible"] = not hidden
        if hidden and not include_hidden:
            return
        kept.add(node_id)
        for child_id in children.get(node_id, []):
            if child_id != node_id:
                walk(child_id, hidden)

    for root_id in roots:
        walk(root_id, False)
    if include_hidden:
        return dict(nodes)
    return {node_id: node for node_id, node in nodes.items() if node_id in kept}


def _attach_child_counts(nodes: Mapping[int, dict[str, Any]]) -> None:
    """Store the number of direct child groups on every node.

    The oracle's «кол-во» column prints ``children/phrases`` for a group with
    nested groups and only ``phrases`` for a leaf group.
    """
    counts: dict[int, int] = {}
    for node in nodes.values():
        parent = int(node.get("parent_id") or 0)
        if parent in nodes and parent != int(node.get("id") or 0):
            counts[parent] = counts.get(parent, 0) + 1
    for node in nodes.values():
        node["child_count"] = counts.get(int(node.get("id") or 0), 0)


def _assemble_workspace(
    nodes: Mapping[int, dict[str, Any]],
    operations: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Link workspace nodes by parent id and compute subtree totals."""
    roots: list[dict[str, Any]] = []
    for node in nodes.values():
        parent = nodes.get(int(node["parent_id"]))
        if parent is not None and parent is not node:
            parent["children"].append(node)
        else:
            roots.append(node)

    def total(node: dict[str, Any]) -> int:
        own_count = int(node["count"])
        own_min = float(node["min_volume"]) if own_count else 0.0
        node["total"] = own_count + sum(total(child) for child in node["children"])
        node["volume"] = float(node["volume"]) + sum(
            float(child["volume"]) for child in node["children"]
        )
        candidates = [own_min] if own_count else []
        candidates.extend(
            float(child["min_volume"]) for child in node["children"] if child["total"]
        )
        node["min_volume"] = min(candidates) if candidates else 0.0
        agg = node.get("agg") or {}
        for key, operation in (operations or {}).items():
            parts: list[tuple[float, int]] = []
            if own_count and agg.get(key) is not None:
                parts.append((float(agg[key]), own_count))
            for child in node["children"]:
                value = (child.get("agg") or {}).get(key)
                if value is not None and child["total"]:
                    parts.append((float(value), int(child["total"])))
            combined = _combine_aggregates(parts, operation)
            if combined is not None:
                node.setdefault("agg", {})[key] = combined
        return int(node["total"])

    for root in roots:
        total(root)
        _sort_workspace(root)
    roots.sort(key=lambda node: (int(node["sort_order"]), int(node["id"])))
    return roots


def _sort_workspace(node: dict[str, Any]) -> None:
    node["children"].sort(key=lambda child: (int(child["sort_order"]), int(child["id"])))
    for child in node["children"]:
        _sort_workspace(child)


def _normalize_engine(engine: Any) -> str:
    """Return ``"google"`` or ``"yandex"``; anything else falls back to Google."""
    text = str(engine or "").strip().casefold()
    return "yandex" if text in ("yandex", "яндекс", "ya", "y", "1") else "google"


def _require_engine(engine: Any) -> str:
    """Strict engine parse for collection/clustering (3.4).

    An empty or unknown active engine must fail before any ``SprUrls`` or
    ``Clusters`` write, instead of silently falling back to Google.
    """
    text = str(engine or "").strip().casefold()
    if not text:
        raise WebError("Не выбран активный движок", 400)
    if text in ("yandex", "яндекс", "ya", "y", "1"):
        return "yandex"
    if text in ("google", "гугл", "go", "g", "2"):
        return "google"
    raise WebError(f"Неизвестный движок: {engine}", 400)


def _read_active_engine(conn: sqlite3.Connection) -> str:
    try:
        row = conn.execute(
            "SELECT PropertyValue FROM Properties WHERE PropertyName = ?",
            (ACTIVE_ENGINE_KEY,),
        ).fetchone()
    except sqlite3.Error:
        return "google"
    value = str(row[0] or "").strip() if row else ""
    if value.casefold() in ("google", "yandex"):
        return value.casefold()
    return "google"


def _write_active_engine(conn: sqlite3.Connection, engine: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
        (ACTIVE_ENGINE_KEY, engine),
    )


def _read_collect_preferences(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Read per-engine TOP/region from ``Properties`` (spec 3.6)."""
    names = [
        f"OSS.Collect{suffix}_{field}"
        for suffix in COLLECT_ENGINE_SUFFIX.values()
        for field in ("Top", "Region")
    ]
    try:
        stored = {
            str(row[0]): str(row[1])
            for row in conn.execute(
                "SELECT PropertyName, PropertyValue FROM Properties "
                f"WHERE PropertyName IN ({','.join('?' for _ in names)})",
                names,
            )
        }
    except sqlite3.Error:
        stored = {}
    result: dict[str, dict[str, Any]] = {}
    for engine, suffix in COLLECT_ENGINE_SUFFIX.items():
        top = _as_int(stored.get(f"OSS.Collect{suffix}_Top"), 0)
        region = stored.get(f"OSS.Collect{suffix}_Region", "").strip()
        result[engine] = {
            "top_n": top if top > 0 else COLLECT_DEFAULTS["top_n"],
            "region": region or COLLECT_DEFAULTS["region"],
        }
    return result


def _write_collect_preferences(
    conn: sqlite3.Connection, engine: str, top_n: int, region: str
) -> None:
    suffix = COLLECT_ENGINE_SUFFIX[engine]
    conn.execute(
        "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
        (f"OSS.Collect{suffix}_Top", str(int(top_n))),
    )
    conn.execute(
        "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
        (f"OSS.Collect{suffix}_Region", str(region)),
    )


def _collect_status_set(app: FastAPI, status_id: str, **fields: Any) -> None:
    """Store the processed-phrase counter of a collection run (3.3)."""
    with app.state.collect_status_lock:
        slot = app.state.collect_status.setdefault(str(status_id or ""), {})
        slot.update(fields)


def _collect_status_get(app: FastAPI, status_id: str) -> dict[str, Any]:
    with app.state.collect_status_lock:
        return dict(app.state.collect_status.get(str(status_id or ""), {}))


def _engine_code(engine: Any) -> int:
    """Return the ``SprUrls.SearchSystem`` value for a normalized engine."""
    return 1 if _normalize_engine(engine) == "yandex" else 2


def _workspace_stats(
    project: KapProject,
    tab: str,
    tab_id: int | None = None,
    engine: str = "google",
) -> dict[str, int]:
    """Return the pane and global counters shown in the status bars.

    ``collected`` and ``total_collected`` count phrases that have
    ``SprUrls`` rows for exactly ``engine`` (the oracle's per-engine counter
    ``GetCountPhrasesWithUrlsInTab``); the two engines are never unioned.
    """
    conn = project.connection
    search_system = _engine_code(engine)
    if tab == "clusters":
        scope, params = _tab_sql("p", tab_id)
        phrases = int(
            conn.execute(
                "SELECT count(*) FROM Phrases p WHERE p.Visible = 1" + scope, params
            ).fetchone()[0]
        )
        collected = int(
            conn.execute(
                "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
                "JOIN Phrases p ON p.Id = s.id_phrase "
                "WHERE p.Visible = 1 AND s.SearchSystem = ?" + scope,
                [search_system, *params],
            ).fetchone()[0]
        )
    else:
        scope, params = _tab_sql("r", tab_id)
        phrases = int(
            conn.execute(
                "SELECT count(*) FROM ResTable r WHERE r.isGroup = 0 "
                "AND r.Disabled = 0" + scope, params
            ).fetchone()[0]
        )
        collected = int(
            conn.execute(
                "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
                "JOIN ResTable r ON r.PhraseID = s.id_phrase "
                "WHERE r.isGroup = 0 AND r.Disabled = 0 AND s.SearchSystem = ?" + scope,
                [search_system, *params],
            ).fetchone()[0]
        )
    # «Фразы проекта»: тот же набор, что видит правая панель (листья
    # ResTable активной вкладки результатов). Числитель и знаменатель из
    # одного набора — X не может превысить Y (баг 13 845 из 12 039).
    results_tab = _resolve_tab_id(conn, "results", None)
    project_scope, project_params = _tab_sql("r", results_tab)
    project_phrases = int(
        conn.execute(
            "SELECT count(*) FROM ResTable r WHERE r.isGroup = 0 "
            "AND r.Disabled = 0" + project_scope,
            project_params,
        ).fetchone()[0]
    )
    project_collected = int(
        conn.execute(
            "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
            "JOIN ResTable r ON r.PhraseID = s.id_phrase "
            "WHERE r.isGroup = 0 AND r.Disabled = 0 AND s.SearchSystem = ?"
            + project_scope,
            [search_system, *project_params],
        ).fetchone()[0]
    )
    total = int(conn.execute("SELECT count(*) FROM Phrases").fetchone()[0])
    total_collected = int(
        conn.execute(
            "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
            "JOIN Phrases p ON p.Id = s.id_phrase WHERE s.SearchSystem = ?",
            (search_system,),
        ).fetchone()[0]
    )
    return {
        "phrases": phrases,
        # Страховка инварианта X <= Y: счётчик не врёт больше знаменателя.
        "collected": min(collected, phrases),
        "total": total,
        "total_collected": min(total_collected, total),
        "project_phrases": project_phrases,
        "project_collected": min(project_collected, project_phrases),
    }


def _workspace_position_stats(
    project: KapProject, tab_id: int | None, column_name: str
) -> dict[str, Any]:
    """Range and movement counters of the active right tab.

    Scope: every phrase row of the active right tab **and every position
    column**, not one profile.  Оракул 3.1.0 (04:26-04:37) на 15 фразах даёт
    «В топ1-3: 3 · В топ4-10: 25 · В топ11-30: 6 · ↑ 18 · ↓ 8» — суммы больше
    числа фраз, значит счётчики складывают все столбцы вкладки.  Проценты в
    экспорте, наоборот, считаются по листу (одному столбцу).

    ``column_name`` остаётся в ответе для совместимости и подписи, но на
    числа не влияет; ``columns`` перечисляет вошедшие профили.

    STAT-03, оракул 3.0: выделение группы без позиций (``zzclean``, 15 фраз)
    не меняет счётчики вкладки — область всегда вся активная вкладка.
    """
    empty = {
        "column": column_name,
        "columns": [],
        "measured": 0,
        "top1_3": 0,
        "top4_10": 0,
        "top11_30": 0,
        "up": 0,
        "down": 0,
        "phrases": 0,
    }
    conn = project.connection
    if not db.table_exists(conn, "Positions"):
        return empty
    scope, params = _tab_sql("r", tab_id)
    try:
        rows = conn.execute(
            "SELECT p.NameIn, p.PhraseId, substr(p.Date, 1, 10), p.Value "
            "FROM Positions p JOIN ResTable r ON r.PhraseID = p.PhraseId "
            "WHERE r.isGroup = 0 AND r.Disabled = 0" + scope +
            " ORDER BY p.NameIn, p.PhraseId, p.Date, p.id",
            params,
        ).fetchall()
        phrases = int(
            conn.execute(
                "SELECT count(*) FROM ResTable r WHERE r.isGroup = 0 "
                "AND r.Disabled = 0" + scope,
                params,
            ).fetchone()[0]
        )
    except sqlite3.Error:
        return empty
    # Same date is one measurement; a later row replaces it.  Ключ включает
    # столбец: у каждого профиля своя история той же фразы.
    history: dict[tuple[str, int], list[tuple[str, int]]] = {}
    columns: list[str] = []
    for name, phrase_id, date, value in rows:
        profile = str(name or "")
        if profile and profile not in columns:
            columns.append(profile)
        bucket = history.setdefault((profile, int(phrase_id or 0)), [])
        item = (str(date or ""), int(value or 0))
        if bucket and bucket[-1][0] == item[0]:
            bucket[-1] = item
        else:
            bucket.append(item)
    top1_3 = top4_10 = top11_30 = measured = up = down = 0
    for bucket in history.values():
        latest = bucket[-1]
        value = latest[1]
        measured += 1
        if 1 <= value <= 3:
            top1_3 += 1
        elif 4 <= value <= 10:
            top4_10 += 1
        elif 11 <= value <= 30:
            top11_30 += 1
        if len(bucket) < 2:
            continue
        previous = bucket[-2][1]
        # Оракул 3.0 на 16 фразах: вход 0→N и выход N→0 входят в ↑/↓.
        # Проект stat-movers: 4 обычных роста + 2 входа = ↑6, 4 падения +
        # 2 выхода = ↓6; при сравнении только двух ненулевых было бы 4/4.
        if previous != value:
            if previous == 0:
                up += 1
            elif value == 0:
                down += 1
            elif value < previous:
                up += 1
            else:
                down += 1
    return {
        "column": column_name,
        "columns": columns,
        "measured": measured,
        "top1_3": top1_3,
        "top4_10": top4_10,
        "top11_30": top11_30,
        "up": up,
        "down": down,
        "phrases": phrases,
    }


_PHRASE_FIELDS = (
    "P_N1",
    "P_N2",
    "P_S1",
    "P_N3",
    "P_N4",
    "P_S2",
    "P_S3",
    "P_S4",
    "P_S5",
)


def _workspace_position_values(
    conn: sqlite3.Connection, phrase_ids: Sequence[int]
) -> dict[int, dict[str, dict[str, Any]]]:
    """Latest and previous position per phrase/column for the right-pane table."""
    if not phrase_ids or not db.table_exists(conn, "Positions"):
        return {}
    marks = ",".join("?" for _ in phrase_ids)
    try:
        rows = conn.execute(
            "SELECT p.PhraseId, p.NameIn, p.Date, p.Value, COALESCE(u.url, '') "
            "FROM Positions p LEFT JOIN UrlsAll u ON u.id = p.URLID "
            f"WHERE p.PhraseId IN ({marks}) "
            "ORDER BY p.PhraseId, p.NameIn, p.Date, p.id",
            [int(value) for value in phrase_ids],
        ).fetchall()
    except sqlite3.Error:
        return {}
    histories: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for row in rows:
        phrase_id = int(row[0] or 0)
        name = str(row[1] or "")
        histories.setdefault(phrase_id, {}).setdefault(name, []).append(
            {
                "date": str(row[2] or "")[:10],
                "value": int(row[3] or 0),
                "url": str(row[4] or ""),
            }
        )
    result: dict[int, dict[str, dict[str, Any]]] = {}
    for phrase_id, columns in histories.items():
        result[phrase_id] = {}
        for name, history in columns.items():
            latest = history[-1]
            previous = history[-2]["value"] if len(history) > 1 else None
            result[phrase_id][name] = {
                "date": latest["date"],
                "value": latest["value"],
                "previous": previous,
                "url": latest["url"],
            }
    return result


def _workspace_position_history_values(
    conn: sqlite3.Connection, phrase_ids: Sequence[int], column: str
) -> dict[int, list[dict[str, Any]]]:
    """All dated measurements of one profile for the advanced table."""
    if not phrase_ids or not column or not db.table_exists(conn, "Positions"):
        return {}
    marks = ",".join("?" for _ in phrase_ids)
    try:
        rows = conn.execute(
            "SELECT p.PhraseId, substr(p.Date, 1, 10), p.Value, COALESCE(u.url, '') "
            "FROM Positions p LEFT JOIN UrlsAll u ON u.id = p.URLID "
            f"WHERE p.NameIn = ? AND p.PhraseId IN ({marks}) "
            "ORDER BY p.PhraseId, p.Date, p.id",
            [column, *[int(value) for value in phrase_ids]],
        ).fetchall()
    except sqlite3.Error:
        return {}
    result: dict[int, list[dict[str, Any]]] = {}
    index: dict[tuple[int, str], int] = {}
    for phrase_id, date, value, url in rows:
        key = (int(phrase_id or 0), str(date or ""))
        item = {"date": str(date or ""), "value": int(value or 0), "url": str(url or "")}
        history = result.setdefault(key[0], [])
        if key in index:
            history[index[key]] = item
        else:
            index[key] = len(history)
            history.append(item)
    return result


def _workspace_position_dates(
    project: KapProject, tab_id: int | None, column: str, limit: int = 20
) -> list[str]:
    """Distinct measurement dates of one profile, newest first."""
    if not column or not db.table_exists(project.connection, "Positions"):
        return []
    scope, params = _tab_sql("r", tab_id)
    try:
        rows = project.connection.execute(
            "SELECT DISTINCT substr(p.Date, 1, 10) FROM Positions p "
            "JOIN ResTable r ON r.PhraseID = p.PhraseId "
            "WHERE r.isGroup = 0 AND r.Disabled = 0 AND p.NameIn = ?" + scope +
            " ORDER BY substr(p.Date, 1, 10) DESC LIMIT ?",
            [column, *params, int(limit)],
        ).fetchall()
    except sqlite3.Error:
        return []
    return [str(row[0]) for row in rows if row[0]]


def _workspace_phrase_rows(
    project: KapProject,
    tab: str,
    tab_id: int | None,
    group_id: int,
    search: str,
    limit: int,
    offset: int,
    include_hidden: bool = False,
    engine: str = "google",
    search_op: str = "contains",
    min_words: int = 0,
    history_column: str = "",
) -> tuple[list[dict[str, Any]], int | None]:
    """Return one page of phrase rows plus the unpaged total.

    ``include_hidden`` adds the left-pane ``Phrases.Visible = 0`` rows or the
    right-pane ``ResTable.Disabled = 1`` rows, marked ``visible = False``.
    ``search`` is evaluated in Python because phrase texts are encrypted and
    ``KapProject.phrases`` has no ``idTab`` filter.  The scan is capped at
    :data:`WORKSPACE_SCAN_LIMIT` rows per request.

    ``engine`` selects the displayed per-engine values, matching the oracle's
    single active engine: ``CntMainPage_G``/``CntMainPage_Y`` and the URL
    behind ``idUrlRelevantPage_G``/``idUrlRelevantPage_Y`` (the column stores
    ``RelevantURL.id``, not ``UrlsAll.id``).
    """
    conn = project.connection
    engine_name = _normalize_engine(engine)
    suffix = "Y" if engine_name == "yandex" else "G"
    cnt_column = f"p.CntMainPage_{suffix}"
    relevant_column = f"p.idUrlRelevantPage_{suffix}"
    if tab == "clusters":
        scope, params = _tab_sql("p", tab_id)
        visible_sql = "" if include_hidden else " AND p.Visible = 1"
        sql = (
            "SELECT p.Id, p.Id, p.Phrase, p.Cluster, p.SortOrder, p.BackColor, p.Visible, "
            "p.GeoMatchesYandex, p.GeoMatchesGoogle, " + cnt_column + ", "
            "COALESCE(ru.url, ''), NULL, "
            + ", ".join(f"v.{name}" for name in _PHRASE_FIELDS)
            + " FROM Phrases p "
            f"LEFT JOIN RelevantURL rel ON rel.id = {relevant_column} "
            "LEFT JOIN UrlsAll ru ON ru.id = rel.URLID "
            "LEFT JOIN ParValueImp v ON v.ID = p.Id "
            "WHERE 1 = 1" + visible_sql + scope + (
                # бакет -1 читает и Cluster=0 (импорт пишет ноль)
                " AND p.Cluster IN (-1, 0) "
                if int(group_id) == -1
                else " AND p.Cluster = ? "
            )
            + "ORDER BY p.SortOrder, p.Id"
        )
        args = list(params) + ([] if int(group_id) == -1 else [int(group_id)])
    else:
        scope, params = _tab_sql("r", tab_id)
        disabled_sql = "" if include_hidden else " AND r.Disabled = 0"
        sql = (
            "SELECT r.id, r.PhraseID, COALESCE(NULLIF(r.Phrase, ''), p.Phrase), r.parentID, "
            "r.SortOrder, r.BackColor, r.Disabled, p.GeoMatchesYandex, p.GeoMatchesGoogle, "
            + cnt_column + ", COALESCE(ru.url, ''), r.Comment, "
            + ", ".join(f"v.{name}" for name in _PHRASE_FIELDS)
            + ", COALESCE(tu.url, '')"
            + " FROM ResTable r LEFT JOIN Phrases p ON p.Id = r.PhraseID "
            f"LEFT JOIN RelevantURL rel ON rel.id = {relevant_column} "
            "LEFT JOIN UrlsAll ru ON ru.id = rel.URLID "
            "LEFT JOIN UrlsAll tu ON tu.id = p.TargetURLId "
            "LEFT JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0" + disabled_sql + scope + " AND r.parentID = ? "
            "ORDER BY r.SortOrder, r.id"
        )
        args = list(params) + [int(group_id)]
    rows = conn.execute(sql, args).fetchall()
    matcher = _text_filter(search, search_op, min_words)
    if matcher is not None:
        rows = [row for row in rows if matcher(_decrypt(row[2]))]
    total = None if matcher is not None else len(rows)
    page = rows[max(0, offset) : max(0, offset) + max(1, limit)]
    phrases = []
    for row in page:
        params_map = {
            name: row[12 + index] for index, name in enumerate(_PHRASE_FIELDS)
        }
        visible = bool(row[6]) if tab == "clusters" else not bool(row[6])
        phrases.append(
            {
                "row_id": int(row[0] or 0),
                "phrase_id": int(row[1] or 0),
                "text": _decrypt(row[2]),
                "group_id": int(row[3] or 0),
                "sort_order": int(row[4] or 0),
                "back_color": int(row[5] if row[5] is not None else -1),
                "visible": visible,
                "geo_y": row[7],
                "geo_g": row[8],
                "cnt_main_page": row[9],
                "relevant_page": row[10] or "",
                "engine": engine_name,
                "comment": row[11] or "",
                "volume": params_map.get("P_N1"),
                "p_n2": params_map.get("P_N2"),
                "competition": params_map.get("P_S1"),
                "p_n3": params_map.get("P_N3"),
                "p_n4": params_map.get("P_N4"),
                "market": params_map.get("P_S2"),
                "language": params_map.get("P_S3") or "",
                "vertical": params_map.get("P_S4") or "",
                "url": params_map.get("P_S5") or "",
                "target_url": (row[-1] or "") if tab == "results" else "",
                "marker": False,
            }
        )
    ids = [phrase["phrase_id"] for phrase in phrases if phrase["phrase_id"]]
    if ids:
        position_values = _workspace_position_values(conn, ids)
        for phrase in phrases:
            phrase["positions"] = position_values.get(phrase["phrase_id"], {})
    if ids and history_column:
        histories = _workspace_position_history_values(conn, ids, history_column)
        for phrase in phrases:
            phrase["history"] = histories.get(phrase["phrase_id"], [])
    if ids:
        marks = ",".join("?" for _ in ids)
        markers = {
            int(row[0]): bool(row[1])
            for row in conn.execute(
                f"SELECT Id, Marker FROM Phrases WHERE Id IN ({marks})", ids
            )
        }
        for phrase in phrases:
            phrase["marker"] = markers.get(phrase["phrase_id"], False)
    return phrases, total


#: Upper bound on rows decrypted for one phrase page request.
WORKSPACE_SCAN_LIMIT = 20000


def _column_settings(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Return ``ColumnsSettings`` metadata keyed by ``NameIn``.

    The reference marks metric columns with ``ColumnType = 0`` and numeric
    metrics with ``ParamType = 'числовое'``; only the numeric metrics carry the
    Σ button, while the funnel is drawn on every metric column.  ``GrOper`` is
    the per-column group operation chosen in the Σ dialog.
    """
    try:
        rows = conn.execute(
            "SELECT NameIn, ColumnType, ParamType, GrOper, ParamNameNew, ParamName "
            "FROM ColumnsSettings"
        ).fetchall()
    except sqlite3.Error:
        return {}
    return {
        str(row[0]): {
            "column_type": int(row[1] or 0),
            "param_type": str(row[2] or ""),
            "operation": str(row[3] or "").strip().lower(),
            # Оракул рисует в шапке ParamNameNew проекта (например `ws`),
            # а не фиксированную английскую подпись.
            "param_name": str(row[4] or row[5] or "").strip(),
        }
        for row in rows
    }


def _width_property_key(tab: str, key: str) -> str:
    """Map a workspace column key to the vendor ``WidthLeft/Right_*`` property.

    The reference stores ``WidthLeft_Phrase``/``WidthLeft_StrongClustering``
    and one ``WidthRight_<NameIn>`` per visible column in ``Properties``.  The
    name column is ``Phrase`` there, not the UI key ``name``.
    """
    prefix = "WidthLeft_" if tab == "clusters" else "WidthRight_"
    if key == "name":
        return prefix + "Phrase"
    if key == "strength":
        return prefix + "StrongClustering"
    return prefix + key


def _workspace_widths(conn: sqlite3.Connection, tab: str) -> dict[str, int]:
    """Read the persisted column widths of one pane (vendor ``Properties``)."""
    keys = {"name": None, "strength": None}
    keys.update({key: None for key in _managed_column_keys(conn)})
    names = {key: _width_property_key(tab, key) for key in keys}
    marks = ",".join("?" for _ in names)
    try:
        rows = conn.execute(
            f"SELECT PropertyName, PropertyValue FROM Properties "
            f"WHERE PropertyName IN ({marks})",
            list(names.values()),
        ).fetchall()
    except sqlite3.Error:
        return {}
    stored = {str(row[0]): _as_int(row[1], 0) for row in rows}
    widths: dict[str, int] = {}
    for key, property_name in names.items():
        width = stored.get(property_name, 0)
        if 30 <= width <= 2000:
            widths[key] = width
    return widths


def _write_workspace_width(
    conn: sqlite3.Connection, tab: str, key: str, width: int
) -> str:
    """Persist one column width under the vendor property name."""
    property_name = _width_property_key(tab, key)
    conn.execute(
        "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
        (property_name, str(int(width))),
    )
    conn.commit()
    return property_name


def _workspace_columns(conn: sqlite3.Connection, tab_id: int | None) -> list[dict[str, Any]]:
    """Return the column checklist of one tab, backed by ColumnsSettingsByTabs."""
    stored: dict[str, tuple[bool, int]] = {}
    if tab_id is not None:
        try:
            for row in conn.execute(
                "SELECT NameIn, Visible, Position FROM ColumnsSettingsByTabs "
                "WHERE IdTab = ? ORDER BY Position",
                (int(tab_id),),
            ):
                stored[str(row[0])] = (bool(row[1]), int(row[2] or 0))
        except sqlite3.Error:
            stored = {}
    settings = _column_settings(conn)
    columns = []
    for index, key in enumerate(COLUMN_KEYS):
        if key in stored:
            visible, position = stored[key]
        else:
            visible, position = key in DEFAULT_COLUMNS, index
        meta = settings.get(key, {})
        metric = int(meta.get("column_type", 0)) == 0
        columns.append(
            {
                "key": key,
                "label": meta.get("param_name") or COLUMN_LABELS[key],
                "visible": bool(visible),
                "position": int(position),
                "aggregate": metric and meta.get("param_type") == "числовое",
                "filterable": metric,
                "operation": meta.get("operation", ""),
                # Data-type override из диалога параметров: числовое/строковое.
                "param_type": meta.get("param_type", ""),
            }
        )
    for index, row in enumerate(_position_column_rows(conn)):
        key = str(row.get("NameIn") or "")
        if not key or key in COLUMN_KEYS:
            continue
        visible, position = stored.get(key, (True, len(COLUMN_KEYS) + index))
        columns.append(
            {
                "key": key,
                "label": _position_column_label(row),
                "visible": bool(visible),
                "position": int(position),
                "aggregate": False,
                "filterable": False,
                "operation": "",
                "param_type": "числовое",
                "position_column": True,
                "target_url": str(row.get("URL") or ""),
                # Сырые поля профиля: короткий заголовок сетки оракула —
                # `G(Moscow)`/`Y(Москва)`, регион берётся из каталога движка.
                "parsing_type": int(row.get("ParsingType") or 0),
                "region_id": int(row.get("RegionId") or 0),
                "device": int(row.get("Device") or 0),
            }
        )
    order = {key: index for index, key in enumerate(_managed_column_keys(conn))}
    columns.sort(key=lambda item: (item["position"], order.get(item["key"], 10**6)))
    return columns


def _write_workspace_columns(
    conn: sqlite3.Connection, tab_id: int, visible: Sequence[str]
) -> None:
    """Persist the visible column set of one tab (the column manager «Применить»)."""
    managed = _managed_column_keys(conn)
    wanted = {key for key in visible if key in managed}
    existing = {
        str(row[0]): int(row[1] or 0)
        for row in conn.execute(
            "SELECT NameIn, Position FROM ColumnsSettingsByTabs WHERE IdTab = ?",
            (int(tab_id),),
        )
    }
    for index, key in enumerate(managed):
        flag = 1 if key in wanted else 0
        if key in existing:
            conn.execute(
                "UPDATE ColumnsSettingsByTabs SET Visible = ? WHERE IdTab = ? AND NameIn = ?",
                (flag, int(tab_id), key),
            )
        else:
            position = index if key in COLUMN_KEYS else len(COLUMN_KEYS) + index
            conn.execute(
                "INSERT INTO ColumnsSettingsByTabs (IdTab, NameIn, Visible, Position, "
                "AdvancedColumnMode) VALUES (?, ?, ?, ?, 0)",
                (int(tab_id), key, flag, position),
            )
    conn.commit()


def _write_workspace_column_order(
    conn: sqlite3.Connection, tab_id: int, order: Sequence[str]
) -> None:
    """Persist the left-to-right order of one tab (drag of a header cell).

    ``order`` lists the columns the operator dragged, left to right.  Keys
    missing from it keep their current relative order after the moved ones,
    so hidden columns do not jump around when the strip is reordered.
    """
    wanted = [key for key in order if key in set(_managed_column_keys(conn))]
    # dedupe, keep first occurrence
    seen: set[str] = set()
    ordered: list[str] = []
    for key in wanted:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    managed = _managed_column_keys(conn)
    rows = {
        str(row[0]): int(row[1] or 0)
        for row in conn.execute(
            "SELECT NameIn, Position FROM ColumnsSettingsByTabs WHERE IdTab = ?",
            (int(tab_id),),
        )
    }
    remaining = [key for key in managed if key not in seen]
    remaining.sort(key=lambda key: (rows.get(key, 10**6), managed.index(key)))
    final = ordered + remaining
    for index, key in enumerate(final):
        if key in rows:
            conn.execute(
                "UPDATE ColumnsSettingsByTabs SET Position = ? WHERE IdTab = ? AND NameIn = ?",
                (index, int(tab_id), key),
            )
        else:
            conn.execute(
                "INSERT INTO ColumnsSettingsByTabs (IdTab, NameIn, Visible, Position, "
                "AdvancedColumnMode) VALUES (?, ?, ?, ?, 0)",
                (int(tab_id), key, 1 if key in DEFAULT_COLUMNS else 0, index),
            )
    conn.commit()


def _write_column_operation(
    conn: sqlite3.Connection, key: str, operation: str
) -> None:
    """Persist the Σ dialog choice of one column in ``ColumnsSettings.GrOper``.

    The reference keeps the operation per column (not per tab): the
    ``ColumnsSettingsByTabs`` table has no ``GrOper`` field.
    """
    cursor = conn.execute(
        "UPDATE ColumnsSettings SET GrOper = ? WHERE NameIn = ?",
        (operation, key),
    )
    if cursor.rowcount == 0:
        raise WebError(f"Столбец {key} не найден в ColumnsSettings", 404)
    conn.commit()


def _group_aggregates(
    conn: sqlite3.Connection,
    key: str,
    operation: str,
    leaf_scope: str,
    leaf_params: Sequence[Any],
) -> dict[int, float]:
    """Return ``{group_id: aggregate}`` for one metric column.

    ``key`` and ``operation`` are validated against :data:`COLUMN_OPERATIONS`
    before they reach the SQL text.
    """
    func = COLUMN_OPERATIONS[operation]
    rows = conn.execute(
        f"SELECT r.parentID, {func}(v.{key}) FROM ResTable r "
        f"JOIN ParValueImp v ON v.ID = r.PhraseID "
        f"WHERE r.isGroup = 0{leaf_scope} GROUP BY r.parentID",
        list(leaf_params),
    ).fetchall()
    return {int(row[0]): float(row[1]) for row in rows if row[1] is not None}


def _combine_aggregates(
    parts: Sequence[tuple[float, int]], operation: str
) -> float | None:
    """Fold child group aggregates into a parent group value.

    ``parts`` holds ``(value, phrase_count)`` pairs.  ``avg`` is weighted by
    the phrase count so a parent matches the aggregate over its subtree.
    """
    if not parts:
        return None
    if operation == "sum":
        return sum(value for value, _count in parts)
    if operation == "min":
        return min(value for value, _count in parts)
    if operation == "max":
        return max(value for value, _count in parts)
    total = sum(count for _value, count in parts)
    return sum(value * count for value, count in parts) / total if total else None


def _walk(nodes: Iterable[dict[str, Any]], depth: int = 0) -> Iterator[tuple[dict[str, Any], int]]:
    for node in nodes:
        yield node, depth
        if depth < MAX_TREE_DEPTH:
            yield from _walk(node.get("children") or [], depth + 1)


def _find_node(nodes: Iterable[dict[str, Any]], group_id: int) -> dict[str, Any] | None:
    for node, _depth in _walk(nodes):
        if node["id"] == group_id:
            return node
    return None


def _descendants(node: dict[str, Any]) -> set[int]:
    found: set[int] = set()
    for child, _depth in _walk(node.get("children") or []):
        if child["id"]:
            found.add(child["id"])
    return found


def _group_options(nodes: Iterable[dict[str, Any]], exclude: set[int] | None = None) -> list[dict[str, Any]]:
    exclude = exclude or set()
    options = []
    for node, depth in _walk(nodes):
        if node["id"] in exclude:
            continue
        options.append(
            {
                "id": node["id"],
                "name": node["name"] or f"Группа {node['id']}",
                "depth": min(depth, 8),
            }
        )
    return options


def _phrase_view(phrase: Any) -> dict[str, Any]:
    return {
        "id": _as_int(_get(phrase, *_PHRASE_ROW_FIELDS, default=0)),
        "text": _as_str(_get(phrase, *_PHRASE_TEXT_FIELDS, default="")),
        "group_id": _as_int(_get(phrase, *_PHRASE_GROUP_FIELDS, default=0)),
        "frequency": _get(phrase, *_PHRASE_FREQ_FIELDS, default=None),
        "url": _as_str(_get(phrase, *_PHRASE_URL_FIELDS, default="")),
        "language": _as_str(_get(phrase, "language", "lang", default="")),
    }


def _integrity_view(report: Any) -> dict[str, Any]:
    data = _as_mapping(report)
    problems: list[str] = []
    for key in ("errors", "problems", "issues", "failures", "dangling_parents"):
        value = data.get(key)
        if isinstance(value, (list, tuple, set, frozenset)) and value:
            label = _LABELS.get(key, key)
            problems.extend(f"{label}: {_fmt(item)}" for item in value)
        elif isinstance(value, int) and not isinstance(value, bool) and value:
            problems.append(f"{_LABELS.get(key, key)}: {value}")
    ok: bool | None = None
    for key in ("ok", "valid", "healthy", "success"):
        if key in data and isinstance(data[key], bool):
            ok = data[key]
            break
    if problems:
        ok = False
    if ok is None:
        ok = not problems
    return {
        "ok": ok,
        "rows": _rows(data),
        "problems": problems,
        "empty": not data,
    }


# ---------------------------------------------------------------------------
# flash messages / redirects
# ---------------------------------------------------------------------------


def _encode_flash(kind: str, message: str) -> str:
    payload = json.dumps({"kind": kind, "message": message}, ensure_ascii=False)
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def _decode_flash(raw: str | None) -> dict[str, str] | None:
    if not raw:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("message"):
        return None
    kind = str(data.get("kind") or "info")
    if kind not in ("success", "error", "info", "warning"):
        kind = "info"
    return {"kind": kind, "message": str(data["message"])}


def _safe_next(value: str | None, default: str) -> str:
    if not value:
        return default
    if not value.startswith("/") or value.startswith("//"):
        return default
    return value


def _redirect(location: str, kind: str | None = None, message: str | None = None) -> RedirectResponse:
    response = RedirectResponse(location, status_code=303)
    if message:
        response.set_cookie(
            FLASH_COOKIE,
            _encode_flash(kind or "info", message),
            max_age=120,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return response


def _require_writable(request: Request) -> None:
    if request.app.state.readonly:
        raise WebError("Проект открыт в режиме «только для чтения»", 403)


# ---------------------------------------------------------------------------
# settings (SET-05..SET-07)
#
# The clustering defaults are stored in the project's own ``Properties`` table
# so KeyAssort and the CLI see the same values.  ``KapProject`` exposes no
# property accessor, but it does document ``connection`` as public; the two
# helpers below are the only code that touches that table.
# ---------------------------------------------------------------------------


def _read_settings(project: KapProject) -> dict[str, Any]:
    values = dict(SETTINGS_DEFAULTS)
    try:
        rows = project.connection.execute(
            "SELECT PropertyName, PropertyValue FROM Properties WHERE PropertyName IN ({})".format(
                ",".join("?" for _ in SETTINGS_KEYS)
            ),
            tuple(SETTINGS_KEYS.values()),
        ).fetchall()
    except sqlite3.Error:
        return values
    stored = {str(row[0]): str(row[1]) for row in rows}
    mode = stored.get(SETTINGS_KEYS["mode"], "")
    if mode in CLUSTER_MODES:
        values["mode"] = mode
    strength_value = _as_int(stored.get(SETTINGS_KEYS["strength"]), 0)
    if strength_value >= 1:
        values["strength"] = strength_value
    # top_n = 0 — «Кластеризовать по: Всем» (оракул), поэтому ноль допустим.
    top_value = _as_int(stored.get(SETTINGS_KEYS["top_n"]), -1)
    if top_value >= 0:
        values["top_n"] = top_value
    for field in SETTINGS_BOOL_KEYS:
        text = stored.get(SETTINGS_KEYS[field], "").strip().lower()
        if text in ("0", "1", "true", "false", "yes", "no"):
            values[field] = text in ("1", "true", "yes")
    values["custom_urls"] = stored.get(SETTINGS_KEYS["custom_urls"], "")
    return values


def _write_settings(project: KapProject, values: Mapping[str, Any]) -> None:
    conn = project.connection
    for field, key in SETTINGS_KEYS.items():
        value = values.get(field, SETTINGS_DEFAULTS[field])
        text = "1" if value is True else "0" if value is False else str(value)
        conn.execute(
            "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
            (key, text),
        )
    conn.commit()


def _settings_exclusions(settings: Mapping[str, Any]) -> set[str]:
    """Translate the «Не учитывать» checkboxes into engine exclusion rules."""
    mapping = {
        "exclude_yandex_services": "@yandex-services",
        "exclude_main_pages": "@main-pages",
        "exclude_nps": "@nps",
        "exclude_spectr": "@spectr",
        "exclude_new_results": "@new-results",
        "exclude_list_urls": "@list-urls",
    }
    rules = {token for field, token in mapping.items() if settings.get(field)}
    for line in str(settings.get("custom_urls") or "").splitlines():
        clean = line.strip()
        if clean and not clean.startswith("#"):
            rules.add(clean)
    return rules


def _expand_semantics(
    project: KapProject,
    engine: ClusterEngine,
    phrase_ids: Sequence[int],
    *,
    strength: int,
    top_n: int,
    exclusions: set[str],
    engine_name: str | None,
) -> int:
    """Attach new left-pane phrases to existing right-pane groups (CLU-08).

    The vendor's «Расширение семантики» is the ``ExtendSemantic`` pipeline:
    right-pane groups are matched against left-pane phrases by URL overlap.
    We read the right-pane group membership from ``ResTable`` and reuse
    :meth:`ClusterEngine.expand`, then add the phrase to the matched group.
    """
    conn = project.connection
    groups: dict[int, list[int]] = {}
    for row in conn.execute("SELECT id FROM ResTable WHERE isGroup = 1 AND idTab = 2"):
        group_id = int(row[0])
        members = [
            int(member[0])
            for member in conn.execute(
                "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND parentID = ?",
                (group_id,),
            )
            if member[0]
        ]
        if members:
            groups[group_id] = members
    if not groups:
        return 0
    existing = {phrase_id for members in groups.values() for phrase_id in members}
    candidates = [phrase_id for phrase_id in phrase_ids if phrase_id not in existing]
    if not candidates:
        return 0
    data = engine.expand(
        candidates,
        groups,
        strength=strength,
        top_n=top_n,
        exclusions=exclusions,
        engine=engine_name,
    )
    texts: dict[int, str] = {}
    assigned_ids = [int(phrase_id) for phrase_id in data["assignments"]]
    for start in range(0, len(assigned_ids), 500):
        chunk = assigned_ids[start : start + 500]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"SELECT Id, Phrase FROM Phrases WHERE Id IN ({marks})", chunk
        ):
            texts[int(row[0])] = _decrypt(row[1])
    added = 0
    for phrase_id, group_id in data["assignments"].items():
        text = texts.get(int(phrase_id), "")
        if text:
            project.add_phrases(int(group_id), [text])
            added += 1
    return added


# ---------------------------------------------------------------------------
# «Сравнение ТОП-ов»: матрица и экспорт (frmCompare ExportExcel_Page)
# ---------------------------------------------------------------------------

# DictColors оракула: 62 цвета, индекс назначается по URL.
_COMPARE_COLORS = (
    "f1c5c5", "c5d2f1", "dff1c5", "f1c5ec", "c5f1ea", "f1ddc5",
    "d0c5f1", "c7f1c5", "f1c5d4", "c5e1f1", "eef1c5", "e8c5f1",
    "c5f1db", "f1cec5", "c5c9f1", "d6f1c5", "f1c5e3", "c5f0f1",
    "f1e6c5", "d9c5f1", "c5f1cc", "f1c5cb", "c5d8f1", "e5f1c5",
    "f1c5f1", "c5f1e4", "f1d7c5", "cbc5f1", "cdf1c5", "f1c5da",
    "c5e7f1", "f1efc5", "e2c5f1", "c5f1d6", "f1c9c5", "c5cff1",
    "dcf1c5", "f1c5e8", "c5f1ee", "f1e1c5", "d4c5f1", "c5f1c7",
    "f1c5d0", "c5ddf1", "eaf1c5", "ecc5f1", "c5f1df", "f1d2c5",
    "c5c5f1", "d2f1c5", "f1c5df", "c5ecf1", "f1eac5", "ddc5f1",
    "c5f1d0", "f1c5c7", "c5d4f1", "e1f1c5", "f1c5ee", "c5f1e8",
    "f1dbc5", "cec5f1",
)


def _compare_host_of(url: str) -> str:
    """Хост из URL — ключ подсветки совпадений (SprUrls/UrlsAll)."""
    value = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", url.strip())
    return value.split("/")[0].split("?")[0].split("#")[0].split(":")[0].lower()


def _parse_compare_sources(sources: str) -> list[str]:
    """Имена источников из поля ``sources``; неизвестное — ошибка 400."""
    chosen: list[str] = []
    for token in str(sources or "").replace(" ", "").split(","):
        value = token.strip().casefold()
        if not value or value in chosen:
            continue
        if value not in ("google", "yandex"):
            raise WebError(f"Неизвестный источник сравнения: {token}", 400)
        chosen.append(value)
    return chosen


def _build_compare_matrix(
    engine_obj: Any,
    phrase_ids: list[int],
    depth: int,
    result: dict[str, Any],
) -> dict[str, Any]:
    """Матрица позиций: строки 1..depth, столбцы — фразы, ячейки — URL."""
    by_phrase = {int(entry["phrase_id"]): entry for entry in result.get("phrases", [])}
    absent = [pid for pid in phrase_ids if pid not in by_phrase]
    texts = engine_obj._phrase_texts(absent) if absent else {}
    columns: list[dict[str, Any]] = []
    for phrase_id in phrase_ids:
        entry = by_phrase.get(phrase_id)
        cells: list[dict[str, Any]] = []
        seen: set[int] = set()
        for url_entry in (entry or {}).get("urls", []):
            position = int(url_entry.get("npp") or 0)
            if position < 1 or position > depth or position in seen:
                continue
            seen.add(position)
            url = str(url_entry.get("url") or "")
            cells.append(
                {
                    "position": position,
                    "url": url,
                    "host": _compare_host_of(url),
                    "color": -1,
                }
            )
        columns.append(
            {
                "phrase_id": phrase_id,
                "text": (entry or {}).get("text") or texts.get(phrase_id, ""),
                "missing": entry is None,
                "cells": cells,
            }
        )
    # Один URL — один цвет во всей матрице; порядок первого появления.
    url_colors: dict[str, int] = {}
    for column in columns:
        for cell in column["cells"]:
            url = cell["url"]
            if not url:
                continue
            if url not in url_colors:
                url_colors[url] = len(url_colors) % 62
            cell["color"] = url_colors[url]
    return {"top_n": depth, "rows": depth, "columns": columns}


# ---------------------------------------------------------------------------
# application factory
# ---------------------------------------------------------------------------


def create_app(
    kap_path: str | Path,
    readonly: bool = False,
    settings_db: str | Path | None = None,
    trusted_hosts: Sequence[str] | None = None,
) -> FastAPI:
    """Build the FastAPI application for a single ``.kap`` project.

    ``settings_db`` overrides the vendor global settings database
    (``%LOCALAPPDATA%/KeyAssort/Settings/SettingsDB.db``).  Tests point it at
    a temporary copy so settings/notice writes never touch the real file.
    """
    project_path = Path(kap_path).expanduser().resolve()
    if not project_path.exists():
        raise FileNotFoundError(f"Файл проекта не найден: {project_path}")
    if not project_path.is_file():
        raise FileNotFoundError(f"Ожидался файл проекта, получено: {project_path}")

    @contextlib.asynccontextmanager
    async def lifespan(application: FastAPI):  # noqa: ANN202
        daemon = getattr(application.state, "autocheck_daemon", None)
        worker = getattr(application.state, "content_task_worker", None)
        if daemon is not None:
            await daemon.start()
        if worker is not None:
            worker.start()
        try:
            yield
        finally:
            # The project switch may have replaced the worker during this
            # process lifetime; stop the current binding, not the first one.
            current = getattr(application.state, "content_task_worker", None)
            if current is not None:
                current.stop()
            if daemon is not None:
                await daemon.stop()

    app = FastAPI(
        title="keyassort-oss",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.kap_path = project_path
    app.state.readonly = bool(readonly)
    #: Content writes are not ordinary local reads.  The browser proves a
    #: same-origin write session with this double-submit token; external agents
    #: need an env-only credential bound to the project they may write.
    app.state.csrf_token = secrets.token_urlsafe(32)
    host_values = {"127.0.0.1", "localhost", "::1", "testserver"}
    for value in list(trusted_hosts or []) + [
        part.strip()
        for part in os.environ.get("KEYASSORT_WEB_TRUSTED_HOSTS", "").split(",")
        if part.strip()
    ]:
        parsed = urlsplit("//" + str(value).strip())
        if parsed.hostname:
            host_values.add(parsed.hostname.lower())
    app.state.trusted_hosts = host_values
    app.state.content_write_token = os.environ.get(
        "KEYASSORT_CONTENT_WRITE_TOKEN", ""
    ).strip()
    app.state.content_write_project = Path(
        os.environ.get("KEYASSORT_CONTENT_WRITE_PROJECT", str(project_path))
    ).expanduser().resolve()
    app.state.llm_profile_store = LLMProfileStore()
    #: A browser form may *request* loopback, but only an operator-set server
    #: flag can grant it, so a remote page can never widen server-side access
    #: to a private endpoint (KA-AUTO-09).
    app.state.llm_allow_loopback = os.environ.get(
        "KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK", ""
    ).strip().lower() in ("1", "true", "on", "yes")
    #: Process-local progress of running collection requests (3.3).  The
    #: collector is synchronous, so the UI polls this while the POST is open
    #: and after an abort/error.
    app.state.collect_status: dict[str, dict[str, Any]] = {}
    app.state.collect_status_lock = threading.Lock()
    #: Running collectors by status_id so the cancel button stops the server
    #: loop, not only the browser fetch.
    app.state.active_collectors: dict[str, Any] = {}
    app.state.collect_cancelled: set[str] = set()
    #: Process-local undo/redo stack (P2b 4.1); not persisted to the .kap.
    app.state.undo_stack = _UndoStack()
    if settings_db is None:
        from keyassort.collect import DEFAULT_SETTINGS_DB

        app.state.settings_db = Path(DEFAULT_SETTINGS_DB)
    else:
        app.state.settings_db = Path(settings_db).expanduser().resolve()
    try:
        asset_mtime = max(
            (STATIC_DIR / "app.css").stat().st_mtime,
            (STATIC_DIR / "app.js").stat().st_mtime,
            (STATIC_DIR / "workspace.css").stat().st_mtime,
            (STATIC_DIR / "workspace.js").stat().st_mtime,
            (STATIC_DIR / "workspace-tools.js").stat().st_mtime,
            (STATIC_DIR / "workspace-import.js").stat().st_mtime,
            (STATIC_DIR / "content.js").stat().st_mtime,
            (STATIC_DIR / "content-tasks.js").stat().st_mtime,
        )
        app.state.asset_version = str(int(asset_mtime))
    except OSError:
        app.state.asset_version = "1"

    def autocheck_collector_for(project: KapProject):
        """Фабрика XMLRiver-сборщика для ручного запуска и daemon (4.3)."""
        env_url = os.environ.get("XMLRIVER_URL", "").strip()
        project_url = ""
        row = project.connection.execute(
            "SELECT PropertyValue FROM Properties "
            "WHERE PropertyName = 'OSS.XmlRiverUrl'"
        ).fetchone()
        if row is not None:
            project_url = str(row[0] or "").strip()
        user = os.environ.get("XMLRIVER_USER", "").strip()
        key = os.environ.get("XMLRIVER_KEY", "").strip()
        stored = CollectionSettings.from_settings_db(app.state.settings_db)
        collectors: dict[str, Any] = {}

        def collector_for(engine_name: str) -> Any:
            url = env_url or project_url
            if not url:
                url = (
                    stored.yandex_url
                    if engine_name == "yandex"
                    else stored.google_url
                )
            if not url and not key:
                raise WebError(
                    "Не настроен XMLRiver: задайте XMLRIVER_URL/XMLRIVER_KEY, "
                    "свойство OSS.XmlRiverUrl или URL в SettingsDB",
                    400,
                )
            if engine_name not in collectors:
                collectors[engine_name] = XmlRiverCollector(
                    url, user=user or None, key=key or None
                )
            return collectors[engine_name]

        return collector_for

    daemon_flag = os.environ.get("KEYASSORT_AUTOCHECK_DAEMON", "1").strip().lower()
    try:
        daemon_interval = float(
            os.environ.get("KEYASSORT_AUTOCHECK_INTERVAL", "60")
        )
    except ValueError:
        daemon_interval = 60.0
    app.state.autocheck_daemon = autocheck.AutoCheckDaemon(
        project_path,
        collector_for=autocheck_collector_for,
        interval=daemon_interval,
        enabled=not readonly and daemon_flag not in ("0", "false", "no", "off"),
    )
    worker_flag = os.environ.get("KEYASSORT_CONTENT_WORKER", "1").strip().lower()
    app.state.content_task_worker = (
        TaskWorker(project_path)
        if not readonly and worker_flag not in ("0", "false", "no", "off")
        else None
    )
    app.state.content_worker_lock = threading.Lock()
    app.state.detached_content = []

    def _detached_content_status(target: Path) -> dict[str, Any] | None:
        try:
            with KapProject(target, readonly=True) as old_project:
                payload = TaskService(old_project).list_tasks()
        except _CORE_ERRORS:
            return None
        if not payload.get("active") and not payload.get("attention"):
            return None
        return {
            "path": str(target),
            "active": int(payload.get("active") or 0),
            "attention": int(payload.get("attention") or 0),
            "worker": payload.get("worker"),
        }

    def rebind_content_worker(application: FastAPI, target: Path) -> None:
        """Point the single content worker at the project opened in the UI.

        The old worker is stopped, never retargeted: an in-flight capture keeps
        writing its own sidecar and the new project gets its own worker.  If
        the old binding still has active work, keep a read-only notice so the
        monitor does not present it as part of the new project.
        """
        with application.state.content_worker_lock:
            target = Path(target).resolve()
            current = getattr(application.state, "content_task_worker", None)
            if current is not None and Path(current.kap_path).resolve() == target:
                return
            if current is not None:
                old_path = Path(current.kap_path).resolve()
                status = _detached_content_status(old_path)
                current.stop()
                application.state.detached_content = [
                    item
                    for item in application.state.detached_content
                    if item.get("path") != str(old_path)
                ]
                if status is not None:
                    application.state.detached_content.append(status)
            application.state.detached_content = [
                item
                for item in application.state.detached_content
                if item.get("path") != str(target)
            ]
            if readonly or worker_flag in ("0", "false", "no", "off"):
                application.state.content_task_worker = None
                return
            worker = TaskWorker(target)
            application.state.content_task_worker = worker
            worker.start()

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.trim_blocks = True
    templates.env.lstrip_blocks = True
    templates.env.filters["num"] = _fmt_number

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    writable = [Depends(_require_writable)]

    def _require_content_write(request: Request) -> None:
        """Authorize a mutating content request before any service call.

        Readonly is checked first.  Browser writes must have a trusted Host and
        same-origin Origin plus the double-submit CSRF token.  A non-browser
        caller must present the env-configured token for the bound project;
        loopback, a cookie or a missing Origin alone is not enough.
        """
        if request.app.state.readonly:
            raise WebError("Проект открыт в режиме «только для чтения»", 403)
        host_header = request.headers.get("host", "").strip()
        parsed_host = urlsplit("//" + host_header)
        hostname = (parsed_host.hostname or "").lower()
        if not hostname or hostname not in request.app.state.trusted_hosts:
            raise WebError("Недоверенный Host для записи", 403)
        supplied = request.headers.get("x-keyassort-write-token", "").strip()
        authorization = request.headers.get("authorization", "").strip()
        if authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        configured = str(request.app.state.content_write_token or "")
        if supplied and configured and hmac.compare_digest(supplied, configured):
            if (
                Path(request.app.state.kap_path).resolve()
                == request.app.state.content_write_project
            ):
                return
        origin = request.headers.get("origin", "").strip()
        if not origin:
            raise WebError("Для записи нужен доверенный Origin или токен", 403)
        parsed_origin = urlsplit(origin)
        if (
            parsed_origin.scheme not in ("http", "https")
            or not parsed_origin.hostname
            or parsed_origin.hostname.lower() not in request.app.state.trusted_hosts
            or parsed_origin.netloc.lower() != host_header.lower()
        ):
            raise WebError("Недоверенный Origin для записи", 403)
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            raise WebError("Cross-site запись запрещена", 403)
        cookie = request.cookies.get("ka_write_token", "")
        header = request.headers.get("x-keyassort-csrf", "")
        expected = str(request.app.state.csrf_token or "")
        if not (
            cookie
            and header
            and expected
            and hmac.compare_digest(cookie, expected)
            and hmac.compare_digest(header, expected)
        ):
            raise WebError("Нет подтверждённой write-сессии", 403)

    content_writable = [Depends(_require_content_write)]

    @app.middleware("http")
    async def _issuer_write_cookie(request: Request, call_next):  # noqa: ANN001
        response = await call_next(request)
        response.set_cookie(
            "ka_write_token",
            app.state.csrf_token,
            path="/",
            httponly=False,
            samesite="strict",
        )
        return response

    # -- rendering helpers ---------------------------------------------------

    def render(request: Request, name: str, context: dict[str, Any] | None, status: int = 200):
        flash = _decode_flash(request.cookies.get(FLASH_COOKIE))
        current_url = request.url.path
        if request.url.query:
            current_url = f"{current_url}?{request.url.query}"
        ctx: dict[str, Any] = {
            "request": request,
            "readonly": request.app.state.readonly,
            "kap_path": str(request.app.state.kap_path),
            "kap_name": request.app.state.kap_path.name,
            "asset_version": request.app.state.asset_version,
            "tabs": TABS,
            "tab_labels": TAB_LABELS,
            "flash": flash,
            "current_path": request.url.path,
            "current_url": current_url,
        }
        if context:
            ctx.update(context)
        response = templates.TemplateResponse(request=request, name=name, context=ctx, status_code=status)
        if flash:
            response.delete_cookie(FLASH_COOKIE, path="/")
        return response

    def project_error(request: Request, exc: WebError):
        return render(
            request,
            "error.html",
            {"message": exc.message, "status": exc.status},
            status=exc.status,
        )

    # -- exception handlers --------------------------------------------------

    @app.exception_handler(WebError)
    async def _handle_web_error(request: Request, exc: WebError):  # noqa: ANN202
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": exc.message}, status_code=exc.status)
        return project_error(request, exc)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(request: Request, exc: StarletteHTTPException):  # noqa: ANN202
        messages = {
            403: "Доступ запрещён",
            404: "Страница не найдена",
            405: "Метод не поддерживается",
        }
        detail = messages.get(exc.status_code) or str(exc.detail)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": detail}, status_code=exc.status_code)
        return render(
            request,
            "error.html",
            {"message": detail, "status": exc.status_code},
            status=exc.status_code,
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception):  # noqa: ANN202
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": _error_text(exc)}, status_code=400)
        return render(
            request,
            "error.html",
            {"message": _error_text(exc), "status": 400},
            status=400,
        )

    # -- shared page builders ------------------------------------------------

    def phrase_context(
        project: KapProject,
        group: dict[str, Any],
        page: int,
        limit: int,
        search: str,
        sort: str = "",
    ) -> dict[str, Any]:
        page = max(1, page)
        limit = min(max(1, limit), MAX_PAGE_SIZE)
        offset = (page - 1) * limit
        tab = group.get("tab") if group.get("tab") in TABS else "results"
        items = _call(project.phrases, group["id"], search or None, limit, offset, tab=tab)
        phrases = _sort_phrases([_phrase_view(item) for item in items or []], sort)
        total = group.get("count") or 0
        if search:
            total = 0
        return {
            "group": group,
            "phrases": phrases,
            "page": page,
            "limit": limit,
            "offset": offset,
            "search": search,
            "sort": sort,
            "total": total,
            "has_prev": page > 1,
            "has_next": len(phrases) >= limit,
            "base_url": f"/groups/{group['id']}/phrases",
            "tab_query": f"&tab={tab}" if tab != "results" else "",
            "sort_query": f"&sort={sort}" if sort else "",
            "editable": tab == "results",
        }

    def load_group(
        project: KapProject,
        group_id: int,
        preferred_tab: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        order = list(TABS)
        if preferred_tab in TABS:
            order.remove(preferred_tab)
            order.insert(0, preferred_tab)
        raw = None
        tab = "results"
        for candidate in order:
            try:
                raw = project.group(group_id, candidate)
            except _CORE_ERRORS:
                continue
            tab = candidate
            break
        if raw is None:
            raise WebError(f"Группа {group_id} не найдена", 404)
        nodes = _tree(project, tab)
        node = _find_node(nodes, group_id)
        view = _group_view(raw, None, tab)
        if node:
            view["count"] = view["count"] or node["count"]
            view["tab"] = node["tab"] or tab
            return view, nodes
        view["children"] = []
        return view, nodes

    def breadcrumbs(project: KapProject, view: dict[str, Any]) -> list[dict[str, Any]]:
        chain: list[dict[str, Any]] = []
        seen: set[int] = set()
        current = view
        while current and current.get("parent_id") and current["parent_id"] not in seen:
            seen.add(current["parent_id"])
            try:
                parent_raw = _call(project.group, current["parent_id"], current["tab"])
            except WebError:
                break
            if parent_raw is None:
                break
            parent = _group_view(parent_raw, None, view["tab"])
            parent["children"] = []
            chain.append(parent)
            current = parent
        chain.reverse()
        return chain

    # -- overview ------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def workspace(request: Request):
        return render(
            request,
            "workspace.html",
            {
                "active": "workspace",
                "readonly": request.app.state.readonly,
            },
        )

    @app.get("/overview", response_class=HTMLResponse)
    def overview(request: Request):
        project_path: Path = request.app.state.kap_path
        with _open(project_path, readonly=True) as project:
            info = _call(project.info)
            stats = _call(project.stats)
            report = _call(project.validate)
            integrity = _integrity_view(report)
            counts: dict[str, dict[str, Any]] = {}
            for tab in TABS:
                nodes = _tree(project, tab)
                groups = [node for node, _depth in _walk(nodes)]
                phrase_total = sum(node["count"] for node in groups)
                counts[tab] = {
                    "groups": len(groups),
                    "phrases": phrase_total,
                    "label": TAB_LABELS[tab],
                }
        stat = None
        with contextlib.suppress(OSError):
            stat = project_path.stat()
        # The overview opens a read-only connection for inspection; report the
        # mode the app was actually started with, not that connection's flag.
        info_map = _as_mapping(info)
        stats_map = _as_mapping(stats)
        info_map["readonly"] = request.app.state.readonly
        stats_map["readonly"] = request.app.state.readonly
        return render(
            request,
            "index.html",
            {
                "active": "overview",
                "info_rows": _rows(info_map),
                "stats_rows": _rows(stats_map),
                "integrity": integrity,
                "counts": counts,
                "file_size": stat.st_size if stat else None,
                "file_mtime": stat.st_mtime if stat else None,
            },
        )

    # -- workspace API -------------------------------------------------------

    def _pane_tabs(project: KapProject) -> dict[str, list[dict[str, Any]]]:
        rows = _tab_rows(project.connection)
        return {
            pane: [row for row in rows if row["type"] == TAB_TYPES[pane] and not row["disabled"]]
            for pane in TABS
        }

    @app.get("/api/workspace/tree")
    def workspace_tree(
        request: Request,
        tab: str = "clusters",
        tab_id: int | None = None,
        hidden: int = 0,
        engine: str = "google",
        filter: str = "",
        op: str = "contains",
        words: int = 0,
        groups: int = 1,
        history_column: str = "",
    ):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        engine_name = _normalize_engine(engine)
        matcher = _text_filter(filter, op, words)
        mode = op if op in FILTER_OPS else "contains"
        want_hidden = bool(hidden)
        with _open(request.app.state.kap_path, readonly=True) as project:
            resolved = _resolve_tab_id(project.connection, tab, tab_id)
            counts = (
                _workspace_filter_counts(
                    project, tab, resolved, want_hidden, matcher
                )
                if matcher is not None
                else None
            )
            options = {
                "filter_counts": counts,
                "filter_match": matcher,
                # «Не содержит» не должен «совпадать» с именами групп.
                "match_groups": bool(groups) and mode != "not-contains",
            }
            nodes = (
                _workspace_cluster_tree(project, resolved, want_hidden, **options)
                if tab == "clusters"
                else _workspace_result_tree(project, resolved, want_hidden, **options)
            )
            stats = _workspace_stats(project, tab, resolved, engine_name)
            tabs = _pane_tabs(project)
            position_dates = (
                _workspace_position_dates(project, resolved, history_column)
                if tab == "results" and history_column
                else []
            )
        stats["groups"] = sum(1 for _node, _depth in _walk(nodes))
        return {
            "tab": tab,
            "tab_id": resolved,
            "engine": engine_name,
            "nodes": nodes,
            "stats": stats,
            "tabs": tabs,
            "filtered": matcher is not None,
            "position_dates": position_dates,
        }

    # -- content sidecar (planned pages, assignments, snapshots) -------------

    @app.get("/api/content/migration/preview")
    def content_migration_preview(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(ContentService(project).preview_native_targets)

    @app.get("/api/content/pages")
    def content_pages(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(ContentService(project).list_pages)

    @app.get("/api/content/pages/{page_id}")
    def content_page(request: Request, page_id: str):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(ContentService(project).get_page, page_id)

    @app.post("/api/content/pages", dependencies=content_writable)
    def content_page_create(
        request: Request,
        title: str = Form(""),
        target_url: str = Form(""),
        language: str = Form(""),
        page_type: str = Form("editorial-article"),
    ):
        with _open(request.app.state.kap_path, readonly=False) as project:
            page = _call(
                ContentService(project).create_page,
                title=title,
                target_url=target_url,
                language=language,
                page_type=page_type,
            )
            registry = ContentService(project).list_pages()
        return {
            "ok": True,
            "page": page,
            "registryRevision": registry["registryRevision"],
        }

    @app.post("/api/content/pages/{page_id}/assignments", dependencies=content_writable)
    def content_assign(
        request: Request,
        page_id: str,
        group_id: int | None = Form(None),
        row_ids: str = Form(""),
        tab_id: int | None = Form(None),
        reason: str = Form(""),
    ):
        rows = [
            int(value)
            for value in re.split(r"[,;\s]+", row_ids.strip())
            if value.isdigit()
        ]
        if group_id is None and not rows:
            raise WebError("Укажите results-группу или строки", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            service = ContentService(project)
            if group_id is not None:
                page = _call(
                    service.assign_group, page_id, group_id, tab_id=tab_id
                )
            else:
                page = _call(
                    service.assign_rows, page_id, rows, reason=reason
                )
            registry = service.list_pages()
        return {
            "ok": True,
            "page": page,
            "registryRevision": registry["registryRevision"],
        }

    @app.post("/api/content/pages/{page_id}/snapshot", dependencies=content_writable)
    def content_snapshot_build(
        request: Request,
        page_id: str,
        engine: str = Form("google"),
        depth: int = Form(20),
        references: int = Form(10),
    ):
        if depth <= 0:
            raise WebError("Глубина SERP должна быть положительной", 400)
        engine_name = _normalize_engine(engine)
        with _open(request.app.state.kap_path, readonly=False) as project:
            snapshot = _call(
                ContentService(project).build_snapshot,
                page_id,
                engine=engine_name,
                depth=depth,
                references=references,
            )
        return snapshot

    @app.get("/api/content/pages/{page_id}/snapshot")
    def content_snapshot_latest(request: Request, page_id: str):
        with _open(request.app.state.kap_path, readonly=True) as project:
            snapshot = _call(ContentService(project).latest_snapshot, page_id)
        return snapshot or {"status": "NO_SNAPSHOT", "pageId": page_id}

    @app.get("/api/content/snapshots/{snapshot_id}")
    def content_snapshot(request: Request, snapshot_id: str):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(ContentService(project).read_snapshot, snapshot_id)

    @app.get("/api/content/tasks")
    def content_tasks(request: Request, page_id: str = ""):
        with _open(request.app.state.kap_path, readonly=True) as project:
            payload = _call(
                TaskService(project).list_tasks, page_id.strip() or None
            )
        payload["detached"] = list(request.app.state.detached_content)
        return payload

    @app.get("/api/content/reader/capabilities")
    def content_reader_capabilities(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(TaskService(project).reader_capabilities)

    @app.get("/api/content/llm/profile")
    def content_llm_profile_read(request: Request):
        from keyassort.content_llm import (
            LLMProfileError,
            profile_digest,
            profile_from_mapping,
            resolve_secret,
        )

        raw = request.app.state.llm_profile_store.load()
        if raw is None:
            return {"configured": False, "profile": None}
        try:
            profile = profile_from_mapping(raw)
            resolve_secret(profile)
            secret_available = True
        except (LLMProfileError, ValueError):
            secret_available = False
        return {
            "configured": True,
            "profile": raw,
            "profileDigest": profile_digest(profile) if 'profile' in locals() else None,
            "secretAvailable": secret_available,
            "capabilities": {
                "transport": "chat-completions",
                "model": profile.model if 'profile' in locals() else None,
                "endpoint": profile.endpoint() if 'profile' in locals() else None,
            },
        }

    @app.post("/api/content/llm/profile", dependencies=content_writable)
    def content_llm_profile_save(
        request: Request,
        base_url: str = Form(...),
        model: str = Form(...),
        secret_ref: str = Form(""),
        secret: str = Form(""),
        secret_name: str = Form("default"),
        timeout_seconds: float = Form(120),
        max_output_tokens: int = Form(4096),
        context_window_tokens: int | None = Form(None),
        temperature: float | None = Form(None),
        allow_loopback: str = Form(""),
        input_token_bound: int | None = Form(None),
    ):
        from keyassort.content_llm import LLMProfileError, profile_from_mapping
        from keyassort.content_secret import SecretStore, SecretStoreError

        if secret.strip():
            name = secret_name.strip() or "default"
            try:
                SecretStore().set(name, secret.strip())
            except SecretStoreError as exc:
                raise WebError(str(exc), 400) from exc
            secret_ref = f"os:{name}"
        profile = {
            "base_url": base_url.strip(),
            "model": model.strip(),
            "secret_ref": secret_ref.strip(),
            "timeout_seconds": float(timeout_seconds),
            "max_output_tokens": int(max_output_tokens),
            "context_window_tokens": context_window_tokens,
            "temperature": temperature,
            "allow_loopback": (
                allow_loopback.strip().lower() in ("1", "true", "on", "yes")
                and bool(getattr(request.app.state, "llm_allow_loopback", False))
            ),
            "input_token_bound": input_token_bound,
        }
        try:
            validated = profile_from_mapping(profile)
        except LLMProfileError as exc:
            raise WebError(str(exc), 400) from exc
        saved = request.app.state.llm_profile_store.save(validated.to_dict())
        return {"ok": True, "profile": saved}

    @app.get("/api/content/sources")
    def content_sources(
        request: Request,
        page_id: str = "",
        task_id: str = "",
        limit: int = 50,
        offset: int = 0,
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(
                SourceStore(project.path).list_sources,
                page_id=page_id.strip(),
                task_id=task_id.strip(),
                limit=limit,
                offset=offset,
            )

    @app.get("/api/content/sources/{source_id}")
    def content_source(
        request: Request,
        source_id: str,
        offset: int = 0,
        limit: int = 4000,
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(
                SourceStore(project.path).read_chunk,
                source_id,
                offset=offset,
                limit=limit,
            )

    @app.get("/api/content/pages/{page_id}/artifacts")
    def content_page_artifacts(
        request: Request,
        page_id: str,
        input_snapshot_id: str = "",
        task_id: str = "",
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(
                ArtifactService(project).read_page,
                page_id,
                input_snapshot_id=input_snapshot_id.strip(),
                task_id=task_id.strip(),
            )

    @app.post("/api/content/pages/{page_id}/artifacts", dependencies=content_writable)
    def content_page_artifact_register(
        request: Request,
        page_id: str,
        kind: str = Form(...),
        filename: str = Form(""),
        content: str = Form(...),
        input_snapshot_id: str = Form(""),
        task_id: str = Form(""),
        commission: str = Form(""),
    ):
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(
                ArtifactService(project).register,
                page_id,
                kind,
                filename,
                content,
                input_snapshot_id=input_snapshot_id.strip(),
                task_id=task_id.strip(),
                commission=commission,
            )

    @app.get("/api/content/artifacts/{version_id}")
    def content_artifact(
        request: Request,
        version_id: str,
        offset: int = 0,
        limit: int = 4000,
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(
                ArtifactService(project).read_content,
                version_id,
                offset=offset,
                limit=limit,
            )

    @app.post("/api/content/pages/{page_id}/export", dependencies=content_writable)
    def content_page_export(
        request: Request,
        page_id: str,
        destination: str = Form(...),
        mode: str = Form("full"),
        task_id: str = Form(""),
        input_snapshot_id: str = Form(""),
    ):
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(
                ExportService(project).export_page,
                page_id,
                destination,
                mode=mode,
                task_id=task_id.strip(),
                input_snapshot_id=input_snapshot_id.strip(),
            )

    @app.get("/api/content/exports")
    def content_exports(request: Request, page_id: str = ""):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(
                ExportService(project).list_exports,
                page_id.strip(),
            )

    @app.get("/api/content/tasks/{task_id}")
    def content_task(request: Request, task_id: str):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(TaskService(project).get_task, task_id)

    @app.get("/api/content/tasks/{task_id}/events")
    def content_task_events(
        request: Request, task_id: str, after: int = 0, limit: int = 200
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(
                TaskService(project).read_events, task_id, after, limit
            )

    @app.post("/api/content/tasks/prepare")
    def content_task_prepare(
        request: Request,
        page_id: str = Form(...),
        goal: str = Form("references"),
        provider: str = Form("jina"),
        commission: str = Form(""),
        execution_mode: str = Form("manual"),
        max_total_tokens: int = Form(0),
        commission_reason: str = Form(""),
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            profile = request.app.state.llm_profile_store.load()
            return _call(
                TaskService(project).prepare,
                page_id,
                goal=goal,
                provider=provider,
                commission_draft=commission.strip().lower()
                in ("1", "true", "on", "yes"),
                execution_mode=execution_mode,
                llm_profile=profile,
                max_total_tokens=max_total_tokens,
                commission_reason=commission_reason,
            )

    @app.post("/api/content/tasks", dependencies=content_writable)
    def content_task_start(
        request: Request,
        page_id: str = Form(...),
        goal: str = Form("references"),
        provider: str = Form("jina"),
        commission: str = Form(""),
        idempotency_key: str = Form(""),
        plan_digest: str = Form(...),
        input_snapshot_id: str = Form(""),
        page_record_revision: int | None = Form(None),
        execution_mode: str = Form("manual"),
        max_total_tokens: int = Form(0),
        commission_reason: str = Form(""),
    ):
        with _open(request.app.state.kap_path, readonly=False) as project:
            profile = request.app.state.llm_profile_store.load()
            return _call(
                TaskService(project).start,
                page_id,
                goal=goal,
                provider=provider,
                commission_draft=commission.strip().lower()
                in ("1", "true", "on", "yes"),
                idempotency_key=idempotency_key,
                expected_plan_digest=plan_digest,
                expected_input_snapshot_id=input_snapshot_id,
                expected_page_record_revision=page_record_revision,
                execution_mode=execution_mode,
                llm_profile=profile,
                max_total_tokens=max_total_tokens,
                commission_reason=commission_reason,
            )

    @app.post("/api/content/tasks/{task_id}/pause", dependencies=content_writable)
    def content_task_pause(request: Request, task_id: str):
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(TaskService(project).request_pause, task_id)

    @app.post("/api/content/tasks/{task_id}/cancel", dependencies=content_writable)
    def content_task_cancel(request: Request, task_id: str):
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(TaskService(project).request_cancel, task_id)

    @app.post("/api/content/tasks/{task_id}/resume", dependencies=content_writable)
    def content_task_resume(request: Request, task_id: str):
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(TaskService(project).resume, task_id)

    @app.post("/api/content/tasks/{task_id}/recover", dependencies=content_writable)
    def content_task_recover(
        request: Request,
        task_id: str,
        action: str = Form(...),
        attempt_id: str = Form(""),
        candidate_url: str = Form(""),
        reason: str = Form(""),
        allow_paid: str = Form(""),
        expected_job_revision: int | None = Form(None),
        version_digest: str = Form(""),
    ):
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(
                TaskService(project).recover,
                task_id,
                action,
                attempt_id=attempt_id,
                candidate_url=candidate_url,
                reason=reason,
                allow_paid=allow_paid.strip().lower()
                in ("1", "true", "on", "yes"),
                expected_job_revision=expected_job_revision,
                version_digest=version_digest,
            )

    def _batch_request(
        request: Request,
        page_ids: str,
        goal: str,
        provider: str,
        max_total_tokens: int,
        commission: str,
        idempotency_key: str,
    ):
        from keyassort.content_llm import profile_digest, profile_from_mapping

        raw_profile = request.app.state.llm_profile_store.load()
        if raw_profile is None:
            raise WebError("Сначала сохраните профиль ИИ", 400)
        profile = profile_from_mapping(raw_profile)
        try:
            values = json.loads(page_ids)
            if not isinstance(values, list):
                raise ValueError
        except (json.JSONDecodeError, ValueError):
            values = [item.strip() for item in page_ids.split(",") if item.strip()]
        if not values:
            raise WebError("Выберите хотя бы одну страницу", 400)
        with _open(request.app.state.kap_path, readonly=True) as project:
            content = ContentService(project)
            pages = []
            for page_id in values:
                snapshot = content.latest_snapshot(str(page_id))
                if snapshot is None:
                    raise WebError(f"Для страницы нет снимка: {page_id}", 400)
                page = content.get_page(str(page_id))
                pages.append(
                    {
                        "pageId": str(page_id),
                        "pageTitle": page.get("workingTitle"),
                        "inputSnapshotId": snapshot.get("inputSnapshotId"),
                        "pageRecordRevision": snapshot.get("pageRecordRevision"),
                    }
                )
            service = BatchService(project)
            return service.prepare(
                pages,
                goal=goal,
                provider=provider,
                profile_digest=profile_digest(profile),
                secret_ref=profile.secret_ref,
                max_total_tokens=max_total_tokens,
                commission_draft=commission.strip().lower()
                in ("1", "true", "on", "yes"),
                idempotency_key=idempotency_key,
                profile=profile.nonsecret(),
            )

    @app.post("/api/content/batches/prepare", dependencies=content_writable)
    def content_batch_prepare(
        request: Request,
        page_ids: str = Form(...),
        goal: str = Form("draft"),
        provider: str = Form("jina"),
        max_total_tokens: int = Form(0),
        commission: str = Form(""),
        idempotency_key: str = Form(""),
    ):
        return _call(
            _batch_request,
            request,
            page_ids,
            goal,
            provider,
            max_total_tokens,
            commission,
            idempotency_key,
        )

    @app.post("/api/content/batches", dependencies=content_writable)
    def content_batch_start(
        request: Request,
        page_ids: str = Form(...),
        goal: str = Form("draft"),
        provider: str = Form("jina"),
        max_total_tokens: int = Form(0),
        commission: str = Form(""),
        idempotency_key: str = Form(""),
        plan_digest: str = Form(...),
    ):
        preview = _call(
            _batch_request,
            request,
            page_ids,
            goal,
            provider,
            max_total_tokens,
            commission,
            idempotency_key,
        )
        with _open(request.app.state.kap_path, readonly=False) as project:
            return _call(
                BatchService(project).start,
                preview["plan"],
                expected_plan_digest=plan_digest,
                idempotency_key=idempotency_key,
            )

    @app.get("/api/content/batches")
    def content_batches(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(BatchService(project).list)

    @app.get("/api/content/batches/{batch_id}")
    def content_batch(request: Request, batch_id: str):
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _call(BatchService(project).get, batch_id)

    @app.post("/api/content/batches/{batch_id}/{action}", dependencies=content_writable)
    def content_batch_control(request: Request, batch_id: str, action: str):
        if action not in ("pause", "cancel", "resume"):
            raise WebError("unknown batch action", 404)
        with _open(request.app.state.kap_path, readonly=False) as project:
            service = BatchService(project)
            return _call(getattr(service, action), batch_id)

    @app.get("/api/workspace/phrases")
    def workspace_phrases(
        request: Request,
        tab: str = "clusters",
        group_id: int = -1,
        limit: int = 500,
        offset: int = 0,
        search: str = "",
        tab_id: int | None = None,
        hidden: int = 0,
        engine: str = "google",
        filter: str = "",
        op: str = "contains",
        words: int = 0,
        history_column: str = "",
    ):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        limit = max(1, min(int(limit or 500), 1000))
        offset = max(0, int(offset or 0))
        engine_name = _normalize_engine(engine)
        needle = filter if filter.strip() else search
        with _open(request.app.state.kap_path, readonly=True) as project:
            resolved = _resolve_tab_id(project.connection, tab, tab_id)
            phrases, total = _workspace_phrase_rows(
                project, tab, resolved, int(group_id), needle.strip(), limit, offset,
                include_hidden=bool(hidden), engine=engine_name,
                search_op=op, min_words=words, history_column=history_column,
            )
        return {
            "tab": tab,
            "tab_id": resolved,
            "group_id": int(group_id),
            "engine": engine_name,
            "phrases": phrases,
            "total": total,
            "limit": limit,
            "offset": offset,
            "filtered": _text_filter(needle, op, words) is not None,
        }

    @app.get("/api/workspace/tabs")
    def workspace_tabs(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            tabs = _pane_tabs(project)
            active = {
                pane: _resolve_tab_id(project.connection, pane, None) for pane in TABS
            }
        return {"tabs": tabs, "active": active}

    @app.post("/api/workspace/tabs", dependencies=writable)
    def workspace_create_tab(request: Request, pane: str = Form(...), name: str = Form("")):
        if pane not in TABS:
            raise WebError(f"Неизвестная панель: {pane}", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            rows = _tab_rows(conn, pane)
            numbers = []
            for row in rows:
                suffix = row["name"].strip().removeprefix("Вкладка")
                numbers.append(int(suffix) if suffix.isdigit() else 1)
            label = name.strip() or f"Вкладка{max(numbers, default=0) + 1}"
            position = max((row["position"] for row in rows), default=-1) + 1
            cursor = conn.execute(
                "INSERT INTO Tabs (Name, TypeTab, URLforClustering, Disabled, Position) "
                "VALUES (?, ?, '', 0, ?)",
                (label, TAB_TYPES[pane], position),
            )
            conn.commit()
            tab_id = int(cursor.lastrowid or 0)
        return {"ok": True, "id": tab_id, "name": label, "pane": pane, "position": position}

    @app.post("/api/workspace/tabs/{tab_id}/rename", dependencies=writable)
    def workspace_rename_tab(request: Request, tab_id: int, name: str = Form(...)):
        clean = name.strip()
        if not clean:
            raise WebError("Название вкладки не может быть пустым", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            if conn.execute("SELECT 1 FROM Tabs WHERE id = ?", (int(tab_id),)).fetchone() is None:
                raise WebError(f"Вкладка {tab_id} не найдена", 404)
            conn.execute("UPDATE Tabs SET Name = ? WHERE id = ?", (clean, int(tab_id)))
            conn.commit()
        return {"ok": True, "id": int(tab_id), "name": clean}

    @app.post("/api/workspace/tabs/{tab_id}/delete", dependencies=writable)
    def workspace_delete_tab(request: Request, tab_id: int):
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            row = conn.execute(
                "SELECT TypeTab FROM Tabs WHERE id = ?", (int(tab_id),)
            ).fetchone()
            if row is None:
                raise WebError(f"Вкладка {tab_id} не найдена", 404)
            active = [
                item
                for item in _tab_rows(conn)
                if item["type"] == int(row[0]) and not item["disabled"]
            ]
            if len(active) <= 1:
                raise WebError("Нельзя удалить последнюю вкладку", 400)
            # The oracle keeps the row and marks it disabled (flags 1, 1).
            conn.execute("UPDATE Tabs SET Disabled = 1 WHERE id = ?", (int(tab_id),))
            conn.commit()
        return {"ok": True, "id": int(tab_id)}

    @app.get("/api/workspace/columns")
    def workspace_columns(request: Request, tab: str = "clusters", tab_id: int | None = None):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        with _open(request.app.state.kap_path, readonly=True) as project:
            resolved = _resolve_tab_id(project.connection, tab, tab_id)
            columns = _workspace_columns(project.connection, resolved)
            widths = _workspace_widths(project.connection, tab)
        return {
            "tab": tab,
            "tab_id": resolved,
            "columns": columns,
            "widths": widths,
        }

    @app.post("/api/workspace/column-width", dependencies=writable)
    def workspace_column_width(
        request: Request,
        tab: str = Form(...),
        key: str = Form(...),
        width: int = Form(...),
    ):
        """Persist a resized column width in the vendor ``Properties`` keys."""
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        width = max(30, min(2000, int(width)))
        with _open(request.app.state.kap_path, readonly=False) as project:
            if key not in set(_managed_column_keys(project.connection)) | {"name", "strength"}:
                raise WebError(f"Неизвестный столбец: {key}", 400)
            property_name = _write_workspace_width(
                project.connection, tab, key, width
            )
        return {
            "ok": True,
            "tab": tab,
            "key": key,
            "width": width,
            "property": property_name,
        }


    @app.post("/api/workspace/columns", dependencies=writable)
    def workspace_save_columns(
        request: Request,
        tab: str = Form("clusters"),
        tab_id: int = Form(...),
        visible: str = Form(""),
    ):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        keys = [item.strip() for item in visible.split(",") if item.strip()]
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            unknown = [key for key in keys if key not in set(_managed_column_keys(conn))]
            if unknown:
                raise WebError(f"Неизвестный столбец: {', '.join(unknown)}", 400)
            if conn.execute("SELECT 1 FROM Tabs WHERE id = ?", (int(tab_id),)).fetchone() is None:
                raise WebError(f"Вкладка {tab_id} не найдена", 404)
            _call(_write_workspace_columns, conn, int(tab_id), keys)
        return {"ok": True, "tab_id": int(tab_id), "visible": keys}

    @app.post("/api/workspace/column-order", dependencies=writable)
    def workspace_column_order(
        request: Request,
        tab: str = Form("clusters"),
        tab_id: int = Form(...),
        order: str = Form(""),
    ):
        """Persist the drag-reordered header sequence of one tab.

        Mirrors the vendor table where a header can be dragged left/right;
        the order lands in ``ColumnsSettingsByTabs.Position``.
        """
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        keys = [item.strip() for item in order.split(",") if item.strip()]
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            unknown = [key for key in keys if key not in set(_managed_column_keys(conn))]
            if unknown:
                raise WebError(f"Неизвестный столбец: {', '.join(unknown)}", 400)
            if conn.execute("SELECT 1 FROM Tabs WHERE id = ?", (int(tab_id),)).fetchone() is None:
                raise WebError(f"Вкладка {tab_id} не найдена", 404)
            _write_workspace_column_order(conn, int(tab_id), keys)
        return {"ok": True, "tab_id": int(tab_id), "order": keys}

    @app.post("/api/workspace/column-operation", dependencies=writable)
    def workspace_column_operation(
        request: Request,
        key: str = Form(...),
        operation: str = Form(""),
    ):
        """Store the Σ dialog choice («Сумма»/«Среднее»/«Минимум»/«Максимум»)."""
        if key not in COLUMN_KEYS:
            raise WebError(f"Неизвестный столбец: {key}", 400)
        operation = operation.strip().lower()
        if operation and operation not in COLUMN_OPERATIONS:
            raise WebError(f"Неизвестная операция: {operation}", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            _call(_write_column_operation, project.connection, key, operation)
        return {"ok": True, "key": key, "operation": operation}

    @app.get("/api/workspace/params-settings")
    def workspace_params_settings(request: Request):
        """Список параметрических колонок с их ``ColumnsSettings.ParamType``."""
        with _open(request.app.state.kap_path, readonly=True) as project:
            columns = _parameter_columns(project)
        return {"columns": columns}

    @app.post("/api/workspace/params-settings", dependencies=writable)
    def workspace_save_params_settings(
        request: Request,
        settings: str = Form("{}"),
    ):
        """Сохранить data-type override колонок в ``ColumnsSettings.ParamType``."""
        try:
            payload = json.loads(settings or "{}")
        except ValueError as exc:
            raise WebError("Некорректные настройки параметров", 400) from exc
        if not isinstance(payload, dict):
            raise WebError("Некорректные настройки параметров", 400)
        updated = 0
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            for name, raw_type in payload.items():
                key = str(name or "").strip().upper()
                kind = str(raw_type or "").strip().casefold()
                if kind in ("num", "numeric", "числовое", "числовой"):
                    param_type = "числовое"
                elif kind in ("str", "string", "строковое", "строковый"):
                    param_type = "строковое"
                else:
                    raise WebError(f"Неизвестный тип данных: {raw_type}", 400)
                if not key:
                    continue
                cursor = conn.execute(
                    "UPDATE ColumnsSettings SET ParamType = ? WHERE NameIn = ?",
                    (param_type, key),
                )
                if not cursor.rowcount:
                    raise WebError(f"Столбец {key} не найден в ColumnsSettings", 404)
                updated += 1
            conn.commit()
        return {"ok": True, "updated": updated}

    @app.get("/api/workspace/save-as")
    def workspace_save_as(request: Request, name: str = ""):
        """Download a consistent copy of the project under ``name``.

        The oracle's only explicit save command is «Сохранить проект как…»;
        the web UI hands the browser a copy instead of opening a second
        project the server would have to track.  The SQLite backup API gives
        a snapshot even if another request is writing at the same time.
        """
        source: Path = request.app.state.kap_path
        # The name only labels the download: no directory is ever written.
        clean = Path(name.replace("\\", "/").strip()).name.strip()
        if clean in ("", ".", "..", ".kap"):
            clean = source.stem + ".kap"
        elif not clean.lower().endswith(".kap"):
            clean += ".kap"
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-save-as-", suffix=".kap")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with _open(source, readonly=True) as project:
                target = sqlite3.connect(str(tmp_path))
                try:
                    project.connection.backup(target)
                finally:
                    target.close()
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        return FileResponse(
            tmp_path,
            media_type="application/octet-stream",
            filename=clean,
            background=BackgroundTask(_cleanup, tmp_path),
        )

    @app.post("/api/workspace/new", dependencies=writable)
    def workspace_new(
        request: Request, path: str = Form(...), overwrite: bool = Form(False)
    ):
        """Create a vendor-seeded project and switch the server onto it.

        ``path`` is absolute or relative to the directory of the project the
        server was started with, so a bare file name lands next to it like the
        oracle's «Создать новый проект» save dialog.  The endpoint creates the
        file through :meth:`KapProject.create` (full 21-table schema plus the
        oracle seed) and only then repoints ``app.state.kap_path``.
        """
        raw = path.strip().strip('"')
        if not raw:
            raise WebError("Укажите путь к новому проекту", 400)
        target = Path(raw).expanduser()
        if not target.is_absolute():
            target = request.app.state.kap_path.parent / target
        target = target.resolve()
        if target.suffix.lower() != ".kap":
            raise WebError("Файл проекта должен иметь расширение .kap", 400)
        if not target.parent.is_dir():
            raise WebError(f"Папка не найдена: {target.parent}", 400)
        _call(KapProject.create, target, overwrite=overwrite).close()
        # ponytail: the switch is process-wide (app.state.kap_path).  Every
        # endpoint opens the file per request, so no connection leaks over; a
        # request already in flight finishes on the old project, and the page
        # reload is what refreshes the title bar.  Multi-client servers would
        # need a project per session instead.
        request.app.state.kap_path = target
        rebind_content_worker(request.app, target)
        return {"ok": True, "path": str(target)}

    @app.post("/api/workspace/browse-project", dependencies=writable)
    def workspace_browse_project(request: Request):
        """Open the native Windows file dialog on the machine running the UI.

        A browser ``<input type=file>`` intentionally hides the absolute path,
        so the old dialog only received ``project.kap`` and the server could
        not find it.  This local-only app can ask the OS directly and return
        the real path for the normal «Открыть проект» call.
        """
        initial = str(Path(request.app.state.kap_path).parent).replace("'", "''")
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            "$d.Title = 'Открыть проект KeyAssort'; "
            "$d.Filter = 'Проект KeyAssort (*.kap)|*.kap|Все файлы (*.*)|*.*'; "
            f"$d.InitialDirectory = '{initial}'; "
            "if ($d.ShowDialog() -eq 'OK') { Write-Output $d.FileName }"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", script],
                capture_output=True,
                text=True,
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise WebError(f"Не удалось открыть диалог: {exc}", 500) from exc
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "").strip()
            raise WebError(
                "Не удалось открыть диалог выбора файла" + (f": {message}" if message else ""),
                500,
            )
        return {"path": result.stdout.strip().strip('"')}

    @app.post("/api/workspace/open", dependencies=writable)
    def workspace_open(request: Request, path: str = Form(...)):
        """Open an existing project and switch the server onto it.

        Mirrors the oracle's «Открыть проект»: the path is absolute or
        relative to the current project's directory.  The file is validated
        by opening it read-only (the constructor rejects databases without
        the vendor tables) before ``app.state.kap_path`` is repointed.
        """
        raw = path.strip().strip('"')
        if not raw:
            raise WebError("Укажите путь к проекту", 400)
        target = Path(raw).expanduser()
        if not target.is_absolute():
            target = request.app.state.kap_path.parent / target
        target = target.resolve()
        if target.suffix.lower() != ".kap":
            raise WebError("Файл проекта должен иметь расширение .kap", 400)
        if not target.is_file():
            raise WebError(f"Файл не найден: {target}", 400)
        try:
            with _open(target, readonly=True):
                pass
        except _CORE_ERRORS as exc:
            raise WebError(_error_text(exc), 400) from exc
        request.app.state.kap_path = target
        rebind_content_worker(request.app, target)
        return {"ok": True, "path": str(target)}

    @app.post("/api/workspace/import/text", dependencies=writable)
    def workspace_import_text(
        request: Request,
        text: str = Form(""),
        clear: bool = Form(False),
        tab_id: int = Form(0),
        grouped: int = Form(0),
    ):
        """Import a pasted phrase list into the left pane.

        Mirrors ``frmImportFromBuffer``: one phrase per line, blank lines are
        skipped, duplicates are reported instead of inserted twice.  ``clear``
        is the oracle's «Да» (replace everything on the tab) and is only sent
        after the user confirms the pre-import prompt.  ``tab_id`` is the
        target left tab («Сбор подсказок» спрашивает вкладку).

        ``grouped=1`` — формат «Группа:фраза» из окна подсказок: каждая
        новая группа создаётся в корне вкладки, фразы ложатся в неё
        (``Phrases.Cluster``), как в оракуле (``PhraseParse.GroupName``).
        """
        lines = [line.strip() for line in text.splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            raise WebError("Список фраз пуст", 400)
        entries: list[tuple[str, str]] = []
        if grouped:
            for line in lines:
                name, sep, body = line.partition(":")
                if sep and body.strip():
                    entries.append((name.strip(), body.strip()))
                else:
                    entries.append(("", line))
        else:
            entries = [("", line) for line in lines]
        added_total = 0
        skipped_total = 0
        group_cache: dict[str, int] = {}
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            target_tab = int(tab_id or 1)
            for group_name, phrase_text in entries:
                group_id: int | None = None
                if group_name:
                    group_id = group_cache.get(group_name)
                    if group_id is None:
                        found = conn.execute(
                            "SELECT Id FROM Clusters WHERE Name = ? AND ParentID = 0",
                            (crypto.encrypt(group_name),),
                        ).fetchone()
                        group_id = (
                            int(found[0])
                            if found is not None
                            else int(
                                _call(project.create_group, group_name, 0, "clusters")
                            )
                        )
                        group_cache[group_name] = group_id
                result = _call(
                    project.add_left_phrases,
                    [phrase_text],
                    clear=bool(clear),
                    tab_id=target_tab,
                    group_id=group_id,
                )
                added_total += int(result["added"])
                skipped_total += int(result["skipped"])
        return {"ok": True, "added": added_total, "skipped": skipped_total}

    @app.post("/api/workspace/import/phrases", dependencies=writable)
    def workspace_import_phrases(
        request: Request,
        path: str = Form(...),
        encoding: str = Form("utf-8"),
        clear: bool = Form(False),
    ):
        """Import a TXT/CSV/XLSX phrase file into the left pane.

        The oracle asks for UTF-8 or Win-1251 before reading a TXT; the same
        choice is passed here.  Relative paths resolve against the current
        project directory, like «Открыть проект».
        """
        raw = path.strip().strip('"')
        if not raw:
            raise WebError("Укажите путь к файлу", 400)
        target = Path(raw).expanduser()
        if not target.is_absolute():
            target = request.app.state.kap_path.parent / target
        target = target.resolve()
        if not target.is_file():
            raise WebError(f"Файл не найден: {target}", 400)
        if target.suffix.lower() not in (".txt", ".text", ".csv", ".tsv", ".xlsx"):
            raise WebError("Ожидается TXT, CSV или XLSX", 400)
        enc = "cp1251" if str(encoding).lower() in ("cp1251", "win-1251", "windows-1251") else "utf-8-sig"
        with _open(request.app.state.kap_path, readonly=False) as project:
            result = _call(
                project.import_phrases,
                target,
                None,
                encoding=enc,
                clear=bool(clear),
            )
        return {"ok": True, **{k: result[k] for k in ("added", "skipped")}}

    # -- T-04: «Файл с параметрами (*.xlsx,*.csv)» ------------------------

    @app.post("/api/workspace/import/params/inspect")
    async def workspace_import_params_inspect(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
        header: int = Form(1),
        delimiter: str = Form(";"),
        encoding: str = Form("utf-8"),
    ):
        """Describe a «Файл с параметрами» upload for the wizard.

        Mirrors ``frmImport``: columns with detected ``STR``/``NUM`` types,
        suggested phrase/structure columns and the project's existing
        parameter columns for the «Соответствие столбцов» tab.  Nothing is
        written to the project.
        """
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-params-",
            allowed=(".csv", ".tsv", ".xlsx", ".xlsm"),
        ) as source:
            payload = _call(
                importer.inspect_param_file,
                source,
                delimiter=_import_delimiter(delimiter),
                encoding=_import_encoding(encoding),
                header=bool(int(header or 0)),
            )
            source_name = source.name
        preview = dict(payload)
        preview["file"] = source_name
        preview["row_count"] = len(payload.get("rows") or [])
        preview["rows"] = (payload.get("rows") or [])[:50]
        if not preview.get("columns"):
            raise WebError("Файл пуст: в нём нет столбцов", 400)
        with _open(request.app.state.kap_path, readonly=True) as project:
            preview["existing_columns"] = _parameter_columns(project)
        return preview

    @app.post("/api/workspace/import/params", dependencies=writable)
    async def workspace_import_params(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
        header: int = Form(1),
        delimiter: str = Form(";"),
        encoding: str = Form("utf-8"),
        phrase_column: int = Form(0),
        structure_column: str = Form(""),
        structure_path: str = Form(""),
        target: str = Form("left"),
        group_id: int = Form(0),
        update_params: int = Form(0),
        update_structure: int = Form(0),
        clear: int = Form(0),
        clear_append: int = Form(0),
        param_mapping: list[str] | None = Form(default=None),
        param_columns: list[int] | None = Form(default=None),
        type_overrides: list[str] | None = Form(default=None),
    ):
        """Import phrases/parameters/structure from a CSV/XLSX file.

        ``param_mapping`` entries are ``"<file index>:<P_S#/P_N#|auto|none>"``;
        ``param_columns`` is the shorter form (auto assignment by detected
        type).  Auto names use the first free ``P_S1..P_S10``/``P_N1..P_N10``
        slot, so existing project columns are never overwritten by accident.
        ``clear=1`` is the oracle's «Да» in the pre-import prompt and purges
        the left-pane phrases before the import (public ``add_left_phrases``).
        ``clear_append=1`` — оракульный ``ParamsImport.IsRemoveOld``: очистить
        прежние значения импортируемых параметров перед записью.
        ``type_overrides`` — ``"<P_S#|P_N#>:<NUM|STR>"`` из таблицы
        «Соответствие столбцов»; выбор сохраняется в ``ColumnsSettings``.
        """
        goal = _import_target(target)
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-params-",
            allowed=(".csv", ".tsv", ".xlsx", ".xlsm"),
        ) as source:
            info = _call(
                importer.inspect_param_file,
                source,
                delimiter=_import_delimiter(delimiter),
                encoding=_import_encoding(encoding),
                header=bool(int(header or 0)),
            )
            columns = list(info.get("columns") or [])
            width = len(columns)
            if not width:
                raise WebError("Файл пуст: в нём нет столбцов", 400)
            phrase_index = int(phrase_column or 0)
            if phrase_index < 0 or phrase_index >= width:
                raise WebError("Столбец с фразой вне файла", 400)
            structure_index: int | None = None
            raw_structure = _form_text(structure_column)
            if raw_structure:
                if not raw_structure.isdigit():
                    raise WebError("Столбец структуры должен быть числом", 400)
                structure_index = int(raw_structure)
                if structure_index < 0 or structure_index >= width:
                    raise WebError("Столбец структуры вне файла", 400)
                if structure_index == phrase_index:
                    raise WebError("Столбец структуры совпадает со столбцом фразы", 400)
            mapping: dict[int, str] = {}
            autos: list[int] = []
            for spec in param_mapping or []:
                raw = _form_text(spec)
                if not raw:
                    continue
                left, _sep, right = raw.partition(":")
                if not left.strip().isdigit():
                    raise WebError(f"Некорректное соответствие столбца: {raw}", 400)
                index = int(left)
                if index < 0 or index >= width:
                    raise WebError(f"Столбец параметра {index} вне файла", 400)
                if index in (phrase_index, structure_index):
                    continue
                label = right.strip().upper()
                if label in ("", "AUTO", "АВТО"):
                    autos.append(index)
                elif label in ("NONE", "-", "НЕТ"):
                    continue
                elif re.fullmatch(r"P_[SN](?:10|[1-9])", label) is None:
                    raise WebError(f"Некорректный столбец параметра: {label}", 400)
                else:
                    mapping[index] = label
            for value in param_columns or []:
                index = int(value)
                if index < 0 or index >= width:
                    raise WebError(f"Столбец параметра {index} вне файла", 400)
                if index in (phrase_index, structure_index):
                    continue
                autos.append(index)
            names: dict[str, str] = {}
            kinds: dict[str, str] = {}
            with _open(request.app.state.kap_path, readonly=False) as project:
                used = {column["name"].upper() for column in _parameter_columns(project)}

                def allocate(kind: str) -> str:
                    for number in range(1, 11):
                        candidate = f"{kind}{number}"
                        if candidate not in used:
                            used.add(candidate)
                            return candidate
                    raise WebError(
                        "Свободных столбцов параметров не осталось (P_S1..P_S10)",
                        400,
                    )

                for index in autos:
                    if index in mapping:
                        continue
                    kind = (
                        "P_N"
                        if columns[index].get("detected_type") == "NUM"
                        else "P_S"
                    )
                    mapping[index] = allocate(kind)
                seen: dict[str, int] = {}
                for index, label in sorted(mapping.items()):
                    if label in seen:
                        raise WebError(
                            f"Столбец {label} выбран для двух колонок файла", 400
                        )
                    seen[label] = index
                    names[label] = str(columns[index].get("header") or label)
                    kinds[label] = (
                        "числовое"
                        if columns[index].get("detected_type") == "NUM"
                        else "строковое"
                    )
                forced: set[str] = set()
                for spec in type_overrides or []:
                    raw = _form_text(spec)
                    if not raw:
                        continue
                    label, _sep, kind = raw.partition(":")
                    label = label.strip().upper()
                    kind_value = kind.strip().casefold()
                    if label.isdigit() and int(label) in mapping:
                        label = mapping[int(label)]
                    if label not in seen:
                        continue
                    if kind_value in ("num", "numeric", "числовое", "числовой"):
                        kinds[label] = "числовое"
                    elif kind_value in ("str", "string", "строковое", "строковый"):
                        kinds[label] = "строковое"
                    else:
                        raise WebError(
                            f"Неизвестный тип данных: {kind.strip()}", 400
                        )
                    forced.add(label)
                fixed_path = _form_text(structure_path)
                rows: list[dict[str, Any]] = []
                for raw_row in info.get("rows") or []:
                    phrase = (
                        raw_row[phrase_index] if phrase_index < len(raw_row) else None
                    )
                    params: dict[str, Any] = {}
                    for index, label in mapping.items():
                        if index >= len(raw_row):
                            continue
                        value = raw_row[index]
                        if value is None:
                            continue
                        if isinstance(value, str) and not value.strip():
                            continue
                        params[label] = value
                    path_value = fixed_path
                    if not path_value and structure_index is not None:
                        if structure_index < len(raw_row):
                            value = raw_row[structure_index]
                            path_value = "" if value is None else str(value)
                    rows.append(
                        {
                            "phrase": "" if phrase is None else str(phrase),
                            "params": params,
                            "structure": path_value,
                        }
                    )
                if not rows:
                    raise WebError("В файле нет строк с данными", 400)
                cleared = False
                if bool(int(clear or 0)) and goal == "left":
                    _call(project.add_left_phrases, [], clear=True)
                    cleared = True
                parent = int(group_id or 0)
                result = _call(
                    project.import_param_rows,
                    rows,
                    target=goal,
                    group_id=parent if goal == "left" else (parent or None),
                    pr_update_params=bool(int(update_params or 0)),
                    update_structure_on_duplicate=bool(int(update_structure or 0)),
                    param_names=names,
                    param_types=kinds,
                    clear_append=bool(int(clear_append or 0)),
                    clear_columns=sorted(names) if bool(int(clear_append or 0)) else None,
                    update_param_types=bool(forced),
                )
        return {
            "ok": True,
            "target": goal,
            "cleared": cleared,
            "clear_append": bool(int(clear_append or 0)),
            "rows": len(rows),
            **result,
        }

    # -- T-08: «С данными о поисковой выдаче (*.xlsx,*.csv)» --------------

    @app.post("/api/workspace/import/serp/inspect")
    async def workspace_import_serp_inspect(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
        header: int = Form(1),
        delimiter: str = Form(";"),
        encoding: str = Form("utf-8"),
    ):
        """Describe a SERP file: phrase/URL columns and first-row samples."""
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-serp-",
            allowed=(".csv", ".txt", ".tsv", ".xlsx", ".xlsm"),
        ) as source:
            payload = _call(
                serp.inspect_serp_file,
                source,
                delimiter=_import_delimiter(delimiter),
                encoding=_import_encoding(encoding),
                header=bool(int(header or 0)),
            )
            payload["file"] = source.name
        return payload

    @app.post("/api/workspace/import/serp", dependencies=writable)
    async def workspace_import_serp(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
        header: int = Form(1),
        delimiter: str = Form(";"),
        encoding: str = Form("utf-8"),
        phrase_column: str = Form("0"),
        url_column: str = Form(""),
        engine: str = Form("google"),
        replace: int = Form(0),
        top_n: str = Form(""),
    ):
        """Import phrase+URL rows into ``SprUrls``/``UrlsAll``.

        ``phrase_column``/``url_column`` accept an index, a header name or a
        spreadsheet letter.  An empty ``url_column`` lets the backend detect
        the numbered ``URL1..URLn`` columns (or the long-URL column).
        """
        try:
            phrase_spec: int | str = int(phrase_column)
        except (TypeError, ValueError):
            phrase_spec = _form_text(phrase_column) or 0
        url_spec: int | str | None
        raw_url = _form_text(url_column)
        if not raw_url:
            url_spec = None
        else:
            try:
                url_spec = int(raw_url)
            except ValueError:
                url_spec = raw_url
        limit = _form_text(top_n)
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-serp-",
            allowed=(".csv", ".txt", ".tsv", ".xlsx", ".xlsm"),
        ) as source:
            with _open(request.app.state.kap_path, readonly=False) as project:
                summary = _call(
                    serp.import_serp_urls,
                    project,
                    source,
                    phrase_column=phrase_spec,
                    url_column=url_spec,
                    engine=engine,
                    replace=bool(int(replace or 0)),
                    delimiter=_import_delimiter(delimiter),
                    encoding=_import_encoding(encoding),
                    header=bool(int(header or 0)),
                    top_n=int(limit) if limit.isdigit() else None,
                )
        summary["phrases_with_data"] = int(summary.get("phrases_added", 0)) + int(
            summary.get("phrases_existing", 0)
        )
        return {"ok": True, **summary}

    # -- T-09: «Импорт проекта Key Collector 4 (*.kc4)» -------------------

    @app.post("/api/workspace/import/kc4/inspect")
    async def workspace_import_kc4_inspect(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
    ):
        """List KC4 groups, engines and phrase count for the wizard."""
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-kc4-",
            allowed=(".kc4", ".zip", ".xml", ".sqlite", ".db"),
        ) as source:
            imported = _call(formats.read_kc4, source)
            source_name = source.name
        paths = imported.group_paths()
        return {
            "ok": True,
            "file": source_name,
            "container": imported.container,
            "groups": [
                {
                    "id": int(group.id),
                    "parent_id": int(group.parent_id),
                    "name": group.name,
                    "path": paths.get(int(group.id), ""),
                    "sort_order": int(group.sort_order),
                }
                for group in imported.groups
            ],
            "phrases": len(imported.phrases),
            "engines": list(imported.engines),
            "columns": list(imported.columns),
            "warnings": list(imported.warnings),
        }

    @app.post("/api/workspace/import/kc4", dependencies=writable)
    async def workspace_import_kc4(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
        mode: str = Form("right"),
        group_ids: list[int] | None = Form(default=None),
        parent_id: int = Form(0),
        update_params: int = Form(0),
        update_serp: int = Form(0),
        engine_map: list[str] | None = Form(default=None),
    ):
        """Import a KC4 project in ``right``/``left``/``one_list`` mode."""
        engines: dict[str, str] = {}
        for spec in engine_map or []:
            raw = _form_text(spec)
            if not raw:
                continue
            left, sep, right = raw.partition(":")
            if not sep or not left.strip() or not right.strip():
                raise WebError(f"Некорректное соответствие движка: {raw}", 400)
            engines[left.strip()] = right.strip().casefold()
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-kc4-",
            allowed=(".kc4", ".zip", ".xml", ".sqlite", ".db"),
        ) as source:
            with _open(request.app.state.kap_path, readonly=False) as project:
                summary = _call(
                    formats.import_kc4,
                    project,
                    source,
                    int(parent_id or 0),
                    mode=mode,
                    group_ids=[int(value) for value in (group_ids or [])] or None,
                    engine_map=engines or None,
                    update_params=bool(int(update_params or 0)),
                    update_serp=bool(int(update_serp or 0)),
                )
        return {"ok": True, **summary}

    # -- T-10: «Объединение проектов KeyAssort 3.0 (*.kap)» ---------------

    @app.post("/api/workspace/import/merge/inspect")
    def workspace_import_merge_inspect(request: Request, path: str = Form("")):
        """List the source project's tabs before merging."""
        source = _resolve_project_path(request.app.state.kap_path.parent, path)
        if not source.is_file():
            raise WebError(f"Файл не найден: {source}", 400)
        if source.suffix.lower() != ".kap":
            raise WebError("Ожидается проект .kap", 400)
        with _open(source, readonly=True) as project:
            tabs = project.tabs()
            try:
                phrases = int(
                    project.connection.execute(
                        "SELECT count(*) FROM Phrases"
                    ).fetchone()[0]
                )
            except sqlite3.Error:
                phrases = 0
        return {
            "ok": True,
            "file": source.name,
            "path": str(source),
            "tabs": tabs,
            "phrases": phrases,
        }

    @app.post("/api/workspace/import/merge", dependencies=writable)
    def workspace_import_merge(
        request: Request,
        path: str = Form(""),
        tabs: list[int] | None = Form(default=None),
        update_params: int = Form(0),
        flatten: int = Form(0),
    ):
        """Merge selected source tabs into the open project."""
        source = _resolve_project_path(request.app.state.kap_path.parent, path)
        if not source.is_file():
            raise WebError(f"Файл не найден: {source}", 400)
        if source.suffix.lower() != ".kap":
            raise WebError("Ожидается проект .kap", 400)
        chosen = [int(value) for value in (tabs or [])]
        if not chosen:
            raise WebError("Выберите хотя бы одну вкладку", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            with _open(source, readonly=True) as origin:
                summary = _call(
                    formats.merge_projects,
                    project,
                    origin,
                    tabs=chosen,
                    update_params=bool(int(update_params or 0)),
                    flatten=bool(int(flatten or 0)),
                )
        return {"ok": True, **summary}

    # -- T-11: «Структура сайта» ------------------------------------------

    @app.post("/api/workspace/import/structure", dependencies=writable)
    async def workspace_import_structure(
        request: Request,
        file: UploadFile | None = File(default=None),
        path: str = Form(""),
        encoding: str = Form("utf-8"),
        parent_id: int = Form(0),
    ):
        """Import a tab-indented site structure into the results tree."""
        raw_encoding = _form_text(encoding)
        chosen_encoding = (
            None
            if raw_encoding in ("", "auto")
            else _import_encoding(raw_encoding)
        )
        async with _import_source(
            request.app.state.kap_path.parent,
            file,
            path,
            prefix="keyassort-structure-",
            allowed=(".txt", ".text", ".csv", ".tsv"),
        ) as source:
            with _open(request.app.state.kap_path, readonly=False) as project:
                result = _call(
                    formats.import_structure_txt_report,
                    project,
                    source,
                    int(parent_id or 0),
                    encoding=chosen_encoding,
                )
        return {"ok": True, **result}

    @app.post("/api/workspace/visibility", dependencies=writable)
    def workspace_visibility(
        request: Request,
        kind: str = Form(...),
        id: int = Form(...),
        value: str = Form(""),
    ):
        """Flip or set the row visibility flag of one pane.

        The left pane uses ``Phrases.Visible`` / ``Clusters.Visible``; the
        right pane uses ``ResTable.Disabled`` (the oracle's ``ResTreeDisable``).
        An empty ``value`` flips the current flag (the eye button).  The
        ``-1`` "НЕ СГРУППИРОВАНО" bucket always stays visible.
        """
        if kind not in ("phrase", "cluster", "result"):
            raise WebError(f"Неизвестный тип: {kind}", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            if kind == "result":
                row = conn.execute(
                    "SELECT Disabled FROM ResTable WHERE id = ?", (int(id),)
                ).fetchone()
                if row is None:
                    raise WebError(f"Строка {id} не найдена", 404)
                current_visible = not bool(row[0])
                if value.strip() == "":
                    new_visible = not current_visible
                else:
                    new_visible = value.strip().lower() in ("1", "true", "on", "yes")
                conn.execute(
                    "UPDATE ResTable SET Disabled = ? WHERE id = ?",
                    (0 if new_visible else 1, int(id)),
                )
                conn.commit()
                return {"ok": True, "kind": kind, "id": int(id), "visible": new_visible}
            table = "Phrases" if kind == "phrase" else "Clusters"
            row = conn.execute(
                f"SELECT Visible FROM {table} WHERE Id = ?", (int(id),)
            ).fetchone()
            if row is None:
                raise WebError(f"{'Фраза' if kind == 'phrase' else 'Кластер'} {id} не найден", 404)
            current = bool(row[0])
            if value.strip() == "":
                new_value = not current
            else:
                new_value = value.strip().lower() in ("1", "true", "on", "yes")
            if kind == "cluster" and int(id) == -1:
                new_value = True
            conn.execute(
                f"UPDATE {table} SET Visible = ? WHERE Id = ?",
                (1 if new_value else 0, int(id)),
            )
            conn.commit()
        return {"ok": True, "kind": kind, "id": int(id), "visible": new_value}

    @app.post("/api/workspace/marker", dependencies=writable)
    def workspace_marker(
        request: Request,
        phrase_id: int = Form(...),
        value: str = Form(""),
    ):
        """Set or flip ``Phrases.Marker`` for the marker-phrase column."""
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            row = conn.execute(
                "SELECT Marker FROM Phrases WHERE Id = ?", (int(phrase_id),)
            ).fetchone()
            if row is None:
                raise WebError(f"Фраза {phrase_id} не найдена", 404)
            if value.strip() == "":
                new_value = not bool(row[0])
            else:
                new_value = value.strip().lower() in ("1", "true", "on", "yes")
            conn.execute(
                "UPDATE Phrases SET Marker = ? WHERE Id = ?",
                (1 if new_value else 0, int(phrase_id)),
            )
            conn.commit()
        return {"ok": True, "phrase_id": int(phrase_id), "marker": new_value}

    @app.post("/api/workspace/color", dependencies=writable)
    def workspace_color(
        request: Request,
        kind: str = Form(...),
        id: int = Form(...),
        color: int = Form(-1),
    ):
        """Set ``BackColor`` on a cluster, a left-pane phrase or a right-pane row."""
        tables = {"cluster": ("Clusters", "Id"), "phrase": ("Phrases", "Id"), "result": ("ResTable", "id")}
        if kind not in tables:
            raise WebError(f"Неизвестный тип: {kind}", 400)
        if not -1 <= int(color) <= PALETTE_SIZE:
            raise WebError("Цвет вне палитры", 400)
        table, key = tables[kind]
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            if conn.execute(
                f"SELECT 1 FROM {table} WHERE {key} = ?", (int(id),)
            ).fetchone() is None:
                raise WebError(f"Строка {id} не найдена", 404)
            conn.execute(
                f"UPDATE {table} SET BackColor = ? WHERE {key} = ?", (int(color), int(id))
            )
            conn.commit()
        return {"ok": True, "kind": kind, "id": int(id), "color": int(color)}

    @app.post("/api/workspace/compare")
    def workspace_compare(
        request: Request,
        ids: str = Form(...),
        top_n: int = Form(10),
        engine: str = Form("google"),
        sources: str = Form(""),
    ):
        """Compare the SERP tops of 2-10 selected phrases (CLU-13).

        ``sources`` is the explicit list chosen in the dialog
        (``google,yandex``); the comparison never depends on the currently
        active engine.  The legacy single ``engine`` field is kept for old
        callers and used only when ``sources`` is empty.
        """
        phrase_ids = [int(item) for item in ids.replace(" ", "").split(",") if item]
        phrase_ids = list(dict.fromkeys(phrase_ids))
        if not 2 <= len(phrase_ids) <= 10:
            raise WebError("Фраз для сравнения должно быть минимум 2 и максимум 10.", 400)
        depth = max(1, min(int(top_n or 10), 100))
        chosen = _parse_compare_sources(sources)
        with _open(request.app.state.kap_path, readonly=True) as project:
            engine_obj = ClusterEngine(project)
            if chosen:
                results = {
                    name: engine_obj.compare_tops(phrase_ids, depth, engine=name)
                    for name in chosen
                }
                payload: dict[str, Any] = {
                    "top_n": depth,
                    "sources": chosen,
                    "by_source": results,
                }
                for result in results.values():
                    result["matrix"] = _build_compare_matrix(
                        engine_obj, phrase_ids, depth, result
                    )
                if len(chosen) == 1:
                    payload.update(results[chosen[0]])
                return payload
            engine_filter = engine if engine in ("yandex", "google") else None
            result = engine_obj.compare_tops(phrase_ids, depth, engine=engine_filter)
            result["matrix"] = _build_compare_matrix(
                engine_obj, phrase_ids, depth, result
            )
        result["sources"] = [engine_filter or "both"]
        return result

    @app.get("/api/workspace/compare.xlsx")
    def workspace_compare_export(
        request: Request,
        ids: str = "",
        top_n: int = 10,
        engine: str = "google",
        sources: str = "",
    ):
        """Экспорт матрицы сравнения (frmCompare ``ExportExcel_Page``).

        Один лист на источник; строка — позиция, столбец — фраза, ячейка —
        URL с цветом из палитры DictColors (как в окне сравнения).
        """
        phrase_ids = [
            int(item) for item in ids.replace(" ", "").split(",") if item.strip()
        ]
        phrase_ids = list(dict.fromkeys(phrase_ids))
        if not 2 <= len(phrase_ids) <= 10:
            raise WebError("Фраз для сравнения должно быть минимум 2 и максимум 10.", 400)
        depth = max(1, min(int(top_n or 10), 100))
        chosen = _parse_compare_sources(sources)
        if not chosen:
            chosen = [engine] if engine in ("google", "yandex") else ["google", "yandex"]

        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        workbook = Workbook()
        workbook.remove(workbook.active)
        sheet_names = {"google": "Google", "yandex": "Yandex"}
        with _open(request.app.state.kap_path, readonly=True) as project:
            engine_obj = ClusterEngine(project)
            for name in chosen:
                result = engine_obj.compare_tops(phrase_ids, depth, engine=name)
                matrix = _build_compare_matrix(engine_obj, phrase_ids, depth, result)
                sheet = workbook.create_sheet(sheet_names.get(name, name))
                sheet.cell(row=1, column=1, value="Поз.").font = Font(bold=True)
                for column_index, column in enumerate(matrix["columns"], start=2):
                    cell = sheet.cell(
                        row=1, column=column_index, value=column["text"]
                    )
                    cell.font = Font(bold=True)
                    sheet.column_dimensions[
                        get_column_letter(column_index)
                    ].width = 60
                sheet.column_dimensions["A"].width = 8
                for position in range(1, depth + 1):
                    row_index = position + 1
                    sheet.cell(row=row_index, column=1, value=position)
                    for column_index, column in enumerate(
                        matrix["columns"], start=2
                    ):
                        cell_data = next(
                            (
                                item
                                for item in column["cells"]
                                if item["position"] == position
                            ),
                            None,
                        )
                        if not cell_data or not cell_data["url"]:
                            continue
                        cell = sheet.cell(
                            row=row_index,
                            column=column_index,
                            value=cell_data["url"],
                        )
                        color_index = int(cell_data["color"])
                        if color_index >= 0:
                            rgb = _COMPARE_COLORS[color_index % len(_COMPARE_COLORS)]
                            fill = PatternFill(
                                start_color=f"FF{rgb}",
                                end_color=f"FF{rgb}",
                                fill_type="solid",
                            )
                            cell.fill = fill
                sheet.freeze_panes = "B2"

        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-compare-", suffix=".xlsx")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            workbook.save(tmp_path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        stem = request.app.state.kap_path.stem
        return FileResponse(
            tmp_path,
            media_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            filename=f"{stem}-compare.xlsx",
            background=BackgroundTask(_cleanup, tmp_path),
        )

    @app.post("/api/workspace/positions/columns", dependencies=writable)
    def workspace_create_position_column(
        request: Request,
        source: str = Form("google"),
        url: str = Form(""),
        subdomain: int = Form(0),
        top: int = Form(20),
        google_domain: str = Form(".com"),
        region_id: int = Form(0),
        language: str = Form("-"),
        device: int = Form(0),
        url_match_mode: int = Form(0),
    ):
        """Create a configured position column (the manager's «Добавить» flow)."""
        clean_url = url.strip()
        if not clean_url:
            raise WebError("Укажите URL сайта", 400)
        if "://" not in clean_url:
            clean_url = "https://" + clean_url
        if not urlsplit(clean_url).hostname:
            raise WebError("Некорректный URL сайта", 400)
        engine = source.strip().lower()
        if engine not in ("google", "yandex", "yandex_xml"):
            raise WebError("Неизвестный источник позиций", 400)
        if int(device) not in (0, 1, 2):
            raise WebError("Неизвестное устройство", 400)
        if int(top) < 1 or int(top) > 1000:
            raise WebError("Некорректная глубина сбора", 400)
        if int(region_id) < 0:
            raise WebError("Некорректный ID региона", 400)
        if int(url_match_mode) not in (0, 1, 2):
            raise WebError("Неизвестная область URL", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            name = _next_position_column_name(project.connection)
            column = PositionColumn(
                name=name,
                url=clean_url,
                subdomain=1 if int(subdomain) else 0,
                top=int(top),
                google_domain=google_domain.strip(),
                region_id=int(region_id),
                language=(language.strip() or "-"),
                device=int(device),
                url_match_mode=int(url_match_mode),
            )
            _call(PositionStore(project).add_column, column, engine=engine)
            row = next(
                (
                    item
                    for item in _position_column_rows(project.connection)
                    if str(item.get("NameIn")) == name
                ),
                {},
            )
        return {
            "ok": True,
            "name": name,
            "label": _position_column_label(row),
            "column": {
                "key": name,
                "label": _position_column_label(row),
                "source": engine,
            },
        }

    @app.get("/api/workspace/position-stats")
    def workspace_position_stats(
        request: Request, column: str = "", tab_id: int | None = None
    ):
        """Bottom-right counters for one configured position profile."""
        with _open(request.app.state.kap_path, readonly=True) as project:
            return _workspace_position_stats(project, tab_id, column)

    @app.get("/api/workspace/positions/history")
    def workspace_position_history(
        request: Request, phrase_id: int, column: str = ""
    ):
        """Per-date measurements of one phrase/profile (history dialog)."""
        with _open(request.app.state.kap_path, readonly=True) as project:
            conn = project.connection
            try:
                rows = conn.execute(
                    "SELECT p.Date, p.Value, COALESCE(u.url, '') "
                    "FROM Positions p LEFT JOIN UrlsAll u ON u.id = p.URLID "
                    "WHERE p.PhraseId = ? AND p.NameIn = ? "
                    "ORDER BY p.Date, p.id",
                    (int(phrase_id), column),
                ).fetchall()
            except sqlite3.Error:
                rows = []
        history = []
        seen: dict[str, dict[str, Any]] = {}
        for date, value, url in rows:
            day = str(date or "")[:10]
            item = {"date": day, "value": int(value or 0), "url": str(url or "")}
            if day in seen:
                history[history.index(seen[day])] = item
            else:
                history.append(item)
            seen[day] = item
        return {
            "phrase_id": int(phrase_id),
            "column": column,
            "history": history,
        }

    @app.get("/api/workspace/positions/overview")
    def workspace_positions_overview(
        request: Request,
        column: str = "",
        limit: int = 50,
        offset: int = 0,
    ):
        """Bounded last-measurement summary; never runs a check."""
        limit = max(1, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        with _open(request.app.state.kap_path, readonly=True) as project:
            conn = project.connection
            try:
                columns = PositionStore(project).columns()
            except Exception:
                columns = []
            names = [item.name for item in columns]
            selected = column.strip() or (names[0] if names else "")
            if selected not in names:
                return {
                    "column": selected or None,
                    "columns": names,
                    "total": 0,
                    "items": [],
                }
            base = (
                "FROM Positions p LEFT JOIN UrlsAll u ON u.id = p.URLID "
                "LEFT JOIN Phrases ph ON ph.Id = p.PhraseId "
                "WHERE p.NameIn = ? AND p.Date = ("
                "SELECT MAX(Date) FROM Positions q "
                "WHERE q.PhraseId = p.PhraseId AND q.NameIn = p.NameIn)"
            )
            try:
                total = int(
                    conn.execute(
                        f"SELECT count(*) {base}", (selected,)
                    ).fetchone()[0]
                )
                rows = conn.execute(
                    "SELECT p.PhraseId, p.Date, p.Value, COALESCE(u.url, ''), "
                    f"ph.Phrase {base} "
                    "ORDER BY p.PhraseId LIMIT ? OFFSET ?",
                    (selected, limit, offset),
                ).fetchall()
            except sqlite3.Error:
                total = 0
                rows = []
        items = []
        for row in rows:
            cipher = str(row[4] or "")
            try:
                phrase = crypto.decrypt_cached(cipher)
            except Exception:
                phrase = ""
            items.append(
                {
                    "phraseId": int(row[0]),
                    "date": str(row[1] or "")[:10],
                    "value": int(row[2] or 0),
                    "url": str(row[3] or ""),
                    "phrase": phrase,
                }
            )
        return {
            "column": selected,
            "columns": names,
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": items,
        }

    @app.get("/api/workspace/positions")
    def workspace_positions(request: Request):
        """Return the position columns and row count (read-only view)."""
        with _open(request.app.state.kap_path, readonly=True) as project:
            try:
                columns = PositionStore(project).columns()
            except Exception:
                columns = []
            try:
                total = int(
                    project.connection.execute("SELECT count(*) FROM Positions").fetchone()[0]
                )
            except sqlite3.Error:
                total = 0
            # импорт/проверка принимают только реально настроенные NameIn
            configured = {
                str(row[0])
                for row in project.connection.execute(
                    "SELECT NameIn FROM PositionColumnsSettings"
                )
            } if db.table_exists(project.connection, "PositionColumnsSettings") else set()
        return {
            "columns": [
                {
                    "name": column.name,
                    "configured": column.name in configured,
                    "url": column.url or column.google_domain,
                    "top": column.top,
                    "region": column.region_id,
                    "language": column.language,
                    "device": column.device,
                }
                for column in columns
            ],
            "total": total,
        }

    @app.post("/api/workspace/positions/inspect")
    async def workspace_positions_inspect(file: UploadFile = File(...)):
        """Describe an uploaded history file for the mapping step.

        The reference wizard reads the phrase column and the position columns
        from the file before ``ColumnForImport`` is chosen.  This endpoint
        returns the same column list (index, letter, header, first-row
        sample) plus suggested phrase/date columns; it does not touch the
        project, so the user can map a file before picking a ``CPS_*`` column.
        """
        suffix = Path(file.filename or "positions.xlsx").suffix.lower()
        if suffix not in (".xlsx", ".xlsm", ".csv"):
            raise WebError("Поддерживаются файлы .xlsx и .csv", 400)
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-positions-", suffix=suffix)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            tmp_path.write_bytes(await file.read())
            try:
                inspection = formats.inspect_positions(tmp_path)
            except formats.FormatError as exc:
                raise WebError(str(exc), 400) from exc
        finally:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
        inspection["file"] = Path(file.filename or inspection["file"]).name
        return inspection

    @app.post("/api/workspace/positions/import", dependencies=writable)
    async def workspace_positions_import(
        request: Request,
        file: UploadFile = File(...),
        column: str = Form(""),
        search_system: int = Form(0),
        mapping: int = Form(0),
        phrase_column: str = Form(""),
        position_columns: list[str] | None = Form(default=None),
        default_date: str = Form(""),
        remove_old: int = Form(0),
        replace: int = Form(0),
    ):
        """Import a vendor position-history XLSX/CSV into one existing column.

        Mirrors the reference wizard: the dated file columns map onto one
        existing ``PositionColumnsSettings.NameIn`` (``CPS_*``); the engine
        comes from the column settings and only ``Positions`` is written.
        A free-text column name is not accepted: an unknown name is a 4xx
        response and the tables are left untouched.

        ``mapping=1`` switches to the manual mapping from the ``Phrase`` and
        ``PositionColumns`` tabs: ``phrase_column`` carries one spec and
        ``position_columns`` a repeated list of specs (0-based index, letter
        or header name).  ``default_date`` supplies the snapshot date when a
        mapped header is not a date; without it such an import is refused.
        Without ``mapping`` the previous header auto-detection runs unchanged.
        """
        suffix = Path(file.filename or "positions.xlsx").suffix.lower()
        if suffix not in (".xlsx", ".xlsm", ".csv"):
            raise WebError("Поддерживаются файлы .xlsx и .csv", 400)
        selected = _form_text(column)
        system = int(search_system) if int(search_system or 0) in (1, 2) else None
        mapped = bool(int(mapping or 0))
        drop_old = bool(int(remove_old or 0))
        replace_existing = bool(int(replace or 0))
        phrase_spec = _form_text(phrase_column) or None
        import_date = _form_text(default_date) or None
        position_specs = [
            _form_text(value)
            for value in (position_columns or [])
            if _form_text(value)
        ]
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-positions-", suffix=suffix)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            tmp_path.write_bytes(await file.read())
            with _open(request.app.state.kap_path, readonly=False) as project:
                # только существующие NameIn: свободный текст отменён (BREAKING)
                existing = [
                    str(row[0])
                    for row in project.connection.execute(
                        "SELECT NameIn FROM PositionColumnsSettings ORDER BY NameIn"
                    )
                ] if db.table_exists(project.connection, "PositionColumnsSettings") else []
                if not selected:
                    if len(existing) == 1:
                        selected = existing[0]
                    else:
                        raise WebError("Выберите столбец позиций", 400)
                if selected not in existing:
                    raise WebError(
                        f"Столбец позиций {selected!r} не найден; существующие: "
                        + (", ".join(existing) or "нет"),
                        400,
                    )
                removed = 0
                if drop_old and db.table_exists(project.connection, "Positions"):
                    removed = int(
                        project.connection.execute(
                            "SELECT COUNT(*) FROM Positions WHERE NameIn = ?",
                            (selected,),
                        ).fetchone()[0]
                    )
                try:
                    imported = formats.import_positions(
                        project,
                        tmp_path,
                        column_name=selected,
                        search_system=system,
                        phrase_column=phrase_spec if mapped else None,
                        position_columns=position_specs if mapped else None,
                        default_date=import_date if mapped else None,
                        replace=replace_existing,
                        remove_old=drop_old,
                    )
                except (KapError, formats.FormatError) as exc:
                    raise WebError(str(exc), 400) from exc
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        return {
            "ok": True,
            "imported": int(imported),
            "removed": removed,
            "column": selected,
        }

    @app.get("/api/workspace/positions/export.xlsx")
    def workspace_positions_export(request: Request):
        """Export the File-menu position workbook (one sheet per column).

        Mirrors ``Файл → Экспорт (из правой части) → Позиций (*.xlsx)``:
        sheet ``G()``/``Y()`` per position column, eight summary rows, the
        parameter header and one row per right-pane phrase with history.
        """
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-positions-", suffix=".xlsx")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with _open(request.app.state.kap_path, readonly=True) as project:
                names = [column.name for column in PositionStore(project).columns()]
                if not names:
                    raise WebError("В проекте нет столбцов позиций", 400)
                PositionStore(project).site_report(tmp_path, names)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        stem = request.app.state.kap_path.stem
        return FileResponse(
            tmp_path,
            media_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            filename=f"{stem}-positions.xlsx",
            background=BackgroundTask(_cleanup, tmp_path),
        )

    @app.get("/api/workspace/positions/history.xlsx")
    def workspace_positions_history(request: Request):
        """Export the toolbar «История позиций» workbook for every column."""
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-positions-", suffix=".xlsx")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with _open(request.app.state.kap_path, readonly=True) as project:
                names = [column.name for column in PositionStore(project).columns()]
                if not names:
                    raise WebError("В проекте нет столбцов позиций", 400)
                PositionStore(project).report(tmp_path, names)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        stem = request.app.state.kap_path.stem
        return FileResponse(
            tmp_path,
            media_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            filename=f"{stem}-positions-history.xlsx",
            background=BackgroundTask(_cleanup, tmp_path),
        )

    @app.get("/api/workspace/positions/prune")
    def workspace_positions_prune_preview(request: Request, before: str = ""):
        """Return how many ``Positions`` rows a prune would delete."""
        parsed = _parse_cutoff(before)
        with _open(request.app.state.kap_path, readonly=True) as project:
            count = PositionStore(project).count_history(parsed)
        return {"before": parsed.isoformat(), "count": int(count)}

    @app.post("/api/workspace/positions/prune", dependencies=writable)
    def workspace_positions_prune(
        request: Request, before: str = Form(...), confirm: int = Form(0)
    ):
        """Delete position rows older than ``before`` (exclusive cutoff).

        The deletion runs only with the explicit ``confirm=1`` flag; the UI
        first calls the preview endpoint and shows «будет удалено N строк».
        """
        if not int(confirm or 0):
            raise WebError("Подтвердите удаление старых данных", 400)
        parsed = _parse_cutoff(before)
        with _open(request.app.state.kap_path, readonly=False) as project:
            removed = PositionStore(project).prune_history(parsed)
        return {"ok": True, "removed": int(removed), "before": parsed.isoformat()}

    @app.post("/api/workspace/positions/check", dependencies=writable)
    def workspace_positions_check(
        request: Request,
        column: str = Form(""),
        columns: str = Form(""),
        ids: str = Form(""),
        scope: str = Form("pane"),
        tab: str = Form("clusters"),
        tab_id: int = Form(0),
        status_id: str = Form(""),
    ):
        """Run a position check for the checked columns and phrase set.

        The reference ``frmCheckPositions`` lists every position column with a
        checkbox and starts the run directly; the UI therefore defaults to the
        current tab (``scope=pane``) and has no separate phrase-area step.  The
        API still accepts ``scope``/``ids`` for callers that need another phrase
        set.  Each column carries its own engine
        (``PositionColumnsSettings.ParsingType``), so no engine is chosen here.
        ``ids`` (comma-separated) is an explicit selection override; without it
        ``scope`` selects pane phrases, where ``pane`` limits the run to the
        active ``tab`` (``tab_id``) and ``both`` covers every tab.
        """
        names = [
            _form_text(name)
            for name in (columns.split(",") if columns else [column])
            if _form_text(name)
        ]
        names = list(dict.fromkeys(names))
        if not names:
            raise WebError("Выберите столбец позиций", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            store = PositionStore(project)
            existing = {
                str(row[0])
                for row in project.connection.execute(
                    "SELECT NameIn FROM PositionColumnsSettings"
                )
            } if db.table_exists(project.connection, "PositionColumnsSettings") else set()
            missing = [name for name in names if name not in existing]
            if missing:
                raise WebError(
                    "Столбец позиций не найден: " + ", ".join(missing), 400
                )
            shared_url = os.environ.get("XMLRIVER_URL", "").strip()
            if not shared_url:
                row = project.connection.execute(
                    "SELECT PropertyValue FROM Properties "
                    "WHERE PropertyName = 'OSS.XmlRiverUrl'"
                ).fetchone()
                shared_url = str(row[0]).strip() if row else ""
            user = os.environ.get("XMLRIVER_USER", "").strip()
            key = os.environ.get("XMLRIVER_KEY", "").strip()
            phrase_ids = [int(item) for item in ids.replace(" ", "").split(",") if item]
            if not phrase_ids:
                phrase_ids = _collect_scope_ids(
                    project.connection,
                    scope,
                    tab if tab in TABS else "clusters",
                    int(tab_id) or None,
                )
            if not phrase_ids:
                raise WebError("Не выбраны фразы для проверки", 400)
            marks = ",".join("?" * len(phrase_ids))
            rows = project.connection.execute(
                f"SELECT Id, Phrase FROM Phrases WHERE Id IN ({marks})",
                phrase_ids,
            ).fetchall()
            order = {phrase_id: index for index, phrase_id in enumerate(phrase_ids)}
            rows = sorted(rows, key=lambda row: order.get(int(row[0]), 0))
            texts = list(dict.fromkeys(_decrypt(row[1]) for row in rows))
            if not texts:
                raise WebError("Не выбраны фразы для проверки", 400)
            # один прогон на движок: URL коллектора свой у google/yandex
            by_engine: dict[str, list[str]] = {}
            for name in names:
                by_engine.setdefault(
                    store.engine_for(name) or "google", []
                ).append(name)
            settings = CollectionSettings.from_settings_db()
            slot = str(status_id or "").strip()
            grand_total = len(texts) * len(names)
            if slot:
                with request.app.state.collect_status_lock:
                    request.app.state.collect_cancelled.discard(slot)
                _collect_status_set(
                    request.app,
                    slot,
                    state="running",
                    processed=0,
                    total=grand_total,
                    message="Проверка позиций",
                )

            def is_cancelled() -> bool:
                if not slot:
                    return False
                with request.app.state.collect_status_lock:
                    return slot in request.app.state.collect_cancelled

            written = 0
            progress_base = 0
            for engine_name, group in by_engine.items():
                if is_cancelled():
                    break
                url = shared_url or (
                    settings.yandex_url
                    if engine_name == "yandex"
                    else settings.google_url
                )
                if not url and not key:
                    raise WebError(
                        "Не настроен XMLRiver: задайте XMLRIVER_URL/XMLRIVER_KEY, "
                        "свойство OSS.XmlRiverUrl или URL в SettingsDB",
                        400,
                    )
                collector = XmlRiverCollector(url, user=user or None, key=key or None)
                if slot:
                    with request.app.state.collect_status_lock:
                        request.app.state.active_collectors[slot] = collector

                def report_progress(
                    done: int,
                    _total: int,
                    phrase: str,
                    *,
                    base: int = progress_base,
                ) -> None:
                    if slot:
                        _collect_status_set(
                            request.app,
                            slot,
                            state="running",
                            processed=base + done,
                            total=grand_total,
                            phrase=phrase,
                        )

                try:
                    written += store.check(
                        collector,
                        group,
                        texts,
                        progress=report_progress if slot else None,
                        cancelled=is_cancelled,
                    )
                finally:
                    if slot:
                        with request.app.state.collect_status_lock:
                            request.app.state.active_collectors.pop(slot, None)
                progress_base += len(texts) * len(group)
            cancelled = is_cancelled()
            if slot:
                _collect_status_set(
                    request.app,
                    slot,
                    state="cancelled" if cancelled else "done",
                    processed=progress_base,
                    total=grand_total,
                    message=(
                        "Проверка отменена" if cancelled else "Проверка завершена"
                    ),
                )
                with request.app.state.collect_status_lock:
                    request.app.state.collect_cancelled.discard(slot)
        return {
            "ok": True,
            "written": int(written),
            "phrases": len(texts),
            "columns": names,
            "cancelled": bool(cancelled),
        }

    @app.get("/api/workspace/log")
    def workspace_log(request: Request, limit: int = 200):
        limit = max(1, min(int(limit or 200), 1000))
        with _open(request.app.state.kap_path, readonly=True) as project:
            try:
                rows = project.connection.execute(
                    "SELECT Message, Proxy, Time, Version FROM Log ORDER BY Id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            except sqlite3.Error:
                rows = []
        return {
            "rows": [
                {"message": str(row[0]), "proxy": str(row[1]), "time": str(row[2]), "version": str(row[3])}
                for row in rows
            ]
        }

    def _phrase_texts(project: KapProject, ids: Sequence[int]) -> dict[int, str]:
        if not ids:
            return {}
        ids = list(ids)[:500]
        marks = ",".join("?" * len(ids))
        return {
            int(row[0]): _decrypt(row[1])
            for row in project.connection.execute(
                f"SELECT Id, Phrase FROM Phrases WHERE Id IN ({marks})", ids
            )
        }

    @app.post("/api/workspace/find")
    def workspace_find(
        request: Request,
        query: str = Form(...),
        scope: str = Form("all"),
        case_sensitive: int = Form(0),
        regex: int = Form(0),
        match: str = Form("part"),
        area: str = Form(""),
        tabs: str = Form("all"),
        left_tab_id: int | None = Form(None),
        right_tab_id: int | None = Form(None),
    ):
        """Find phrases and return per-pane table rows.

        ``scope`` is the legacy ``all``/``clusters``/``results`` selector;
        ``area`` accepts the oracle labels/values (``both``/``left``/``right``)
        and wins when provided.  ``tabs=current`` limits the search to the
        active tab of each pane.
        """
        if not query.strip():
            raise WebError("Запрос не может быть пустым", 400)
        if (area or scope).strip().lower() not in (
            "all", "both", "left", "clusters", "right", "results",
        ):
            raise WebError("Неизвестная область поиска", 400)
        if tabs not in ("all", "current"):
            raise WebError("Неизвестный режим вкладок", 400)
        if match not in ("part", "word", "phrase"):
            raise WebError("Неизвестный режим слов", 400)
        with _open(request.app.state.kap_path, readonly=True) as project:
            try:
                rows = CleaningTools(project).find_rows(
                    query,
                    regex=bool(regex),
                    case_sensitive=bool(case_sensitive),
                    area=area or scope,
                    tabs=tabs,
                    match=match,
                    left_tab_id=left_tab_id,
                    right_tab_id=right_tab_id,
                )
            except KapError as exc:
                if "regular expression" in str(exc):
                    raise WebError("Некорректное регулярное выражение", 400) from exc
                raise WebError(f"Ошибка поиска: {exc}", 400) from exc
            left_id = _resolve_tab_id(project.connection, "clusters", left_tab_id)
            right_id = _resolve_tab_id(project.connection, "results", right_tab_id)
            # group id нужен для навигации: клик строки раскрывает группу в панели.
            left_phrases = [str(row["phrase_id"]) for row in rows if row["area"] == "left"]
            right_rows = [str(row["record_id"]) for row in rows if row["area"] == "right"]
            left_groups: dict[int, int] = {}
            for start in range(0, len(left_phrases), 500):
                chunk = left_phrases[start : start + 500]
                marks = ",".join("?" * len(chunk))
                left_groups.update(
                    {
                        int(row[0]): int(row[1] or 0)
                        for row in project.connection.execute(
                            f"SELECT Id, Cluster FROM Phrases WHERE Id IN ({marks})",
                            chunk,
                        )
                    }
                )
            right_groups: dict[int, int] = {}
            for start in range(0, len(right_rows), 500):
                chunk = right_rows[start : start + 500]
                marks = ",".join("?" * len(chunk))
                right_groups.update(
                    {
                        int(row[0]): int(row[1] or 0)
                        for row in project.connection.execute(
                            f"SELECT id, parentID FROM ResTable WHERE id IN ({marks})",
                            chunk,
                        )
                    }
                )
        for row in rows:
            row["group_id"] = (
                left_groups.get(int(row["phrase_id"]), 0)
                if row["area"] == "left"
                else right_groups.get(int(row["record_id"]), 0)
            )
        return {
            "count": len(rows),
            "count_text": f"Найдено фраз: {len(rows)}",
            "rows": rows,
            "total": len(rows),
            "truncated": False,
            "left_tab_id": left_id,
            "right_tab_id": right_id,
        }

    @app.post("/api/workspace/replace", dependencies=writable)
    def workspace_replace(
        request: Request,
        query: str = Form(...),
        replacement: str = Form(""),
        scope: str = Form("all"),
        case_sensitive: int = Form(0),
        regex: int = Form(0),
        match: str = Form("part"),
        area: str = Form(""),
        tabs: str = Form("all"),
        left_tab_id: int | None = Form(None),
        right_tab_id: int | None = Form(None),
        ids: str = Form(""),
        selected_ids: str = Form(""),
    ):
        """Replace matching phrases; ``ids``/``selected_ids`` restrict the set.

        Returns the replacement count, the oracle's message text, changed ids
        (for the reparse prompt) and the skipped rows with duplicate/empty
        reasons.
        """
        if not query.strip():
            raise WebError("Запрос не может быть пустым", 400)
        if (area or scope).strip().lower() not in (
            "all", "both", "left", "clusters", "right", "results",
        ):
            raise WebError("Неизвестная область поиска", 400)
        if tabs not in ("all", "current"):
            raise WebError("Неизвестный режим вкладок", 400)
        if match not in ("part", "word", "phrase"):
            raise WebError("Неизвестный режим слов", 400)
        raw_ids = (selected_ids or ids or "").replace(" ", "")
        try:
            phrase_ids = [int(item) for item in raw_ids.split(",") if item]
        except ValueError as exc:
            raise WebError("Некорректный список фраз для замены", 400) from exc
        if raw_ids and not phrase_ids:
            raise WebError("Некорректный список фраз для замены", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            tools = CleaningTools(project)
            try:
                if raw_ids:
                    wanted = phrase_ids
                else:
                    wanted = sorted(
                        {
                            int(row["phrase_id"])
                            for row in tools.find_rows(
                                query,
                                regex=bool(regex),
                                case_sensitive=bool(case_sensitive),
                                area=area or scope,
                                tabs=tabs,
                                match=match,
                                left_tab_id=left_tab_id,
                                right_tab_id=right_tab_id,
                            )
                        }
                    )
                action = _UndoAction("replace", "Замена текста")
                if wanted:
                    marks = ",".join("?" for _ in wanted)
                    action.capture(conn=project.connection, table="Phrases",
                                   where=f"Id IN ({marks})", params=wanted, key="Id")
                    action.capture(conn=project.connection, table="ResTable",
                                   where=f"isGroup = 0 AND PhraseID IN ({marks})",
                                   params=wanted)
                payload = tools.replace_phrases(
                    query,
                    replacement,
                    regex=bool(regex),
                    case_sensitive=bool(case_sensitive),
                    area=area or scope,
                    tabs=tabs,
                    match=match,
                    left_tab_id=left_tab_id,
                    right_tab_id=right_tab_id,
                    phrase_ids=phrase_ids if raw_ids else None,
                )
                action.finish(project.connection)
            except KapError as exc:
                if "regular expression" in str(exc):
                    raise WebError("Некорректное регулярное выражение", 400) from exc
                raise WebError(f"Ошибка замены: {exc}", 400) from exc
        _push_undo(request, action)
        payload["ok"] = True
        payload["count_text"] = f"Было произведено замен {payload['replaced']}"
        return payload

    @app.post("/api/workspace/find/delete", dependencies=writable)
    def workspace_find_delete(request: Request, ids: str = Form("")):
        """Delete phrases picked in the find window (hard DELETE).

        ``delete_phrases`` removes every ``ResTable`` leaf of the phrase, so a
        multi-leaf phrase disappears from all groups at once.
        """
        raw_ids = (ids or "").replace(" ", "")
        try:
            phrase_ids = [int(item) for item in raw_ids.split(",") if item]
        except ValueError as exc:
            raise WebError("Некорректный список фраз для удаления", 400) from exc
        if not phrase_ids:
            raise WebError("Не выбраны фразы для удаления", 400)
        action = _UndoAction("delete", "Удаление фраз")
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            marks = ",".join("?" for _ in phrase_ids)
            parents = [
                int(row[0])
                for row in conn.execute(
                    f"SELECT DISTINCT parentID FROM ResTable WHERE isGroup = 0 "
                    f"AND PhraseID IN ({marks})",
                    phrase_ids,
                )
            ]
            _capture_phrase_bundle(action, conn, phrase_ids)
            if parents:
                parent_marks = ",".join("?" for _ in parents)
                action.capture(
                    conn,
                    "ResTable",
                    f"parentID IN ({parent_marks})",
                    parents,
                    key="id",
                )
            payload = project.delete_phrases(phrase_ids)
            action.finish(conn)
        _push_undo(request, action)
        payload["ok"] = True
        payload["count_text"] = f"Удалено фраз: {payload['deleted']}"
        return payload

    @app.post("/api/workspace/duplicates")
    def workspace_duplicates(
        request: Request,
        scope: str = Form("all"),
        exact: int = Form(0),
        exclude: str = Form(""),
        tabs: str = Form("all"),
        tab_id: int = Form(0),
    ):
        with _open(request.app.state.kap_path, readonly=True) as project:
            groups = CleaningTools(project).find_duplicates(
                "exact" if exact else "general",
                scope=scope,
                exclude_words=exclude or None,
                tab_id=int(tab_id) if tabs == "current" and int(tab_id) > 0 else None,
            )
            flat = [phrase_id for group in groups for phrase_id in group]
            texts = _phrase_texts(project, flat)
        return {
            "count": len(groups),
            "groups": [
                [
                    {"id": phrase_id, "text": texts.get(phrase_id, "")}
                    for phrase_id in group[:20]
                ]
                for group in groups[:100]
            ],
        }

    @app.get("/api/workspace/stopwords")
    def workspace_stopwords(request: Request, scope: str = "local"):
        """Return stop-word lists: local (project) or global (SettingsDB)."""
        scope = _form_text(scope or "local") or "local"
        if scope == "global":
            lists = settingsdb.stop_word_lists(request.app.state.settings_db)
        else:
            with _open(request.app.state.kap_path, readonly=True) as project:
                lists = CleaningTools(project).stop_word_lists()
        return {"scope": scope, "lists": lists}

    @app.post("/api/workspace/stopwords/add", dependencies=writable)
    def workspace_stopwords_add(
        request: Request,
        scope: str = Form("local"),
        list_id: int = Form(...),
        words: str = Form(""),
    ):
        """Add one word or a newline/comma separated list to a stop-word list."""
        scope = _form_text(scope or "local") or "local"
        try:
            if scope == "global":
                added = settingsdb.add_stop_words(
                    request.app.state.settings_db, int(list_id), words
                )
            else:
                with _open(request.app.state.kap_path, readonly=False) as project:
                    added = CleaningTools(project).add_stop_words(int(list_id), words)
        except ValueError as exc:
            raise WebError(str(exc), 400) from exc
        return {"ok": True, "scope": scope, "added": added}

    @app.post("/api/workspace/stopwords/remove", dependencies=writable)
    def workspace_stopwords_remove(
        request: Request,
        scope: str = Form("local"),
        list_id: int = Form(...),
        words: str = Form(""),
    ):
        """Remove checked words from a stop-word list."""
        scope = _form_text(scope or "local") or "local"
        try:
            if scope == "global":
                removed = settingsdb.remove_stop_words(
                    request.app.state.settings_db, int(list_id), words
                )
            else:
                with _open(request.app.state.kap_path, readonly=False) as project:
                    removed = CleaningTools(project).remove_stop_words(
                        int(list_id), words
                    )
        except ValueError as exc:
            raise WebError(str(exc), 400) from exc
        return {"ok": True, "scope": scope, "removed": removed}

    @app.post("/api/workspace/stopwords/list/create", dependencies=writable)
    def workspace_stopwords_list_create(
        request: Request,
        scope: str = Form("local"),
        name: str = Form(""),
    ):
        """Create an empty stop-word list."""
        scope = _form_text(scope or "local") or "local"
        try:
            if scope == "global":
                list_id = settingsdb.create_stop_word_list(
                    request.app.state.settings_db, name
                )
            else:
                with _open(request.app.state.kap_path, readonly=False) as project:
                    list_id = CleaningTools(project).create_stop_word_list(name)
        except ValueError as exc:
            raise WebError(str(exc), 400) from exc
        return {"ok": True, "scope": scope, "list_id": list_id}

    @app.post("/api/workspace/stopwords/list/delete", dependencies=writable)
    def workspace_stopwords_list_delete(
        request: Request,
        scope: str = Form("local"),
        list_id: int = Form(...),
    ):
        """Delete a stop-word list with all its words."""
        scope = _form_text(scope or "local") or "local"
        try:
            if scope == "global":
                removed = settingsdb.delete_stop_word_list(
                    request.app.state.settings_db, int(list_id)
                )
            else:
                with _open(request.app.state.kap_path, readonly=False) as project:
                    removed = CleaningTools(project).delete_stop_word_list(
                        int(list_id)
                    )
        except ValueError as exc:
            raise WebError(str(exc), 400) from exc
        return {"ok": True, "scope": scope, "removed": removed}

    @app.post("/api/workspace/stopwords/apply")
    def workspace_apply_stopwords(
        request: Request,
        list_id: int = Form(...),
        scope: str = Form("all"),
        wordform: str = Form("partial"),
        ids: str = Form(""),
        tab_id: int = Form(0),
    ):
        """Preview matches; ``ids`` restricts the area to marked phrases."""
        selected = [
            int(item) for item in _form_text(ids).replace(" ", "").split(",") if item
        ]
        with _open(request.app.state.kap_path, readonly=True) as project:
            matched = CleaningTools(project).apply_stop_words(
                int(list_id),
                scope=scope,
                wordform=wordform,
                tab_id=int(tab_id) if int(tab_id or 0) > 0 else None,
            )
            if selected:
                allowed = set(selected)
                matched = [item for item in matched if item in allowed]
            texts = _phrase_texts(project, matched)
        return {
            "count": len(matched),
            "rows": [
                {"id": item, "text": texts.get(item, "")} for item in matched[:200]
            ],
        }

    @app.post("/api/workspace/clear-urls", dependencies=writable)
    def workspace_clear_urls(request: Request):
        with _open(request.app.state.kap_path, readonly=False) as project:
            removed = SerpRepository(project).clear()
        return {"ok": True, "removed": int(removed)}

    @app.get("/api/workspace/engine")
    def workspace_engine_read(request: Request):
        """Return the persisted active engine and per-engine collect defaults.

        3.1: the vendor keeps the choice in memory only
        (``GlobalParams.dataCollectionSettings.SearchSystem``); the clone
        stores it in ``Properties`` (``OSS.ActiveEngine``) so it survives a
        restart.
        """
        with _open(request.app.state.kap_path, readonly=True) as project:
            conn = project.connection
            engine = _read_active_engine(conn)
            collect = _read_collect_preferences(conn)
        return {"engine": engine, "collect": collect}

    @app.post("/api/workspace/engine", dependencies=writable)
    def workspace_engine_write(request: Request, engine: str = Form("")):
        engine_name = _require_engine(engine)
        with _open(request.app.state.kap_path, readonly=False) as project:
            _write_active_engine(project.connection, engine_name)
            project.connection.commit()
        return {"ok": True, "engine": engine_name}

    @app.get("/api/workspace/collect/status")
    def workspace_collect_status(request: Request, status_id: str = ""):
        """Processed/total counter of the last collection run (3.3)."""
        return _collect_status_get(request.app, status_id)

    @app.post("/api/workspace/collect/cancel")
    def workspace_collect_cancel(request: Request, status_id: str = Form("")):
        """Stop the server-side collection loop named by ``status_id``.

        The browser also aborts its fetch, but that alone does not stop a
        synchronous collector thread; this endpoint flips the collector's
        cancellation event so the provider loop exits between requests.
        """
        slot = str(status_id or "").strip()
        if not slot:
            raise WebError("Не указан status_id сбора", 400)
        with request.app.state.collect_status_lock:
            request.app.state.collect_cancelled.add(slot)
            collector = request.app.state.active_collectors.get(slot)
        if collector is not None:
            collector.stop()
        _collect_status_set(
            request.app, slot, state="cancelling", message="Сбор отменён"
        )
        return {"ok": True, "stopped": collector is not None}

    @app.get("/api/workspace/collect/counters")
    def workspace_collect_counters(
        request: Request,
        engine: str = "",
        left_tab_id: int | None = None,
        right_tab_id: int | None = None,
    ):
        """Per-pane phrase and already-collected counters for «Где собирать?».

        ``phrases`` is the size of the pane scope, ``collected`` is its
        intersection with ``SerpRepository.collected_phrase_ids`` for the
        active engine; the SQL stays in those two existing helpers.
        """
        with _open(request.app.state.kap_path, readonly=True) as project:
            conn = project.connection
            engine_name = _normalize_engine(engine or _read_active_engine(conn))
            collected_ids = SerpRepository(project).collected_phrase_ids(
                engine_name, visible_only=False
            )
            counters: dict[str, Any] = {}
            for side, tab, tab_id in (
                ("left", "clusters", left_tab_id),
                ("right", "results", right_tab_id),
            ):
                scope_ids = _collect_scope_ids(conn, side, tab, tab_id)
                counters[side] = {
                    "phrases": len(scope_ids),
                    "collected": sum(
                        1 for phrase_id in scope_ids if phrase_id in collected_ids
                    ),
                }
        return {"engine": engine_name, **counters}

    @app.post("/api/workspace/geo/compare")
    def workspace_geo_compare(
        request: Request,
        ids: str = Form(""),
        region_primary: str = Form(""),
        region_secondary: str = Form(""),
        domain: str = Form("com"),
        language: str = Form("-"),
        top_n: int = Form(10),
        device: str = Form("desktop"),
        save: int = Form(0),
    ):
        """Сравнить выдачу Google по двум регионам (окно «Геозависимость»).

        Процент геозависимости = 100 - среднее пересечение TOP-URL двух
        регионов. При ``save=1`` выдача первичного региона пишется в
        ``SprUrls`` тем же ``SerpRepository``, что и обычный сбор.
        """
        phrase_ids = [int(item) for item in ids.replace(" ", "").split(",") if item]
        if not phrase_ids:
            raise WebError("Не выбраны фразы для сбора", 400)
        with _open(request.app.state.kap_path, readonly=not bool(save)) as project:
            conn = project.connection
            texts: dict[int, str] = {}
            for phrase_id in phrase_ids:
                row = conn.execute(
                    "SELECT Phrase FROM Phrases WHERE Id = ?", (phrase_id,)
                ).fetchone()
                if row is not None:
                    texts[phrase_id] = _decrypt(row[0])
            if not texts:
                raise WebError("Не выбраны фразы для сбора", 400)
            url = os.environ.get("XMLRIVER_URL", "").strip()
            if not url:
                row = conn.execute(
                    "SELECT PropertyValue FROM Properties WHERE PropertyName = 'OSS.XmlRiverUrl'"
                ).fetchone()
                url = str(row[0]).strip() if row else ""
            user = os.environ.get("XMLRIVER_USER", "").strip()
            key = os.environ.get("XMLRIVER_KEY", "").strip()
            if not url:
                url = CollectionSettings.from_settings_db().google_url
            if not url and not key:
                raise WebError(
                    "Не настроен XMLRiver: задайте XMLRIVER_URL/XMLRIVER_KEY "
                    "или URL в SettingsDB",
                    400,
                )
            collector = XmlRiverCollector(url, user=user or None, key=key or None)
            depth = max(1, min(int(top_n or 10), 100))
            common = {
                "engine": "google",
                "top_n": depth,
                "domain": (domain or "").strip() or None,
                "language": None if (language or "-").strip() in ("", "-") else language.strip(),
                "device": (device or "").strip() or None,
            }
            first = _call(
                collector.collect_serp,
                list(texts.values()),
                region=(region_primary or "").strip() or None,
                **common,
            )
            second = _call(
                collector.collect_serp,
                list(texts.values()),
                region=(region_secondary or "").strip() or None,
                **common,
            )
            rows: list[dict[str, Any]] = []
            percents: list[float] = []
            for phrase_id, phrase_text in texts.items():
                a = set(first.get(phrase_text, []))
                b = set(second.get(phrase_text, []))
                union = a | b
                matched = len(a & b)
                percent = 0.0 if not union else round(100.0 * (1 - matched / len(union)), 1)
                percents.append(percent)
                rows.append(
                    {
                        "phrase_id": phrase_id,
                        "phrase": phrase_text,
                        "matched": matched,
                        "percent": percent,
                    }
                )
            if save:
                store = SerpRepository(project)
                for phrase_id, phrase_text in texts.items():
                    store.set_phrase_urls(
                        phrase_id,
                        "google",
                        first.get(phrase_text, []),
                        top_n=depth,
                    )
                conn.commit()
        percent = round(sum(percents) / len(percents), 1) if percents else 0.0
        return {"percent": percent, "phrases": len(texts), "rows": rows}

    @app.post("/api/workspace/collect", dependencies=writable)
    def workspace_collect(
        request: Request,
        kind: str = Form(...),
        ids: str = Form(""),
        text: str = Form(""),
        engine: str = Form(""),
        top_n: int | None = Form(None),
        region: str | None = Form(None),
        domain: str = Form(""),
        language: str = Form(""),
        device: str = Form(""),
        mode: str = Form(""),
        scope: str = Form("selected"),
        tab: str = Form("clusters"),
        tab_id: int | None = Form(None),
        group_id: int = Form(0),
        group_ids_left: str = Form(""),
        group_ids_right: str = Form(""),
        ws_fields: str = Form(""),
        ws_depth: int = Form(0),
        ws_deep_freq: int = Form(1),
        ws_freq_min: int = Form(0),
        ws_freq_max: int = Form(0),
        ws_all_parsed: int = Form(0),
        ws_column: str = Form("left"),
        ws_pages: int = Form(1),
        serp_retries: int = Form(2),
        serp_delay: float = Form(0.0),
        status_id: str = Form(""),
        tips_positions: str = Form(""),
        tips_alphabets: str = Form(""),
        tips_custom: str = Form(""),
        depth: int = Form(1),
    ):
        """Collect suggestions, Wordstat frequency or SERP through XMLRiver.

        SERP collection follows the oracle's ``TypeOfDataCollection`` modes:

        * ``mode=new`` - skip phrases that already have ``SprUrls`` rows for
          the engine; nothing is deleted.
        * ``mode=all`` - re-collect; only the target engine's rows are
          replaced, the other engine's block is untouched.
        * ``mode=add`` - collect every phrase and append new URLs; previous
          rows are kept.
        * ``mode=checked`` - only the phrases marked in the dialog (``ids``).
        * ``mode=do`` / ``mode=rebuild`` - the «Где собирать?» dialog:
          «Дособрать» is ``new`` (only phrases without data), «Пересобрать
          отмеченное» is ``all`` over the marked rows/groups.
        * when ``mode`` is omitted the legacy replace path is kept (``all``),
          so the find/reparse caller needs no change.

        ``scope`` selects the phrase set for SERP: ``selected`` (the ``ids``
        form field), ``pane`` (``tab``), ``left``/``right`` or ``both``.
        ``group_ids_left`` / ``group_ids_right`` are the marked groups; their
        whole subtrees are collected.  An empty engine is rejected before any
        write (3.4); TOP and region are stored per engine and reused when the
        request omits them (3.6).  ``status_id`` names the progress slot polled
        through ``/api/workspace/collect/status`` (3.3).

        Credentials come from ``XMLRIVER_URL`` / ``XMLRIVER_USER`` /
        ``XMLRIVER_KEY``, the ``OSS.XmlRiverUrl`` project property or the
        vendor's global ``SettingsDB``.  Without them the endpoint answers 400
        with a readable message, so the flyouts stay honest offline.
        """
        if kind not in ("suggestions", "questions", "wordstat", "serp"):
            raise WebError(f"Неизвестный тип сбора: {kind}", 400)
        engine_name = _require_engine(engine)
        collect_mode = (mode or "").strip().lower()
        # «Где собирать?»: «Дособрать» = только фразы без данных, «Пересобрать
        # отмеченное» = перезапись (replace).
        collect_mode = {"do": "new", "rebuild": "all"}.get(collect_mode, collect_mode)
        if not collect_mode:
            collect_mode = "all" if kind == "serp" else "new"
        if collect_mode not in ("new", "all", "add", "checked"):
            raise WebError(
                f"Неизвестный режим сбора: {mode}. Ожидается new, all, add или checked",
                400,
            )
        phrase_ids = [int(item) for item in ids.replace(" ", "").split(",") if item]
        phrase_ids = list(dict.fromkeys(phrase_ids))
        marked_groups = {
            "clusters": [
                int(item) for item in group_ids_left.replace(" ", "").split(",") if item
            ],
            "results": [
                int(item) for item in group_ids_right.replace(" ", "").split(",") if item
            ],
        }
        if kind == "serp" and collect_mode == "checked" and not phrase_ids:
            raise WebError("Режим «Только отмеченные»: отметьте фразы", 400)
        with request.app.state.collect_status_lock:
            request.app.state.collect_cancelled.discard(status_id)
        _collect_status_set(
            request.app,
            status_id,
            state="running",
            processed=0,
            total=0,
            engine=engine_name,
            mode=collect_mode,
        )
        try:
            payload = _collect_payload(
                project_path=request.app.state.kap_path,
                kind=kind,
                engine_name=engine_name,
                collect_mode=collect_mode,
                phrase_ids=phrase_ids,
                seed=text.strip(),
                scope=scope,
                tab=tab,
                tab_id=tab_id,
                group_id=int(group_id or 0),
                group_ids=marked_groups,
                ws_fields=ws_fields,
                ws_depth=ws_depth,
                ws_deep_freq=ws_deep_freq,
                ws_freq_min=ws_freq_min,
                ws_freq_max=ws_freq_max,
                ws_all_parsed=ws_all_parsed,
                ws_column=ws_column,
                ws_pages=ws_pages,
                serp_retries=serp_retries,
                serp_delay=serp_delay,
                top_n=top_n,
                region=region,
                domain=domain,
                language=language,
                device=device,
                status_id=status_id,
                tips_positions=tips_positions,
                tips_alphabets=tips_alphabets,
                tips_custom=tips_custom,
                depth=depth,
                app=request.app,
            )
            with request.app.state.collect_status_lock:
                cancelled = status_id in request.app.state.collect_cancelled
            processed = int(payload.get("collected") or 0)
            target_total = int(
                payload.get("targets")
                if payload.get("targets") is not None
                else (payload.get("phrases") or payload.get("collected") or 0)
            )
            if cancelled:
                payload["cancelled"] = True
                _collect_status_set(
                    request.app,
                    status_id,
                    state="cancelled",
                    message="Сбор отменён",
                    processed=processed,
                    total=target_total,
                )
            else:
                _collect_status_set(
                    request.app,
                    status_id,
                    state="done",
                    processed=processed,
                    total=target_total,
                    urls=int(payload.get("urls_written") or 0),
                    errors=int(payload.get("errors") or 0),
                )
            return payload
        except WebError as exc:
            _collect_status_set(
                request.app,
                status_id,
                state="error",
                message=exc.message,
            )
            raise
        except (_CORE_ERRORS + (CollectError,)) as exc:
            _collect_status_set(
                request.app,
                status_id,
                state="error",
                message=_error_text(exc),
            )
            raise WebError(_error_text(exc), 502) from exc
        finally:
            with request.app.state.collect_status_lock:
                request.app.state.active_collectors.pop(status_id, None)
                request.app.state.collect_cancelled.discard(status_id)

    def _collect_payload(
        *,
        project_path: Path,
        kind: str,
        engine_name: str,
        collect_mode: str,
        phrase_ids: list[int],
        seed: str,
        scope: str,
        tab: str,
        tab_id: int | None,
        group_id: int,
        group_ids: Mapping[str, Sequence[int]],
        ws_fields: str,
        ws_depth: int,
        ws_deep_freq: int,
        ws_freq_min: int,
        ws_freq_max: int,
        ws_all_parsed: int,
        ws_column: str,
        ws_pages: int,
        serp_retries: int,
        serp_delay: float,
        top_n: int | None,
        region: str | None,
        domain: str,
        language: str,
        device: str,
        status_id: str,
        tips_positions: str = "",
        tips_alphabets: str = "",
        tips_custom: str = "",
        depth: int = 1,
        app: FastAPI,
    ) -> dict[str, Any]:
        """Body of the collection endpoint, split out for the 3.3 status hook."""
        with _open(project_path, readonly=False) as project:
            conn = project.connection
            text_rows: list[tuple[int, str]] = []
            for phrase_id in phrase_ids:
                row = conn.execute(
                    "SELECT Phrase FROM Phrases WHERE Id = ?", (phrase_id,)
                ).fetchone()
                if row is not None:
                    text_rows.append((phrase_id, _decrypt(row[0])))
            if kind == "serp" and collect_mode != "checked" and (
                str(scope).strip().lower() != "selected" or group_ids
            ):
                # «Где собирать?»: фразы панели(ей) + поддеревья отмеченных
                # групп + отмеченные строки (ids).
                scoped = _collect_scope_ids(
                    conn, scope, tab, tab_id, group_id, group_ids
                )
                scoped = list(dict.fromkeys([*phrase_ids, *scoped]))
                scoped_texts: dict[int, str] = {}
                for start in range(0, len(scoped), 500):
                    chunk = scoped[start : start + 500]
                    marks = ",".join("?" * len(chunk))
                    scoped_texts.update(
                        {
                            int(row[0]): _decrypt(row[1])
                            for row in conn.execute(
                                f"SELECT Id, Phrase FROM Phrases WHERE Id IN ({marks})",
                                chunk,
                            )
                        }
                    )
                text_rows = [
                    (phrase_id, scoped_texts.get(phrase_id, "")) for phrase_id in scoped
                ]
            if kind == "suggestions" and seed:
                # Окно подсказок присылает поле фраз: по одной в строке.
                typed = [line.strip() for line in seed.splitlines() if line.strip()]
                if typed:
                    text_rows = [(0, line) for line in dict.fromkeys(typed)]
            elif not text_rows and seed:
                text_rows = [(0, seed)]
            if not text_rows:
                raise WebError("Не выбраны фразы для сбора", 400)

            targets = text_rows
            skipped = 0
            if kind == "serp" and all(phrase_id for phrase_id, _text in text_rows):
                target_ids = _call(
                    SerpRepository(project).collect_targets,
                    [phrase_id for phrase_id, _text in text_rows],
                    engine_name,
                    collect_mode,
                )
                target_set = set(target_ids)
                targets = [
                    (phrase_id, phrase_text)
                    for phrase_id, phrase_text in text_rows
                    if phrase_id in target_set
                ]
                skipped = len(text_rows) - len(targets)

            preferences = _read_collect_preferences(conn)
            if kind == "serp":
                top_value = (
                    int(top_n) if top_n is not None and int(top_n) > 0
                    else preferences[engine_name]["top_n"]
                )
                region_value = (
                    str(region).strip() if region is not None and str(region).strip()
                    else preferences[engine_name]["region"]
                )
                # Per-engine TOP/region live in Properties and are reused when
                # the caller omits the form fields (3.6).
                _write_collect_preferences(conn, engine_name, top_value, region_value)
                conn.commit()
            else:
                top_value = int(top_n) if top_n and int(top_n) > 0 else 10
                region_value = str(region).strip() if region is not None else ""
            _collect_status_set(
                app,
                status_id,
                state="running",
                processed=0,
                total=len(targets),
                engine=engine_name,
                mode=collect_mode,
            )

            if kind == "serp" and not targets:
                # Everything already has rows for this engine in ``new`` mode.
                return {
                    "kind": kind,
                    "engine": engine_name,
                    "mode": collect_mode,
                    "scope": str(scope or "selected").strip().lower(),
                    "phrases": len(text_rows),
                    "requested": len(text_rows),
                    "targets": 0,
                    "collected": 0,
                    "skipped": skipped,
                    "errors": 0,
                    "urls": 0,
                    "urls_written": 0,
                }

            url = os.environ.get("XMLRIVER_URL", "").strip()
            if not url:
                row = conn.execute(
                    "SELECT PropertyValue FROM Properties WHERE PropertyName = 'OSS.XmlRiverUrl'"
                ).fetchone()
                url = str(row[0]).strip() if row else ""
            user = os.environ.get("XMLRIVER_USER", "").strip()
            key = os.environ.get("XMLRIVER_KEY", "").strip()
            if not url:
                # The vendor keeps the account URLs in the global SettingsDB,
                # not in the project.  Fall back to it so the UI works without
                # extra environment variables.
                settings = CollectionSettings.from_settings_db()
                if kind == "wordstat":
                    url = settings.wordstat_url
                elif engine_name == "yandex":
                    url = settings.yandex_url
                else:
                    url = settings.google_url
            if not url and not key:
                raise WebError(
                    "Не настроен XMLRiver: задайте XMLRIVER_URL/XMLRIVER_KEY, "
                    "свойство OSS.XmlRiverUrl или URL в SettingsDB",
                    400,
                )
            collector = XmlRiverCollector(
                url,
                user=user or None,
                key=key or None,
                retries=max(0, min(int(serp_retries or 0), 10)),
            )
            with app.state.collect_status_lock:
                app.state.active_collectors[status_id] = collector
                cancel_now = status_id in app.state.collect_cancelled
            if cancel_now:
                collector.stop()

            def progress(done: int, total: int, phrase: str) -> None:
                _collect_status_set(
                    app,
                    status_id,
                    state="running",
                    processed=int(done),
                    total=int(total),
                    phrase=phrase,
                )

            options = {
                "region": region_value or None,
                "language": language.strip() or None,
            }
            if kind == "suggestions":
                # Перебор строит чистая функция из параметров окна (3.2);
                # коллектор получает готовые запросы как суффиксы к пустому seed.
                positions = [
                    item.strip() for item in tips_positions.split(",") if item.strip()
                ]
                alphabets = [
                    item.strip() for item in tips_alphabets.split(",") if item.strip()
                ]
                queries: list[str] = []
                for _phrase_id, phrase_text in text_rows[:20]:
                    queries.extend(
                        _tips_variants(
                            phrase_text, positions, alphabets, tips_custom, depth
                        )
                    )
                suggestions = collector.collect_suggestions(
                    "",
                    engine_name,
                    variants=list(dict.fromkeys(queries)),
                    domain=domain.strip() or None,
                    device=device.strip() or None,
                    progress=progress,
                    **options,
                )
                payload: dict[str, Any] = {
                    "kind": kind,
                    "engine": engine_name,
                    "phrases": len(text_rows),
                    "suggestions": list(dict.fromkeys(suggestions))[:500],
                }
            elif kind == "questions":
                variants = (
                    "", " как", " что", " почему", " где", " когда", " сколько", " какой",
                )
                suggestions: list[str] = []
                for index, (_phrase_id, phrase_text) in enumerate(text_rows[:20], start=1):
                    suggestions.extend(
                        collector.collect_suggestions(
                            phrase_text,
                            engine_name,
                            variants=variants,
                            **options,
                        )
                    )
                    progress(index, min(len(text_rows), 20), phrase_text)
                payload = {
                    "kind": kind,
                    "engine": engine_name,
                    "phrases": len(text_rows),
                    "suggestions": list(dict.fromkeys(suggestions))[:500],
                }
            elif kind == "wordstat":
                # «Что собирать?»: мультивыбор состава -> виды запросов Wordstat.
                # ws -> base, ws_quote -> phrase, ws_excl/ws_excl_quote -> exact.
                _WS_KIND = {
                    "ws": "base",
                    "ws_quote": "phrase",
                    "ws_excl": "exact",
                    "ws_excl_quote": "exact",
                    "search_volume": "base",
                    "competition": "base",
                    "cpc": "base",
                }
                picked = [
                    item.strip()
                    for item in ws_fields.split(",")
                    if item.strip() in _WS_KIND
                ]
                kinds: list[str] = []
                for item in picked:
                    mapped = _WS_KIND[item]
                    if mapped not in kinds:
                        kinds.append(mapped)
                if not kinds:
                    kinds = ["base"]
                # Wordstat-методы принимают только region (не language).
                ws_options = {"region": region_value or None}
                frequencies, edges = collector.collect_wordstat_with_edges(
                    text_rows[0][1] if len(text_rows) == 1 else [t for _i, t in text_rows],
                    depth=max(0, min(int(ws_depth or 0), 5)),
                    device=device.strip() or None,
                    freq_min=int(ws_freq_min) if int(ws_freq_min or 0) > 0 else None,
                    freq_max=int(ws_freq_max) if int(ws_freq_max or 0) > 0 else None,
                    column=(ws_column or "left").strip().lower(),
                    pages=max(1, min(int(ws_pages or 1), 40)),
                    progress=progress,
                    **ws_options,
                )
                extra: dict[str, dict[str, int]] = {}
                if any(item != "base" for item in kinds):
                    extra = collector.collect_wordstat_frequencies(
                        [t for _i, t in text_rows],
                        kinds=kinds,
                        progress=progress,
                        device=device.strip() or None,
                        **ws_options,
                    )
                writer = CollectionWriter(project)
                updated = 0
                for phrase_id, phrase_text in text_rows:
                    values: dict[str, int] = {"base": frequencies.get(phrase_text, 0)}
                    for item in kinds:
                        if item == "base":
                            continue
                        got = extra.get(phrase_text, {}).get(item)
                        if got is not None:
                            values[item] = int(got)
                    if not values:
                        continue
                    writer.write_frequencies(phrase_text, values)
                    updated += 1
                for seed_text, children in edges.items():
                    writer.write_wordstat_edges(seed_text, children)
                conn.commit()
                payload = {
                    "kind": kind,
                    "phrases": len(text_rows),
                    "updated": updated,
                    "frequencies": frequencies,
                    # «Что собирать?»: состав статистики из диалога (мультивыбор).
                    "ws_fields": picked,
                    "ws_kinds": kinds,
                    "edges": {seed_text: len(items) for seed_text, items in edges.items()},
                }
            else:
                # Оракул считает ошибки по фразам, не валя весь прогон.
                collect_errors: list[tuple[str, Exception]] = []
                serp_data = collector.collect_serp(
                    [t for _i, t in targets],
                    engine=engine_name,
                    top_n=max(1, min(int(top_value), 100)),
                    domain=domain.strip() or None,
                    device=device.strip() or None,
                    progress=progress,
                    errors=collect_errors,
                    delay=max(0.0, min(float(serp_delay or 0.0), 60.0)),
                    **options,
                )
                store = SerpRepository(project)
                written = 0
                collected = 0
                for phrase_id, phrase_text in targets:
                    if phrase_id:
                        written += store.set_phrase_urls(
                            phrase_id,
                            engine_name,
                            serp_data.get(phrase_text, []),
                            top_n=top_value,
                            append=collect_mode == "add",
                        )
                        collected += 1
                payload = {
                    "kind": kind,
                    "engine": engine_name,
                    "mode": collect_mode,
                    "scope": str(scope or "selected").strip().lower(),
                    "phrases": len(text_rows),
                    "requested": len(text_rows),
                    "targets": len(targets),
                    "collected": collected,
                    "skipped": skipped,
                    # Счётчик ошибок — реальные сбои по фразам (оракул).
                    "errors": len(collect_errors),
                    "failed": [phrase for phrase, _exc in collect_errors][:50],
                    "error_text": (
                        _error_text(collect_errors[0][1]) if collect_errors else ""
                    ),
                    "urls": written,
                    "urls_written": written,
                    "top_n": top_value,
                    "region": region_value,
                }
        return payload

    @app.get("/api/workspace/balance")
    def workspace_balance(request: Request):
        """Return the XMLRiver balance for the status bar, or ``null``.

        The widget is best-effort: missing credentials or a network error
        leave the placeholder unchanged instead of failing the page.
        """
        with _open(request.app.state.kap_path, readonly=True) as project:
            url = os.environ.get("XMLRIVER_URL", "").strip()
            if not url:
                row = project.connection.execute(
                    "SELECT PropertyValue FROM Properties WHERE PropertyName = 'OSS.XmlRiverUrl'"
                ).fetchone()
                url = str(row[0]).strip() if row else ""
            user = os.environ.get("XMLRIVER_USER", "").strip()
            key = os.environ.get("XMLRIVER_KEY", "").strip()
            if not url:
                url = CollectionSettings.from_settings_db(
                    request.app.state.settings_db
                ).google_url
            if not url and not key:
                return {"balance": None}
            try:
                value = XmlRiverCollector(
                    url, user=user or None, key=key or None, timeout=5, retries=0
                ).balance()
            except Exception:
                return {"balance": None}
        return {"balance": value}

    @app.post("/api/workspace/cluster", dependencies=writable)
    def workspace_cluster(
        request: Request,
        mode: str = Form("soft"),
        strength: int = Form(2),
        top_n: int = Form(20),
        engine: str = Form(""),
        migration: str = Form("0"),
        tab_id: int | None = Form(None),
    ):
        if mode not in ("soft", "middle", "hard"):
            raise WebError(f"Неизвестный режим кластеризации: {mode}", 400)
        engine_name = _require_engine(engine)
        action = _UndoAction("cluster", "Кластеризация")
        with _open(request.app.state.kap_path, readonly=False) as project:
            # The oracle clusters the visible working set of the active tab
            # (Phrases.Visible = 1) and binds the run to one engine; phrases
            # without rows for that engine stay unassigned, they are not
            # dropped from the request upfront.
            resolved = _resolve_tab_id(project.connection, "clusters", tab_id)
            action.capture(project.connection, "Clusters", "1 = 1", key="Id")
            action.capture(
                project.connection,
                "Phrases",
                "1 = 1",
                key="Id",
                columns=("Cluster",),
            )
            scope, scope_params = _tab_sql("p", resolved)
            ids = [
                int(row[0])
                for row in project.connection.execute(
                    "SELECT p.Id FROM Phrases p WHERE p.Visible = 1"
                    + scope + " ORDER BY p.SortOrder, p.Id",
                    scope_params,
                )
            ]
            requested = len(ids)
            collected = len(
                set(ids)
                & SerpRepository(project).collected_phrase_ids(
                    engine_name, resolved, visible_only=True
                )
            )
            if not ids:
                stats = _workspace_stats(project, "clusters", resolved, engine_name)
                return {
                    "clusters": 0,
                    "phrases": 0,
                    "requested": 0,
                    "collected": 0,
                    "unassigned": 0,
                    "engine": engine_name,
                    "strength": max(1, int(strength)),
                    "stats": stats,
                }
            settings = _read_settings(project)
            exclusions = _settings_exclusions(settings)
            markers: set[int] = set()
            if settings.get("use_markers"):
                markers = {
                    int(row[0])
                    for row in project.connection.execute(
                        "SELECT Id FROM Phrases WHERE Marker = 1 AND Visible = 1"
                    )
                }
            default_strength = max(1, int(strength))
            strength_value = default_strength
            # Оракул: «Кластеризовать по: Всем» (0) — без ограничения TOP N;
            # берём всю собранную выдачу (100 = потолок XMLRiver-страниц).
            top_value = int(top_n) if int(top_n or 0) > 0 else 100
            engine_obj = ClusterEngine(project)
            site = ""
            if settings.get("site_clustering"):
                row = project.connection.execute(
                    "SELECT PropertyValue FROM Properties WHERE PropertyName = 'URLRelevantPage'"
                ).fetchone()
                site = str(row[0]).strip() if row else ""
            if site:
                results = engine_obj.cluster_by_site(
                    ids,
                    site,
                    strength=strength_value,
                    top_n=top_value,
                    exclusions=exclusions,
                    engine=engine_name,
                )
            else:
                results = engine_obj.cluster(
                    ids,
                    mode=mode,
                    strength=strength_value,
                    top_n=top_value,
                    migration=str(migration).strip().lower()
                    not in ("0", "false", "no", "off"),
                    markers=markers or None,
                    exclusions=exclusions,
                    engine=engine_name,
                )
            written = apply_clusters(project, results, visible_scope=True)
            expanded = 0
            if settings.get("extend_semantic"):
                expanded = _expand_semantics(
                    project,
                    engine_obj,
                    ids,
                    strength=strength_value,
                    top_n=top_value,
                    exclusions=exclusions,
                    engine_name=engine_name,
                )
            stats = _workspace_stats(project, "clusters", resolved, engine_name)
            stats["groups"] = int(
                project.connection.execute("SELECT count(*) FROM Clusters").fetchone()[0]
            )
            stats["expanded"] = expanded
            # The dialog values are the project's clustering defaults; keep
            # them so the ribbon spinner and the next dialog open with the
            # parameters that were actually used.
            settings.update(
                {
                    "mode": mode,
                    "strength": default_strength,
                    "top_n": top_value,
                    "migration": str(migration).strip().lower()
                    not in ("0", "false", "no", "off"),
                }
            )
            _write_settings(project, settings)
            action.finish(project.connection)
        _push_undo(request, action)
        return {
            "clusters": written["clusters"],
            "phrases": written["phrases"],
            "expanded": expanded,
            "requested": requested,
            "collected": collected,
            "unassigned": max(0, requested - int(written["phrases"])),
            "engine": engine_name,
            "strength": strength_value,
            "stats": stats,
        }

    # -- workspace writes (JSON, used by the dual-pane UI) -------------------

    @app.post("/api/workspace/undo", dependencies=writable)
    def workspace_undo(request: Request):
        stack = request.app.state.undo_stack
        action = stack.pop_undo()
        if action is None:
            return {"ok": False, "message": "Нечего отменять", **stack.counts()}
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _apply_undo_action(project.connection, action, undo=True)
                project.connection.commit()
        except Exception:
            stack.restore_undo(action)
            raise
        return {"ok": True, "kind": action.kind, "label": action.label, **stack.counts()}

    @app.post("/api/workspace/redo", dependencies=writable)
    def workspace_redo(request: Request):
        stack = request.app.state.undo_stack
        action = stack.pop_redo()
        if action is None:
            return {"ok": False, "message": "Нечего повторять", **stack.counts()}
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _apply_undo_action(project.connection, action, undo=False)
                project.connection.commit()
        except Exception:
            stack.restore_redo(action)
            raise
        return {"ok": True, "kind": action.kind, "label": action.label, **stack.counts()}

    def _workspace_tab(tab: str) -> str:
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        return tab

    @app.post("/api/workspace/groups", dependencies=writable)
    def workspace_create_group(
        request: Request,
        name: str = Form(...),
        parent_id: int = Form(0),
        tab: str = Form("results"),
    ):
        tab = _workspace_tab(tab)
        clean = name.strip()
        if not clean:
            raise WebError("Название группы не может быть пустым", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            new_id = _call(project.create_group, clean, int(parent_id), tab)
        return {"id": int(new_id), "name": clean, "tab": tab}

    @app.post("/api/workspace/groups/{group_id}/rename", dependencies=writable)
    def workspace_rename_group(
        request: Request,
        group_id: int,
        name: str = Form(...),
        tab: str = Form("results"),
    ):
        tab = _workspace_tab(tab)
        clean = name.strip()
        if not clean:
            raise WebError("Название группы не может быть пустым", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            _call(project.rename_group, int(group_id), clean, tab)
        return {"ok": True, "id": int(group_id), "name": clean, "tab": tab}

    @app.post("/api/workspace/groups/{group_id}/move", dependencies=writable)
    def workspace_move_group(
        request: Request,
        group_id: int,
        parent_id: int = Form(0),
        tab: str = Form("results"),
    ):
        tab = _workspace_tab(tab)
        table = "ResTable" if tab == "results" else "Clusters"
        key = "id" if tab == "results" else "Id"
        parent_key = "parentID" if tab == "results" else "ParentID"
        action = _UndoAction("move", "Перемещение группы")
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            row = conn.execute(
                f"SELECT {parent_key} FROM {table} WHERE {key} = ?", (int(group_id),)
            ).fetchone()
            old_parent = int(row[0] or 0) if row else 0
            action.capture(
                conn,
                table,
                f"{key} = ? OR {parent_key} IN (?, ?)",
                (int(group_id), old_parent, int(parent_id)),
                key=key,
            )
            _call(project.move_group, int(group_id), int(parent_id), tab, compact=False)
            action.finish(conn)
        _push_undo(request, action)
        return {"ok": True, "id": int(group_id), "parent_id": int(parent_id), "tab": tab}

    @app.post("/api/workspace/groups/{group_id}/delete", dependencies=writable)
    def workspace_delete_group(
        request: Request,
        group_id: int,
        recursive: int = Form(0),
        tab: str = Form("results"),
    ):
        tab = _workspace_tab(tab)
        action = _UndoAction("delete", "Удаление группы")
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            ids = (
                _group_subtree_ids(conn, tab, int(group_id))
                if recursive
                else [int(group_id)]
            )
            marks = ",".join("?" for _ in ids)
            if tab == "results":
                action.capture(
                    conn,
                    "ResTable",
                    f"id IN ({marks}) OR (isGroup = 0 AND parentID IN ({marks}))",
                    [*ids, *ids],
                )
                phrase_ids = [
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0 "
                        f"AND parentID IN ({marks})",
                        ids,
                    )
                ]
                _capture_phrase_bundle(action, conn, phrase_ids)
            else:
                action.capture(conn, "Clusters", f"Id IN ({marks})", ids, key="Id")
                member_ids = [
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT Id FROM Phrases WHERE Cluster IN ({marks})", ids
                    )
                ]
                if member_ids:
                    member_marks = ",".join("?" for _ in member_ids)
                    action.capture(
                        conn,
                        "Phrases",
                        f"Id IN ({member_marks})",
                        member_ids,
                        key="Id",
                        columns=("Cluster",),
                    )
            _call(project.delete_group, int(group_id), bool(recursive), tab)
            action.finish(conn)
        _push_undo(request, action)
        return {"ok": True, "id": int(group_id), "tab": tab}

    @app.post("/api/workspace/phrases", dependencies=writable)
    def workspace_add_phrase(
        request: Request,
        group_id: int = Form(...),
        text: str = Form(...),
        tab_id: int = Form(0),
    ):
        clean = text.strip()
        if not clean:
            raise WebError("Фраза не может быть пустой", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            row_id = _call(project.add_phrase, int(group_id), clean)
            if int(tab_id or 0) > 0:
                conn = project.connection
                conn.execute(
                    "UPDATE ResTable SET idTab = ? WHERE id = ?", (int(tab_id), int(row_id))
                )
                conn.execute(
                    "UPDATE Phrases SET idTab = ? WHERE Id = "
                    "(SELECT PhraseID FROM ResTable WHERE id = ?)",
                    (int(tab_id), int(row_id)),
                )
                conn.commit()
        return {"ok": True, "row_id": int(row_id), "group_id": int(group_id), "text": clean}

    @app.post("/api/workspace/phrases/{phrase_id}/move", dependencies=writable)
    def workspace_move_phrase(
        request: Request,
        phrase_id: int,
        group_id: int = Form(...),
        tab: str = Form("results"),
    ):
        action = _UndoAction("move", "Перемещение фразы")
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            if tab == "clusters":
                if conn.execute(
                    "SELECT 1 FROM Phrases WHERE Id = ?", (int(phrase_id),)
                ).fetchone() is None:
                    raise WebError(f"Фраза {phrase_id} не найдена", 404)
                if conn.execute(
                    "SELECT 1 FROM Clusters WHERE Id = ?", (int(group_id),)
                ).fetchone() is None:
                    raise WebError(f"Кластер {group_id} не найден", 404)
                action.capture(conn, "Phrases", "Id = ?", (int(phrase_id),), key="Id")
                conn.execute(
                    "UPDATE Phrases SET Cluster = ? WHERE Id = ?",
                    (int(group_id), int(phrase_id)),
                )
                conn.commit()
            else:
                row = conn.execute(
                    "SELECT parentID FROM ResTable WHERE id = ? AND isGroup = 0",
                    (int(phrase_id),),
                ).fetchone()
                old_parent = int(row[0] or 0) if row else 0
                action.capture(
                    conn,
                    "ResTable",
                    "id = ? OR parentID IN (?, ?)",
                    (int(phrase_id), old_parent, int(group_id)),
                )
                _call(project.move_phrase, int(phrase_id), int(group_id))
            action.finish(conn)
        _push_undo(request, action)
        return {"ok": True, "row_id": int(phrase_id), "group_id": int(group_id), "tab": tab}

    @app.post("/api/workspace/group-ops", dependencies=writable)
    def workspace_group_ops(
        request: Request,
        action: str = Form(...),
        entries: str = Form("[]"),
        target: str = Form("clusters"),
        target_id: int = Form(0),
        url: str = Form(""),
    ):
        """Групповые операции контекстных меню (батч 4).

        ``action``: ``move-left`` (отметки в левое дерево), ``transfer``
        (cut/paste в ``target``/``target_id``), ``target-url`` (записать
        ``TargetURLId`` и ``P_S5``), ``reset-url`` (обнулить
        ``TargetURLId``), ``reset-clusters`` (сброс кластеризации поддерева).
        """
        try:
            items = json.loads(entries or "[]")
        except ValueError as exc:
            raise WebError("Некорректный список отмеченных строк", 400) from exc
        if not isinstance(items, list):
            raise WebError("Некорректный список отмеченных строк", 400)
        clean = [
            item
            for item in items
            if isinstance(item, dict) and str(item.get("kind") or "phrase") in ("group", "phrase")
        ]
        if not clean:
            raise WebError("Не отмечено ни одной строки", 400)
        kind = str(action or "").strip().lower()
        undo = _UndoAction(
            "target" if kind == "target-url"
            else ("move" if kind in ("move-left", "transfer") else "cluster"),
            "Целевой URL" if kind == "target-url"
            else ("Перемещение узлов" if kind in ("move-left", "transfer") else "Сброс кластеров"),
        )
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            if kind in ("move-left", "transfer"):
                # Межпанельный перенос создаёт/удаляет строки с новыми id,
                # поэтому снимаем таблицы целиком (простой и точный откат).
                # ponytail: полный снимок ResTable/Clusters на операцию;
                # сузить до поддерева, если проекты станут очень большими.
                undo.capture(conn, "ResTable", "1 = 1")
                undo.capture(conn, "Clusters", "1 = 1", key="Id")
                undo.capture(
                    conn,
                    "Phrases",
                    "1 = 1",
                    key="Id",
                    columns=("Cluster", "Visible", "SortOrder"),
                )
            elif kind == "reset-clusters":
                undo.capture(conn, "Clusters", "1 = 1", key="Id")
                undo.capture(
                    conn,
                    "Phrases",
                    "1 = 1",
                    key="Id",
                    columns=("Cluster", "Visible", "SortOrder"),
                )
            if kind == "move-left":
                result = _call(project.transfer_nodes, clean, "clusters", 0)
            elif kind == "transfer":
                if target not in TABS:
                    raise WebError(f"Неизвестная вкладка: {target}", 400)
                result = _call(project.transfer_nodes, clean, target, int(target_id or 0))
            elif kind == "target-url":
                phrase_ids: set[int] = set()
                for item in clean:
                    if str(item.get("kind") or "phrase") == "phrase":
                        phrase_ids.add(int(item.get("phrase_id") or item.get("id") or 0))
                        continue
                    group_id = int(item.get("id") or 0)
                    if group_id <= 0:
                        continue
                    phrase_ids.update(
                        int(row[0])
                        for row in conn.execute(
                            "WITH RECURSIVE sub(id) AS ("
                            "SELECT ? UNION SELECT r.id FROM ResTable r "
                            "JOIN sub ON r.parentID = sub.id WHERE r.isGroup = 1) "
                            "SELECT PhraseID FROM ResTable "
                            "WHERE isGroup = 0 AND parentID IN (SELECT id FROM sub)",
                            (group_id,),
                        )
                        if int(row[0] or 0) > 0
                    )
                ids = sorted(phrase_ids)
                if ids:
                    marks = ",".join("?" for _ in ids)
                    undo.capture(
                        conn, "Phrases", f"Id IN ({marks})", ids,
                        key="Id", columns=("TargetURLId",),
                    )
                    undo.capture(
                        conn, "ParValueImp", f"ID IN ({marks})", ids,
                        key="ID", columns=("P_S5",),
                    )
                result = {"updated": _call(project.set_target_urls, ids, url)}
            elif kind == "reset-url":
                ids = [
                    int(item.get("phrase_id") or item.get("id") or 0)
                    for item in clean
                    if str(item.get("kind") or "phrase") == "phrase"
                ]
                result = {"updated": _call(project.reset_target_urls, ids)}
            elif kind == "reset-clusters":
                ids: list[int] = []
                for item in clean:
                    if str(item.get("kind") or "phrase") == "group":
                        ids.append(int(item.get("id") or 0))
                    else:
                        ids.append(int(item.get("cluster_id") or item.get("group_id") or 0))
                result = _call(project.reset_cluster_subtrees, ids)
            else:
                raise WebError(f"Неизвестная групповая операция: {action}", 400)
            if undo._pending:
                undo.finish(conn)
        _push_undo(request, undo)
        return {"ok": True, "action": kind, **result}

    @app.post("/api/workspace/phrases/{phrase_id}/delete", dependencies=writable)
    def workspace_delete_phrase(
        request: Request, phrase_id: int, tab: str = Form("results")
    ):
        action = _UndoAction("delete", "Удаление фразы")
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            if tab == "clusters":
                # A left-pane row is a master Phrases row; there is no ResTable
                # leaf to delete.  Same cleanup as KapProject._purge_phrases,
                # with the public backup call first.
                if conn.execute(
                    "SELECT 1 FROM Phrases WHERE Id = ?", (int(phrase_id),)
                ).fetchone() is None:
                    raise WebError(f"Фраза {phrase_id} не найдена", 404)
                _capture_phrase_bundle(action, conn, [int(phrase_id)])
                project.make_backup()
                conn.execute("DELETE FROM SprUrls WHERE id_phrase = ?", (int(phrase_id),))
                conn.execute(
                    "DELETE FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
                    (int(phrase_id),),
                )
                conn.execute("DELETE FROM ParValueImp WHERE ID = ?", (int(phrase_id),))
                conn.execute("DELETE FROM Phrases WHERE Id = ?", (int(phrase_id),))
                conn.commit()
            else:
                row = conn.execute(
                    "SELECT parentID, PhraseID FROM ResTable WHERE id = ? AND isGroup = 0",
                    (int(phrase_id),),
                ).fetchone()
                if row is not None:
                    parent = int(row[0] or 0)
                    action.capture(
                        conn, "ResTable", "parentID = ?", (parent,), key="id"
                    )
                    _capture_phrase_bundle(action, conn, [int(row[1] or 0)])
                _call(project.delete_phrase, int(phrase_id))
            action.finish(conn)
        _push_undo(request, action)
        return {"ok": True, "row_id": int(phrase_id), "tab": tab}

    # -- tree ----------------------------------------------------------------

    def tree_page(request: Request, tab: str, sort: str = ""):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        sort = _check_sort(sort)
        with _open(request.app.state.kap_path, readonly=True) as project:
            nodes = _tree(project, tab)
            if sort:
                nodes = _sort_nodes(nodes, sort)
            options = _group_options(nodes)
        flat = list(_walk(nodes))
        return render(
            request,
            "tree.html",
            {
                "active": "tree",
                "tab": tab,
                "tab_label": TAB_LABELS[tab],
                "nodes": nodes,
                "group_options": options,
                "sort": sort,
                "total_groups": len(flat),
                "max_depth": max((depth for _node, depth in flat), default=0),
            },
        )

    @app.get("/tree", response_class=HTMLResponse)
    def tree_view(request: Request, tab: str = "results", sort: str = ""):
        return tree_page(request, tab, sort)

    # -- group detail --------------------------------------------------------

    def group_page(
        request: Request,
        group_id: int,
        page: int,
        limit: int,
        search: str,
        tab_hint: str | None = None,
        sort: str = "",
    ):
        sort = _check_sort(sort)
        with _open(request.app.state.kap_path, readonly=True) as project:
            view, nodes = load_group(project, group_id, tab_hint)
            tab = view["tab"] if view["tab"] in TABS else "results"
            node = _find_node(nodes, group_id)
            children = (node or {}).get("children", []) if node else _call(project.groups, group_id, tab)
            excluded = _descendants(node) | {group_id} if node else {group_id}
            options = _group_options(nodes, excluded)
            crumbs = breadcrumbs(project, view)
            phrases_ctx = phrase_context(project, view, page, limit, search, sort)
        return render(
            request,
            "group.html",
            {
                "active": "tree",
                "group": view,
                "tab": tab,
                "tab_label": TAB_LABELS[tab],
                "children": children,
                "breadcrumbs": crumbs,
                "group_options": options,
                "parent": crumbs[-1] if crumbs else None,
                "phrases_ctx": phrases_ctx,
                "sort": sort,
                "export_group_id": group_id if tab == "results" else None,
                "back_url": (
                    f"/groups/{group_id}?tab={tab}" if tab != "results" else f"/groups/{group_id}"
                ),
            },
        )

    @app.get("/groups/{group_id}", response_class=HTMLResponse)
    def group_detail(
        request: Request,
        group_id: int,
        page: int = 1,
        limit: int = DEFAULT_PAGE_SIZE,
        search: str = "",
        tab: str = "",
        sort: str = "",
    ):
        return group_page(request, group_id, page, limit, search.strip(), tab or None, sort)

    @app.get("/groups/{group_id}/phrases", response_class=HTMLResponse)
    def group_phrases(
        request: Request,
        group_id: int,
        page: int = 1,
        limit: int = DEFAULT_PAGE_SIZE,
        search: str = "",
        tab: str = "",
        sort: str = "",
    ):
        search = search.strip()
        sort = _check_sort(sort)
        wants_fragment = (
            request.headers.get("HX-Request") == "true"
            or request.headers.get("X-Requested-With") == "fetch"
            or request.query_params.get("fragment") == "1"
        )
        if not wants_fragment:
            return group_page(request, group_id, page, limit, search, tab or None, sort)
        with _open(request.app.state.kap_path, readonly=True) as project:
            view, _nodes = load_group(project, group_id, tab or None)
            phrases_ctx = phrase_context(project, view, page, limit, search, sort)
        flash = _decode_flash(request.cookies.get(FLASH_COOKIE))
        response = templates.TemplateResponse(
            request=request,
            name="partials/phrase_table.html",
            context={
                "request": request,
                "readonly": request.app.state.readonly,
                "phrases_ctx": phrases_ctx,
                "group": view,
                "flash": flash,
            },
        )
        if flash:
            response.delete_cookie(FLASH_COOKIE, path="/")
        return response

    # -- group writes --------------------------------------------------------

    @app.post("/groups", dependencies=writable)
    def create_group(
        request: Request,
        name: str = Form(...),
        parent_id: int = Form(0),
        tab: str = Form("results"),
        next: str = Form(""),
    ):
        name = name.strip()
        if tab not in TABS:
            tab = "results"
        target = _safe_next(next, f"/tree?tab={tab}")
        if not name:
            return _redirect(target, "error", "Название группы не может быть пустым")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                new_id = _call(project.create_group, name, parent_id, tab)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(f"/groups/{new_id}", "success", f"Группа «{name}» создана")

    @app.post("/groups/{group_id}/rename", dependencies=writable)
    def rename_group(
        request: Request,
        group_id: int,
        name: str = Form(...),
        tab: str = Form("results"),
        next: str = Form(""),
    ):
        name = name.strip()
        tab = tab if tab in TABS else "results"
        target = _safe_next(next, f"/groups/{group_id}")
        if not name:
            return _redirect(target, "error", "Название группы не может быть пустым")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _call(project.rename_group, group_id, name, tab)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(target, "success", f"Группа переименована в «{name}»")

    @app.post("/groups/{group_id}/move", dependencies=writable)
    def move_group(
        request: Request,
        group_id: int,
        new_parent_id: int = Form(0),
        tab: str = Form("results"),
        next: str = Form(""),
    ):
        tab = tab if tab in TABS else "results"
        target = _safe_next(next, f"/groups/{group_id}")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _call(project.move_group, group_id, new_parent_id, tab)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(target, "success", "Группа перемещена")

    @app.post("/groups/{group_id}/delete", dependencies=writable)
    def delete_group(
        request: Request,
        group_id: int,
        recursive: str = Form(""),
        tab: str = Form("results"),
        next: str = Form(""),
    ):
        tab = tab if tab in TABS else "results"
        target = _safe_next(next, "/tree")
        is_recursive = recursive.strip().lower() in ("1", "on", "true", "yes")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                if not is_recursive:
                    group = _call(project.group, group_id, tab)
                    phrases = _as_int(_get(group, *_GROUP_COUNT_FIELDS, default=0))
                    subgroups = _as_int(_get(group, "child_count", "children_count", default=0))
                    if phrases or subgroups:
                        return _redirect(
                            target,
                            "error",
                            "Группа не пуста: удалите фразы и подгруппы "
                            "или включите «вместе с подгруппами и фразами»",
                        )
                _call(project.delete_group, group_id, is_recursive, tab)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(target, "success", "Группа удалена")

    # -- phrase writes -------------------------------------------------------

    @app.post("/phrases", dependencies=writable)
    def add_phrase(
        request: Request,
        group_id: int = Form(...),
        text: str = Form(...),
        next: str = Form(""),
    ):
        text = text.strip()
        target = _safe_next(next, f"/groups/{group_id}")
        if not text:
            return _redirect(target, "error", "Фраза не может быть пустой")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _call(project.add_phrase, group_id, text)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(target, "success", "Фраза добавлена")

    @app.post("/phrases/{phrase_id}/delete", dependencies=writable)
    def delete_phrase(
        request: Request,
        phrase_id: int,
        group_id: int = Form(0),
        next: str = Form(""),
    ):
        target = _safe_next(next, f"/groups/{group_id}" if group_id else "/tree")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _call(project.delete_phrase, phrase_id)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(target, "success", "Фраза удалена")

    @app.post("/phrases/{phrase_id}/move", dependencies=writable)
    def move_phrase(
        request: Request,
        phrase_id: int,
        new_group_id: int = Form(...),
        group_id: int = Form(0),
        next: str = Form(""),
    ):
        target = _safe_next(next, f"/groups/{group_id}" if group_id else "/tree")
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _call(project.move_phrase, phrase_id, new_group_id)
        except WebError as exc:
            return _redirect(target, "error", exc.message)
        return _redirect(target, "success", "Фраза перемещена")

    # -- search --------------------------------------------------------------

    @app.get("/search", response_class=HTMLResponse)
    def search(request: Request, q: str = ""):
        query = q.strip()
        groups: list[dict[str, Any]] = []
        phrases: list[dict[str, Any]] = []
        truncated = False
        if query:
            needle = query.casefold()
            with _open(request.app.state.kap_path, readonly=True) as project:
                for tab in TABS:
                    try:
                        nodes = _tree(project, tab)
                    except WebError:
                        continue
                    for node, _depth in _walk(nodes):
                        if needle in (node["name"] or "").casefold():
                            item = dict(node)
                            item["children"] = []
                            item["tab"] = tab
                            groups.append(item)
                found = _call(project.phrases, None, query, SEARCH_LIMIT, 0)
                phrases = [_phrase_view(item) for item in found or []]
                truncated = len(phrases) >= SEARCH_LIMIT
        return render(
            request,
            "search.html",
            {
                "active": "search",
                "query": query,
                "groups": groups,
                "phrases": phrases,
                "truncated": truncated,
                "limit": SEARCH_LIMIT,
            },
        )

    # -- niche leaders -------------------------------------------------------

    @app.get("/niche", response_class=HTMLResponse)
    def niche_view(
        request: Request,
        engine: str = "google",
        min_occurrences: int = 10,
        limit: int = 100,
    ):
        selected = engine if engine in ("yandex", "google") else "google"
        minimum = max(1, min(int(min_occurrences or 10), 100_000))
        maximum = max(1, min(int(limit or 100), 10_000))
        with _open(request.app.state.kap_path, readonly=True) as project:
            rows = NicheAnalysis(project).top_thematic(
                minimum, maximum, engine=selected
            )
        return render(
            request,
            "niche.html",
            {
                "active": "niche",
                "engine": selected,
                "min_occurrences": minimum,
                "limit": maximum,
                "rows": rows,
            },
        )

    @app.get("/api/workspace/topics")
    def workspace_topics(
        request: Request,
        cluster_id: int | None = None,
        group_id: int | None = None,
        engine: str = "google",
        min_occurrences: int = 10,
        limit: int = 0,
    ):
        """Top thematic sites for the workspace popup.

        ``cluster_id`` scopes the rows to one left-pane cluster subtree;
        ``group_id`` scopes to one right-pane group subtree (``UrlTreeKind`` of
        the original ``frmTop``).  Without either the project-wide list is
        returned, matching the original «Топ тематики» window.  Inputs are
        clamped the same way as ``/niche``.
        """
        selected = engine if engine in ("yandex", "google") else "google"
        minimum = max(1, min(int(min_occurrences or 10), 100_000))
        # The original popup has no LIMIT; 0 keeps the full list.
        maximum = max(0, min(int(limit or 0), 100_000))
        with _open(request.app.state.kap_path, readonly=True) as project:
            rows = NicheAnalysis(project).top_thematic(
                minimum,
                maximum,
                engine=selected,
                cluster_id=cluster_id,
                group_id=group_id,
            )
        return {
            "cluster_id": cluster_id,
            "group_id": group_id,
            "engine": selected,
            "min_occurrences": minimum,
            "limit": maximum,
            "rows": [
                {"url": origin, "mentions": mentions, "phrases": phrases}
                for origin, mentions, phrases in rows
            ],
        }

    @app.get("/api/workspace/topics.xlsx")
    def workspace_topics_xlsx(
        request: Request,
        cluster_id: int | None = None,
        group_id: int | None = None,
        engine: str = "google",
        min_occurrences: int = 10,
        limit: int = 0,
    ):
        """Export the current «Топ тематики» tab, like the oracle context menu."""
        selected = engine if engine in ("yandex", "google") else "google"
        minimum = max(1, min(int(min_occurrences or 10), 100_000))
        maximum = max(0, min(int(limit or 0), 100_000))
        with _open(request.app.state.kap_path, readonly=True) as project:
            rows = NicheAnalysis(project).top_thematic(
                minimum,
                maximum,
                engine=selected,
                cluster_id=cluster_id,
                group_id=group_id,
            )
        try:
            from openpyxl import Workbook
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise StarletteHTTPException(
                status_code=500, detail="openpyxl не установлен"
            ) from exc
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Yandex" if selected == "yandex" else "Google")
        sheet.append(["№", "URL", "Упоминаний в ТОП", "Запросов в ТОП"])
        for index, (origin, mentions, phrases) in enumerate(rows, 1):
            sheet.append([index, origin, mentions, phrases])
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-topics-", suffix=".xlsx")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            workbook.save(tmp_path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        stem = request.app.state.kap_path.stem
        return FileResponse(
            tmp_path,
            media_type=(
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ),
            filename=f"{stem}-topics-{selected}.xlsx",
            background=BackgroundTask(_cleanup, tmp_path),
        )

    @app.get("/api/workspace/row-tops")
    def workspace_row_tops(
        request: Request,
        kind: str = "phrase",
        id: int = 0,
        engine: str = "google",
        depth: int | None = None,
    ):
        """URL tops for one phrase or for a group/cluster subtree.

        ``kind="phrase"`` returns the collected SERP of ``Phrases.Id`` ordered
        by ``SprUrls.npp``.  ``kind="group"`` (right-pane ``ResTable``) and
        ``kind="cluster"`` (left-pane ``Clusters``) aggregate every URL of the
        subtree: «Кол-во фраз» is the number of distinct phrases the URL ranks
        for and «Сред. позиция» is the mean ``npp``.  Rows are ordered by the
        phrase count descending.  ``depth`` is an optional SERP cutoff; when
        omitted the legacy route keeps every stored position.
        """
        normalized = _normalize_engine(engine)
        engine_id = _engine_code(normalized)
        scope = str(kind or "").strip().lower()
        if scope not in ("phrase", "group", "cluster"):
            raise WebError(f"Неизвестный тип топов: {kind}", 400)
        scope_id = int(id)
        if scope == "phrase" and scope_id <= 0:
            raise WebError("Не указана фраза", 400)
        if scope == "group" and scope_id <= 0:
            raise WebError("Не указана группа", 400)
        if depth is not None and int(depth) <= 0:
            raise WebError("Глубина SERP должна быть больше 0", 400)
        rows: list[dict[str, Any]] = []
        with _open(request.app.state.kap_path, readonly=True) as project:
            conn = project.connection
            if db.table_exists(conn, "SprUrls") and db.table_exists(conn, "UrlsAll"):
                if scope == "phrase":
                    sql = (
                        "SELECT u.url AS url, s.npp AS npp FROM SprUrls s "
                        "JOIN UrlsAll u ON u.id = s.id_url "
                        "WHERE s.id_phrase = ? AND s.SearchSystem = ? "
                        "AND s.Disabled = 0 AND u.url <> ''"
                    )
                    params: list[Any] = [scope_id, engine_id]
                    if depth is not None:
                        sql += " AND s.npp BETWEEN 1 AND ?"
                        params.append(int(depth))
                    sql += " ORDER BY s.npp, s.rowid"
                    rows = [
                        {
                            "url": str(row["url"]),
                            "position": int(row["npp"]),
                            "cnt": 1,
                            "cnt_top": 1 if int(row["npp"]) <= 10 else 0,
                            "phrases": 1,
                            "avg_position": int(row["npp"]),
                        }
                        for row in conn.execute(sql, params)
                    ]
                elif scope == "group" and db.table_exists(conn, "ResTable"):
                    niche = NicheAnalysis(project)
                    phrase_ids = niche.resolve_group_phrases([scope_id])
                    rows = niche.scan_urls(phrase_ids, normalized, depth)
                elif scope == "cluster" and db.table_exists(conn, "Phrases"):
                    niche = NicheAnalysis(project)
                    phrase_ids = niche.resolve_cluster_phrases([scope_id])
                    rows = niche.scan_urls(phrase_ids, normalized, depth)
        return {
            "kind": scope,
            "id": scope_id,
            "engine": normalized,
            "rows": rows,
        }

    @app.get("/api/workspace/row-tops/phrases")
    def workspace_row_tops_phrases(
        request: Request,
        kind: str = "group",
        id: int = 0,
        engine: str = "google",
        url: str = "",
    ):
        """Phrases behind one URL row of the group/cluster tops window.

        The vendor ``frmTop`` is a tree: a URL row expands to the phrases it
        ranks for and their best position, shown as ``фраза (позиция)``.
        Children are loaded lazily so a 60k-URL group stays cheap.
        """
        normalized = _normalize_engine(engine)
        engine_id = _engine_code(normalized)
        scope = str(kind or "").strip().lower()
        if scope not in ("group", "cluster"):
            raise WebError("Фразы есть только у группы или кластера", 400)
        target = str(url or "").strip()
        if not target:
            raise WebError("Не указан URL", 400)
        scope_id = int(id)
        if scope == "group" and scope_id <= 0:
            raise WebError("Не указана группа", 400)
        rows: list[dict[str, Any]] = []
        with _open(request.app.state.kap_path, readonly=True) as project:
            conn = project.connection
            if not db.table_exists(conn, "SprUrls") or not db.table_exists(conn, "UrlsAll"):
                return {"url": target, "phrases": rows}
            if scope == "group" and db.table_exists(conn, "ResTable"):
                sql = (
                    "WITH RECURSIVE subtree(id) AS ("
                    "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
                    "  UNION ALL"
                    "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
                    "  WHERE r.isGroup = 1"
                    ") "
                    "SELECT COALESCE(NULLIF(r.Phrase, ''), p.Phrase) AS cipher, "
                    "MIN(s.npp) AS npp "
                    "FROM SprUrls s "
                    "JOIN UrlsAll u ON u.id = s.id_url "
                    "JOIN ResTable r ON r.PhraseID = s.id_phrase AND r.isGroup = 0 "
                    "JOIN subtree ON subtree.id = r.parentID "
                    "LEFT JOIN Phrases p ON p.Id = r.PhraseID "
                    "WHERE s.SearchSystem = ? AND s.Disabled = 0 "
                    "AND u.url = ? AND u.url <> '' "
                    "GROUP BY r.PhraseID ORDER BY npp, r.PhraseID"
                )
                rows = [
                    {"phrase": _decrypt(row["cipher"]), "position": int(row["npp"])}
                    for row in conn.execute(sql, (scope_id, engine_id, target))
                ]
            elif scope == "cluster" and db.table_exists(conn, "Phrases"):
                sql = (
                    "WITH RECURSIVE tree(id) AS ("
                    "  SELECT Id FROM Clusters WHERE Id = ?"
                    "  UNION ALL"
                    "  SELECT c.Id FROM Clusters c JOIN tree t ON c.ParentID = t.id"
                    ") "
                    "SELECT p.Phrase AS cipher, MIN(s.npp) AS npp "
                    "FROM SprUrls s "
                    "JOIN UrlsAll u ON u.id = s.id_url "
                    "JOIN Phrases p ON p.Id = s.id_phrase "
                    "WHERE p.Cluster IN (SELECT id FROM tree) "
                    "AND s.SearchSystem = ? AND s.Disabled = 0 "
                    "AND u.url = ? AND u.url <> '' "
                    "GROUP BY p.Id ORDER BY npp, p.Id"
                )
                rows = [
                    {"phrase": _decrypt(row["cipher"]), "position": int(row["npp"])}
                    for row in conn.execute(sql, (scope_id, engine_id, target))
                ]
        return {"url": target, "phrases": rows}

    # -- settings ------------------------------------------------------------

    @app.get("/api/workspace/settings")
    def workspace_settings_read(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            clustering = _read_settings(project)
            names = ["URLRelevantPage", "OSS.XmlRiverUrl"] + [
                f"AutoCollect{day}"
                for day in (
                    "Enabled", "TimeStart", "Monday", "Tuesday", "Wednesday",
                    "Thursday", "Friday", "Saturday", "Sunday",
                )
            ]
            marks = ",".join("?" * len(names))
            stored = {
                str(row[0]): str(row[1])
                for row in project.connection.execute(
                    f"SELECT PropertyName, PropertyValue FROM Properties "
                    f"WHERE PropertyName IN ({marks})",
                    names,
                )
            }
            auto_settings = autocheck.read_settings(project.connection)
            auto_state = autocheck.schedule_state(auto_settings)
            auto_columns = autocheck.available_columns(project)
            auto_by_tab = autocheck.columns_by_tab(project.connection)
            auto_tabs = [
                {**row, "columns": auto_by_tab.get(row["id"], [])}
                for row in _tab_rows(project.connection, "results")
            ]
        return {
            "clustering": clustering,
            "properties": stored,
            "autocheck": {
                "settings": auto_settings.as_dict(),
                "schedule": auto_state.as_dict(),
                "available_columns": auto_columns,
                "tabs": auto_tabs,
            },
            "proxy": settingsdb.proxy_summary(request.app.state.settings_db),
        }

    @app.post("/api/workspace/settings", dependencies=writable)
    def workspace_settings(
        request: Request,
        mode: str = Form(""),
        strength: str = Form(""),
        top_n: str = Form(""),
        migration: str = Form(""),
        site_clustering: str = Form(""),
        extend_semantic: str = Form(""),
        use_markers: str = Form(""),
        exclude_yandex_services: str = Form(""),
        exclude_main_pages: str = Form(""),
        exclude_nps: str = Form(""),
        exclude_spectr: str = Form(""),
        exclude_new_results: str = Form(""),
        exclude_list_urls: str = Form(""),
        custom_urls: str | None = Form(None),
        relevant_page: str | None = Form(None),
        xmlriver_url: str | None = Form(None),
        auto_collect: str | None = Form(None),
        auto_time: str | None = Form(None),
        weekdays: str | None = Form(None),
        auto_columns: str | None = Form(None),
        auto_tab_id: int = Form(0),
    ):
        """Save the workspace settings dialog (clustering + project properties).

        ``AutoCollect*`` values go to the project ``Properties`` and, like the
        vendor ``Parameter<T>.SaveToDb``, to the global ``SettingsDB.Params``.
        The selected position columns go to the project ``AutoCollect`` table.
        """
        with _open(request.app.state.kap_path, readonly=False) as project:
            conn = project.connection
            selected_columns: list[str] | None = None
            if auto_columns is not None:
                wanted = [
                    item.strip() for item in auto_columns.split(",") if item.strip()
                ]
                try:
                    selected_columns = autocheck.validate_columns(conn, wanted)
                except ValueError as exc:
                    raise WebError(str(exc), 400) from exc
            if mode or strength or top_n:
                mode = mode.strip() or "middle"
                if mode not in CLUSTER_MODES:
                    raise WebError("Неизвестный тип кластеризации", 400)
                strength_value = _as_int(strength, 0)
                top_value = _as_int(top_n, 0)
                # «Кластеризовать по: Всем» — 0 (оракул, frmSetup cbTOPCluster).
                if strength_value < 1 or top_value < 0:
                    raise WebError("Сила и TOP N должны быть целыми числами не меньше 0", 400)

                def flag(value: str) -> bool:
                    return value.strip().lower() in ("1", "on", "true", "yes")

                _call(
                    _write_settings,
                    project,
                    {
                        "mode": mode,
                        "strength": strength_value,
                        "top_n": top_value,
                        "migration": flag(migration),
                        "site_clustering": flag(site_clustering),
                        "extend_semantic": flag(extend_semantic),
                        "use_markers": flag(use_markers),
                        "exclude_yandex_services": flag(exclude_yandex_services),
                        "exclude_main_pages": flag(exclude_main_pages),
                        "exclude_nps": flag(exclude_nps),
                        "exclude_spectr": flag(exclude_spectr),
                        "exclude_new_results": flag(exclude_new_results),
                        "exclude_list_urls": flag(exclude_list_urls),
                        "custom_urls": "\n".join(
                            line.strip()
                            for line in (custom_urls or "").splitlines()
                            if line.strip()
                        ),
                    },
                )
            properties: dict[str, str] = {}
            if relevant_page is not None:
                properties["URLRelevantPage"] = relevant_page.strip()
            if xmlriver_url is not None:
                properties["OSS.XmlRiverUrl"] = xmlriver_url.strip()
            if auto_collect is not None:
                properties["AutoCollectEnabled"] = "1" if auto_collect.strip() in ("1", "on", "true") else "0"
            if auto_time:
                parsed_time = autocheck.parse_time(auto_time.strip())
                if parsed_time is None:
                    raise WebError("Время автопроверки должно быть в формате ЧЧ:ММ", 400)
                properties["AutoCollectTimeStart"] = (
                    f"01.01.2000 {parsed_time.strftime('%H:%M')}:00"
                )
            if weekdays is not None:
                wanted = {item.strip() for item in weekdays.split(",") if item.strip()}
                for day in (
                    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
                ):
                    properties[f"AutoCollect{day}"] = "1" if day in wanted else "0"
            for key, value in properties.items():
                conn.execute(
                    "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
                    (key, value),
                )
            conn.commit()
            if properties:
                autocheck.save_global_settings(
                    request.app.state.settings_db, properties.items()
                )
            if selected_columns is not None:
                tab_id = int(auto_tab_id) or _resolve_tab_id(conn, "results", None) or 0
                autocheck.save_columns(conn, tab_id, selected_columns)
        return {
            "ok": True,
            "saved": sorted(properties),
            "auto_columns": selected_columns or [],
        }

    @app.post("/api/workspace/autocheck/run", dependencies=writable)
    def workspace_autocheck_run(request: Request, force: int = Form(0)):
        """Run the configured automatic position check once.

        Without ``force`` the run is refused unless the configured weekday/time
        is due now.  The background daemon uses the same consumer; this endpoint
        is the explicit "run now" action.
        """
        with _open(request.app.state.kap_path, readonly=False) as project:
            settings = autocheck.read_settings(project.connection)
            if not settings.columns:
                raise WebError("Не выбраны столбцы автопроверки", 400)
            try:
                result = autocheck.run_autocheck(
                    project,
                    autocheck_collector_for(project),
                    settings,
                    force=bool(force),
                )
            except autocheck.AutoCheckError as exc:
                raise WebError(str(exc), 400) from exc
        return {"ok": True, **result.as_dict()}

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request):
        with _open(request.app.state.kap_path, readonly=True) as project:
            info = _as_mapping(_call(project.info))
            settings = _read_settings(project)
        info["readonly"] = request.app.state.readonly
        keys = ("name", "path", "version", "readonly", "counts")
        return render(
            request,
            "settings.html",
            {
                "active": "settings",
                "info_rows": _rows({key: info.get(key) for key in keys if key in info}),
                "settings": settings,
                "modes": CLUSTER_MODES,
                "setting_keys": SETTINGS_KEYS,
            },
        )

    @app.post("/settings", dependencies=writable)
    def settings_save(
        request: Request,
        mode: str = Form("middle"),
        strength: str = Form("3"),
        top_n: str = Form("10"),
        migration: str = Form(""),
    ):
        mode = mode.strip()
        if mode not in CLUSTER_MODES:
            return _redirect("/settings", "error", "Неизвестный тип кластеризации")
        strength_value = _as_int(strength.strip(), 0)
        top_value = _as_int(top_n.strip(), 0)
        if strength_value < 1 or top_value < 1:
            return _redirect(
                "/settings",
                "error",
                "Сила кластеризации и TOP N должны быть целыми числами не меньше 1",
            )
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                # Keep the fields this simple form does not expose.
                values = _read_settings(project)
                values.update(
                    {
                        "mode": mode,
                        "strength": strength_value,
                        "top_n": top_value,
                        "migration": migration.strip().lower()
                        in ("1", "on", "true", "yes"),
                    }
                )
                _call(_write_settings, project, values)
        except WebError as exc:
            return _redirect("/settings", "error", exc.message)
        return _redirect("/settings", "success", "Настройки сохранены")

    # -- notifications (SET-19) ----------------------------------------------

    @app.get("/api/workspace/notifications")
    def workspace_notifications(request: Request):
        """Read the real notice archive from the vendor ``SettingsDB``.

        The vendor downloads ``alerts.xml`` into ``SettingsDB.Notice``; this
        endpoint exposes that local archive and never fabricates cards.  When
        the database is absent the response says so explicitly.
        """
        path = request.app.state.settings_db
        return {
            "available": Path(path).is_file(),
            "notices": notices.read_notices(path),
        }

    @app.post("/api/workspace/notifications/{notice_id}/viewed", dependencies=writable)
    def workspace_notification_viewed(request: Request, notice_id: int):
        """Mark one archived notice as viewed (vendor ``SetNoticeViewed``)."""
        if not notices.mark_viewed(request.app.state.settings_db, notice_id):
            raise WebError("Уведомление не найдено", 404)
        return {"ok": True, "id": int(notice_id)}

    @app.get("/flash/clear")
    def flash_clear(request: Request, next: str = ""):
        response = RedirectResponse(_safe_next(next, "/"), status_code=303)
        response.delete_cookie(FLASH_COOKIE, path="/")
        return response

    # -- export --------------------------------------------------------------

    def export_response(
        request: Request, fmt: str, group_id: int | None, top: int | None = None
    ):
        suffix = ".csv" if fmt == "csv" else ".xlsx"
        media = (
            "text/csv; charset=utf-8"
            if fmt == "csv"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-", suffix=suffix)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with _open(request.app.state.kap_path, readonly=True) as project:
                if fmt == "csv":
                    # Menu label is «Поисковая выдача (*.csv)»: export SERP
                    # rows, bounded by the «ТОП для экспорта» setting.
                    SerpRepository(project).export_csv(
                        tmp_path, group_id, top_n=top
                    )
                else:
                    _call(project.export_xlsx, tmp_path, group_id)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        stem = request.app.state.kap_path.stem
        label = f"group-{group_id}" if group_id else "all"
        return FileResponse(
            tmp_path,
            media_type=media,
            filename=f"{stem}-{label}{suffix}",
            background=BackgroundTask(_cleanup, tmp_path),
        )

    @app.get("/export.csv")
    def export_csv(
        request: Request, group_id: int | None = None, top: int | None = 100
    ):
        if top is not None:
            top = max(1, min(int(top), 100))
        return export_response(request, "csv", group_id, top)

    @app.get("/export.xlsx")
    def export_xlsx(request: Request, group_id: int | None = None):
        return export_response(request, "xlsx", group_id)

    @app.get("/export.kc4")
    def export_kc4(request: Request, group_id: int | None = None):
        """Export the results tree as Key Collector XML (`.kc4`)."""
        fd, tmp_name = tempfile.mkstemp(prefix="keyassort-kc4-", suffix=".xml")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with _open(request.app.state.kap_path, readonly=True) as project:
                formats.write_kc_xml(project, tmp_path, group_id)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            raise
        stem = request.app.state.kap_path.stem
        label = f"-group-{group_id}" if group_id else ""
        return FileResponse(
            tmp_path,
            media_type="application/xml",
            filename=f"{stem}{label}.kc4",
            background=BackgroundTask(_cleanup, tmp_path),
        )

    return app


def _cleanup(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Run the UI with uvicorn: ``python -m keyassort.web.app project.kap``."""
    parser = argparse.ArgumentParser(
        prog="python -m keyassort.web.app",
        description="Локальный веб-интерфейс keyassort-oss (только 127.0.0.1).",
    )
    parser.add_argument("kap_path", help="путь к файлу проекта .kap")
    parser.add_argument("--host", default="127.0.0.1", help="адрес (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="порт (по умолчанию 8765)")
    parser.add_argument(
        "--readonly",
        action="store_true",
        help="открыть проект только для чтения",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    import uvicorn

    app = create_app(
        args.kap_path,
        readonly=args.readonly,
        trusted_hosts=(
            [] if args.host in ("0.0.0.0", "::") else [args.host]
        ),
    )
    print(f"keyassort-oss web: http://{args.host}:{args.port}  ({app.state.kap_path})")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
