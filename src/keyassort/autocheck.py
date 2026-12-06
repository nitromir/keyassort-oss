"""Automatic position checks (POS-07 / ``AutoCollect*``).

Reverse-engineering notes
-------------------------
The vendor stores the schedule in ``Properties`` under ``AutoCollectEnabled``,
``AutoCollectTimeStart`` and ``AutoCollectMonday``..``AutoCollectSunday``
(``9`` keys, documented in ``docs/kap-format.md`` §4.7) and the columns to
check in the ``AutoCollect`` table (``NameIn``, ``TabId``).  The values are
also written to the global ``SettingsDB.Params`` because
``AutoCollectSettings`` uses ``Parameter<T>`` with ``saveInProject: true``;
``Parameter<T>.SaveToDb`` writes both copies.  ``AutoCollectSettings``
metadata shows ``Enabled``, ``TimeStart``, ``DaysOfWeek`` and ``ColumnsList``;
``Scheduler`` metadata shows a next-run calculation over the enabled
weekdays, a per-column lookup against ``ColumnsSettings`` (``ColumnKA``) and
the ``RunTasksCore`` loop.  The method bodies are ILProtector stubs, so the
exact timer/threading design is not recoverable.

What this module implements, and the ceiling
--------------------------------------------
* The schedule *consumer*: ``schedule_state`` returns the next run, whether
  the configured slot is due now and a human-readable refusal reason.
* The collection consumer: ``run_autocheck`` honours the configured columns,
  per-column engine, skips phrases already checked on the same day
  (``PositionsDAL.PositionExists`` semantics), writes ``Positions`` and
  appends a ``Log`` row like the vendor ``LogDAL``.
* There is **no background daemon**.  A browser cannot keep a timer alive when
  the page is closed and a web process must not invent vendor threading
  semantics that the protected assembly hides.  The UI therefore exposes the
  consumer as an explicit "run now" action; a real scheduler can call
  ``run_autocheck`` from cron/Windows Task Scheduler.  That is the ceiling to
  name in the docs.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from keyassort import crypto, db, settingsdb
from keyassort.positions import PositionStore

WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
LOG_VERSION = "3.2.5"
LOG_LIMIT = 1000

_TIME_FORMATS = (
    "%d.%m.%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%Y-%m-%d %H:%M",
    "%H:%M:%S",
    "%H:%M",
)


class AutoCheckError(Exception):
    """The configured schedule or the project refuses an automatic run."""


@dataclass(frozen=True)
class AutoCheckSettings:
    """The vendor ``AutoCollectSettings`` subset that drives the collector."""

    enabled: bool = False
    time: dt.time | None = None
    weekdays: frozenset[int] = frozenset()
    columns: tuple[str, ...] = ()
    tab_id: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "time": self.time.strftime("%H:%M") if self.time else "",
            "weekdays": [WEEKDAYS[index] for index in sorted(self.weekdays)],
            "columns": list(self.columns),
            "tab_id": self.tab_id,
        }


@dataclass(frozen=True)
class ScheduleState:
    """Result of evaluating the schedule at one instant."""

    due: bool
    next_run: dt.datetime | None
    reason: str
    code: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "due": self.due,
            "next_run": (
                self.next_run.strftime("%Y-%m-%dT%H:%M:%S")
                if self.next_run is not None
                else None
            ),
            "reason": self.reason,
            "code": self.code,
        }


@dataclass(frozen=True)
class AutoCheckResult:
    columns: tuple[str, ...]
    phrases: int
    written: int
    skipped: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "columns": list(self.columns),
            "phrases": self.phrases,
            "written": self.written,
            "skipped": self.skipped,
        }


def parse_time(value: Any) -> dt.time | None:
    """Parse ``AutoCollectTimeStart`` (vendor default ``01.01.2000 00:00:00``)."""
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in _TIME_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt).time().replace(microsecond=0)
        except ValueError:
            continue
    return None


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def read_settings(conn: sqlite3.Connection) -> AutoCheckSettings:
    """Read the ``AutoCollect*`` properties and the ``AutoCollect`` table."""
    properties: dict[str, str] = {}
    if db.table_exists(conn, "Properties"):
        try:
            rows = conn.execute(
                "SELECT PropertyName, PropertyValue FROM Properties "
                "WHERE PropertyName LIKE 'AutoCollect%'"
            ).fetchall()
        except sqlite3.Error:
            rows = []
        properties = {str(row[0]): str(row[1] or "") for row in rows}

    weekdays = frozenset(
        index for index, name in enumerate(WEEKDAYS)
        if _truthy(properties.get(f"AutoCollect{name}"))
    )
    columns: list[str] = []
    tab_id: int | None = None
    if db.table_exists(conn, "AutoCollect"):
        try:
            rows = conn.execute(
                "SELECT NameIn, TabId FROM AutoCollect ORDER BY rowid"
            ).fetchall()
        except sqlite3.Error:
            rows = []
        for row in rows:
            name = str(row[0] or "").strip()
            if name and name not in columns:
                columns.append(name)
            if tab_id is None and row[1] is not None:
                tab_id = int(row[1])
    return AutoCheckSettings(
        enabled=_truthy(properties.get("AutoCollectEnabled")),
        time=parse_time(properties.get("AutoCollectTimeStart")),
        weekdays=weekdays,
        columns=tuple(columns),
        tab_id=tab_id,
    )


def _next_run(settings: AutoCheckSettings, now: dt.datetime) -> dt.datetime | None:
    if settings.time is None or not settings.weekdays:
        return None
    for offset in range(0, 8):
        day = (now + dt.timedelta(days=offset)).date()
        if day.weekday() not in settings.weekdays:
            continue
        candidate = dt.datetime.combine(day, settings.time)
        if candidate > now:
            return candidate
    return None


def schedule_state(
    settings: AutoCheckSettings, now: dt.datetime | None = None
) -> ScheduleState:
    """Evaluate the vendor schedule at ``now`` (local naive time)."""
    moment = now or dt.datetime.now()
    if not settings.enabled:
        return ScheduleState(False, None, "Автопроверка выключена", "disabled")
    if not settings.weekdays:
        return ScheduleState(False, None, "Не выбраны дни проверки", "no-days")
    if settings.time is None:
        return ScheduleState(False, None, "Не задано время проверки", "no-time")
    if not settings.columns:
        return ScheduleState(
            False, None, "Не выбраны столбцы автопроверки", "no-columns"
        )

    today = moment.date()
    slot = dt.datetime.combine(today, settings.time)
    if today.weekday() in settings.weekdays and moment >= slot:
        return ScheduleState(True, _next_run(settings, moment), "", "due")

    reason = (
        "Сегодня не выбран день проверки"
        if today.weekday() not in settings.weekdays
        else "Время проверки ещё не наступило"
    )
    return ScheduleState(False, _next_run(settings, moment), reason, "waiting")


def available_columns(project: Any) -> list[str]:
    """Position columns that can be collected (settings row or stored data)."""
    conn = project.connection
    names: list[str] = []
    if db.table_exists(conn, "PositionColumnsSettings"):
        try:
            for row in conn.execute(
                "SELECT NameIn FROM PositionColumnsSettings ORDER BY NameIn"
            ):
                name = str(row[0] or "").strip()
                if name and name not in names:
                    names.append(name)
        except sqlite3.Error:
            pass
    if db.table_exists(conn, "Positions"):
        try:
            for row in conn.execute(
                "SELECT DISTINCT NameIn FROM Positions ORDER BY NameIn"
            ):
                name = str(row[0] or "").strip()
                if name and name not in names:
                    names.append(name)
        except sqlite3.Error:
            pass
    return names


def validate_columns(conn: sqlite3.Connection, names: Iterable[str]) -> list[str]:
    """Return the cleaned list or raise when a name has no position settings."""
    selected = [str(name).strip() for name in names if str(name).strip()]
    selected = list(dict.fromkeys(selected))
    if not selected:
        return []
    if not db.table_exists(conn, "PositionColumnsSettings"):
        raise ValueError("В проекте нет столбцов позиций")
    marks = ",".join("?" for _ in selected)
    known = {
        str(row[0])
        for row in conn.execute(
            f"SELECT NameIn FROM PositionColumnsSettings WHERE NameIn IN ({marks})",
            selected,
        )
    }
    unknown = [name for name in selected if name not in known]
    if unknown:
        raise ValueError("Неизвестный столбец позиций: " + ", ".join(unknown))
    return selected


def columns_by_tab(conn: sqlite3.Connection) -> dict[int, list[str]]:
    """Selected position columns per project tab (``AutoCollect.TabId``)."""
    result: dict[int, list[str]] = {}
    if not db.table_exists(conn, "AutoCollect"):
        return result
    try:
        rows = conn.execute(
            "SELECT NameIn, TabId FROM AutoCollect ORDER BY rowid"
        ).fetchall()
    except sqlite3.Error:
        return result
    for row in rows:
        name = str(row[0] or "").strip()
        if not name:
            continue
        tab_id = int(row[1] or 0)
        bucket = result.setdefault(tab_id, [])
        if name not in bucket:
            bucket.append(name)
    return result


def save_columns(conn: sqlite3.Connection, tab_id: int, names: Iterable[str]) -> list[str]:
    """Replace the ``AutoCollect`` column list of one tab.

    The vendor settings dialog keeps a page per project tab
    (``tabControlAutoCollect``) and ``AutoCollectDAL`` stores ``NameIn`` +
    ``TabId`` per row.  Other tabs' rows are preserved, so two right tabs can
    keep their own column sets while the schedule stays project-wide.
    """
    selected = validate_columns(conn, names)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS AutoCollect (NameIn TEXT, TabId INTEGER)"
    )
    conn.execute("DELETE FROM AutoCollect WHERE TabId = ?", (int(tab_id),))
    conn.executemany(
        "INSERT INTO AutoCollect (NameIn, TabId) VALUES (?, ?)",
        [(name, int(tab_id)) for name in selected],
    )
    conn.commit()
    return selected


def save_global_settings(
    settings_db_path: str | Path, properties: Iterable[tuple[str, str]]
) -> bool:
    """Mirror ``AutoCollect*`` properties into ``SettingsDB.Params``."""
    values = {
        key: value
        for key, value in properties
        if str(key).startswith("AutoCollect")
    }
    if not values:
        return False
    return settingsdb.write_params(settings_db_path, values)


def _visible_phrases(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    if not db.table_exists(conn, "Phrases"):
        return []
    try:
        rows = conn.execute(
            "SELECT Id, Phrase FROM Phrases WHERE Visible = 1 ORDER BY Id"
        ).fetchall()
    except sqlite3.Error:
        return []
    result: list[tuple[int, str]] = []
    for row in rows:
        text = crypto.decrypt_cached(str(row[1] or ""))
        if text:
            result.append((int(row[0]), text))
    return result


def _checked_today(conn: sqlite3.Connection, column: str, day: str) -> set[int]:
    if not db.table_exists(conn, "Positions"):
        return set()
    try:
        rows = conn.execute(
            "SELECT DISTINCT PhraseId FROM Positions "
            "WHERE NameIn = ? AND Date LIKE ?",
            (column, day + "%"),
        ).fetchall()
    except sqlite3.Error:
        return set()
    return {int(row[0]) for row in rows if row[0] is not None}


def _append_log(conn: sqlite3.Connection, message: str, now: dt.datetime) -> None:
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS Log ("
            "Id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "Message TEXT DEFAULT '' NOT NULL, "
            "Proxy TEXT DEFAULT '' NOT NULL, "
            "Time TEXT DEFAULT '' NOT NULL, "
            "Version TEXT DEFAULT '' NOT NULL)"
        )
        conn.execute(
            "INSERT INTO Log (Message, Proxy, Time, Version) VALUES (?, '', ?, ?)",
            (
                message,
                now.strftime("%d.%m.%Y %H:%M:%S"),
                LOG_VERSION,
            ),
        )
        conn.execute(
            "DELETE FROM Log WHERE Id NOT IN "
            "(SELECT Id FROM Log ORDER BY Id DESC LIMIT ?)",
            (LOG_LIMIT,),
        )
    except sqlite3.Error:
        return


def run_autocheck(
    project: Any,
    collector_for: Callable[[str], Any],
    settings: AutoCheckSettings,
    *,
    now: dt.datetime | None = None,
    force: bool = False,
) -> AutoCheckResult:
    """Run one automatic position check for the configured columns.

    ``collector_for`` returns an XMLRiver-like collector for the engine of a
    column (``google``/``yandex``); the app builds them from the same
    credentials the manual «Проверка позиций» uses.  ``force`` bypasses the
    schedule for an explicit manual run; without it a disabled schedule or a
    not-yet-due slot raises :class:`AutoCheckError` and writes nothing.
    """
    moment = now or dt.datetime.now()
    state = schedule_state(settings, moment)
    if not force and not state.due:
        raise AutoCheckError(state.reason or "Автопроверка недоступна")
    if not settings.columns:
        raise AutoCheckError("Не выбраны столбцы автопроверки")

    conn = project.connection
    configured = set(available_columns(project))
    missing = [name for name in settings.columns if name not in configured]
    if missing:
        raise AutoCheckError(
            "Столбцы автопроверки не настроены: " + ", ".join(missing)
        )

    phrases = _visible_phrases(conn)
    if not phrases:
        raise AutoCheckError("Нет видимых фраз для проверки")

    store = PositionStore(project)
    day = moment.strftime("%Y-%m-%d")
    written = 0
    skipped = 0
    checked_ids: set[int] = set()
    try:
        for column in settings.columns:
            done = _checked_today(conn, column, day)
            eligible = [
                (phrase_id, text)
                for phrase_id, text in phrases
                if phrase_id not in done
            ]
            skipped += len(phrases) - len(eligible)
            if not eligible:
                continue
            checked_ids.update(phrase_id for phrase_id, _text in eligible)
            texts = list(dict.fromkeys(text for _phrase_id, text in eligible))
            engine = store.engine_for(column) or "google"
            collector = collector_for(engine)
            written += store.check(collector, column, texts, now=moment)
        if written:
            _append_log(
                conn,
                f"Автопроверка позиций: столбцов {len(settings.columns)}, "
                f"фраз {len(checked_ids)}, записей {written}",
                moment,
            )
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - the log must record every failure
        _append_log(conn, f"Автопроверка позиций: ошибка: {exc}", moment)
        with_context = getattr(conn, "commit", None)
        if with_context is not None:
            try:
                conn.commit()
            except sqlite3.Error:
                pass
        raise
    return AutoCheckResult(
        columns=tuple(settings.columns),
        phrases=len(checked_ids),
        written=written,
        skipped=skipped,
    )


class AutoCheckDaemon:
    """Фоновый тик автопроверки по расписанию ``AutoCollect*``.

    ``collector_for(project)`` возвращает ``collector_for(engine)`` — ту же
    фабрику, что использует ручной запуск.  ``tick`` синхронный и открывает
    проект сам, поэтому его можно вызывать из теста и из потока цикла.
    """

    def __init__(
        self,
        project_path: str | Path,
        *,
        collector_for: Callable[[Any], Callable[[str], Any]] | None = None,
        interval: float = 60.0,
        enabled: bool = True,
    ) -> None:
        self.project_path = Path(project_path)
        self.collector_for = collector_for
        self.interval = max(1.0, float(interval))
        self.enabled = bool(enabled)
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        """Запустить фоновый цикл (идемпотентно)."""
        if not self.enabled or self.running:
            return
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        """Остановить цикл и дождаться отмены."""
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _loop(self) -> None:
        while True:
            # Синхронный run_autocheck уходит в поток, чтобы не блокировать
            # event loop FastAPI.
            await asyncio.to_thread(self.tick)
            await asyncio.sleep(self.interval)

    def tick(self, now: dt.datetime | None = None) -> dict[str, Any]:
        """Один тик: вне расписания ничего не пишет, в срок — проверяет."""
        moment = now or dt.datetime.now()
        if not self.enabled:
            return {"status": "disabled", "reason": "Автопроверка выключена"}
        from keyassort.kap import KapProject

        try:
            project = KapProject(str(self.project_path))
        except Exception as exc:  # noqa: BLE001 - тик не должен ронять цикл
            return {"status": "error", "reason": str(exc)}
        try:
            settings = read_settings(project.connection)
            state = schedule_state(settings, moment)
            if not state.due:
                return {
                    "status": "idle",
                    "code": state.code,
                    "reason": state.reason,
                }
            if self.collector_for is None:
                return {"status": "error", "reason": "Не настроен сборщик позиций"}
            result = run_autocheck(
                project, self.collector_for(project), settings, now=moment
            )
            return {"status": "ok", **result.as_dict()}
        except AutoCheckError as exc:
            return {"status": "error", "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001 - лог и живой цикл
            _append_log(project.connection, f"Автопроверка позиций: ошибка: {exc}", moment)
            with contextlib.suppress(sqlite3.Error):
                project.connection.commit()
            return {"status": "error", "reason": str(exc)}
        finally:
            with contextlib.suppress(Exception):
                project.close()
