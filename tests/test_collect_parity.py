"""Parity tests for XMLRiver collection.

Every response is a recorded fixture from ``tests/fixtures/collect``; the
transport is injected, so the suite never touches the network.  The protocol
these fixtures encode is documented in ``docs/behavior/collection.md``.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from keyassort.collect import (
    CollectionSettings,
    CollectionWriter,
    CollectError,
    XmlRiverCollector,
    suggestion_variants,
)

FIXTURES = Path(__file__).parent / "fixtures" / "collect"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class ScriptedTransport:
    """Transport that answers from a callable and records every request."""

    def __init__(self, handler) -> None:  # type: ignore[no-untyped-def]
        self.handler = handler
        self.calls: list[tuple[str, str, dict[str, object], str | None]] = []

    def get(self, url: str, params: dict[str, object]) -> str:
        self.calls.append(("GET", url, dict(params), None))
        return self.handler(url, dict(params), None)

    def post(self, url: str, params: dict[str, object], body: str) -> str:
        self.calls.append(("POST", url, dict(params), body))
        return self.handler(url, dict(params), body)


def _wordstat_page(phrases: list[tuple[str, int]], has_next: bool = False) -> str:
    return json.dumps(
        {
            "content": {
                "hasNextPage": "yes" if has_next else "no",
                "includingPhrases": {
                    "items": [
                        {"number": str(freq), "phrase": phrase}
                        for phrase, freq in phrases
                    ]
                },
            }
        },
        ensure_ascii=False,
    )


# ----------------------------------------------------------------------
# SERP: paging, positions, errors, delayed mode
# ----------------------------------------------------------------------
def test_serp_top20_uses_two_pages_and_skips_sitelinks() -> None:
    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        return fixture(
            "serp_google_page1.xml"
            if params.get("page") == 1
            else "serp_google_page2.xml"
        )

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(
        "https://xmlriver.com/search/xml?user=1&key=k", transport=transport
    )
    result = collector.collect_serp(["купить слона"], "google", top_n=20, region=213)

    urls = result["купить слона"]
    assert len(urls) == 20
    assert urls[0] == "https://g1.example/one"
    assert urls[-1] == "https://g2.example/twenty"
    assert "https://sitelink.example/ignored" not in urls
    pages = [call[2]["page"] for call in transport.calls]
    assert pages == [1, 2]
    assert all(call[2]["loc"] == 213 for call in transport.calls)


def test_serp_yandex_pages_start_at_zero_and_use_lr() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("serp_yandex_page0.xml"))
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_serp(["слон"], "yandex", top_n=10, region=213)
    assert result["слон"] == [
        "https://y0.example/one",
        "https://y0.example/two",
        "https://y0.example/three",
    ]
    assert transport.calls[0][2]["page"] == 0
    assert transport.calls[0][2]["lr"] == 213


def test_serp_no_results_error_15_is_empty() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("serp_error_15.xml"))
    collector = XmlRiverCollector(transport=transport)
    assert collector.collect_serp(["нет"], top_n=10) == {"нет": []}


def test_serp_fatal_error_carries_code() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("serp_error_42.xml"))
    collector = XmlRiverCollector(transport=transport)
    with pytest.raises(CollectError) as caught:
        collector.collect_serp(["нет"], top_n=10)
    assert caught.value.code == 42
    assert caught.value.retryable is False


def test_yandex_delayed_mode_submits_polls_and_decodes() -> None:
    state = {"polls": 0}

    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        if "delayed" in params:
            return fixture("yandex_delayed_submit.json")
        if "req_id" in params:
            state["polls"] += 1
            if state["polls"] == 1:
                return fixture("yandex_delayed_203.json")
            return fixture("yandex_delayed_done.json")
        raise AssertionError(params)

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(
        transport=transport, poll_interval=0, max_polls=3, sleep=lambda _s: None
    )
    result = collector.collect_serp(["слон"], "yandex", top_n=1, delayed=True)
    assert result == {"слон": ["https://delayed.example/one"]}
    assert state["polls"] == 2
    assert transport.calls[0][1].endswith("/yandex/xml")
    assert transport.calls[0][2]["delayed"] == "1"
    assert transport.calls[1][2]["req_id"] == "sprg87pflgn913efphg9"


# ----------------------------------------------------------------------
# Wordstat: paging, column, depth, filter, stop words, legacy XML
# ----------------------------------------------------------------------
def test_wordstat_pages_follow_has_next_page() -> None:
    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        return fixture(
            "wordstat_page1.json" if params.get("page") == 1 else "wordstat_page2.json"
        )

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(
        "https://xmlriver.com/search/xml?user=1&key=k", transport=transport
    )
    result = collector.collect_wordstat(["купить слона"], region=213, pages=2)

    assert result["купить слона"] == 12345
    assert result["купить слона недорого"] == 1200
    assert result["слон купить дёшево"] == 40
    assert [call[2]["page"] for call in transport.calls] == [1, 2]
    assert transport.calls[0][2]["regions"] == 213
    assert urlsplit(transport.calls[0][1]).path == "/wordstat/json"


def test_wordstat_right_column_returns_associations() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("wordstat_page1.json"))
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_wordstat(["купить слона"], column="right")
    assert result == {"стоимость слона": 7777, "продажа слонов": 15}


def test_wordstat_frequency_filter_and_stop_words() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("wordstat_page1.json"))
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_wordstat(
        ["купить слона"], freq_min=1000, stop_words=["цена"]
    )
    assert result == {"купить слона": 12345, "купить слона недорого": 1200}


def test_wordstat_depth_collects_refinements() -> None:
    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        query = str(params["query"])
        if query == "купить слона":
            return fixture("wordstat_page1.json")
        return _wordstat_page([(query, 10), (f"{query} ещё", 5)])

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_wordstat(["купить слона"], depth=1, pages=1)

    assert result["купить слона"] == 12345
    assert result["купить слона недорого"] == 1200
    assert result["купить слона недорого ещё"] == 5
    refinement_queries = {call[2]["query"] for call in transport.calls[1:]}
    assert "купить слона недорого" in refinement_queries
    assert "слон цена" in refinement_queries


def test_wordstat_new_endpoint_schema_left_and_right() -> None:
    transport = ScriptedTransport(
        lambda url, params, body: fixture("wordstat_new_page1.json")
    )
    collector = XmlRiverCollector(
        "https://xmlriver.com/wordstat/new/json?user=1&key=k", transport=transport
    )
    left = collector.collect_wordstat(["crm"])
    assert left == {
        "crm": 283812,
        "crm система": 9823,
        "crm для агентства": 120,
    }
    assert urlsplit(transport.calls[0][1]).path == "/wordstat/new/json"
    assert transport.calls[0][2]["page"] == 1

    right = collector.collect_wordstat(["crm"], column="right")
    assert right == {"амосрм": 9823, "crm software": 5400}


def test_wordstat_with_edges_writes_phrases_wordstat(project) -> None:  # type: ignore[no-untyped-def]
    transport = ScriptedTransport(
        lambda url, params, body: fixture("wordstat_page1.json")
    )
    collector = XmlRiverCollector(transport=transport)
    frequencies, edges = collector.collect_wordstat_with_edges(["купить слона"])
    assert frequencies["купить слона"] == 12345
    assert edges == {
        "купить слона": [
            "купить слона недорого",
            "слон цена",
            "купить слона в москве",
        ]
    }

    project.connection.execute(
        "CREATE TABLE IF NOT EXISTS PhrasesWordstat "
        "(Id INTEGER PRIMARY KEY, ParentId INTEGER NOT NULL)"
    )
    project.connection.commit()
    writer = CollectionWriter(project)
    for seed, children in edges.items():
        writer.write_wordstat_edges(seed, children)

    seed_id = writer.phrase_id("купить слона")
    rows = project.connection.execute(
        "SELECT Id, ParentId FROM PhrasesWordstat ORDER BY Id"
    ).fetchall()
    assert (seed_id, seed_id) in [tuple(row) for row in rows]
    child_ids = {
        writer.phrase_id(text) for text in edges["купить слона"]
    }
    assert child_ids <= {int(row[0]) for row in rows if int(row[1]) == seed_id}


def test_wordstat_legacy_xml_still_parses() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("wordstat_legacy.xml"))
    collector = XmlRiverCollector(transport=transport)
    assert collector.collect_wordstat(["купить слона"]) == {
        "купить слона": 1200,
        "слон цена": 300,
    }


def test_wordstat_frequency_kinds_use_quoted_queries() -> None:
    frequencies = {
        "купить слона": 100,
        '"купить слона"': 50,
        '!"купить слона"': 10,
    }

    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        query = str(params["query"])
        return _wordstat_page([("купить слона", frequencies[query])])

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_wordstat_frequencies(
        ["купить слона"], kinds=("base", "phrase", "exact")
    )
    assert result == {
        "купить слона": {"base": 100, "phrase": 50, "exact": 10}
    }
    assert [call[2]["query"] for call in transport.calls] == [
        "купить слона",
        '"купить слона"',
        '!"купить слона"',
    ]


def test_concurrent_serp_collection_returns_every_phrase() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("serp_yandex_page0.xml"))
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_serp(
        ["a", "b", "c"], "yandex", top_n=1, threads=2
    )
    assert set(result) == {"a", "b", "c"}
    assert all(urls == ["https://y0.example/one"] for urls in result.values())


# ----------------------------------------------------------------------
# Suggestions, similar questions, balance
# ----------------------------------------------------------------------
def test_suggestions_use_post_with_json_body() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("suggest_google.json"))
    collector = XmlRiverCollector(
        "https://xmlriver.com/search/xml?user=1&key=k", transport=transport
    )
    result = collector.collect_suggestions("купить слона", "google", region=213)
    assert result == [
        "купить слона",
        "купить слона недорого",
        "купить слона в москве",
    ]
    method, url, params, body = transport.calls[0]
    assert method == "POST"
    assert urlsplit(url).path == "/search/xml"
    assert params["setab"] == "tips"
    assert json.loads(body or "{}") == {"phrases": ["купить слона"]}


def test_suggestions_brute_force_and_cyrillic_filter() -> None:
    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        payload = json.loads(fixture("suggest_google.json"))
        payload["phrases"].append("buy elephant")
        return json.dumps(payload)

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_suggestions(
        "слон",
        "google",
        brute_force=True,
        space=True,
        cyrillic=True,
        cyrillic_only=True,
    )
    assert "buy elephant" not in result
    queries = [json.loads(call[3] or "{}")["phrases"][0] for call in transport.calls]
    assert "слон" in queries
    assert "слон а" in queries
    assert len(queries) == 34  # seed + 33 Cyrillic letters


def test_suggestion_variants_space_and_start() -> None:
    assert suggestion_variants("слон", space=True, cyrillic=False) == ["слон"]
    assert suggestion_variants("слон", cyrillic=False, digits=True) == [
        "слон0",
        "слон1",
        "слон2",
        "слон3",
        "слон4",
        "слон5",
        "слон6",
        "слон7",
        "слон8",
        "слон9",
    ]
    assert suggestion_variants("слон", space=True, digits=True, in_start=True)[0] == "0 слон"


def test_similar_questions_google_and_yandex() -> None:
    def handler(url: str, params: dict[str, object], body: str | None) -> str:
        if urlsplit(url).path == "/search_yandex/xml":
            return fixture("questions_yandex.xml")
        return fixture("questions_google.xml")

    transport = ScriptedTransport(handler)
    collector = XmlRiverCollector(transport=transport)
    google = collector.collect_questions(["слон"], "google", count=20)
    assert google == {
        "слон": ["How do I find related search queries?", "What is a related query?"]
    }
    yandex = collector.collect_questions(["слон"], "yandex")
    assert yandex == {
        "слон": [
            "куда поехать зимой",
            "куда поехать на выходные",
            "куда поехать летом",
            "куда поехать с детьми",
        ]
    }
    assert transport.calls[0][2]["setab"] == "rq"
    assert transport.calls[0][2]["count"] == 20


def test_balance_reads_account_amount() -> None:
    transport = ScriptedTransport(lambda url, params, body: fixture("balance.txt"))
    collector = XmlRiverCollector(
        "https://xmlriver.com/search/xml?user=1&key=k", transport=transport
    )
    assert collector.balance() == 167.75
    assert transport.calls[0][1].startswith("https://xmlriver.com/api/get_balance/")


# ----------------------------------------------------------------------
# Project writes: settings, SERP, frequencies, Wordstat edges
# ----------------------------------------------------------------------
def test_collection_settings_roundtrip(project) -> None:  # type: ignore[no-untyped-def]
    writer = CollectionWriter(project)
    settings = writer.read_settings()
    assert settings.top == 20
    settings.top = 30
    settings.wordstat_region = "213"
    settings.wordstat_device = "desktop"
    writer.save_settings(settings)

    reloaded = writer.read_settings()
    assert reloaded.top == 30
    assert reloaded.wordstat_region == "213"
    assert reloaded.wordstat_device == "desktop"
    # Unrelated Properties rows survive.
    row = project.connection.execute(
        "SELECT PropertyValue FROM Properties WHERE PropertyName = 'VersionProjectDB'"
    ).fetchone()
    assert row is None or row[0] == "16"


def test_collection_settings_precedence_settings_db_over_project(
    tmp_path: Path, project
) -> None:  # type: ignore[no-untyped-def]
    settings_db = tmp_path / "SettingsDB.db"
    conn = sqlite3.connect(settings_db)
    conn.execute("CREATE TABLE Params (ParamName TEXT, ParamValue TEXT)")
    conn.executemany(
        "INSERT INTO Params VALUES (?, ?)",
        [
            ("GoogleXMLUrl", "https://xmlriver.com/search/xml?user=1&key=k"),
            ("ydxXMLRiverURL", "https://xmlriver.com/search_yandex/xml?user=1&key=k"),
            ("WordstatRiverUrl", "https://xmlriver.com/wordstat/new/json?user=1&key=k"),
            ("GoogleXMLTop", "TOP 20"),
            ("YdxTOPRiver", "TOP 10"),
            ("WSPages", "45"),
            ("WSDeep", "1"),
            ("WSFreqMin", "10"),
            ("WSFreqMax", "5000"),
            ("WRegionRiver", "213"),
            ("WDevice", "desktop"),
            ("DevicesGoogleRiver", "1"),
        ],
    )
    conn.commit()
    conn.close()

    settings = CollectionSettings.load(project.connection, settings_db=settings_db)
    assert settings.google_url.endswith("search/xml?user=1&key=k")
    assert settings.yandex_url.endswith("search_yandex/xml?user=1&key=k")
    assert settings.wordstat_url.endswith("wordstat/new/json?user=1&key=k")
    assert (settings.google_top, settings.yandex_top) == (20, 10)
    assert (settings.ws_pages, settings.ws_depth) == (45, 1)
    assert (settings.ws_freq_min, settings.ws_freq_max) == (10, 5000)
    assert settings.wordstat_region == "213"
    assert settings.wordstat_device == "desktop"
    assert settings.google_device == "tablet"

    project_only = CollectionSettings.load(
        project.connection, settings_db=tmp_path / "missing.db"
    )
    assert project_only.top == 20
    assert project_only.google_url == ""


def test_writer_serp_replaces_rows_and_keeps_other_phrases(project) -> None:  # type: ignore[no-untyped-def]
    writer = CollectionWriter(project)
    phrase_id = writer.phrase_id("crm pricing")
    assert writer.write_serp(
        "crm pricing", "google", ["https://a.example/one", "https://b.example/two"]
    ) == 2
    assert writer.write_serp("crm pricing", "google", ["https://a.example/one"]) == 1

    rows = project.connection.execute(
        "SELECT s.npp, u.url FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
        "WHERE s.id_phrase = ? AND s.SearchSystem = 2 ORDER BY s.npp",
        (phrase_id,),
    ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [(1, "https://a.example/one")]

    # A phrase with no results does not touch the previous phrase.
    writer.write_serp("crm demo", "google", [])
    count = project.connection.execute(
        "SELECT count(*) FROM SprUrls WHERE id_phrase = ?", (phrase_id,)
    ).fetchone()[0]
    assert count == 1


def test_writer_frequencies_map_to_pn_columns(project) -> None:  # type: ignore[no-untyped-def]
    writer = CollectionWriter(project)
    phrase_id = writer.phrase_id("crm pricing")
    assert writer.write_frequencies(
        "crm pricing", {"base": 100, "phrase": 50, "exact": 10, "unknown": 1}
    ) == 3
    row = project.connection.execute(
        "SELECT P_N1, P_N2, P_N3, P_N4, P_N1Date FROM ParValueImp WHERE ID = ?",
        (phrase_id,),
    ).fetchone()
    assert (row[0], row[1], row[2], row[3]) == (100.0, 50.0, 10.0, 0.0)
    assert row[4] != "1900-01-01 00:00:00"
    # The vendor stores the collection date at midnight, not the wall clock.
    assert row[4].endswith("00:00:00")

    writer.write_frequencies(
        "crm pricing", {"base": 7}, columns={"base": "P_N10"}
    )
    assert project.connection.execute(
        "SELECT P_N10 FROM ParValueImp WHERE ID = ?", (phrase_id,)
    ).fetchone()[0] == 7.0


def test_writer_wordstat_edges_group_refinements(project) -> None:  # type: ignore[no-untyped-def]
    project.connection.execute(
        "CREATE TABLE PhrasesWordstat (Id INTEGER PRIMARY KEY, ParentId INTEGER NOT NULL)"
    )
    project.connection.commit()
    writer = CollectionWriter(project)
    seed_id = writer.phrase_id("crm pricing")
    child_id = writer.phrase_id("crm demo")

    assert writer.write_wordstat_edges(
        "crm pricing", ["crm demo", "crm pricing"]
    ) == 2
    rows = project.connection.execute(
        "SELECT Id, ParentId FROM PhrasesWordstat ORDER BY Id"
    ).fetchall()
    assert (seed_id, seed_id) in [tuple(row) for row in rows]
    assert (child_id, seed_id) in [tuple(row) for row in rows]

    writer.write_wordstat_edges("crm pricing", [])
    rows = project.connection.execute(
        "SELECT Id, ParentId FROM PhrasesWordstat ORDER BY Id"
    ).fetchall()
    assert [tuple(row) for row in rows] == [(seed_id, seed_id)]
