"""Regression tests for the P0 performance fixes.

The tests assert the *mechanisms* described in ``docs/audit/stack-fit.md``
§8 (indexes, cached aggregation, streaming export, FTS5 sidecar) instead of
wall-clock times, so they stay stable on slow CI machines.  The measured
numbers live in the audit document.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pytest

from _kap_fixture import SCHEMA
from keyassort import db
from keyassort.crypto import encrypt
from keyassort.kap import KapProject

PERF_INDEX_NAMES = {name for name, _, _ in db.PERFORMANCE_INDEXES}


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def _index_names(project: KapProject) -> set[str]:
    return {
        str(row[0])
        for row in project.connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
    }


def _build_seeded_project(path: Path, count: int) -> Path:
    """Create a project with ``count`` phrases in one group.

    Raw SQL seeding keeps the fixture fast and independent of the import path
    under test elsewhere.
    """
    conn = sqlite3.connect(str(path))
    try:
        for statement in SCHEMA:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('VersionProjectDB', '16')"
        )
        conn.execute("INSERT INTO Tabs (Name, TypeTab, Position) VALUES ('Вкладка', 0, 0)")
        conn.execute("INSERT INTO Tabs (Name, TypeTab, Position) VALUES ('Вкладка', 1, 0)")
        group_name = encrypt("bulk")
        group_id = int(
            conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
                "Disabled, SortOrder, idUrlSite, idTab, Comment) "
                "VALUES (0, 1, ?, ?, 0, -1, 0, 1, -1, 2, '')",
                (group_name, group_name),
            ).lastrowid
        )
        rows = [
            (index, encrypt(f"bulk phrase {index:05d}")) for index in range(1, count + 1)
        ]
        conn.executemany(
            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, idTab, SortOrder) "
            "VALUES (?, ?, -1, 0, 1, ?)",
            [(phrase_id, cipher, phrase_id) for phrase_id, cipher in rows],
        )
        conn.executemany(
            "INSERT INTO ParValueImp (ID, Phrase, P_S1, P_S2, P_S3, P_S4, P_N1) "
            "VALUES (?, ?, 'Low', 'US', 'en', 'topic', ?)",
            [(phrase_id, cipher, float(phrase_id)) for phrase_id, cipher in rows],
        )
        conn.executemany(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
            "Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, 2, '')",
            [(group_id, cipher, phrase_id, phrase_id - 1) for phrase_id, cipher in rows],
        )
        conn.commit()
        return path
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# indexes
# ---------------------------------------------------------------------------
def test_performance_indexes_are_explicit_opt_in(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        conn = project.connection
        # Opening must not add ka_* objects: vendor files stay byte-identical.
        assert not PERF_INDEX_NAMES & _index_names(project)
        created = db.ensure_performance_indexes(conn)
        assert set(created) == PERF_INDEX_NAMES
        names = _index_names(project)
        for name, _table, columns in db.PERFORMANCE_INDEXES:
            assert name in names
            indexed = [
                str(row["name"]) for row in conn.execute(f'PRAGMA index_info("{name}")')
            ]
            assert indexed == [column.strip() for column in columns.split(",")]
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        # Idempotent: a second call finds every index already present.
        assert db.ensure_performance_indexes(conn) == []


def test_readonly_open_does_not_create_indexes(tmp_path: Path) -> None:
    path = _build_seeded_project(tmp_path / "readonly.kap", 10)
    with KapProject(path, readonly=True) as project:
        assert not PERF_INDEX_NAMES & _index_names(project)
    with KapProject(path) as project:
        assert not PERF_INDEX_NAMES & _index_names(project)
        db.ensure_performance_indexes(project.connection)
        assert PERF_INDEX_NAMES <= _index_names(project)


# ---------------------------------------------------------------------------
# language aggregation cache
# ---------------------------------------------------------------------------
def test_language_counts_are_cached_and_invalidated(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        first = project._group_language_counts()
        assert project._group_language_counts() is first
        agency = _group_id(project, "agency")
        victim = next(
            phrase
            for phrase in project.phrases(group_id=agency)
            if phrase.language == "en"
        )
        project.delete_phrase(victim.row_id)
        second = project._group_language_counts()
        assert second is not first
        assert second[agency]["en"] == first[agency]["en"] - 1


# ---------------------------------------------------------------------------
# search sidecar
# ---------------------------------------------------------------------------
def test_fts_search_finds_phrase_and_invalidates_on_write(kap_path: Path) -> None:
    sidecar = kap_path.with_name(kap_path.name + ".fts")
    with KapProject(kap_path) as project:
        found = project.phrases(search="crm for agency", limit=10)
        assert [phrase.text for phrase in found] == ["crm for agency"]
        assert sidecar.exists()

        agency = _group_id(project, "agency")
        row_id = project.add_phrase(agency, "quantum flux capacitor")
        assert [phrase.text for phrase in project.phrases(search="flux capacitor")] == [
            "quantum flux capacitor"
        ]

        project.delete_phrase(row_id)
        assert project.phrases(search="flux capacitor") == []


def test_cluster_search_uses_fts(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        found = project.phrases(tab="clusters", search="cluster phrase", limit=10)
        assert {phrase.text for phrase in found} == {
            "cluster phrase one",
            "cluster phrase two",
        }


def test_search_falls_back_to_scan_without_fts(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        project._fts_disabled = True
        assert [phrase.text for phrase in project.phrases(search="crm for agency")] == [
            "crm for agency"
        ]
        assert project.phrases(search="no such phrase anywhere") == []
        # Needles shorter than the trigram minimum always use the scan path.
        assert len(project.phrases(search="cr", limit=100)) >= 8


# ---------------------------------------------------------------------------
# streaming export
# ---------------------------------------------------------------------------
def test_streaming_csv_export_row_count_5k(tmp_path: Path) -> None:
    path = _build_seeded_project(tmp_path / "bulk.kap", 5000)
    target = tmp_path / "export.csv"
    with KapProject(path) as project:
        assert project.export_csv(target) == 5000
    with target.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 5000
    assert rows[0]["phrase"] == "bulk phrase 00001"
    assert rows[-1]["phrase"] == "bulk phrase 05000"
    assert {row["language"] for row in rows} == {"en"}


def test_csv_export_streams_without_phrase_objects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _build_seeded_project(tmp_path / "stream.kap", 200)
    with KapProject(path) as project:
        def fail(*args: object, **kwargs: object) -> None:
            raise AssertionError("export must stream from a cursor, not call phrases()")

        monkeypatch.setattr(project, "phrases", fail)
        assert project.export_csv(tmp_path / "out.csv") == 200


def test_xlsx_export_uses_write_only_mode(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    path = _build_seeded_project(tmp_path / "xlsx.kap", 100)
    target = tmp_path / "out.xlsx"
    with KapProject(path) as project:
        assert project.export_xlsx(target) == 100
    workbook = openpyxl.load_workbook(target, read_only=True)
    try:
        rows = list(workbook.active.iter_rows(values_only=True))
    finally:
        workbook.close()
    assert len(rows) == 101
    assert rows[0][0] == "group_id"


# ---------------------------------------------------------------------------
# real project compatibility
# ---------------------------------------------------------------------------
def test_real_project_copy_keeps_integrity(real_kap_path: Path) -> None:
    with KapProject(real_kap_path) as project:
        db.ensure_performance_indexes(project.connection)
        assert PERF_INDEX_NAMES <= _index_names(project)
        report = project.validate()
        assert report["integrity_check"] == "ok"
        assert report["foreign_key_check"] == []
