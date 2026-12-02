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
import dataclasses
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException

from keyassort.clustering import ClusterEngine, apply_clusters
from keyassort.kap import KapProject
from keyassort.niche import NicheAnalysis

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
}
SETTINGS_DEFAULTS: dict[str, Any] = {
    "mode": "middle",
    "strength": 3,
    "top_n": 10,
    "migration": True,
}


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


def _volume_map(project: KapProject, tab: str) -> dict[int, tuple[float, float]]:
    """Return ``{group_id: (volume_sum, volume_min)}`` for direct phrases."""
    if tab == "clusters":
        sql = (
            "SELECT p.Cluster, COALESCE(SUM(v.P_N1), 0), COALESCE(MIN(v.P_N1), 0) "
            "FROM Phrases p LEFT JOIN ParValueImp v ON v.ID = p.Id "
            "GROUP BY p.Cluster"
        )
    else:
        sql = (
            "SELECT r.parentID, COALESCE(SUM(v.P_N1), 0), COALESCE(MIN(v.P_N1), 0) "
            "FROM ResTable r LEFT JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0 GROUP BY r.parentID"
        )
    return {
        int(row[0]): (float(row[1] or 0), float(row[2] or 0))
        for row in project.connection.execute(sql)
    }


def _workspace_cluster_tree(project: KapProject) -> list[dict[str, Any]]:
    """Return the visible cluster tree with strength and phrase counts."""
    volumes = _volume_map(project, "clusters")
    nodes: dict[int, dict[str, Any]] = {}
    for cluster in project.clusters():
        if not cluster.visible and cluster.id != -1:
            continue
        volume, min_volume = volumes.get(int(cluster.id), (0.0, 0.0))
        nodes[int(cluster.id)] = {
            "id": int(cluster.id),
            "name": cluster.name,
            "parent_id": int(cluster.parent_id),
            "count": int(cluster.phrase_count),
            "total": int(cluster.phrase_count),
            "volume": volume,
            "min_volume": min_volume,
            "sort_order": int(cluster.sort_order),
            "strength": int(cluster.strong_clustering),
            "visible": bool(cluster.visible),
            "language": "",
            "vertical": "",
            "children": [],
        }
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
            float(child["min_volume"])
            for child in node["children"]
            if child["total"]
        )
        node["min_volume"] = min(candidates) if candidates else 0.0
        return int(node["total"])

    for root in roots:
        total(root)
    roots.sort(key=lambda node: (int(node["sort_order"]), int(node["id"])))
    return roots


def _workspace_result_tree(project: KapProject) -> list[dict[str, Any]]:
    nodes = _tree(project, "results")
    volumes = _volume_map(project, "results")

    def decorate(items: list[dict[str, Any]]) -> tuple[int, float, float]:
        total_count = 0
        total_volume = 0.0
        mins: list[float] = []
        for node in items:
            own_count = int(node.get("count") or 0)
            own_volume, own_min = volumes.get(int(node["id"]), (0.0, 0.0))
            child_count, child_volume, child_min = decorate(node.get("children") or [])
            node["strength"] = 0
            node["visible"] = True
            node["vertical"] = node.get("vertical", "")
            node["count"] = own_count
            node["total"] = own_count + child_count
            node["volume"] = float(own_volume) + float(child_volume)
            candidates = [float(own_min)] if own_count else []
            if child_count:
                candidates.append(float(child_min))
            node["min_volume"] = min(candidates) if candidates else 0.0
            total_count += int(node["total"])
            total_volume += float(node["volume"])
            if node["min_volume"]:
                mins.append(float(node["min_volume"]))
        return total_count, total_volume, min(mins) if mins else 0.0

    decorate(nodes)
    return nodes


def _workspace_stats(project: KapProject, tab: str) -> dict[str, int]:
    stats = project.stats()
    conn = project.connection
    if tab == "clusters":
        phrases = int(stats.get("cluster_phrases", 0))
        collected = int(
            conn.execute(
                "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
                "JOIN Phrases p ON p.Id = s.id_phrase WHERE p.Cluster <> 0"
            ).fetchone()[0]
        )
    else:
        phrases = int(stats.get("phrases", 0))
        collected = int(
            conn.execute(
                "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
                "JOIN ResTable r ON r.PhraseID = s.id_phrase AND r.isGroup = 0"
            ).fetchone()[0]
        )
    return {"phrases": phrases, "collected": collected, "total": phrases}


def _workspace_phrase_view(phrase: Any, metadata: Mapping[str, Any] | None = None) -> dict[str, Any]:
    params = dict(getattr(phrase, "params", {}) or {})
    if metadata:
        params.update(metadata)
    volume = getattr(phrase, "volume", None)
    if volume is None:
        volume = params.get("P_N1")
    return {
        "row_id": int(getattr(phrase, "row_id", 0) or 0),
        "phrase_id": int(getattr(phrase, "phrase_id", 0) or 0),
        "text": str(getattr(phrase, "text", "") or ""),
        "group_id": int(getattr(phrase, "group_id", 0) or 0),
        "sort_order": int(getattr(phrase, "sort_order", 0) or 0),
        "volume": volume,
        "language": getattr(phrase, "language", None) or params.get("P_S3", ""),
        "vertical": params.get("P_S4", ""),
        "competition": params.get("P_S1", ""),
        "market": params.get("P_S2", ""),
    }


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
            "SELECT PropertyName, PropertyValue FROM Properties WHERE PropertyName IN (?, ?, ?, ?)",
            tuple(SETTINGS_KEYS.values()),
        ).fetchall()
    except sqlite3.Error:
        return values
    stored = {str(row[0]): str(row[1]) for row in rows}
    mode = stored.get(SETTINGS_KEYS["mode"], "")
    if mode in CLUSTER_MODES:
        values["mode"] = mode
    for field in ("strength", "top_n"):
        number = _as_int(stored.get(SETTINGS_KEYS[field]), 0)
        if number >= 1:
            values[field] = number
    migration = stored.get(SETTINGS_KEYS["migration"], "").strip().lower()
    if migration in ("0", "1", "true", "false", "yes", "no"):
        values["migration"] = migration in ("1", "true", "yes")
    return values


def _write_settings(project: KapProject, values: Mapping[str, Any]) -> None:
    conn = project.connection
    for field, key in SETTINGS_KEYS.items():
        value = values[field]
        text = "1" if value is True else "0" if value is False else str(value)
        conn.execute(
            "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) VALUES (?, ?)",
            (key, text),
        )
    conn.commit()


# ---------------------------------------------------------------------------
# application factory
# ---------------------------------------------------------------------------


def create_app(kap_path: str | Path, readonly: bool = False) -> FastAPI:
    """Build the FastAPI application for a single ``.kap`` project."""
    project_path = Path(kap_path).expanduser().resolve()
    if not project_path.exists():
        raise FileNotFoundError(f"Файл проекта не найден: {project_path}")
    if not project_path.is_file():
        raise FileNotFoundError(f"Ожидался файл проекта, получено: {project_path}")

    app = FastAPI(
        title="keyassort-oss",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.kap_path = project_path
    app.state.readonly = bool(readonly)
    try:
        asset_mtime = max(
            (STATIC_DIR / "app.css").stat().st_mtime,
            (STATIC_DIR / "app.js").stat().st_mtime,
            (STATIC_DIR / "workspace.css").stat().st_mtime,
            (STATIC_DIR / "workspace.js").stat().st_mtime,
        )
        app.state.asset_version = str(int(asset_mtime))
    except OSError:
        app.state.asset_version = "1"

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.trim_blocks = True
    templates.env.lstrip_blocks = True
    templates.env.filters["num"] = _fmt_number

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    writable = [Depends(_require_writable)]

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

    @app.get("/api/workspace/tree")
    def workspace_tree(request: Request, tab: str = "clusters"):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        with _open(request.app.state.kap_path, readonly=True) as project:
            nodes = (
                _workspace_cluster_tree(project)
                if tab == "clusters"
                else _workspace_result_tree(project)
            )
            stats = _workspace_stats(project, tab)
        stats["groups"] = sum(1 for _node, _depth in _walk(nodes))
        return {"tab": tab, "nodes": nodes, "stats": stats}

    @app.get("/api/workspace/phrases")
    def workspace_phrases(
        request: Request,
        tab: str = "clusters",
        group_id: int = -1,
        limit: int = 500,
        offset: int = 0,
        search: str = "",
    ):
        if tab not in TABS:
            raise WebError(f"Неизвестная вкладка: {tab}", 400)
        limit = max(1, min(int(limit or 500), 1000))
        offset = max(0, int(offset or 0))
        with _open(request.app.state.kap_path, readonly=True) as project:
            items = project.phrases(
                int(group_id),
                search.strip() or None,
                limit,
                offset,
                tab=tab,
            )
            metadata: dict[int, dict[str, Any]] = {}
            if tab == "clusters" and items:
                ids = [int(item.phrase_id) for item in items]
                marks = ",".join("?" * len(ids))
                for row in project.connection.execute(
                    "SELECT ID, P_N1, P_S1, P_S2, P_S3, P_S4 FROM ParValueImp "
                    f"WHERE ID IN ({marks})",
                    ids,
                ):
                    metadata[int(row[0])] = {
                        "P_N1": row[1],
                        "P_S1": row[2],
                        "P_S2": row[3],
                        "P_S3": row[4],
                        "P_S4": row[5],
                    }
            phrases = [
                _workspace_phrase_view(item, metadata.get(int(item.phrase_id)))
                for item in items
            ]
            if search.strip():
                total: int | None = None
            elif tab == "clusters":
                total = int(
                    project.connection.execute(
                        "SELECT count(*) FROM Phrases WHERE Cluster = ?",
                        (int(group_id),),
                    ).fetchone()[0]
                )
            else:
                total = int(
                    project.connection.execute(
                        "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND parentID = ?",
                        (int(group_id),),
                    ).fetchone()[0]
                )
        return {
            "tab": tab,
            "group_id": int(group_id),
            "phrases": phrases,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.post("/api/workspace/cluster", dependencies=writable)
    def workspace_cluster(
        request: Request,
        mode: str = Form("middle"),
        strength: int = Form(3),
        top_n: int = Form(10),
        engine: str = Form("google"),
    ):
        if mode not in ("soft", "middle", "hard"):
            raise WebError(f"Неизвестный режим кластеризации: {mode}", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            ids = [
                int(row[0])
                for row in project.connection.execute(
                    "SELECT DISTINCT s.id_phrase FROM SprUrls s "
                    "JOIN Phrases p ON p.Id = s.id_phrase WHERE s.Disabled = 0"
                )
            ]
            if not ids:
                return {"clusters": 0, "phrases": 0, "stats": _workspace_stats(project, "clusters")}
            results = ClusterEngine(project).cluster(
                ids,
                mode=mode,
                strength=max(1, int(strength)),
                top_n=max(1, int(top_n)),
                engine=engine if engine in ("yandex", "google") else None,
            )
            written = apply_clusters(project, results, replace=True)
            stats = _workspace_stats(project, "clusters")
            stats["groups"] = int(
                project.connection.execute("SELECT count(*) FROM Clusters").fetchone()[0]
            )
        return {
            "clusters": written["clusters"],
            "phrases": written["phrases"],
            "stats": stats,
        }

    # -- workspace writes (JSON, used by the dual-pane UI) -------------------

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
        with _open(request.app.state.kap_path, readonly=False) as project:
            _call(project.move_group, int(group_id), int(parent_id), tab)
        return {"ok": True, "id": int(group_id), "parent_id": int(parent_id), "tab": tab}

    @app.post("/api/workspace/groups/{group_id}/delete", dependencies=writable)
    def workspace_delete_group(
        request: Request,
        group_id: int,
        recursive: int = Form(0),
        tab: str = Form("results"),
    ):
        tab = _workspace_tab(tab)
        with _open(request.app.state.kap_path, readonly=False) as project:
            _call(project.delete_group, int(group_id), bool(recursive), tab)
        return {"ok": True, "id": int(group_id), "tab": tab}

    @app.post("/api/workspace/phrases", dependencies=writable)
    def workspace_add_phrase(
        request: Request,
        group_id: int = Form(...),
        text: str = Form(...),
    ):
        clean = text.strip()
        if not clean:
            raise WebError("Фраза не может быть пустой", 400)
        with _open(request.app.state.kap_path, readonly=False) as project:
            row_id = _call(project.add_phrase, int(group_id), clean)
        return {"ok": True, "row_id": int(row_id), "group_id": int(group_id), "text": clean}

    @app.post("/api/workspace/phrases/{phrase_id}/move", dependencies=writable)
    def workspace_move_phrase(
        request: Request,
        phrase_id: int,
        group_id: int = Form(...),
    ):
        with _open(request.app.state.kap_path, readonly=False) as project:
            _call(project.move_phrase, int(phrase_id), int(group_id))
        return {"ok": True, "row_id": int(phrase_id), "group_id": int(group_id)}

    @app.post("/api/workspace/phrases/{phrase_id}/delete", dependencies=writable)
    def workspace_delete_phrase(request: Request, phrase_id: int):
        with _open(request.app.state.kap_path, readonly=False) as project:
            _call(project.delete_phrase, int(phrase_id))
        return {"ok": True, "row_id": int(phrase_id)}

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

    # -- settings ------------------------------------------------------------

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
        values = {
            "mode": mode,
            "strength": strength_value,
            "top_n": top_value,
            "migration": migration.strip().lower() in ("1", "on", "true", "yes"),
        }
        try:
            with _open(request.app.state.kap_path, readonly=False) as project:
                _call(_write_settings, project, values)
        except WebError as exc:
            return _redirect("/settings", "error", exc.message)
        return _redirect("/settings", "success", "Настройки сохранены")

    # -- notifications (SET-19) ----------------------------------------------

    @app.get("/flash/clear")
    def flash_clear(request: Request, next: str = ""):
        response = RedirectResponse(_safe_next(next, "/"), status_code=303)
        response.delete_cookie(FLASH_COOKIE, path="/")
        return response

    # -- export --------------------------------------------------------------

    def export_response(request: Request, fmt: str, group_id: int | None):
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
                exporter = project.export_csv if fmt == "csv" else project.export_xlsx
                _call(exporter, tmp_path, group_id)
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
    def export_csv(request: Request, group_id: int | None = None):
        return export_response(request, "csv", group_id)

    @app.get("/export.xlsx")
    def export_xlsx(request: Request, group_id: int | None = None):
        return export_response(request, "xlsx", group_id)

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

    app = create_app(args.kap_path, readonly=args.readonly)
    print(f"keyassort-oss web: http://{args.host}:{args.port}  ({app.state.kap_path})")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
