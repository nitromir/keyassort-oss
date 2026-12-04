"""In-app notification archive (SET-19).

The vendor keeps notifications in the global ``SettingsDB.Notice`` table:
``Id``, ``Viewed``, ``StartDate``, ``EndDate``, ``HtmlText`` and ``Recipient``.
``NoticeManager`` downloads ``https://keyassort.com/alerts.xml`` on start,
stores the notices locally and removes ids that disappeared from the feed.
The web clone is offline by design, so it reads the *local* archive that the
vendor application already downloaded -- no fake cards and no network call.

The table is absent on machines that never ran KeyAssort; every helper then
returns an empty result and the UI shows an explicit "no source" hint.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any

from keyassort import db, settingsdb

#: ``NoticeRecipientEnum`` order in the vendor assembly.
RECIPIENTS = {0: "all", 1: "license", 2: "demo"}

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y",
)


def parse_date(value: Any) -> dt.datetime | None:
    """Parse the vendor date strings; ``None`` for empty/invalid values."""
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def read_notices(
    settings_db_path: str | Path,
    *,
    now: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """Return the archived notices, newest first.

    ``active`` is computed from ``StartDate``/``EndDate`` so the UI can dim
    expired news while still offering the archive.  The vendor marks a notice
    viewed when the user closes it (``NoticeManager.CloseNotice`` ->
    ``NotificationsDAL.SetNoticeViewed``).
    """
    moment = now or dt.datetime.now()
    conn = settingsdb.connect(settings_db_path)
    if conn is None:
        return []
    try:
        if not db.table_exists(conn, "Notice"):
            return []
        rows = conn.execute(
            "SELECT Id, Viewed, StartDate, EndDate, HtmlText, Recipient "
            "FROM Notice ORDER BY Id DESC"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    notices: list[dict[str, Any]] = []
    for row in rows:
        start = parse_date(row[2])
        end = parse_date(row[3])
        active = (start is None or start <= moment) and (end is None or moment <= end)
        recipient = int(row[5] or 0)
        notices.append(
            {
                "id": int(row[0]),
                "viewed": bool(row[1]),
                "start": str(row[2] or ""),
                "end": str(row[3] or ""),
                "html": str(row[4] or ""),
                "recipient": RECIPIENTS.get(recipient, "all"),
                "active": active,
            }
        )
    notices.sort(key=lambda item: (item["start"], item["id"]), reverse=True)
    return notices


def mark_viewed(settings_db_path: str | Path, notice_id: int) -> bool:
    """Set ``Notice.Viewed = 1``; ``False`` when the row or table is absent."""
    conn = settingsdb.connect(settings_db_path, readonly=False)
    if conn is None:
        return False
    try:
        if not db.table_exists(conn, "Notice"):
            return False
        cursor = conn.execute(
            "UPDATE Notice SET Viewed = 1 WHERE Id = ?", (int(notice_id),)
        )
        conn.commit()
        return cursor.rowcount > 0
    except sqlite3.Error:
        return False
    finally:
        conn.close()
