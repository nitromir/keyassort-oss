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
# 6.1 кластеризация: сила 2, Hard/Middle/Soft, дефолт Soft
# ---------------------------------------------------------------------------


def test_cluster_dialog_has_two_thresholds_and_radios(client: TestClient) -> None:
    body = _page(client)
    assert 'data-modal="cluster"' in body
    assert "Сила группировки по SERP по умолчанию" in body
    assert 'name="strength" min="1" max="500" value="2"' in body
    # Оракул: мультирежима и его порога в диалоге/настройках нет.
    assert 'data-cluster-multi-strength' not in body
    for mode in ("hard", "middle", "soft"):
        assert f'name="cluster-mode-view" value="{mode}"' in body
    assert 'role="radiogroup"' in body
    assert "Кластеризовать по" in body
    assert 'name="migration"' in body
    # Оракул открывается на Soft, миграция снята.
    assert 'name="cluster-mode-view" value="soft" data-cluster-mode checked' in body
    assert 'name="migration" checked' not in body
    # Скрытый select остаётся транспортом для workspace.js.
    assert '<select name="mode" hidden' in body
    source = _source("workspace-tools.js")
    assert "data-cluster-mode" in source
    assert "syncClusterModeRadios" in source
    assert "multi_strength" not in source


def test_settings_cluster_defaults_soft_no_migration(client: TestClient) -> None:
    payload = client.get("/api/workspace/settings").json()
    assert payload["clustering"]["strength"] == 2
    assert payload["clustering"]["mode"] == "soft"
    assert payload["clustering"]["migration"] is False
    assert "multi_strength" not in payload["clustering"]

    saved = client.post(
        "/api/workspace/settings",
        data={
            "mode": "hard",
            "strength": "5",
            "top_n": "20",
            "migration": "1",
        },
    )
    assert saved.status_code == 200, saved.text
    payload = client.get("/api/workspace/settings").json()
    assert payload["clustering"]["mode"] == "hard"
    assert payload["clustering"]["strength"] == 5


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
    # Оракул: словоформа = «Точная» / «Общая» (не «Все словоформы»).
    assert "Общая" in body
    assert "Все словоформы" not in body
    # Оракул: область поиска «Слева и справа / Только слева / Только справа».
    assert "Только слева" in body
    assert "Только справа" in body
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


# ---------------------------------------------------------------------------
# дубли: фильтр «Текущая вкладка» + мультирежим кластеризации из UI
# ---------------------------------------------------------------------------


def test_duplicates_current_tab_filter_api(client: TestClient, kap_path: Path) -> None:
    from keyassort import crypto

    conn = sqlite3.connect(str(kap_path))
    ids = []
    for tab, sort_order in ((1, 1), (1, 2), (2, 3)):
        row = conn.execute(
            "INSERT INTO Phrases (Phrase, Cluster, Visible, Marker, idTab, SortOrder) "
            "VALUES (?, -1, 1, 0, ?, ?)",
            (crypto.encrypt("аренда склада москва"), tab, sort_order),
        )
        ids.append(row.lastrowid)
    conn.commit()
    conn.close()

    all_groups = client.post(
        "/api/workspace/duplicates", data={"scope": "all", "exact": "0"}
    ).json()["groups"]
    assert set(ids) <= {entry["id"] for group in all_groups for entry in group}

    tab1 = client.post(
        "/api/workspace/duplicates",
        data={"scope": "all", "exact": "0", "tabs": "current", "tab_id": "1"},
    ).json()["groups"]
    tab1_ids = {entry["id"] for group in tab1 for entry in group}
    assert ids[0] in tab1_ids and ids[1] in tab1_ids
    assert ids[2] not in tab1_ids


def test_cluster_multi_flag_and_duplicates_tab_wireup(client: TestClient) -> None:
    """Мультирежима в оракульном окне кластеризации нет — только дефолтная сила."""
    body = _page(client)
    assert "Сила группировки по SERP по умолчанию" in body
    # Чекбокса «Мультирежим» в диалоге оракула не существует.
    assert 'name="multi"' not in body
    # Оракул: «Кластеризовать по: Всем» первым пунктом.
    assert '<option value="0" selected>Всем</option>' in body

    source = _source("workspace.js")
    assert "currentTabId" in source

    tools = _source("workspace-tools.js")
    assert "tab_id: KA.currentTabId" in tools


def test_settings_dialog_matches_oracle_layout(client: TestClient) -> None:
    """Раскладка frmSetup: тёмное меню, radio вида, «Всем», вкладки сбора."""
    body = _page(client)
    start = body.index('data-modal="settings"')
    block = body[start : body.index('data-modal="compare"', start)]

    assert "Настройки программы" in block
    for section, label in (
        ("general", "Общие настройки"),
        ("collect", "Сбор данных"),
        ("cluster", "Кластеризация"),
        ("autocheck", "Автопроверка позиций"),
        ("proxy", "Proxy"),
    ):
        assert f'data-settings-section="{section}"' in block
        assert label in block
    # Вид кластеризации — радиокнопки, не select (frmSetup rbSoftCluster).
    assert 'data-setting="clusterMode" value="soft"' in block
    assert 'data-setting="clusterMode" value="middle"' in block
    assert 'data-setting="clusterMode" value="hard"' in block
    assert '<select data-setting="clusterMode">' not in block
    # «Кластеризовать по: Всем» — первый пункт.
    assert '<option value="0">Всем</option>' in block
    # Сбор данных — вкладки источников (flatTabGetData).
    for tab in ("google", "yandex", "wordstat"):
        assert f'data-collect-settings-tab="{tab}"' in block
        assert f'data-collect-settings-panel="{tab}"' in block
    # Кнопки диалога — тёмные, как в WinForms.
    assert 'class="ka-btn ka-btn-dark" data-confirm="settings">Сохранить' in block
    assert 'class="ka-btn ka-btn-dark" data-close>Отмена' in block


def test_settings_save_accepts_vsem_top(client: TestClient) -> None:
    """«Кластеризовать по: Всем» = top_n 0 проходит валидацию и читается назад."""
    saved = client.post(
        "/api/workspace/settings",
        data={"mode": "soft", "strength": "2", "top_n": "0"},
    )
    assert saved.status_code == 200, saved.text
    payload = client.get("/api/workspace/settings").json()
    assert payload["clustering"]["top_n"] == 0


def test_notifications_window_matches_oracle(client: TestClient) -> None:
    """Окно frmNotifications: шапка, архив уведомлений, тёмное OK."""
    body = _page(client)
    start = body.index('data-notifications')
    block = body[start : body.index('</aside>', start)]
    assert "Уведомления" in block
    assert "data-notifications-list" in block
    assert 'class="ka-btn ka-btn-dark" data-action="notifications">OK</button>' in block
