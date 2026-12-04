"""Explicit header, encoding and delimiter behaviour (T-05)."""

from __future__ import annotations

from pathlib import Path

import pytest

from keyassort import importer


def _write_bytes(tmp_path: Path, text: str, encoding: str) -> Path:
    target = tmp_path / "params.csv"
    target.write_bytes(text.encode(encoding))
    return target


def test_key_word_header_is_never_a_phrase(tmp_path: Path) -> None:
    source = _write_bytes(
        tmp_path, "Ключевое слово\nкупить слона\n", "utf-8"
    )

    assert importer.read_phrases(source, header=True) == ["купить слона"]
    rows = importer.read_param_rows(source, phrase_column=0, param_columns={}, header=True)
    assert rows == [{"phrase": "купить слона", "params": {}}]


def test_arbitrary_header_skipped_only_when_explicit(tmp_path: Path) -> None:
    source = _write_bytes(
        tmp_path,
        "Произвольный заголовок;volume\nкупить слона;10\n",
        "utf-8",
    )

    assert importer.read_phrases(source, header=True) == ["купить слона"]
    info = importer.inspect_param_file(source, header=True)
    assert info["columns"][0]["header"] == "Произвольный заголовок"
    assert info["rows"] == [["купить слона", 10]]

    # Без явного флага остаётся старая эвристика: неизвестная шапка = фраза.
    assert importer.read_phrases(source) == ["Произвольный заголовок", "купить слона"]


def test_file_without_header_uses_first_row_as_data(tmp_path: Path) -> None:
    source = _write_bytes(tmp_path, "первая фраза\nвторая фраза\n", "utf-8")

    assert importer.read_phrases(source, header=False) == [
        "первая фраза",
        "вторая фраза",
    ]
    assert importer.read_phrases(source, header=True) == ["вторая фраза"]

    info = importer.inspect_param_file(source, header=False)
    assert info["columns"][0]["header"] == "Column1"
    assert info["rows"] == [["первая фраза"], ["вторая фраза"]]


def test_utf16_encoding(tmp_path: Path) -> None:
    source = _write_bytes(
        tmp_path,
        "Ключевое слово;объем\nкупить слона;4\n",
        "utf-16",
    )

    info = importer.inspect_param_file(source, encoding="utf-16")
    assert info["columns"][0]["header"] == "Ключевое слово"
    assert info["rows"] == [["купить слона", 4]]

    assert importer.read_phrases(source, encoding="utf-16", header=True) == [
        "купить слона"
    ]
    rows = importer.read_param_rows(
        source, phrase_column=0, param_columns={1: "P_N1"}, encoding="utf-16"
    )
    assert rows == [{"phrase": "купить слона", "params": {"P_N1": 4.0}}]


def test_cp1251_encoding(tmp_path: Path) -> None:
    source = _write_bytes(
        tmp_path,
        "Ключевое слово;объем\nкупить слона;4\n",
        "cp1251",
    )

    assert importer.read_phrases(source, encoding="cp1251", header=True) == [
        "купить слона"
    ]
    rows = importer.read_param_rows(
        source, phrase_column=0, param_columns={1: "P_N1"}, encoding="cp1251"
    )
    assert rows == [{"phrase": "купить слона", "params": {"P_N1": 4.0}}]


def test_semicolon_is_default_delimiter(tmp_path: Path) -> None:
    source = _write_bytes(
        tmp_path,
        "Ключевое слово;объем\nкупить слона, большого;4\n",
        "utf-8",
    )

    info = importer.inspect_param_file(source)
    assert len(info["columns"]) == 2
    assert info["rows"] == [["купить слона, большого", 4]]

    rows = importer.read_param_rows(source, phrase_column=0, param_columns={1: "P_N1"})
    assert rows[0]["phrase"] == "купить слона, большого"


def test_invalid_encoding_is_reported(tmp_path: Path) -> None:
    source = _write_bytes(tmp_path, "Ключевое слово\nфраза\n", "cp1251")

    with pytest.raises(importer.ImportFileError):
        importer.read_phrases(source, encoding="utf-8", header=True)
