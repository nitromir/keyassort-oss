"""Background autocheck daemon tests (P2b 4.3)."""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from keyassort import autocheck
from keyassort.kap import KapProject
from keyassort.positions import PositionColumn, PositionStore
from keyassort.web.app import create_app


class FakeCollector:
    def collect_serp(self, phrases, **kwargs):  # type: ignore[no-untyped-def]
        return {
            text: ["https://other.example/a", "https://target.example/page"]
            for text in phrases
        }


def _seed(path: Path, *, enabled: str = "1") -> None:
    with KapProject(str(path)) as project:
        PositionStore(project).add_column(
            PositionColumn(name="CPS_1", url="https://target.example", top=10)
        )
        autocheck.save_columns(project.connection, 2, ["CPS_1"])
        values = {
            "AutoCollectEnabled": enabled,
            "AutoCollectTimeStart": "01.01.2000 10:00:00",
        }
        for day in autocheck.WEEKDAYS:
            values[f"AutoCollect{day}"] = "1"
        for key, value in values.items():
            project.connection.execute(
                "INSERT OR REPLACE INTO Properties (PropertyName, PropertyValue) "
                "VALUES (?, ?)",
                (key, value),
            )
        project.connection.commit()


def _daemon(path: Path, *, enabled: bool = True) -> autocheck.AutoCheckDaemon:
    return autocheck.AutoCheckDaemon(
        path,
        collector_for=lambda _project: (lambda _engine: FakeCollector()),
        enabled=enabled,
    )


def _positions(path: Path) -> int:
    connection = sqlite3.connect(str(path))
    try:
        return int(connection.execute("SELECT count(*) FROM Positions").fetchone()[0])
    finally:
        connection.close()


def _log(path: Path) -> list[str]:
    connection = sqlite3.connect(str(path))
    try:
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'Log'"
        ).fetchone() is None:
            return []
        return [
            str(row[0])
            for row in connection.execute("SELECT Message FROM Log ORDER BY Id")
        ]
    finally:
        connection.close()


def test_daemon_starts_and_stops_with_lifespan(kap_path: Path, tmp_path: Path) -> None:
    settings_db = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings_db).close()
    app = create_app(kap_path, settings_db=settings_db)
    assert app.state.autocheck_daemon.running is False
    with TestClient(app):
        assert app.state.autocheck_daemon.running is True
    assert app.state.autocheck_daemon.running is False


def test_tick_runs_due_check_and_logs(kap_path: Path) -> None:
    _seed(kap_path)
    daemon = _daemon(kap_path)
    moment = dt.datetime(2026, 12, 4, 10, 0)  # Friday

    result = daemon.tick(now=moment)
    assert result["status"] == "ok", result
    assert result["written"] > 0
    assert _positions(kap_path) == result["written"]
    assert any("Автопроверка" in message for message in _log(kap_path))


def test_tick_does_nothing_outside_schedule(kap_path: Path) -> None:
    _seed(kap_path)
    daemon = _daemon(kap_path)

    result = daemon.tick(now=dt.datetime(2026, 12, 4, 9, 0))
    assert result["status"] == "idle"
    assert result["code"] == "waiting"
    assert _positions(kap_path) == 0
    assert _log(kap_path) == []


def test_tick_respects_enabled_flags(kap_path: Path) -> None:
    _seed(kap_path)
    assert _daemon(kap_path, enabled=False).tick()["status"] == "disabled"

    connection = sqlite3.connect(str(kap_path))
    try:
        connection.execute(
            "UPDATE Properties SET PropertyValue = '0' "
            "WHERE PropertyName = 'AutoCollectEnabled'"
        )
        connection.commit()
    finally:
        connection.close()
    result = _daemon(kap_path).tick(now=dt.datetime(2026, 12, 4, 10, 0))
    assert result["status"] == "idle"
    assert result["code"] == "disabled"
    assert _positions(kap_path) == 0


def test_tick_skips_same_day_second_tick(kap_path: Path) -> None:
    _seed(kap_path)
    daemon = _daemon(kap_path)
    moment = dt.datetime(2026, 12, 4, 10, 0)

    first = daemon.tick(now=moment)
    assert first["written"] > 0
    second = daemon.tick(now=moment)
    assert second["status"] == "ok"
    assert second["written"] == 0
    assert second["skipped"] > 0
    assert _positions(kap_path) == first["written"]
