"""Tests for the low-level database helpers."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from keyassort import db
from keyassort.kap import KapProject


def test_normalize_tab() -> None:
    assert db.normalize_tab("results") == "results"
    assert db.normalize_tab("RES") == "results"
    assert db.normalize_tab("clusters") == "clusters"
    assert db.normalize_tab(None) == "results"
    with pytest.raises(db.KapDatabaseError):
        db.normalize_tab("nope")


def test_table_for_tab() -> None:
    assert db.table_for_tab("results") == "ResTable"
    assert db.table_for_tab("clusters") == "Clusters"
    assert db.tab_id_for_tab("results") == 2
    assert db.tab_id_for_tab("clusters") == 1


def test_backup_paths_are_unique(tmp_path: Path) -> None:
    target = tmp_path / "project.kap"
    target.write_bytes(b"data")
    first = db.make_backup(target)
    second = db.make_backup(target)
    assert first.exists() and second.exists()
    assert first != second
    assert first.name.startswith("project.kap.bak-")
    tagged = db.make_backup(target, "split")
    assert tagged.name.startswith("project.kap.bak-split-")


def test_open_missing_project(tmp_path: Path) -> None:
    with pytest.raises(db.KapDatabaseError):
        db.open_connection(tmp_path / "missing.kap")


def test_readonly_connection_rejects_writes(kap_path: Path) -> None:
    conn = db.open_connection(kap_path, readonly=True)
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('x', 'y')")
    finally:
        conn.close()


def test_transaction_rolls_back(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        conn = project.connection
        with pytest.raises(ValueError):
            with db.transaction(conn):
                conn.execute("INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('t', '1')")
                raise ValueError("boom")
        assert conn.execute("SELECT count(*) FROM Properties WHERE PropertyName = 't'").fetchone()[0] == 0
        with db.transaction(conn):
            conn.execute("INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('t', '1')")
        assert conn.execute("SELECT count(*) FROM Properties WHERE PropertyName = 't'").fetchone()[0] == 1


def test_missing_tables_detection(tmp_path: Path) -> None:
    path = tmp_path / "empty.kap"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE ResTable (id INTEGER)")
    conn.commit()
    assert db.missing_tables(conn) == ["Phrases", "ParValueImp", "Clusters", "Properties"]
    conn.close()
