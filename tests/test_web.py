"""Functional tests for the local web UI (:mod:`keyassort.web.app`).

The tests always work on a temporary copy of a real ``.kap`` project: the
source file is never modified.  Point ``KEYASSORT_TEST_KAP`` at a project file
to use a specific sample; otherwise the usual locations are probed.
"""

from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import shutil
import sqlite3
import types
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("keyassort.kap", reason="keyassort.kap.KapProject is not available yet")
pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import _collect_scope_ids, _sort_nodes, create_app  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_ENV_KAP = os.environ.get("KEYASSORT_TEST_KAP", "").strip()


def _candidates() -> list[Path]:
    candidates: list[Path] = []
    if _ENV_KAP:
        candidates.append(Path(_ENV_KAP))
    candidates.extend(
        [
            Path("D:/Temp/ka-ui-test/bozzone-ref.kap"),
            PROJECT_ROOT / "examples" / "bozzone.kap",
            PROJECT_ROOT / "docs" / "keyword-research" / "bozzone.kap",
            PROJECT_ROOT.parent / "vikna-apk" / "docs" / "keyword-research" / "bozzone.kap",
        ]
    )
    candidates.extend(sorted((PROJECT_ROOT / "examples").glob("*.kap")))
    candidates.extend(sorted((PROJECT_ROOT.parent).glob("*/docs/keyword-research/*.kap")))
    return candidates


def _find_kap() -> Path:
    for candidate in _candidates():
        if candidate.is_file():
            return candidate
    pytest.skip("no .kap sample found; set KEYASSORT_TEST_KAP to a project file")


@pytest.fixture(scope="session")
def kap_source() -> Path:
    return _find_kap()


@pytest.fixture()
def project_path(tmp_path: Path, kap_source: Path) -> Path:
    target = tmp_path / kap_source.name
    shutil.copy2(kap_source, target)
    return target


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    """An empty stand-in for the vendor global ``SettingsDB.db``."""
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture()
def client(project_path: Path, settings_db: Path) -> Iterator[TestClient]:
    app = create_app(project_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def readonly_client(project_path: Path, settings_db: Path) -> Iterator[TestClient]:
    app = create_app(project_path, readonly=True, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


def test_ribbon_has_positions_and_copywriting_entries(client: TestClient) -> None:
    page = client.get("/").text
    assert 'data-action="positions-overview"' in page
    assert ">Позиции<" in page
    assert 'data-action="content-pages"' in page
    assert ">Копирайтинг<" in page


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _walk(nodes) -> Iterator[object]:
    for node in nodes or []:
        yield node
        yield from _walk(getattr(node, "children", None))


def _tree(project_path: Path, tab: str = "results") -> list:
    with KapProject(str(project_path), readonly=True) as project:
        return list(project.tree(tab))


def _group_with_phrases(project_path: Path, tab: str = "results") -> tuple[int, str]:
    for node in _walk(_tree(project_path, tab)):
        if getattr(node, "phrase_count", 0):
            return int(node.id), str(node.name)
    raise AssertionError("sample project has no group with phrases")


def _group_names(project_path: Path, tab: str = "results") -> dict[int, str]:
    return {int(node.id): str(node.name) for node in _walk(_tree(project_path, tab))}


def _group_ids(project_path: Path, tab: str = "results") -> set[int]:
    return set(_group_names(project_path, tab))


def _project_group(project_path: Path, group_id: int):
    with KapProject(str(project_path), readonly=True) as project:
        return project.group(group_id)


def _phrases(project_path: Path, group_id: int) -> list:
    with KapProject(str(project_path), readonly=True) as project:
        return list(project.phrases(group_id, None, 50, 0))


def _create_group(client: TestClient, name: str, parent_id: int = 0, tab: str = "results") -> int:
    response = client.post(
        "/groups",
        data={"name": name, "parent_id": str(parent_id), "tab": tab, "next": "/tree?tab=" + tab},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith("/groups/"), location
    return int(location.rsplit("/", 1)[-1])


def _drain_flash(client: TestClient) -> None:
    """Render any pending flash so later pages contain only page content."""
    client.get("/")


def _properties(project_path: Path) -> dict[str, str]:
    with KapProject(str(project_path), readonly=True) as project:
        rows = project.connection.execute(
            "SELECT PropertyName, PropertyValue FROM Properties WHERE PropertyName LIKE 'OSS.%'"
        ).fetchall()
    return {str(row[0]): str(row[1]) for row in rows}


def _phrase_rows(body: str) -> list[tuple[int, str]]:
    matches = re.findall(
        r'<td class="mono muted">(\d+)</td>\s*<td class="phrase">(.*?)</td>', body, re.S
    )
    return [(int(row_id), html.unescape(text)) for row_id, text in matches]


# ---------------------------------------------------------------------------
# read-only pages
# ---------------------------------------------------------------------------


def test_workspace_page(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "ka-app" in response.text
    assert "workspace.js" in response.text


def test_workspace_tree_api(client: TestClient, project_path: Path) -> None:
    clusters = client.get("/api/workspace/tree", params={"tab": "clusters"})
    assert clusters.status_code == 200
    payload = clusters.json()
    assert payload["tab"] == "clusters"
    assert payload["nodes"]
    assert payload["stats"]["groups"] >= 1
    assert any(node.get("strength") is not None for node in payload["nodes"])

    results = client.get("/api/workspace/tree", params={"tab": "results"})
    assert results.status_code == 200
    assert results.json()["nodes"]


def test_workspace_phrases_api(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path, "clusters")
    response = client.get(
        "/api/workspace/phrases",
        params={"tab": "clusters", "group_id": group_id, "limit": 5},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["phrases"]
    assert payload["total"] >= len(payload["phrases"])
    assert "volume" in payload["phrases"][0]


def test_workspace_nested_result_group_phrases(
    client: TestClient, project_path: Path
) -> None:
    """A nested right-pane group must return its own phrase rows.

    Regression: the results branch scoped the query on ``Phrases.idTab``
    (always 1) instead of ``ResTable.idTab`` (2), so expanding a subgroup
    silently returned zero phrases.
    """
    tab_id = client.get("/api/workspace/tree", params={"tab": "results"}).json()["tab_id"]
    with KapProject(str(project_path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT r.parentID FROM ResTable r "
            "JOIN ResTable p ON p.id = r.parentID AND p.isGroup = 1 "
            "WHERE r.isGroup = 0 AND p.parentID <> 0 AND r.idTab = ? "
            "GROUP BY r.parentID ORDER BY count(*) DESC LIMIT 1",
            (tab_id,),
        ).fetchone()
    assert row is not None, "sample project has no nested group with phrase rows"
    group_id = int(row[0])
    response = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "tab_id": tab_id},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["tab_id"] == tab_id
    assert payload["phrases"], f"nested result group {group_id} returned no phrases"
    assert payload["total"] >= len(payload["phrases"])


def test_workspace_cluster_api(client: TestClient, project_path: Path) -> None:
    client.post(
        "/api/workspace/settings",
        data={
            "mode": "hard",
            "strength": "2",
            "top_n": "20",
            "migration": "1",
            "extend_semantic": "1",
        },
    )
    response = client.post(
        "/api/workspace/cluster",
        data={
            "mode": "middle",
            "strength": "3",
            "top_n": "10",
            "engine": "google",
            "migration": "0",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["clusters"] > 0
    assert payload["phrases"] > 0
    assert payload["stats"]["groups"] >= 1
    # «Расширение семантики» adds visible phrases to existing right-pane
    # groups; the reference project has members that match by URL overlap.
    assert payload["expanded"] > 0
    props = _properties(project_path)
    assert props["OSS.ClusteringMode"] == "middle"
    assert props["OSS.ClusteringStrength"] == "3"
    assert props["OSS.TopN"] == "10"
    assert props["OSS.Migration"] == "0"
    assert props["OSS.ClusteringExtendSemantic"] == "1"


def test_workspace_tree_volumes(client: TestClient) -> None:
    response = client.get("/api/workspace/tree", params={"tab": "results"})
    assert response.status_code == 200
    nodes = response.json()["nodes"]

    def first_with_phrases(items):
        for node in items:
            if node["total"]:
                return node
            found = first_with_phrases(node["children"])
            if found:
                return found
        return None

    node = first_with_phrases(nodes)
    assert node is not None
    assert isinstance(node["volume"], (int, float))
    assert isinstance(node["min_volume"], (int, float))


def test_workspace_group_writes(client: TestClient, project_path: Path) -> None:
    created = client.post(
        "/api/workspace/groups",
        data={"tab": "results", "name": "OSS workspace group", "parent_id": "0"},
    )
    assert created.status_code == 200, created.text
    group_id = created.json()["id"]
    assert group_id in _group_ids(project_path, "results")

    renamed = client.post(
        f"/api/workspace/groups/{group_id}/rename",
        data={"tab": "results", "name": "OSS workspace renamed"},
    )
    assert renamed.status_code == 200, renamed.text
    assert _group_names(project_path, "results")[group_id] == "OSS workspace renamed"

    parent_id, _name = _group_with_phrases(project_path, "results")
    moved = client.post(
        f"/api/workspace/groups/{group_id}/move",
        data={"tab": "results", "parent_id": str(parent_id)},
    )
    assert moved.status_code == 200, moved.text
    assert _project_group(project_path, group_id).parent_id == parent_id

    deleted = client.post(
        f"/api/workspace/groups/{group_id}/delete",
        data={"tab": "results", "recursive": "1"},
    )
    assert deleted.status_code == 200, deleted.text
    assert group_id not in _group_ids(project_path, "results")


def test_workspace_phrase_writes(client: TestClient, project_path: Path) -> None:
    source_id, _name = _group_with_phrases(project_path, "results")
    target_id = _create_group(client, "OSS phrase target")
    created = client.post(
        "/api/workspace/phrases",
        data={"group_id": str(source_id), "text": "oss workspace phrase"},
    )
    assert created.status_code == 200, created.text
    row_id = created.json()["row_id"]
    assert any(item.row_id == row_id for item in _phrases(project_path, source_id))

    moved = client.post(
        f"/api/workspace/phrases/{row_id}/move",
        data={"group_id": str(target_id)},
    )
    assert moved.status_code == 200, moved.text
    assert any(item.row_id == row_id for item in _phrases(project_path, target_id))

    deleted = client.post(f"/api/workspace/phrases/{row_id}/delete")
    assert deleted.status_code == 200, deleted.text
    assert not any(item.row_id == row_id for item in _phrases(project_path, target_id))


def test_workspace_writes_rejected_when_readonly(readonly_client: TestClient) -> None:
    response = readonly_client.post(
        "/api/workspace/groups",
        data={"tab": "results", "name": "nope", "parent_id": "0"},
    )
    assert response.status_code == 403
    assert "error" in response.json()


def test_overview(client: TestClient, project_path: Path) -> None:
    response = client.get("/overview")
    assert response.status_code == 200
    body = response.text
    assert "Обзор проекта" in body
    assert project_path.name in body
    assert "Целостность" in body
    assert "Экспорт" in body
    assert "/static/app.css" in body


def test_overview_export_labels_match_endpoints(client: TestClient) -> None:
    """The CSV button exports SERP rows, so it says «поисковой выдачи»."""
    body = client.get("/overview").text
    csv_labels = [
        label.strip()
        for label in re.findall(r'<a[^>]+href="/export\.csv"[^>]*>([^<]+)</a>', body)
    ]
    xlsx_labels = [
        label.strip()
        for label in re.findall(r'<a[^>]+href="/export\.xlsx"[^>]*>([^<]+)</a>', body)
    ]
    assert "Экспорт поисковой выдачи в CSV" in csv_labels
    assert "Экспорт всех фраз в CSV" not in csv_labels
    assert "Экспорт всех фраз в XLSX" in xlsx_labels


def test_tree_results(client: TestClient, project_path: Path) -> None:
    response = client.get("/tree?tab=results")
    assert response.status_code == 200
    assert "Дерево групп" in response.text
    names = _group_names(project_path, "results")
    assert names, "sample project has no result groups"
    sample = next(iter(names.values()))
    assert html.escape(sample) in response.text


def test_tree_clusters(client: TestClient, project_path: Path) -> None:
    response = client.get("/tree?tab=clusters")
    assert response.status_code == 200
    assert "Кластеры" in response.text


def test_workspace_group_counter_uses_child_count(
    client: TestClient, project_path: Path
) -> None:
    """Oracle «кол-во»: nested groups -> children/phrases, leaf -> phrases."""
    payload = client.get("/api/workspace/tree", params={"tab": "results"}).json()
    assert payload["nodes"], "sample project has no result groups"
    root = payload["nodes"][0]
    assert int(root["child_count"]) > 0
    assert int(root["total"]) >= int(root["child_count"])
    leaf = next(
        node
        for node in _walk_nodes(payload["nodes"])
        if int(node["child_count"]) == 0 and int(node["total"]) > 0
    )
    assert leaf["total"] > 0


def _walk_nodes(nodes):
    for node in nodes:
        yield node
        yield from _walk_nodes(node.get("children") or [])


def test_workspace_selection_markup_and_export_menu(client: TestClient) -> None:
    body = client.get("/").text
    assert 'data-dropdown="export-results"' in body
    assert 'data-dropdown="export-clusters"' in body
    assert "/export.kc4" in body
    assert "Key Collector" in body
    script = client.get("/static/workspace.js").text
    assert "data-select" in script
    assert "child_count" in script


def test_export_kc4_is_key_collector_xml(client: TestClient) -> None:
    response = client.get("/export.kc4")
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"<?xml")
    assert b"<XMLFieldsKC>" in response.content
    assert "attachment" in response.headers.get("content-disposition", "")


def test_niche_page(client: TestClient) -> None:
    response = client.get("/niche?engine=google")
    assert response.status_code == 200
    assert "Топ тематики" in response.text
    assert "Google" in response.text


def test_workspace_positions_actions(
    client: TestClient, project_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Import, export, check and prune are wired to PositionStore."""
    # Импорт принимает только существующий NameIn: столбец создаём заранее.
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path)) as project:
        PositionStore(project).add_column(
            PositionColumn(name="CPS_WEB", url="https://www.hubspot.com", top=10)
        )
    sample = PROJECT_ROOT / "docs" / "audit" / "sources" / "samples" / "2.xlsx"
    response = client.post(
        "/api/workspace/positions/import",
        files={
            "file": (
                "2.xlsx",
                sample.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        data={"column": "CPS_WEB"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] > 0
    assert response.json()["column"] == "CPS_WEB"

    listing = client.get("/api/workspace/positions").json()
    assert any(column["name"] == "CPS_WEB" for column in listing["columns"])
    overview = client.get(
        "/api/workspace/positions/overview", params={"column": "CPS_WEB", "limit": 5}
    ).json()
    assert overview["column"] == "CPS_WEB"
    assert overview["total"] > 0
    assert 0 < len(overview["items"]) <= 5
    assert overview["items"][0]["date"]
    assert overview["items"][0]["value"] >= 0

    # The created column is registered like the oracle's CollectPositions row.
    connection = sqlite3.connect(str(project_path))
    try:
        settings = connection.execute(
            "SELECT ParamName, ColumnType FROM ColumnsSettings WHERE NameIn = 'CPS_WEB'"
        ).fetchone()
        assert settings == ("G()", 3)
        tabs = connection.execute(
            "SELECT IdTab FROM ColumnsSettingsByTabs WHERE NameIn = 'CPS_WEB' ORDER BY IdTab"
        ).fetchall()
        tab_ids = [
            int(row[0]) for row in connection.execute("SELECT id FROM Tabs ORDER BY id")
        ]
        assert [int(row[0]) for row in tabs] == tab_ids
    finally:
        connection.close()

    # A dated snapshot for a right-pane phrase gives the File export a value;
    # the vendor sample above added history only for left-pane phrases.
    from keyassort.crypto import decrypt

    connection = sqlite3.connect(str(project_path))
    try:
        cipher = connection.execute(
            "SELECT p.Phrase FROM ResTable r JOIN Phrases p ON p.Id = r.PhraseID "
            "WHERE r.isGroup = 0 AND p.Phrase <> '' LIMIT 1"
        ).fetchone()[0]
    finally:
        connection.close()
    top_phrase = decrypt(cipher)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Ключевое слово", "05.06.2023"])
    writer.writerow([top_phrase, 4])
    extra = client.post(
        "/api/workspace/positions/import",
        files={"file": ("snapshot.csv", buffer.getvalue().encode("utf-8"), "text/csv")},
        data={"column": "CPS_WEB"},
    )
    assert extra.status_code == 200, extra.text
    assert extra.json()["imported"] == 1

    exported = client.get("/api/workspace/positions/export.xlsx")
    assert exported.status_code == 200
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(exported.content), read_only=True)
    try:
        # The File menu serves the engine-named summary workbook, not history.
        assert workbook.sheetnames == ["G()"]
        worksheet = workbook["G()"]
        rows = list(worksheet.iter_rows(values_only=True))
    finally:
        workbook.close()
    assert [row[0] for row in rows[:8]] == [
        "Процент запросов в ТОП5",
        "Процент запросов в ТОП10",
        "Процент запросов в ТОП20",
        "Процент запросов в ТОП30",
        "Процент запросов в ТОП50",
        "Выпал из ТОП",
        "Средняя Позиция",
        "Видимость сайта",
    ]
    assert rows[8][:2] == ("Фраза", "Категория")
    assert rows[8][10] == "05.06.2023"  # newest dated column
    assert any(row[10] == 4 for row in rows[9:])

    history = client.get("/api/workspace/positions/history.xlsx")
    assert history.status_code == 200
    workbook = load_workbook(io.BytesIO(history.content), read_only=True)
    try:
        assert workbook.sheetnames == ["История позиций"]
        worksheet = workbook["История позиций"]
        header = next(worksheet.iter_rows(values_only=True))
    finally:
        workbook.close()
    assert header[0] == "Ключевое слово"
    assert "CPS_WEB" in header

    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_serp",
        lambda self, phrases, **kwargs: {},
    )
    connection = sqlite3.connect(str(project_path))
    try:
        phrase_id = int(connection.execute("SELECT Id FROM Phrases LIMIT 1").fetchone()[0])
    finally:
        connection.close()
    checked = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_WEB", "ids": str(phrase_id)},
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["written"] == 1
    # Движок берётся из ParsingType столбца; неизвестная область/столбец — 4xx.
    refused = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_WEB", "scope": "nope"},
    )
    assert refused.status_code == 400
    unknown = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_NOPE", "scope": "left"},
    )
    assert unknown.status_code == 400

    preview = client.get("/api/workspace/positions/prune?before=2999-01-01")
    assert preview.status_code == 200, preview.text
    assert preview.json()["count"] > 0

    # без явного подтверждения строки не удаляются
    unconfirmed = client.post(
        "/api/workspace/positions/prune", data={"before": "2999-01-01"}
    )
    assert unconfirmed.status_code == 400
    assert client.get("/api/workspace/positions/prune?before=2999-01-01").json()["count"] > 0

    pruned = client.post(
        "/api/workspace/positions/prune",
        data={"before": "2999-01-01", "confirm": "1"},
    )
    assert pruned.status_code == 200, pruned.text
    assert pruned.json()["removed"] > 0


def test_workspace_positions_check_scope(
    client: TestClient, project_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Область проверки left|right|both пишет строки только выбранной панели."""
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path)) as project:
        store = PositionStore(project)
        for name in ("CPS_SCOPE_L", "CPS_SCOPE_R", "CPS_SCOPE_B"):
            store.add_column(PositionColumn(name=name, url="https://example.com", top=5))
        left = set(_collect_scope_ids(project.connection, "left", "clusters", None))
        right = set(_collect_scope_ids(project.connection, "right", "clusters", None))
    assert left and right and not (left & right)

    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_serp",
        lambda self, phrases, **kwargs: {},
    )

    def check(column: str, scope: str) -> set[int]:
        response = client.post(
            "/api/workspace/positions/check",
            data={"columns": column, "scope": scope},
        )
        assert response.status_code == 200, response.text
        connection = sqlite3.connect(str(project_path))
        try:
            return {
                int(row[0])
                for row in connection.execute(
                    "SELECT PhraseId FROM Positions WHERE NameIn = ?", (column,)
                )
            }
        finally:
            connection.close()

    only_left = check("CPS_SCOPE_L", "left")
    assert only_left and only_left <= left
    assert not (only_left & right)
    only_right = check("CPS_SCOPE_R", "right")
    assert only_right and only_right <= right
    assert not (only_right & left)
    both = check("CPS_SCOPE_B", "both")
    assert both <= (left | right)
    assert both & left and both & right


def test_workspace_positions_inspect_and_mapping(
    client: TestClient, project_path: Path
) -> None:
    """The inspect endpoint feeds the mapping step used by the import modal."""
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path)) as project:
        store = PositionStore(project)
        store.add_column(PositionColumn(name="CPS_MAP_NO_DATE", top=10))
        store.add_column(PositionColumn(name="CPS_MAP", top=10))
    body = (
        "Фраза;Позиция 1;Позиция 2\n"
        "купить слона;5;7\n"
        "слон цена;3;\n"
    ).encode("utf-8")
    inspected = client.post(
        "/api/workspace/positions/inspect",
        files={"file": ("snapshot.csv", body, "text/csv")},
    )
    assert inspected.status_code == 200, inspected.text
    payload = inspected.json()
    assert payload["file"] == "snapshot.csv"
    assert payload["rows"] == 2
    assert payload["columns"] == [
        {"index": 0, "letter": "A", "header": "Фраза", "sample": "купить слона"},
        {"index": 1, "letter": "B", "header": "Позиция 1", "sample": "5"},
        {"index": 2, "letter": "C", "header": "Позиция 2", "sample": "7"},
    ]
    assert payload["suggested_phrase_column"] == 0
    assert payload["suggested_position_columns"] == []

    refused = client.post(
        "/api/workspace/positions/import",
        files={"file": ("snapshot.csv", body, "text/csv")},
        data={
            "column": "CPS_MAP_NO_DATE",
            "mapping": "1",
            "phrase_column": "0",
            "position_columns": ["1"],
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "Для столбцов без даты укажите дату импорта"

    # неизвестное имя столбца: 4xx без записи данных
    unknown = client.post(
        "/api/workspace/positions/import",
        files={"file": ("snapshot.csv", body, "text/csv")},
        data={"column": "CPS_FREE_TEXT"},
    )
    assert unknown.status_code == 400, unknown.text
    connection = sqlite3.connect(str(project_path))
    try:
        assert connection.execute(
            "SELECT count(*) FROM Positions WHERE NameIn = 'CPS_FREE_TEXT'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT count(*) FROM PositionColumnsSettings WHERE NameIn = 'CPS_FREE_TEXT'"
        ).fetchone()[0] == 0
    finally:
        connection.close()

    imported = client.post(
        "/api/workspace/positions/import",
        files={"file": ("snapshot.csv", body, "text/csv")},
        data={
            "column": "CPS_MAP",
            "mapping": "1",
            "phrase_column": "0",
            "position_columns": ["1"],
            "default_date": "2026-12-04",
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["imported"] == 2
    assert imported.json()["column"] == "CPS_MAP"

    from keyassort.crypto import decrypt

    expected_date = "2026-12-04"
    connection = sqlite3.connect(str(project_path))
    try:
        stored = {
            (decrypt(row[0]), str(row[1]), int(row[2]))
            for row in connection.execute(
                "SELECT p.Phrase, pos.Date, pos.Value FROM Positions pos "
                "JOIN Phrases p ON p.Id = pos.PhraseId WHERE pos.NameIn = 'CPS_MAP'"
            )
        }
    finally:
        connection.close()
    assert stored == {
        ("купить слона", expected_date, 5),
        ("слон цена", expected_date, 3),
    }


def test_workspace_positions_import_requires_mapped_column(
    client: TestClient, project_path: Path
) -> None:
    """Importing through a mapping with no position column is refused."""
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path)) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_EMPTY_MAP", top=10))
    body = "Фраза;Позиция 1\nкупить слона;5\n".encode("utf-8")
    response = client.post(
        "/api/workspace/positions/import",
        files={"file": ("snapshot.csv", body, "text/csv")},
        data={"column": "CPS_EMPTY_MAP", "mapping": "1", "phrase_column": "0"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"] == (
        "Необходимо указать как минимум один столбец для импорта"
    )


def test_workspace_positions_import_options(
    client: TestClient, project_path: Path
) -> None:
    """The wizard's replace/remove-old checkboxes move real DB rows."""
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path)) as project:
        store = PositionStore(project)
        store.add_column(PositionColumn(name="CPS_OPT_A", top=10))
        store.add_column(PositionColumn(name="CPS_OPT_B", top=10))
    first = "Фраза;05.05.2023\nкупить слона;5\n".encode("utf-8")
    changed = "Фраза;05.05.2023\nкупить слона;9\n".encode("utf-8")
    for column in ("CPS_OPT_A", "CPS_OPT_B"):
        response = client.post(
            "/api/workspace/positions/import",
            files={"file": ("first.csv", first, "text/csv")},
            data={
                "column": column,
                "mapping": "1",
                "phrase_column": "0",
                "position_columns": "1",
            },
        )
        assert response.status_code == 200, response.text
    # «замена при совпадении» off: existing value stays.
    response = client.post(
        "/api/workspace/positions/import",
        files={"file": ("changed.csv", changed, "text/csv")},
        data={
            "column": "CPS_OPT_A",
            "mapping": "1",
            "phrase_column": "0",
            "position_columns": "1",
            "replace": "0",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 0
    with KapProject(str(project_path)) as project:
        values = [
            int(row[0])
            for row in project.connection.execute(
                "SELECT Value FROM Positions WHERE NameIn = 'CPS_OPT_A'"
            )
        ]
        assert values == [5]
        # «удалить все позиции по всем столбцам»: CPS_OPT_B disappears.
        response = client.post(
            "/api/workspace/positions/import",
            files={"file": ("changed.csv", changed, "text/csv")},
            data={
                "column": "CPS_OPT_A",
                "mapping": "1",
                "phrase_column": "0",
                "position_columns": "1",
                "remove_old": "1",
            },
        )
        assert response.status_code == 200, response.text
        # охват оракула — все фразы выбранного столбца, CPS_OPT_B цел
        assert response.json()["removed"] == 1
        rows = project.connection.execute(
            "SELECT NameIn, Value FROM Positions ORDER BY NameIn"
        ).fetchall()
        assert [(str(row[0]), int(row[1])) for row in rows] == [
            ("CPS_OPT_A", 9),
            ("CPS_OPT_B", 5),
        ]


def test_workspace_topics_api(client: TestClient, project_path: Path) -> None:
    """The popup API is project-wide by default and scoped on request."""
    conn = sqlite3.connect(str(project_path))
    try:
        pairs = conn.execute(
            "SELECT p.Cluster, count(*) AS n FROM SprUrls s "
            "JOIN Phrases p ON p.Id = s.id_phrase WHERE s.Disabled = 0 "
            "GROUP BY p.Cluster ORDER BY n DESC LIMIT 2"
        ).fetchall()
        assert len(pairs) == 2, "sample project needs at least two clusters with SERP rows"
        cluster_a, cluster_b = int(pairs[0][0]), int(pairs[1][0])
        expected = conn.execute(
            "WITH RECURSIVE tree(id) AS ("
            "  SELECT Id FROM Clusters WHERE Id = ?"
            "  UNION ALL"
            "  SELECT c.Id FROM Clusters c JOIN tree t ON c.ParentID = t.id"
            ") "
            "SELECT u.Protocol || '://' || u.Host AS origin, "
            "count(*) AS mentions, count(DISTINCT s.id_phrase) AS phrases "
            "FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
            "JOIN Phrases p ON p.Id = s.id_phrase "
            "WHERE p.Cluster IN (SELECT id FROM tree) AND s.Disabled = 0 "
            "AND u.Protocol != '' AND s.SearchSystem = 2 "
            "GROUP BY origin HAVING mentions >= 10 "
            "ORDER BY mentions DESC, origin LIMIT 1",
            (cluster_a,),
        ).fetchone()
        group_row = conn.execute(
            "SELECT leaf.parentID, count(*) AS n FROM ResTable leaf "
            "JOIN ResTable g ON g.id = leaf.parentID AND g.isGroup = 1 "
            "WHERE leaf.isGroup = 0 GROUP BY leaf.parentID "
            "ORDER BY n DESC, leaf.parentID LIMIT 1"
        ).fetchone()
        assert group_row is not None, "sample project needs a group with phrases"
        group_id = int(group_row[0])
        group_expected = conn.execute(
            "WITH RECURSIVE subtree(id) AS ("
            "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
            "  UNION ALL"
            "  SELECT r.id FROM ResTable r JOIN subtree s ON r.parentID = s.id"
            "  WHERE r.isGroup = 1"
            ") "
            "SELECT u.Protocol || '://' || u.Host AS origin, "
            "count(*) AS mentions, count(DISTINCT s.id_phrase) AS phrases "
            "FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
            "WHERE EXISTS (SELECT 1 FROM ResTable leaf JOIN subtree ON subtree.id = leaf.parentID "
            "WHERE leaf.PhraseID = s.id_phrase AND leaf.isGroup = 0) "
            "AND s.Disabled = 0 AND u.Protocol != '' "
            "AND s.SearchSystem = 2 "
            "GROUP BY origin HAVING mentions >= 1 "
            "ORDER BY mentions DESC, origin LIMIT 1",
            (group_id,),
        ).fetchone()
        global_expected = conn.execute(
            "SELECT u.Protocol || '://' || u.Host AS origin "
            "FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
            "WHERE s.Disabled = 0 AND u.Protocol != '' "
            "AND s.SearchSystem = 2 GROUP BY origin HAVING count(*) >= 10 "
            "ORDER BY count(*) DESC, origin LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert expected is not None and group_expected is not None and global_expected is not None

    response = client.get(
        "/api/workspace/topics",
        params={
            "cluster_id": cluster_a,
            "engine": "google",
            "min_occurrences": 10,
            "limit": 10000,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["cluster_id"] == cluster_a
    assert payload["group_id"] is None
    assert payload["engine"] == "google"
    assert payload["min_occurrences"] == 10
    first = payload["rows"][0]
    assert (first["url"], first["mentions"], first["phrases"]) == (
        expected[0],
        expected[1],
        expected[2],
    )

    other = client.get(
        "/api/workspace/topics",
        params={"cluster_id": cluster_b, "engine": "google", "limit": 10000},
    ).json()
    other_urls = {row["url"] for row in other["rows"]}
    assert other_urls
    assert other_urls != {row["url"] for row in payload["rows"]}

    group_payload = client.get(
        "/api/workspace/topics",
        params={
            "group_id": group_id,
            "engine": "google",
            "min_occurrences": 1,
            "limit": 10000,
        },
    ).json()
    assert group_payload["group_id"] == group_id
    assert group_payload["cluster_id"] is None
    first_group = group_payload["rows"][0]
    assert (first_group["url"], first_group["mentions"], first_group["phrases"]) == (
        group_expected[0],
        group_expected[1],
        group_expected[2],
    )

    global_payload = client.get(
        "/api/workspace/topics", params={"engine": "google", "limit": 10000}
    ).json()
    assert global_payload["cluster_id"] is None
    assert global_payload["rows"][0]["url"] == global_expected[0]
    assert len(global_payload["rows"]) > len(payload["rows"])

    from openpyxl import load_workbook

    exported = client.get(
        "/api/workspace/topics.xlsx", params={"engine": "google", "limit": 10000}
    )
    assert exported.status_code == 200
    workbook = load_workbook(io.BytesIO(exported.content), read_only=True)
    worksheet = workbook["Google"]
    sheet_rows = list(worksheet.iter_rows(values_only=True))
    assert sheet_rows[0] == ("№", "URL", "Упоминаний в ТОП", "Запросов в ТОП")
    assert sheet_rows[1][1] == global_expected[0]


def test_tree_unknown_tab(client: TestClient) -> None:
    response = client.get("/tree?tab=nope")
    assert response.status_code == 400
    assert "Неизвестная вкладка" in response.text


def test_group_page(client: TestClient, project_path: Path) -> None:
    group_id, name = _group_with_phrases(project_path)
    response = client.get(f"/groups/{group_id}")
    assert response.status_code == 200
    body = response.text
    assert html.escape(name) in body
    assert f"#{group_id}" in body
    assert "Фразы" in body
    assert "Переименовать" in body
    assert "Переместить" in body


def test_group_page_unknown_id(client: TestClient) -> None:
    response = client.get("/groups/999999999")
    assert response.status_code == 404
    assert "не найдена" in response.text


def test_cluster_group_page(client: TestClient, project_path: Path) -> None:
    with KapProject(str(project_path), readonly=True) as project:
        clusters = list(project.groups(None, "clusters"))
    if not clusters:
        pytest.skip("sample project has no clusters")
    cluster = clusters[0]
    response = client.get(f"/groups/{cluster.id}?tab=clusters")
    assert response.status_code == 200
    body = response.text
    assert html.escape(str(cluster.name)) in body
    assert "Кластеры" in body
    assert "Добавить фразу" not in body


def test_group_phrases_fragment(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    response = client.get(
        f"/groups/{group_id}/phrases?page=1&limit=5",
        headers={"X-Requested-With": "fetch"},
    )
    assert response.status_code == 200
    body = response.text
    assert "<html" not in body.lower()
    assert 'id="phrases-panel"' in body


def test_group_phrases_pagination(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    first = client.get(
        f"/groups/{group_id}/phrases?page=1&limit=3",
        headers={"X-Requested-With": "fetch"},
    )
    second = client.get(
        f"/groups/{group_id}/phrases?page=2&limit=3",
        headers={"X-Requested-With": "fetch"},
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.text != second.text
    rows = _phrases(project_path, group_id)
    assert rows, "expected phrases in the sample group"
    assert html.escape(rows[0].text) in first.text


def test_group_search_within_group(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    rows = _phrases(project_path, group_id)
    text = rows[0].text
    needle = max((word for word in text.split() if len(word) >= 3), key=len, default=text)
    response = client.get(f"/groups/{group_id}/phrases?search={needle}")
    assert response.status_code == 200
    assert html.escape(needle) in response.text


def test_global_search(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    rows = _phrases(project_path, group_id)
    text = rows[0].text
    needle = max((word for word in text.split() if len(word) >= 3), key=len, default=text)
    response = client.get("/search", params={"q": needle})
    assert response.status_code == 200
    body = response.text
    assert "Глобальный поиск" in body
    assert html.escape(needle) in body


def test_global_search_empty_query(client: TestClient) -> None:
    response = client.get("/search")
    assert response.status_code == 200
    assert "Глобальный поиск" in response.text


def test_static_assets(client: TestClient) -> None:
    css = client.get("/static/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]


# ---------------------------------------------------------------------------
# group writes
# ---------------------------------------------------------------------------


def test_create_group(client: TestClient, project_path: Path) -> None:
    name = "Тестовая группа QA"
    response = client.post(
        "/groups",
        data={"name": name, "parent_id": "0", "tab": "results", "next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "создана" in response.text
    assert name in _group_names(project_path).values()


def test_create_group_empty_name(client: TestClient, project_path: Path) -> None:
    before = _group_ids(project_path)
    response = client.post(
        "/groups",
        data={"name": "   ", "parent_id": "0", "tab": "results", "next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "не может быть пустым" in response.text
    assert _group_ids(project_path) == before


def test_rename_group(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Старое имя")
    response = client.post(
        f"/groups/{group_id}/rename",
        data={"name": "Новое имя QA", "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "переименована" in response.text
    assert _project_group(project_path, group_id).name == "Новое имя QA"


def test_move_group(client: TestClient, project_path: Path) -> None:
    parent_id = _create_group(client, "Родитель QA")
    child_id = _create_group(client, "Потомок QA")
    response = client.post(
        f"/groups/{child_id}/move",
        data={"new_parent_id": str(parent_id), "next": f"/groups/{child_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "перемещена" in response.text
    assert int(_project_group(project_path, child_id).parent_id) == parent_id


def test_delete_empty_group(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Удаляемая QA")
    response = client.post(
        f"/groups/{group_id}/delete",
        data={"next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "удалена" in response.text
    assert group_id not in _group_ids(project_path)


def test_delete_non_empty_group_needs_recursive(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "С фразой QA")
    client.post(
        "/phrases",
        data={"group_id": str(group_id), "text": "проверочная фраза", "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert _phrases(project_path, group_id), "phrase was not added"

    refused = client.post(
        f"/groups/{group_id}/delete",
        data={"next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert refused.status_code == 200
    assert group_id in _group_ids(project_path), "non-recursive delete must refuse a non-empty group"

    deleted = client.post(
        f"/groups/{group_id}/delete",
        data={"recursive": "1", "next": "/tree?tab=results"},
        follow_redirects=True,
    )
    assert deleted.status_code == 200
    assert "удалена" in deleted.text
    assert group_id not in _group_ids(project_path)


# ---------------------------------------------------------------------------
# phrase writes
# ---------------------------------------------------------------------------


def test_add_phrase(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Группа для фраз QA")
    text = "купить пластиковые окна недорого"
    response = client.post(
        "/phrases",
        data={"group_id": str(group_id), "text": text, "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Фраза добавлена" in response.text
    texts = [phrase.text for phrase in _phrases(project_path, group_id)]
    assert text in texts


def test_delete_phrase(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "Группа удаления фраз QA")
    client.post(
        "/phrases",
        data={"group_id": str(group_id), "text": "фраза на удаление", "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    phrase = _phrases(project_path, group_id)[0]
    response = client.post(
        f"/phrases/{phrase.row_id}/delete",
        data={"group_id": str(group_id), "next": f"/groups/{group_id}"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Фраза удалена" in response.text
    assert not _phrases(project_path, group_id)


def test_move_phrase(client: TestClient, project_path: Path) -> None:
    source_id = _create_group(client, "Источник QA")
    target_id = _create_group(client, "Цель QA")
    client.post(
        "/phrases",
        data={"group_id": str(source_id), "text": "перемещаемая фраза", "next": f"/groups/{source_id}"},
        follow_redirects=True,
    )
    phrase = _phrases(project_path, source_id)[0]
    response = client.post(
        f"/phrases/{phrase.row_id}/move",
        data={
            "group_id": str(source_id),
            "new_group_id": str(target_id),
            "next": f"/groups/{source_id}",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Фраза перемещена" in response.text
    moved = _phrases(project_path, target_id)
    assert [item.text for item in moved] == ["перемещаемая фраза"]


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------


def test_export_csv(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    response = client.get(f"/export.csv?group_id={group_id}")
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert len(response.content) > 0
    text = response.content.decode("utf-8-sig")
    assert text.strip(), "exported CSV is empty"


def test_export_csv_all(client: TestClient) -> None:
    response = client.get("/export.csv")
    assert response.status_code == 200
    assert len(response.content) > 0


def test_export_xlsx(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    response = client.get(f"/export.xlsx?group_id={group_id}")
    assert response.status_code == 200
    assert "spreadsheetml" in response.headers["content-type"]
    assert response.content[:2] == b"PK", "XLSX payload is not a zip archive"


# ---------------------------------------------------------------------------
# settings (SET-05..SET-07)
# ---------------------------------------------------------------------------


def test_settings_page(client: TestClient) -> None:
    response = client.get("/settings")
    assert response.status_code == 200
    body = response.text
    assert "Настройки" in body
    assert "OSS.ClusteringMode" in body
    assert 'name="mode"' in body and 'name="mode" disabled' not in body
    assert 'name="strength"' in body
    assert 'name="top_n"' in body
    assert 'name="migration"' in body


def test_settings_save(client: TestClient, project_path: Path) -> None:
    response = client.post(
        "/settings",
        data={"mode": "hard", "strength": "5", "top_n": "25", "migration": "1"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Настройки сохранены" in response.text
    assert _properties(project_path) == {
        "OSS.ClusteringMode": "hard",
        "OSS.ClusteringStrength": "5",
        "OSS.TopN": "25",
        "OSS.Migration": "1",
        "OSS.ClusteringSite": "0",
        "OSS.ClusteringExtendSemantic": "0",
        "OSS.ClusteringMarkers": "0",
        "OSS.ClusteringExcludeYandexServices": "0",
        "OSS.ClusteringExcludeMainPages": "0",
        "OSS.ClusteringExcludeNPS": "0",
        "OSS.ClusteringExcludeSpectr": "0",
        "OSS.ClusteringExcludeNewResults": "0",
        "OSS.ClusteringExcludeListUrls": "0",
        "OSS.ClusteringCustomUrls": "",
    }
    page = client.get("/settings").text
    assert 'value="5"' in page
    assert 'value="25"' in page
    assert "checked" in page


def test_settings_save_preserves_clustering_extras(
    client: TestClient, project_path: Path
) -> None:
    client.post(
        "/api/workspace/settings",
        data={
            "mode": "middle",
            "strength": "3",
            "top_n": "10",
            "migration": "1",
            "site_clustering": "1",
            "use_markers": "1",
            "custom_urls": "keep.example",
        },
    )
    client.post(
        "/settings",
        data={"mode": "soft", "strength": "4", "top_n": "30", "migration": ""},
        follow_redirects=True,
    )
    props = _properties(project_path)
    assert props["OSS.ClusteringMode"] == "soft"
    assert props["OSS.ClusteringStrength"] == "4"
    assert props["OSS.ClusteringSite"] == "1"
    assert props["OSS.ClusteringMarkers"] == "1"
    assert props["OSS.ClusteringCustomUrls"] == "keep.example"


def test_settings_rejects_invalid(client: TestClient, project_path: Path) -> None:
    response = client.post(
        "/settings",
        data={"mode": "nope", "strength": "0", "top_n": "0"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Неизвестный тип кластеризации" in response.text
    assert _properties(project_path) == {}


# ---------------------------------------------------------------------------
# sorting scopes (SET-18)
# ---------------------------------------------------------------------------


def test_tree_sort_by_name(client: TestClient, project_path: Path) -> None:
    _create_group(client, "Яяя сортировка QA")
    _create_group(client, "Ааа сортировка QA")
    _drain_flash(client)
    default = client.get("/tree?tab=results").text
    ordered = client.get("/tree?tab=results&sort=name").text
    assert "Яяя сортировка QA" in default and "Ааа сортировка QA" in default
    assert default.index("Яяя сортировка QA") < default.index("Ааа сортировка QA")
    assert ordered.index("Ааа сортировка QA") < ordered.index("Яяя сортировка QA")


def test_tree_sort_count_and_order(client: TestClient) -> None:
    for sort in ("count", "sort_order"):
        response = client.get(f"/tree?tab=results&sort={sort}")
        assert response.status_code == 200, sort
        assert "Дерево групп" in response.text


def test_tree_unknown_sort(client: TestClient) -> None:
    response = client.get("/tree?tab=results&sort=bogus")
    assert response.status_code == 400
    assert "Неизвестная сортировка" in response.text


def test_sort_nodes_scopes() -> None:
    def nodes() -> list[dict]:
        return [
            {"id": 1, "name": "b", "count": 5, "sort_order": 2, "children": []},
            {
                "id": 2,
                "name": "a",
                "count": 1,
                "sort_order": 1,
                "children": [
                    {"id": 3, "name": "z", "count": 9, "sort_order": 1, "children": []},
                    {"id": 4, "name": "y", "count": 2, "sort_order": 2, "children": []},
                ],
            },
        ]

    assert [node["id"] for node in _sort_nodes(nodes(), "name")] == [2, 1]
    assert [node["id"] for node in _sort_nodes(nodes(), "count")] == [1, 2]
    by_order = _sort_nodes(nodes(), "sort_order")
    assert [node["id"] for node in by_order] == [2, 1]
    assert [child["id"] for child in by_order[0]["children"]] == [3, 4]


def test_group_phrases_sort(client: TestClient, project_path: Path) -> None:
    group_id, _name = _group_with_phrases(project_path)
    headers = {"X-Requested-With": "fetch"}
    default = client.get(f"/groups/{group_id}/phrases?limit=20", headers=headers)
    ordered = client.get(f"/groups/{group_id}/phrases?limit=20&sort=name", headers=headers)
    assert default.status_code == 200 and ordered.status_code == 200
    rows = _phrase_rows(default.text)
    assert rows, "expected phrases in the sample group"
    assert _phrase_rows(ordered.text) == sorted(rows, key=lambda row: (row[1].casefold(), row[0]))


# ---------------------------------------------------------------------------
# notifications (SET-19)
# ---------------------------------------------------------------------------


def test_flash_panel_visible(client: TestClient) -> None:
    response = client.post(
        "/groups",
        data={"name": "Флеш QA", "parent_id": "0", "tab": "results", "next": "/tree?tab=results"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    page = client.get("/tree?tab=results")
    assert page.status_code == 200
    assert "data-flash" in page.text
    assert "создана" in page.text
    assert 'href="/flash/clear?next=' in page.text


def test_flash_dismiss_clears_cookie(client: TestClient) -> None:
    client.post(
        "/groups",
        data={"name": "Флеш закрытие QA", "parent_id": "0", "tab": "results", "next": "/tree?tab=results"},
        follow_redirects=False,
    )
    assert client.cookies.get("ka_flash")
    cleared = client.get("/flash/clear?next=/tree?tab=results", follow_redirects=False)
    assert cleared.status_code == 303
    assert cleared.headers["location"] == "/tree?tab=results"
    assert client.cookies.get("ka_flash") is None
    assert "data-flash" not in client.get("/tree?tab=results").text


def test_workspace_notifications_read_settings_db(
    project_path: Path, settings_db: Path
) -> None:
    """The archive comes from the real ``SettingsDB.Notice`` table."""
    connection = sqlite3.connect(settings_db)
    connection.execute(
        "CREATE TABLE Notice (Id INTEGER PRIMARY KEY NOT NULL, Viewed INTEGER, "
        "StartDate TEXT, EndDate TEXT, HtmlText TEXT(3000), "
        "Recipient INTEGER DEFAULT 0 NOT NULL)"
    )
    connection.executemany(
        "INSERT INTO Notice VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                1,
                0,
                "2000-01-01 00:00:00",
                "2000-01-02 00:00:00",
                "<p>expired</p>",
                0,
            ),
            (
                2,
                0,
                "2020-01-01 00:00:00",
                "2099-01-02 00:00:00",
                "<p>active <strong>news</strong></p>",
                0,
            ),
        ],
    )
    connection.commit()
    connection.close()

    app = create_app(project_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        payload = test_client.get("/api/workspace/notifications").json()
        assert payload["available"] is True
        assert [item["id"] for item in payload["notices"]] == [2, 1]
        by_id = {item["id"]: item for item in payload["notices"]}
        assert by_id[2]["active"] is True
        assert by_id[1]["active"] is False
        assert by_id[2]["viewed"] is False
        assert "active" in by_id[2]["html"]

        marked = test_client.post("/api/workspace/notifications/2/viewed")
        assert marked.status_code == 200, marked.text
        updated = test_client.get("/api/workspace/notifications").json()
        assert {item["id"]: item for item in updated["notices"]}[2]["viewed"] is True

        missing = test_client.post("/api/workspace/notifications/999/viewed")
        assert missing.status_code == 404


def test_workspace_notifications_without_settings_db(
    project_path: Path, tmp_path: Path
) -> None:
    app = create_app(project_path, settings_db=tmp_path / "missing-SettingsDB.db")
    with TestClient(app) as test_client:
        payload = test_client.get("/api/workspace/notifications").json()
        assert payload == {"available": False, "notices": []}


def test_workspace_proxy_summary_reports_settings_db_pool(
    project_path: Path, settings_db: Path
) -> None:
    """The Proxy panel shows the real pool size without pretending to use it."""
    connection = sqlite3.connect(settings_db)
    connection.execute(
        "CREATE TABLE ProxyList (ID INTEGER PRIMARY KEY AUTOINCREMENT, IP TEXT, "
        "Port TEXT, Login TEXT, Password TEXT, TypeProxy INTEGER NOT NULL DEFAULT 0, "
        "isWorking INTEGER NOT NULL DEFAULT 1, cntCaptchas INTEGER NOT NULL DEFAULT 0, "
        "ReasonOff TEXT NOT NULL DEFAULT '')"
    )
    connection.executemany(
        "INSERT INTO ProxyList (IP, Port, isWorking) VALUES (?, ?, ?)",
        [("10.0.0.1", "8080", 1), ("10.0.0.2", "8080", 0)],
    )
    connection.commit()
    connection.close()

    app = create_app(project_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        proxy = test_client.get("/api/workspace/settings").json()["proxy"]
    assert proxy == {
        "available": True,
        "count": 2,
        "working": 1,
        "used_by_web": False,
    }


# ---------------------------------------------------------------------------
# read-only mode and safety
# ---------------------------------------------------------------------------


def test_readonly_pages(readonly_client: TestClient, project_path: Path) -> None:
    assert readonly_client.get("/").status_code == 200
    assert readonly_client.get("/tree?tab=results").status_code == 200
    group_id, _name = _group_with_phrases(project_path)
    assert readonly_client.get(f"/groups/{group_id}").status_code == 200
    tree = readonly_client.get("/tree?tab=results").text
    assert "Только чтение" in tree
    assert "Создать группу" not in tree


def test_readonly_blocks_writes(readonly_client: TestClient, project_path: Path) -> None:
    before = _group_ids(project_path)
    response = readonly_client.post(
        "/groups",
        data={"name": "Не должно появиться", "parent_id": "0", "tab": "results"},
    )
    assert response.status_code == 403
    assert "только для чтения" in response.text
    assert _group_ids(project_path) == before


def test_readonly_settings(readonly_client: TestClient, project_path: Path) -> None:
    page = readonly_client.get("/settings")
    assert page.status_code == 200
    assert 'name="mode" disabled' in page.text
    assert "только для чтения" in page.text

    response = readonly_client.post(
        "/settings",
        data={"mode": "soft", "strength": "9", "top_n": "99", "migration": "1"},
    )
    assert response.status_code == 403
    assert _properties(project_path) == {}


def test_source_project_is_not_modified(client: TestClient, kap_source: Path) -> None:
    before = kap_source.stat()
    client.post(
        "/groups",
        data={"name": "Проверка источника", "parent_id": "0", "tab": "results"},
        follow_redirects=True,
    )
    after = kap_source.stat()
    assert (before.st_size, before.st_mtime) == (after.st_size, after.st_mtime)


# ---------------------------------------------------------------------------
# workspace visible scope (Phrases.Visible / Clusters.Visible)
# ---------------------------------------------------------------------------


def _scalar(project_path: Path, sql: str, params: tuple = ()) -> int:
    with KapProject(str(project_path), readonly=True) as project:
        return int(project.connection.execute(sql, params).fetchone()[0])


def _property(project_path: Path, name: str) -> str:
    with KapProject(str(project_path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT PropertyValue FROM Properties WHERE PropertyName = ?", (name,)
        ).fetchone()
    return "" if row is None else str(row[0])


def _cluster_nodes(client: TestClient, hidden: int = 0) -> list[dict]:
    response = client.get("/api/workspace/tree", params={"tab": "clusters", "hidden": hidden})
    assert response.status_code == 200, response.text
    return response.json()["nodes"]


def _result_nodes(client: TestClient, hidden: int = 0) -> list[dict]:
    response = client.get("/api/workspace/tree", params={"tab": "results", "hidden": hidden})
    assert response.status_code == 200, response.text
    return response.json()["nodes"]


def _flat(nodes: list[dict]) -> list[dict]:
    found: list[dict] = []
    for node in nodes:
        found.append(node)
        found.extend(_flat(node.get("children") or []))
    return found


def test_workspace_visible_scope_counts(client: TestClient, project_path: Path) -> None:
    visible = _scalar(project_path, "SELECT count(*) FROM Phrases WHERE Visible = 1")
    collected = _scalar(
        project_path,
        "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
        "JOIN Phrases p ON p.Id = s.id_phrase WHERE p.Visible = 1",
    )
    payload = client.get("/api/workspace/tree", params={"tab": "clusters"}).json()
    stats = payload["stats"]
    assert stats["phrases"] == visible
    assert stats["collected"] == collected
    assert stats["groups"] == len(_flat(payload["nodes"]))
    assert sum(node["total"] for node in payload["nodes"]) == visible

    results = client.get("/api/workspace/tree", params={"tab": "results"}).json()
    assert results["stats"]["phrases"] == _scalar(
        project_path, "SELECT count(*) FROM ResTable WHERE isGroup = 0"
    )
    assert results["stats"]["total"] == _scalar(project_path, "SELECT count(*) FROM Phrases")


def test_workspace_cluster_tree_excludes_hidden_clusters(client: TestClient, project_path: Path) -> None:
    hidden = _scalar(project_path, "SELECT count(*) FROM Clusters WHERE Visible = 0")
    if not hidden:
        pytest.skip("sample project has no hidden clusters")
    visible_nodes = _flat(_cluster_nodes(client))
    all_nodes = _flat(_cluster_nodes(client, hidden=1))
    assert len(all_nodes) > len(visible_nodes)
    assert all(node["visible"] for node in visible_nodes)
    assert any(not node["visible"] for node in all_nodes)


def test_workspace_phrases_only_visible(client: TestClient, project_path: Path) -> None:
    hidden = _scalar(project_path, "SELECT count(*) FROM Phrases WHERE Visible = 0")
    if not hidden:
        pytest.skip("sample project has no hidden phrases")
    payload = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 1000}
    ).json()
    assert payload["phrases"]
    assert all(phrase["visible"] for phrase in payload["phrases"])
    assert payload["total"] == _scalar(
        project_path, "SELECT count(*) FROM Phrases WHERE Visible = 1 AND Cluster = -1"
    )


def test_workspace_visibility_toggle(client: TestClient, project_path: Path) -> None:
    node = next(node for node in _cluster_nodes(client) if node["id"] != -1)
    hidden = client.post(
        "/api/workspace/visibility", data={"kind": "cluster", "id": str(node["id"])}
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["visible"] is False
    assert _scalar(
        project_path, "SELECT Visible FROM Clusters WHERE Id = ?", (int(node["id"]),)
    ) == 0
    assert node["id"] not in [item["id"] for item in _cluster_nodes(client)]

    shown = client.post(
        "/api/workspace/visibility", data={"kind": "cluster", "id": str(node["id"])}
    )
    assert shown.json()["visible"] is True
    assert node["id"] in [item["id"] for item in _cluster_nodes(client)]

    phrase = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 1}
    ).json()["phrases"][0]
    response = client.post(
        "/api/workspace/visibility", data={"kind": "phrase", "id": str(phrase["phrase_id"])}
    )
    assert response.json()["visible"] is False
    assert _scalar(
        project_path, "SELECT Visible FROM Phrases WHERE Id = ?", (int(phrase["phrase_id"]),)
    ) == 0


def test_workspace_sentinel_stays_visible(client: TestClient) -> None:
    response = client.post("/api/workspace/visibility", data={"kind": "cluster", "id": "-1"})
    assert response.status_code == 200
    assert response.json()["visible"] is True


def test_workspace_right_eye_toggles_res_table_disabled(
    client: TestClient, project_path: Path
) -> None:
    """The right-pane eye must set ResTable.Disabled, not Phrases.Visible."""
    group_id, _name = _group_with_phrases(project_path, "results")
    phrase = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 1},
    ).json()["phrases"][0]
    visible_before = _scalar(
        project_path, "SELECT Visible FROM Phrases WHERE Id = ?", (int(phrase["phrase_id"]),)
    )

    hidden = client.post(
        "/api/workspace/visibility", data={"kind": "result", "id": str(phrase["row_id"])}
    )
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["visible"] is False
    assert _scalar(
        project_path, "SELECT Disabled FROM ResTable WHERE id = ?", (int(phrase["row_id"]),)
    ) == 1
    assert _scalar(
        project_path, "SELECT Visible FROM Phrases WHERE Id = ?", (int(phrase["phrase_id"]),)
    ) == visible_before

    listed = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 500},
    ).json()["phrases"]
    assert phrase["row_id"] not in [item["row_id"] for item in listed]
    with_hidden = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 500, "hidden": 1},
    ).json()["phrases"]
    restored = next(item for item in with_hidden if item["row_id"] == phrase["row_id"])
    assert restored["visible"] is False

    shown = client.post(
        "/api/workspace/visibility",
        data={"kind": "result", "id": str(phrase["row_id"]), "value": "1"},
    )
    assert shown.json()["visible"] is True
    assert _scalar(
        project_path, "SELECT Disabled FROM ResTable WHERE id = ?", (int(phrase["row_id"]),)
    ) == 0


def test_workspace_hidden_left_phrase_can_be_returned(
    client: TestClient, project_path: Path
) -> None:
    phrase = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 1}
    ).json()["phrases"][0]
    hidden = client.post(
        "/api/workspace/visibility", data={"kind": "phrase", "id": str(phrase["phrase_id"])}
    )
    assert hidden.json()["visible"] is False
    assert _scalar(
        project_path, "SELECT Visible FROM Phrases WHERE Id = ?", (int(phrase["phrase_id"]),)
    ) == 0

    listed = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 500}
    ).json()["phrases"]
    assert phrase["phrase_id"] not in [item["phrase_id"] for item in listed]
    with_hidden = client.get(
        "/api/workspace/phrases",
        params={"tab": "clusters", "group_id": -1, "limit": 500, "hidden": 1},
    ).json()["phrases"]
    restored = next(item for item in with_hidden if item["phrase_id"] == phrase["phrase_id"])
    assert restored["visible"] is False

    returned = client.post(
        "/api/workspace/visibility",
        data={"kind": "phrase", "id": str(phrase["phrase_id"]), "value": "1"},
    )
    assert returned.json()["visible"] is True
    listed = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 500}
    ).json()["phrases"]
    assert phrase["phrase_id"] in [item["phrase_id"] for item in listed]


def test_workspace_right_tree_hides_disabled_group(
    client: TestClient, project_path: Path
) -> None:
    group_id = _create_group(client, "OSS disabled group")
    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss disabled group phrase"},
    )
    default_ids = [node["id"] for node in _flat(_result_nodes(client))]
    assert group_id in default_ids

    hidden = client.post(
        "/api/workspace/visibility", data={"kind": "result", "id": str(group_id)}
    )
    assert hidden.status_code == 200, hidden.text
    assert _scalar(
        project_path, "SELECT Disabled FROM ResTable WHERE id = ?", (int(group_id),)
    ) == 1
    assert group_id not in [node["id"] for node in _flat(_result_nodes(client))]
    with_hidden = {node["id"]: node for node in _flat(_result_nodes(client, hidden=1))}
    assert with_hidden[group_id]["visible"] is False
    assert _scalar(
        project_path,
        "SELECT count(*) FROM ResTable WHERE parentID = ? AND isGroup = 0",
        (int(group_id),),
    ) == 1

    client.post(
        "/api/workspace/visibility",
        data={"kind": "result", "id": str(group_id), "value": "1"},
    )
    assert group_id in [node["id"] for node in _flat(_result_nodes(client))]


def test_workspace_right_stats_exclude_disabled(
    client: TestClient, project_path: Path
) -> None:
    group_id, _name = _group_with_phrases(project_path, "results")
    before = client.get("/api/workspace/tree", params={"tab": "results"}).json()["stats"]
    phrase = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 1},
    ).json()["phrases"][0]
    client.post(
        "/api/workspace/visibility", data={"kind": "result", "id": str(phrase["row_id"])}
    )
    after = client.get("/api/workspace/tree", params={"tab": "results"}).json()["stats"]
    assert after["phrases"] == before["phrases"] - 1
    assert after["groups"] <= before["groups"]


# ---------------------------------------------------------------------------
# workspace tabs, columns, colour
# ---------------------------------------------------------------------------


def test_workspace_tabs_crud(client: TestClient, project_path: Path) -> None:
    created = client.post("/api/workspace/tabs", data={"pane": "clusters"})
    assert created.status_code == 200, created.text
    tab = created.json()
    assert tab["id"] > 0
    assert tab["name"].startswith("Вкладка")

    tabs = client.get("/api/workspace/tabs").json()["tabs"]["clusters"]
    assert tab["id"] in [item["id"] for item in tabs]

    empty = client.get(
        "/api/workspace/tree", params={"tab": "clusters", "tab_id": tab["id"]}
    ).json()
    assert empty["tab_id"] == tab["id"]
    assert empty["nodes"] == []
    assert empty["stats"]["phrases"] == 0

    renamed = client.post(
        f"/api/workspace/tabs/{tab['id']}/rename", data={"name": "OSS tab"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "OSS tab"

    deleted = client.post(f"/api/workspace/tabs/{tab['id']}/delete")
    assert deleted.status_code == 200
    remaining = client.get("/api/workspace/tabs").json()["tabs"]["clusters"]
    assert tab["id"] not in [item["id"] for item in remaining]
    assert _scalar(
        project_path, "SELECT Disabled FROM Tabs WHERE id = ?", (int(tab["id"]),)
    ) == 1


def test_workspace_last_tab_cannot_be_deleted(client: TestClient) -> None:
    tabs = client.get("/api/workspace/tabs").json()["tabs"]["clusters"]
    assert len(tabs) == 1
    response = client.post(f"/api/workspace/tabs/{tabs[0]['id']}/delete")
    assert response.status_code == 400
    assert "последнюю" in response.json()["error"]


def test_workspace_columns_roundtrip(client: TestClient, project_path: Path) -> None:
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    keys = [column["key"] for column in payload["columns"]]
    assert "CountItems" in keys and "P_N1" in keys

    saved = client.post(
        "/api/workspace/columns",
        data={"tab": "results", "tab_id": str(payload["tab_id"]), "visible": "P_N1,P_S3"},
    )
    assert saved.status_code == 200, saved.text
    updated = client.get(
        "/api/workspace/columns",
        params={"tab": "results", "tab_id": payload["tab_id"]},
    ).json()
    visible = [column["key"] for column in updated["columns"] if column["visible"]]
    assert visible == ["P_N1", "P_S3"]
    assert _scalar(
        project_path,
        "SELECT Visible FROM ColumnsSettingsByTabs WHERE IdTab = ? AND NameIn = 'CountItems'",
        (int(payload["tab_id"]),),
    ) == 0

    bad = client.post(
        "/api/workspace/columns",
        data={"tab": "results", "tab_id": str(payload["tab_id"]), "visible": "Bogus"},
    )
    assert bad.status_code == 400


def test_workspace_columns_use_project_param_names(
    client: TestClient, project_path: Path
) -> None:
    """Шапка берёт ParamNameNew проекта: оракул показывает `ws`, не словарь."""
    with KapProject(str(project_path), readonly=False) as project:
        project.connection.execute(
            "UPDATE ColumnsSettings SET ParamNameNew = 'ws' WHERE NameIn = 'P_N1'"
        )
        project.connection.commit()
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    column = next(item for item in payload["columns"] if item["key"] == "P_N1")
    assert column["label"] == "ws"


def test_workspace_create_position_column(client: TestClient, project_path: Path) -> None:
    """The manager's «Добавить столбец» registers a configured position column."""
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    assert not [item for item in payload["columns"] if item["key"].startswith("CPS_")]

    created = client.post(
        "/api/workspace/positions/columns",
        data={
            "source": "google",
            "url": "bozz.one",
            "top": "20",
            "google_domain": ".com",
            "region_id": "213",
            "language": "ru",
            "device": "0",
            "url_match_mode": "2",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["name"] == "CPS_1"
    assert body["label"] == (
        "Google(https://bozz.one, XMLRiver.com, TOP 20, *.com, , 213, desktop)"
    )

    with KapProject(str(project_path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT ParsingType, URL, Subdomain, TOP, GoogleDomain, RegionId, "
            "Language, Device, UrlMatchMode FROM PositionColumnsSettings "
            "WHERE NameIn = 'CPS_1'"
        ).fetchone()
        assert tuple(row) == (
            0,
            "https://bozz.one",
            0,
            20,
            ".com",
            213,
            "ru",
            0,
            2,
        )
        columns = project.connection.execute(
            "SELECT ColumnType, ParamName FROM ColumnsSettings WHERE NameIn = 'CPS_1'"
        ).fetchone()
        assert tuple(columns) == (3, "G()")
        tabs = project.connection.execute(
            "SELECT count(*) FROM ColumnsSettingsByTabs WHERE NameIn = 'CPS_1'"
        ).fetchone()[0]
        assert tabs >= 1

    updated = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    dynamic = next(item for item in updated["columns"] if item["key"] == "CPS_1")
    assert dynamic["visible"] is True
    assert dynamic["label"] == body["label"]
    assert dynamic["position_column"] is True
    assert dynamic["target_url"] == "https://bozz.one"
    # Сетка строит короткий `G(...)` по движку и региону (каталог в JS).
    assert dynamic["parsing_type"] == 0
    assert dynamic["region_id"] == 213
    assert dynamic["device"] == 0

    saved = client.post(
        "/api/workspace/columns",
        data={
            "tab": "results",
            "tab_id": str(updated["tab_id"]),
            "visible": "CPS_1",
        },
    )
    assert saved.status_code == 200, saved.text
    visible = [
        item["key"]
        for item in client.get(
            "/api/workspace/columns",
            params={"tab": "results", "tab_id": updated["tab_id"]},
        ).json()["columns"]
        if item["visible"]
    ]
    assert visible == ["CPS_1"]

    second = client.post(
        "/api/workspace/positions/columns",
        data={
            "source": "yandex_xml",
            "url": "https://example.com",
            "top": "10",
            "google_domain": ".ru",
            "region_id": "2",
            "language": "-",
            "device": "2",
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["name"] == "CPS_2"
    with KapProject(str(project_path), readonly=True) as project:
        assert tuple(
            project.connection.execute(
                "SELECT ParsingType, ParamName FROM PositionColumnsSettings "
                "JOIN ColumnsSettings USING (NameIn) WHERE NameIn = 'CPS_2'"
            ).fetchone()
        ) == (2, "Y()")

    # COL-06: same engine, different profile = separate column/history.
    third = client.post(
        "/api/workspace/positions/columns",
        data={
            "source": "google",
            "url": "bozz.one",
            "top": "50",
            "google_domain": ".com",
            "region_id": "1011969",
            "language": "ru",
            "device": "0",
        },
    )
    assert third.status_code == 200, third.text
    assert third.json()["name"] == "CPS_3"
    profiles = [
        item for item in client.get(
            "/api/workspace/columns", params={"tab": "results"}
        ).json()["columns"] if item["key"].startswith("CPS_")
    ]
    assert [item["key"] for item in profiles] == ["CPS_1", "CPS_2", "CPS_3"]
    assert len({item["label"] for item in profiles}) == 3
    left_profiles = [
        item for item in client.get(
            "/api/workspace/columns", params={"tab": "clusters"}
        ).json()["columns"] if item["key"].startswith("CPS_")
    ]
    assert [item["key"] for item in left_profiles] == ["CPS_1", "CPS_2", "CPS_3"]

    for bad in (
        {"source": "google", "url": ""},
        {"source": "google", "url": "https://"},
        {"source": "bing", "url": "example.com"},
        {"source": "google", "url": "example.com", "device": "9"},
        {"source": "google", "url": "example.com", "top": "0"},
        {"source": "google", "url": "example.com", "region_id": "-1"},
    ):
        response = client.post("/api/workspace/positions/columns", data=bad)
        assert response.status_code == 400, (bad, response.text)


def test_workspace_position_history_payload(
    client: TestClient, project_path: Path
) -> None:
    """Position cells get the latest value, previous value and found URL."""
    group_id, _name = _group_with_phrases(project_path)
    phrases = _phrases(project_path, group_id)
    assert phrases
    phrase_id = int(phrases[0].phrase_id)
    assert client.post(
        "/api/workspace/positions/columns",
        data={
            "source": "google",
            "url": "example.org",
            "top": "10",
            "region_id": "213",
        },
    ).status_code == 200
    with KapProject(str(project_path), readonly=False) as project:
        conn = project.connection
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, '', '')",
            ("https://other.example/page", "other.example"),
        )
        url_id = int(cursor.lastrowid or 0)
        conn.executemany(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, 'CPS_1', ?, ?, 2, ?)",
            [
                (phrase_id, "2026-12-01 00:00:00", 25, url_id),
                (phrase_id, "2026-12-02 00:00:00", 12, url_id),
            ],
        )
        conn.commit()

    payload = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 50},
    ).json()
    row = next(item for item in payload["phrases"] if int(item["phrase_id"]) == phrase_id)
    assert row["positions"]["CPS_1"] == {
        "date": "2026-12-02",
        "value": 12,
        "previous": 25,
        "url": "https://other.example/page",
    }

    tree = client.get(
        "/api/workspace/tree",
        params={"tab": "results", "history_column": "CPS_1"},
    ).json()
    assert tree["position_dates"] == ["2026-12-02", "2026-12-01"]
    advanced = client.get(
        "/api/workspace/phrases",
        params={
            "tab": "results", "group_id": group_id, "limit": 50,
            "history_column": "CPS_1",
        },
    ).json()
    advanced_row = next(
        item for item in advanced["phrases"] if int(item["phrase_id"]) == phrase_id
    )
    assert advanced_row["history"] == [
        {"date": "2026-12-01", "value": 25, "url": "https://other.example/page"},
        {"date": "2026-12-02", "value": 12, "url": "https://other.example/page"},
    ]

    history = client.get(
        "/api/workspace/positions/history",
        params={"phrase_id": phrase_id, "column": "CPS_1"},
    ).json()["history"]
    assert [item["date"] for item in history] == ["2026-12-01", "2026-12-02"]
    assert [item["value"] for item in history] == [25, 12]
    assert history[-1]["url"] == "https://other.example/page"
    assert 'data-modal="position-history"' in client.get("/").text
    assert "function openPositionHistory" in (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")


def test_workspace_position_stats_ranges_and_moves(
    client: TestClient, project_path: Path
) -> None:
    """STAT-01 ranges are disjoint; STAT-02 counts entry/exit as moves.

    Оракул 3.0, проект stat-movers (16 фраз, TOP10): вход 0→4/0→10 и выход
    10→0/4→0 вошли в счётчики — ↑6/↓6, а не 4/4 по переходам между рангами.
    """
    group_id, _name = _group_with_phrases(project_path)
    phrases = _phrases(project_path, group_id)
    for index in range(len(phrases), 8):
        assert client.post(
            "/api/workspace/phrases",
            data={"group_id": str(group_id), "text": f"stats-extra-{index}"},
        ).status_code == 200
    phrases = _phrases(project_path, group_id)[:8]
    assert len(phrases) == 8
    assert client.post(
        "/api/workspace/positions/columns",
        data={"source": "google", "url": "example.org", "top": "30"},
    ).status_code == 200
    current = [1, 3, 4, 10, 11, 30, 31, 0]
    previous = [3, 2, 0, 0, 0, 0, 0, 0]
    with KapProject(str(project_path), readonly=False) as project:
        conn = project.connection
        rows = []
        for phrase, old, new in zip(phrases, previous, current):
            rows.append((int(phrase.phrase_id), "2026-11-01 00:00:00", old, -1))
            rows.append((int(phrase.phrase_id), "2026-11-02 00:00:00", new, -1))
        conn.executemany(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, 'CPS_1', ?, ?, 2, ?)",
            rows,
        )
        conn.commit()

    payload = client.get(
        "/api/workspace/position-stats", params={"column": "CPS_1"}
    ).json()
    assert payload["top1_3"] == 2
    assert payload["top4_10"] == 2
    assert payload["top11_30"] == 2
    assert payload["up"] == 6
    assert payload["down"] == 1
    assert payload["measured"] == 8
    assert payload["columns"] == ["CPS_1"]

    # Второй столбец той же вкладки входит в те же счётчики: оракул 3.1.0
    # суммирует все профили (3+25+6 и ↑18 при 15 фразах).
    assert client.post(
        "/api/workspace/positions/columns",
        data={"source": "yandex", "url": "example.net", "top": "30"},
    ).status_code == 200
    with KapProject(str(project_path), readonly=False) as project:
        project.connection.executemany(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, 'CPS_2', ?, ?, 1, ?)",
            [
                (int(phrases[0].phrase_id), "2026-11-01 00:00:00", 9, -1),
                (int(phrases[0].phrase_id), "2026-11-02 00:00:00", 2, -1),
            ],
        )
        project.connection.commit()
    both = client.get(
        "/api/workspace/position-stats", params={"column": "CPS_1"}
    ).json()
    assert both["columns"] == ["CPS_1", "CPS_2"]
    assert both["measured"] == 9
    assert both["top1_3"] == 3
    assert both["up"] == 7

    # Неизвестный столбец не сужает область: счётчики вкладки те же.
    tab = client.get(
        "/api/workspace/position-stats", params={"column": "CPS_404"}
    ).json()
    assert tab["measured"] == 9


def test_workspace_target_url_phrase_and_group(
    client: TestClient, project_path: Path
) -> None:
    """URL-02/03: the per-phrase oracle target is written to TargetURLId+P_S5."""
    group_id, _name = _group_with_phrases(project_path)
    phrase = _phrases(project_path, group_id)[0]
    phrase_id = int(phrase.phrase_id)
    target = "https://bozz.one/solutions/cleaning/"

    saved = client.post(
        "/api/workspace/group-ops",
        data={
            "action": "target-url",
            "entries": __import__("json").dumps([
                {"tab": "results", "kind": "phrase", "id": phrase_id,
                 "phrase_id": phrase_id}
            ]),
            "url": target,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["updated"] == 1
    with KapProject(str(project_path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT p.TargetURLId, u.url, v.P_S5 FROM Phrases p "
            "LEFT JOIN UrlsAll u ON u.id = p.TargetURLId "
            "LEFT JOIN ParValueImp v ON v.ID = p.Id WHERE p.Id = ?",
            (phrase_id,),
        ).fetchone()
        assert int(row[0]) > 0
        assert row[1] == target
        assert row[2] == target

    payload = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 50},
    ).json()
    row = next(item for item in payload["phrases"] if int(item["phrase_id"]) == phrase_id)
    assert row["target_url"] == target

    # A group target expands to all leaf phrases of the subtree.
    saved_group = client.post(
        "/api/workspace/group-ops",
        data={
            "action": "target-url",
            "entries": __import__("json").dumps([
                {"tab": "results", "kind": "group", "id": group_id}
            ]),
            "url": "https://bozz.one/group-target/",
        },
    )
    assert saved_group.status_code == 200, saved_group.text
    assert saved_group.json()["updated"] >= 2


def test_workspace_position_legend_markup(client: TestClient) -> None:
    """The legend keeps arrows for deltas and pink for target mismatches."""
    script = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")
    assert 'el("span", "ka-pos-missing", "-")' in script
    assert 'up ? "↑" : "↓"' in script
    assert "delta ? \" \" + delta : \"\"" in script
    assert 'cell.classList.add("ka-pos-mismatch")' in script
    css = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.css"
    ).read_text(encoding="utf-8")
    assert ".ka-pos-mismatch" in css
    assert "background" in css.split(".ka-pos-mismatch", 1)[1].split("}", 1)[0]

    body = client.get("/").text
    assert 'data-modal="position-legend"' in body
    assert "позиция сайта осталась неизменной" in body
    assert "позиция сайта улучшилась на 5 пунктов" in body
    assert "позиция сайта ухудшилась на 7 пунктов" in body
    assert "сайт попал в исследуемый ТОП" in body
    assert "сайт выпал из исследуемого ТОП" in body
    assert "целевой URL не совпадает с найденным" in body
    assert "12 <span class=\"ka-pos-arrow up\">↑ 5</span>" in body
    assert "25 <span class=\"ka-pos-arrow down\">↓ 7</span>" in body
    assert 'data-pos-stat="top1_3"' in body
    assert 'data-pos-stat="top4_10"' in body
    assert 'data-pos-stat="top11_30"' in body
    assert 'data-position-legend' in body


def test_workspace_region_catalog_separates_google_and_yandex() -> None:
    """S4 control values and Google Moscow must not use Yandex region ids."""
    tools = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace-tools.js"
    ).read_text(encoding="utf-8")
    for marker in (
        '{ id: 2004, name: "Afghanistan" }',
        '{ id: 2008, name: "Albania" }',
        '{ id: 2036, name: "Australia" }',
        '{ id: 2040, name: "Austria" }',
        '{ id: 2050, name: "Bangladesh" }',
        '{ id: 2112, name: "Belarus" }',
        '{ id: 2056, name: "Belgium" }',
        '{ id: 2072, name: "Botswana" }',
        '{ id: 1011969, name: "Moscow" }',
        "var yandexRegions = window.KA_YANDEX_REGIONS",
        "function regionCatalog()",
    ):
        assert marker in tools
    regions = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "regions.js"
    ).read_text(encoding="utf-8")
    yandex_match = re.search(r"window\.KA_YANDEX_REGIONS = (\[.*?\]);", regions)
    assert yandex_match
    yandex = json.loads(yandex_match.group(1))
    assert len(yandex) == 505
    assert [1095, "Абакан"] in yandex and [213, "Москва"] in yandex
    # Полные списки диалога: 193 домена и 44 языка из KeyAssort.exe.
    domains_match = re.search(r"window\.KA_GOOGLE_DOMAINS = (\[.*?\]);", regions)
    assert domains_match
    domains = json.loads(domains_match.group(1))
    assert len(domains) == 193 and ".com" in domains and ".co.uk" in domains and ".com.hk" in domains
    languages_match = re.search(r"window\.KA_LANGUAGES = (\[.*?\]);", regions)
    assert languages_match
    languages = json.loads(languages_match.group(1))
    assert len(languages) == 45 and ["ru", "Russian"] in languages
    assert "function fillPositionCatalogs" in tools
    # Значение списка — код API (lr), подпись — имя; в БД пишется код.
    assert "option.value = item[0]" in tools
    assert "el(\"option\", \"\", item[1])" in tools
    # Полный Google-каталог из KeyAssort.exe: 53 635 geotargets.
    assert "function ensureGoogleRegions" in tools
    google_regions = json.loads(
        (
            PROJECT_ROOT / "src" / "keyassort" / "web" / "static"
            / "google-regions.json"
        ).read_text(encoding="utf-8")
    )
    assert len(google_regions) > 53000
    assert [1011969, "Moscow,Moscow,Russia", 20950] in google_regions


def test_workspace_column_width_roundtrip(
    client: TestClient, project_path: Path
) -> None:
    """Widths are persisted under the vendor ``WidthLeft/Right_*`` keys."""
    saved = client.post(
        "/api/workspace/column-width",
        data={"tab": "results", "key": "P_N1", "width": "123"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["property"] == "WidthRight_P_N1"
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    assert payload["widths"]["P_N1"] == 123
    assert _property(project_path, "WidthRight_P_N1") == "123"

    left = client.post(
        "/api/workspace/column-width",
        data={"tab": "clusters", "key": "name", "width": "250"},
    )
    assert left.status_code == 200, left.text
    assert left.json()["property"] == "WidthLeft_Phrase"
    assert _property(project_path, "WidthLeft_Phrase") == "250"
    left_payload = client.get(
        "/api/workspace/columns", params={"tab": "clusters"}
    ).json()
    assert left_payload["widths"]["name"] == 250

    bad = client.post(
        "/api/workspace/column-width",
        data={"tab": "results", "key": "Bogus", "width": "100"},
    )
    assert bad.status_code == 400


def test_workspace_column_operation_aggregates(client: TestClient, project_path: Path) -> None:
    """The per-column Σ dialog stores GrOper and aggregates group rows."""
    group_id, _name = _group_with_phrases(project_path)
    columns = client.get("/api/workspace/columns", params={"tab": "results"}).json()["columns"]
    by_key = {column["key"]: column for column in columns}
    assert by_key["P_N1"]["aggregate"] is True
    assert by_key["P_S1"]["aggregate"] is False
    assert by_key["P_S1"]["filterable"] is True
    assert by_key["CountItems"]["filterable"] is False

    saved = client.post(
        "/api/workspace/column-operation", data={"key": "P_N1", "operation": "sum"}
    )
    assert saved.status_code == 200, saved.text
    with KapProject(str(project_path), readonly=True) as project:
        stored = project.connection.execute(
            "SELECT GrOper FROM ColumnsSettings WHERE NameIn = 'P_N1'"
        ).fetchone()
        expected = project.connection.execute(
            "SELECT SUM(v.P_N1) FROM ResTable r "
            "JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0 AND r.parentID = ?",
            (group_id,),
        ).fetchone()[0]
    assert stored is not None and str(stored[0]) == "sum"
    assert expected is not None

    def walk(nodes):
        for node in nodes:
            yield node
            yield from walk(node.get("children") or [])

    nodes = client.get("/api/workspace/tree", params={"tab": "results"}).json()["nodes"]
    node = next(item for item in walk(nodes) if int(item["id"]) == group_id)
    assert node["agg"]["P_N1"] == float(expected)

    # Parent groups must roll their children up; the oracle shows the same
    # subtree total on the language rows.
    with KapProject(str(project_path), readonly=True) as project:
        root_row = project.connection.execute(
            "SELECT g.id FROM ResTable g WHERE g.isGroup = 1 AND g.parentID = 0 "
            "AND EXISTS (SELECT 1 FROM ResTable c WHERE c.parentID = g.id "
            "AND c.isGroup = 1) ORDER BY g.id LIMIT 1"
        ).fetchone()
        assert root_row is not None
        root_id = int(root_row[0])
        expected_root = project.connection.execute(
            "WITH RECURSIVE tree(id) AS ("
            "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
            "  UNION ALL"
            "  SELECT r.id FROM ResTable r JOIN tree t ON r.parentID = t.id "
            "  WHERE r.isGroup = 1"
            ") "
            "SELECT SUM(v.P_N1) FROM ResTable r "
            "JOIN tree t ON r.parentID = t.id "
            "JOIN ParValueImp v ON v.ID = r.PhraseID "
            "WHERE r.isGroup = 0",
            (root_id,),
        ).fetchone()[0]
    assert expected_root is not None
    root = next(item for item in walk(nodes) if int(item["id"]) == root_id)
    assert root["agg"]["P_N1"] == float(expected_root)

    bad = client.post(
        "/api/workspace/column-operation", data={"key": "P_N1", "operation": "median"}
    )
    assert bad.status_code == 400


def test_workspace_color(client: TestClient, project_path: Path) -> None:
    node = next(node for node in _cluster_nodes(client) if node["id"] != -1)
    response = client.post(
        "/api/workspace/color",
        data={"kind": "cluster", "id": str(node["id"]), "color": "3"},
    )
    assert response.status_code == 200, response.text
    assert _scalar(
        project_path, "SELECT BackColor FROM Clusters WHERE Id = ?", (int(node["id"]),)
    ) == 3
    refreshed = next(
        item for item in _cluster_nodes(client) if item["id"] == node["id"]
    )
    assert refreshed["back_color"] == 3

    invalid = client.post(
        "/api/workspace/color",
        data={"kind": "cluster", "id": str(node["id"]), "color": "99"},
    )
    assert invalid.status_code == 400


def test_workspace_compare_requires_two_phrases(client: TestClient) -> None:
    payload = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 3}
    ).json()
    ids = [phrase["phrase_id"] for phrase in payload["phrases"]]
    assert len(ids) >= 2
    one = client.post("/api/workspace/compare", data={"ids": str(ids[0])})
    assert one.status_code == 400
    assert "минимум 2" in one.json()["error"]
    two = client.post("/api/workspace/compare", data={"ids": f"{ids[0]},{ids[1]}"})
    assert two.status_code == 200, two.text
    assert "phrases" in two.json()


# ---------------------------------------------------------------------------
# workspace tool endpoints
# ---------------------------------------------------------------------------


def test_workspace_settings_json(client: TestClient, project_path: Path) -> None:
    response = client.post(
        "/api/workspace/settings",
        data={
            "mode": "hard",
            "strength": "5",
            "top_n": "25",
            "migration": "1",
            "relevant_page": "example.com",
            "auto_collect": "1",
            "auto_time": "09:30",
            "weekdays": "Monday,Friday",
        },
    )
    assert response.status_code == 200, response.text
    props = _properties(project_path)
    assert props["OSS.ClusteringMode"] == "hard"
    assert props["OSS.ClusteringStrength"] == "5"
    assert _property(project_path, "URLRelevantPage") == "example.com"
    assert _property(project_path, "AutoCollectEnabled") == "1"
    assert _property(project_path, "AutoCollectTimeStart") == "01.01.2000 09:30:00"
    assert _property(project_path, "AutoCollectMonday") == "1"
    assert _property(project_path, "AutoCollectFriday") == "1"
    assert _property(project_path, "AutoCollectTuesday") == "0"

    read = client.get("/api/workspace/settings").json()
    assert read["clustering"]["mode"] == "hard"
    assert read["properties"]["URLRelevantPage"] == "example.com"


def test_workspace_autocheck_consumer(
    client: TestClient,
    project_path: Path,
    settings_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AutoCollect settings get a real consumer, Log row and SettingsDB copy."""
    import datetime as dt

    import keyassort.web.app as web_app
    from keyassort import crypto
    from keyassort.autocheck import WEEKDAYS
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path), readonly=False) as project:
        PositionStore(project).add_column(
            PositionColumn(name="CPS_AUTO", url="https://target.example", top=10)
        )
    connection = sqlite3.connect(settings_db)
    connection.execute(
        "CREATE TABLE Params (ParamName TEXT NOT NULL PRIMARY KEY, ParamValue TEXT)"
    )
    connection.commit()
    connection.close()

    today = WEEKDAYS[dt.datetime.now().weekday()]
    saved = client.post(
        "/api/workspace/settings",
        data={
            "auto_collect": "1",
            "auto_time": "00:00",
            "weekdays": today,
            "auto_columns": "CPS_AUTO",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["auto_columns"] == ["CPS_AUTO"]

    connection = sqlite3.connect(project_path)
    try:
        rows = connection.execute(
            "SELECT NameIn, TabId FROM AutoCollect"
        ).fetchall()
    finally:
        connection.close()
    assert [row[0] for row in rows] == ["CPS_AUTO"]
    assert int(rows[0][1]) > 0

    # Parameter<T>.SaveToDb mirrors the value into SettingsDB.Params.
    connection = sqlite3.connect(settings_db)
    try:
        params = dict(connection.execute("SELECT ParamName, ParamValue FROM Params"))
    finally:
        connection.close()
    assert crypto.decrypt_text(params["AutoCollectEnabled"]) == "1"
    assert crypto.decrypt_text(params["AutoCollectTimeStart"]) == "01.01.2000 00:00:00"

    auto = client.get("/api/workspace/settings").json()["autocheck"]
    assert auto["settings"]["enabled"] is True
    assert auto["settings"]["time"] == "00:00"
    assert auto["settings"]["columns"] == ["CPS_AUTO"]
    assert auto["schedule"]["due"] is True
    assert "CPS_AUTO" in auto["available_columns"]

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_serp",
        lambda self, phrases, **kwargs: {},
    )
    first = client.post("/api/workspace/autocheck/run")
    assert first.status_code == 200, first.text
    assert first.json()["written"] > 0
    connection = sqlite3.connect(project_path)
    try:
        log = connection.execute(
            "SELECT Message FROM Log ORDER BY Id DESC LIMIT 1"
        ).fetchone()
        positions = connection.execute(
            "SELECT COUNT(*) FROM Positions WHERE NameIn = 'CPS_AUTO'"
        ).fetchone()[0]
    finally:
        connection.close()
    assert log is not None and "Автопроверка" in str(log[0])
    assert int(positions) > 0

    # PositionsDAL.PositionExists semantics: a same-day rerun writes nothing.
    second = client.post("/api/workspace/autocheck/run", data={"force": "1"})
    assert second.status_code == 200, second.text
    assert second.json()["written"] == 0
    assert second.json()["skipped"] > 0

    client.post(
        "/api/workspace/settings",
        data={
            "auto_collect": "0",
            "auto_time": "00:00",
            "weekdays": today,
            "auto_columns": "CPS_AUTO",
        },
    )
    refused = client.post("/api/workspace/autocheck/run")
    assert refused.status_code == 400
    assert "выключена" in refused.json()["error"]

    forced = client.post("/api/workspace/autocheck/run", data={"force": "1"})
    assert forced.status_code == 200, forced.text
    assert forced.json()["written"] == 0


def test_workspace_settings_clustering_extras(
    client: TestClient, project_path: Path
) -> None:
    response = client.post(
        "/api/workspace/settings",
        data={
            "mode": "middle",
            "strength": "3",
            "top_n": "10",
            "migration": "1",
            "site_clustering": "1",
            "extend_semantic": "1",
            "use_markers": "1",
            "exclude_yandex_services": "1",
            "exclude_main_pages": "1",
            "exclude_nps": "1",
            "exclude_spectr": "1",
            "exclude_new_results": "1",
            "exclude_list_urls": "1",
            "custom_urls": "example.com\n# comment\n\nshop.example/sale\n",
        },
    )
    assert response.status_code == 200, response.text
    props = _properties(project_path)
    assert props["OSS.ClusteringSite"] == "1"
    assert props["OSS.ClusteringExtendSemantic"] == "1"
    assert props["OSS.ClusteringMarkers"] == "1"
    assert props["OSS.ClusteringExcludeYandexServices"] == "1"
    assert props["OSS.ClusteringExcludeMainPages"] == "1"
    assert props["OSS.ClusteringExcludeNPS"] == "1"
    assert props["OSS.ClusteringExcludeSpectr"] == "1"
    assert props["OSS.ClusteringExcludeNewResults"] == "1"
    assert props["OSS.ClusteringExcludeListUrls"] == "1"
    assert props["OSS.ClusteringCustomUrls"] == "example.com\n# comment\nshop.example/sale"

    read = client.get("/api/workspace/settings").json()["clustering"]
    assert read["site_clustering"] is True
    assert read["extend_semantic"] is True
    assert read["use_markers"] is True
    assert read["exclude_list_urls"] is True
    assert read["custom_urls"] == "example.com\n# comment\nshop.example/sale"


def test_workspace_marker_toggle(client: TestClient, project_path: Path) -> None:
    with KapProject(str(project_path), readonly=True) as project:
        phrase_id = int(
            project.connection.execute("SELECT Id FROM Phrases LIMIT 1").fetchone()[0]
        )
    first = client.post("/api/workspace/marker", data={"phrase_id": str(phrase_id)})
    assert first.status_code == 200, first.text
    assert first.json()["marker"] is True
    with KapProject(str(project_path), readonly=True) as project:
        assert (
            project.connection.execute(
                "SELECT Marker FROM Phrases WHERE Id = ?", (phrase_id,)
            ).fetchone()[0]
            == 1
        )
    second = client.post(
        "/api/workspace/marker",
        data={"phrase_id": str(phrase_id), "value": "0"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["marker"] is False


def test_workspace_marker_unknown_phrase(client: TestClient) -> None:
    response = client.post("/api/workspace/marker", data={"phrase_id": "999999999"})
    assert response.status_code == 404


def test_export_csv_is_serp_export_with_top(
    client: TestClient,
) -> None:
    shallow = client.get("/export.csv?top=1")
    deep = client.get("/export.csv?top=100")
    assert shallow.status_code == 200, shallow.text
    assert deep.status_code == 200, deep.text
    rows = list(csv.DictReader(io.StringIO(shallow.text.lstrip("\ufeff"))))
    assert rows
    assert set(rows[0]) == {"phrase", "position", "url", "engine"}
    assert all(int(row["position"]) <= 1 for row in rows)
    assert len(deep.text) >= len(shallow.text)


def test_cluster_settings_ui_covers_backend_keys() -> None:
    from keyassort.web.app import SETTINGS_KEYS

    template = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "templates" / "workspace.html"
    ).read_text(encoding="utf-8")
    ui_fields = {
        "strength": "clusterStrength",
        "mode": "clusterMode",
        "top_n": "clusterTop",
        "migration": "clusterMigration",
        "site_clustering": "clusterSite",
        "extend_semantic": "clusterExtendSemantic",
        "use_markers": "clusterMarkers",
        "exclude_yandex_services": "excludeYandexServices",
        "exclude_main_pages": "excludeMainPages",
        "exclude_nps": "excludeNps",
        "exclude_spectr": "excludeSpectr",
        "exclude_new_results": "excludeNewResults",
        "exclude_list_urls": "excludeListUrls",
        "custom_urls": "customUrls",
    }
    assert set(ui_fields) == set(SETTINGS_KEYS)
    for field in SETTINGS_KEYS:
        assert f'data-setting="{ui_fields[field]}"' in template, field


def test_settings_placeholders_are_disabled() -> None:
    template = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "templates" / "workspace.html"
    ).read_text(encoding="utf-8")
    for name in ("logToFile", "exportTop10", "autoRename", "tray", "sortLeft", "sortRight"):
        assert re.search(rf'data-setting="{name}"[^>]*disabled', template), name


def test_workspace_balance_endpoint(client: TestClient) -> None:
    response = client.get("/api/workspace/balance")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "balance" in payload
    assert payload["balance"] is None or isinstance(payload["balance"], (int, float))


def test_workspace_find_and_replace(client: TestClient, project_path: Path) -> None:
    group_id = _create_group(client, "OSS replace group")
    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss unique token phrase"},
    )
    found = client.post(
        "/api/workspace/find", data={"query": "unique token", "scope": "results"}
    )
    assert found.status_code == 200, found.text
    assert found.json()["count"] >= 1

    replaced = client.post(
        "/api/workspace/replace",
        data={"query": "unique token", "replacement": "replaced token", "scope": "results"},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["replaced"] >= 1
    texts = [phrase.text for phrase in _phrases(project_path, group_id)]
    assert "oss replaced token phrase" in texts


def test_workspace_find_rows_metadata(client: TestClient) -> None:
    """Find returns per-pane rows with area/tab/group and no silent cap."""
    group_id = _create_group(client, "OSS metadata group")
    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss metadata token"},
    )
    found = client.post(
        "/api/workspace/find",
        data={
            "query": "oss metadata token",
            "match": "phrase",
            "area": "right",
            "tabs": "all",
        },
    )
    assert found.status_code == 200, found.text
    payload = found.json()
    assert payload["count"] == 1
    assert payload["count_text"] == "Найдено фраз: 1"
    assert payload["total"] == payload["count"]
    assert payload["truncated"] is False
    row = payload["rows"][0]
    assert row["area"] == "right"
    assert row["tab_id"] == payload["right_tab_id"]
    assert row["tab_name"]
    assert row["group"] == "OSS metadata group"
    assert row["phrase_id"] > 0
    assert row["record_id"] > 0
    assert row["text"] == "oss metadata token"

    partial = client.post(
        "/api/workspace/find", data={"query": "oss metadata", "match": "phrase"}
    )
    assert partial.json()["count"] == 0

    exact_case = client.post(
        "/api/workspace/find",
        data={
            "query": "OSS METADATA TOKEN",
            "match": "phrase",
            "case_sensitive": "1",
        },
    )
    assert exact_case.json()["count"] == 0

    bad = client.post(
        "/api/workspace/find", data={"query": "metadata", "match": "sentence"}
    )
    assert bad.status_code == 400
    assert "режим слов" in bad.json()["error"]

    bad_regex = client.post(
        "/api/workspace/find", data={"query": "(", "regex": "1"}
    )
    assert bad_regex.status_code == 400
    assert "регулярное" in bad_regex.json()["error"]

    empty = client.post("/api/workspace/find", data={"query": "  "})
    assert empty.status_code == 400
    assert "Запрос" in empty.json()["error"]


def test_workspace_replace_ids_and_skipped(
    client: TestClient, project_path: Path
) -> None:
    """Replace one by ids, duplicate warnings and Russian 400 errors."""
    group_id = _create_group(client, "OSS replace ids")
    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss unique alpha"},
    )
    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss unique beta"},
    )
    found = client.post(
        "/api/workspace/find", data={"query": "unique", "area": "right"}
    )
    rows = found.json()["rows"]
    assert len(rows) == 2
    phrase_id = rows[0]["phrase_id"]

    replaced = client.post(
        "/api/workspace/replace",
        data={
            "query": "unique",
            "replacement": "shared",
            "area": "right",
            "ids": str(phrase_id),
        },
    )
    assert replaced.status_code == 200, replaced.text
    payload = replaced.json()
    assert payload["replaced"] == 1
    assert payload["changed_ids"] == [phrase_id]
    assert payload["count_text"] == "Было произведено замен 1"
    texts = [phrase.text for phrase in _phrases(project_path, group_id)]
    assert "oss shared alpha" in texts
    assert "oss unique beta" in texts

    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss dup one"},
    )
    client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group_id), "text": "oss dup two"},
    )
    two = client.post("/api/workspace/find", data={"query": "dup two"}).json()["rows"][0]
    collision = client.post(
        "/api/workspace/replace",
        data={
            "query": "dup two",
            "replacement": "dup one",
            "ids": str(two["phrase_id"]),
        },
    ).json()
    assert collision["replaced"] == 0
    assert collision["skipped"][0]["reason"] == "duplicate"
    assert "уже существует" in collision["skipped"][0]["message"]

    bad_ids = client.post(
        "/api/workspace/replace", data={"query": "unique", "ids": "abc"}
    )
    assert bad_ids.status_code == 400
    assert "Некорректный" in bad_ids.json()["error"]

    bad_area = client.post(
        "/api/workspace/find", data={"query": "unique", "area": "middle"}
    )
    assert bad_area.status_code == 400
    assert "область поиска" in bad_area.json()["error"]


def test_workspace_duplicates_and_stopwords(client: TestClient) -> None:
    duplicates = client.post(
        "/api/workspace/duplicates", data={"scope": "clusters", "exact": "1"}
    )
    assert duplicates.status_code == 200, duplicates.text
    assert "groups" in duplicates.json()
    stopwords = client.get("/api/workspace/stopwords")
    assert stopwords.status_code == 200
    assert "lists" in stopwords.json()


def test_workspace_log_and_positions(client: TestClient) -> None:
    log = client.get("/api/workspace/log", params={"limit": 5})
    assert log.status_code == 200
    assert len(log.json()["rows"]) <= 5
    positions = client.get("/api/workspace/positions")
    assert positions.status_code == 200
    assert isinstance(positions.json()["total"], int)


def test_workspace_cluster_phrase_move_and_delete(client: TestClient, project_path: Path) -> None:
    nodes = _cluster_nodes(client)
    targets = [node["id"] for node in nodes if node["id"] != -1]
    if len(targets) < 2:
        pytest.skip("sample project needs two visible clusters")
    phrase = client.get(
        "/api/workspace/phrases", params={"tab": "clusters", "group_id": -1, "limit": 1}
    ).json()["phrases"][0]
    moved = client.post(
        f"/api/workspace/phrases/{phrase['phrase_id']}/move",
        data={"group_id": str(targets[0]), "tab": "clusters"},
    )
    assert moved.status_code == 200, moved.text
    assert _scalar(
        project_path, "SELECT Cluster FROM Phrases WHERE Id = ?", (int(phrase["phrase_id"]),)
    ) == targets[0]

    deleted = client.post(
        f"/api/workspace/phrases/{phrase['phrase_id']}/delete", data={"tab": "clusters"}
    )
    assert deleted.status_code == 200, deleted.text
    assert _scalar(
        project_path, "SELECT count(*) FROM Phrases WHERE Id = ?", (int(phrase["phrase_id"]),)
    ) == 0


def test_workspace_new_endpoints_readonly(readonly_client: TestClient) -> None:
    tabs = readonly_client.get("/api/workspace/tabs").json()["tabs"]["clusters"]
    assert tabs
    assert readonly_client.post(
        "/api/workspace/visibility", data={"kind": "cluster", "id": "-1"}
    ).status_code == 403
    assert readonly_client.post(
        "/api/workspace/color", data={"kind": "cluster", "id": "-1", "color": "1"}
    ).status_code == 403
    assert readonly_client.post(
        "/api/workspace/tabs", data={"pane": "clusters"}
    ).status_code == 403


# ---------------------------------------------------------------------------
# workspace regression checks (dialogs and static assets)
# ---------------------------------------------------------------------------


def test_workspace_positions_api_reports_columns(
    client: TestClient, project_path: Path
) -> None:
    """A project with position columns must not crash the report endpoint."""
    from keyassort.positions import PositionColumn, PositionStore

    with KapProject(str(project_path), readonly=False) as project:
        PositionStore(project).add_column(
            PositionColumn(
                name="Импорт позиций",
                top=10,
                region_id=213,
                url="google.ru",
                language="ru",
            )
        )
    response = client.get("/api/workspace/positions")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["columns"] == [
        {
            "name": "Импорт позиций",
            "configured": True,
            "url": "google.ru",
            "top": 10,
            "region": 213,
            "language": "ru",
            "device": 0,
        }
    ]
    assert payload["total"] == 0


def test_workspace_collect_dialog_has_cancel_and_favicon(client: TestClient) -> None:
    body = client.get("/").text
    assert 'data-cancel="collect"' in body
    assert '<link rel="icon" href="data:,">' in body


def test_workspace_columns_manager_css_is_compact() -> None:
    css = (PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.css").read_text(
        encoding="utf-8"
    )
    assert ".ka-columns-list label { display: flex; flex-direction: row;" in css


def test_workspace_columns_manager_matches_oracle_layout(client: TestClient) -> None:
    """The manager has the oracle's action row, side tabs and position dialog."""
    body = client.get("/").text
    for marker in (
        'data-columns-action',
        "Скрыть/показать столбец",
        "Добавить столбец для сбора позиций",
        'name="columns-pane" value="clusters"',
        'name="columns-pane" value="results"',
        "data-columns-tab",
        "data-columns-list",
        'data-modal="position-column"',
        "Создание колонки сбора позиций",
        'name="position-source" value="google"',
        'name="position-source" value="yandex"',
        'name="position-source" value="yandex_xml"',
        "data-position-url",
        "data-position-subdomain",
        "data-position-scope",
        "data-position-top",
        "data-position-domain",
        "data-position-region-id",
        "data-position-choose-region",
        "data-position-language",
        "data-position-region-name",
        "data-position-device",
        'data-confirm="position-column"',
        "data-positions-create-column",
        'data-modal="regions"',
        "data-region-search",
        "data-region-list",
        'data-confirm="region"',
        "/static/regions.js",
    ):
        assert marker in body

    tools = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace-tools.js"
    ).read_text(encoding="utf-8")
    assert 'action.value === "add-position"' in tools
    assert '"/api/workspace/positions/columns"' in tools
    assert "function savePositionColumn" in tools
    assert "function applyPickedRegion" in tools
    assert "создайте столбец через «Вид → Управление столбцами»" in tools
    # Заголовок сетки — короткий `G(Moscow)`/`Y(Москва)`, не полная подпись.
    assert "function positionShortLabel" in tools
    assert "KA.positionShortLabel = positionShortLabel" in tools
    # ILSpy DevicesYandexXMLEnum: desktop/mobile, без tablet.
    assert "function syncPositionDevices" in tools
    assert 'positionSource() === "yandex_xml"' in tools
    # Розовый блок системных столбцов как в «Управлении столбцами» оракула.
    assert "ka-columns-system" in tools
    # Каталог Google: строки дерева регионов со скриншота S4.
    assert '{ id: 2660, name: "Anguilla" }' in tools
    assert '{ id: 2032, name: "Argentina" }' in tools
    assert '{ id: 2070, name: "Bosnia and Herzegovina" }' in tools
    css = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.css"
    ).read_text(encoding="utf-8")
    assert ".ka-columns-list label.ka-columns-system" in css

    assert "data-advanced-positions" in body
    assert "Расширенный режим столбцов позиций" in body
    workspace_js = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")
    assert "function applyAdvancedPositionMode" in workspace_js
    assert "function historyPositionCell" in workspace_js
    assert "position_dates" in workspace_js
    assert "KA.positionShortLabel" in workspace_js
    assert "Собрано данных по " in workspace_js
    # Даты расширенного режима — `01.09.2022` с точками.
    assert 'parts[2] + "." + parts[1] + "." + parts[0]' in workspace_js


def test_workspace_save_as_downloads_project_copy(
    client: TestClient, project_path: Path, tmp_path: Path
) -> None:
    """«Сохранить проект как…» returns a valid copy under the given name."""
    before = project_path.stat()
    response = client.get("/api/workspace/save-as", params={"name": "my-copy"})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/octet-stream"
    assert 'filename="my-copy.kap"' in response.headers["content-disposition"]
    assert response.content.startswith(b"SQLite format 3\x00")

    copy_path = tmp_path / "my-copy.kap"
    copy_path.write_bytes(response.content)
    with KapProject(str(project_path), readonly=True) as source, KapProject(
        str(copy_path), readonly=True
    ) as copy:
        for table in ("ResTable", "Phrases", "Tabs"):
            expected = source.connection.execute(
                f"SELECT count(*) FROM {table}"
            ).fetchone()[0]
            actual = copy.connection.execute(
                f"SELECT count(*) FROM {table}"
            ).fetchone()[0]
            assert actual == expected
    after = project_path.stat()
    assert (before.st_size, before.st_mtime) == (after.st_size, after.st_mtime)


def test_workspace_save_as_sanitizes_name(client: TestClient, project_path: Path) -> None:
    """Directories are stripped and a .kap suffix is always added."""
    response = client.get("/api/workspace/save-as", params={"name": "../../evil"})
    assert response.status_code == 200, response.text
    assert 'filename="evil.kap"' in response.headers["content-disposition"]

    default = client.get("/api/workspace/save-as")
    assert default.status_code == 200
    import urllib.parse

    assert (
        project_path.stem + ".kap"
        in urllib.parse.unquote(default.headers["content-disposition"])
    )


def test_workspace_save_as_works_readonly(readonly_client: TestClient) -> None:
    """A copy is a read, so read-only mode still offers it."""
    response = readonly_client.get("/api/workspace/save-as", params={"name": "copy"})
    assert response.status_code == 200, response.text
    assert 'filename="copy.kap"' in response.headers["content-disposition"]


def test_workspace_new_project_creates_seeded_project(
    client: TestClient, project_path: Path, tmp_path: Path
) -> None:
    """«Создать новый проект» writes the vendor seed and switches the server."""
    target = tmp_path / "nested" / "fresh.kap"
    target.parent.mkdir()
    response = client.post(
        "/api/workspace/new", data={"path": str(target), "overwrite": "0"}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert Path(payload["path"]) == target.resolve()

    with KapProject(str(target), readonly=True) as project:
        tables = project.connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
        ).fetchone()[0]
        properties = project.connection.execute(
            "SELECT count(*) FROM Properties"
        ).fetchone()[0]
        roots = project.tree("results")
        assert tables == 21
        assert properties == 24
        assert [node.name for node in roots] == ["Новая категория"]

    # The workspace now reads the new file, not the project the app started on.
    tree = client.get("/api/workspace/tree", params={"tab": "results"})
    assert tree.status_code == 200, tree.text
    assert [node["name"] for node in tree.json()["nodes"]] == ["Новая категория"]
    overview = client.get("/overview")
    assert overview.status_code == 200
    assert target.name in overview.text
    assert project_path.name not in overview.text


def test_workspace_new_project_relative_path(
    client: TestClient, project_path: Path
) -> None:
    """A bare name lands in the directory of the currently open project."""
    response = client.post("/api/workspace/new", data={"path": "sibling.kap"})
    assert response.status_code == 200, response.text
    target = project_path.parent / "sibling.kap"
    assert target.is_file()
    assert Path(response.json()["path"]) == target.resolve()


def test_workspace_new_project_validates_path(
    client: TestClient, project_path: Path, tmp_path: Path
) -> None:
    wrong_suffix = client.post(
        "/api/workspace/new", data={"path": str(tmp_path / "not-a-project.txt")}
    )
    assert wrong_suffix.status_code == 400
    assert not (tmp_path / "not-a-project.txt").exists()

    missing_parent = client.post(
        "/api/workspace/new", data={"path": str(tmp_path / "none" / "x.kap")}
    )
    assert missing_parent.status_code == 400
    assert not (tmp_path / "none" / "x.kap").exists()

    # The failed requests must not have switched the server off the project.
    assert project_path.is_file()
    assert client.get("/api/workspace/tree").status_code == 200


def test_workspace_new_project_refuses_existing_without_overwrite(
    client: TestClient, tmp_path: Path
) -> None:
    target = tmp_path / "exists.kap"
    target.write_bytes(b"keep me")
    response = client.post("/api/workspace/new", data={"path": str(target)})
    assert response.status_code == 400
    assert "error" in response.json()
    assert target.read_bytes() == b"keep me"

    overwritten = client.post(
        "/api/workspace/new", data={"path": str(target), "overwrite": "1"}
    )
    assert overwritten.status_code == 200, overwritten.text
    with KapProject(str(target), readonly=True) as project:
        assert project.tree("results")[0].name == "Новая категория"


def test_workspace_new_project_refused_when_readonly(
    readonly_client: TestClient, tmp_path: Path
) -> None:
    target = tmp_path / "readonly.kap"
    response = readonly_client.post("/api/workspace/new", data={"path": str(target)})
    assert response.status_code == 403
    assert "error" in response.json()
    assert not target.exists()


def test_workspace_open_project_switches_server(
    client: TestClient, tmp_path: Path
) -> None:
    """«Открыть проект» validates an existing .kap and repoints the server."""
    target = tmp_path / "other.kap"
    KapProject.create(target).close()
    response = client.post("/api/workspace/open", data={"path": str(target)})
    assert response.status_code == 200, response.text
    assert Path(response.json()["path"]) == target.resolve()

    tree = client.get("/api/workspace/tree", params={"tab": "results"})
    assert tree.status_code == 200, tree.text
    assert [node["name"] for node in tree.json()["nodes"]] == ["Новая категория"]
    overview = client.get("/overview")
    assert overview.status_code == 200
    assert target.name in overview.text


def test_workspace_browse_project_returns_native_path(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, project_path: Path
) -> None:
    """«Обзор…» спрашивает путь у нативного диалога, а не у браузера."""
    import keyassort.web.app as web_app

    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))
        return types.SimpleNamespace(
            returncode=0, stdout=str(project_path) + "\n", stderr=""
        )

    monkeypatch.setattr(web_app.subprocess, "run", fake_run)
    response = client.post("/api/workspace/browse-project")
    assert response.status_code == 200, response.text
    assert response.json()["path"] == str(project_path)
    assert calls
    command = calls[0][0][0]
    assert command[0] == "powershell"
    assert "OpenFileDialog" in command[-1]
    assert "*.kap" in command[-1]


def test_workspace_open_project_rejects_bad_files(
    client: TestClient, project_path: Path, tmp_path: Path
) -> None:
    wrong_suffix = client.post(
        "/api/workspace/open", data={"path": str(tmp_path / "not-a-project.txt")}
    )
    assert wrong_suffix.status_code == 400

    missing = client.post(
        "/api/workspace/open", data={"path": str(tmp_path / "missing.kap")}
    )
    assert missing.status_code == 400

    foreign = tmp_path / "foreign.kap"
    foreign.write_bytes(b"not a database")
    not_a_project = client.post(
        "/api/workspace/open", data={"path": str(foreign)}
    )
    assert not_a_project.status_code == 400
    assert "error" in not_a_project.json()

    # Failed opens must not have switched the server off the current project.
    tree = client.get("/api/workspace/tree", params={"tab": "results"})
    assert tree.status_code == 200, tree.text
    overview = client.get("/overview")
    assert project_path.name in overview.text


def test_workspace_open_project_refused_when_readonly(
    readonly_client: TestClient, tmp_path: Path
) -> None:
    target = tmp_path / "readonly-open.kap"
    KapProject.create(target).close()
    response = readonly_client.post("/api/workspace/open", data={"path": str(target)})
    assert response.status_code == 403
    assert "error" in response.json()


def test_workspace_import_text_adds_left_phrases(
    client: TestClient, project_path: Path
) -> None:
    """«Ручное добавление фраз» inserts a multiline list into the left pane."""
    response = client.post(
        "/api/workspace/import/text",
        data={"text": "manual alpha\nmanual beta\n", "clear": "0"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 2

    with KapProject(str(project_path), readonly=True) as project:
        rows = project.connection.execute(
            "SELECT Id, Phrase FROM Phrases WHERE idTab = 1 ORDER BY Id DESC LIMIT 2"
        ).fetchall()
        texts = {crypto.decrypt(str(row[1])) for row in rows}
        assert texts == {"manual alpha", "manual beta"}
        ids = [int(row[0]) for row in rows]
        marks = ",".join("?" * len(ids))
        values = project.connection.execute(
            f"SELECT COUNT(*) FROM ParValueImp WHERE ID IN ({marks})", ids
        ).fetchone()[0]
        assert values == 2
        flags = project.connection.execute(
            f"SELECT Cluster, Visible, idTab FROM Phrases WHERE Id IN ({marks})", ids
        ).fetchall()
        assert {tuple(row) for row in flags} == {(0, 1, 1)}


def test_workspace_import_text_clear_replaces_left_phrases(
    client: TestClient, project_path: Path
) -> None:
    response = client.post(
        "/api/workspace/import/text",
        data={"text": "only surviving phrase", "clear": "1"},
    )
    assert response.status_code == 200, response.text
    with KapProject(str(project_path), readonly=True) as project:
        left = project.connection.execute(
            "SELECT Phrase FROM Phrases WHERE idTab = 1"
        ).fetchall()
        assert len(left) == 1
        assert crypto.decrypt(str(left[0][0])) == "only surviving phrase"


def test_workspace_import_phrases_file(
    client: TestClient, project_path: Path, tmp_path: Path
) -> None:
    source = tmp_path / "phrases.txt"
    source.write_text("file alpha\nfile beta\n", encoding="utf-8")
    response = client.post(
        "/api/workspace/import/phrases",
        data={"path": str(source), "encoding": "utf-8", "clear": "0"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["added"] == 2
    with KapProject(str(project_path), readonly=True) as project:
        rows = project.connection.execute(
            "SELECT Phrase FROM Phrases WHERE idTab = 1 ORDER BY Id DESC LIMIT 2"
        ).fetchall()
        assert {crypto.decrypt(str(row[0])) for row in rows} == {"file alpha", "file beta"}


def test_workspace_dead_controls_removed_and_add_phrase_dialog(client: TestClient) -> None:
    body = client.get("/").text
    assert "data-columns-mode" not in body
    assert 'data-modal="add-phrase"' in body
    assert "data-add-phrase-text" in body
    assert 'data-modal="import-mode"' in body
    assert 'data-modal="import-text"' in body
    assert 'data-action="import-phrases"' in body


def test_workspace_autocheck_ui_controls(client: TestClient) -> None:
    body = client.get("/").text
    assert "data-autocheck-columns" in body
    assert "data-autocheck-status" in body
    assert 'data-action="autocheck-run"' in body
    assert 'data-settings-panel="autocheck"' in body
    assert "SettingsDB.Params" in body


def test_workspace_filter_state_is_persisted(client: TestClient) -> None:
    body = client.get("/").text
    assert "data-project=" in body
    script = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")
    assert "ka.filters:" in script
    assert "function restoreFilters" in script
    assert "saveFilterState(tab)" in script


def test_workspace_column_width_ui_uses_properties(client: TestClient) -> None:
    script = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")
    assert "ka-col-resize" in script
    assert "/api/workspace/column-width" in script
    body = client.get("/").text
    assert "data-proxy-count" in body
    assert "нет демона" in body


def test_workspace_js_wires_stub_actions() -> None:
    script = (PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js").read_text(
        encoding="utf-8"
    )
    assert "/api/workspace/save-as" in script
    match = re.search(r"function expandAll\(tab\)\s*\{(.*?)\n  \}", script, re.S)
    assert match is not None and "loadPhrases" in match.group(1)


def test_workspace_column_order_roundtrip(
    client: TestClient, project_path: Path
) -> None:
    """Порядок заголовков, перетащенный мышью, лёг в ColumnsSettingsByTabs."""
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    tab_id = int(payload["tab_id"])
    visible = [column["key"] for column in payload["columns"] if column["visible"]]
    assert len(visible) >= 2
    first, second = visible[0], visible[1]
    order = [second, first] + [key for key in visible if key not in (first, second)]

    saved = client.post(
        "/api/workspace/column-order",
        data={"tab": "results", "tab_id": str(tab_id), "order": ",".join(order)},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["order"] == order

    updated = client.get(
        "/api/workspace/columns", params={"tab": "results", "tab_id": tab_id}
    ).json()
    now = [column["key"] for column in updated["columns"] if column["visible"]]
    assert now == order
    assert _scalar(
        project_path,
        "SELECT Position FROM ColumnsSettingsByTabs WHERE IdTab = ? AND NameIn = ?",
        (tab_id, second),
    ) == 0

    bad = client.post(
        "/api/workspace/column-order",
        data={"tab": "results", "tab_id": str(tab_id), "order": "Bogus"},
    )
    assert bad.status_code == 400


def test_workspace_column_order_ui_wiring() -> None:
    script = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")
    assert "/api/workspace/column-order" in script
    assert "function moveColumn" in script
    assert "ka-col-drop-before" in script
    assert "draggable = true" in script
    css = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.css"
    ).read_text(encoding="utf-8")
    assert ".ka-col-draggable" in css


def test_workspace_pane_visibility_handles_and_project_browse() -> None:
    """Панели сворачиваются, ручки ширины видны, «Обзор…» — нативный."""
    html = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "templates" / "workspace.html"
    ).read_text(encoding="utf-8")
    assert 'data-collapse-pane="clusters"' in html
    assert 'data-collapse-pane="results"' in html
    assert 'data-reveal-pane="clusters"' in html
    assert 'data-reveal-pane="results"' in html
    assert "data-browse-project" in html
    assert "data-open-project-file" not in html

    script = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
    ).read_text(encoding="utf-8")
    assert "function initPaneVisibility" in script
    assert "ka-hide-left" in script
    assert "ka-hide-right" in script
    assert "ka.hiddenPanes" in script
    assert "function browseProjectFile" in script
    assert "/api/workspace/browse-project" in script
    assert "event.shiftKey" in script
    assert "state.rangeKeys" in script
    assert "function attachRootDrop" in script
    assert "function groupCascade" in script
    assert "function outermostMarks" in script
    assert "ka.recentProjects" in script
    assert "function openRecentProject" in script
    assert "function applyOpenedProject" in script
    assert "data-recent-projects" in html

    css = (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / "workspace.css"
    ).read_text(encoding="utf-8")
    assert ".ka-workspace.ka-hide-left" in css
    assert ".ka-workspace.ka-hide-right" in css
    assert ".ka-grid-head .ka-col-resize {" in css
    assert ".ka-col-resize::after" in css
    assert ".ka-row.range" in css
    assert ".ka-row.ka-dragging" in css
    assert "background: #a9a9a9" in css
    assert "grid-template-rows: minmax(0, 1fr) !important" in css
