"""Batch T: row icon -> URL tops popup.

The tests drive the HTTP aggregation route used by the new popup.  SERP rows
are inserted into a temporary synthetic ``.kap`` project, so the oracle
reference is never touched.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.niche import NicheAnalysis  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

STATIC = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "templates"


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as test_client:
        yield test_client


def _sql(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def _execute(path: Path, query: str, params: tuple = ()) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(query, params)
        conn.commit()
    finally:
        conn.close()


def _walk(nodes):
    for node in nodes or []:
        yield node
        yield from _walk(getattr(node, "children", None))


def _group_id(path: Path, name: str, tab: str = "results") -> int:
    with KapProject(str(path), readonly=True) as project:
        for node in _walk(project.tree(tab)):
            if node.name == name:
                return int(node.id)
    raise AssertionError(f"group {name!r} not found")


def _phrase_id(path: Path, text: str) -> int:
    rows = _sql(
        path,
        "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND Phrase = ? LIMIT 1",
        (crypto.encrypt(text),),
    )
    assert rows, f"phrase {text!r} not found"
    return int(rows[0]["PhraseID"])


def _add_url(path: Path, url: str) -> int:
    conn = sqlite3.connect(path)
    try:
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, '', 'https')",
            (url, url.split("/")[2] if "://" in url else url),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def _add_hit(
    path: Path,
    phrase_id: int,
    url_id: int,
    npp: int,
    engine: int = 2,
    disabled: int = 0,
) -> None:
    _execute(
        path,
        "INSERT INTO SprUrls (id_phrase, npp, id_url, Disabled, SearchSystem) "
        "VALUES (?, ?, ?, ?, ?)",
        (int(phrase_id), int(npp), int(url_id), int(disabled), int(engine)),
    )


def _rows_by_url(payload: dict) -> dict[str, dict]:
    return {row["url"]: row for row in payload["rows"]}


def test_phrase_top_is_ordered_by_npp(client, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "crm for agency")
    first = _add_url(kap_path, "https://first.example/page")
    second = _add_url(kap_path, "https://second.example/page")
    third = _add_url(kap_path, "https://third.example/page")
    hidden = _add_url(kap_path, "https://hidden.example/page")
    empty = _add_url(kap_path, "")
    _add_hit(kap_path, phrase_id, first, 5)
    _add_hit(kap_path, phrase_id, second, 1)
    _add_hit(kap_path, phrase_id, third, 3)
    _add_hit(kap_path, phrase_id, hidden, 2, disabled=1)
    _add_hit(kap_path, phrase_id, empty, 2)

    response = client.get(
        "/api/workspace/row-tops",
        params={"kind": "phrase", "id": phrase_id, "engine": "google"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["kind"] == "phrase"
    assert payload["engine"] == "google"
    assert [row["url"] for row in payload["rows"]] == [
        "https://second.example/page",
        "https://third.example/page",
        "https://first.example/page",
    ]
    assert [row["position"] for row in payload["rows"]] == [1, 3, 5]


def test_phrase_top_filters_by_engine(client, kap_path: Path) -> None:
    phrase_id = _phrase_id(kap_path, "agency crm software")
    google_url = _add_url(kap_path, "https://google-only.example/")
    yandex_url = _add_url(kap_path, "https://yandex-only.example/")
    _add_hit(kap_path, phrase_id, google_url, 1, engine=2)
    _add_hit(kap_path, phrase_id, yandex_url, 2, engine=1)

    google = client.get(
        "/api/workspace/row-tops",
        params={"kind": "phrase", "id": phrase_id, "engine": "google"},
    ).json()
    assert [row["url"] for row in google["rows"]] == ["https://google-only.example/"]

    yandex = client.get(
        "/api/workspace/row-tops",
        params={"kind": "phrase", "id": phrase_id, "engine": "yandex"},
    ).json()
    assert yandex["engine"] == "yandex"
    assert [row["url"] for row in yandex["rows"]] == ["https://yandex-only.example/"]


def test_group_aggregate_counts_phrases_and_average_position(
    client, kap_path: Path
) -> None:
    group_id = _group_id(kap_path, "agency")
    first_phrase = _phrase_id(kap_path, "crm for agency")
    second_phrase = _phrase_id(kap_path, "best crm for agencies")
    outside = _phrase_id(kap_path, "услуги для бизнеса")
    shared = _add_url(kap_path, "https://shared.example/")
    single = _add_url(kap_path, "https://single.example/")
    foreign = _add_url(kap_path, "https://outside.example/")
    _add_hit(kap_path, first_phrase, shared, 2)
    # Повтор URL в топе той же фразы не должен раздувать счётчик: берём MIN.
    _add_hit(kap_path, first_phrase, shared, 6)
    _add_hit(kap_path, second_phrase, shared, 4)
    _add_hit(kap_path, first_phrase, single, 1)
    _add_hit(kap_path, outside, foreign, 1)

    payload = client.get(
        "/api/workspace/row-tops",
        params={"kind": "group", "id": group_id, "engine": "google"},
    ).json()
    rows = _rows_by_url(payload)
    assert set(rows) == {"https://shared.example/", "https://single.example/"}
    # Сырые агрегаты API: Cnt/NPP/CntTOP/CountPhrases/MiddlePosition.
    shared_row = rows["https://shared.example/"]
    assert shared_row["phrases"] == 2
    assert shared_row["avg_position"] == 3
    assert shared_row["npp"] == 2
    assert shared_row["cnt"] == 3  # две строки SprUrls у первой фразы + одна у второй
    assert shared_row["cnt_top"] == 3  # все позиции 2/6/4 <= 10
    assert rows["https://single.example/"]["phrases"] == 1
    assert rows["https://single.example/"]["avg_position"] == 1
    assert payload["rows"][0]["url"] == "https://shared.example/"


def test_group_depth_filters_serp_but_keeps_legacy_default(
    client, kap_path: Path
) -> None:
    """Explicit depth is a SERP cutoff; no depth keeps old all-position view."""
    group_id = _group_id(kap_path, "agency")
    first_phrase = _phrase_id(kap_path, "crm for agency")
    second_phrase = _phrase_id(kap_path, "best crm for agencies")
    shared = _add_url(kap_path, "https://depth.example/")
    _add_hit(kap_path, first_phrase, shared, 2)
    _add_hit(kap_path, second_phrase, shared, 9)

    shallow = client.get(
        "/api/workspace/row-tops",
        params={"kind": "group", "id": group_id, "engine": "google", "depth": 5},
    ).json()
    legacy = client.get(
        "/api/workspace/row-tops",
        params={"kind": "group", "id": group_id, "engine": "google"},
    ).json()
    assert [row["phrases"] for row in shallow["rows"]] == [1]
    assert [row["phrases"] for row in legacy["rows"]] == [2]


def test_group_url_expands_to_phrases_with_position(
    client, kap_path: Path
) -> None:
    """Раскрытие URL в frmTop: фраза и её лучшая позиция."""
    group_id = _group_id(kap_path, "agency")
    first_phrase = _phrase_id(kap_path, "crm for agency")
    second_phrase = _phrase_id(kap_path, "best crm for agencies")
    shared = _add_url(kap_path, "https://expand.example/")
    _add_hit(kap_path, first_phrase, shared, 6)
    _add_hit(kap_path, first_phrase, shared, 2)
    _add_hit(kap_path, second_phrase, shared, 4)

    payload = client.get(
        "/api/workspace/row-tops/phrases",
        params={
            "kind": "group",
            "id": group_id,
            "engine": "google",
            "url": "https://expand.example/",
        },
    ).json()
    positions = {row["phrase"]: row["position"] for row in payload["phrases"]}
    assert positions == {"crm for agency": 2, "best crm for agencies": 4}, payload

    missing = client.get(
        "/api/workspace/row-tops/phrases",
        params={"kind": "phrase", "id": first_phrase, "url": "https://expand.example/"},
    )
    assert missing.status_code == 400
    empty = client.get(
        "/api/workspace/row-tops/phrases",
        params={"kind": "group", "id": group_id, "url": ""},
    )
    assert empty.status_code == 400


def test_cluster_aggregate_includes_descendant_clusters(client, kap_path: Path) -> None:
    rows = _sql(kap_path, "SELECT Id FROM Phrases WHERE Cluster = 1 ORDER BY Id")
    assert rows
    parent_phrase = int(rows[0]["Id"])
    rows = _sql(kap_path, "SELECT Id FROM Phrases WHERE Cluster = 2 ORDER BY Id")
    assert rows
    other_phrase = int(rows[0]["Id"])
    _execute(
        kap_path,
        "INSERT INTO Clusters (Id, ParentID, Name, Visible, idTab, SortOrder) "
        "VALUES (99, 1, ?, 1, 1, 9)",
        (crypto.encrypt("child"),),
    )
    child_phrase = int(
        _sql(kap_path, "SELECT MAX(Id) AS id FROM Phrases")[0]["id"]
    ) + 1
    _execute(
        kap_path,
        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, idTab, SortOrder) "
        "VALUES (?, ?, 99, 1, 1, 1)",
        (child_phrase, crypto.encrypt("child cluster phrase")),
    )
    parent_url = _add_url(kap_path, "https://parent-cluster.example/")
    child_url = _add_url(kap_path, "https://child-cluster.example/")
    other_url = _add_url(kap_path, "https://other-cluster.example/")
    _add_hit(kap_path, parent_phrase, parent_url, 1)
    _add_hit(kap_path, child_phrase, child_url, 2)
    _add_hit(kap_path, other_phrase, other_url, 1)

    payload = client.get(
        "/api/workspace/row-tops",
        params={"kind": "cluster", "id": 1, "engine": "google"},
    ).json()
    assert set(_rows_by_url(payload)) == {
        "https://parent-cluster.example/",
        "https://child-cluster.example/",
    }


def test_row_tops_rejects_unknown_kind(client) -> None:
    response = client.get(
        "/api/workspace/row-tops", params={"kind": "site", "id": 1}
    )
    assert response.status_code == 400


def test_popup_markup_and_row_icon_wiring() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    assert 'data-modal="row-tops"' in html
    assert 'data-row-tops-engine="yandex"' in html
    assert 'data-row-tops-engine="google"' in html
    assert "data-row-tops-copy" in html
    assert "data-row-tops-result" in html

    script = (STATIC / "workspace.js").read_text(encoding="utf-8")
    assert 'attachRowTopsIcon(icon, tab, "group", node)' in script
    assert 'attachRowTopsIcon(icon, tab, "phrase", phrase)' in script
    assert '"/api/workspace/row-tops?"' in script
    assert "'[data-action=\"topics\"]'" in script
    assert "navigator.clipboard.writeText" in script
    # Числа слева, URL справа; раскрытие URL до фраз с позициями.
    assert '["Кол-во фраз", "Сред. позиц.", "URL"]' in script
    assert '["Позиция", "URL"]' in script
    assert '"/api/workspace/row-tops/phrases?"' in script
    assert "ka-row-tops-toggle" in script
    assert "ka-row-tops-table" in script


def _plan(project: KapProject, call, params: tuple = ()):
    """Result and query plan of the last statement ``call`` ran."""
    captured: list[str] = []
    project.connection.set_trace_callback(captured.append)
    try:
        result = call()
    finally:
        project.connection.set_trace_callback(None)
    sql = captured[-1]
    rows = project.connection.execute(
        "EXPLAIN QUERY PLAN " + sql, params if "?" in sql else ()
    )
    return result, [str(row[3]) for row in rows]


def _seed_group_urls(kap_path: Path) -> None:
    shared = _add_url(kap_path, "https://plan.example/")
    for text in ("crm for agency", "best crm for agencies"):
        _add_hit(kap_path, _phrase_id(kap_path, text), shared, 3)


def _add_vendor_serp_indexes(kap_path: Path) -> None:
    """The three ``SprUrls`` indexes of a real KeyAssort project.

    Without ``idxSS`` the planner picks a sane plan on a small synthetic KAP
    and hides the regression: on a one-engine project that index matches
    every row.
    """
    for name, column in (
        ("idxIdP", "id_phrase"),
        ("idxIdUSprUrls", "id_url"),
        ("idxSS", "SearchSystem"),
    ):
        _execute(kap_path, f"CREATE INDEX {name} ON SprUrls ({column})")


def test_group_scan_seeks_phrases_by_index_and_keeps_single_pass(
    kap_path: Path,
) -> None:
    """Phrase list drives the lookup; it is never rescanned per SERP row.

    A plain ``JOIN json_each`` costs SERP rows x phrases: on a one-engine
    project the group tops window sat on «Загрузка…» for minutes.
    """
    group_id = _group_id(kap_path, "agency")
    _seed_group_urls(kap_path)

    with KapProject(str(kap_path), readonly=True) as project:
        niche = NicheAnalysis(project)
        ids = niche.resolve_group_phrases([group_id])
        params = (json.dumps(ids), 2)
        # Синтетический KAP без индекса id_phrase: один проход по списку.
        plain, plain_plan = _plan(
            project, lambda: niche.scan_urls(ids, "google"), params
        )
        plain_tops, _ = _plan(
            project, lambda: niche.top_urls_with_phrases(group_id=group_id), params
        )
    assert any("LIST SUBQUERY" in line for line in plain_plan), plain_plan

    _add_vendor_serp_indexes(kap_path)
    with KapProject(str(kap_path), readonly=True) as project:
        niche = NicheAnalysis(project)
        ids = niche.resolve_group_phrases([group_id])
        params = (json.dumps(ids), 2)
        indexed, indexed_plan = _plan(
            project, lambda: niche.scan_urls(ids, "google"), params
        )
        indexed_tops, tops_plan = _plan(
            project, lambda: niche.top_urls_with_phrases(group_id=group_id), params
        )

    for plan in (indexed_plan, tops_plan):
        # Внешний цикл — список фраз, внутренний — поиск по id_phrase.
        assert any(
            "SEARCH s USING INDEX" in line and "(id_phrase=?)" in line
            for line in plan
        ), plan
        # Индекс движка не должен отдавать все строки проекта.
        assert not any("idxSS" in line for line in plan), plan
    assert indexed == plain
    assert indexed_tops == plain_tops


def test_large_group_scan_is_bounded_by_serp_rows_not_by_phrases(
    kap_path: Path,
) -> None:
    """Страховка по поведению, а не по тексту плана: rows x phrases недопустимо."""
    phrases, positions, base = 3000, 20, 900000
    conn = sqlite3.connect(kap_path)
    try:
        conn.executemany(
            "INSERT INTO UrlsAll (id, url, host, LocalPath, Protocol) "
            "VALUES (?, ?, ?, '', 'https')",
            [
                (base + index, f"https://scale-{index}.example/", f"scale-{index}.example")
                for index in range(phrases)
            ],
        )
        conn.executemany(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, Disabled, SearchSystem) "
            "VALUES (?, ?, ?, 0, 2)",
            [
                (base + phrase, npp, base + phrase)
                for phrase in range(phrases)
                for npp in range(1, positions + 1)
            ],
        )
        conn.commit()
    finally:
        conn.close()
    ids = list(range(base, base + phrases))

    def run() -> list[dict]:
        with KapProject(str(kap_path), readonly=True) as project:
            deadline = time.monotonic() + 10.0
            project.connection.set_progress_handler(
                lambda: 1 if time.monotonic() > deadline else 0, 20000
            )
            try:
                return NicheAnalysis(project).scan_urls(ids, "google")
            finally:
                project.connection.set_progress_handler(None, 0)

    # Без индексов — один проход; с индексами вендора — поиск по каждой фразе.
    for indexed in (False, True):
        if indexed:
            _add_vendor_serp_indexes(kap_path)
        rows = run()
        assert len(rows) == phrases
        assert all(row["phrases"] == 1 and row["cnt"] == positions for row in rows)
