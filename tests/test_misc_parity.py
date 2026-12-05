"""B6: мелочи паритета — кластеризация, неявные дубли, «Найти и заменить».

Покрывает ``openspec/changes/dialogs-metrics-parity/specs/misc-parity/spec.md``:
два порога силы (2/29) и радиокнопки Hard/Middle/Soft, мультирежим берёт
порог из настроек, окно дублей (вкладки/словоформа/исключения списком) и
четыре кнопки поиска с хоткеями F2/F3/F4.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.web.app import create_app  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture()
def client(kap_path: Path, settings_db: Path):  # noqa: ANN201
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as instance:
        yield instance


def _page(client: TestClient) -> str:
    response = client.get("/")
    assert response.status_code == 200
    return response.text


def _source(name: str) -> str:
    return (
        PROJECT_ROOT / "src" / "keyassort" / "web" / "static" / name
    ).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 6.1 кластеризация: пороги 2/29, радиокнопки, мультирежим
# ---------------------------------------------------------------------------


def test_cluster_dialog_has_two_thresholds_and_radios(client: TestClient) -> None:
    body = _page(client)
    assert 'data-modal="cluster"' in body
    assert "Сила группировки по SERP по умолчанию" in body
    assert "Сила группировки по SERP в мультирежиме" in body
    assert 'name="strength" min="1" max="500" value="2"' in body
    assert 'name="multi_strength"' in body
    assert "data-cluster-multi-strength" in body
    assert 'value="29"' in body
    for mode in ("hard", "middle", "soft"):
        assert f'name="cluster-mode-view" value="{mode}"' in body
    assert 'role="radiogroup"' in body
    assert "Кластеризовать по" in body
    assert 'name="migration"' in body
    # Скрытый select остаётся транспортом для workspace.js.
    assert '<select name="mode" hidden' in body
    source = _source("workspace-tools.js")
    assert "data-cluster-mode" in source
    assert "syncClusterModeRadios" in source
    assert "multi_strength" in source


def test_settings_store_multi_strength(client: TestClient) -> None:
    payload = client.get("/api/workspace/settings").json()
    assert payload["clustering"]["strength"] == 2
    assert payload["clustering"]["multi_strength"] == 29

    saved = client.post(
        "/api/workspace/settings",
        data={
            "mode": "hard",
            "strength": "2",
            "multi_strength": "31",
            "top_n": "20",
            "migration": "1",
        },
    )
    assert saved.status_code == 200, saved.text
    payload = client.get("/api/workspace/settings").json()
    assert payload["clustering"]["multi_strength"] == 31
    assert payload["clustering"]["strength"] == 2


def test_settings_reject_bad_multi_strength(client: TestClient) -> None:
    bad = client.post(
        "/api/workspace/settings",
        data={"mode": "hard", "strength": "2", "multi_strength": "0", "top_n": "20"},
    )
    assert bad.status_code == 400
    assert "мультирежиме" in bad.json()["error"]


def test_multiclustering_applies_multi_threshold(client: TestClient) -> None:
    client.post(
        "/api/workspace/settings",
        data={
            "mode": "hard",
            "strength": "2",
            "multi_strength": "29",
            "top_n": "20",
            "migration": "1",
        },
    )
    common = {
        "mode": "hard",
        "strength": "2",
        "top_n": "20",
        "engine": "google",
        "migration": "1",
    }
    normal = client.post("/api/workspace/cluster", data={**common, "multi": "0"})
    assert normal.status_code == 200, normal.text
    assert normal.json()["strength"] == 2
    assert normal.json()["multi_strength"] == 29

    multi = client.post("/api/workspace/cluster", data={**common, "multi": "1"})
    assert multi.status_code == 200, multi.text
    assert multi.json()["strength"] == 29
    # Порог по умолчанию не перезаписан мультипорогом.
    stored = client.get("/api/workspace/settings").json()["clustering"]
    assert stored["strength"] == 2


# ---------------------------------------------------------------------------
# 6.2 неявные дубли
# ---------------------------------------------------------------------------


def test_duplicates_dialog_markup(client: TestClient) -> None:
    body = _page(client)
    assert 'data-duplicates-tabs' in body
    assert 'value="current"' in body
    assert "Текущая вкладка" in body
    assert 'data-duplicates-wordform' in body
    assert 'value="exact"' in body
    assert "Точная" in body
    assert "Все словоформы" in body
    assert 'data-duplicates-exclude' in body
    assert "data-duplicates-exclude-list" in body
    assert "Добавить списком" in body
    assert "data-duplicates-batch-text" in body
    source = _source("workspace-tools.js")
    assert "data-duplicates-wordform" in source
    assert "data-duplicates-batch-add" in source
    assert "tabs:" in source


def _add_phrase(client: TestClient, group_name: str, text: str) -> None:
    group = client.post(
        "/api/workspace/groups", data={"name": group_name, "tab": "results"}
    )
    assert group.status_code == 200, group.text
    added = client.post(
        "/api/workspace/phrases",
        data={"group_id": str(group.json()["id"]), "text": text},
    )
    assert added.status_code == 200, added.text


def test_duplicates_exclusion_batch_breaks_groups(client: TestClient) -> None:
    _add_phrase(client, "OSS dup one", "oss dup")
    _add_phrase(client, "OSS dup two", "oss dup alpha")

    found = client.post(
        "/api/workspace/duplicates", data={"scope": "results", "exact": "0"}
    )
    assert found.status_code == 200, found.text
    assert found.json()["count"] == 0

    # «Добавить списком»: сервер режет список по строкам и запятым; alpha
    # уходит из ключа — наборы совпадают, дубль находится.
    excluded = client.post(
        "/api/workspace/duplicates",
        data={"scope": "results", "exact": "0", "exclude": "alpha\nzzz"},
    )
    assert excluded.status_code == 200, excluded.text
    assert excluded.json()["count"] == 1


# ---------------------------------------------------------------------------
# 6.3 «Найти и заменить»: 4 кнопки и хоткеи
# ---------------------------------------------------------------------------


def test_find_dialog_four_buttons_and_hotkeys(client: TestClient) -> None:
    body = _page(client)
    assert "data-find-replace-one>Заменить (F2)" in body
    assert "data-find-replace-all>Заменить все" in body
    assert "data-find-next>Найти (F3)" in body
    assert "data-find-run>Найти всё (F4)" in body
    assert "data-find-next-replace>Найти (F3)" in body
    assert "data-find-run-replace>Найти всё (F4)" in body
    source = _source("workspace-find.js")
    assert 'event.key === "F2"' in source
    assert 'event.key === "F3"' in source
    assert 'event.key === "F4"' in source
    assert "function findNext" in source
    assert "data-find-next" in source
