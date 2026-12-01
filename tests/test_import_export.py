"""Import and export tests (CSV and XLSX)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from keyassort import importer
from keyassort.kap import KapProject


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def test_export_csv_full(project: KapProject, tmp_path: Path) -> None:
    target = tmp_path / "all.csv"
    count = project.export_csv(target)
    assert count == 17
    with target.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 17
    assert set(rows[0]) >= {"group_id", "group_path", "phrase", "language", "volume"}
    agency_rows = [row for row in rows if row["group_name"] == "agency"]
    assert len(agency_rows) == 12
    assert "crm for agency" in {row["phrase"] for row in agency_rows}
    assert {row["language"] for row in agency_rows} == {"en", "de"}


def test_export_csv_group_subtree(project: KapProject, tmp_path: Path) -> None:
    agency = _group_id(project, "agency")
    target = tmp_path / "agency.csv"
    assert project.export_csv(target, agency) == 14
    flat = tmp_path / "agency-flat.csv"
    assert project.export_csv(flat, agency, recursive=False) == 12


def test_export_xlsx(project: KapProject, tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    target = tmp_path / "all.xlsx"
    assert project.export_xlsx(target) == 17
    workbook = openpyxl.load_workbook(target, read_only=True)
    try:
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
        assert rows[0][0] == "group_id"
        assert len(rows) == 18
        phrases = {row[3] for row in rows[1:]}
        assert "услуги для бизнеса" in phrases
    finally:
        workbook.close()


def test_import_csv(project: KapProject, tmp_path: Path) -> None:
    source = tmp_path / "keywords.csv"
    source.write_text(
        "phrase\nbrand new keyword\ncrm for agency\nsecond keyword\n\n",
        encoding="utf-8",
    )
    agency = _group_id(project, "agency")
    added = project.import_csv(source, agency)
    assert added == 2
    texts = {phrase.text for phrase in project.phrases(group_id=agency)}
    assert {"brand new keyword", "second keyword"} <= texts
    assert len(project.phrases(group_id=agency)) == 14


def test_import_csv_column_name(project: KapProject, tmp_path: Path) -> None:
    source = tmp_path / "keywords.csv"
    source.write_text("id;keyword\n1;from named column\n2;another one\n", encoding="utf-8")
    agency = _group_id(project, "agency")
    assert project.import_csv(source, agency, column="keyword") == 2


def test_import_duplicates_are_skipped(project: KapProject, tmp_path: Path) -> None:
    source = tmp_path / "dup.csv"
    source.write_text("crm for agency\ncrm for agency\nunique phrase\n", encoding="utf-8")
    agency = _group_id(project, "agency")
    result = project.import_phrases(source, agency)
    assert result["added"] == 1
    assert result["skipped"] == 2


def test_import_xlsx(project: KapProject, tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["phrase"])
    sheet.append(["xlsx keyword one"])
    sheet.append(["xlsx keyword two"])
    source = tmp_path / "keywords.xlsx"
    workbook.save(source)
    agency = _group_id(project, "agency")
    assert project.import_xlsx(source, agency) == 2
    assert {"xlsx keyword one", "xlsx keyword two"} <= {
        phrase.text for phrase in project.phrases(group_id=agency)
    }


def test_import_roundtrip(project: KapProject, tmp_path: Path) -> None:
    agency = _group_id(project, "agency")
    exported = tmp_path / "agency.csv"
    project.export_csv(exported, agency, recursive=False)
    target = project.create_group("imported")
    assert project.import_csv(exported, target, column="phrase") == 12
    assert project.group(target).phrase_count == 12


def test_read_phrases_helpers(tmp_path: Path) -> None:
    csv_file = tmp_path / "list.csv"
    csv_file.write_text("keyword\nA\nB\nA\n", encoding="utf-8")
    assert importer.read_phrases(csv_file) == ["A", "B", "A"]
    assert importer.normalize_phrases(["A", "B", "A", " "]) == ["A", "B"]
    assert importer.detect_format(csv_file) == "csv"
    with pytest.raises(importer.ImportFileError):
        importer.detect_format(tmp_path / "list.unknown")
