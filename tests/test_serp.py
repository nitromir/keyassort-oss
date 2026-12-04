"""SERP repository tests.

All tests run against the synthetic project from ``_kap_fixture.py`` (or a
temporary copy of the reference ``bozzone.kap`` when it is available); no
network access is used.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from keyassort import crypto
from keyassort.kap import KapError, KapProject
from keyassort.serp import SerpError, SerpRepository


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def _phrase_id(project: KapProject, text: str) -> int:
    row = project.connection.execute(
        "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt(text),)
    ).fetchone()
    assert row is not None, f"phrase {text!r} not found"
    return int(row[0])


def _write_csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return path


def test_engines_and_empty_reads(project: KapProject) -> None:
    repo = SerpRepository(project)
    assert repo.engines() == ["yandex", "google"]
    assert repo.phrase_urls(1, "google") == []
    assert repo.phrase_urls(1, "yandex") == []
    assert repo.top_urls() == []
    assert repo.list_urls() == []


def test_set_phrase_urls_replaces_snapshot(project: KapProject) -> None:
    repo = SerpRepository(project)
    phrase_id = next(iter(project.phrases(limit=1))).phrase_id
    assert repo.set_phrase_urls(
        phrase_id, "google", ["https://a.example/1", "not a url", "https://b.example/2"]
    ) == 2
    assert repo.phrase_urls(phrase_id, "google", top_n=10) == [
        "https://a.example/1",
        "https://b.example/2",
    ]
    assert repo.set_phrase_urls(phrase_id, "google", ["https://c.example/3"]) == 1
    assert repo.phrase_urls(phrase_id, "google", top_n=10) == ["https://c.example/3"]
    assert repo.phrase_urls(phrase_id, "yandex", top_n=10) == []


def test_import_wide_csv_dedupes_hosts_and_creates_phrases(
    project: KapProject, tmp_path: Path
) -> None:
    source = _write_csv(
        tmp_path / "serp.csv",
        [
            ["phrase", "URL1", "URL2", "URL3", "URL4"],
            [
                "crm for agency",
                "https://shop.example/a",
                "https://shop.example/b",
                "https://blog.example/post",
                "-",
            ],
            ["brand serp keyword", "https://one.example/x", "", "", ""],
        ],
    )
    repo = SerpRepository(project)
    assert repo.import_csv(source, "google") == 3

    crm_id = _phrase_id(project, "crm for agency")
    assert repo.phrase_urls(crm_id, "google") == [
        "https://shop.example/a",
        "https://blog.example/post",
    ]
    positions = [
        tuple(row)
        for row in project.connection.execute(
            "SELECT npp, SearchSystem FROM SprUrls WHERE id_phrase = ? ORDER BY npp",
            (crm_id,),
        )
    ]
    assert positions == [(1, 2), (2, 2)]

    url_row = project.connection.execute(
        "SELECT host, LocalPath, Protocol FROM UrlsAll WHERE url = ?",
        ("https://shop.example/a",),
    ).fetchone()
    assert tuple(url_row) == ("shop.example", "/a", "https")

    new_id = _phrase_id(project, "brand serp keyword")
    phrase_row = project.connection.execute(
        "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (new_id,)
    ).fetchone()
    assert tuple(phrase_row) == (-1, 1)
    assert (
        project.connection.execute(
            "SELECT count(*) FROM ParValueImp WHERE ID = ?", (new_id,)
        ).fetchone()[0]
        == 1
    )
    report = project.validate()
    assert report["ok"] is True
    assert report["counts"]["phrases_without_metadata"] == 0

    # A second import replaces the block instead of appending to it.
    replacement = _write_csv(
        tmp_path / "replacement.csv",
        [
            ["phrase", "URL1"],
            ["crm for agency", "https://new.example/page"],
        ],
    )
    assert repo.import_csv(replacement, "google") == 1
    assert repo.phrase_urls(crm_id, "google") == ["https://new.example/page"]


def test_import_yandex_uses_search_system_one(
    project: KapProject, tmp_path: Path
) -> None:
    source = _write_csv(
        tmp_path / "serp.csv",
        [["phrase", "URL1"], ["crm for agency", "https://ya.example/"]],
    )
    repo = SerpRepository(project)
    assert repo.import_csv(source, "yandex") == 1
    crm_id = _phrase_id(project, "crm for agency")
    assert repo.phrase_urls(crm_id, "yandex") == ["https://ya.example/"]
    assert repo.phrase_urls(crm_id, "google") == []
    systems = [
        int(row[0])
        for row in project.connection.execute(
            "SELECT SearchSystem FROM SprUrls WHERE id_phrase = ?", (crm_id,)
        )
    ]
    assert systems == [1]


def test_export_and_reimport_roundtrip(project: KapProject, tmp_path: Path) -> None:
    source = _write_csv(
        tmp_path / "serp.csv",
        [
            ["phrase", "URL1", "URL2"],
            [
                "crm for agency",
                "https://shop.example/a",
                "https://blog.example/post",
            ],
            ["brand serp keyword", "https://one.example/x", ""],
        ],
    )
    repo = SerpRepository(project)
    assert repo.import_csv(source, "google") == 3

    exported = tmp_path / "exported.csv"
    assert repo.export_csv(exported) == 3
    with exported.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert set(rows[0]) == {"phrase", "position", "url", "engine"}
    assert {row["engine"] for row in rows} == {"google"}
    assert {row["position"] for row in rows} == {"1", "2"}

    crm_id = _phrase_id(project, "crm for agency")
    expected = repo.phrase_urls(crm_id, "google")
    assert repo.clear("google") == 3
    assert repo.phrase_urls(crm_id, "google") == []
    assert repo.import_csv(exported, "google") == 3
    assert repo.phrase_urls(crm_id, "google") == expected


def test_export_and_top_urls_group_subtree(
    project: KapProject, tmp_path: Path
) -> None:
    agency = _group_id(project, "agency")
    crm = _group_id(project, "crm")
    services = _group_id(project, "услуги")
    agency_texts = [phrase.text for phrase in project.phrases(group_id=agency)][:2]
    crm_text = project.phrases(group_id=crm)[0].text
    services_text = project.phrases(group_id=services)[0].text
    source = _write_csv(
        tmp_path / "serp.csv",
        [
            ["phrase", "URL1"],
            [agency_texts[0], "https://shared.example/page"],
            [agency_texts[1], "https://shared.example/page"],
            [crm_text, "https://shared.example/page"],
            [services_text, "https://other.example/"],
        ],
    )
    repo = SerpRepository(project)
    assert repo.import_csv(source, "google") == 4

    exported = tmp_path / "agency.csv"
    assert repo.export_csv(exported, agency) == 3
    assert repo.export_csv(tmp_path / "services.csv", services) == 1
    assert repo.export_csv(tmp_path / "all.csv") == 4

    assert repo.top_urls(group_id=agency, limit=10) == [
        ("https://shared.example/page", 3)
    ]
    assert repo.top_urls(by_host=True, group_id=agency) == [("shared.example", 3)]
    assert repo.top_urls() == [
        ("https://shared.example/page", 3),
        ("https://other.example/", 1),
    ]
    assert repo.top_urls(engine="yandex") == []
    assert len(repo.top_urls(limit=1)) == 1
    with pytest.raises(SerpError):
        repo.top_urls(group_id=999_999)


def test_clear_keeps_pinned_urls_and_other_engines(
    project: KapProject, tmp_path: Path
) -> None:
    conn = project.connection
    conn.execute("CREATE TABLE IF NOT EXISTS ListUrls (id_url INTEGER NULL)")
    conn.execute(
        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
        "VALUES ('https://pinned.example/', 'pinned.example', '/', 'https')"
    )
    pinned_id = int(
        conn.execute(
            "SELECT id FROM UrlsAll WHERE url = 'https://pinned.example/'"
        ).fetchone()[0]
    )
    conn.execute("INSERT INTO ListUrls (id_url) VALUES (?)", (pinned_id,))
    conn.execute("INSERT INTO UrlsAll (url, host) VALUES ('', '')")
    placeholder_id = int(
        conn.execute("SELECT id FROM UrlsAll WHERE url = ''").fetchone()[0]
    )
    conn.execute("INSERT INTO ListUrls (id_url) VALUES (?)", (placeholder_id,))

    source = _write_csv(
        tmp_path / "serp.csv",
        [["phrase", "URL1"], ["crm for agency", "https://serp.example/a"]],
    )
    repo = SerpRepository(project)
    assert repo.import_csv(source, "google") == 1
    assert repo.import_csv(source, "yandex") == 1
    crm_id = _phrase_id(project, "crm for agency")
    assert repo.list_urls() == ["https://pinned.example/"]

    assert repo.clear("google") == 1
    assert repo.phrase_urls(crm_id, "google") == []
    assert repo.phrase_urls(crm_id, "yandex") == ["https://serp.example/a"]
    assert repo.clear() == 1
    assert repo.phrase_urls(crm_id, "yandex") == []

    assert repo.list_urls() == ["https://pinned.example/"]
    assert (
        conn.execute(
            "SELECT count(*) FROM UrlsAll WHERE url = 'https://pinned.example/'"
        ).fetchone()[0]
        == 1
    )
    assert conn.execute("SELECT count(*) FROM UrlsAll WHERE url = ''").fetchone()[0] == 1
    assert (
        conn.execute(
            "SELECT count(*) FROM UrlsAll WHERE url = 'https://serp.example/a'"
        ).fetchone()[0]
        == 0
    )


def test_import_xlsx(project: KapProject, tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["phrase", "URL1", "URL2"])
    sheet.append(["crm for agency", "https://a.example/1", "https://b.example/2"])
    target = tmp_path / "serp.xlsx"
    workbook.save(target)
    repo = SerpRepository(project)
    assert repo.import_csv(target, "google") == 2
    assert repo.phrase_urls(_phrase_id(project, "crm for agency"), "google") == [
        "https://a.example/1",
        "https://b.example/2",
    ]


def test_invalid_engine_and_readonly(
    project: KapProject, readonly_project: KapProject, tmp_path: Path
) -> None:
    repo = SerpRepository(project)
    source = _write_csv(
        tmp_path / "serp.csv",
        [["phrase", "URL1"], ["crm for agency", "https://a.example/"]],
    )
    with pytest.raises(SerpError):
        repo.import_csv(source, "bing")
    with pytest.raises(SerpError):
        repo.phrase_urls(1, "bing")
    with pytest.raises(SerpError):
        repo.clear("bing")

    readonly_repo = SerpRepository(readonly_project)
    assert readonly_repo.phrase_urls(1, "google") == []
    assert readonly_repo.top_urls() == []
    with pytest.raises(KapError):
        readonly_repo.import_csv(source, "google")
    with pytest.raises(KapError):
        readonly_repo.clear()


def test_collected_helpers_are_engine_scoped(project: KapProject) -> None:
    repo = SerpRepository(project)
    conn = project.connection
    google_id = _phrase_id(project, "crm for agency")
    yandex_id = _phrase_id(project, "crm demo")
    conn.execute(
        "UPDATE Phrases SET Visible = 1 WHERE Id IN (?, ?)", (google_id, yandex_id)
    )
    repo.set_phrase_urls(google_id, "google", ["https://g.example/1"])
    repo.set_phrase_urls(yandex_id, "yandex", ["https://y.example/1"])
    conn.commit()

    google_ids = repo.collected_phrase_ids("google")
    yandex_ids = repo.collected_phrase_ids("yandex")
    assert google_ids == {google_id}
    assert yandex_ids == {yandex_id}
    assert not google_ids & yandex_ids
    assert repo.count_collected("google") == 1
    assert repo.count_collected("yandex") == 1

    expected = int(
        conn.execute(
            "SELECT count(DISTINCT s.id_phrase) FROM SprUrls s "
            "JOIN Phrases p ON p.Id = s.id_phrase "
            "WHERE s.SearchSystem = 2 AND p.Visible = 1"
        ).fetchone()[0]
    )
    assert repo.count_collected("google") == expected

    assert repo.has_rows(google_id, "google") is True
    assert repo.has_rows(google_id, "yandex") is False
    assert repo.has_rows(yandex_id, "google") is False

    # tab_id scopes Phrases.idTab, visible_only scopes the working set.
    conn.execute("UPDATE Phrases SET idTab = 2 WHERE Id = ?", (yandex_id,))
    assert repo.collected_phrase_ids("yandex", tab_id=1) == set()
    assert repo.collected_phrase_ids("yandex", tab_id=2) == {yandex_id}
    conn.execute("UPDATE Phrases SET Visible = 0 WHERE Id = ?", (google_id,))
    assert repo.collected_phrase_ids("google") == set()
    assert repo.collected_phrase_ids("google", visible_only=False) == {google_id}


def test_collect_targets_skip_and_replace_one_engine(project: KapProject) -> None:
    repo = SerpRepository(project)
    conn = project.connection
    crm_id = _phrase_id(project, "crm for agency")
    demo_id = _phrase_id(project, "crm demo")
    other_id = _phrase_id(project, "crm pricing")
    repo.set_phrase_urls(crm_id, "google", ["https://g.example/1", "https://g.example/2"])
    repo.set_phrase_urls(crm_id, "yandex", ["https://y.example/1"])
    repo.set_phrase_urls(demo_id, "yandex", ["https://y.example/2"])
    repo.set_phrase_urls(other_id, "google", ["https://other.example/1"])
    conn.commit()

    def dump() -> list[tuple[int, int, int, int]]:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id_phrase, npp, id_url, SearchSystem FROM SprUrls "
                "ORDER BY id_phrase, SearchSystem, npp"
            )
        ]

    before = dump()
    # new: demo has no Google rows -> target; crm and its other-engine block stay.
    assert repo.collect_targets([crm_id, demo_id], "google") == [demo_id]
    assert repo.collect_targets([crm_id, demo_id], "google", "new") == [demo_id]
    assert dump() == before

    # all: both phrases become targets, only the Google block of those ids goes.
    assert repo.collect_targets([crm_id, demo_id], "google", "all") == [
        crm_id,
        demo_id,
    ]
    after = dump()
    assert {row for row in after if row[3] == 2} == {
        row for row in before if row[3] == 2 and row[0] == other_id
    }
    assert [row for row in after if row[3] == 1] == [
        row for row in before if row[3] == 1
    ]
    assert repo.has_rows(crm_id, "google") is False
    assert repo.has_rows(crm_id, "yandex") is True
    assert repo.has_rows(other_id, "google") is True

    # add/checked keep the ids; add writes append, checked is caller-scoped.
    assert repo.collect_targets([crm_id], "google", "add") == [crm_id]
    assert repo.collect_targets([crm_id], "google", "checked") == [crm_id]
    assert set(repo.collect_targets([crm_id, demo_id], "google", "checked")) == {
        crm_id,
        demo_id,
    }
    with pytest.raises(SerpError):
        repo.collect_targets([crm_id], "google", "bogus")

    with KapProject(project.path, readonly=True) as readonly:
        with pytest.raises(KapError):
            SerpRepository(readonly).collect_targets([crm_id], "google", "all")


def test_real_project_serp(real_kap_path: Path, tmp_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        conn = project.connection
        repo = SerpRepository(project)
        assert repo.engines() == ["yandex", "google"]
        systems = [
            int(row[0])
            for row in conn.execute("SELECT DISTINCT SearchSystem FROM SprUrls")
        ]
        assert systems == [2]

        phrase_id = int(
            conn.execute("SELECT id_phrase FROM SprUrls ORDER BY id_phrase LIMIT 1").fetchone()[0]
        )
        # The reference stores empty positions against the placeholder
        # UrlsAll row (id 18); phrase_urls returns only real URLs.
        expected = int(
            conn.execute(
                "SELECT count(*) FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
                "WHERE s.id_phrase = ? AND s.SearchSystem = 2 AND s.npp <= 20 "
                "AND u.url <> ''",
                (phrase_id,),
            ).fetchone()[0]
        )
        urls = repo.phrase_urls(phrase_id, "google", top_n=20)
        assert len(urls) == expected
        assert all(url.startswith("http") for url in urls)
        assert repo.phrase_urls(phrase_id, "yandex") == []

        top = repo.top_urls(limit=5)
        assert len(top) == 5
        counts = [count for _, count in top]
        assert counts == sorted(counts, reverse=True)

        total = int(
            conn.execute(
                "SELECT count(*) FROM SprUrls s JOIN UrlsAll u ON u.id = s.id_url "
                "WHERE u.url <> ''"
            ).fetchone()[0]
        )
        assert repo.export_csv(tmp_path / "real-serp.csv") == total
