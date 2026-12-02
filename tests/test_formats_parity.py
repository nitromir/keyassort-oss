"""Golden parity tests against KeyAssort 3.2.5 export artifacts.

The fixtures under ``tests/fixtures/golden`` were extracted from the oracle
project ``bozzone.kap`` with the SQL recorded in
``docs/behavior/formats.md``:

* ``marked_project.kap`` — the 462-group results tree and one checked phrase
  (``field service software``) with its 20 stored SERP rows;
* ``marked.xlsx`` — ``Файл → Экспорт (из правой части) → Excel`` with the
  checked-phrase filter on;
* ``top4479_project.kap`` — the nine phrases of cluster 4479 and their SERP
  rows;
* ``top-4479.xlsx`` — ``ТОП по группе`` export for that cluster;
* ``serp-top5-slice.csv`` — the first phrase block of ``serp-top5.csv``.

Every cell of the XLSX oracles is compared, not only the row count.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import openpyxl
import pytest

from keyassort.formats import (
    export_serp_csv,
    export_three_sheet,
    export_top_urls,
    write_kc_xml,
)
from keyassort.kap import KapProject

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden"


def _cells(path: Path) -> dict[str, list[list[object]]]:
    workbook = openpyxl.load_workbook(path)
    return {
        name: [list(row) for row in worksheet.iter_rows(values_only=True)]
        for name, worksheet in ((ws.title, ws) for ws in workbook.worksheets)
    }


def _assert_same_cells(ours: Path, oracle: Path) -> None:
    ours_cells = _cells(ours)
    oracle_cells = _cells(oracle)
    assert list(ours_cells) == list(oracle_cells)
    for name, rows in oracle_cells.items():
        assert ours_cells[name] == rows, name


def test_three_sheet_marked_oracle_cell_parity(tmp_path):
    target = tmp_path / "marked.xlsx"
    with KapProject(GOLDEN / "marked_project.kap", readonly=True) as project:
        assert export_three_sheet(project, target, marked_only=True) == 1

    _assert_same_cells(target, GOLDEN / "marked.xlsx")

    ours = openpyxl.load_workbook(target)
    oracle = openpyxl.load_workbook(GOLDEN / "marked.xlsx")
    assert ours.sheetnames == oracle.sheetnames == [
        "Ключевые фразы",
        "Структура",
        "ТОП тематики",
    ]
    for name in oracle.sheetnames:
        ours_sheet, oracle_sheet = ours[name], oracle[name]
        assert {
            key: value.width for key, value in ours_sheet.column_dimensions.items()
        } == {
            key: value.width for key, value in oracle_sheet.column_dimensions.items()
        }, name
        assert ours_sheet.auto_filter.ref == oracle_sheet.auto_filter.ref
        ours_header, oracle_header = ours_sheet.cell(1, 1), oracle_sheet.cell(1, 1)
        assert ours_header.font.bold == oracle_header.font.bold is True
        assert ours_header.fill.fgColor.rgb == oracle_header.fill.fgColor.rgb

    # The oracle exports all seven roots and all 462 groups while only the
    # checked phrase is written; the structure sheet keeps the vendor blank-row
    # pattern and the footer.
    structure = [list(row) for row in ours["Структура"].iter_rows(values_only=True)]
    assert structure[-1][0] == "Отчёт сгенерирован в программе KeyAssort © 2019"
    assert structure[3][0] == "АНГЛИЙСКИЙ" and structure[3][1] == "214/1"
    assert structure[3][3] == 18100
    assert [row[0] for row in structure if isinstance(row[1], str) and "/" in row[1]] == [
        "АНГЛИЙСКИЙ",
        "ЯПОНСКИЙ",
        "РУССКИЙ",
        "НЕМЕЦКИЙ",
        "ИСПАНСКИЙ",
        "КОРЕЙСКИЙ",
        "УКРАИНСКИЙ",
    ]
    first = [list(row) for row in ours["Ключевые фразы"].iter_rows(values_only=True)][1]
    assert first == [1, "field service software", "АНГЛИЙСКИЙ/field service software", 1, 18100, 18100, 103.8]


def test_three_sheet_group_scope_is_an_explicit_subset(tmp_path):
    target = tmp_path / "subset.xlsx"
    with KapProject(GOLDEN / "marked_project.kap", readonly=True) as project:
        ukrainian = next(group.id for group in project.tree() if group.name == "УКРАИНСКИЙ")
        export_three_sheet(project, target, marked_only=True, group_ids=[ukrainian])

    workbook = openpyxl.load_workbook(target)
    structure = [list(row) for row in workbook["Структура"].iter_rows(values_only=True)]
    roots = [row[0] for row in structure if isinstance(row[1], str) and "/" in row[1]]
    assert roots == ["УКРАИНСКИЙ"]
    assert structure[3][1] == "3/0"


def test_serp_csv_matches_oracle_slice_byte_for_byte(tmp_path):
    target = tmp_path / "serp.csv"
    with KapProject(GOLDEN / "marked_project.kap", readonly=True) as project:
        assert export_serp_csv(project, target, top_n=5) == 5

    assert target.read_bytes() == (GOLDEN / "serp-top5-slice.csv").read_bytes()


def test_top_urls_oracle_cell_parity(tmp_path):
    target = tmp_path / "top.xlsx"
    with KapProject(GOLDEN / "top4479_project.kap", readonly=True) as project:
        assert export_top_urls(project, target, cluster_id=4479, top_n=10) == 90

    _assert_same_cells(target, GOLDEN / "top-4479.xlsx")

    ours = openpyxl.load_workbook(target).worksheets[0]
    oracle = openpyxl.load_workbook(GOLDEN / "top-4479.xlsx").worksheets[0]
    assert ours.title == oracle.title == "ТОП по группе"
    assert {
        key: value.width for key, value in ours.column_dimensions.items()
    } == {key: value.width for key, value in oracle.column_dimensions.items()}
    assert [cell.value for cell in ours[1]] == [
        "URL",
        "Кол-во фраз",
        "Фраза",
        "Позиция",
    ]
    # URL blocks are ordered by phrase count descending, then URL; phrases in a
    # block by position.
    rows = [list(row) for row in ours.iter_rows(min_row=2, values_only=True)]
    counts = [row[1] for row in rows]
    assert counts == sorted(counts, reverse=True)
    assert rows[0][2] == "crm для ресторана" and rows[0][3] == 1


def test_kc_xml_element_layout(tmp_path):
    target = tmp_path / "project.xml"
    with KapProject(GOLDEN / "marked_project.kap", readonly=True) as project:
        assert write_kc_xml(project, target, marked_only=True) == 1

    root = ET.parse(target).getroot()
    assert root.tag == "XMLFieldsKC"
    groups = root.find("groups")
    assert groups is not None
    first_group = groups.find("group")
    assert first_group is not None and first_group.get("name") == "АНГЛИЙСКИЙ"
    phrase = None
    for group in first_group.iter("group"):
        node = group.find("phrases/phrase")
        if node is not None:
            phrase = node
            break
    assert phrase is not None and phrase.get("text") == "field service software"
    params = {item.get("Name"): item for item in phrase.iter("param")}
    assert params["P_N1"].get("Label") == "Min search volume"
    assert params["P_N1"].get("DataType") == "numeric"
    assert params["P_N1"].text == "18100"
    assert params["P_S3"].get("DataType") == "string"
    urls = [item.text for item in phrase.iter("url")]
    assert len(urls) == 10
    assert urls[0] == "https://www.salesforce.com/service/field-service-management/"
    assert next(phrase.iter("url")).get("engine") == "Google"


def test_group_scope_rejects_unknown_id(tmp_path):
    from keyassort.formats import FormatError

    with KapProject(GOLDEN / "marked_project.kap", readonly=True) as project:
        with pytest.raises(FormatError, match="not found"):
            export_three_sheet(project, tmp_path / "bad.xlsx", group_ids=[999_999])
