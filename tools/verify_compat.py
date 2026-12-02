#!/usr/bin/env python
"""End-to-end compatibility verification for KeyAssort ``.kap`` files.

This script proves, with evidence, that a project written by ``keyassort-oss``
remains readable by the original KeyAssort 3.2.5:

1. copy a real project to a scratch directory and record a baseline
   (counts, per-language totals, schema hash, integrity, dangling parents,
   group/phrase ids);
2. run a full write cycle with :class:`keyassort.kap.KapProject`
   (group create/rename/move/delete, phrase add/move/delete, CSV/XLSX
   import/export, split/organize on copies, vacuum), validating after every
   step and checking that no baseline row disappeared;
3. decrypt every stored group name and phrase with KeyAssort's own
   ``KeyAssort.Security.Encryptor`` through PowerShell reflection, and compare
   the result with the Python implementation (including a re-encryption check);
4. export all result phrases, import them into a fresh empty project, export
   again and diff the row sets;
5. compare ``sqlite_master``, table definitions, PRAGMAs, ``Properties`` and
   ``Tabs`` before/after to prove there is no schema drift;
6. optionally launch a second KeyAssort instance on the modified copy and
   capture a screenshot of the title bar and tree.

The source project is never modified.  All work happens in ``--workdir``.

Usage (Windows, from the repository root)::

    PYTHONPATH=src python -X utf8 tools/verify_compat.py \
        --source "C:/path/to/bozzone.kap" \
        --workdir .compat-tmp/run --keep --gui

The script prints a human-readable report and writes a JSON report
(``--json-out``, default ``<workdir>/report.json``).  Exit code 0 means every
core check passed; 1 means at least one check failed.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

DEFAULT_KEYASSORT_EXE = (
    r"C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ"
    r"\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe"
)

COUNT_KEYS = (
    "groups",
    "phrases",
    "clusters",
    "phrases_table",
    "par_value_imp",
    "urls",
    "sprurls",
    "orphan_phrases",
    "phrases_without_metadata",
    "metadata_without_phrase",
)

#: Columns holding encrypted values, with the table and id column used in
#: evidence rows.
ENCRYPTED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("ResTable", "NameGroup", "id"),
    ("ResTable", "Phrase", "id"),
    ("Phrases", "Phrase", "Id"),
    ("ParValueImp", "Phrase", "ID"),
    ("Clusters", "Name", "Id"),
)

TEST_PREFIX = "compat-verify-20261202"

CSV_PHRASES = [
    f"{TEST_PREFIX} csv 1",
    "compat импорт запрос 2026-12-02",
    "互換性テスト 2026-12-02",
    f"{TEST_PREFIX} csv 4",
    "проверка совместимости 2026-12-02",
]

XLSX_PHRASES = [
    f"{TEST_PREFIX} xlsx 1",
    "совместимость xlsx 2026-12-02",
    "互換 xlsx 2026-12-02",
]

MIXED_RU = [f"{TEST_PREFIX} смешанный запрос {i}" for i in range(1, 7)]
MIXED_EN = [f"{TEST_PREFIX} mixed query {i}" for i in range(1, 7)]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def log(message: str = "") -> None:
    print(message, flush=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_bytes(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def file_uri(path: str | os.PathLike[str], mode: str = "ro") -> str:
    absolute = Path(path).resolve().as_posix()
    return f"file:{urllib.parse.quote(absolute, safe='/:')}?mode={mode}"


def connect_ro(path: str | os.PathLike[str]) -> sqlite3.Connection:
    conn = sqlite3.connect(file_uri(path, "ro"), uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def connect_rw(path: str | os.PathLike[str]) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def scalar(conn: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> Any:
    row = conn.execute(sql, tuple(params)).fetchone()
    return None if row is None else row[0]


def copy_database(source: str | os.PathLike[str], destination: str | os.PathLike[str]) -> None:
    """Create a transactionally consistent copy using SQLite's backup API."""
    src = connect_ro(source)
    dst = sqlite3.connect(str(destination))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def table_columns(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    return [
        {
            "cid": int(row["cid"]),
            "name": str(row["name"]),
            "type": str(row["type"]),
            "notnull": int(row["notnull"]),
            "dflt_value": row["dflt_value"],
            "pk": int(row["pk"]),
        }
        for row in conn.execute(f'PRAGMA table_info("{table}")')
    ]


def table_names(conn: sqlite3.Connection) -> list[str]:
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )
    ]


def pragma_value(conn: sqlite3.Connection, name: str) -> Any:
    try:
        row = conn.execute(f"PRAGMA {name}").fetchone()
    except sqlite3.Error:
        return None
    return None if row is None else row[0]


def db_counts(conn: sqlite3.Connection) -> dict[str, int]:
    def count(sql: str) -> int:
        try:
            return int(scalar(conn, sql) or 0)
        except sqlite3.Error:
            return 0

    return {
        "groups": count("SELECT count(*) FROM ResTable WHERE isGroup = 1"),
        "phrases": count("SELECT count(*) FROM ResTable WHERE isGroup = 0"),
        "clusters": count("SELECT count(*) FROM Clusters"),
        "phrases_table": count("SELECT count(*) FROM Phrases"),
        "par_value_imp": count("SELECT count(*) FROM ParValueImp"),
        "urls": count("SELECT count(*) FROM UrlsAll"),
        "sprurls": count("SELECT count(*) FROM SprUrls"),
        "orphan_phrases": count(
            "SELECT count(*) FROM Phrases p WHERE NOT EXISTS ("
            "SELECT 1 FROM ResTable r WHERE r.PhraseID = p.Id)"
        ),
        "phrases_without_metadata": count(
            "SELECT count(*) FROM Phrases p WHERE NOT EXISTS ("
            "SELECT 1 FROM ParValueImp v WHERE v.ID = p.Id)"
        ),
        "metadata_without_phrase": count(
            "SELECT count(*) FROM ParValueImp v WHERE NOT EXISTS ("
            "SELECT 1 FROM Phrases p WHERE p.Id = v.ID)"
        ),
    }


def language_totals(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT coalesce(v.P_S3, '') AS language, count(*) AS n FROM ResTable r "
        "JOIN Phrases p ON p.Id = r.PhraseID "
        "LEFT JOIN ParValueImp v ON v.ID = p.Id "
        "WHERE r.isGroup = 0 GROUP BY language ORDER BY n DESC"
    ).fetchall()
    return {str(row["language"]): int(row["n"]) for row in rows}


def id_sets(conn: sqlite3.Connection) -> dict[str, list[int]]:
    def ids(sql: str) -> list[int]:
        return sorted(int(row[0]) for row in conn.execute(sql))

    return {
        "group_ids": ids("SELECT id FROM ResTable WHERE isGroup = 1"),
        "leaf_row_ids": ids("SELECT id FROM ResTable WHERE isGroup = 0"),
        "phrase_ids": ids("SELECT Id FROM Phrases"),
        "par_value_ids": ids("SELECT ID FROM ParValueImp"),
        "cluster_ids": ids("SELECT Id FROM Clusters"),
        "url_ids": ids("SELECT id FROM UrlsAll"),
    }


def id_summary(values: Sequence[int]) -> dict[str, Any]:
    return {
        "count": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "sha256": sha256_bytes(",".join(str(value) for value in values).encode("ascii")),
    }


def id_set_diff(baseline: Sequence[int], current: Sequence[int]) -> dict[str, Any]:
    base = set(baseline)
    cur = set(current)
    missing = sorted(base - cur)
    extra = sorted(cur - base)
    return {
        "missing_count": len(missing),
        "extra_count": len(extra),
        "missing_sample": missing[:20],
        "extra_sample": extra[:20],
    }


def properties_snapshot(conn: sqlite3.Connection) -> list[dict[str, str]]:
    return [
        {
            "name": str(row["PropertyName"]),
            "value": str(row["PropertyValue"]),
            "description": str(row["Description"]),
        }
        for row in conn.execute(
            "SELECT PropertyName, PropertyValue, Description FROM Properties "
            "ORDER BY PropertyName"
        )
    ]


def tabs_snapshot(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        {
            "id": int(row["id"]),
            "name": str(row["Name"]),
            "type": int(row["TypeTab"]),
            "position": int(row["Position"]),
            "disabled": int(row["Disabled"]),
        }
        for row in conn.execute(
            "SELECT id, Name, TypeTab, Position, Disabled FROM Tabs ORDER BY id"
        )
    ]


def sqlite_sequence_snapshot(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        return [
            {"name": str(row["name"]), "seq": int(row["seq"])}
            for row in conn.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name")
        ]
    except sqlite3.Error:
        return []


def schema_snapshot(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Return a canonical snapshot of the database structure and settings."""
    conn = connect_ro(path)
    try:
        objects = [
            {
                "type": str(row["type"]),
                "name": str(row["name"]),
                "tbl_name": str(row["tbl_name"]),
                "sql": None if row["sql"] is None else str(row["sql"]),
            }
            for row in conn.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "ORDER BY type, name"
            )
        ]
        tables = table_names(conn)
        columns = {table: table_columns(conn, table) for table in tables}
        foreign_keys = {
            table: [
                {
                    "id": int(row["id"]),
                    "seq": int(row["seq"]),
                    "table": str(row["table"]),
                    "from": str(row["from"]),
                    "to": str(row["to"]),
                    "on_update": str(row["on_update"]),
                    "on_delete": str(row["on_delete"]),
                    "match": str(row["match"]),
                }
                for row in conn.execute(f'PRAGMA foreign_key_list("{table}")')
            ]
            for table in tables
        }
        indexes = {
            table: [
                {
                    "seq": int(row["seq"]),
                    "name": str(row["name"]),
                    "unique": int(row["unique"]),
                    "origin": str(row["origin"]),
                    "partial": int(row["partial"]),
                }
                for row in conn.execute(f'PRAGMA index_list("{table}")')
            ]
            for table in tables
        }
        structural = {
            "objects": objects,
            "columns": columns,
            "foreign_keys": foreign_keys,
            "indexes": indexes,
        }
        persistent_pragmas = {
            "page_size": pragma_value(conn, "page_size"),
            "auto_vacuum": pragma_value(conn, "auto_vacuum"),
            "encoding": pragma_value(conn, "encoding"),
            "user_version": pragma_value(conn, "user_version"),
            "application_id": pragma_value(conn, "application_id"),
            "journal_mode": pragma_value(conn, "journal_mode"),
        }
        transient_pragmas = {
            "schema_version": pragma_value(conn, "schema_version"),
            "data_version": pragma_value(conn, "data_version"),
            "freelist_count": pragma_value(conn, "freelist_count"),
            "page_count": pragma_value(conn, "page_count"),
            "foreign_keys": pragma_value(conn, "foreign_keys"),
        }
        return {
            "schema_hash": sha256_json(structural),
            "objects_hash": sha256_json(objects),
            "objects": objects,
            "columns": columns,
            "foreign_keys": foreign_keys,
            "indexes": indexes,
            "persistent_pragmas": persistent_pragmas,
            "transient_pragmas": transient_pragmas,
            "properties": properties_snapshot(conn),
            "properties_hash": sha256_json(properties_snapshot(conn)),
            "tabs": tabs_snapshot(conn),
            "tabs_hash": sha256_json(tabs_snapshot(conn)),
            "version_project_db": scalar(
                conn,
                "SELECT PropertyValue FROM Properties WHERE PropertyName = 'VersionProjectDB'",
            ),
            "sqlite_sequence": sqlite_sequence_snapshot(conn),
            "counts": db_counts(conn),
            "languages": language_totals(conn),
            "integrity_check": str(pragma_value(conn, "integrity_check")),
            "foreign_key_check": [
                dict(row) for row in conn.execute("PRAGMA foreign_key_check")
            ],
        }
    finally:
        conn.close()


def schema_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare two schema snapshots and list every difference."""
    differences: list[str] = []
    for key in (
        "schema_hash",
        "objects_hash",
        "properties_hash",
        "tabs_hash",
        "version_project_db",
    ):
        if before.get(key) != after.get(key):
            differences.append(f"{key}: {before.get(key)!r} -> {after.get(key)!r}")
    for key in ("persistent_pragmas", "properties", "tabs"):
        if before.get(key) != after.get(key):
            differences.append(f"{key} changed")
    for key in ("objects", "columns", "foreign_keys", "indexes"):
        if before.get(key) != after.get(key):
            differences.append(f"{key} changed")
    return {
        "identical": not differences,
        "differences": differences,
        "before": {
            "schema_hash": before.get("schema_hash"),
            "objects_hash": before.get("objects_hash"),
            "properties_hash": before.get("properties_hash"),
            "tabs_hash": before.get("tabs_hash"),
            "version_project_db": before.get("version_project_db"),
            "persistent_pragmas": before.get("persistent_pragmas"),
            "transient_pragmas": before.get("transient_pragmas"),
            "sqlite_sequence": before.get("sqlite_sequence"),
        },
        "after": {
            "schema_hash": after.get("schema_hash"),
            "objects_hash": after.get("objects_hash"),
            "properties_hash": after.get("properties_hash"),
            "tabs_hash": after.get("tabs_hash"),
            "version_project_db": after.get("version_project_db"),
            "persistent_pragmas": after.get("persistent_pragmas"),
            "transient_pragmas": after.get("transient_pragmas"),
            "sqlite_sequence": after.get("sqlite_sequence"),
        },
    }


# ---------------------------------------------------------------------------
# project measurement
# ---------------------------------------------------------------------------


def measure_project(project: Any, baseline_ids: dict[str, list[int]] | None = None) -> dict[str, Any]:
    """Validate and measure a project, including baseline-id loss checks."""
    from keyassort import crypto  # local import so --help works without deps

    report = project.validate()
    conn = project.connection
    counts = db_counts(conn)
    current_ids = id_sets(conn)
    result: dict[str, Any] = {
        "validate_ok": bool(report["ok"]),
        "integrity_check": report["integrity_check"],
        "foreign_key_check": len(report["foreign_key_check"]),
        "dangling_parents": report["dangling_parents"],
        "invalid_phrase_ids": report["invalid_phrase_ids"],
        "empty_groups": report["empty_groups"],
        "problems": list(report["problems"]),
        "warnings": list(report["warnings"]),
        "counts": counts,
        "languages": language_totals(conn),
        "id_hashes": {key: id_summary(value) for key, value in current_ids.items()},
        "top_level_groups": [
            {
                "id": int(row["id"]),
                "name": crypto.decrypt_cached(str(row["NameGroup"] or "")),
                "sort_order": int(row["SortOrder"]),
            }
            for row in conn.execute(
                "SELECT id, NameGroup, SortOrder FROM ResTable "
                "WHERE isGroup = 1 AND parentID = 0 ORDER BY SortOrder, id"
            )
        ],
    }
    if baseline_ids is not None:
        result["baseline_id_loss"] = {
            key: id_set_diff(baseline_ids[key], current_ids[key])
            for key in baseline_ids
        }
    return result


def check_measure(
    step: str,
    before: dict[str, Any],
    after: dict[str, Any],
    expected_delta: dict[str, int],
    *,
    require_ok: bool = True,
) -> dict[str, Any]:
    """Compare two measurements against expected count deltas."""
    observed_delta = {
        key: int(after["counts"].get(key, 0)) - int(before["counts"].get(key, 0))
        for key in COUNT_KEYS
    }
    delta_ok = all(observed_delta.get(key, 0) == value for key, value in expected_delta.items())
    loss = after.get("baseline_id_loss", {})
    loss_ok = all(item["missing_count"] == 0 for item in loss.values())
    validation_ok = bool(after["validate_ok"]) or not require_ok
    ok = delta_ok and loss_ok and validation_ok
    return {
        "step": step,
        "ok": ok,
        "expected_delta": expected_delta,
        "observed_delta": observed_delta,
        "delta_ok": delta_ok,
        "baseline_id_loss_ok": loss_ok,
        "validation_ok": validation_ok,
        "validate": {
            "ok": after["validate_ok"],
            "integrity_check": after["integrity_check"],
            "foreign_key_check": after["foreign_key_check"],
            "dangling_parents": after["dangling_parents"],
            "invalid_phrase_ids": after["invalid_phrase_ids"],
            "empty_groups": after["empty_groups"],
            "problems": after["problems"],
            "warnings": after["warnings"],
        },
        "counts": after["counts"],
        "languages": after["languages"],
        "baseline_id_loss": loss,
    }


def print_step(result: dict[str, Any]) -> None:
    status = "PASS" if result["ok"] else "FAIL"
    log(
        f"  [{status}] {result['step']}: delta={result['observed_delta']} "
        f"validate={result['validate']['integrity_check']} "
        f"dangling={result['validate']['dangling_parents']} "
        f"fk={result['validate']['foreign_key_check']}"
    )
    if not result["delta_ok"]:
        log(f"         expected delta {result['expected_delta']}")
    if not result["baseline_id_loss_ok"]:
        for key, item in result["baseline_id_loss"].items():
            if item["missing_count"]:
                log(f"         LOST {key}: {item['missing_count']} {item['missing_sample']}")
    if result["validate"]["problems"]:
        log(f"         problems: {result['validate']['problems']}")


# ---------------------------------------------------------------------------
# KeyAssort .NET Encryptor bridge
# ---------------------------------------------------------------------------


def write_dotnet_decrypt_script(
    script_path: Path,
    assembly_path: str,
    input_path: Path,
    output_path: Path,
) -> None:
    def ps_literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    script = f"""$ErrorActionPreference = 'Stop'
$assemblyPath = {ps_literal(assembly_path)}
$inputPath = {ps_literal(str(input_path))}
$outputPath = {ps_literal(str(output_path))}
$asm = [System.Reflection.Assembly]::LoadFrom($assemblyPath)
$type = $asm.GetType('KeyAssort.Security.Encryptor')
if ($null -eq $type) {{ throw 'KeyAssort.Security.Encryptor not found in ' + $assemblyPath }}
$encrypt = $type.GetMethod('Encrypt')
$decrypt = $type.GetMethod('Decrypt')
if ($null -eq $encrypt -or $null -eq $decrypt) {{ throw 'Encrypt/Decrypt methods not found' }}
$lines = [System.IO.File]::ReadAllLines($inputPath, [System.Text.Encoding]::UTF8)
$out = New-Object System.Collections.Generic.List[string]
foreach ($line in $lines) {{
    if ([string]::IsNullOrWhiteSpace($line)) {{ continue }}
    $item = $line | ConvertFrom-Json
    $plain = $null
    $reenc = $null
    $errorText = $null
    try {{
        $plain = [string]$decrypt.Invoke($null, @([string]$item.cipher))
        $reenc = [string]$encrypt.Invoke($null, @($plain))
    }} catch {{
        $errorText = $_.Exception.Message
    }}
    $obj = [ordered]@{{
        id = $item.id
        plain = $plain
        reenc = $reenc
        error = $errorText
    }}
    $out.Add(($obj | ConvertTo-Json -Compress))
}}
[System.IO.File]::WriteAllLines($outputPath, $out, (New-Object System.Text.UTF8Encoding($false)))
"""
    script_path.write_text(script, encoding="utf-8-sig")


def collect_ciphertexts(path: str | os.PathLike[str]) -> dict[str, dict[str, Any]]:
    """Collect every distinct encrypted value with its source locations."""
    conn = connect_ro(path)
    collected: dict[str, dict[str, Any]] = {}
    try:
        for table, column, id_column in ENCRYPTED_COLUMNS:
            try:
                rows = conn.execute(
                    f'SELECT "{id_column}" AS id, "{column}" AS value FROM "{table}" '
                    f'WHERE "{column}" IS NOT NULL AND "{column}" <> \'\''
                ).fetchall()
            except sqlite3.Error:
                continue
            for row in rows:
                cipher = str(row["value"])
                entry = collected.setdefault(
                    cipher, {"cipher": cipher, "sources": []}
                )
                if len(entry["sources"]) < 8:
                    entry["sources"].append(
                        {"table": table, "column": column, "id": int(row["id"])}
                    )
    finally:
        conn.close()
    return collected


def run_dotnet_decrypt(
    project_path: str | os.PathLike[str],
    assembly_path: str,
    workdir: Path,
    *,
    label: str,
) -> dict[str, Any]:
    """Decrypt every stored ciphertext with KeyAssort's own Encryptor."""
    from keyassort import crypto

    collected = collect_ciphertexts(project_path)
    items: list[dict[str, Any]] = []
    plaintext_items: list[str] = []
    invalid_items: list[str] = []
    for index, (cipher, entry) in enumerate(sorted(collected.items())):
        if not crypto.is_encrypted(cipher):
            plaintext_items.append(cipher)
            continue
        try:
            py_plain = crypto.decrypt(cipher)
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            invalid_items.append(f"{cipher[:32]}: {exc}")
            continue
        items.append(
            {
                "id": index,
                "cipher": cipher,
                "python_plain": py_plain,
                "sources": entry["sources"],
            }
        )

    # Add the published known-answer vector.
    vector_cipher = "NNCwlzN1x/j9m39nEZj3NA=="
    vector_plain = "test phrase"
    vector_id = -1
    items.append(
        {
            "id": vector_id,
            "cipher": vector_cipher,
            "python_plain": vector_plain,
            "sources": [{"table": "<known-answer>", "column": "Encrypt", "id": 0}],
        }
    )

    input_path = workdir / f"dotnet_decrypt_{label}_input.jsonl"
    output_path = workdir / f"dotnet_decrypt_{label}_output.jsonl"
    script_path = workdir / f"dotnet_decrypt_{label}.ps1"
    with input_path.open("w", encoding="utf-8", newline="\n") as handle:
        for item in items:
            handle.write(
                json.dumps(
                    {"id": item["id"], "cipher": item["cipher"]},
                    ensure_ascii=False,
                )
                + "\n"
            )
    write_dotnet_decrypt_script(script_path, assembly_path, input_path, output_path)

    command = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
    ]
    started = time.time()
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    elapsed = round(time.time() - started, 2)
    if completed.returncode != 0:
        return {
            "label": label,
            "ok": False,
            "error": f"powershell exit {completed.returncode}: {completed.stderr.strip()}",
            "command": command,
            "elapsed_seconds": elapsed,
            "distinct_ciphertexts": len(collected),
            "checked": 0,
        }

    dotnet_results: dict[int, dict[str, Any]] = {}
    if output_path.exists():
        for line in output_path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            dotnet_results[int(payload["id"])] = payload

    mismatches: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    non_ascii = 0
    utf8_failures: list[dict[str, Any]] = []
    reencryption_failures: list[dict[str, Any]] = []
    python_reencryption_failures: list[dict[str, Any]] = []
    checked = 0
    for item in items:
        result = dotnet_results.get(int(item["id"]))
        if result is None:
            errors.append({"id": item["id"], "error": "missing .NET result"})
            continue
        if result.get("error"):
            errors.append(
                {
                    "id": item["id"],
                    "error": str(result["error"]),
                    "sources": item["sources"],
                }
            )
            continue
        checked += 1
        dotnet_plain = result.get("plain")
        if dotnet_plain is None:
            errors.append({"id": item["id"], "error": "null plaintext"})
            continue
        if dotnet_plain != item["python_plain"]:
            mismatches.append(
                {
                    "id": item["id"],
                    "cipher": item["cipher"],
                    "sources": item["sources"],
                    "python": item["python_plain"],
                    "dotnet": dotnet_plain,
                }
            )
        try:
            encoded = dotnet_plain.encode("utf-8")
            decoded = encoded.decode("utf-8")
            if decoded != dotnet_plain or "\ufffd" in dotnet_plain:
                utf8_failures.append(
                    {"id": item["id"], "plain": dotnet_plain, "sources": item["sources"]}
                )
        except UnicodeError as exc:
            utf8_failures.append(
                {"id": item["id"], "error": str(exc), "sources": item["sources"]}
            )
        if any(ord(char) > 127 for char in dotnet_plain):
            non_ascii += 1
        if result.get("reenc") != item["cipher"]:
            reencryption_failures.append(
                {
                    "id": item["id"],
                    "cipher": item["cipher"],
                    "dotnet_reenc": result.get("reenc"),
                    "sources": item["sources"],
                }
            )
        try:
            if crypto.encrypt(item["python_plain"]) != item["cipher"]:
                python_reencryption_failures.append(
                    {
                        "id": item["id"],
                        "cipher": item["cipher"],
                        "sources": item["sources"],
                    }
                )
        except Exception as exc:  # noqa: BLE001
            python_reencryption_failures.append(
                {"id": item["id"], "error": str(exc), "sources": item["sources"]}
            )

    ok = (
        not mismatches
        and not errors
        and not utf8_failures
        and not reencryption_failures
        and not python_reencryption_failures
        and checked == len(items)
    )
    return {
        "label": label,
        "ok": ok,
        "command": command,
        "elapsed_seconds": elapsed,
        "distinct_ciphertexts": len(collected),
        "checked": checked,
        "expected": len(items),
        "non_ascii_plaintexts": non_ascii,
        "plaintext_or_unencrypted_values": len(plaintext_items),
        "invalid_values": invalid_items[:20],
        "mismatches": mismatches[:20],
        "mismatch_count": len(mismatches),
        "errors": errors[:20],
        "error_count": len(errors),
        "utf8_failures": utf8_failures[:20],
        "utf8_failure_count": len(utf8_failures),
        "reencryption_failures": reencryption_failures[:20],
        "reencryption_failure_count": len(reencryption_failures),
        "python_reencryption_failures": python_reencryption_failures[:20],
        "python_reencryption_failure_count": len(python_reencryption_failures),
        "known_answer_vector_ok": (
            dotnet_results.get(vector_id, {}).get("plain") == vector_plain
            and dotnet_results.get(vector_id, {}).get("reenc") == vector_cipher
        ),
    }


# ---------------------------------------------------------------------------
# GUI evidence (second KeyAssort instance)
# ---------------------------------------------------------------------------


def write_gui_script(script_path: Path) -> None:
    script = r"""param(
    [string]$Exe,
    [string]$Kap,
    [string]$OutPng
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public class KAWin {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, string l);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
}
"@
function Find-Dialog($target) {
    $global:found = [IntPtr]::Zero
    $cb = [KAWin+EnumProc]{ param($h, $l)
        $pid2 = 0
        [KAWin]::GetWindowThreadProcessId($h, [ref]$pid2) | Out-Null
        if ($pid2 -eq $target -and [KAWin]::IsWindowVisible($h)) {
            $cn = New-Object System.Text.StringBuilder 256
            [KAWin]::GetClassName($h, $cn, 256) | Out-Null
            if ($cn.ToString() -eq '#32770') { $global:found = $h; return $false }
        }
        return $true
    }
    [KAWin]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
    return $global:found
}
$proc = Start-Process -FilePath $Exe -PassThru
$h = [IntPtr]::Zero
for ($i = 0; $i -lt 120; $i++) {
    Start-Sleep -Milliseconds 300
    $proc.Refresh()
    if ($proc.MainWindowHandle -ne 0) { $h = $proc.MainWindowHandle; break }
}
if ($h -eq [IntPtr]::Zero) { throw 'KeyAssort main window did not appear' }
Start-Sleep -Seconds 1
[KAWin]::ShowWindow($h, 9) | Out-Null
[KAWin]::SetWindowPos($h, [IntPtr](-1), 0, 0, 0, 0, 0x0001 -bor 0x0002) | Out-Null
[KAWin]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Milliseconds 800
$r = New-Object KAWin+RECT
[KAWin]::GetWindowRect($h, [ref]$r) | Out-Null
$dlg = [IntPtr]::Zero
for ($attempt = 1; $attempt -le 4; $attempt++) {
    # One click opens the File menu; the first click may only activate the window.
    [KAWin]::SetCursorPos($r.L + 40, $r.T + 45) | Out-Null
    Start-Sleep -Milliseconds 300
    [KAWin]::mouse_event(0x0002, 0, 0, 0, [IntPtr]::Zero)
    [KAWin]::mouse_event(0x0004, 0, 0, 0, [IntPtr]::Zero)
    Start-Sleep -Milliseconds 1000
    [System.Windows.Forms.SendKeys]::SendWait('{DOWN}{DOWN}{ENTER}')
    Start-Sleep -Seconds 2
    $dlg = Find-Dialog $proc.Id
    if ($dlg -ne [IntPtr]::Zero) { break }
}
if ($dlg -eq [IntPtr]::Zero) { throw 'KeyAssort Open dialog did not appear' }
# Set the file name through the Win32 edit control and press IDOK.  This is
# immune to keyboard layout, focus and clipboard state.
$comboEx = [KAWin]::FindWindowEx($dlg, [IntPtr]::Zero, 'ComboBoxEx32', $null)
$combo = [KAWin]::FindWindowEx($comboEx, [IntPtr]::Zero, 'ComboBox', $null)
$edit = [KAWin]::FindWindowEx($combo, [IntPtr]::Zero, 'Edit', $null)
if ($edit -eq [IntPtr]::Zero) {
    $edit = [KAWin]::FindWindowEx($dlg, [IntPtr]::Zero, 'Edit', $null)
}
if ($edit -eq [IntPtr]::Zero) { throw 'file name edit not found' }
[KAWin]::SendMessage($edit, 0x000C, [IntPtr]::Zero, $Kap) | Out-Null
Start-Sleep -Milliseconds 500
[KAWin]::SendMessage($dlg, 0x0111, [IntPtr]1, [IntPtr]::Zero) | Out-Null
$name = [System.IO.Path]::GetFileName($Kap)
$loaded = $false
for ($i = 0; $i -lt 120; $i++) {
    Start-Sleep -Milliseconds 500
    $proc.Refresh()
    if ($proc.MainWindowTitle -like "*$name*") { $loaded = $true; break }
}
Start-Sleep -Seconds 3
$proc.Refresh()
$h = $proc.MainWindowHandle
[KAWin]::ShowWindow($h, 3) | Out-Null
[KAWin]::SetWindowPos($h, [IntPtr](-1), 0, 0, 0, 0, 0x0001 -bor 0x0002) | Out-Null
[KAWin]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Seconds 2
# Switch to the results tab so the tree with the new groups is visible.
[System.Windows.Forms.SendKeys]::SendWait('^{TAB}')
Start-Sleep -Seconds 3
[KAWin]::GetWindowRect($h, [ref]$r) | Out-Null
$bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($r.L, $r.T, 0, 0, $bmp.Size)
$bmp.Save($OutPng, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose()
$bmp.Dispose()
$title = $proc.MainWindowTitle
$proc.CloseMainWindow() | Out-Null
Start-Sleep -Seconds 3
if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
[ordered]@{
    ok = $loaded
    loaded = $loaded
    title = $title
    screenshot = $OutPng
    pid = $proc.Id
} | ConvertTo-Json -Compress
"""
    script_path.write_text(script, encoding="utf-8-sig")


def validate_after_keyassort(path: str | os.PathLike[str], baseline_schema: dict[str, Any]) -> dict[str, Any]:
    """Re-open a file KeyAssort just wrote to and validate it with our reader."""
    from keyassort.kap import KapProject

    with KapProject(path, readonly=True) as project:
        report = project.validate()
        conn = project.connection
        log_rows = [
            {
                "id": int(row["Id"]),
                "message": str(row["Message"]),
                "time": str(row["Time"]),
                "version": str(row["Version"]),
            }
            for row in conn.execute(
                "SELECT Id, Message, Time, Version FROM Log ORDER BY Id DESC LIMIT 5"
            )
        ]
        counts = db_counts(conn)
    post_schema = schema_snapshot(path)
    schema_ok = (
        post_schema["schema_hash"] == baseline_schema["schema_hash"]
        and post_schema["properties_hash"] == baseline_schema["properties_hash"]
        and post_schema["tabs_hash"] == baseline_schema["tabs_hash"]
    )
    return {
        "ok": bool(report["ok"]) and schema_ok,
        "validate": {
            "ok": report["ok"],
            "integrity_check": report["integrity_check"],
            "foreign_key_check": len(report["foreign_key_check"]),
            "dangling_parents": report["dangling_parents"],
            "invalid_phrase_ids": report["invalid_phrase_ids"],
            "problems": report["problems"],
            "warnings": report["warnings"],
        },
        "schema_ok": schema_ok,
        "counts": counts,
        "log_rows": log_rows,
    }


def run_gui_evidence(
    exe_path: str,
    kap_path: str | os.PathLike[str],
    workdir: Path,
    screenshot_path: Path,
    *,
    label: str,
) -> dict[str, Any]:
    script_path = workdir / f"gui_{label}.ps1"
    write_gui_script(script_path)
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script_path),
        "-Exe",
        exe_path,
        "-Kap",
        str(Path(kap_path).resolve()),
        "-OutPng",
        str(screenshot_path.resolve()),
    ]
    started = time.time()
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "label": label,
            "ok": False,
            "error": f"timeout after {exc.timeout}s",
            "command": command,
        }
    elapsed = round(time.time() - started, 2)
    payload: dict[str, Any] = {
        "label": label,
        "ok": False,
        "command": command,
        "elapsed_seconds": elapsed,
        "stdout": completed.stdout.strip()[:2000],
        "stderr": completed.stderr.strip()[:2000],
        "screenshot": str(screenshot_path),
    }
    if completed.returncode != 0:
        payload["error"] = f"powershell exit {completed.returncode}"
        return payload
    try:
        parsed = json.loads(completed.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        payload["error"] = "cannot parse PowerShell JSON output"
        return payload
    payload.update(parsed)
    payload["ok"] = bool(parsed.get("ok")) and screenshot_path.exists()
    return payload


# ---------------------------------------------------------------------------
# round-trip helpers
# ---------------------------------------------------------------------------


def create_empty_project(source: str | os.PathLike[str], destination: str | os.PathLike[str]) -> dict[str, Any]:
    """Copy the schema and clear every phrase/URL table, keeping the sentinel."""
    copy_database(source, destination)
    conn = connect_rw(destination)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for table in (
            "ResTable",
            "Phrases",
            "ParValueImp",
            "SprUrls",
            "PhrasesWordstat",
            "PhraseYandexIds",
            "RelevantURL",
            "Positions",
            "UrlsAll",
            "ListUrls",
        ):
            try:
                conn.execute(f'DELETE FROM "{table}"')
            except sqlite3.Error:
                pass
        try:
            conn.execute("DELETE FROM Clusters WHERE Id <> -1")
        except sqlite3.Error:
            pass
        try:
            conn.execute("DELETE FROM sqlite_sequence WHERE name <> 'Tabs'")
        except sqlite3.Error:
            pass
        conn.execute("COMMIT")
        return {
            "path": str(destination),
            "counts": db_counts(conn),
            "clusters": int(scalar(conn, "SELECT count(*) FROM Clusters") or 0),
            "sentinel": [
                dict(row)
                for row in conn.execute("SELECT Id, ParentID, Name FROM Clusters WHERE Id = -1")
            ],
            "integrity_check": str(pragma_value(conn, "integrity_check")),
        }
    finally:
        conn.close()


def export_rows(path: str | os.PathLike[str], destination: str | os.PathLike[str]) -> int:
    from keyassort.kap import KapProject

    with KapProject(path, readonly=True) as project:
        return project.export_csv(destination)


def read_export_csv(path: str | os.PathLike[str]) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def reconstruct_groups(project: Any, paths: Iterable[str]) -> dict[str, int]:
    """Create the group tree implied by exported ``group_path`` values.

    Every ancestor path is created as well, because a parent group may hold no
    phrases of its own and therefore never appear as a standalone export row.
    """
    mapping: dict[str, int] = {}
    expanded: set[str] = set()
    for path in paths:
        if not path:
            continue
        parts = path.split(" / ")
        for index in range(1, len(parts) + 1):
            expanded.add(" / ".join(parts[:index]))
    ordered = sorted(expanded, key=lambda value: (value.count(" / "), value))
    for path in ordered:
        parts = path.split(" / ")
        name = parts[-1]
        parent_path = " / ".join(parts[:-1])
        parent_id = mapping.get(parent_path, 0) if parent_path else 0
        mapping[path] = project.create_group(name, parent_id)
    return mapping


def import_export_rows(
    project: Any,
    rows: Sequence[dict[str, str]],
    group_mapping: dict[str, int],
) -> dict[str, Any]:
    by_group: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        by_group[row["group_path"]].append(row["phrase"])
    added = 0
    skipped = 0
    skipped_texts: list[str] = []
    for path, texts in sorted(by_group.items()):
        group_id = group_mapping[path]
        result = project.add_phrases(group_id, texts)
        added += int(result["added"])
        skipped += int(result["skipped"])
        skipped_texts.extend(result["skipped_texts"])
    return {
        "added": added,
        "skipped": skipped,
        "skipped_texts": skipped_texts[:50],
        "groups": len(by_group),
    }


def restore_export_metadata(
    project: Any,
    rows: Sequence[dict[str, str]],
    group_mapping: dict[str, int],
) -> int:
    """Restore ParValueImp fields that the CSV importer does not carry.

    The CSV import path only carries phrase text.  For the format-level
    round-trip we put the exported metadata back with SQL, which isolates the
    question "does the .kap storage format round-trip" from the separate
    product question "should the importer carry language columns".
    """
    from keyassort import crypto

    conn = project.connection
    lookup = {
        (int(row["parentID"]), str(row["Phrase"])): int(row["PhraseID"])
        for row in conn.execute(
            "SELECT parentID, Phrase, PhraseID FROM ResTable WHERE isGroup = 0"
        )
    }
    updated = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for row in rows:
            gid = group_mapping.get(row["group_path"])
            if gid is None:
                continue
            cipher = crypto.encrypt(row["phrase"])
            phrase_id = lookup.get((gid, cipher))
            if phrase_id is None:
                continue
            volume = row.get("volume") or 0
            try:
                volume_value = float(volume)
            except (TypeError, ValueError):
                volume_value = 0.0
            conn.execute(
                "UPDATE ParValueImp SET P_S3 = ?, P_S2 = ?, P_S1 = ?, P_S4 = ?, P_N1 = ? "
                "WHERE ID = ?",
                (
                    row.get("language", ""),
                    row.get("region", ""),
                    row.get("intent", ""),
                    row.get("topic", ""),
                    volume_value,
                    phrase_id,
                ),
            )
            updated += 1
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return updated


def row_multiset(rows: Sequence[dict[str, str]], fields: Sequence[str]) -> Counter[tuple[str, ...]]:
    return Counter(tuple(str(row.get(field, "")) for field in fields) for row in rows)


def compare_row_sets(
    before: Sequence[dict[str, str]],
    after: Sequence[dict[str, str]],
    fields: Sequence[str],
) -> dict[str, Any]:
    left = row_multiset(before, fields)
    right = row_multiset(after, fields)
    missing = left - right
    extra = right - left
    return {
        "fields": list(fields),
        "before_rows": len(before),
        "after_rows": len(after),
        "missing_count": sum(missing.values()),
        "extra_count": sum(extra.values()),
        "missing_sample": [list(key) for key in list(missing)[:20]],
        "extra_sample": [list(key) for key in list(extra)[:20]],
        "identical": not missing and not extra,
    }


# ---------------------------------------------------------------------------
# main verification
# ---------------------------------------------------------------------------


def verify(args: argparse.Namespace) -> dict[str, Any]:
    from keyassort import crypto
    from keyassort.kap import KapProject

    report: dict[str, Any] = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": str(Path(args.source).resolve()),
        "workdir": str(Path(args.workdir).resolve()),
        "checks": [],
        "failures": [],
    }

    def fail(message: str) -> None:
        report["failures"].append(message)
        log(f"FAIL: {message}")

    def pass_check(name: str, detail: Any = None) -> None:
        report["checks"].append({"name": name, "ok": True, "detail": detail})
        log(f"PASS: {name}")

    def fail_check(name: str, detail: Any) -> None:
        report["checks"].append({"name": name, "ok": False, "detail": detail})
        fail(f"{name}: {detail}")

    source = Path(args.source).resolve()
    workdir = Path(args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    if source == workdir:
        raise SystemExit("--source and --workdir must differ")
    if not source.exists():
        raise SystemExit(f"source not found: {source}")

    # ------------------------------------------------------------------
    # 0. baseline copy and measurements
    # ------------------------------------------------------------------
    log("=" * 78)
    log("0. BASELINE")
    log("=" * 78)
    baseline_path = workdir / "baseline.kap"
    copy_database(source, baseline_path)
    baseline_schema = schema_snapshot(baseline_path)
    baseline_conn = connect_ro(baseline_path)
    try:
        baseline_ids = id_sets(baseline_conn)
        baseline_counts = db_counts(baseline_conn)
        baseline_languages = language_totals(baseline_conn)
        baseline_top = [
            {
                "id": int(row["id"]),
                "name": crypto.decrypt_cached(str(row["NameGroup"] or "")),
                "sort_order": int(row["SortOrder"]),
            }
            for row in baseline_conn.execute(
                "SELECT id, NameGroup, SortOrder FROM ResTable "
                "WHERE isGroup = 1 AND parentID = 0 ORDER BY SortOrder, id"
            )
        ]
        baseline_validate = {
            "integrity_check": str(pragma_value(baseline_conn, "integrity_check")),
            "foreign_key_check": [
                dict(row) for row in baseline_conn.execute("PRAGMA foreign_key_check")
            ],
            "dangling_parents": int(
                scalar(
                    baseline_conn,
                    "SELECT count(*) FROM ResTable r WHERE r.parentID <> 0 AND NOT EXISTS ("
                    "SELECT 1 FROM ResTable p WHERE p.id = r.parentID AND p.isGroup = 1)",
                )
                or 0
            ),
        }
    finally:
        baseline_conn.close()

    baseline = {
        "source_sha256": sha256_file(source),
        "source_size_bytes": source.stat().st_size,
        "copy_sha256": sha256_file(baseline_path),
        "copy_size_bytes": baseline_path.stat().st_size,
        "counts": baseline_counts,
        "languages": baseline_languages,
        "top_level_groups": baseline_top,
        "id_summaries": {key: id_summary(value) for key, value in baseline_ids.items()},
        "validate": baseline_validate,
        "schema": {
            "schema_hash": baseline_schema["schema_hash"],
            "objects_hash": baseline_schema["objects_hash"],
            "properties_hash": baseline_schema["properties_hash"],
            "tabs_hash": baseline_schema["tabs_hash"],
            "version_project_db": baseline_schema["version_project_db"],
            "persistent_pragmas": baseline_schema["persistent_pragmas"],
            "transient_pragmas": baseline_schema["transient_pragmas"],
            "sqlite_sequence": baseline_schema["sqlite_sequence"],
            "object_count": len(baseline_schema["objects"]),
            "table_count": len(baseline_schema["columns"]),
        },
    }
    report["baseline"] = baseline
    log(f"source: {source}")
    log(f"copy:   {baseline_path}")
    log(f"sha256: {baseline['source_sha256']}")
    log(f"counts: {baseline_counts}")
    log(f"languages: {baseline_languages}")
    log(f"top-level groups: {[(item['id'], item['name']) for item in baseline_top]}")
    log(f"schema hash: {baseline_schema['schema_hash']}")
    log(f"integrity: {baseline_validate['integrity_check']}")
    if baseline_validate["integrity_check"] != "ok":
        fail_check("baseline integrity", baseline_validate)
    if baseline_validate["foreign_key_check"]:
        fail_check("baseline foreign_key_check", baseline_validate["foreign_key_check"])
    if baseline_validate["dangling_parents"]:
        fail_check("baseline dangling parents", baseline_validate["dangling_parents"])
    if baseline_schema["version_project_db"] != "16":
        fail_check(
            "VersionProjectDB",
            f"expected '16', got {baseline_schema['version_project_db']!r}",
        )
    pass_check("baseline snapshot", {"counts": baseline_counts})

    # ------------------------------------------------------------------
    # 1. write cycle
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("1. FULL WRITE CYCLE")
    log("=" * 78)
    work_path = workdir / "work.kap"
    copy_database(baseline_path, work_path)
    write_steps: list[dict[str, Any]] = []
    report["write_cycle"] = write_steps

    with KapProject(work_path) as project:
        before = measure_project(project, baseline_ids)

        # 1.1 create group
        group_id = project.create_group(f"{TEST_PREFIX} group", 0)
        after = measure_project(project, baseline_ids)
        step = check_measure(
            "create group", before, after, {"groups": 1}
        )
        step["details"] = {"group_id": group_id, "name": project.group(group_id).name}
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.2 rename group
        project.rename_group(group_id, f"{TEST_PREFIX} renamed")
        after = measure_project(project, baseline_ids)
        step = check_measure("rename group", before, after, {})
        step["details"] = {"group_id": group_id, "name": project.group(group_id).name}
        write_steps.append(step)
        print_step(step)
        if project.group(group_id).name != f"{TEST_PREFIX} renamed":
            fail_check("rename group name", project.group(group_id).name)
        before = after

        # 1.3 create child group
        child_id = project.create_group(f"{TEST_PREFIX} child", group_id)
        after = measure_project(project, baseline_ids)
        step = check_measure("create child group", before, after, {"groups": 1})
        step["details"] = {"child_id": child_id, "parent_id": group_id}
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.4 move child to top level
        project.move_group(child_id, 0)
        after = measure_project(project, baseline_ids)
        step = check_measure("move group", before, after, {})
        step["details"] = {"child_id": child_id, "new_parent": project.group(child_id).parent_id}
        write_steps.append(step)
        print_step(step)
        if project.group(child_id).parent_id != 0:
            fail_check("move group parent", project.group(child_id).parent_id)
        before = after

        # 1.5 add phrase
        phrase_text = f"{TEST_PREFIX} unique phrase"
        phrase_row_id = project.add_phrase(group_id, phrase_text)
        after = measure_project(project, baseline_ids)
        step = check_measure(
            "add phrase",
            before,
            after,
            {"phrases": 1, "phrases_table": 1, "par_value_imp": 1},
        )
        step["details"] = {
            "row_id": phrase_row_id,
            "text": project.phrases(group_id=group_id, limit=1)[0].text,
        }
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.6 move phrase
        project.move_phrase(phrase_row_id, child_id)
        after = measure_project(project, baseline_ids)
        step = check_measure("move phrase", before, after, {})
        moved = project.phrases(group_id=child_id, limit=10)
        step["details"] = {
            "row_id": phrase_row_id,
            "parent_id": moved[0].group_id if moved else None,
        }
        write_steps.append(step)
        print_step(step)
        if not moved or moved[0].group_id != child_id:
            fail_check("move phrase parent", moved[0].group_id if moved else None)
        before = after

        # 1.7 import CSV
        import_group_id = project.create_group(f"{TEST_PREFIX} import", 0)
        after = measure_project(project, baseline_ids)
        step = check_measure("create import group", before, after, {"groups": 1})
        write_steps.append(step)
        print_step(step)
        before = after

        csv_path = workdir / "import.csv"
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["phrase"])
            for text in CSV_PHRASES:
                writer.writerow([text])
        added_csv = project.import_csv(csv_path, import_group_id, column="phrase")
        after = measure_project(project, baseline_ids)
        step = check_measure(
            "import CSV",
            before,
            after,
            {
                "phrases": len(CSV_PHRASES),
                "phrases_table": len(CSV_PHRASES),
                "par_value_imp": len(CSV_PHRASES),
            },
        )
        step["details"] = {"added": added_csv, "expected": len(CSV_PHRASES)}
        write_steps.append(step)
        print_step(step)
        if added_csv != len(CSV_PHRASES):
            fail_check("CSV import count", added_csv)
        before = after

        # 1.8 export CSV and compare
        export_csv_path = workdir / "import_export.csv"
        exported_csv = project.export_csv(export_csv_path, import_group_id)
        exported_rows = read_export_csv(export_csv_path)
        csv_texts = sorted(row["phrase"] for row in exported_rows)
        csv_ok = csv_texts == sorted(CSV_PHRASES)
        export_step = {
            "step": "export CSV",
            "ok": csv_ok and exported_csv == len(CSV_PHRASES),
            "exported": exported_csv,
            "expected": len(CSV_PHRASES),
            "texts_match": csv_ok,
        }
        write_steps.append(export_step)
        log(
            f"  [{'PASS' if export_step['ok'] else 'FAIL'}] export CSV: "
            f"exported={exported_csv} expected={len(CSV_PHRASES)} texts_match={csv_ok}"
        )
        if not export_step["ok"]:
            fail_check("CSV export", export_step)

        # 1.9 import XLSX
        xlsx_path = workdir / "import.xlsx"
        try:
            from openpyxl import Workbook

            workbook = Workbook()
            worksheet = workbook.active
            worksheet.title = "keywords"
            worksheet.append(["phrase"])
            for text in XLSX_PHRASES:
                worksheet.append([text])
            workbook.save(xlsx_path)
            added_xlsx = project.import_xlsx(
                xlsx_path, import_group_id, column="phrase", sheet="keywords"
            )
            after = measure_project(project, baseline_ids)
            step = check_measure(
                "import XLSX",
                before,
                after,
                {
                    "phrases": len(XLSX_PHRASES),
                    "phrases_table": len(XLSX_PHRASES),
                    "par_value_imp": len(XLSX_PHRASES),
                },
            )
            step["details"] = {"added": added_xlsx, "expected": len(XLSX_PHRASES)}
            write_steps.append(step)
            print_step(step)
            if added_xlsx != len(XLSX_PHRASES):
                fail_check("XLSX import count", added_xlsx)
            before = after

            export_xlsx_path = workdir / "import_export.xlsx"
            exported_xlsx = project.export_xlsx(export_xlsx_path, import_group_id)
            from openpyxl import load_workbook

            wb = load_workbook(export_xlsx_path, read_only=True, data_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
            wb.close()
            header = [str(value) for value in rows[0]]
            phrase_index = header.index("phrase")
            xlsx_texts = sorted(
                str(row[phrase_index])
                for row in rows[1:]
                if row and row[phrase_index] is not None
            )
            xlsx_ok = xlsx_texts == sorted(CSV_PHRASES + XLSX_PHRASES)
            export_step = {
                "step": "export XLSX",
                "ok": xlsx_ok and exported_xlsx == len(CSV_PHRASES) + len(XLSX_PHRASES),
                "exported": exported_xlsx,
                "expected": len(CSV_PHRASES) + len(XLSX_PHRASES),
                "texts_match": xlsx_ok,
            }
            write_steps.append(export_step)
            log(
                f"  [{'PASS' if export_step['ok'] else 'FAIL'}] export XLSX: "
                f"exported={exported_xlsx} expected={export_step['expected']} "
                f"texts_match={xlsx_ok}"
            )
            if not export_step["ok"]:
                fail_check("XLSX export", export_step)
        except ImportError:
            log("  [SKIP] XLSX import/export: openpyxl not installed")
            write_steps.append({"step": "import/export XLSX", "ok": True, "skipped": True})

        # 1.10 snapshot with all test rows, before deletion
        snapshot_path = workdir / "modified_with_added.kap"
        copy_database(work_path, snapshot_path)
        snapshot_counts = None
        conn = connect_ro(snapshot_path)
        try:
            snapshot_counts = db_counts(conn)
        finally:
            conn.close()
        report["snapshot_with_added"] = {
            "path": str(snapshot_path),
            "counts": snapshot_counts,
        }
        log(f"  snapshot with test rows: {snapshot_path} counts={snapshot_counts}")

        # 1.11 delete phrase
        project.delete_phrase(phrase_row_id)
        after = measure_project(project, baseline_ids)
        step = check_measure(
            "delete phrase",
            before,
            after,
            {"phrases": -1, "phrases_table": -1, "par_value_imp": -1},
        )
        step["details"] = {"row_id": phrase_row_id}
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.12 delete child group
        project.delete_group(child_id)
        after = measure_project(project, baseline_ids)
        step = check_measure("delete child group", before, after, {"groups": -1})
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.13 delete renamed group
        project.delete_group(group_id)
        after = measure_project(project, baseline_ids)
        step = check_measure("delete renamed group", before, after, {"groups": -1})
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.14 delete import group recursively
        project.delete_group(import_group_id, recursive=True)
        after = measure_project(project, baseline_ids)
        step = check_measure(
            "delete import group recursively",
            before,
            after,
            {
                "groups": -1,
                "phrases": -(len(CSV_PHRASES) + len(XLSX_PHRASES)),
                "phrases_table": -(len(CSV_PHRASES) + len(XLSX_PHRASES)),
                "par_value_imp": -(len(CSV_PHRASES) + len(XLSX_PHRASES)),
            },
        )
        write_steps.append(step)
        print_step(step)
        before = after

        # 1.15 final equality of baseline ids
        final_measure = measure_project(project, baseline_ids)
        ids_equal = all(
            item["missing_count"] == 0 and item["extra_count"] == 0
            for item in final_measure.get("baseline_id_loss", {}).values()
        )
        counts_equal = all(
            final_measure["counts"].get(key, 0) == baseline_counts.get(key, 0)
            for key in COUNT_KEYS
        )
        cleanup_step = {
            "step": "cleanup equality",
            "ok": ids_equal and counts_equal,
            "ids_equal": ids_equal,
            "counts_equal": counts_equal,
            "counts": final_measure["counts"],
            "baseline_id_loss": final_measure.get("baseline_id_loss"),
        }
        write_steps.append(cleanup_step)
        log(
            f"  [{'PASS' if cleanup_step['ok'] else 'FAIL'}] cleanup equality: "
            f"ids_equal={ids_equal} counts_equal={counts_equal}"
        )
        if not cleanup_step["ok"]:
            fail_check("cleanup equality", cleanup_step)

        # 1.16 vacuum
        vacuum_before = measure_project(project, baseline_ids)
        size_before = work_path.stat().st_size
        project.vacuum()
        size_after = work_path.stat().st_size
        vacuum_after = measure_project(project, baseline_ids)
        vacuum_ok = (
            vacuum_after["validate_ok"]
            and vacuum_after["counts"] == vacuum_before["counts"]
            and all(
                item["missing_count"] == 0 and item["extra_count"] == 0
                for item in vacuum_after.get("baseline_id_loss", {}).values()
            )
        )
        vacuum_step = {
            "step": "vacuum",
            "ok": vacuum_ok,
            "size_before": size_before,
            "size_after": size_after,
            "counts": vacuum_after["counts"],
            "validate": {
                "ok": vacuum_after["validate_ok"],
                "integrity_check": vacuum_after["integrity_check"],
                "foreign_key_check": vacuum_after["foreign_key_check"],
                "dangling_parents": vacuum_after["dangling_parents"],
            },
        }
        write_steps.append(vacuum_step)
        log(
            f"  [{'PASS' if vacuum_ok else 'FAIL'}] vacuum: "
            f"{size_before} -> {size_after} bytes, integrity={vacuum_after['integrity_check']}"
        )
        if not vacuum_ok:
            fail_check("vacuum", vacuum_step)

    # ------------------------------------------------------------------
    # 2. schema compatibility
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("2. SCHEMA COMPATIBILITY")
    log("=" * 78)
    final_schema = schema_snapshot(work_path)
    schema_result = schema_diff(baseline_schema, final_schema)
    report["schema"] = schema_result
    log(f"schema identical: {schema_result['identical']}")
    for difference in schema_result["differences"]:
        log(f"  DIFF: {difference}")
    if schema_result["identical"]:
        pass_check("schema drift", "none")
    else:
        fail_check("schema drift", schema_result["differences"])
    log(f"before transient: {schema_result['before']['transient_pragmas']}")
    log(f"after  transient: {schema_result['after']['transient_pragmas']}")
    log(f"before sqlite_sequence: {schema_result['before']['sqlite_sequence']}")
    log(f"after  sqlite_sequence: {schema_result['after']['sqlite_sequence']}")

    # ------------------------------------------------------------------
    # 3. KeyAssort .NET decryption
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("3. KEYASSORT .NET ENCRYPTOR")
    log("=" * 78)
    report["dotnet"] = {}
    if args.skip_dotnet:
        log("skipped (--skip-dotnet)")
        report["dotnet"]["skipped"] = True
    else:
        assembly = Path(args.keyassort_exe)
        if not assembly.exists():
            fail_check("KeyAssort assembly", f"not found: {assembly}")
            report["dotnet"]["error"] = f"not found: {assembly}"
        else:
            for label, target in (
                ("with_added", snapshot_path),
                ("final", work_path),
            ):
                log(f"decrypting {label}: {target}")
                result = run_dotnet_decrypt(
                    target, str(assembly), workdir, label=label
                )
                report["dotnet"][label] = result
                log(
                    f"  [{'PASS' if result.get('ok') else 'FAIL'}] {label}: "
                    f"checked={result.get('checked')}/{result.get('expected')} "
                    f"distinct={result.get('distinct_ciphertexts')} "
                    f"non_ascii={result.get('non_ascii_plaintexts')} "
                    f"mismatches={result.get('mismatch_count')} "
                    f"errors={result.get('error_count')} "
                    f"utf8_failures={result.get('utf8_failure_count')} "
                    f"reenc_failures={result.get('reencryption_failure_count')} "
                    f"py_reenc_failures={result.get('python_reencryption_failure_count')} "
                    f"elapsed={result.get('elapsed_seconds')}s"
                )
                if result.get("plaintext_or_unencrypted_values"):
                    log(
                        f"         unencrypted/plaintext values: "
                        f"{result['plaintext_or_unencrypted_values']}"
                    )
                if not result.get("ok"):
                    fail_check(f".NET decrypt {label}", result)
                else:
                    pass_check(f".NET decrypt {label}", {
                        "checked": result.get("checked"),
                        "distinct": result.get("distinct_ciphertexts"),
                    })

    # ------------------------------------------------------------------
    # 4. split / organize on copies
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("4. SPLIT / ORGANIZE ON COPIES")
    log("=" * 78)
    report["split"] = {}
    report["organize"] = {}
    if args.skip_split_organize:
        log("skipped (--skip-split-organize)")
    else:
        # 4.1 split mixed languages
        split_path = workdir / "split.kap"
        copy_database(baseline_path, split_path)
        with KapProject(split_path) as project:
            before = measure_project(project, baseline_ids)
            mixed_id = project.create_group(f"{TEST_PREFIX} mixed", 0)
            project.add_phrases(mixed_id, MIXED_RU + MIXED_EN)
            # The importer does not set P_S3; set it directly to make the
            # group genuinely mixed-language, as KeyAssort would store it.
            conn = project.connection
            with conn:
                for text in MIXED_RU:
                    conn.execute(
                        "UPDATE ParValueImp SET P_S3 = 'ru' WHERE ID = "
                        "(SELECT PhraseID FROM ResTable WHERE parentID = ? AND Phrase = ?)",
                        (mixed_id, crypto.encrypt(text)),
                    )
                for text in MIXED_EN:
                    conn.execute(
                        "UPDATE ParValueImp SET P_S3 = 'en' WHERE ID = "
                        "(SELECT PhraseID FROM ResTable WHERE parentID = ? AND Phrase = ?)",
                        (mixed_id, crypto.encrypt(text)),
                    )
            after_add = measure_project(project, baseline_ids)
            add_step = check_measure(
                "split setup (mixed group)",
                before,
                after_add,
                {
                    "groups": 1,
                    "phrases": len(MIXED_RU) + len(MIXED_EN),
                    "phrases_table": len(MIXED_RU) + len(MIXED_EN),
                    "par_value_imp": len(MIXED_RU) + len(MIXED_EN),
                },
            )
            write_steps.append(add_step)
            print_step(add_step)

            summary = project.split_mixed_languages(min_phrases=5)
            after = measure_project(project, baseline_ids)
            split_ok = (
                summary["groups_split"] == 1
                and summary["groups_created"] == 1
                and summary["phrases_moved"] == len(MIXED_RU)
                and after["validate_ok"]
                and after["counts"]["phrases"] == after_add["counts"]["phrases"]
                and all(
                    item["missing_count"] == 0
                    for item in after.get("baseline_id_loss", {}).values()
                )
            )
            report["split"] = {
                "ok": split_ok,
                "summary": summary,
                "counts_before": after_add["counts"],
                "counts_after": after["counts"],
                "validate": {
                    "ok": after["validate_ok"],
                    "integrity_check": after["integrity_check"],
                    "foreign_key_check": after["foreign_key_check"],
                    "dangling_parents": after["dangling_parents"],
                },
                "baseline_id_loss": after.get("baseline_id_loss"),
            }
            log(
                f"  [{'PASS' if split_ok else 'FAIL'}] split_mixed_languages: "
                f"split={summary['groups_split']} created={summary['groups_created']} "
                f"moved={summary['phrases_moved']} integrity={after['integrity_check']}"
            )
            if not split_ok:
                fail_check("split_mixed_languages", report["split"])
            else:
                pass_check("split_mixed_languages", summary)

        # 4.2 organize by language
        organize_path = workdir / "organize.kap"
        copy_database(baseline_path, organize_path)
        with KapProject(organize_path) as project:
            before = measure_project(project, baseline_ids)
            top_id = project.create_group(f"{TEST_PREFIX} top level", 0)
            project.add_phrase(top_id, f"{TEST_PREFIX} organize phrase")
            after_add = measure_project(project, baseline_ids)
            add_step = check_measure(
                "organize setup (top-level group)",
                before,
                after_add,
                {"groups": 1, "phrases": 1, "phrases_table": 1, "par_value_imp": 1},
            )
            write_steps.append(add_step)
            print_step(add_step)

            summary = project.organize_by_language(dry_run=False)
            after = measure_project(project, baseline_ids)
            moved_group = project.group(top_id)
            organize_ok = (
                summary["groups"] == 1
                and summary.get("moved") == 1
                and moved_group.parent_id != 0
                and after["validate_ok"]
                and after["counts"]["phrases"] == after_add["counts"]["phrases"]
                and all(
                    item["missing_count"] == 0
                    for item in after.get("baseline_id_loss", {}).values()
                )
            )
            report["organize"] = {
                "ok": organize_ok,
                "summary": summary,
                "moved_group": {
                    "id": top_id,
                    "parent_id": moved_group.parent_id,
                    "path": moved_group.path,
                },
                "counts_before": after_add["counts"],
                "counts_after": after["counts"],
                "validate": {
                    "ok": after["validate_ok"],
                    "integrity_check": after["integrity_check"],
                    "foreign_key_check": after["foreign_key_check"],
                    "dangling_parents": after["dangling_parents"],
                },
                "baseline_id_loss": after.get("baseline_id_loss"),
            }
            log(
                f"  [{'PASS' if organize_ok else 'FAIL'}] organize_by_language: "
                f"groups={summary['groups']} moved={summary.get('moved')} "
                f"new_parent={moved_group.parent_id} integrity={after['integrity_check']}"
            )
            if not organize_ok:
                fail_check("organize_by_language", report["organize"])
            else:
                pass_check("organize_by_language", summary)

    # ------------------------------------------------------------------
    # 5. round-trip
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("5. ROUND-TRIP EXPORT -> EMPTY PROJECT -> EXPORT")
    log("=" * 78)
    report["roundtrip"] = {}
    if args.skip_roundtrip:
        log("skipped (--skip-roundtrip)")
    else:
        export1_path = workdir / "roundtrip_export1.csv"
        export1_count = export_rows(work_path, export1_path)
        export1_rows = read_export_csv(export1_path)
        log(f"export 1: {export1_count} rows -> {export1_path}")

        empty_path = workdir / "empty.kap"
        empty_info = create_empty_project(baseline_path, empty_path)
        log(f"empty project: {empty_path} counts={empty_info['counts']}")

        unique_paths = sorted({row["group_path"] for row in export1_rows})
        log(f"reconstructing {len(unique_paths)} group paths")
        with KapProject(empty_path) as project:
            group_mapping = reconstruct_groups(project, unique_paths)
            import_result = import_export_rows(project, export1_rows, group_mapping)
            log(f"import: {import_result}")
            validate_after_import = project.validate()
            raw_export_path = workdir / "roundtrip_export2_raw.csv"
            raw_export_count = project.export_csv(raw_export_path)
            raw_rows = read_export_csv(raw_export_path)
            raw_compare = compare_row_sets(
                export1_rows, raw_rows, ("group_path", "phrase", "language")
            )
            path_phrase_compare = compare_row_sets(
                export1_rows, raw_rows, ("group_path", "phrase")
            )
            log(
                f"raw re-export: {raw_export_count} rows; "
                f"path+phrase identical={path_phrase_compare['identical']} "
                f"language differences={raw_compare['missing_count'] + raw_compare['extra_count']}"
            )

            restored = restore_export_metadata(project, export1_rows, group_mapping)
            meta_export_path = workdir / "roundtrip_export3_meta.csv"
            meta_export_count = project.export_csv(meta_export_path)
            meta_rows = read_export_csv(meta_export_path)
            meta_compare = compare_row_sets(
                export1_rows, meta_rows, ("group_path", "phrase", "language")
            )
            meta_full_compare = compare_row_sets(
                export1_rows,
                meta_rows,
                ("group_path", "phrase", "language", "region", "intent", "topic", "volume"),
            )
            log(
                f"metadata-restored re-export: {meta_export_count} rows; "
                f"path+phrase+language identical={meta_compare['identical']} "
                f"full metadata identical={meta_full_compare['identical']} "
                f"(restored {restored} rows)"
            )
            validate_final = project.validate()
            group_count = int(
                scalar(project.connection, "SELECT count(*) FROM ResTable WHERE isGroup = 1")
                or 0
            )
            phrase_count = int(
                scalar(project.connection, "SELECT count(*) FROM ResTable WHERE isGroup = 0")
                or 0
            )
            report["roundtrip"] = {
                "ok": (
                    path_phrase_compare["identical"]
                    and meta_compare["identical"]
                    and raw_export_count == export1_count
                    and meta_export_count == export1_count
                    and validate_final["ok"]
                ),
                "export1": {
                    "path": str(export1_path),
                    "rows": export1_count,
                    "unique_group_paths": len(unique_paths),
                },
                "empty_project": empty_info,
                "import": import_result,
                "recreated_groups": group_count,
                "recreated_phrases": phrase_count,
                "raw_compare": raw_compare,
                "path_phrase_compare": path_phrase_compare,
                "metadata_restored": restored,
                "meta_compare": meta_compare,
                "meta_full_compare": meta_full_compare,
                "validate_after_import": {
                    "ok": validate_after_import["ok"],
                    "integrity_check": validate_after_import["integrity_check"],
                    "foreign_key_check": len(validate_after_import["foreign_key_check"]),
                    "dangling_parents": validate_after_import["dangling_parents"],
                    "warnings": validate_after_import["warnings"],
                },
                "validate_final": {
                    "ok": validate_final["ok"],
                    "integrity_check": validate_final["integrity_check"],
                    "foreign_key_check": len(validate_final["foreign_key_check"]),
                    "dangling_parents": validate_final["dangling_parents"],
                    "warnings": validate_final["warnings"],
                },
            }
            if report["roundtrip"]["ok"]:
                pass_check("round-trip", {
                    "rows": export1_count,
                    "groups": group_count,
                })
            else:
                fail_check("round-trip", report["roundtrip"])

    # ------------------------------------------------------------------
    # 6. GUI evidence
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("6. OPEN IN KEYASSORT")
    log("=" * 78)
    report["gui"] = {}
    if args.gui:
        assembly = Path(args.keyassort_exe)
        if not assembly.exists():
            fail_check("GUI assembly", f"not found: {assembly}")
        else:
            screenshot_dir = Path(args.screenshot_dir).resolve()
            for label, target in (
                ("modified", snapshot_path),
                ("final", work_path),
            ):
                screenshot = screenshot_dir / f"keyassort-opened-{label}.png"
                log(f"launching KeyAssort on {target}")
                result = run_gui_evidence(
                    str(assembly),
                    target,
                    workdir,
                    screenshot,
                    label=label,
                )
                try:
                    post = validate_after_keyassort(target, baseline_schema)
                except Exception as exc:  # noqa: BLE001 - reported in the JSON
                    post = {
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                result["post_open_validation"] = post
                result["ok"] = bool(result.get("ok")) and bool(post.get("ok"))
                report["gui"][label] = result
                log(
                    f"  [{'PASS' if result.get('ok') else 'FAIL'}] {label}: "
                    f"title={result.get('title')!r} screenshot={screenshot} "
                    f"post_open_validate={post.get('validate', {}).get('integrity_check')} "
                    f"schema_ok={post.get('schema_ok')}"
                )
                if not result.get("ok"):
                    fail_check(f"GUI {label}", result)
                else:
                    pass_check(f"GUI {label}", {
                        "title": result.get("title"),
                        "screenshot": str(screenshot),
                        "post_open_validation": post.get("validate"),
                    })
    else:
        log("skipped (--gui)")
        report["gui"]["skipped"] = True

    # ------------------------------------------------------------------
    # 7. verdict
    # ------------------------------------------------------------------
    log("")
    log("=" * 78)
    log("7. VERDICT")
    log("=" * 78)
    core_failures = list(report["failures"])
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    report["ok"] = not core_failures
    log(f"checks: {len(report['checks'])}")
    log(f"failures: {len(core_failures)}")
    for failure in core_failures:
        log(f"  - {failure}")
    log("OVERALL: " + ("PASS" if report["ok"] else "FAIL"))
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prove that keyassort-oss writes .kap files compatible with KeyAssort 3.2.5.",
    )
    parser.add_argument("--source", required=True, help="read-only source .kap project")
    parser.add_argument(
        "--workdir",
        default=None,
        help="scratch directory (default: a new temp directory)",
    )
    parser.add_argument(
        "--keyassort-exe",
        default=DEFAULT_KEYASSORT_EXE,
        help="path to KeyAssort.exe (for the .NET Encryptor and GUI evidence)",
    )
    parser.add_argument(
        "--screenshot-dir",
        default="docs/audit/screenshots",
        help="directory for GUI screenshots",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="JSON report path (default: <workdir>/report.json)",
    )
    parser.add_argument("--gui", action="store_true", help="launch a second KeyAssort instance")
    parser.add_argument("--keep", action="store_true", help="keep the scratch directory")
    parser.add_argument("--skip-dotnet", action="store_true", help="skip the .NET decrypt check")
    parser.add_argument("--skip-roundtrip", action="store_true", help="skip the round-trip check")
    parser.add_argument(
        "--skip-split-organize",
        action="store_true",
        help="skip split_mixed_languages / organize_by_language",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.workdir is None:
        args.workdir = tempfile.mkdtemp(prefix="keyassort-compat-")
    workdir = Path(args.workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    if args.json_out is None:
        args.json_out = str(workdir / "report.json")

    try:
        report = verify(args)
    except Exception as exc:  # noqa: BLE001 - the report is the deliverable
        traceback.print_exc()
        report = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }
        report_path = Path(args.json_out)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return 1

    report_path = Path(args.json_out)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"JSON report: {report_path}")
    if args.keep:
        log(f"scratch directory kept at {workdir}")
    elif report_path.is_relative_to(workdir):
        log(
            f"scratch directory kept at {workdir} "
            "(the JSON report is inside it; pass a different --json-out to auto-remove)"
        )
    else:
        shutil.rmtree(workdir, ignore_errors=True)
        log(f"removed scratch directory {workdir}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
