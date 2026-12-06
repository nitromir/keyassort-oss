"""Окна «Где собирать?» / «Что собирать?», SERP-настройки и режимы сбора (B4).

Проверяется связка UI ↔ маршрут ``/api/workspace/collect``:

* «Где собирать?»: Левая/Правая/Обе вкладки + режимы «Дособрать» (new,
  только фразы без данных), «Пересобрать» (all) и «Пересобрать отмеченное»
  (checked; replace).
* Отметка ГРУПП в таблице = все фразы поддерева (рекурсивный обход
  ``_collect_scope_ids``), а не только прямые дети.
* «Что собирать?» для WS: источник Wordstat, состав статистики (операторы),
  сбор только по отмеченным фразам, предупреждение без отметки.
* Окно «Задачи и регионы для сравнения выдачи Google»: вкладки, справочник
  регионов, Длина/Язык/Топ.
* Счётчик ошибок SERP: успешный сбор отдаёт ``errors = 0``, а не total.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import _collect_scope_ids, create_app  # noqa: E402

#: Группы synthetic-проекта (``tests/_kap_fixture.py``): crm вложена в agency,
#: услуги — в РУССКИЙ.  Фикстура строит их в этом порядке, id стабильны.
CRM_GROUP_ID = 4
SERVICES_GROUP_ID = 6
AGENCY_GROUP_ID = 3
CRM_PHRASE_IDS = (13, 14)
SERVICES_PHRASE_IDS = (15, 16, 17)
LEFT_CLUSTER_PHRASE_IDS = (18, 19)
GOOGLE = 2


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture()
def client(kap_path: Path, settings_db: Path) -> Iterator[TestClient]:
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


def _patch_serp(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_serp",
        lambda self, phrases, **kwargs: {
            phrase: [
                "https://collected.example/1",
                "https://collected.example/2",
            ]
            for phrase in phrases
        },
    )


def _patch_wordstat(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_wordstat_with_edges",
        lambda self, phrases, **kwargs: (
            {phrase: 42 for phrase in phrases},
            {},
        ),
    )
    # «Что собирать?»: состав статистики расширяет сбор видами phrase/exact.
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_wordstat_frequencies",
        lambda self, phrases, kinds=("base",), **kwargs: {
            phrase: {kind: 7 for kind in kinds} for phrase in phrases
        },
    )


def _seed_google_rows(path: Path, phrase_id: int, urls: list[str]) -> None:
    conn = sqlite3.connect(str(path))
    try:
        for npp, url in enumerate(urls, start=1):
            row = conn.execute("SELECT id FROM UrlsAll WHERE url = ?", (url,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO UrlsAll (url, host) VALUES (?, 'seeded.example')", (url,)
                )
                url_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
            else:
                url_id = int(row[0])
            conn.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
                "VALUES (?, ?, ?, ?)",
                (int(phrase_id), npp, url_id, GOOGLE),
            )
        conn.commit()
    finally:
        conn.close()


def _serp_rows(path: Path, system: int = GOOGLE) -> list[tuple[int, int, int]]:
    conn = sqlite3.connect(str(path))
    try:
        return [
            (int(row[0]), int(row[1]), int(row[2]))
            for row in conn.execute(
                "SELECT id_phrase, npp, id_url FROM SprUrls "
                "WHERE SearchSystem = ? ORDER BY id_phrase, npp",
                (system,),
            )
        ]
    finally:
        conn.close()


def _p_n1(path: Path, phrase_id: int) -> float:
    with KapProject(str(path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT P_N1 FROM ParValueImp WHERE ID = ?", (int(phrase_id),)
        ).fetchone()
    assert row is not None
    return float(row[0])


def _modal(body: str, name: str) -> str:
    start = body.index(f'data-modal="{name}"')
    end = body.find("</div>\n  </div>", start)
    return body[start : end if end != -1 else len(body)]


# ---------------------------------------------------------------------------
# 4.0 «Где собирать?»
# ---------------------------------------------------------------------------


def test_collect_place_markup_has_three_scopes_and_modes(client: TestClient) -> None:
    """Радио Левая/Правая/Обе; режим у каждой стороны как в оракуле."""
    body = client.get("/").text
    modal = _modal(body, "collect-place")
    assert "Где собирать?" in modal
    for scope, label in (
        ("left", "Левая вкладка"),
        ("right", "Правая вкладка"),
        ("both", "Обе вкладки"),
    ):
        assert f'value="{scope}"' in modal
        assert label in modal
    # Оракул: combo «Дособрать / Пересобрать / Пересобрать отмеченное».
    assert modal.count(">Дособрать<") == 2
    assert modal.count(">Пересобрать<") == 2
    assert modal.count("Пересобрать отмеченное") == 2
    assert "Добавить к собранному" not in modal
    assert "Собирать отмеченное" not in modal
    assert 'data-collect-place-mode="left"' in modal
    assert 'data-collect-place-mode="right"' in modal
    assert 'data-collect-place-mode="both"' not in modal
    assert 'data-collect-counters="left"' in modal
    assert 'data-collect-counters="right"' in modal
    assert 'data-confirm="collect-place"' in modal
    assert "Продолжить" in modal
    assert "Отмена" in modal


def test_collect_progress_is_visible_after_dialog_closes(client: TestClient) -> None:
    """«Продолжить» закрывает окно — прогресс обязан жить отдельной панелью."""
    body = client.get("/").text
    assert "data-collect-progress" in body
    assert "data-collect-progress-fill" in body
    assert "data-cancel-collect-progress" in body
    tools = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "keyassort"
        / "web"
        / "static"
        / "workspace-tools.js"
    ).read_text(encoding="utf-8")
    assert "function startCollectProgress" in tools
    assert "function finishCollectProgress" in tools
    assert '"/api/workspace/collect/status?status_id="' in tools
    assert "Сбор выдачи: " in tools


def test_collect_cancel_endpoint_marks_status(client: TestClient) -> None:
    """Кнопка отмены просит сервер остановить цикл, а не только fetch."""
    response = client.post(
        "/api/workspace/collect/cancel", data={"status_id": "cancel-ui-1"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["stopped"] is False
    status = client.get(
        "/api/workspace/collect/status", params={"status_id": "cancel-ui-1"}
    ).json()
    assert status["state"] == "cancelling", status


def test_collect_counters_are_per_pane_and_engine(
    client: TestClient, kap_path: Path
) -> None:
    """«Фраз»/«Уже собрано» считаются отдельно для каждой стороны."""
    _seed_google_rows(kap_path, LEFT_CLUSTER_PHRASE_IDS[0], ["https://left.example/1"])
    _seed_google_rows(kap_path, CRM_PHRASE_IDS[0], ["https://right.example/1"])
    with KapProject(str(kap_path), readonly=True) as project:
        left_ids = _collect_scope_ids(project.connection, "left", "clusters", None)
        right_ids = _collect_scope_ids(project.connection, "right", "results", None)

    payload = client.get(
        "/api/workspace/collect/counters", params={"engine": "google"}
    ).json()
    assert payload["engine"] == "google"
    assert payload["left"] == {"phrases": len(left_ids), "collected": 1}
    assert payload["right"] == {"phrases": len(right_ids), "collected": 1}
    assert LEFT_CLUSTER_PHRASE_IDS[0] in left_ids
    assert CRM_PHRASE_IDS[0] in right_ids

    yandex = client.get(
        "/api/workspace/collect/counters", params={"engine": "yandex"}
    ).json()
    assert yandex["left"]["collected"] == 0
    assert yandex["right"]["collected"] == 0


def test_scope_ids_walk_group_subtrees(kap_path: Path) -> None:
    """Отмеченная группа = все фразы поддерева, включая вложенные группы."""
    with KapProject(str(kap_path), readonly=True) as project:
        conn = project.connection
        crm = _collect_scope_ids(
            conn, "right", "clusters", None, 0, {"results": [CRM_GROUP_ID]}
        )
        agency = _collect_scope_ids(
            conn, "right", "clusters", None, 0, {"results": [AGENCY_GROUP_ID]}
        )
        cluster = _collect_scope_ids(
            conn, "left", "clusters", None, 0, {"clusters": [1]}
        )
    assert set(crm) == set(CRM_PHRASE_IDS)
    # agency: 12 своих фраз + вложенная crm (2)
    assert set(agency) == set(range(1, 15))
    assert set(cluster) == {LEFT_CLUSTER_PHRASE_IDS[0]}


def test_serp_rebuild_marked_groups_replaces_their_phrases(
    client: TestClient,
    kap_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Правая вкладка» + «Пересобрать отмеченное»: топы всех фраз двух групп."""
    _patch_serp(monkeypatch)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "engine": "google",
            "mode": "rebuild",
            "scope": "right",
            "tab": "results",
            "group_ids_right": f"{CRM_GROUP_ID},{SERVICES_GROUP_ID}",
            "top_n": "10",
            "status_id": "rebuild-groups",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["mode"] == "all", payload
    assert payload["scope"] == "right"
    assert payload["requested"] == 5, payload
    assert payload["phrases"] == 5, payload
    assert payload["collected"] == 5, payload
    assert payload["skipped"] == 0, payload
    assert payload["errors"] == 0, payload
    rows = _serp_rows(kap_path)
    expected = set(CRM_PHRASE_IDS) | set(SERVICES_PHRASE_IDS)
    assert {row[0] for row in rows} == expected
    assert len(rows) == 10  # 5 фраз x 2 URL

    status = client.get(
        "/api/workspace/collect/status", params={"status_id": "rebuild-groups"}
    ).json()
    assert status["state"] == "done"
    assert status["errors"] == 0, status
    assert status["total"] == 5, status


def test_serp_do_collects_only_empty_phrases(
    client: TestClient,
    kap_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Дособрать» по отмеченной группе: уже собранные фразы пропускаются."""
    _seed_google_rows(kap_path, CRM_PHRASE_IDS[0], ["https://already.example/1"])
    _patch_serp(monkeypatch)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "engine": "google",
            "mode": "do",
            "scope": "right",
            "tab": "results",
            "group_ids_right": str(CRM_GROUP_ID),
            "top_n": "10",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["mode"] == "new", payload
    assert payload["requested"] == 2, payload
    assert payload["collected"] == 1, payload
    assert payload["skipped"] == 1, payload
    rows = _serp_rows(kap_path)
    assert {row[0] for row in rows} == set(CRM_PHRASE_IDS)
    already = [row for row in rows if row[0] == CRM_PHRASE_IDS[0]]
    assert len(already) == 1, "старые данные фразы не должны перезаписываться"


def test_serp_do_left_tab_skips_collected(
    client: TestClient,
    kap_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«Левая вкладка» + «Дособрать»: только фразы левой панели без данных."""
    _seed_google_rows(kap_path, LEFT_CLUSTER_PHRASE_IDS[0], ["https://already.example/1"])
    _patch_serp(monkeypatch)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "engine": "google",
            "mode": "do",
            "scope": "left",
            "tab": "clusters",
            "top_n": "10",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["scope"] == "left"
    assert payload["requested"] == 2, payload
    assert payload["collected"] == 1, payload
    assert payload["skipped"] == 1, payload
    assert payload["errors"] == 0, payload


# ---------------------------------------------------------------------------
# 4.1 «Что собирать?» для WS
# ---------------------------------------------------------------------------


def test_ws_dialog_markup_and_operators(client: TestClient) -> None:
    body = client.get("/").text
    modal = _modal(body, "ws-collect")
    assert "Что собирать?" in modal
    assert "Источник" in modal
    assert "Wordstat" in modal
    for field, label in (
        ("ws", "> WS<"),
        ("search_volume", "Search volume"),
        ("competition", "Competition"),
        ("cpc", "CPC"),
        ("ws_quote", "«WS»"),
        ("ws_excl", "«!WS»"),
        ("ws_excl_quote", "«[!WS]»"),
    ):
        assert f'data-ws-field="{field}"' in modal, field
        assert label in modal, field
    assert 'data-confirm="ws-collect"' in modal
    assert "Продолжить" in modal
    assert "Отмена" in modal
    assert "data-ws-hint" in modal
    tools = (
        Path(__file__).resolve().parents[1]
        / "src/keyassort/web/static/workspace-tools.js"
    ).read_text(encoding="utf-8")
    assert "Внимание! Отметьте фразы" in tools


def test_wordstat_collects_marked_phrases_with_fields(
    client: TestClient,
    kap_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_wordstat(monkeypatch)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "wordstat",
            "engine": "google",
            "ids": "13,14",
            "ws_fields": "ws,ws_quote",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["phrases"] == 2, payload
    assert payload["updated"] == 2, payload
    assert payload["ws_fields"] == ["ws", "ws_quote"], payload
    assert _p_n1(kap_path, 13) == 42.0
    assert _p_n1(kap_path, 14) == 42.0


# ---------------------------------------------------------------------------
# 4.2 «Задачи и регионы для сравнения выдачи Google»
# ---------------------------------------------------------------------------


def test_serp_settings_window_markup(client: TestClient) -> None:
    body = client.get("/").text
    modal = _modal(body, "serp-settings")
    assert "Задачи и регионы для сравнения выдачи Google" in modal
    assert "Параметры поиска" in modal
    assert "Параметры пользователей" in modal
    assert 'data-serp-tab="search"' in modal
    assert 'data-serp-tab="users"' in modal
    assert 'data-serp-length value="200"' in modal
    assert 'data-serp-language value="com"' in modal
    assert 'data-serp-top' in modal
    assert "TOP-10" in modal
    assert "data-region-open" in modal
    assert "Выбрать" in modal
    assert 'data-region-value="Moscow,Moscow,Russia"' in modal
    assert 'data-region-value="Saint Petersburg,Saint Petersburg,Russia"' in modal
    assert "data-serp-regions" in modal
    tools = (
        Path(__file__).resolve().parents[1]
        / "src/keyassort/web/static/workspace-tools.js"
    ).read_text(encoding="utf-8")
    assert 'picked.join("; ")' in tools


# ---------------------------------------------------------------------------
# 4.3 Корректный счётчик ошибок SERP
# ---------------------------------------------------------------------------


def test_serp_error_counter_is_zero_on_success(
    client: TestClient,
    kap_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Успешный сбор отдаёт errors=0 и согласованный «Собрано данных: X из Y»."""
    _patch_serp(monkeypatch)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "ids": "18",
            "engine": "google",
            "mode": "all",
            "top_n": "10",
            "status_id": "errors-zero",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["errors"] == 0, payload
    assert payload["errors"] != payload["phrases"], "errors не выводится из total"
    assert payload["collected"] == 1
    assert payload["requested"] == 1
    stats = client.get(
        "/api/workspace/tree", params={"tab": "clusters", "engine": "google"}
    ).json()["stats"]
    assert stats["collected"] == 1, stats
    # видимая рабочая выборка фикстуры — две фразы кластеров
    assert stats["phrases"] == 2, stats
    status = client.get(
        "/api/workspace/collect/status", params={"status_id": "errors-zero"}
    ).json()
    assert status["errors"] == 0, status
