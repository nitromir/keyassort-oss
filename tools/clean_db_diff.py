"""Diff two ``.kap`` files row by row for cleaning experiments.

Both files must come from the same lineage (the oracle copy and its copy made
before the experiment), so row ids are comparable.  Text columns are decrypted
before comparison; nothing is written.

Usage::

    PYTHONPATH=src python tools/clean_db_diff.py before.kap after.kap
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keyassort import crypto  # noqa: E402

TABLES = {
    "Phrases": ("Id", ("Phrase", "Cluster", "Visible", "Marker", "BackColor", "Disabled", "SortOrder")),
    "ParValueImp": ("ID", ("Phrase", "P_N1", "P_S1", "P_S2", "P_S3")),
    "ResTable": (
        "id",
        ("parentID", "isGroup", "NameGroup", "Phrase", "PhraseID", "BackColor", "Disabled", "SortOrder"),
    ),
    "Clusters": ("Id", ("ParentID", "Name", "Visible", "BackColor", "PhraseID", "Disabled", "SortOrder")),
    "StopWordsTab": ("id", ("Name",)),
    "StopWords": ("id", ("TabId", "Name")),
}
TEXT_COLUMNS = {"Phrase", "NameGroup", "Name"}


def _rows(path: Path, table: str, key: str, columns: tuple[str, ...]) -> dict[int, tuple]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone():
            return {}
        result: dict[int, tuple] = {}
        for row in conn.execute(f"SELECT {key}, {', '.join(columns)} FROM {table}"):
            values = []
            for column, value in zip(columns, row[1:]):
                if column in TEXT_COLUMNS and isinstance(value, str):
                    value = crypto.try_decrypt(value) or value
                values.append(value)
            result[int(row[0])] = tuple(values)
        return result
    finally:
        conn.close()


def diff(before: Path, after: Path) -> int:
    changes = 0
    for table, (key, columns) in TABLES.items():
        old = _rows(before, table, key, columns)
        new = _rows(after, table, key, columns)
        added = sorted(new.keys() - old.keys())
        removed = sorted(old.keys() - new.keys())
        changed = sorted(k for k in old.keys() & new.keys() if old[k] != new[k])
        if not (added or removed or changed):
            continue
        print(f"== {table}: +{len(added)} -{len(removed)} ~{len(changed)}")
        changes += len(added) + len(removed) + len(changed)
        for phrase_id in added[:20]:
            print(f"  + {key}={phrase_id} {dict(zip(columns, new[phrase_id]))}")
        for phrase_id in removed[:20]:
            print(f"  - {key}={phrase_id} {dict(zip(columns, old[phrase_id]))}")
        for phrase_id in changed[:40]:
            pairs = [
                f"{column}: {old_value!r} -> {new_value!r}"
                for column, old_value, new_value in zip(columns, old[phrase_id], new[phrase_id])
                if old_value != new_value
            ]
            print(f"  ~ {key}={phrase_id} {'; '.join(pairs)}")
        if max(len(added), len(removed), len(changed)) > 20:
            print("  ... (truncated)")
    if not changes:
        print("no changes")
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    diff(args.before, args.after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
