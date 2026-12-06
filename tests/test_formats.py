"""Tests for :mod:`keyassort.formats`.

The vendor samples in ``docs/audit/sources/samples`` are the schema oracle for
the three-sheet Excel export and the position-history import.  Everything else
runs against the synthetic ``.kap`` project from ``_kap_fixture.py``.
"""

from __future__ import annotations

import csv
import gzip
import io
import re
import sqlite3
import sys
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import openpyxl
import pytest

from keyassort.crypto import decrypt, encrypt
from keyassort.db import transaction
from keyassort.formats import (
    STRUCTURE_FOOTER,
    TOP_THEMATIC_MIN,
    FormatError,
    export_positions,
    export_serp_csv,
    export_three_sheet,
    export_top_urls,
    import_kc4,
    import_positions,
    import_structure_txt,
    inspect_positions,
    merge_projects,
    read_kc4,
    write_kc_xml,
)
from keyassort.kap import KapProject
from keyassort.positions import PositionColumn, PositionStore
from _kap_fixture import build_project

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "audit" / "sources" / "samples"


def _add_serp(project: KapProject, phrase_ids: list[int], urls: list[str], engine: int = 2) -> None:
    conn = project.connection
    with transaction(conn):
        url_ids: dict[str, int] = {}
        for url in urls:
            row = conn.execute("SELECT id FROM UrlsAll WHERE url = ? LIMIT 1", (url,)).fetchone()
            if row is not None:
                url_ids[url] = int(row[0])
                continue
            parts = urlsplit(url)
            cursor = conn.execute(
                "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
                (url, parts.netloc, parts.path, parts.scheme),
            )
            url_ids[url] = int(cursor.lastrowid or 0)
        for phrase_id in phrase_ids:
            for position, url in enumerate(urls, start=1):
                conn.execute(
                    "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, prNewRes, "
                    "Disabled, SearchSystem) VALUES (?, ?, ?, 0, 0, 0, 0, ?)",
                    (phrase_id, position, url_ids[url], engine),
                )


def _group_id(project: KapProject, name: str) -> int:
    for group in project.groups():
        if group.name == name:
            return int(group.id)
    raise AssertionError(f"group {name!r} not found")


def _workbook(path: Path) -> openpyxl.Workbook:
    return openpyxl.load_workbook(path)


# ---------------------------------------------------------------------------
# three-sheet export
# ---------------------------------------------------------------------------


def test_three_sheet_matches_vendor_schema(project, tmp_path):
    target = tmp_path / "export.xlsx"
    count = export_three_sheet(project, target)
    assert count == 17

    workbook = _workbook(target)
    sample = _workbook(SAMPLES / "export.xlsx")
    assert workbook.sheetnames == sample.sheetnames
    for name in sample.sheetnames:
        ours = [cell.value for cell in workbook[name][1]]
        theirs = [cell.value for cell in sample[name][1]]
        assert ours == theirs, name

    sheet1 = workbook["Ключевые фразы"]
    first = [sheet1.cell(2, column).value for column in range(1, 8)]
    assert first[0] == 1
    assert first[2] == "АНГЛИЙСКИЙ/agency"
    assert first[3] == 12
    assert sheet1.cell(sheet1.max_row, 1).value == 3
    assert sheet1.auto_filter.ref == "A1:G1"

    sheet2 = workbook["Структура"]
    rows = {
        (sheet2.cell(row, 1).value, sheet2.cell(row, 2).value)
        for row in range(2, sheet2.max_row + 1)
    }
    assert ("АНГЛИЙСКИЙ", "3/14") in rows
    assert ("РУССКИЙ", "1/3") in rows
    assert ("agency", "12") in rows
    assert ("crm", "2") in rows
    assert sheet2.cell(sheet2.max_row, 1).value == STRUCTURE_FOOTER

    # Group aggregates use ParValueImp.P_N1: 6*100..105 + 6*50 + 2*20 = 955.
    for row in range(2, sheet2.max_row + 1):
        if sheet2.cell(row, 1).value == "АНГЛИЙСКИЙ":
            assert sheet2.cell(row, 4).value == 955
            break
    else:  # pragma: no cover - assertion helper
        raise AssertionError("top-level group row missing")


def test_three_sheet_group_urls_and_top_thematic_threshold(project, tmp_path):
    phrases = project.phrases(limit=0)
    ids = [phrase.phrase_id for phrase in phrases]
    assert len(ids) >= 17

    shared = "https://shared.example.com/page"
    _add_serp(project, ids[:10], [shared])
    _add_serp(project, ids[10:17], ["https://nine.example.com/page"])

    target = tmp_path / "export.xlsx"
    export_three_sheet(project, target)
    workbook = _workbook(target)

    sheet3 = workbook["ТОП тематики"]
    domains = {
        sheet3.cell(row, 2).value: sheet3.cell(row, 3).value
        for row in range(2, sheet3.max_row + 1)
    }
    assert domains == {"https://shared.example.com": 10}
    assert TOP_THEMATIC_MIN == 10

    sheet2 = workbook["Структура"]
    agency_row = next(
        row
        for row in range(2, sheet2.max_row + 1)
        if sheet2.cell(row, 1).value == "agency" and sheet2.cell(row, 2).value == "12"
    )
    assert sheet2.cell(agency_row, 6).value == shared


def test_three_sheet_marked_only(project, tmp_path):
    marked = project.phrases(limit=0)[:2]
    with transaction(project.connection):
        for phrase in marked:
            project.connection.execute(
                "UPDATE Phrases SET Marker = 1 WHERE Id = ?", (phrase.phrase_id,)
            )

    target = tmp_path / "marked.xlsx"
    assert export_three_sheet(project, target, marked_only=True) == 2
    sheet1 = _workbook(target)["Ключевые фразы"]
    assert sheet1.max_row == 3
    assert {sheet1.cell(row, 2).value for row in (2, 3)} == {
        phrase.text for phrase in marked
    }

    # Default export still writes every phrase.
    assert export_three_sheet(project, tmp_path / "all.xlsx") == 17


def test_three_sheet_honours_param_type_override(project, tmp_path):
    conn = project.connection
    with transaction(conn):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ColumnsSettings "
            "(NameIn TEXT, ParamType TEXT, ParamName TEXT)"
        )
        conn.executemany(
            "INSERT INTO ColumnsSettings (NameIn, ParamType, ParamName) VALUES (?, ?, ?)",
            [("P_N1", "строковое", "_WS"), ("P_N2", "числовое", "(WS)")],
        )

    target = tmp_path / "typed.xlsx"
    export_three_sheet(project, target)
    sheet1 = _workbook(target)["Ключевые фразы"]
    # «_WS» = P_N1: override to string writes text, not a number.
    assert sheet1.cell(2, 6).value == "100"
    assert sheet1.cell(2, 6).data_type == "s"
    # «(WS)» = P_N2: numeric override keeps a numeric cell.
    assert sheet1.cell(2, 5).value == 0
    assert sheet1.cell(2, 5).data_type == "n"

    with transaction(conn):
        conn.execute(
            "UPDATE ColumnsSettings SET ParamType = 'числовое' WHERE NameIn = 'P_N1'"
        )
    numeric = tmp_path / "numeric.xlsx"
    export_three_sheet(project, numeric)
    cell = _workbook(numeric)["Ключевые фразы"].cell(2, 6)
    assert cell.value == 100
    assert cell.data_type == "n"


def test_export_top_urls_writes_phrase_positions(project, tmp_path):
    agency = _group_id(project, "agency")
    phrases = project.phrases(group_id=agency, limit=0)
    first, second = phrases[0], phrases[1]
    _add_serp(project, [first.phrase_id], ["https://top.example/a", "https://top.example/b"])
    _add_serp(project, [second.phrase_id], ["https://top.example/a"])

    target = tmp_path / "top.xlsx"
    assert export_top_urls(project, target, group_id=agency) == 3
    worksheet = _workbook(target)["ТОП по группе"]
    assert [cell.value for cell in worksheet[1]] == [
        "URL",
        "Кол-во фраз",
        "Фраза",
        "Позиция",
    ]
    data = {
        (worksheet.cell(row, 1).value, worksheet.cell(row, 3).value): (
            worksheet.cell(row, 2).value,
            worksheet.cell(row, 4).value,
        )
        for row in range(2, worksheet.max_row + 1)
    }
    assert data[("https://top.example/a", first.text)] == (2, 1)
    assert data[("https://top.example/a", second.text)] == (2, 1)
    assert data[("https://top.example/b", first.text)] == (1, 2)

    # top_n is the SERP depth, not the number of URLs.
    assert export_top_urls(project, tmp_path / "top1.xlsx", group_id=agency, top_n=1) == 2


# ---------------------------------------------------------------------------
# phrase list TXT (IO-03/IO-12)
# ---------------------------------------------------------------------------


def test_read_phrases_txt_is_line_based_and_detects_cp1251(tmp_path):
    from keyassort.importer import read_phrases

    source = tmp_path / "phrases.txt"
    source.write_text("купить слона, дешево\nслон цена\n\n", encoding="utf-8")
    assert read_phrases(source) == ["купить слона, дешево", "слон цена"]

    legacy = tmp_path / "legacy.txt"
    legacy.write_bytes("слон цена\nкупить слона\n".encode("cp1251"))
    assert read_phrases(legacy) == ["слон цена", "купить слона"]

    # An explicit csv format still uses the CSV reader, which splits the comma.
    assert read_phrases(source, fmt="csv") == ["купить слона", "слон цена"]


# ---------------------------------------------------------------------------
# structure txt
# ---------------------------------------------------------------------------


def test_import_structure_txt_builds_tree(project, tmp_path):
    source = tmp_path / "structure.txt"
    source.write_text(
        "Финансы\n"
        "\tКредиты\n"
        "\t\tКредит для ИП\n"
        "\t\tКредит наличными\n"
        "\tЛизинг\n"
        "Разное\n",
        encoding="utf-8",
    )
    created = import_structure_txt(project, source)
    assert created == 6

    roots = {group.name: group for group in project.tree()}
    assert "Финансы" in roots and "Разное" in roots
    credits = next(child for child in roots["Финансы"].children if child.name == "Кредиты")
    assert {child.name for child in credits.children} == {"Кредит для ИП", "Кредит наличными"}
    assert credits.children[0].path == "Финансы / Кредиты / Кредит для ИП"


def test_import_structure_txt_clamps_depth_jumps_and_accepts_parent(project, tmp_path):
    source = tmp_path / "structure.txt"
    source.write_text("A\n\t\t\tB\n\tC\n", encoding="utf-8")
    parent = _group_id(project, "agency")
    created = import_structure_txt(project, source, parent_id=parent)
    assert created == 3
    children = project.groups(parent_id=parent)
    a = next(child for child in children if child.name == "A")
    assert [child.name for child in project.groups(parent_id=a.id)] == ["B", "C"]


# ---------------------------------------------------------------------------
# positions
# ---------------------------------------------------------------------------


def test_positions_import_vendor_csv(project, kap_path):
    PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
    count = import_positions(project, SAMPLES / "1.csv")
    assert count == 1556

    conn = project.connection
    assert conn.execute("SELECT count(*) FROM Positions").fetchone()[0] == 1556
    # The oracle imports URLID as NULL, unlike the check path's -1.
    assert conn.execute(
        "SELECT count(*) FROM Positions WHERE URLID IS NULL"
    ).fetchone()[0] == 1556
    assert conn.execute(
        "SELECT count(*) FROM Positions WHERE URLID = -1"
    ).fetchone()[0] == 0
    # The wizard writes Positions only: file URL columns are not imported.
    assert conn.execute("SELECT count(*) FROM RelevantURL").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM Phrases").fetchone()[0] == 19 + 389
    assert conn.execute("SELECT count(*) FROM PositionColumnsSettings").fetchone()[0] == 1
    assert conn.execute(
        "SELECT count(*) FROM Phrases WHERE TargetURLId IS NOT NULL AND TargetURLId > 0"
    ).fetchone()[0] == 0

    dates = {
        str(row[0])
        for row in conn.execute("SELECT DISTINCT Date FROM Positions ORDER BY Date")
    }
    assert dates == {
        "2023-04-28",
        "2023-05-03",
        "2023-05-04",
        "2023-05-05",
    }

    from keyassort.crypto import encrypt

    phrase_id = conn.execute(
        "SELECT Id FROM Phrases WHERE Phrase = ?", (encrypt("ботинки купить детские"),)
    ).fetchone()[0]
    value = conn.execute(
        "SELECT Value FROM Positions WHERE PhraseId = ? AND Date = '2023-05-05'",
        (phrase_id,),
    ).fetchone()[0]
    assert value == 13

    # Re-import updates the same rows instead of duplicating them.  A row
    # written by the check path (URLID=-1) keeps its URLID; only Value moves.
    checked_id = int(conn.execute("SELECT id FROM Positions LIMIT 1").fetchone()[0])
    conn.execute("UPDATE Positions SET URLID = -1 WHERE id = ?", (checked_id,))
    assert import_positions(project, SAMPLES / "1.csv", replace=True) == 1556
    assert conn.execute("SELECT count(*) FROM Positions").fetchone()[0] == 1556
    assert conn.execute(
        "SELECT URLID FROM Positions WHERE id = ?", (checked_id,)
    ).fetchone()[0] == -1
    assert conn.execute(
        "SELECT count(*) FROM Positions WHERE URLID IS NULL"
    ).fetchone()[0] == 1555


def test_positions_import_vendor_xlsx(tmp_path):
    kap = build_project(tmp_path / "positions.kap")
    with KapProject(kap) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
        count = import_positions(project, SAMPLES / "2.xlsx")
        assert count == 1556
        assert project.connection.execute("SELECT count(*) FROM Positions").fetchone()[0] == 1556


def test_positions_import_replace_and_remove_old_options(tmp_path):
    """Wizard settings: replace on match and clear every column first."""
    first = tmp_path / "first.csv"
    first.write_text(
        "Фраза;05.05.2023\n"
        "купить слона;5\n",
        encoding="utf-8",
    )
    changed = tmp_path / "changed.csv"
    changed.write_text(
        "Фраза;05.05.2023\n"
        "купить слона;9\n",
        encoding="utf-8",
    )
    kap = build_project(tmp_path / "import-options.kap")
    with KapProject(kap) as project:
        store = PositionStore(project)
        store.add_column(PositionColumn(name="CPS_1", top=100))
        store.add_column(PositionColumn(name="CPS_2", top=100))
        assert import_positions(project, first, column_name="CPS_1") == 1
        assert import_positions(project, first, column_name="CPS_2") == 1
        assert project.connection.execute("SELECT count(*) FROM Positions").fetchone()[0] == 2

        # «замена позиций при совпадении» off: the existing rank is kept.
        assert (
            import_positions(
                project, changed, column_name="CPS_1", replace=False
            )
            == 0
        )
        assert project.connection.execute(
            "SELECT Value FROM Positions WHERE NameIn = 'CPS_1'"
        ).fetchone()[0] == 5

        # «удалить ... по всем фразам по столбцу»: только CPS_1, CPS_2 цел.
        assert (
            import_positions(
                project, changed, column_name="CPS_1", remove_old=True
            )
            == 1
        )
        rows = project.connection.execute(
            "SELECT NameIn, Value FROM Positions ORDER BY NameIn"
        ).fetchall()
        assert [(str(row[0]), int(row[1])) for row in rows] == [
            ("CPS_1", 9),
            ("CPS_2", 5),
        ]


def test_positions_import_manual_mapping_non_date_headers(tmp_path):
    """Manual mapping accepts headers that are not dates (oracle Phrase tab)."""
    source = tmp_path / "snapshot.csv"
    source.write_text(
        "Фраза;Позиция 1\n"
        "купить слона;5\n"
        "слон цена;3\n",
        encoding="utf-8",
    )
    kap = build_project(tmp_path / "mapping.kap")
    with KapProject(kap) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
        # The wizard never invents a date for a non-dated header.
        with pytest.raises(FormatError, match="Для столбцов без даты укажите дату импорта"):
            import_positions(
                project,
                source,
                phrase_column="Фраза",
                position_columns=["B"],
            )
        assert import_positions(
            project,
            source,
            phrase_column="Фраза",
            position_columns=["B"],
            default_date="2026-12-04",
        ) == 2
        rows = {
            (decrypt(row[0]), str(row[1]), int(row[2]))
            for row in project.connection.execute(
                "SELECT p.Phrase, pos.Date, pos.Value FROM Positions pos "
                "JOIN Phrases p ON p.Id = pos.PhraseId"
            )
        }
        assert rows == {
            ("купить слона", "2026-12-04", 5),
            ("слон цена", "2026-12-04", 3),
        }
        # Re-import updates instead of duplicating (checkbox on).
        assert import_positions(
            project,
            source,
            phrase_column=0,
            position_columns=[1],
            default_date="2026-12-04",
            replace=True,
        ) == 2
        assert project.connection.execute("SELECT count(*) FROM Positions").fetchone()[0] == 2


def test_positions_import_manual_mapping_header_and_letter(tmp_path):
    """Mapped columns keep their dated headers; header names and letters work."""
    source = tmp_path / "dated.csv"
    source.write_text(
        "Ключевое слово;05.05.2023;04.05.2023\n"
        "купить слона;5;7\n",
        encoding="utf-8",
    )
    kap = build_project(tmp_path / "mapping-dates.kap")
    with KapProject(kap) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
        assert import_positions(
            project,
            source,
            position_columns=["05.05.2023", "C"],
        ) == 2
        dates = {
            str(row[0])
            for row in project.connection.execute(
                "SELECT Date FROM Positions ORDER BY Date"
            )
        }
        assert dates == {"2023-05-04", "2023-05-05"}


def test_positions_import_requires_position_columns(tmp_path):
    """No mapped column raises the reference wizard text."""
    source = tmp_path / "plain.csv"
    source.write_text(
        "Ключевое слово;Позиция 1\nкупить слона;5\n", encoding="utf-8"
    )
    kap = build_project(tmp_path / "mapping-empty.kap")
    with KapProject(kap) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
        with pytest.raises(
            FormatError, match="Необходимо указать как минимум один столбец для импорта"
        ):
            import_positions(project, source, position_columns=[])


def test_inspect_positions_vendor_xlsx():
    info = inspect_positions(SAMPLES / "2.xlsx")
    assert info["file"] == "2.xlsx"
    assert info["rows"] == 389
    assert info["columns"][0] == {
        "index": 0,
        "letter": "A",
        "header": "Ключевое слово",
        "sample": "ботинки купить детские",
    }
    assert [column["letter"] for column in info["columns"]] == list("ABCDEFGHI")
    assert info["suggested_phrase_column"] == 0
    assert info["suggested_position_columns"] == [3, 4, 5, 6]


def test_positions_export_round_trip(tmp_path):
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ключевое слово;Теги;Частотность;05.05.2023;04.05.2023;Целевой URL;Релевантный URL\n"
        "купить слона;;100;5;7;https://a.example/;https://b.example/\n"
        "слон цена;;50;3;;https://c.example/;\n",
        encoding="utf-8",
    )
    kap = build_project(tmp_path / "positions.kap")
    with KapProject(kap) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
        assert import_positions(project, source) == 3
        target = tmp_path / "positions.xlsx"
        assert export_positions(project, target) == 2
        worksheet = openpyxl.load_workbook(target).active
        assert [cell.value for cell in worksheet[1]] == [
            "Ключевое слово",
            "Теги",
            "Частотность",
            "05.05.2023",
            "04.05.2023",
            "Целевой URL",
            "Релевантный URL",
        ]
        rows = {
            row[0]: row for row in worksheet.iter_rows(min_row=2, values_only=True)
        }
        # Both dates of the file land in one column; the export pivots them
        # back into dated columns.
        assert rows["купить слона"][3] == 5 and rows["купить слона"][4] == 7
        assert rows["купить слона"][5] in ("", None)
        assert rows["купить слона"][6] in ("", None)
        assert rows["слон цена"][3] == 3 and rows["слон цена"][4] is None

    # The exported file re-imports into a fresh project with the same history.
    kap2 = build_project(tmp_path / "roundtrip.kap")
    with KapProject(kap2) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1", top=100))
        assert import_positions(project, target) == 3
        history = {
            (decrypt(row[0]), str(row[1])[:10], int(row[2]))
            for row in project.connection.execute(
                "SELECT p.Phrase AS phrase, pos.Date AS date, pos.Value AS value "
                "FROM Positions pos JOIN Phrases p ON p.Id = pos.PhraseId"
            )
        }
    assert history == {
        ("купить слона", "2023-05-05", 5),
        ("купить слона", "2023-05-04", 7),
        ("слон цена", "2023-05-05", 3),
    }


def test_positions_vendor_samples_share_schema():
    workbook = openpyxl.load_workbook(SAMPLES / "2.xlsx", read_only=True)
    try:
        header = [cell for cell in next(workbook.active.iter_rows(values_only=True))]
    finally:
        workbook.close()
    assert header == [
        "Ключевое слово",
        "Теги",
        "Частотность",
        "05.05.2023",
        "04.05.2023",
        "03.05.2023",
        "28.04.2023",
        "Целевой URL",
        "Релевантный URL",
    ]
    raw = (SAMPLES / "1.csv").read_bytes()
    assert raw[:2] == b"\xff\xfe"
    rows = list(csv.reader(io.StringIO(raw.decode("utf-16")), delimiter=";"))
    assert rows[0] == header
    assert len(rows) == 390


# ---------------------------------------------------------------------------
# Key Collector XML
# ---------------------------------------------------------------------------


def test_write_kc_xml_roundtrip(project, tmp_path):
    target = tmp_path / "project.xml"
    count = write_kc_xml(project, target)
    assert count == 17

    imported = read_kc4(target)
    assert imported.container == "xml"
    assert len(imported.phrases) == 17
    assert {group.name for group in imported.groups} == {
        "АНГЛИЙСКИЙ",
        "РУССКИЙ",
        "agency",
        "crm",
        "logistics",
        "услуги",
    }
    paths = imported.group_paths()
    by_text = {phrase.text: phrase for phrase in imported.phrases}
    assert paths[by_text["crm pricing"].group_id] == "АНГЛИЙСКИЙ/agency/crm"
    assert by_text["crm for agency"].params["P_S1"] == "Low"
    assert by_text["crm for agency"].params["P_S3"] == "en"


def test_write_kc_xml_group_filter(project, tmp_path):
    agency = _group_id(project, "agency")
    target = tmp_path / "agency.xml"
    assert write_kc_xml(project, target, group_id=agency) == 14
    imported = read_kc4(target)
    assert len(imported.phrases) == 14
    assert {group.name for group in imported.groups} == {"agency", "crm"}


def test_write_kc_xml_marked_only(project, tmp_path):
    phrase = project.phrases(limit=0)[0]
    with transaction(project.connection):
        project.connection.execute(
            "UPDATE Phrases SET Marker = 1 WHERE Id = ?", (phrase.phrase_id,)
        )
    target = tmp_path / "marked.xml"
    assert write_kc_xml(project, target, marked_only=True) == 1
    imported = read_kc4(target)
    assert [item.text for item in imported.phrases] == [phrase.text]


# ---------------------------------------------------------------------------
# KC4 reader
# ---------------------------------------------------------------------------


def _build_kc4_sqlite(path: Path, with_groups: bool = True) -> Path:
    conn = sqlite3.connect(path)
    try:
        if with_groups:
            conn.execute(
                "CREATE TABLE Groups (Id INTEGER PRIMARY KEY, ParentId INTEGER, Name BLOB)"
            )
            conn.execute(
                "INSERT INTO Groups (Id, ParentId, Name) VALUES (1, 0, ?)",
                ("Категория".encode("utf-8"),),
            )
            conn.execute(
                "INSERT INTO Groups (Id, ParentId, Name) VALUES (2, 1, ?)",
                (gzip.compress("Подкатегория".encode("utf-8")),),
            )
        conn.execute(
            "CREATE TABLE Keywords (Id INTEGER PRIMARY KEY, Keyword BLOB, GroupId INTEGER, "
            "P_N1 REAL, P_N2 REAL, Comment TEXT)"
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId, P_N1, P_N2, Comment) VALUES "
            "(1, ?, 2, 100, 500, 'note')",
            (gzip.compress("купить слона".encode("utf-8")),),
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId, P_N1, P_N2, Comment) VALUES "
            "(2, ?, ?, 10, 20, '')",
            ("слон цена".encode("utf-8"), 1 if with_groups else 0),
        )
        conn.execute("CREATE TABLE SearchEngines (Id INTEGER PRIMARY KEY, Name TEXT)")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (1, 'Yandex')")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (2, 'Google')")
        conn.execute(
            "CREATE TABLE SerpUrls (KeywordId INTEGER, SearchEngineId INTEGER, "
            "Position INTEGER, Url BLOB, nps INTEGER, prSpectr INTEGER, "
            "prNewRes INTEGER, Disabled INTEGER)"
        )
        conn.executemany(
            "INSERT INTO SerpUrls (KeywordId, SearchEngineId, Position, Url, nps, "
            "prSpectr, prNewRes, Disabled) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 2, 1, "https://google.example/one", 0, 1, 0, 0),
                (1, 2, 2, "https://google.example/two", 1, 0, 1, 0),
                (1, 1, 1, "https://yandex.example/one", 0, 0, 0, 0),
                (2, 2, 1, "https://google.example/three", 0, 0, 0, 0),
            ],
        )
        conn.execute("CREATE TABLE UrlsAll (Id INTEGER PRIMARY KEY, Url TEXT)")
        conn.execute(
            "INSERT INTO UrlsAll (Id, Url) VALUES (1, 'https://pinned.example/page')"
        )
        conn.execute("CREATE TABLE ListUrls (Id_url INTEGER)")
        conn.execute("INSERT INTO ListUrls (Id_url) VALUES (1)")
        conn.commit()
    finally:
        conn.close()
    return path


def test_read_kc4_sqlite_groups_params_and_serp(tmp_path):
    source = _build_kc4_sqlite(tmp_path / "project.kc4")
    imported = read_kc4(source)
    assert imported.container == "sqlite"
    assert imported.meta["keyword_table"] == "Keywords"
    assert imported.meta["group_table"] == "Groups"
    assert imported.meta["serp_table"] == "SerpUrls"
    assert imported.engines == ["Google", "Yandex"]
    assert imported.group_paths()[2] == "Категория/Подкатегория"

    by_text = {phrase.text: phrase for phrase in imported.phrases}
    assert set(by_text) == {"купить слона", "слон цена"}
    assert by_text["купить слона"].group_id == 2
    assert by_text["купить слона"].params["P_N1"] == 100
    assert by_text["купить слона"].params["P_N2"] == 500
    assert by_text["купить слона"].params["Comment"] == "note"
    assert by_text["купить слона"].serp["Google"] == ["https://google.example/one"]
    assert by_text["купить слона"].serp_details["Google"][0]["nps"] == 0
    assert by_text["купить слона"].serp_details["Google"][0]["prSpectr"] == 1
    assert by_text["купить слона"].serp["Yandex"] == ["https://yandex.example/one"]
    assert imported.list_urls == ["https://pinned.example/page"]
    assert any("compressed" in warning for warning in imported.warnings)


def test_read_kc4_sqlite_without_groups_uses_root(tmp_path):
    source = _build_kc4_sqlite(tmp_path / "flat.kc4", with_groups=False)
    imported = read_kc4(source)
    assert imported.groups == []
    assert {phrase.group_id for phrase in imported.phrases} == {0}
    assert any("no group table" in warning for warning in imported.warnings)


def test_import_kc4_writes_groups_phrases_params_and_serp(tmp_path):
    source = _build_kc4_sqlite(tmp_path / "project.kc4")
    target = tmp_path / "target.kap"
    build_project(target)
    with KapProject(target) as project:
        # Минимальная фикстура .kap не содержит ListUrls; в реальной схеме
        # (docs/schema.sql) таблица есть всегда.
        with transaction(project.connection):
            project.connection.execute("CREATE TABLE IF NOT EXISTS ListUrls (id_url INTEGER NULL)")
        summary = import_kc4(project, source)
        assert summary["groups"] == 2
        assert summary["phrases"] == 2
        assert summary["serp_rows"] == 3
        assert summary["list_urls"] == 1
        assert summary["params"] >= 4

        names = {group.name for group in project.groups()}
        assert {"Категория", "Подкатегория"} <= names
        by_text = {phrase.text: phrase for phrase in project.phrases(limit=0)}
        phrase = by_text["купить слона"]
        rows = project.connection.execute(
            "SELECT count(*) FROM SprUrls WHERE id_phrase = ?", (phrase.phrase_id,)
        ).fetchone()[0]
        assert rows == 2
        details = project.connection.execute(
            "SELECT npp, nps, prSpectr, prNewRes FROM SprUrls "
            "WHERE id_phrase = ? AND SearchSystem = 2 ORDER BY npp",
            (phrase.phrase_id,),
        ).fetchall()
        assert [tuple(row) for row in details] == [(1, 0, 1, 0)]
        pinned = project.connection.execute(
            "SELECT count(*) FROM ListUrls"
        ).fetchone()[0]
        assert pinned == 1
        params = project.connection.execute(
            "SELECT P_N1, P_N2 FROM ParValueImp WHERE ID = ?", (phrase.phrase_id,)
        ).fetchone()
        assert tuple(params) == (100, 500)

        # Повторный импорт чистит старый блок движка (cmdDelUrls) и пишет заново:
        # число строк не растёт.
        again = import_kc4(project, source)
        assert again["phrases"] == 2
        assert again["serp_rows"] == 3
        assert again["list_urls"] == 0
        assert project.connection.execute(
            "SELECT count(*) FROM SprUrls WHERE id_phrase = ?", (phrase.phrase_id,)
        ).fetchone()[0] == 2


def test_read_kc4_sqlite_text_group_path(tmp_path):
    source = tmp_path / "paths.kc4"
    conn = sqlite3.connect(source)
    try:
        conn.execute(
            "CREATE TABLE Keywords (Id INTEGER PRIMARY KEY, Keyword TEXT, GroupPath TEXT)"
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupPath) VALUES (1, 'foo', 'Cat\\Sub')"
        )
        conn.commit()
    finally:
        conn.close()
    imported = read_kc4(source)
    phrase = imported.phrases[0]
    assert imported.group_paths()[phrase.group_id] == "Cat/Sub"


def test_read_kc4_zip_container(tmp_path):
    sqlite_path = _build_kc4_sqlite(tmp_path / "inner.kc4")
    archive_path = tmp_path / "wrapped.kc4"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.write(sqlite_path, "project.kc4")
    imported = read_kc4(archive_path)
    assert imported.container == "zip"
    assert imported.path == str(archive_path)
    assert {phrase.text for phrase in imported.phrases} == {"купить слона", "слон цена"}
    assert any("SQLite member" in warning for warning in imported.warnings)


def test_read_kc4_generic_xml_group_child(tmp_path):
    source = tmp_path / "generic.xml"
    source.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        "<root><keyword><text>foo</text><group>Cat\\Sub</group>"
        '<param Name="P_N1">5</param><url>https://x.example/</url>'
        "</keyword></root>",
        encoding="utf-8",
    )
    imported = read_kc4(source)
    assert imported.container == "xml"
    phrase = imported.phrases[0]
    assert phrase.text == "foo"
    assert imported.group_paths()[phrase.group_id] == "Cat/Sub"
    assert phrase.params["P_N1"] == "5"
    assert phrase.serp["Google"] == ["https://x.example/"]


def test_read_kc4_rejects_unknown_container(tmp_path):
    source = tmp_path / "broken.kc4"
    source.write_bytes(b"not a project at all")
    with pytest.raises(FormatError, match="unsupported KC4 container"):
        read_kc4(source)


# ---------------------------------------------------------------------------
# project merge
# ---------------------------------------------------------------------------


def test_merge_projects_remaps_ids_and_parameters(tmp_path):
    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    with KapProject(target_path) as target, KapProject(source_path) as source:
        agency = _group_id(source, "agency")
        source.add_phrase(agency, "unique merge phrase")
        phrase_id = source.connection.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?",
            (encrypt("unique merge phrase"),),
        ).fetchone()[0]
        with transaction(source.connection):
            source.connection.execute(
                "UPDATE ParValueImp SET P_N1 = 123 WHERE ID = ?", (phrase_id,)
            )
            source.connection.execute(
                "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
                ("https://merge.example/page", "merge.example", "/page", "https"),
            )
            url_id = source.connection.execute(
                "SELECT id FROM UrlsAll WHERE url = 'https://merge.example/page'"
            ).fetchone()[0]
            source.connection.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, prNewRes, "
                "Disabled, SearchSystem) VALUES (?, 1, ?, 0, 0, 0, 0, 2)",
                (phrase_id, url_id),
            )
        # A cluster phrase that does not exist in the target project.
        next_id = source.connection.execute(
            "SELECT COALESCE(MAX(Id), 0) + 1 FROM Phrases"
        ).fetchone()[0]
        with transaction(source.connection):
            source.connection.execute(
                "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, idTab, SortOrder) "
                "VALUES (?, ?, 1, 1, 1, 99)",
                (next_id, encrypt("unique cluster phrase")),
            )
            source.connection.execute(
                "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                (next_id, encrypt("unique cluster phrase")),
            )

        summary = merge_projects(target, source, mapping={"P_N1": "P_N3"})
        assert summary["groups_added"] == 6
        assert summary["clusters_added"] == 2
        assert summary["phrases_added"] == 18
        assert summary["phrases_reused"] == 19
        assert summary["cluster_phrases_added"] == 1
        assert summary["serp_rows_added"] == 1

        conn = target.connection
        assert conn.execute("SELECT count(*) FROM ResTable WHERE isGroup = 0").fetchone()[0] == 35
        target_phrase = conn.execute(
            "SELECT Id FROM Phrases WHERE Phrase = ?",
            (encrypt("unique merge phrase"),),
        ).fetchone()[0]
        params = conn.execute(
            "SELECT P_N1, P_N3 FROM ParValueImp WHERE ID = ?", (target_phrase,)
        ).fetchone()
        assert params["P_N1"] == 0
        assert params["P_N3"] == 123
        assert conn.execute(
            "SELECT count(*) FROM Phrases WHERE Cluster > 0"
        ).fetchone()[0] == 3
        assert target.validate()["ok"] is True


# ---------------------------------------------------------------------------
# SERP CSV
# ---------------------------------------------------------------------------


def test_export_serp_csv_delegates_or_falls_back(project, tmp_path, monkeypatch):
    phrases = project.phrases(limit=0)[:2]
    _add_serp(
        project,
        [phrase.phrase_id for phrase in phrases],
        ["https://serp.example/one", "https://serp.example/two"],
    )

    delegated = tmp_path / "serp_delegated.csv"
    rows = export_serp_csv(project, delegated)
    assert rows == 4
    assert delegated.exists() and delegated.stat().st_size > 0

    monkeypatch.setitem(sys.modules, "keyassort.serp", None)
    local = tmp_path / "serp_local.csv"
    assert export_serp_csv(project, local) == 4
    # The fallback reproduces the oracle layout and is byte-identical to the
    # delegated writer.
    assert local.read_bytes() == delegated.read_bytes()
    with local.open(encoding="utf-8-sig", newline="") as handle:
        data = list(csv.reader(handle))
    assert data[0] == ["phrase", "position", "url", "engine"]
    assert data[1][0] == phrases[0].text
    assert data[1][1] == "1"
    assert data[1][2] == "https://serp.example/one"
    assert data[1][3] == "google"
    assert data[2][0] == phrases[0].text
    assert data[2][1] == "2"
    assert data[2][2] == "https://serp.example/two"


def test_export_serp_csv_top_n_limits_positions(project, tmp_path, monkeypatch):
    phrases = project.phrases(limit=0)[:2]
    _add_serp(
        project,
        [phrase.phrase_id for phrase in phrases],
        [
            "https://serp.example/one",
            "https://serp.example/two",
            "https://serp.example/three",
        ],
    )

    delegated = tmp_path / "serp_delegated_top2.csv"
    assert export_serp_csv(project, delegated, top_n=2) == 4

    monkeypatch.setitem(sys.modules, "keyassort.serp", None)
    local = tmp_path / "serp_local_top2.csv"
    assert export_serp_csv(project, local, top_n=2) == 4
    assert local.read_bytes() == delegated.read_bytes()
    with local.open(encoding="utf-8-sig", newline="") as handle:
        data = list(csv.reader(handle))
    assert [row[2] for row in data[1:]] == [
        "https://serp.example/one",
        "https://serp.example/two",
    ] * 2

    with pytest.raises(FormatError, match="top_n"):
        export_serp_csv(project, tmp_path / "bad.csv", top_n=0)


# ---------------------------------------------------------------------------
# vendor sample sanity
# ---------------------------------------------------------------------------


def test_vendor_export_sample_layout():
    workbook = openpyxl.load_workbook(SAMPLES / "export.xlsx")
    assert workbook.sheetnames == ["Ключевые фразы", "Структура", "ТОП тематики"]
    assert [cell.value for cell in workbook["Ключевые фразы"][1]] == [
        "№",
        "Фраза",
        "Категория",
        "кол-во фраз в группе",
        "(WS)",
        '"_WS"',
        "CPCYD",
    ]
    structure = workbook["Структура"]
    assert structure.cell(structure.max_row, 1).value == STRUCTURE_FOOTER
    top_rows = [
        row
        for row in range(2, structure.max_row + 1)
        if isinstance(structure.cell(row, 2).value, str)
        and re.fullmatch(r"\d+/\d+", structure.cell(row, 2).value)
    ]
    assert len(top_rows) == 6
    sheet3 = workbook["ТОП тематики"]
    counts = [sheet3.cell(row, 3).value for row in range(2, sheet3.max_row + 1)]
    assert min(counts) >= TOP_THEMATIC_MIN
    assert counts == sorted(counts, reverse=True)
