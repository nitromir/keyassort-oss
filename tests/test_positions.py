"""Tests for position tracking and niche-leader analysis.

All tests run on the synthetic project from ``_kap_fixture.py`` (or the
read-only reference copy) and never touch the network.
"""

from __future__ import annotations

import re
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest

from keyassort import KapError, db
from keyassort.crypto import encrypt
from keyassort.formats import FormatError, import_positions
from keyassort.kap import KapProject
from keyassort.niche import NicheAnalysis
from keyassort.positions import PositionColumn, PositionStore


def _phrase_id(project: KapProject, text: str) -> int:
    for phrase in project.phrases(limit=0):
        if phrase.text == text:
            return phrase.phrase_id
    raise AssertionError(f"phrase not found: {text}")


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def _vendor_xlsx(path: Path, headers: list[str], rows: list[list[object]]) -> Path:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "История позиций"
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    return path


def _serp_rows(project: KapProject, rows: list[tuple[int, str, int, int]]) -> None:
    """Insert ``(phrase_id, url, npp, search_system)`` SERP rows."""
    conn = project.connection
    url_ids: dict[str, int] = {}
    for _, url, _, _ in rows:
        if url in url_ids:
            continue
        existing = conn.execute("SELECT id FROM UrlsAll WHERE url = ?", (url,)).fetchone()
        if existing is not None:
            url_ids[url] = int(existing[0])
            continue
        host = url.split("//", 1)[-1].split("/", 1)[0]
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, '', 'https')",
            (url, host),
        )
        url_ids[url] = int(cursor.lastrowid)
    for phrase_id, url, npp, system in rows:
        conn.execute(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) VALUES (?, ?, ?, ?)",
            (phrase_id, npp, url_ids[url], system),
        )


def test_columns_crud_and_schema(project: KapProject) -> None:
    store = PositionStore(project)
    assert store.columns() == []
    rowid = store.add_column(
        PositionColumn(
            name="Яндекс",
            url="https://target.example/",
            top=100,
            region_id=213,
            language="ru",
        )
    )
    assert rowid > 0
    columns = store.columns()
    assert [(c.name, c.url, c.top, c.region_id, c.language) for c in columns] == [
        ("Яндекс", "https://target.example/", 100, 213, "ru")
    ]
    table = [row[1] for row in project.connection.execute("PRAGMA table_info(Positions)")]
    assert table == ["id", "PhraseId", "NameIn", "Date", "Value", "SearchSystems", "URLID"]

    store.update_column("Яндекс", top=50, name="Яндекс 2")
    renamed = store.columns()[0]
    assert (renamed.name, renamed.top) == ("Яндекс 2", 50)
    with pytest.raises(KapError):
        store.add_column(PositionColumn(name="Яндекс 2"))

    store.delete_column("Яндекс 2")
    assert store.columns() == []


def test_readonly_project_rejects_column_writes(readonly_project: KapProject) -> None:
    store = PositionStore(readonly_project)
    with pytest.raises(KapError):
        store.add_column(PositionColumn(name="Google"))
    assert store.columns() == []


def test_import_history_xlsx_vendor_shape(project: KapProject, tmp_path: Path) -> None:
    phrase_id = _phrase_id(project, "crm for agency")
    source = _vendor_xlsx(
        tmp_path / "2.xlsx",
        [
            "Ключевое слово",
            "Теги",
            "Частотность",
            "05.05.2023",
            "04.05.2023",
            "Целевой URL",
            "Релевантный URL",
        ],
        [
            [
                "crm for agency",
                "crm, agency",
                100,
                13,
                11,
                "https://target.example/landing",
                "https://relevant.example/page",
            ],
            ["услуги для бизнеса", None, 10, 5, None, None, None],
            ["not in project", None, 1, 1, 1, None, None],
        ],
    )
    store = PositionStore(project)
    assert store.import_history(source) == 5

    columns = {column.name: column for column in store.columns()}
    assert set(columns) == {"CPS_1"}
    assert columns["CPS_1"].top == 100
    assert columns["CPS_1"].parsing_type == 0

    points = store.history(phrase_id, "CPS_1")
    assert [(p.date, p.value, p.search_system) for p in points] == [
        ("2023-05-04", 11, 1),
        ("2023-05-05", 13, 1),
    ]
    assert store.history(phrase_id, "CPS_1")[1].value == 13
    # The reference wizard maps only the phrase and dated columns: the URL
    # columns of the file are ignored and no RelevantURL/UrlsAll rows appear.
    assert store.target_url(phrase_id, "CPS_1") is None
    assert store.relevant_url(phrase_id, "CPS_1") is None
    target_id = project.connection.execute(
        "SELECT TargetURLId FROM Phrases WHERE Id = ?", (phrase_id,)
    ).fetchone()[0]
    assert target_id < 0
    stored = project.connection.execute(
        "SELECT Date FROM Positions WHERE PhraseId = ? ORDER BY Date LIMIT 1",
        (phrase_id,),
    ).fetchone()[0]
    assert stored == "2023-05-04"
    assert project.connection.execute("SELECT count(*) FROM RelevantURL").fetchone()[0] == 0

    # Re-import refreshes the same points instead of duplicating them.
    assert store.import_history(source, replace=True) == 5
    assert len(store.history(phrase_id, "CPS_1")) == 2


def test_import_history_csv_utf16_semicolon(project: KapProject, tmp_path: Path) -> None:
    phrase_id = _phrase_id(project, "crm demo")
    text = (
        '"Ключевое слово";"Теги";"Частотность";"07.06.2024";"Целевой URL";"Релевантный URL"\n'
        '"crm demo";"";20;4;;\n'
    )
    source = tmp_path / "1.csv"
    source.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    store = PositionStore(project)
    assert store.import_history(source) == 1
    assert store.history(phrase_id, "CPS_1")[0].value == 4


def test_import_history_requires_dated_columns(project: KapProject, tmp_path: Path) -> None:
    source = _vendor_xlsx(
        tmp_path / "plain.xlsx", ["Ключевое слово", "Теги"], [["crm demo", "tag"]]
    )
    with pytest.raises(FormatError):
        PositionStore(project).import_history(source)


def test_import_history_manual_mapping_non_date_headers(
    project: KapProject, tmp_path: Path
) -> None:
    """Mapped columns without dated headers use ``default_date``."""
    phrase_id = _phrase_id(project, "crm for agency")
    source = _vendor_xlsx(
        tmp_path / "snapshot.xlsx",
        ["Фраза", "Позиция 1"],
        [["crm for agency", 9], ["not in project", 4]],
    )
    store = PositionStore(project)
    with pytest.raises(FormatError, match="Для столбцов без даты укажите дату импорта"):
        store.import_history(source, phrase_column="Фраза", position_columns=["B"])
    assert (
        store.import_history(
            source,
            phrase_column="Фраза",
            position_columns=["B"],
            default_date="2026-12-04",
        )
        == 2
    )
    points = store.history(phrase_id, "CPS_1")
    assert [(point.date, point.value) for point in points] == [("2026-12-04", 9)]


def test_import_history_creates_left_pane_phrases(
    project: KapProject, tmp_path: Path
) -> None:
    """New import phrases are visible ungrouped rows (Cluster=-1)."""
    from keyassort.crypto import encrypt

    conn = project.connection
    existing_id = _phrase_id(project, "crm for agency")
    existing_before = tuple(
        conn.execute("SELECT * FROM Phrases WHERE Id = ?", (existing_id,)).fetchone()
    )
    baseline = int(
        conn.execute(
            "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1"
        ).fetchone()[0]
    )
    source = _vendor_xlsx(
        tmp_path / "left-pane.xlsx",
        ["Ключевое слово", "01.01.2024", "02.01.2024"],
        [
            ["crm for agency", 7, 4],
            ["new left one", 3, 2],
            ["new left two", 1, 5],
        ],
    )
    assert PositionStore(project).import_history(source) == 6

    # Existing phrases keep their state; only Positions rows are added.
    assert tuple(
        conn.execute("SELECT * FROM Phrases WHERE Id = ?", (existing_id,)).fetchone()
    ) == existing_before

    new_ids: list[int] = []
    for offset, text in enumerate(["new left one", "new left two"], start=1):
        cipher = encrypt(text)
        row = conn.execute(
            "SELECT Id, Cluster, Visible, Marker, BackColor, Disabled, CntMainPage_Y, "
            "CntMainPage_G, idTab, idKK, idUrlRelevantPage_Y, idUrlRelevantPage_G, "
            "SortOrder, GeoMatchesYandex, GeoMatchesGoogle, TargetURLId, Phrase "
            "FROM Phrases WHERE Phrase = ?",
            (cipher,),
        ).fetchone()
        assert row is not None
        assert tuple(row[1:16]) == (
            -1,
            1,
            0,
            -1,
            0,
            0,
            0,
            1,
            0,
            0,
            0,
            baseline + offset,
            255,
            255,
            -1,
        )
        assert row[16] == cipher
        new_ids.append(int(row[0]))
        # ParValueImp is 1:1 with the new phrase and carries schema defaults.
        assert tuple(
            conn.execute(
                "SELECT ID, Phrase, P_S1, P_N1, P_N1Date FROM ParValueImp WHERE ID = ?",
                (row[0],),
            ).fetchone()
        ) == (row[0], cipher, "", 0.0, "1900-01-01 00:00:00")

    assert conn.execute(
        "SELECT count(*) FROM ResTable WHERE PhraseID IN (?, ?)", new_ids
    ).fetchone()[0] == 0


def test_import_history_requires_mapped_position_columns(
    project: KapProject, tmp_path: Path
) -> None:
    source = _vendor_xlsx(
        tmp_path / "plain.xlsx",
        ["Фраза", "Позиция 1"],
        [["crm demo", 1]],
    )
    with pytest.raises(
        FormatError, match="Необходимо указать как минимум один столбец для импорта"
    ):
        PositionStore(project).import_history(source, position_columns=[])


def test_left_pane_history_is_stored_but_not_reported(
    project: KapProject, tmp_path: Path
) -> None:
    cluster_phrase = next(
        phrase for phrase in project.cluster_phrases() if phrase.text == "cluster phrase one"
    )
    source = _vendor_xlsx(
        tmp_path / "left.xlsx",
        ["Ключевое слово", "01.01.2024", "02.01.2024"],
        [["cluster phrase one", 7, 4]],
    )
    store = PositionStore(project)
    assert store.import_history(source) == 2
    assert [p.value for p in store.history(cluster_phrase.phrase_id, "CPS_1")] == [7, 4]

    report = tmp_path / "left-report.xlsx"
    assert store.report(report, ["CPS_1"]) == 0


def test_report_vendor_shape_and_dynamics(project: KapProject, tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    _phrase_id(project, "crm for agency")
    source = _vendor_xlsx(
        tmp_path / "report-source.xlsx",
        [
            "Ключевое слово",
            "Теги",
            "Частотность",
            "05.05.2023",
            "04.05.2023",
            "Целевой URL",
            "Релевантный URL",
        ],
        [
            [
                "crm for agency",
                "crm",
                100,
                13,
                11,
                "https://target.example/landing",
                "https://relevant.example/page",
            ]
        ],
    )
    store = PositionStore(project)
    store.import_history(source)
    report = tmp_path / "report.xlsx"
    assert store.report(report, ["CPS_1"]) == 1

    workbook = openpyxl.load_workbook(report)
    try:
        sheet = workbook["История позиций"]
        header = [cell.value for cell in sheet[1]]
        assert header[:3] == ["Ключевое слово", "Теги", "Частотность"]
        assert header[3:] == ["CPS_1", "Целевой URL", "Релевантный URL", "Динамика"]
        row = [cell.value for cell in sheet[2]]
        assert row[0] == "crm for agency"
        assert float(row[2]) == 100.0
        assert row[3] == 13
        # Import maps only the phrase and dated columns; URL cells of the file
        # are not copied into the project.
        assert row[4] in ("", None)
        assert row[5] in ("", None)
        assert row[6] == 2  # latest minus earliest: the phrase dropped
    finally:
        workbook.close()


def test_competitors_exclude_target_host(project: KapProject) -> None:
    store = PositionStore(project)
    store.add_column(PositionColumn(name="Y", url="https://target.example/"))
    phrase_id = _phrase_id(project, "crm for agency")
    conn = project.connection
    url_ids: dict[str, int] = {}
    for url, host in (
        ("https://target.example/", "target.example"),
        ("https://rival.example/a", "rival.example"),
        ("https://other.example/b", "other.example"),
    ):
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, '', 'https')",
            (url, host),
        )
        url_ids[url] = int(cursor.lastrowid)
    for url in (
        "https://target.example/",
        "https://rival.example/a",
        "https://rival.example/a",
        "https://other.example/b",
    ):
        conn.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, 'Y', '2024-01-01', 5, 1, ?)",
            (phrase_id, url_ids[url]),
        )
    assert store.competitors("Y") == ["rival.example", "other.example"]


def test_top_thematic_threshold_and_limit(project: KapProject) -> None:
    conn = project.connection
    phrase_ids = [
        int(row[0])
        for row in conn.execute("SELECT PhraseID FROM ResTable WHERE isGroup = 0 ORDER BY id")
    ]
    assert len(phrase_ids) == 17
    rows = [(phrase_id, "https://big.example/", 1, 1) for phrase_id in phrase_ids[:10]]
    rows += [(phrase_id, "https://small.example/", 2, 1) for phrase_id in phrase_ids[10:13]]
    rows += [(phrase_id, "https://big.example/", 1, 2) for phrase_id in phrase_ids[:10]]
    _serp_rows(project, rows)

    niche = NicheAnalysis(project)
    assert niche.top_thematic(min_occurrences=10) == [("https://big.example", 20, 10)]
    assert niche.top_thematic(min_occurrences=10, limit=1) == [("https://big.example", 20, 10)]
    assert niche.top_thematic(min_occurrences=3) == [
        ("https://big.example", 20, 10),
        ("https://small.example", 3, 3),
    ]
    assert niche.top_thematic(min_occurrences=10, engine="yandex") == [
        ("https://big.example", 10, 10)
    ]
    assert niche.top_thematic(min_occurrences=10, engine="google") == [
        ("https://big.example", 10, 10)
    ]


def test_top_urls_group_depth_and_engine(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    services = _group_id(project, "услуги")
    conn = project.connection
    agency_phrases = [
        int(row[0])
        for row in conn.execute(
            "SELECT PhraseID FROM ResTable WHERE isGroup = 0 AND parentID = ? ORDER BY id",
            (agency,),
        )
    ]
    outside = _phrase_id(project, "услуги для бизнеса")
    rows = [
        (agency_phrases[0], "https://a.example/one", 1, 2),
        (agency_phrases[1], "https://a.example/one", 2, 2),
        (agency_phrases[2], "https://a.example/one", 6, 2),
        (agency_phrases[3], "https://b.example/two", 1, 2),
        (agency_phrases[4], "https://c.example/three", 1, 1),
        (outside, "https://a.example/one", 1, 2),
    ]
    _serp_rows(project, rows)
    niche = NicheAnalysis(project)
    assert niche.top_urls(agency, "google", top_n=5) == [
        ("https://a.example/one", 2),
        ("https://b.example/two", 1),
    ]
    assert niche.top_urls(agency, "google", top_n=10)[0] == ("https://a.example/one", 3)
    assert niche.top_urls(agency, "yandex", top_n=10) == [("https://c.example/three", 1)]
    assert niche.top_urls(services, "google", top_n=10) == [("https://a.example/one", 1)]
    with pytest.raises(KapError):
        niche.top_urls(agency, "bing")


def test_top_urls_for_phrase_positions(project: KapProject) -> None:
    phrase_id = _phrase_id(project, "crm for agency")
    _serp_rows(
        project,
        [
            (phrase_id, "https://one.example/", 1, 2),
            (phrase_id, "https://two.example/", 2, 2),
            (phrase_id, "https://three.example/", 3, 2),
            (phrase_id, "https://yandex.example/", 1, 1),
        ],
    )
    niche = NicheAnalysis(project)
    assert niche.top_urls_for_phrase(phrase_id, "google", top_n=3) == [
        ("https://one.example/", 1),
        ("https://two.example/", 2),
        ("https://three.example/", 3),
    ]
    assert niche.top_urls_for_phrase(phrase_id, "google", top_n=2) == [
        ("https://one.example/", 1),
        ("https://two.example/", 2),
    ]
    assert niche.top_urls_for_phrase(phrase_id, "yandex", top_n=10) == [
        ("https://yandex.example/", 1)
    ]


def test_real_project_search_system_mapping(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        conn = project.connection
        systems = [row[0] for row in conn.execute("SELECT DISTINCT SearchSystem FROM SprUrls")]
        assert systems == [2]  # the reference SERP snapshot is Google-only
        phrase_id = int(conn.execute("SELECT id_phrase FROM SprUrls LIMIT 1").fetchone()[0])
        niche = NicheAnalysis(project)
        google = niche.top_urls_for_phrase(phrase_id, "google", top_n=3)
        assert [position for _, position in google] == [1, 2, 3]
        assert niche.top_urls_for_phrase(phrase_id, "yandex", top_n=3) == []
        thematic = niche.top_thematic(min_occurrences=10, limit=5)
        assert len(thematic) == 5
        assert thematic[0] == ("https://play.google.com", 7272, 2765)
        assert all(mentions >= 10 for _, mentions, _ in thematic)
        assert thematic == sorted(thematic, key=lambda item: (-item[1], item[0]))
        # Positions/PositionColumnsSettings are empty in the reference project.
        assert PositionStore(project).columns() == []


def test_duplicate_column_settings_and_history(project: KapProject) -> None:
    store = PositionStore(project)
    store.add_column(
        PositionColumn(name="Y", url="https://target.example/", top=100, region_id=213)
    )
    phrase_id = _phrase_id(project, "crm for agency")
    conn = project.connection
    conn.execute(
        "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems) "
        "VALUES (?, 'Y', '2024-01-01', 5, 1)",
        (phrase_id,),
    )
    conn.execute(
        "INSERT INTO RelevantURL (PhraseId, NameIn, SearchSystems, URLID, Nps) "
        "VALUES (?, 'Y', 1, 7, 0)",
        (phrase_id,),
    )

    rowid = store.duplicate_column("Y", "Y copy")
    assert rowid > 0
    copy = {column.name: column for column in store.columns()}["Y copy"]
    assert (copy.url, copy.top, copy.region_id) == ("https://target.example/", 100, 213)
    assert store.history(phrase_id, "Y copy") == []
    assert conn.execute(
        "SELECT count(*) FROM RelevantURL WHERE NameIn = 'Y copy'"
    ).fetchone()[0] == 0

    store.duplicate_column("Y", "Y history", copy_history=True)
    assert [point.value for point in store.history(phrase_id, "Y history")] == [5]
    relevant = conn.execute(
        "SELECT URLID FROM RelevantURL WHERE NameIn = 'Y history'"
    ).fetchall()
    assert [int(row[0]) for row in relevant] == [7]

    with pytest.raises(KapError):
        store.duplicate_column("Y", "Y copy")
    with pytest.raises(KapError):
        store.duplicate_column("Y", "  ")
    with pytest.raises(KapError):
        store.duplicate_column("missing", "Z")


def test_history_matrix_rows_filters_and_bound(
    project: KapProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PositionStore(project)
    store.add_column(PositionColumn(name="2024-01-01"))
    store.add_column(PositionColumn(name="2024-02-01"))
    first = _phrase_id(project, "crm for agency")
    second = _phrase_id(project, "crm demo")
    conn = project.connection
    cursor = conn.execute(
        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
        "VALUES ('https://target.example/landing', 'target.example', '/landing', 'https')"
    )
    conn.execute(
        "UPDATE Phrases SET TargetURLId = ? WHERE Id = ?", (int(cursor.lastrowid), first)
    )
    for phrase_id, name, point_date, value in (
        (first, "2024-01-01", "2024-01-01", 5),
        (first, "2024-02-01", "2024-02-01", 3),
        (second, "2024-01-01", "2024-01-01", 9),
    ):
        conn.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems) "
            "VALUES (?, ?, ?, ?, 1)",
            (phrase_id, name, point_date, value),
        )

    rows = store.history_matrix()
    assert [row["phrase_id"] for row in rows] == [first, second]
    assert rows[0]["phrase"] == "crm for agency"
    assert rows[0]["target_url"] == "https://target.example/landing"
    assert rows[0]["values"] == {
        "2024-01-01": {"2024-01-01": 5},
        "2024-02-01": {"2024-02-01": 3},
    }
    assert rows[1]["target_url"] == ""
    assert rows[1]["values"] == {"2024-01-01": {"2024-01-01": 9}}

    assert [row["phrase_id"] for row in store.history_matrix(phrase_ids=[second])] == [second]
    assert store.history_matrix(phrase_ids=[]) == []
    only_february = store.history_matrix(column_names=["2024-02-01"])
    assert [row["values"] for row in only_february] == [{"2024-02-01": {"2024-02-01": 3}}]

    monkeypatch.setattr("keyassort.positions._HISTORY_MATRIX_LIMIT", 1)
    assert len(store.history_matrix()) == 1


def test_url_part_analysis_counts_and_validation(project: KapProject) -> None:
    store = PositionStore(project)
    store.add_column(PositionColumn(name="Y"))
    phrase_id = _phrase_id(project, "crm for agency")
    conn = project.connection
    url_ids: list[int] = []
    for url, host in (
        ("https://target.example/a?q=1", "target.example"),
        ("https://target.example/a?q=2", "target.example"),
        ("https://other.example/b", "other.example"),
    ):
        cursor = conn.execute(
            "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
            "VALUES (?, ?, '', 'https')",
            (url, host),
        )
        url_ids.append(int(cursor.lastrowid))
    for url_id in url_ids:
        conn.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, 'Y', '2024-01-01', 1, 1, ?)",
            (phrase_id, url_id),
        )

    assert store.url_part_analysis("Y") == [("target.example", 2), ("other.example", 1)]
    assert store.url_part_analysis("Y", "path") == [("/a", 2), ("/b", 1)]
    assert store.url_part_analysis("Y", "query") == [("q=1", 1), ("q=2", 1)]
    with pytest.raises(KapError):
        store.url_part_analysis("Y", "fragment")


def test_check_writes_oracle_position_rows(project: KapProject) -> None:
    """The oracle writes CPS_*, midnight, SearchSystems=2 and URLID=-1."""
    phrase = next(iter(project.phrases(limit=1)))
    store = PositionStore(project)
    store.add_column(
        PositionColumn(
            name="CPS_1",
            url="https://target.example",
            top=10,
            url_match_mode=0,
        )
    )

    class FakeCollector:
        def collect_serp(self, phrases, engine, top_n, **kwargs):  # type: ignore[no-untyped-def]
            return {
                text: ["https://other.example/a", "https://target.example/page"]
                for text in phrases
            }

    written = store.check(FakeCollector(), "CPS_1", [phrase.text], top_n=10)
    assert written == 1
    row = project.connection.execute(
        "SELECT PhraseId, NameIn, Date, Value, SearchSystems, URLID "
        "FROM Positions WHERE NameIn = 'CPS_1'"
    ).fetchone()
    assert row[0] == phrase.phrase_id
    assert row[1] == "CPS_1"
    assert row[2].endswith("00:00:00")
    assert row[3] == 2
    assert row[4] == 2
    assert row[5] != -1

    # The oracle also records the relevant page of the check: one row per
    # phrase/column/engine, URLID pointing at the matched page (oracle run
    # 2026-12-03 wrote URLID=-1 when the target was not found).
    relevant = project.connection.execute(
        "SELECT PhraseId, NameIn, SearchSystems, URLID, Nps FROM RelevantURL "
        "WHERE NameIn = 'CPS_1'"
    ).fetchall()
    assert len(relevant) == 1
    assert tuple(relevant[0]) == (phrase.phrase_id, "CPS_1", 2, row[5], 0)

    class EmptyCollector:
        def collect_serp(self, phrases, engine, top_n, **kwargs):  # type: ignore[no-untyped-def]
            return {text: ["https://other.example/a"] for text in phrases}

    store.check(EmptyCollector(), "CPS_1", [phrase.text], top_n=10)
    missing = project.connection.execute(
        "SELECT Value, URLID FROM Positions WHERE NameIn = 'CPS_1' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert tuple(missing) == (0, -1)
    # A repeated check does not duplicate the relevant-page row.
    assert project.connection.execute(
        "SELECT count(*) FROM RelevantURL WHERE NameIn = 'CPS_1'"
    ).fetchone()[0] == 1


def test_check_reports_progress_and_stops_on_cancel(project: KapProject) -> None:
    """RUN-07: progress covers all columns; cancel stops between columns."""
    phrases = list(project.phrases(limit=2))
    texts = [phrase.text for phrase in phrases]
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_P1", top=10))
    store.add_column(PositionColumn(name="CPS_P2", top=10))
    calls: list[list[str]] = []
    events: list[tuple[int, int]] = []
    state = {"stop": False}

    class Collector:
        def collect_serp(self, phrases, engine, top_n, progress=None, **kwargs):  # type: ignore[no-untyped-def]
            calls.append(list(phrases))
            for index, text in enumerate(phrases, start=1):
                if progress is not None:
                    progress(index, len(list(phrases)), text)
            return {text: [] for text in phrases}

    def report(done: int, total: int, _phrase: str) -> None:
        events.append((done, total))
        if done >= len(texts):
            state["stop"] = True

    written = store.check(
        Collector(),
        ["CPS_P1", "CPS_P2"],
        texts,
        progress=report,
        cancelled=lambda: state["stop"],
    )
    assert written == len(texts)
    assert calls == [texts]
    assert events == [
        (1, len(texts) * 2),
        (2, len(texts) * 2),
    ]


def test_check_cancel_does_not_zero_uncollected_phrases(
    project: KapProject,
) -> None:
    """RUN-07: partial cancel keeps old ranks for phrases not yet collected."""
    phrases = list(project.phrases(limit=2))
    texts = [phrase.text for phrase in phrases]
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_P3", top=10))
    now = datetime(2026, 12, 7, 12, 0)
    project.connection.executemany(
        "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
        "VALUES (?, 'CPS_P3', ?, 7, 2, -1)",
        [(phrase.phrase_id, now.strftime("%Y-%m-%d %H:%M:%S")) for phrase in phrases],
    )
    project.connection.commit()

    state = {"stop": False}

    class PartialCollector:
        def collect_serp(self, phrases, engine, top_n, progress=None, **kwargs):  # type: ignore[no-untyped-def]
            first = list(phrases)[:1]
            if progress is not None:
                progress(1, 2, first[0])
            state["stop"] = True
            return {first[0]: []}

    written = store.check(
        PartialCollector(),
        "CPS_P3",
        texts,
        now=now,
        cancelled=lambda: state["stop"],
    )
    assert written == 1
    values = [
        int(row[0])
        for row in project.connection.execute(
            "SELECT Value FROM Positions WHERE NameIn = 'CPS_P3' ORDER BY PhraseId"
        )
    ]
    assert values == [0, 7]


def test_check_uses_column_settings_and_writes_missing_phrases(
    project: KapProject,
) -> None:
    """Per-column DataCollectionSettings drive the check; misses still get a row.

    RE: ``ColumnPosition.Settings`` carries region/domain/TOP/device and the
    vendor writes one ``Positions`` row per checked phrase.
    """
    phrase = next(iter(project.phrases(limit=1)))
    store = PositionStore(project)
    store.add_column(
        PositionColumn(
            name="CPS_2",
            url="https://target.example",
            top=7,
            google_domain=".com",
            region_id=213,
            language="-",
            device=1,
            url_match_mode=0,
        )
    )
    seen: dict[str, object] = {}

    class Recorder:
        def collect_serp(self, phrases, engine, top_n, **kwargs):  # type: ignore[no-untyped-def]
            seen.update({"phrases": list(phrases), "engine": engine, "top_n": top_n, **kwargs})
            return {}

    written = store.check(Recorder(), "CPS_2", [phrase.text, "not in project"])
    assert written == 1
    assert seen["top_n"] == 7
    assert seen["region"] == 213
    assert seen["domain"] == "com"
    assert seen["language"] is None
    assert seen["device"] == "tablet"
    row = project.connection.execute(
        "SELECT PhraseId, Value, SearchSystems, URLID FROM Positions "
        "WHERE NameIn = 'CPS_2'"
    ).fetchone()
    assert tuple(row) == (phrase.phrase_id, 0, 2, -1)


def test_report_matches_oracle_export(tmp_path: Path) -> None:
    """The vendor's «Позиций (*.xlsx)» export is reproduced cell-for-cell.

    Fixture: ``pos-oracle.kap`` with 16 ``CPS_1`` rows produced by the
    KeyAssort 3.2.5 position check; ``oracle-cps1-report.xlsx`` is the file the
    vendor exported from that project (File -> Экспорт -> Позиций).
    """
    openpyxl = pytest.importorskip("openpyxl")
    fixture = Path(__file__).parent / "fixtures" / "positions"
    with KapProject(fixture / "pos-oracle.kap") as project:
        output = tmp_path / "report.xlsx"
        assert PositionStore(project).report(output, ["CPS_1"]) == 16

    def rows(path: Path) -> list[tuple[object, ...]]:
        workbook = openpyxl.load_workbook(path, data_only=True)
        sheet = workbook["История позиций"]
        return [tuple(row) for row in sheet.iter_rows(values_only=True)]

    assert rows(output) == rows(fixture / "oracle-cps1-report.xlsx")


def _xlsx_rows(path: Path, sheet: str) -> list[tuple[object, ...]]:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        return [tuple(cell.value for cell in row) for row in workbook[sheet].iter_rows()]
    finally:
        workbook.close()


def _set_first_day(project: KapProject, values: dict[int, int], column: str = "CPS_1") -> None:
    for phrase_id, value in values.items():
        project.connection.execute(
            "UPDATE Positions SET Value = ? WHERE PhraseId = ? AND NameIn = ? "
            "AND substr(Date, 1, 10) = '2026-12-03'",
            (value, phrase_id, column),
        )


def _second_day_rows(project: KapProject, values: dict[int, int], column: str = "CPS_1") -> None:
    for phrase_id, value in values.items():
        project.connection.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, ?, '2026-12-02 00:00:00', ?, 2, -1)",
            (phrase_id, column, value),
        )


def test_site_report_keeps_formula_phrases_as_text(tmp_path: Path) -> None:
    """EXP-07: a phrase like =1+1 must not become an executable formula."""
    openpyxl = pytest.importorskip("openpyxl")
    fixture = Path(__file__).parent / "fixtures" / "positions" / "pos-oracle.kap"
    project_path = tmp_path / "formula.kap"
    shutil.copy2(fixture, project_path)
    with KapProject(project_path) as project:
        parent = int(
            project.connection.execute(
                "SELECT parentID FROM ResTable WHERE isGroup = 0 LIMIT 1"
            ).fetchone()[0]
        )
        row_id = project.add_phrase(parent, "=1+1")
        phrase_id = int(
            project.connection.execute(
                "SELECT PhraseID FROM ResTable WHERE id = ?", (row_id,)
            ).fetchone()[0]
        )
        project.connection.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (?, 'CPS_1', '2026-12-03 00:00:00', 5, 2, -1)",
            (phrase_id,),
        )
        project.connection.commit()
        output = tmp_path / "formula.xlsx"
        PositionStore(project).site_report(output, ["CPS_1"])
    workbook = openpyxl.load_workbook(output, data_only=False)
    try:
        sheet = workbook["G()"]
        cells = {
            str(cell.value): cell
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        }
        assert "'=1+1" in cells
        assert cells["'=1+1"].data_type == "s"
        assert "=1+1" not in cells
    finally:
        workbook.close()


def test_site_report_matches_oracle_file_menu_exports(tmp_path: Path) -> None:
    """The File-menu «Позиций (*.xlsx)» workbook is reproduced cell-for-cell.

    Two artifacts captured from KeyAssort 3.2.5 on the same ``pos-oracle.kap``
    project: ``oracle-file-menu-export.xlsx`` (16 zero positions, one date)
    and ``oracle-file-menu-export-2dates.xlsx`` (the 03.12 values plus four
    02.12 rows: 0, 7, 25 and 55).  The sheet is named after the column engine
    (``G()``), the first eight rows are summary statistics and the data rows
    are right-pane ``ResTable`` leaves in tree order.
    """
    openpyxl = pytest.importorskip("openpyxl")
    fixture = Path(__file__).parent / "fixtures" / "positions"

    def values(path: Path, sheet: str) -> list[tuple[object, ...]]:
        workbook = openpyxl.load_workbook(path, data_only=True)
        try:
            return [tuple(cell.value for cell in row) for row in workbook[sheet].iter_rows()]
        finally:
            workbook.close()

    # 1. The all-zero capture: every position renders '-' and Выпал = 100%.
    zero_kap = tmp_path / "zero.kap"
    shutil.copy2(fixture / "pos-oracle.kap", zero_kap)
    with KapProject(zero_kap) as project:
        zero_out = tmp_path / "zero.xlsx"
        assert PositionStore(project).site_report(zero_out, ["CPS_1"]) == 16
    workbook = openpyxl.load_workbook(zero_out)
    try:
        assert workbook.sheetnames == ["G()"]
    finally:
        workbook.close()
    assert values(zero_out, "G()") == values(
        fixture / "oracle-file-menu-export.xlsx", "G()"
    )

    # 2. The two-date capture: 03.12 values in the project, plus four 02.12
    # rows (0, 7, 25, 55).  101 stays 101 (outside TOP), 0 renders '-'.
    two_kap = tmp_path / "two.kap"
    shutil.copy2(fixture / "pos-oracle.kap", two_kap)
    first_day = {
        3916: 6,
        3917: 10,
        3918: 20,
        3919: 21,
        3920: 11,
        3921: 1,
        3922: 100,
        3923: 51,
        3924: 30,
        3925: 2,
        3926: 50,
        3927: 15,
        3928: 3,
        3929: 5,
        3930: 101,
        3931: 31,
    }
    second_day = {3921: 0, 3925: 7, 3928: 25, 3929: 55}
    with KapProject(two_kap) as project:
        connection = project.connection
        for phrase_id, value in first_day.items():
            connection.execute(
                "UPDATE Positions SET Value = ? WHERE PhraseId = ? AND NameIn = 'CPS_1' "
                "AND substr(Date, 1, 10) = '2026-12-03'",
                (value, phrase_id),
            )
        for phrase_id, value in second_day.items():
            connection.execute(
                "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
                "VALUES (?, 'CPS_1', '2026-12-02 00:00:00', ?, 2, -1)",
                (phrase_id, value),
            )
        two_out = tmp_path / "two.xlsx"
        assert PositionStore(project).site_report(two_out, ["CPS_1"]) == 16
    assert values(two_out, "G()") == values(
        fixture / "oracle-file-menu-export-2dates.xlsx", "G()"
    )


def test_site_report_matches_oracle_top_rounding(tmp_path: Path) -> None:
    """Positions 1..16 pin the strict TOP bound and banker's rounding.

    ``oracle-file-menu-export-1to16.xlsx``: TOP5 = 25% (1..4 of 16, 5
    excluded), TOP10 = 56% (9/16 = 56.25 rounds to even), average = 8
    (8.5 rounds to even).
    """
    fixture = Path(__file__).parent / "fixtures" / "positions"
    kap_path = tmp_path / "top.kap"
    shutil.copy2(fixture / "pos-oracle.kap", kap_path)
    first_day = {
        3931: 12,
        3922: 15,
        3921: 1,
        3923: 14,
        3929: 4,
        3917: 6,
        3916: 5,
        3918: 9,
        3920: 7,
        3928: 3,
        3925: 2,
        3927: 8,
        3924: 11,
        3926: 13,
        3930: 16,
        3919: 10,
    }
    with KapProject(kap_path) as project:
        _set_first_day(project, first_day)
        _second_day_rows(project, {3921: 0, 3925: 7, 3928: 25, 3929: 55})
        output = tmp_path / "top.xlsx"
        assert PositionStore(project).site_report(output, ["CPS_1"]) == 16
    assert _xlsx_rows(output, "G()") == _xlsx_rows(
        fixture / "oracle-file-menu-export-1to16.xlsx", "G()"
    )


def test_site_report_matches_oracle_two_columns(tmp_path: Path) -> None:
    """Two Google columns produce sheets ``G()`` and ``G() 1``.

    ``oracle-file-menu-export-two-columns.xlsx`` is the same project after a
    second Google column with positions 51..66; the first sheet keeps the
    ``1..16`` values and the second is a fresh single-date sheet.
    """
    fixture = Path(__file__).parent / "fixtures" / "positions"
    kap_path = tmp_path / "columns.kap"
    shutil.copy2(fixture / "pos-oracle.kap", kap_path)
    first_day = {
        3931: 12,
        3922: 15,
        3921: 1,
        3923: 14,
        3929: 4,
        3917: 6,
        3916: 5,
        3918: 9,
        3920: 7,
        3928: 3,
        3925: 2,
        3927: 8,
        3924: 11,
        3926: 13,
        3930: 16,
        3919: 10,
    }
    second_column = {phrase_id: 50 + value for phrase_id, value in first_day.items()}
    with KapProject(kap_path) as project:
        _set_first_day(project, first_day)
        _second_day_rows(project, {3921: 0, 3925: 7, 3928: 25, 3929: 55})
        PositionStore(project).add_column(
            PositionColumn(name="CPS_2", top=10), engine="google"
        )
        for row in project.connection.execute(
            "SELECT PhraseId FROM Positions WHERE NameIn = 'CPS_1' "
            "AND substr(Date, 1, 10) = '2026-12-03'"
        ):
            project.connection.execute(
                "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
                "VALUES (?, 'CPS_2', '2026-12-03 00:00:00', ?, 2, -1)",
                (int(row[0]), second_column[int(row[0])]),
            )
        output = tmp_path / "columns.xlsx"
        assert PositionStore(project).site_report(output) == 32
    oracle = fixture / "oracle-file-menu-export-two-columns.xlsx"
    assert _xlsx_rows(output, "G()") == _xlsx_rows(oracle, "G()")
    assert _xlsx_rows(output, "G() 1") == _xlsx_rows(oracle, "G() 1")


def test_site_report_writes_found_url_per_profile(tmp_path: Path) -> None:
    """The cell after each rank is this column's found URL, not the target.

    Video 3.1.0, 07:40-07:52 shows a URL pair for every date and different
    URLs on the Google and Yandex sheets.  ``Positions.URLID`` is per column,
    so the same phrase keeps two independent pages.
    """
    openpyxl = pytest.importorskip("openpyxl")
    fixture = Path(__file__).parent / "fixtures" / "positions"
    kap_path = tmp_path / "urls.kap"
    shutil.copy2(fixture / "pos-oracle.kap", kap_path)
    first_day = {
        3931: 12,
        3922: 15,
        3921: 1,
        3923: 14,
        3929: 4,
        3917: 6,
        3916: 5,
        3918: 9,
        3920: 7,
        3928: 3,
        3925: 2,
        3927: 8,
        3924: 11,
        3926: 13,
        3930: 16,
        3919: 10,
    }
    google_url = "https://google.example/movers"
    yandex_url = "https://yandex.example/movers"
    with KapProject(kap_path) as project:
        _set_first_day(project, first_day)
        connection = project.connection
        ids = {}
        for engine, url in (("google", google_url), ("yandex", yandex_url)):
            cursor = connection.execute(
                "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
                (url, url.split("/")[2], "/movers", "https"),
            )
            ids[engine] = int(cursor.lastrowid)
        connection.execute(
            "UPDATE Positions SET URLID = ? WHERE PhraseId = 3921 "
            "AND NameIn = 'CPS_1' AND substr(Date, 1, 10) = '2026-12-03'",
            (ids["google"],),
        )
        PositionStore(project).add_column(
            PositionColumn(name="CPS_Y", top=10), engine="yandex"
        )
        connection.execute(
            "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
            "VALUES (3921, 'CPS_Y', '2026-12-03 00:00:00', 6, 1, ?)",
            (ids["yandex"],),
        )
        output = tmp_path / "urls.xlsx"
        assert PositionStore(project).site_report(output) == 17

    workbook = openpyxl.load_workbook(output)

    def url_by_value(sheet: str, value: int) -> object:
        worksheet = workbook[sheet]
        for row in range(10, worksheet.max_row + 1):
            for column in range(11, worksheet.max_column + 1, 2):
                if worksheet.cell(row=row, column=column).value == value:
                    return worksheet.cell(row=row, column=column + 1).value
        raise AssertionError(f"position {value} not found on {sheet}")

    assert url_by_value("G()", 1) == google_url
    assert url_by_value("Y()", 6) == yandex_url


def test_site_report_sheet_names_follow_engine(tmp_path: Path) -> None:
    """Sheet names are engine-derived: G(), the second Google G() 1, then Y()."""
    openpyxl = pytest.importorskip("openpyxl")
    fixture = Path(__file__).parent / "fixtures" / "positions"
    kap_path = tmp_path / "names.kap"
    shutil.copy2(fixture / "pos-oracle.kap", kap_path)
    with KapProject(kap_path) as project:
        connection = project.connection
        for name, param, position in (("CPS_2", "G()", 16), ("CPS_Y", "Y()", 17)):
            connection.execute(
                "INSERT INTO PositionColumnsSettings (NameIn, URL, TOP) VALUES (?, '', 10)",
                (name,),
            )
            connection.execute(
                "INSERT INTO ColumnsSettings (ParamName, ParamType, NameIn, ParamNameNew, "
                "GrOper, prImp, WSType, Position, Visible, ColumnType) "
                "VALUES (?, 'числовое', ?, ?, '', 1, '', ?, 1, 3)",
                (param, name, param, position),
            )
        output = tmp_path / "names.xlsx"
        # CPS_1 has the 16 captured zero rows; the other two columns are empty.
        assert PositionStore(project).site_report(output) == 16
    workbook = openpyxl.load_workbook(output)
    try:
        assert workbook.sheetnames == ["G()", "G() 1", "Y()"]
    finally:
        workbook.close()


def test_site_report_skips_left_pane_history(project: KapProject, tmp_path: Path) -> None:
    """Only right-pane ResTable leaves are exported (POS-14)."""
    openpyxl = pytest.importorskip("openpyxl")
    source = _vendor_xlsx(
        tmp_path / "left.xlsx",
        ["Ключевое слово", "01.01.2024"],
        [["cluster phrase one", 7]],
    )
    store = PositionStore(project)
    assert store.import_history(source, search_system=2) == 1
    output = tmp_path / "left-site.xlsx"
    assert store.site_report(output, ["CPS_1"]) == 0
    workbook = openpyxl.load_workbook(output)
    try:
        sheet = workbook["G()"]
        assert sheet.max_row == 9  # eight summary rows plus the header
    finally:
        workbook.close()


# ---------------------------------------------------------------------------
# spec positions: prune preview, dedup, import contract, column registry
# ---------------------------------------------------------------------------


def _registry_tables(project: KapProject) -> None:
    """Create the vendor column registry tables missing from the fixture."""
    conn = project.connection
    conn.execute(
        "CREATE TABLE ColumnsSettings (ParamName TEXT DEFAULT '' NOT NULL, "
        "ParamType TEXT DEFAULT '' NOT NULL, NameIn TEXT DEFAULT '' NOT NULL, "
        "ParamNameNew TEXT DEFAULT '' NOT NULL, GrOper TEXT DEFAULT '' NOT NULL, "
        "prImp INTEGER DEFAULT 0 NOT NULL, WSType TEXT DEFAULT '' NOT NULL, "
        "Position INTEGER DEFAULT 0 NOT NULL, Visible INTEGER DEFAULT 1 NOT NULL, "
        "ColumnType INTEGER DEFAULT 0 NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE ColumnsSettingsByTabs (IdTab INTEGER DEFAULT 0 NOT NULL, "
        "NameIn TEXT DEFAULT '' NOT NULL, Visible INTEGER DEFAULT 1 NOT NULL, "
        "Position INTEGER DEFAULT 0 NOT NULL, AdvancedColumnMode INTEGER DEFAULT 0 NOT NULL)"
    )


def test_prune_history_strict_cutoff_preview_and_backup(project: KapProject) -> None:
    """Дата удаления — строгое `<`: строки за день среза остаются."""
    phrase = next(iter(project.phrases(limit=1)))
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_P", top=10))
    store.record(phrase.phrase_id, "CPS_P", 1, when=date(2024, 1, 1))
    store.record(phrase.phrase_id, "CPS_P", 2, when=date(2024, 1, 2))
    store.record(phrase.phrase_id, "CPS_P", 3, when=date(2024, 1, 3))

    # предпросмотр: счётчик до удаления, ничего не меняет
    assert store.count_history(date(2024, 1, 2)) == 1
    assert project.connection.execute("SELECT count(*) FROM Positions").fetchone()[0] == 3

    assert store.prune_history(date(2024, 1, 2)) == 1
    left = {
        str(row[0])[:10]
        for row in project.connection.execute("SELECT Date FROM Positions")
    }
    assert left == {"2024-01-02", "2024-01-03"}
    # .bak — внутренняя защита, не замена подтверждению
    assert list(project.path.parent.glob(project.path.name + ".bak-*"))


def test_check_same_day_dedup_keeps_one_row(project: KapProject) -> None:
    """Повтор проверки в ту же дату обновляет строку, а не дублирует."""
    phrase = next(iter(project.phrases(limit=1)))
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_D", url="https://target.example", top=10))

    class Collector:
        def collect_serp(self, phrases, engine, top_n, **kwargs):  # type: ignore[no-untyped-def]
            return {text: ["https://target.example/page"] for text in phrases}

    assert store.check(Collector(), "CPS_D", [phrase.text]) == 1
    assert store.check(Collector(), "CPS_D", [phrase.text]) == 1
    rows = project.connection.execute(
        "SELECT Date, Value FROM Positions WHERE NameIn = 'CPS_D'"
    ).fetchall()
    assert len(rows) == 1
    assert str(rows[0][0])[:10] == date.today().isoformat()


def test_check_provider_error_writes_nothing(project: KapProject) -> None:
    """RUN-05: провайдер упал — ни нулей, ни новых RelevantURL, история цела."""
    from keyassort.collect import CollectError

    phrase = next(iter(project.phrases(limit=1)))
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_E", url="https://target.example", top=10))
    connection = project.connection
    connection.execute(
        "INSERT INTO Positions (PhraseId, NameIn, Date, Value, SearchSystems, URLID) "
        "VALUES (?, 'CPS_E', '2026-11-01 00:00:00', 7, 2, -1)",
        (int(phrase.phrase_id),),
    )
    connection.commit()

    class Failing:
        def collect_serp(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            raise CollectError("XMLRiver error 100: bad key")

    with pytest.raises(CollectError):
        store.check(Failing(), "CPS_E", [phrase.text])
    rows = connection.execute(
        "SELECT Date, Value FROM Positions WHERE NameIn = 'CPS_E'"
    ).fetchall()
    # Ошибка — до транзакции: старый ранг остался, ошибочный 0 не записан.
    assert [(str(row[0])[:10], int(row[1])) for row in rows] == [("2026-11-01", 7)]
    relevant = connection.execute(
        "SELECT count(*) FROM RelevantURL WHERE NameIn = 'CPS_E'"
    ).fetchone()[0]
    assert relevant == 0


def test_import_positions_writes_only_positions(
    project: KapProject, tmp_path: Path
) -> None:
    """Импорт пишет Positions (URLID NULL, дата YYYY-MM-DD), не URL-таблицы."""
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_I", top=10))
    conn = project.connection
    urls_before = conn.execute("SELECT count(*) FROM UrlsAll").fetchone()[0]
    serp_before = conn.execute("SELECT count(*) FROM SprUrls").fetchone()[0]

    source = tmp_path / "history.csv"
    source.write_text(
        "Ключевое слово;05.06.2024\nнов купить слона;4\n", encoding="utf-8"
    )
    assert import_positions(project, source, column_name="CPS_I") == 1

    assert conn.execute("SELECT count(*) FROM UrlsAll").fetchone()[0] == urls_before
    assert conn.execute("SELECT count(*) FROM SprUrls").fetchone()[0] == serp_before
    relevant = (
        conn.execute("SELECT count(*) FROM RelevantURL").fetchone()[0]
        if db.table_exists(conn, "RelevantURL")
        else 0
    )
    assert relevant == 0
    row = conn.execute(
        "SELECT Date, URLID, SearchSystems FROM Positions WHERE NameIn = 'CPS_I'"
    ).fetchone()
    assert row[0] == "2024-06-05"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(row[0]))
    assert row[1] is None
    # нет регистрации G()/Y() в фикстуре → дефолт оракула — Yandex (1)
    assert int(row[2]) == 1
    target = conn.execute(
        "SELECT TargetURLId FROM Phrases WHERE Phrase = ?",
        (encrypt("нов купить слона"),),
    ).fetchone()
    assert int(target[0]) == -1


def test_import_positions_unknown_column_writes_nothing(
    project: KapProject, tmp_path: Path
) -> None:
    """Неизвестный NameIn → FormatError, таблицы не создаются и не меняются."""
    source = tmp_path / "history.csv"
    source.write_text("Ключевое слово;05.06.2024\nфраза;4\n", encoding="utf-8")
    with pytest.raises(FormatError):
        import_positions(project, source, column_name="CPS_UNKNOWN")
    conn = project.connection
    assert not db.table_exists(conn, "Positions")
    assert not db.table_exists(conn, "PositionColumnsSettings")


def test_add_column_registers_columns_settings(project: KapProject) -> None:
    """Новый столбец виден в реестре: ColumnsSettings + ColumnsSettingsByTabs."""
    _registry_tables(project)
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_REG", top=10))
    row = project.connection.execute(
        "SELECT ParamName, ColumnType, Position FROM ColumnsSettings "
        "WHERE NameIn = 'CPS_REG'"
    ).fetchone()
    assert tuple(row) == ("G()", 3, 1)
    tab_ids = [
        int(item[0])
        for item in project.connection.execute("SELECT id FROM Tabs ORDER BY id")
    ]
    bound = [
        int(item[0])
        for item in project.connection.execute(
            "SELECT IdTab FROM ColumnsSettingsByTabs WHERE NameIn = 'CPS_REG' ORDER BY IdTab"
        )
    ]
    assert bound == tab_ids

    store.add_column(PositionColumn(name="CPS_REG_Y", top=10), engine="yandex")
    yandex = project.connection.execute(
        "SELECT ParamName, Position FROM ColumnsSettings WHERE NameIn = 'CPS_REG_Y'"
    ).fetchone()
    assert tuple(yandex) == ("Y()", 2)


def test_check_engine_comes_from_parsing_type(project: KapProject) -> None:
    """Движок проверки — ParsingType столбца, без выбора в диалоге."""
    phrase = next(iter(project.phrases(limit=1)))
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_GOOGLE", top=10))
    store.add_column(PositionColumn(name="CPS_YANDEX", top=10), engine="yandex")

    class Recorder:
        def __init__(self) -> None:
            self.engines: list[str] = []
            self.delayed: list[bool] = []

        def collect_serp(self, phrases, engine, top_n, **kwargs):  # type: ignore[no-untyped-def]
            self.engines.append(engine)
            self.delayed.append(bool(kwargs.get("delayed")))
            return {}

    collector = Recorder()
    store.check(collector, ["CPS_GOOGLE", "CPS_YANDEX"], [phrase.text])
    assert collector.engines == ["google", "yandex"]
    assert collector.delayed == [False, False]
    # ParsingServicesEnum оракула: YandexXML=2, а не Google (spec-опечатка)
    store.update_column("CPS_YANDEX", parsing_type=2)
    collector.engines.clear()
    collector.delayed.clear()
    store.check(collector, "CPS_YANDEX", [phrase.text])
    assert collector.engines == ["yandex"]
    assert collector.delayed == [True]


def test_target_url_subdomain_matching() -> None:
    """CFG-06: subdomains match only when the option is on; hosts stay exact."""
    assert PositionStore._url_matches(
        "https://shop.example.com/page", "https://example.com", 0, True
    )
    assert not PositionStore._url_matches(
        "https://shop.example.com/page", "https://example.com", 0, False
    )
    assert not PositionStore._url_matches(
        "https://notexample.com/page", "https://example.com", 0, True
    )
    assert not PositionStore._url_matches(
        "https://example.com.evil.test/", "https://example.com", 0, True
    )
    assert PositionStore._url_matches(
        "https://example.com/other/", "https://example.com", 1, False
    )
    assert not PositionStore._url_matches(
        "https://example.com/other/", "https://example.com", 2, False
    )
