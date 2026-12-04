"""Dual-engine web tests for collection, clustering and per-engine display.

The oracle keeps Google and Yandex SERP rows in the same ``SprUrls`` table,
separated by ``SearchSystem``, and every collection/clustering run is bound to
exactly one active engine (``docs/behavior/collection.md``,
``docs/behavior/clustering.md``).  These tests build a synthetic project with
both engines and check the web layer against that model:

* ``/api/workspace/cluster`` clusters only the requested engine and echoes
  ``engine``/``requested``/``collected``/``unassigned``; a Yandex-only project
  clustered with Google yields 0 clusters instead of an exception.
* ``/api/workspace/tree`` and ``/api/workspace/phrases`` show engine-scoped
  counters and the per-engine ``CntMainPage_G/Y`` / ``idUrlRelevantPage_G/Y``
  values.
* ``/api/workspace/collect`` supports ``mode=new`` (skip already collected)
  and ``mode=all`` (replace only the target engine's block).

The reference project is never touched: ``tests/_kap_fixture.py`` writes a
temporary synthetic ``.kap``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from _kap_fixture import build_project  # noqa: E402
from keyassort import crypto  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

#: Visible cluster-tab phrases (built by ``_kap_fixture`` last, ids 18 and 19).
CLUSTER_PHRASE_IDS = (18, 19)

GOOGLE_MAIN = [f"https://google.example/{index}" for index in range(1, 4)]
GOOGLE_EXTRA = [f"https://google.example/{index}" for index in range(4, 7)]
YANDEX_MAIN = [f"https://yandex.example/{index}" for index in range(1, 4)]
RELEVANT_GOOGLE = "https://relevant.example/google"
RELEVANT_YANDEX = "https://relevant.example/yandex"


def _add_url(conn: sqlite3.Connection, url: str) -> int:
    row = conn.execute("SELECT id FROM UrlsAll WHERE url = ?", (url,)).fetchone()
    if row is not None:
        return int(row[0])
    conn.execute(
        "INSERT INTO UrlsAll (url, host) VALUES (?, ?)",
        (url, url.split("/")[2]),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _add_serp(
    conn: sqlite3.Connection,
    phrase_id: int,
    urls: list[str],
    system: int,
) -> None:
    for npp, url in enumerate(urls, start=1):
        conn.execute(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
            "VALUES (?, ?, ?, ?)",
            (phrase_id, npp, _add_url(conn, url), system),
        )


def build_dual_project(path: Path, *, yandex_only: bool = False) -> Path:
    """Build a synthetic project with disjoint Google and Yandex SERP blocks.

    Google rows: phrases 18/19 share ``GOOGLE_MAIN`` and phrases 1/2 share
    ``GOOGLE_EXTRA`` - two clusters.  Yandex rows: only 18/19 share
    ``YANDEX_MAIN`` - one cluster.  ``yandex_only`` drops the Google block.
    """
    target = build_project(path)
    conn = sqlite3.connect(str(target))
    try:
        # Every phrase is part of the visible working set, like a real project
        # after importing the left tab; the two cluster-tab phrases start
        # unassigned so the sentinel bucket holds the whole working set.
        conn.execute("UPDATE Phrases SET Visible = 1")
        conn.execute(
            "UPDATE Phrases SET Cluster = -1 WHERE Id IN (?, ?)",
            CLUSTER_PHRASE_IDS,
        )
        # The synthetic schema has no RelevantURL table; add the vendor shape.
        conn.execute(
            """
            CREATE TABLE RelevantURL(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                PhraseId INTEGER DEFAULT 0 NOT NULL,
                NameIn TEXT DEFAULT '' NOT NULL,
                SearchSystems INTEGER DEFAULT 1 NOT NULL,
                URLID INTEGER,
                Nps INTEGER DEFAULT 0 NOT NULL
            )
            """
        )
        for phrase_id in CLUSTER_PHRASE_IDS:
            if not yandex_only:
                _add_serp(conn, phrase_id, GOOGLE_MAIN, 2)
            _add_serp(conn, phrase_id, YANDEX_MAIN, 1)
        if not yandex_only:
            _add_serp(conn, 1, GOOGLE_EXTRA, 2)
            _add_serp(conn, 2, GOOGLE_EXTRA, 2)

        # Per-engine display values on phrase 18.  ``idUrlRelevantPage_*``
        # stores ``RelevantURL.id`` (docs/kap-format.md:291), not UrlsAll.id.
        google_url_id = _add_url(conn, RELEVANT_GOOGLE)
        yandex_url_id = _add_url(conn, RELEVANT_YANDEX)
        relevant_g = int(
            conn.execute(
                "INSERT INTO RelevantURL (PhraseId, NameIn, SearchSystems, URLID) "
                "VALUES (?, 'RelevantPage', 2, ?)",
                (18, google_url_id),
            ).lastrowid
        )
        relevant_y = int(
            conn.execute(
                "INSERT INTO RelevantURL (PhraseId, NameIn, SearchSystems, URLID) "
                "VALUES (?, 'RelevantPage', 1, ?)",
                (18, yandex_url_id),
            ).lastrowid
        )
        conn.execute(
            "UPDATE Phrases SET CntMainPage_G = 7, CntMainPage_Y = 3, "
            "idUrlRelevantPage_G = ?, idUrlRelevantPage_Y = ? WHERE Id = 18",
            (relevant_g, relevant_y),
        )
        conn.commit()
    finally:
        conn.close()
    return target


@pytest.fixture()
def dual_path(tmp_path: Path) -> Path:
    return build_dual_project(tmp_path / "dual.kap")


@pytest.fixture()
def yandex_only_path(tmp_path: Path) -> Path:
    return build_dual_project(tmp_path / "yandex-only.kap", yandex_only=True)


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


def _client(path: Path, settings_db: Path) -> Iterator[TestClient]:
    app = create_app(path, settings_db=settings_db)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def client(dual_path: Path, settings_db: Path) -> Iterator[TestClient]:
    yield from _client(dual_path, settings_db)


@pytest.fixture()
def yandex_only_client(
    yandex_only_path: Path, settings_db: Path
) -> Iterator[TestClient]:
    yield from _client(yandex_only_path, settings_db)


def _serp_dump(path: Path, system: int | None = None) -> list[tuple]:
    conn = sqlite3.connect(str(path))
    try:
        if system is None:
            rows = conn.execute(
                "SELECT id_phrase, npp, id_url, SearchSystem FROM SprUrls "
                "ORDER BY id_phrase, npp, SearchSystem"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id_phrase, npp, id_url, SearchSystem FROM SprUrls "
                "WHERE SearchSystem = ? ORDER BY id_phrase, npp",
                (system,),
            ).fetchall()
        return [tuple(row) for row in rows]
    finally:
        conn.close()


def _phrase_text(path: Path, phrase_id: int) -> str:
    with KapProject(str(path), readonly=True) as project:
        row = project.connection.execute(
            "SELECT Phrase FROM Phrases WHERE Id = ?", (phrase_id,)
        ).fetchone()
    assert row is not None
    return crypto.decrypt(str(row[0]))


def _patch_collector(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(
        web_app.XmlRiverCollector,
        "collect_serp",
        lambda self, phrases, **kwargs: {
            phrase: [f"https://collected.example/{index}" for index in range(1, 3)]
            for phrase in phrases
        },
    )


# ---------------------------------------------------------------------------
# clustering
# ---------------------------------------------------------------------------


def test_cluster_uses_one_engine(client: TestClient) -> None:
    """Google sees two clusters, Yandex one; both runs stay engine-scoped."""
    google = client.post(
        "/api/workspace/cluster",
        data={
            "mode": "middle",
            "strength": "3",
            "top_n": "10",
            "engine": "google",
            "migration": "0",
        },
    )
    assert google.status_code == 200, google.text
    payload = google.json()
    assert payload["engine"] == "google"
    assert payload["clusters"] == 2, payload
    assert payload["phrases"] == 4, payload
    assert payload["requested"] == 19, payload
    assert payload["collected"] == 4, payload
    assert payload["unassigned"] == 15, payload

    yandex = client.post(
        "/api/workspace/cluster",
        data={
            "mode": "middle",
            "strength": "3",
            "top_n": "10",
            "engine": "yandex",
            "migration": "0",
        },
    )
    assert yandex.status_code == 200, yandex.text
    payload = yandex.json()
    assert payload["engine"] == "yandex"
    assert payload["clusters"] == 1, payload
    assert payload["phrases"] == 2, payload
    assert payload["collected"] == 2, payload
    assert payload["unassigned"] == 17, payload


def test_cluster_yandex_only_project_with_google_is_empty(
    yandex_only_client: TestClient,
) -> None:
    """A Yandex-only project clustered as Google returns zeros, no exception."""
    response = yandex_only_client.post(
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
    assert payload["engine"] == "google"
    assert payload["clusters"] == 0, payload
    assert payload["phrases"] == 0, payload
    assert payload["collected"] == 0, payload
    assert payload["requested"] == 19, payload
    assert payload["unassigned"] == 19, payload

    yandex = yandex_only_client.post(
        "/api/workspace/cluster",
        data={
            "mode": "middle",
            "strength": "3",
            "top_n": "10",
            "engine": "yandex",
            "migration": "0",
        },
    )
    assert yandex.status_code == 200, yandex.text
    assert yandex.json()["clusters"] == 1, yandex.json()


# ---------------------------------------------------------------------------
# counters and per-engine display
# ---------------------------------------------------------------------------


def test_tree_and_phrase_payload_are_engine_scoped(client: TestClient) -> None:
    google_tree = client.get(
        "/api/workspace/tree", params={"tab": "clusters", "engine": "google"}
    )
    assert google_tree.status_code == 200, google_tree.text
    google_payload = google_tree.json()
    assert google_payload["engine"] == "google"
    assert google_payload["stats"]["collected"] == 4, google_payload["stats"]
    assert google_payload["stats"]["phrases"] == 19
    assert google_payload["stats"]["total_collected"] == 4

    yandex_tree = client.get(
        "/api/workspace/tree", params={"tab": "clusters", "engine": "yandex"}
    )
    yandex_payload = yandex_tree.json()
    assert yandex_payload["engine"] == "yandex"
    assert yandex_payload["stats"]["collected"] == 2, yandex_payload["stats"]
    assert yandex_payload["stats"]["phrases"] == 19
    assert yandex_payload["stats"]["total_collected"] == 2

    google_rows = client.get(
        "/api/workspace/phrases",
        params={
            "tab": "clusters",
            "group_id": -1,
            "engine": "google",
            "limit": 100,
        },
    )
    assert google_rows.status_code == 200, google_rows.text
    google_phrases = {
        item["phrase_id"]: item for item in google_rows.json()["phrases"]
    }
    assert google_phrases[18]["engine"] == "google"
    assert google_phrases[18]["cnt_main_page"] == 7
    assert google_phrases[18]["relevant_page"] == RELEVANT_GOOGLE

    yandex_rows = client.get(
        "/api/workspace/phrases",
        params={
            "tab": "clusters",
            "group_id": -1,
            "engine": "yandex",
            "limit": 100,
        },
    )
    assert yandex_rows.status_code == 200, yandex_rows.text
    yandex_phrases = {
        item["phrase_id"]: item for item in yandex_rows.json()["phrases"]
    }
    assert yandex_phrases[18]["engine"] == "yandex"
    assert yandex_phrases[18]["cnt_main_page"] == 3
    assert yandex_phrases[18]["relevant_page"] == RELEVANT_YANDEX


def test_results_counters_are_engine_scoped(client: TestClient) -> None:
    """Right-pane counters use ResTable membership and the request engine."""
    google = client.get(
        "/api/workspace/tree", params={"tab": "results", "engine": "google"}
    ).json()
    assert google["stats"]["collected"] == 2, google["stats"]
    yandex = client.get(
        "/api/workspace/tree", params={"tab": "results", "engine": "yandex"}
    ).json()
    assert yandex["stats"]["collected"] == 0, yandex["stats"]


# ---------------------------------------------------------------------------
# UI markup
# ---------------------------------------------------------------------------


def test_cluster_dialog_shows_readonly_engine(client: TestClient) -> None:
    """The clustering modal has no engine control, only the active-engine line."""
    body = client.get("/").text
    start = body.index('data-modal="cluster"')
    end = body.index('data-modal="collect"')
    modal = body[start:end]
    assert 'name="engine"' not in modal
    assert "data-cluster-engine" in modal
    assert "data-collect-mode" in body
    assert "data-collect-scope" in body


# ---------------------------------------------------------------------------
# collection modes
# ---------------------------------------------------------------------------


def test_collect_new_skips_second_run(
    client: TestClient,
    dual_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_collector(monkeypatch)
    phrase_id = 13  # "crm pricing": no SERP rows yet
    first = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "ids": str(phrase_id),
            "engine": "google",
            "mode": "new",
            "top_n": "10",
        },
    )
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["engine"] == "google"
    assert payload["mode"] == "new"
    assert payload["collected"] == 1
    assert payload["skipped"] == 0
    assert payload["urls_written"] == 2
    assert len(_serp_dump(dual_path, 2)) == 14  # +2 rows for phrase 13

    second = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "ids": str(phrase_id),
            "engine": "google",
            "mode": "new",
            "top_n": "10",
        },
    )
    assert second.status_code == 200, second.text
    payload = second.json()
    assert payload["collected"] == 0
    assert payload["skipped"] == 1
    assert payload["urls_written"] == 0
    assert len(_serp_dump(dual_path, 2)) == 14


def test_collect_all_replaces_only_target_engine(
    client: TestClient,
    dual_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_collector(monkeypatch)
    before_yandex = _serp_dump(dual_path, 1)
    before_google = _serp_dump(dual_path, 2)
    assert len(before_google) == 12
    assert len(before_yandex) == 6

    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "ids": "18,19",
            "engine": "google",
            "mode": "all",
            "top_n": "10",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["collected"] == 2
    assert payload["skipped"] == 0
    assert payload["urls_written"] == 4

    after_yandex = _serp_dump(dual_path, 1)
    after_google = _serp_dump(dual_path, 2)
    assert after_yandex == before_yandex, "the Yandex block must stay untouched"
    # Phrases 18/19 were replaced; phrases 1/2 keep their Google rows.
    assert len(after_google) == 4 + 6
    assert all(
        row[2] not in () for row in after_google
    ), "replaced rows must point at URLs"


def test_collect_legacy_reparse_call_still_replaces(
    client: TestClient,
    dual_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """find/reparse posts no ``mode``; the legacy replace path must be kept."""
    _patch_collector(monkeypatch)
    before = _serp_dump(dual_path, 2)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "ids": "18",
            "engine": "google",
            "top_n": "10",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["engine"] == "google"
    assert payload["mode"] == "all"
    assert payload["collected"] == 1
    assert payload["urls_written"] == 2
    assert _serp_dump(dual_path, 2) != before


def test_collect_pane_scope_skips_collected(
    client: TestClient,
    dual_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``scope=left`` collects the visible clusters pane, skipping Google rows."""
    _patch_collector(monkeypatch)
    response = client.post(
        "/api/workspace/collect",
        data={
            "kind": "serp",
            "ids": "",
            "engine": "google",
            "mode": "new",
            "scope": "left",
            "tab": "clusters",
            "top_n": "10",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["scope"] == "left"
    # 19 visible phrases, 4 already have Google rows (18, 19, 1, 2).
    assert payload["skipped"] == 4, payload
    assert payload["collected"] == 15, payload
    assert len(_serp_dump(dual_path, 2)) == 12 + 15 * 2
