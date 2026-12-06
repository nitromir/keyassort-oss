"""Unit tests for the automatic position-check consumer (POS-07)."""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path

import pytest

from keyassort import autocheck, crypto
from keyassort.positions import PositionColumn, PositionStore


def test_parse_time_accepts_vendor_and_short_forms() -> None:
    assert autocheck.parse_time("01.01.2000 09:30:00") == dt.time(9, 30)
    assert autocheck.parse_time("2026-12-04 18:05") == dt.time(18, 5)
    assert autocheck.parse_time("07:15") == dt.time(7, 15)
    assert autocheck.parse_time("") is None
    assert autocheck.parse_time("not a time") is None


def test_schedule_state_due_and_next_run() -> None:
    friday_morning = dt.datetime(2026, 12, 4, 10, 0)  # Friday
    friday_early = dt.datetime(2026, 12, 4, 9, 0)

    due = autocheck.schedule_state(
        autocheck.AutoCheckSettings(
            enabled=True,
            time=dt.time(9, 30),
            weekdays=frozenset({4}),
            columns=("CPS_1",),
        ),
        friday_morning,
    )
    assert due.due is True
    assert due.code == "due"
    assert due.next_run == dt.datetime(2026, 12, 11, 9, 30)

    waiting = autocheck.schedule_state(
        autocheck.AutoCheckSettings(
            enabled=True,
            time=dt.time(9, 30),
            weekdays=frozenset({4}),
            columns=("CPS_1",),
        ),
        friday_early,
    )
    assert waiting.due is False
    assert "Время" in waiting.reason
    assert waiting.next_run == dt.datetime(2026, 12, 4, 9, 30)

    wrong_day = autocheck.schedule_state(
        autocheck.AutoCheckSettings(
            enabled=True,
            time=dt.time(9, 30),
            weekdays=frozenset({0}),
            columns=("CPS_1",),
        ),
        friday_morning,
    )
    assert wrong_day.due is False
    assert "день" in wrong_day.reason
    assert wrong_day.next_run == dt.datetime(2026, 12, 7, 9, 30)

    disabled = autocheck.schedule_state(
        autocheck.AutoCheckSettings(enabled=False), friday_morning
    )
    assert disabled.code == "disabled"
    assert disabled.next_run is None


def test_save_global_settings_encrypts_only_autocollect(project, tmp_path: Path) -> None:
    settings_db = tmp_path / "SettingsDB.db"
    connection = sqlite3.connect(settings_db)
    connection.execute(
        "CREATE TABLE Params (ParamName TEXT NOT NULL PRIMARY KEY, ParamValue TEXT)"
    )
    connection.commit()
    connection.close()

    saved = autocheck.save_global_settings(
        settings_db,
        [
            ("AutoCollectEnabled", "1"),
            ("AutoCollectTimeStart", "01.01.2000 09:30:00"),
            ("Unrelated", "kept out"),
        ],
    )
    assert saved is True
    connection = sqlite3.connect(settings_db)
    try:
        rows = dict(connection.execute("SELECT ParamName, ParamValue FROM Params"))
    finally:
        connection.close()
    assert crypto.decrypt_text(rows["AutoCollectEnabled"]) == "1"
    assert (
        crypto.decrypt_text(rows["AutoCollectTimeStart"]) == "01.01.2000 09:30:00"
    )
    assert "Unrelated" not in rows


def test_save_columns_keeps_other_tabs(project) -> None:
    """AUTO-02: two right tabs keep independent AutoCollect column sets."""
    store = PositionStore(project)
    store.add_column(PositionColumn(name="CPS_1"))
    store.add_column(PositionColumn(name="CPS_2"))
    autocheck.save_columns(project.connection, 2, ["CPS_1"])
    autocheck.save_columns(project.connection, 3, ["CPS_2"])
    assert autocheck.columns_by_tab(project.connection) == {
        2: ["CPS_1"],
        3: ["CPS_2"],
    }
    autocheck.save_columns(project.connection, 2, [])
    assert autocheck.columns_by_tab(project.connection) == {3: ["CPS_2"]}


def test_run_autocheck_writes_positions_log_and_skips_same_day(project) -> None:
    store = PositionStore(project)
    store.add_column(
        PositionColumn(name="CPS_1", url="https://target.example", top=10)
    )
    autocheck.save_columns(project.connection, 2, ["CPS_1"])

    class FakeCollector:
        def collect_serp(self, phrases, **kwargs):  # type: ignore[no-untyped-def]
            return {
                text: ["https://other.example/a", "https://target.example/page"]
                for text in phrases
            }

    settings = autocheck.AutoCheckSettings(
        enabled=True,
        time=dt.time(0, 0),
        weekdays=frozenset({0, 1, 2, 3, 4, 5, 6}),
        columns=("CPS_1",),
        tab_id=2,
    )
    moment = dt.datetime(2026, 12, 4, 10, 0)
    first = autocheck.run_autocheck(
        project, lambda _engine: FakeCollector(), settings, now=moment
    )
    assert first.written > 0
    assert first.phrases > 0
    connection = project.connection
    positions = connection.execute(
        "SELECT COUNT(*), SUM(Value > 0) FROM Positions WHERE NameIn = 'CPS_1'"
    ).fetchone()
    assert int(positions[0]) == first.written
    assert int(positions[1]) > 0
    log_count = connection.execute("SELECT COUNT(*) FROM Log").fetchone()[0]
    message = connection.execute(
        "SELECT Message FROM Log ORDER BY Id DESC LIMIT 1"
    ).fetchone()[0]
    assert "Автопроверка" in message

    second = autocheck.run_autocheck(
        project, lambda _engine: FakeCollector(), settings, now=moment
    )
    assert second.written == 0
    assert second.skipped > 0
    assert connection.execute("SELECT COUNT(*) FROM Log").fetchone()[0] == log_count

    with pytest.raises(autocheck.AutoCheckError, match="выключена"):
        autocheck.run_autocheck(
            project,
            lambda _engine: FakeCollector(),
            autocheck.AutoCheckSettings(
                enabled=False,
                time=dt.time(0, 0),
                weekdays=frozenset({0, 1, 2, 3, 4, 5, 6}),
                columns=("CPS_1",),
            ),
            now=moment,
        )

    # Clearing the list in the dialog must remove the AutoCollect rows.
    autocheck.save_columns(project.connection, 2, [])
    assert connection.execute("SELECT COUNT(*) FROM AutoCollect").fetchone()[0] == 0
