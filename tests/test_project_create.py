"""Vendor-compatible creation of a brand-new ``.kap`` project."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from keyassort.crypto import decrypt
from keyassort.kap import KapError, KapProject


def test_create_builds_full_vendor_schema(tmp_path: Path) -> None:
    target = tmp_path / "fresh.kap"
    project = KapProject.create(target)
    try:
        conn = project.connection
        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert len(tables) == 21
        assert {
            "ColumnsSettings",
            "ColumnsSettingsByTabs",
            "Positions",
            "RelevantURL",
            "PositionColumnsSettings",
            "AutoCollect",
            "Log",
            "PhrasesWordstat",
            "PhraseYandexIds",
            "ListUrls",
            "StopWords",
            "StopWordsTab",
        } <= tables
        indexes = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' "
                "AND name NOT LIKE 'sqlite_autoindex%' AND name NOT LIKE 'ka_%'"
            )
        }
        assert "idxUrl" in indexes
        assert "idxTabResTable" in indexes
        assert len(indexes) == 16

        assert conn.execute("SELECT count(*) FROM Properties").fetchone()[0] == 24
        assert conn.execute("SELECT count(*) FROM ColumnsSettings").fetchone()[0] == 7
        assert conn.execute("SELECT count(*) FROM ColumnsSettingsByTabs").fetchone()[0] == 14
        assert conn.execute("SELECT count(*) FROM Tabs").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM ListUrls").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM UrlsAll").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM Clusters").fetchone()[0] == 0

        root = conn.execute(
            "SELECT parentID, isGroup, NameGroup, Phrase, SortOrder, idTab FROM ResTable"
        ).fetchone()
        assert tuple(root) == (0, 1, root[2], "", 1, 2)
        assert decrypt(str(root[2])) == "Новая категория"
        assert conn.execute("SELECT PropertyValue FROM Properties WHERE PropertyName = 'CntTOP'").fetchone()[0] == "10"
    finally:
        project.close()

    reopened = KapProject(target)
    try:
        assert reopened.info() is not None
        assert reopened.tree(tab="results")[0].name == "Новая категория"
        assert reopened.tree(tab="clusters") == []
    finally:
        reopened.close()


def test_create_refuses_existing_file_and_can_overwrite(tmp_path: Path) -> None:
    target = tmp_path / "fresh.kap"
    target.write_bytes(b"not a database")
    with pytest.raises(KapError):
        KapProject.create(target)
    assert target.read_bytes() == b"not a database"

    project = KapProject.create(target, overwrite=True)
    try:
        assert project.connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
        ).fetchone()[0] == 21
    finally:
        project.close()


def test_create_is_readable_by_raw_sqlite(tmp_path: Path) -> None:
    target = tmp_path / "fresh.kap"
    KapProject.create(target).close()
    conn = sqlite3.connect(str(target))
    try:
        assert conn.execute("PRAGMA page_size").fetchone()[0] == 4096
        assert conn.execute("PRAGMA encoding").fetchone()[0] == "UTF-8"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    finally:
        conn.close()


def test_create_matches_fresh_oracle_project(tmp_path: Path) -> None:
    """Every row and the schema text match ``oracle-empty.kap``.

    The fixture is a project created by KeyAssort's ``Файл → Создать новый
    проект`` and closed before any import.  The only difference is the two
    ``Log`` rows the oracle appends when it opens a project; our create path
    does not log, so ``Log`` and its ``sqlite_sequence`` entry are skipped.
    """
    oracle_path = Path(__file__).parent / "fixtures" / "kap" / "oracle-empty.kap"
    target = tmp_path / "fresh.kap"
    KapProject.create(target).close()

    ours = sqlite3.connect(str(target))
    oracle = sqlite3.connect(f"file:{oracle_path.as_posix()}?mode=ro", uri=True)
    try:
        tables = [
            str(row[0])
            for row in oracle.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        assert tables
        for table in tables:
            if table == "Log":
                continue
            assert ours.execute(f'SELECT * FROM "{table}"').fetchall() == oracle.execute(
                f'SELECT * FROM "{table}"'
            ).fetchall(), table

        def sequence(conn: sqlite3.Connection) -> list[tuple[str, int]]:
            return [
                (str(row[0]), int(row[1]))
                for row in conn.execute("SELECT name, seq FROM sqlite_sequence")
                if row[0] != "Log"
            ]

        assert sequence(ours) == sequence(oracle)

        def schema(conn: sqlite3.Connection) -> dict[str, str]:
            return {
                str(row[0]): str(row[1]).replace("\r\n", "\n")
                for row in conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL"
                )
            }

        assert schema(ours) == schema(oracle)
        for pragma in ("page_size", "encoding", "user_version", "journal_mode"):
            assert ours.execute(f"PRAGMA {pragma}").fetchone()[0] == oracle.execute(
                f"PRAGMA {pragma}"
            ).fetchone()[0], pragma
    finally:
        ours.close()
        oracle.close()
