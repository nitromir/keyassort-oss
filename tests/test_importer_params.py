"""Parameter-file parsing tests: columns, types, preview rows (T-01)."""

from __future__ import annotations

from pathlib import Path

import pytest

from keyassort import importer


def _write_csv(tmp_path: Path, text: str, encoding: str = "utf-8") -> Path:
    target = tmp_path / "params.csv"
    target.write_text(text, encoding=encoding)
    return target


def test_inspect_csv_russian_header(tmp_path: Path) -> None:
    source = _write_csv(
        tmp_path,
        "Ключевое слово;Частотность\nкупить слона;123\nкупить кота;45.5\n",
    )
    info = importer.inspect_param_file(source)

    assert info["sheet"] is None
    assert [column["index"] for column in info["columns"]] == [0, 1]
    assert [column["letter"] for column in info["columns"]] == ["A", "B"]
    assert [column["header"] for column in info["columns"]] == [
        "Ключевое слово",
        "Частотность",
    ]
    assert [column["detected_type"] for column in info["columns"]] == ["STR", "NUM"]
    assert [column["sample"] for column in info["columns"]] == ["купить слона", 123]
    assert info["suggested_phrase_column"] == 0
    assert info["suggested_structure_column"] is None
    assert info["rows"] == [["купить слона", 123], ["купить кота", 45.5]]


def test_inspect_xlsx_reads_only_first_sheet(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    first = workbook.active
    first.title = "Первый"
    first.append(["Ключевое слово", "volume"])
    first.append(["фраза один", 10])
    second = workbook.create_sheet("Второй")
    second.append(["phrase", "other"])
    second.append(["не читать", 99])
    source = tmp_path / "params.xlsx"
    workbook.save(source)
    workbook.close()

    info = importer.inspect_param_file(source)
    assert info["sheet"] == "Первый"
    assert [column["header"] for column in info["columns"]] == [
        "Ключевое слово",
        "volume",
    ]
    assert info["columns"][1]["detected_type"] == "NUM"
    assert info["rows"] == [["фраза один", 10]]

    rows = importer.read_param_rows(source, phrase_column=0, param_columns={1: "P_N1"})
    assert rows == [{"phrase": "фраза один", "params": {"P_N1": 10.0}}]


def test_column_types_ignore_empty_cells(tmp_path: Path) -> None:
    source = _write_csv(
        tmp_path,
        "phrase;volume;lang\n"
        "one;10;en\n"
        "two;;de\n"
        "three;20.5;\n",
    )
    info = importer.inspect_param_file(source)

    assert [column["detected_type"] for column in info["columns"]] == [
        "STR",
        "NUM",
        "STR",
    ]
    assert info["rows"] == [
        ["one", 10, "en"],
        ["two", None, "de"],
        ["three", 20.5, None],
    ]


def test_column_type_uses_first_fifty_values(tmp_path: Path) -> None:
    lines = ["phrase;num"] + [f"p{index};{index}" for index in range(50)]
    lines.append("p50;not a number")
    source = _write_csv(tmp_path, "\n".join(lines) + "\n")

    info = importer.inspect_param_file(source)
    assert info["columns"][1]["detected_type"] == "NUM"


def test_duplicate_headers_do_not_break_columns(tmp_path: Path) -> None:
    source = _write_csv(
        tmp_path,
        "Ключевое слово;volume;volume\n"
        "купить слона;1;2\n"
        "купить кота;3;4\n",
    )
    info = importer.inspect_param_file(source)
    assert [column["header"] for column in info["columns"]] == [
        "Ключевое слово",
        "volume",
        "volume",
    ]

    rows = importer.read_param_rows(
        source, phrase_column=0, param_columns={1: "P_N1", 2: "P_N2"}
    )
    assert rows == [
        {"phrase": "купить слона", "params": {"P_N1": 1.0, "P_N2": 2.0}},
        {"phrase": "купить кота", "params": {"P_N1": 3.0, "P_N2": 4.0}},
    ]


def test_empty_rows_and_empty_phrases_are_skipped(tmp_path: Path) -> None:
    source = _write_csv(
        tmp_path,
        "phrase;volume\n"
        "\n"
        "first;1\n"
        ";;\n"
        ";5\n"
        "second;2\n",
    )
    info = importer.inspect_param_file(source)
    assert info["rows"] == [["first", 1], [None, 5], ["second", 2]]

    rows = importer.read_param_rows(source, phrase_column=0, param_columns={1: "P_N1"})
    assert rows == [
        {"phrase": "first", "params": {"P_N1": 1.0}},
        {"phrase": "second", "params": {"P_N1": 2.0}},
    ]


def test_header_false_generates_column_names(tmp_path: Path) -> None:
    source = _write_csv(tmp_path, "a;1\nb;2\n")
    info = importer.inspect_param_file(source, header=False)

    assert [column["header"] for column in info["columns"]] == ["Column1", "Column2"]
    assert info["rows"] == [["a", 1], ["b", 2]]
    assert info["suggested_phrase_column"] == 0

    rows = importer.read_param_rows(
        source, phrase_column=0, param_columns={1: "P_N1"}, header=False
    )
    assert rows == [
        {"phrase": "a", "params": {"P_N1": 1.0}},
        {"phrase": "b", "params": {"P_N1": 2.0}},
    ]


def test_read_param_rows_types_and_empty_values(tmp_path: Path) -> None:
    source = _write_csv(
        tmp_path,
        "Ключевое слово;объем;язык\n"
        "купить слона;123;ru\n"
        "купить кота;;en\n",
    )
    rows = importer.read_param_rows(
        source, phrase_column=0, param_columns={1: "P_N1", 2: "P_S1"}
    )
    assert rows == [
        {"phrase": "купить слона", "params": {"P_N1": 123.0, "P_S1": "ru"}},
        {"phrase": "купить кота", "params": {"P_N1": None, "P_S1": "en"}},
    ]
    assert isinstance(rows[0]["params"]["P_N1"], float)


def test_cp1251_encoding(tmp_path: Path) -> None:
    source = tmp_path / "params.csv"
    source.write_bytes(
        "Ключевое слово;объем\nкупить слона;7\n".encode("cp1251")
    )

    info = importer.inspect_param_file(source, encoding="cp1251")
    assert info["columns"][0]["header"] == "Ключевое слово"
    assert info["rows"] == [["купить слона", 7]]

    with pytest.raises(importer.ImportFileError):
        importer.inspect_param_file(source)


def test_delimiter_default_is_semicolon_and_sniff_only_on_none(tmp_path: Path) -> None:
    source = _write_csv(tmp_path, "phrase,volume\none,1\ntwo,2\n")

    fixed = importer.inspect_param_file(source)
    assert len(fixed["columns"]) == 1
    assert fixed["columns"][0]["header"] == "phrase,volume"

    sniffed = importer.inspect_param_file(source, delimiter=None)
    assert [column["header"] for column in sniffed["columns"]] == ["phrase", "volume"]
    assert sniffed["rows"] == [["one", 1], ["two", 2]]


def test_read_param_rows_rejects_missing_columns(tmp_path: Path) -> None:
    source = _write_csv(tmp_path, "phrase;volume\none;1\n")

    with pytest.raises(importer.ImportFileError):
        importer.read_param_rows(source, phrase_column=5, param_columns={1: "P_N1"})
    with pytest.raises(importer.ImportFileError):
        importer.read_param_rows(source, phrase_column=0, param_columns={5: "P_N1"})
