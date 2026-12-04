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
