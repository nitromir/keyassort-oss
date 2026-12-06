"""Tests for the XMLRiver-compatible collection module.

All responses are recorded XML fixtures; no network access is required.
"""

from __future__ import annotations

import pytest

from keyassort.collect import CollectError, XmlRiverCollector


class FakeTransport:
    def __init__(self, responses: dict[str, str]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, object]]] = []

    def get(self, url: str, params: dict[str, object]) -> str:
        self.calls.append((url, dict(params)))
        return self.responses[str(params.get("query", ""))]


SERP_XML = """<?xml version="1.0" encoding="utf-8"?>
<yandexsearch>
  <response>
    <results>
      <grouping>
        <group>
          <doc><url>https://a.example/one</url></doc>
          <doc><url>https://b.example/two</url></doc>
          <doc><url>https://a.example/one</url></doc>
        </group>
      </grouping>
    </results>
  </response>
</yandexsearch>
"""

WORDSTAT_XML = """<?xml version="1.0" encoding="utf-8"?>
<wordstat>
  <words>
    <word count="1200">купить слона</word>
    <word frequency="300">слон цена</word>
  </words>
</wordstat>
"""

SUGGEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<suggest>
  <item>купить слона</item>
  <item>купить слона недорого</item>
  <item>купить слона</item>
</suggest>
"""

CAPTCHA_XML = """<?xml version="1.0" encoding="utf-8"?>
<response><captcha>https://captcha.example/</captcha></response>
"""


def test_collect_serp_parses_urls_and_passes_options() -> None:
    transport = FakeTransport({"купить слона": SERP_XML})
    collector = XmlRiverCollector(
        "https://xmlriver.example/search", user="u", key="k", transport=transport
    )
    result = collector.collect_serp(
        ["купить слона", "купить слона"], "yandex", top_n=2, region=213
    )
    assert result == {"купить слона": ["https://a.example/one", "https://b.example/two"]}
    assert len(transport.calls) == 1
    url, params = transport.calls[0]
    assert url == "https://xmlriver.example/search"
    assert params["query"] == "купить слона"
    assert "engine" not in params
    assert params["lr"] == 213
    assert params["user"] == "u"
    assert params["key"] == "k"


def test_collect_serp_skip_and_stop() -> None:
    transport = FakeTransport({"a": SERP_XML, "b": SERP_XML})
    collector = XmlRiverCollector(transport=transport)
    assert collector.collect_serp(["a"], skip={"a"}) == {}
    assert transport.calls == []

    def stop_after_first(done: int, total: int, phrase: str) -> None:
        assert (done, total, phrase) == (1, 2, "a")
        collector.stop()

    result = collector.collect_serp(["a", "b"], progress=stop_after_first)
    assert list(result) == ["a"]
    assert len(transport.calls) == 1


def test_collect_serp_pages_concatenate_positions() -> None:
    """CFG-04: TOP50 = 5 pages, page numbers 0..4, позиции сквозные."""

    class PagedTransport:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def get(self, url: str, params: dict[str, object]) -> str:
            self.calls.append(dict(params))
            page = int(params.get("page") or 0)
            docs = "".join(
                f"<doc><url>https://site.example/p{page}n{index}</url></doc>"
                for index in range(1, 11)
            )
            return (
                '<?xml version="1.0" encoding="utf-8"?>'
                "<yandexsearch><response><results><grouping><group>"
                f"{docs}</group></grouping></results></response></yandexsearch>"
            )

    transport = PagedTransport()
    collector = XmlRiverCollector(
        "https://xmlriver.example/search", user="u", key="k", transport=transport
    )
    urls = collector.collect_serp(["купить слона"], "yandex", top_n=50)["купить слона"]
    assert [call.get("page") for call in transport.calls] == [0, 1, 2, 3, 4]
    assert len(urls) == 50
    # Позиция на 3-й странице учитывает предыдущие 20 результатов.
    assert urls[20] == "https://site.example/p2n1"
    assert urls[49] == "https://site.example/p4n10"


def test_collect_serp_captcha_raises() -> None:
    collector = XmlRiverCollector(transport=FakeTransport({"a": CAPTCHA_XML}))
    with pytest.raises(CollectError, match="captcha"):
        collector.collect_serp(["a"])


def test_collect_wordstat_parses_counts() -> None:
    collector = XmlRiverCollector(transport=FakeTransport({"купить слона": WORDSTAT_XML}))
    assert collector.collect_wordstat(["купить слона"], region=213) == {
        "купить слона": 1200,
        "слон цена": 300,
    }


def test_collect_suggestions_dedupes_variants() -> None:
    transport = FakeTransport({"купить слона": SUGGEST_XML, "купить слона а": SUGGEST_XML})
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_suggestions(
        "купить слона", "google", variants=("", " а")
    )
    assert result == ["купить слона", "купить слона недорого"]
    assert [call[1]["query"] for call in transport.calls] == [
        "купить слона",
        "купить слона а",
    ]


def test_unknown_engine_raises() -> None:
    collector = XmlRiverCollector(transport=FakeTransport({}))
    with pytest.raises(CollectError, match="unknown search engine"):
        collector.collect_serp(["a"], "bing")


# ---------------------------------------------------------------------------
# T-3 batch: web collection modes, status, engine scoping (batch3)
# ---------------------------------------------------------------------------

import sqlite3  # noqa: E402
from pathlib import Path  # noqa: E402

from _kap_fixture import build_project  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

GOOGLE = 2
YANDEX = 1


def _add_url(conn: sqlite3.Connection, url: str) -> int:
    row = conn.execute("SELECT id FROM UrlsAll WHERE url = ?", (url,)).fetchone()
    if row is not None:
        return int(row[0])
    conn.execute(
        "INSERT INTO UrlsAll (url, host) VALUES (?, ?)",
        (url, url.split("/")[2]),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _add_serp(conn: sqlite3.Connection, phrase_id: int, urls: list[str], system: int) -> None:
    for npp, url in enumerate(urls, start=1):
        conn.execute(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) VALUES (?, ?, ?, ?)",
            (phrase_id, npp, _add_url(conn, url), system),
        )


def _serp_project(tmp_path: Path, *, dual: bool = True) -> Path:
    """Synthetic project with Google/Yandex blocks for phrases 18 and 19."""
    path = build_project(tmp_path / "collect-web.kap")
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("UPDATE Phrases SET Visible = 1")
        conn.execute("UPDATE Phrases SET Cluster = -1 WHERE Id IN (18, 19)")
        google = ["https://g.example/1", "https://g.example/2", "https://g.example/3"]
        yandex = ["https://y.example/1", "https://y.example/2", "https://y.example/3"]
        if dual:
            for phrase_id in (18, 19):
                _add_serp(conn, phrase_id, google, GOOGLE)
                _add_serp(conn, phrase_id, yandex, YANDEX)
        conn.commit()
    finally:
        conn.close()
    return path


def _client_for(path: Path, tmp_path: Path):
    pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")
    from fastapi.testclient import TestClient

    settings_db = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings_db).close()
    return TestClient(create_app(path, settings_db=settings_db))


def _patch_serp(monkeypatch: pytest.MonkeyPatch, urls=None, calls=None):
    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")

    def fake(self, phrases, **kwargs):
        if calls is not None:
            calls.append((list(phrases), dict(kwargs)))
        target = urls or ["https://new.example/1", "https://new.example/2"]
        return {phrase: list(target) for phrase in phrases}

    monkeypatch.setattr(web_app.XmlRiverCollector, "collect_serp", fake)


def _serp_rows(path: Path, system: int) -> list[tuple]:
    conn = sqlite3.connect(str(path))
    try:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id_phrase, npp, id_url, SearchSystem FROM SprUrls "
                "WHERE SearchSystem = ? ORDER BY id_phrase, npp",
                (system,),
            ).fetchall()
        ]
    finally:
        conn.close()


def _properties(path: Path) -> dict[str, str]:
    conn = sqlite3.connect(str(path))
    try:
        return {
            str(row[0]): str(row[1])
            for row in conn.execute("SELECT PropertyName, PropertyValue FROM Properties")
        }
    finally:
        conn.close()


def test_collect_add_appends_without_overwrite(tmp_path, monkeypatch):
    """Scenario add: new results are appended, previous rows stay."""
    path = _serp_project(tmp_path, dual=False)
    conn = sqlite3.connect(str(path))
    try:
        _add_serp(conn, 13, ["https://old.example/1", "https://old.example/2"], GOOGLE)
        conn.commit()
    finally:
        conn.close()
    _patch_serp(
        monkeypatch,
        urls=["https://new.example/1", "https://old.example/1"],
    )
    with _client_for(path, tmp_path) as client:
        response = client.post(
            "/api/workspace/collect",
            data={
                "kind": "serp",
                "ids": "13",
                "engine": "google",
                "mode": "add",
                "top_n": "10",
            },
        )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["mode"] == "add"
    assert payload["collected"] == 1
    assert payload["urls_written"] == 1  # old URL was not duplicated
    rows = _serp_rows(path, GOOGLE)
    urls = [row[1] for row in rows]
    assert urls == [1, 2, 3]
    assert rows[0][0] == 13


def test_collect_checked_only_marked_phrases(tmp_path, monkeypatch):
    """Scenario checked: only the ids marked in the dialog are collected."""
    path = _serp_project(tmp_path, dual=False)
    _patch_serp(monkeypatch)
    with _client_for(path, tmp_path) as client:
        response = client.post(
            "/api/workspace/collect",
            data={
                "kind": "serp",
                "ids": "13,14",
                "engine": "google",
                "mode": "checked",
                "scope": "left",
                "tab": "clusters",
                "top_n": "10",
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["collected"] == 2
        assert {row[0] for row in _serp_rows(path, GOOGLE)} == {13, 14}

        empty = client.post(
            "/api/workspace/collect",
            data={
                "kind": "serp",
                "ids": "",
                "engine": "google",
                "mode": "checked",
                "scope": "left",
            },
        )
    assert empty.status_code == 400
    assert "отметьте" in empty.json()["error"].lower()


def test_collect_interrupted_reports_processed(tmp_path, monkeypatch):
    """Scenario incomplete: the status endpoint keeps the N of M counter."""
    import keyassort.web.app as web_app

    path = _serp_project(tmp_path, dual=False)
    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")

    def failing(self, phrases, **kwargs):
        progress = kwargs.get("progress")
        if progress is not None:
            progress(1, len(phrases), phrases[0])
        raise CollectError("stub provider failure")

    monkeypatch.setattr(web_app.XmlRiverCollector, "collect_serp", failing)
    with _client_for(path, tmp_path) as client:
        response = client.post(
            "/api/workspace/collect",
            data={
                "kind": "serp",
                "ids": "13,14",
                "engine": "google",
                "mode": "all",
                "top_n": "10",
                "status_id": "run-1",
            },
        )
        assert response.status_code == 502, response.text
        assert "stub provider failure" in response.json()["error"]
        status = client.get(
            "/api/workspace/collect/status", params={"status_id": "run-1"}
        )
    assert status.status_code == 200
    payload = status.json()
    assert payload["state"] == "error"
    assert payload["processed"] == 1
    assert payload["total"] == 2
    assert "stub provider failure" in payload["message"]
    # The UI shows the warning text from this counter.
    root = Path(__file__).resolve().parents[1]
    tools = (root / "src/keyassort/web/static/workspace-tools.js").read_text(
        encoding="utf-8"
    )
    assert "Обработано " in tools


def test_collect_empty_engine_rejected_without_writes(tmp_path, monkeypatch):
    """Scenario no engine: 4xx and no SprUrls/Clusters rows."""
    path = _serp_project(tmp_path, dual=False)
    before = _serp_rows(path, GOOGLE)
    _patch_serp(monkeypatch)
    with _client_for(path, tmp_path) as client:
        collect = client.post(
            "/api/workspace/collect",
            data={"kind": "serp", "ids": "13", "engine": "", "mode": "all"},
        )
        cluster = client.post(
            "/api/workspace/cluster",
            data={"mode": "middle", "strength": "3", "top_n": "10", "engine": ""},
        )
    assert collect.status_code == 400
    assert "движок" in collect.json()["error"].lower()
    assert cluster.status_code == 400
    assert _serp_rows(path, GOOGLE) == before
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("SELECT count(*) FROM Clusters").fetchone()[0] == 3
    finally:
        conn.close()


def test_collect_top_and_region_are_per_engine(tmp_path, monkeypatch):
    """Scenario different regions: each engine keeps its own TOP/region."""
    path = _serp_project(tmp_path, dual=True)
    calls: list[tuple[list[str], dict]] = []
    _patch_serp(monkeypatch, calls=calls)
    with _client_for(path, tmp_path) as client:
        google = client.post(
            "/api/workspace/collect",
            data={
                "kind": "serp",
                "ids": "13",
                "engine": "google",
                "mode": "all",
                "top_n": "10",
                "region": "213",
            },
        )
        assert google.status_code == 200, google.text
        yandex = client.post(
            "/api/workspace/collect",
            data={
                "kind": "serp",
                "ids": "14",
                "engine": "yandex",
                "mode": "all",
                "top_n": "20",
                "region": "1",
            },
        )
        assert yandex.status_code == 200, yandex.text
        # Omitted fields fall back to the stored per-engine values.
        again = client.post(
            "/api/workspace/collect",
            data={"kind": "serp", "ids": "13", "engine": "google", "mode": "all"},
        )
        assert again.status_code == 200, again.text
        state = client.get("/api/workspace/engine").json()
    assert calls[0][1]["region"] == "213" and calls[0][1]["top_n"] == 10
    assert calls[1][1]["region"] == "1" and calls[1][1]["top_n"] == 20
    assert calls[2][1]["region"] == "213" and calls[2][1]["top_n"] == 10
    props = _properties(path)
    assert props["OSS.CollectGoogle_Top"] == "10"
    assert props["OSS.CollectGoogle_Region"] == "213"
    assert props["OSS.CollectYandex_Top"] == "20"
    assert props["OSS.CollectYandex_Region"] == "1"
    assert state["collect"]["google"] == {"top_n": 10, "region": "213"}
    assert state["collect"]["yandex"] == {"top_n": 20, "region": "1"}


def test_active_engine_survives_restart(tmp_path):
    """Scenario restart: Properties keeps the selected engine."""
    path = _serp_project(tmp_path, dual=True)
    with _client_for(path, tmp_path) as client:
        saved = client.post("/api/workspace/engine", data={"engine": "yandex"})
        assert saved.status_code == 200, saved.text
        empty = client.post("/api/workspace/engine", data={"engine": ""})
    assert empty.status_code == 400
    assert _properties(path)["OSS.ActiveEngine"] == "yandex"
    # A brand-new application instance reads the same project property.
    with _client_for(path, tmp_path) as restarted:
        assert restarted.get("/api/workspace/engine").json()["engine"] == "yandex"


def test_cluster_switch_engine_keeps_other_engine_rows(tmp_path):
    """Scenario engine switch: new clusters are Yandex, Google rows stay."""
    path = _serp_project(tmp_path, dual=True)
    with _client_for(path, tmp_path) as client:
        google = client.post(
            "/api/workspace/cluster",
            data={"mode": "middle", "strength": "3", "top_n": "10", "engine": "google"},
        )
        assert google.status_code == 200, google.text
        assert google.json()["clusters"] == 1
        conn = sqlite3.connect(str(path))
        try:
            before = conn.execute(
                "SELECT Id, Name, Disabled FROM Clusters ORDER BY Id"
            ).fetchall()
        finally:
            conn.close()

        yandex = client.post(
            "/api/workspace/cluster",
            data={"mode": "middle", "strength": "3", "top_n": "10", "engine": "yandex"},
        )
        assert yandex.status_code == 200, yandex.text
        assert yandex.json()["clusters"] == 1
        assert yandex.json()["phrases"] == 2

    conn = sqlite3.connect(str(path))
    try:
        after = conn.execute("SELECT Id, Name, Disabled FROM Clusters ORDER BY Id").fetchall()
        new_id = int(
            conn.execute("SELECT MAX(Id) FROM Clusters").fetchone()[0]
        )
        members = {
            int(row[0])
            for row in conn.execute(
                "SELECT Id FROM Phrases WHERE Cluster = ?", (new_id,)
            )
        }
    finally:
        conn.close()
    assert after[: len(before)] == before, "Google cluster rows must stay untouched"
    assert members == {18, 19}


def test_collect_scope_left_right_both(tmp_path, monkeypatch):
    """Scenario scope: left/right/both reuse the positions-check scope."""
    path = _serp_project(tmp_path, dual=False)
    _patch_serp(monkeypatch)
    with _client_for(path, tmp_path) as client:
        counts = {}
        for scope in ("left", "right", "both"):
            response = client.post(
                "/api/workspace/collect",
                data={
                    "kind": "serp",
                    "ids": "",
                    "engine": "google",
                    "mode": "all",
                    "scope": scope,
                    "tab": "clusters" if scope == "left" else "results",
                    "top_n": "10",
                },
            )
            assert response.status_code == 200, response.text
            counts[scope] = response.json()["collected"]
    assert counts["left"] == 19
    assert counts["right"] == 17
    assert counts["both"] == 19


def test_compare_sources_do_not_use_active_engine(tmp_path, monkeypatch):
    """Scenario compare: explicit sources win over the active engine."""
    path = _serp_project(tmp_path, dual=True)
    with _client_for(path, tmp_path) as client:
        client.post("/api/workspace/engine", data={"engine": "google"})
        yandex_only = client.post(
            "/api/workspace/compare",
            data={"ids": "18,19", "top_n": "10", "sources": "yandex"},
        )
        both = client.post(
            "/api/workspace/compare",
            data={"ids": "18,19", "top_n": "10", "sources": "google,yandex"},
        )
    assert yandex_only.status_code == 200, yandex_only.text
    payload = yandex_only.json()
    assert payload["sources"] == ["yandex"]
    assert payload["phrases"][0]["urls"][0]["url"] == "https://y.example/1"

    assert both.status_code == 200, both.text
    payload = both.json()
    assert set(payload["by_source"]) == {"google", "yandex"}
    assert payload["by_source"]["google"]["phrases"][0]["urls"][0]["url"] == "https://g.example/1"
    assert payload["by_source"]["yandex"]["phrases"][0]["urls"][0]["url"] == "https://y.example/1"

