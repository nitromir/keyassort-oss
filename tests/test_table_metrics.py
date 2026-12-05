"""Таблица метрик, панель столбцов и счётчик «Собрано данных».

Батч B1 (spec ``table-metrics``): кнопки-переключатели столбцов над таблицей
фраз, значения Min/Max search volume, Competition, CPC, языков в строках и
счётчик статус-бара, где X (собрано) не превышает Y (всего фраз области).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("keyassort.kap", reason="keyassort.kap.KapProject is not available yet")
pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATIC = PROJECT_ROOT / "src" / "keyassort" / "web" / "static"
TEMPLATES = PROJECT_ROOT / "src" / "keyassort" / "web" / "templates"

GOOGLE = 2


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings_db = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings_db).close()
    _ensure_web_tables(kap_path)
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


def _ensure_web_tables(kap_path: Path) -> None:
    """Синтетическая фикстура без веб-таблиц — добавить недостающие."""
    conn = sqlite3.connect(kap_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS RelevantURL (id INTEGER PRIMARY KEY "
            "AUTOINCREMENT, PhraseId INTEGER DEFAULT 0 NOT NULL, NameIn TEXT "
            "DEFAULT '' NOT NULL, SearchSystems INTEGER DEFAULT 1 NOT NULL, "
            "URLID INTEGER, Nps INTEGER DEFAULT 0 NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ColumnsSettingsByTabs (IdTab INTEGER, "
            "NameIn TEXT NOT NULL, Visible INTEGER NOT NULL DEFAULT 1, "
            "Position INTEGER NOT NULL DEFAULT 0, "
            "AdvancedColumnMode INTEGER DEFAULT 0 NOT NULL)"
        )
        conn.commit()
    finally:
        conn.close()


def _group_with_leaves(kap_path: Path) -> tuple[int, list[int]]:
    with KapProject(str(kap_path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT parentID, count(*) AS n FROM ResTable WHERE isGroup = 0 "
            "GROUP BY parentID ORDER BY n DESC LIMIT 1"
        ).fetchone()
        ids = [
            int(item[0])
            for item in project.connection.execute(
                "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND parentID = ? "
                "ORDER BY id",
                (int(row[0]),),
            )
        ]
    return int(row[0]), ids


def _add_urls(kap_path: Path, phrase_ids: list[int]) -> None:
    conn = sqlite3.connect(kap_path)
    try:
        conn.executemany(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, prNewRes, "
            "Disabled, SearchSystem) VALUES (?, 1, 1, 0, 0, 0, 0, ?)",
            [(int(phrase_id), GOOGLE) for phrase_id in phrase_ids],
        )
        conn.commit()
    finally:
        conn.close()


def _tree_stats(client: TestClient, tab: str) -> dict:
    response = client.get("/api/workspace/tree", params={"tab": tab})
    assert response.status_code == 200, response.text
    return response.json()["stats"]


def test_phrase_rows_carry_metric_values(client: TestClient, kap_path: Path) -> None:
    group_id, phrase_ids = _group_with_leaves(kap_path)
    assert phrase_ids
    conn = sqlite3.connect(kap_path)
    try:
        for index, phrase_id in enumerate(phrase_ids):
            conn.execute(
                "UPDATE ParValueImp SET P_N1 = ?, P_N2 = ?, P_S1 = ?, P_N3 = ?, "
                "P_N4 = ?, P_S2 = ?, P_S3 = ?, P_S4 = ? WHERE ID = ?",
                (
                    101.5 + index,
                    202.5 + index,
                    "High",
                    3.5 + index,
                    4.5 + index,
                    "US",
                    "en",
                    "core",
                    phrase_id,
                ),
            )
            conn.execute(
                "UPDATE Phrases SET GeoMatchesYandex = 1, GeoMatchesGoogle = 0 "
                "WHERE Id = ?",
                (phrase_id,),
            )
        conn.commit()
    finally:
        conn.close()

    response = client.get(
        "/api/workspace/phrases",
        params={"tab": "results", "group_id": group_id, "limit": 100},
    )
    assert response.status_code == 200, response.text
    row = response.json()["phrases"][0]
    assert row["volume"] == pytest.approx(101.5)
    assert row["p_n2"] == pytest.approx(202.5)
    assert row["competition"] == "High"
    assert row["p_n3"] == pytest.approx(3.5)
    assert row["p_n4"] == pytest.approx(4.5)
    assert row["market"] == "US"
    assert row["language"] == "en"
    assert row["vertical"] == "core"
    # ya/en (Geo) для колонок GeoMatchesYandex/GeoMatchesGoogle.
    assert row["geo_y"] == 1
    assert row["geo_g"] == 0


def test_metric_columns_are_offered_by_the_server(client: TestClient) -> None:
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    labels = {column["key"]: column["label"] for column in payload["columns"]}
    expected = {
        "P_N1": "Min search volume",
        "P_N2": "Max search volume",
        "P_S1": "Competition",
        "P_N4": "CPC",
        "GeoMatchesYandex": "Я - Geo",
        "GeoMatchesGoogle": "G - Geo",
        "P_S2": "Market",
        "P_S3": "Language",
        "P_S4": "Vertical",
    }
    for key, label in expected.items():
        assert labels.get(key) == label


def test_columns_toggle_round_trips(client: TestClient) -> None:
    """Включённый столбец виден, выключенный — скрыт (состояние в проекте)."""
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    tab_id = payload["tab_id"]
    metric_keys = "P_N1,P_N2,P_S1,P_N4,GeoMatchesYandex,GeoMatchesGoogle,P_S2,P_S3,P_S4"

    response = client.post(
        "/api/workspace/columns",
        data={"tab": "results", "tab_id": str(tab_id), "visible": metric_keys},
    )
    assert response.status_code == 200, response.text
    columns = client.get(
        "/api/workspace/columns", params={"tab": "results"}
    ).json()["columns"]
    visible = {column["key"] for column in columns if column["visible"]}
    assert set(metric_keys.split(",")) <= visible

    response = client.post(
        "/api/workspace/columns",
        data={"tab": "results", "tab_id": str(tab_id), "visible": "P_N1,P_S3,P_S4"},
    )
    assert response.status_code == 200, response.text
    columns = client.get(
        "/api/workspace/columns", params={"tab": "results"}
    ).json()["columns"]
    visible = {column["key"] for column in columns if column["visible"]}
    assert visible == {"P_N1", "P_S3", "P_S4"}


def test_counter_never_exceeds_and_matches_right_pane(
    client: TestClient, kap_path: Path
) -> None:
    """X — фразы с данными, Y — фразы области: X <= Y и панели согласованы."""
    _, phrase_ids = _group_with_leaves(kap_path)
    with KapProject(str(kap_path), readonly=True) as project:
        all_ids = [
            int(row[0])
            for row in project.connection.execute(
                "SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0"
            )
        ]
    _add_urls(kap_path, all_ids)

    clusters = _tree_stats(client, "clusters")
    results = _tree_stats(client, "results")
    assert results["collected"] == results["phrases"] == len(all_ids)
    # Левая панель показывает фразы проекта (листья ResTable), не свою
    # видимую выборку: значения согласованы с правой панелью.
    assert clusters["project_phrases"] == results["phrases"]
    assert clusters["project_collected"] == results["collected"]
    for stats in (clusters, results):
        assert stats["collected"] <= stats["phrases"]
        assert stats["total_collected"] <= stats["total"]
        assert stats["project_collected"] <= stats["project_phrases"]


def test_partial_collection_keeps_counter_honest(
    client: TestClient, kap_path: Path
) -> None:
    with KapProject(str(kap_path), readonly=True) as project:
        all_ids = sorted(
            int(row[0])
            for row in project.connection.execute(
                "SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0"
            )
        )
    partial = all_ids[: max(1, len(all_ids) // 2)]
    _add_urls(kap_path, partial)

    results = _tree_stats(client, "results")
    assert results["collected"] == len(partial)
    assert results["phrases"] == len(all_ids)
    assert results["collected"] < results["phrases"]
    assert results["total_collected"] <= results["total"]


def test_reference_project_counter_consistent(real_kap_path: Path, tmp_path: Path) -> None:
    """Эталонный проект: левая панель считает фразы проекта без превышения."""
    settings_db = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings_db).close()
    app = create_app(real_kap_path, settings_db=settings_db)
    with TestClient(app) as client:
        clusters = _tree_stats(client, "clusters")
        results = _tree_stats(client, "results")
        with KapProject(str(real_kap_path), readonly=True) as project:
            leaves = int(
                project.connection.execute(
                    "SELECT count(*) FROM ResTable WHERE isGroup = 0 AND Disabled = 0"
                ).fetchone()[0]
            )
    assert leaves > 0
    assert clusters["project_phrases"] == leaves
    assert clusters["project_phrases"] == results["phrases"]
    assert clusters["project_collected"] == results["collected"]
    assert clusters["project_collected"] <= clusters["project_phrases"]
    # Все фразы эталона собраны -> 12 246 из 12 246, а не 13 845 из 12 039.
    if leaves == 12246:
        assert clusters["project_collected"] == 12246


def test_metrics_panel_markup_and_toggles() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    assert 'data-metrics-bar="clusters"' in html
    assert 'data-metrics-bar="results"' in html
    assert html.index('data-metrics-bar="clusters"') < html.index(
        'data-table="clusters"'
    )
    assert html.index('data-metrics-bar="results"') < html.index(
        'data-table="results"'
    )

    script = (STATIC / "workspace.js").read_text(encoding="utf-8")
    assert "var METRIC_TOGGLES" in script
    for label in ("WS", "M", "M!", "[M]", "[!M]", "CPC", "M...", "Language", "Vertical"):
        assert '"' + label + '"' in script, label
    for key in (
        "P_N1",
        "P_N2",
        "P_N3",
        "P_S1",
        "P_S2",
        "P_N4",
        "CntMainPage",
        "P_S3",
        "P_S4",
    ):
        assert '"' + key + '"' in script, key
    # Переключатель мутирует видимость колонки, остальное режет columnLayout.
    assert "col.visible = !col.visible" in script
    assert 'localStorage.setItem("ka.metrics."' in script
    assert "function renderMetricsBar" in script
    assert "renderMetricsBar(tab)" in script
    # Счётчик: серверный project-набор, кламп X <= Y.
    assert "project_collected" in script
    assert "project_phrases" in script
    assert "counterPair(stats)" in script
