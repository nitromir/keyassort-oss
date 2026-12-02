#!/usr/bin/env python3
"""Benchmark harness for keyassort-oss.

The harness measures the operations the tool actually implements (file
operations, editing, import/export, validation and language tools) on real
and synthetic ``.kap`` projects.  It does **not** implement clustering; the
``cluster`` subcommand only estimates the cost of the tokenisation /
inverted-index / candidate-pair stage so the number can be compared with the
vendor's "100k clustered in a couple of minutes" claim.

Design notes
------------
* Every measured operation runs in a fresh subprocess.  Peak RSS is sampled
  from that subprocess only, so a previous operation cannot inflate the
  memory figure of the next one.
* Each operation has a wall-clock timeout and the command has a global
  budget.  Slow cases are reported as ``timeout`` / ``skipped`` instead of
  hanging the run.
* Synthetic datasets are built with raw SQL inside one transaction.  This is
  the *seed* path, not the library import path; ``import-scaling`` measures
  the library path separately and shows why the seed path exists.
* The schema is copied from a real ``.kap`` file when ``--schema-from`` is
  given (or when the default sample exists), otherwise an embedded copy of
  the real schema is used.

Examples
--------
    PYTHONPATH=src python -X utf8 tools/bench_kap.py env
    PYTHONPATH=src python -X utf8 tools/bench_kap.py real \
        --kap ../vikna-apk/docs/keyword-research/bozzone.kap --outdir D:/Temp/ka-bench
    PYTHONPATH=src python -X utf8 tools/bench_kap.py synthetic \
        --outdir D:/Temp/ka-bench --sizes 100k,500k --budget 420
    PYTHONPATH=src python -X utf8 tools/bench_kap.py import-scaling \
        --outdir D:/Temp/ka-bench --sizes 1k,2k,5k,10k
    PYTHONPATH=src python -X utf8 tools/bench_kap.py plans \
        --kap D:/Temp/ka-bench/synthetic-500000.kap
    PYTHONPATH=src python -X utf8 tools/bench_kap.py cluster \
        --outdir D:/Temp/ka-bench --sizes 10k,50k
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import os
import platform
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:  # psutil is optional; the sampler falls back to tracemalloc
    import psutil  # type: ignore
except ImportError:  # pragma: no cover - depends on the machine
    psutil = None  # type: ignore

try:
    import tracemalloc  # type: ignore
except ImportError:  # pragma: no cover
    tracemalloc = None  # type: ignore

from keyassort import crypto  # noqa: E402
from keyassort import db as kapdb  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402

DEFAULT_SAMPLE = (
    REPO_ROOT.parent / "vikna-apk" / "docs" / "keyword-research" / "bozzone.kap"
)
DEFAULT_OUTDIR = Path(r"D:\Temp\ka-bench")

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

#: Extra indexes used by the ``import-scaling`` experiment.  They are *not*
#: part of the vendor schema; they show what the import path would need to
#: stay linear.
EXTRA_INDEXES: tuple[str, ...] = (
    "CREATE INDEX bench_ix_phrase ON Phrases(Phrase)",
    "CREATE INDEX bench_ix_cluster_sort ON Phrases(Cluster, SortOrder)",
    "CREATE INDEX bench_ix_parent_sort ON ResTable(parentID, SortOrder)",
)

#: Fallback schema (the tables the library touches, copied from the real
#: KeyAssort 3.2.5 schema).  Used only when no reference ``.kap`` is found.
EMBEDDED_SCHEMA: tuple[str, ...] = (
    "CREATE TABLE ResTable (parentID INTEGER DEFAULT 0 NOT NULL, "
    "isGroup BOOLEAN DEFAULT 0 NOT NULL, NameGroup TEXT DEFAULT '' NOT NULL, "
    "Phrase TEXT DEFAULT '' NOT NULL, PhraseID INTEGER DEFAULT 0, "
    "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, BackColor INTEGER DEFAULT -1 NOT NULL, "
    "Disabled BOOLEAN DEFAULT 0 NOT NULL, SortOrder INTEGER NOT NULL, "
    "idUrlSite INTEGER DEFAULT -1 NOT NULL, idTab INTEGER DEFAULT 2 NOT NULL, "
    "Comment TEXT DEFAULT '' NOT NULL)",
    "CREATE TABLE Phrases (Id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, Phrase TEXT NULL, "
    "Cluster INTEGER NOT NULL DEFAULT 0, Visible BOOLEAN NULL DEFAULT 1, "
    "Marker BOOLEAN NULL DEFAULT 0, BackColor INTEGER NOT NULL DEFAULT -1, "
    "Disabled BOOLEAN NOT NULL DEFAULT 0, CntMainPage_Y INTEGER NOT NULL DEFAULT 0, "
    "CntMainPage_G INTEGER NOT NULL DEFAULT 0, idTab INTEGER NOT NULL DEFAULT 1, "
    "idKK INTEGER NOT NULL DEFAULT 0, idUrlRelevantPage_Y INTEGER NULL DEFAULT 0, "
    "idUrlRelevantPage_G INTEGER NULL DEFAULT 0, SortOrder INTEGER NOT NULL DEFAULT 0, "
    "GeoMatchesYandex INTEGER NOT NULL DEFAULT 255, "
    "GeoMatchesGoogle INTEGER NOT NULL DEFAULT 255, "
    "TargetURLId INTEGER DEFAULT -1 NOT NULL)",
    "CREATE TABLE ParValueImp (ID INTEGER PRIMARY KEY NOT NULL, "
    "Phrase TEXT DEFAULT '' NOT NULL, P_S1 TEXT DEFAULT '' NOT NULL, "
    "P_S2 TEXT DEFAULT '' NOT NULL, P_S3 TEXT DEFAULT '' NOT NULL, "
    "P_S4 TEXT DEFAULT '' NOT NULL, P_S5 TEXT DEFAULT '' NOT NULL, "
    "P_S6 TEXT DEFAULT '' NOT NULL, P_S7 TEXT DEFAULT '' NOT NULL, "
    "P_S8 TEXT DEFAULT '' NOT NULL, P_S9 TEXT DEFAULT '' NOT NULL, "
    "P_S10 TEXT DEFAULT '' NOT NULL, P_N1 REAL DEFAULT 0 NOT NULL, "
    "P_N2 REAL DEFAULT 0 NOT NULL, P_N3 REAL DEFAULT 0 NOT NULL, "
    "P_N4 REAL DEFAULT 0 NOT NULL, P_N5 REAL DEFAULT 0 NOT NULL, "
    "P_N6 REAL DEFAULT 0 NOT NULL, P_N7 REAL DEFAULT 0 NOT NULL, "
    "P_N8 REAL DEFAULT 0 NOT NULL, P_N9 REAL DEFAULT 0 NOT NULL, "
    "P_N10 REAL DEFAULT 0 NOT NULL, "
    "P_N1Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N2Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N3Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N4Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N5Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N6Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N7Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N8Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N9Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL, "
    "P_N10Date TEXT DEFAULT '1900-01-01 00:00:00' NOT NULL)",
    "CREATE TABLE Clusters (Id INTEGER PRIMARY KEY NOT NULL, "
    "ParentID INTEGER DEFAULT 0 NOT NULL, Name TEXT DEFAULT '' NOT NULL, "
    "Visible BOOLEAN DEFAULT 1, BackColor INTEGER DEFAULT -1 NOT NULL, "
    "PhraseID INTEGER DEFAULT 0 NOT NULL, Disabled BOOLEAN DEFAULT 0 NOT NULL, "
    "idUrlSite INTEGER DEFAULT -1 NOT NULL, idTab INTEGER DEFAULT 1 NOT NULL, "
    "StrongClustering INTEGER DEFAULT 0 NOT NULL, SortOrder INTEGER DEFAULT 0 NOT NULL)",
    "CREATE TABLE Properties (PropertyName TEXT PRIMARY KEY NOT NULL, "
    "PropertyValue TEXT DEFAULT '' NOT NULL, Description TEXT DEFAULT '' NOT NULL)",
    "CREATE TABLE Tabs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "Name TEXT DEFAULT '' NOT NULL, TypeTab INTEGER NOT NULL, "
    "URLforClustering TEXT DEFAULT '' NOT NULL, Disabled INTEGER DEFAULT 0 NOT NULL, "
    "Position INTEGER DEFAULT 0 NOT NULL)",
    "CREATE TABLE UrlsAll (id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, "
    "url TEXT DEFAULT '' NOT NULL, host TEXT DEFAULT '' NOT NULL, "
    "LocalPath TEXT DEFAULT '' NOT NULL, Protocol TEXT DEFAULT '' NOT NULL)",
    "CREATE TABLE SprUrls (id_phrase INTEGER NOT NULL, npp INTEGER NOT NULL, "
    "id_url INTEGER NOT NULL, nps BOOLEAN DEFAULT 0 NOT NULL, "
    "prSpectr BOOLEAN DEFAULT 0 NOT NULL, prNewRes BOOLEAN DEFAULT 0 NOT NULL, "
    "Disabled BOOLEAN DEFAULT 0 NOT NULL, SearchSystem INTEGER DEFAULT 1 NOT NULL)",
    "CREATE INDEX idxParID ON ResTable (ParentID)",
    "CREATE INDEX idxPhraseID ON ResTable (phraseid)",
    "CREATE INDEX ind_cluster ON Phrases (cluster ASC)",
    "CREATE INDEX ind_parcluster ON Clusters (ParentID ASC)",
    "CREATE INDEX idxTabPhrases ON Phrases (idTab)",
    "CREATE INDEX idxTabClusters ON Clusters (idTab)",
    "CREATE INDEX idxTabResTable ON ResTable (idTab)",
    "CREATE UNIQUE INDEX idxUrl ON UrlsAll (url)",
    "CREATE INDEX idxIdP ON SprUrls (id_phrase)",
)

TOKEN_RE = re.compile(r"[0-9a-z\u00c0-\u024f\u0400-\u04ff]+", re.IGNORECASE)

STOPWORDS = {
    # en / de / it / es
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "is",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
    "und",
    "der",
    "die",
    "das",
    "mit",
    "von",
    "im",
    "zur",
    "per",
    "il",
    "lo",
    "la",
    "le",
    "di",
    "da",
    "del",
    "e",
    "el",
    "los",
    "las",
    "para",
    "con",
    "por",
    # ru
    "и",
    "в",
    "во",
    "на",
    "с",
    "со",
    "по",
    "для",
    "от",
    "до",
    "из",
    "к",
    "у",
    "о",
    "об",
    "не",
    "а",
    "но",
    "или",
    "как",
    "что",
    "это",
}

VOCAB = tuple(f"kw{i:04d}" for i in range(2000))
VOCAB_CUM_WEIGHTS = tuple(
    itertools.accumulate(1.0 / (i + 1) for i in range(len(VOCAB)))
)
LANG_FOR_CAT = ("en", "ru", "de")
INTENTS = ("informational", "transactional", "commercial", "navigational")
REGIONS = ("us", "de", "ru", "it")


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_size(value: str) -> int:
    """Parse ``100000``, ``100k`` or ``1m`` into an integer."""
    raw = str(value).strip().lower().replace("_", "")
    multiplier = 1
    if raw.endswith("k"):
        multiplier = 1_000
        raw = raw[:-1]
    elif raw.endswith("m"):
        multiplier = 1_000_000
        raw = raw[:-1]
    number = float(raw)
    return int(number * multiplier)


def human_bytes(value: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(value) < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def count_tree(nodes: Iterable[Any]) -> int:
    total = 0
    stack = list(nodes)
    while stack:
        node = stack.pop()
        total += 1
        stack.extend(getattr(node, "children", ()) or ())
    return total


def environment_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "captured_at": now_iso(),
        "python": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "machine": platform.machine(),
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_module": getattr(sqlite3, "version", "n/a"),
        "cwd": os.getcwd(),
        "repo_root": str(REPO_ROOT),
        "env_PYTHONPATH": os.environ.get("PYTHONPATH", ""),
    }
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
            info["ram_total_bytes"] = vm.total
            info["ram_available_bytes"] = vm.available
            info["cpu_count_logical"] = psutil.cpu_count(logical=True)
            info["cpu_count_physical"] = psutil.cpu_count(logical=False)
        except Exception:  # pragma: no cover - defensive
            pass
    for module_name in (
        "psutil",
        "cryptography",
        "openpyxl",
        "fastapi",
        "numpy",
        "scipy",
    ):
        try:
            module = __import__(module_name)
            info[f"{module_name}_version"] = getattr(module, "__version__", "unknown")
        except Exception:
            info[f"{module_name}_version"] = None
    return info


# ---------------------------------------------------------------------------
# memory sampling
# ---------------------------------------------------------------------------
class MemSampler:
    """Sample the current process RSS (or traced Python memory) in a thread."""

    def __init__(self, interval: float = 0.005) -> None:
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc = psutil.Process() if psutil is not None else None
        self._tracemalloc = self._proc is None and tracemalloc is not None
        self.baseline = self._current()
        self.peak = self.baseline
        self.samples = 0

    def _current(self) -> int:
        if self._proc is not None:
            try:
                return int(self._proc.memory_info().rss)
            except Exception:  # pragma: no cover - process may exit
                return 0
        if self._tracemalloc and tracemalloc is not None:
            return int(tracemalloc.get_traced_memory()[0])
        return 0

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            value = self._current()
            self.samples += 1
            if value > self.peak:
                self.peak = value

    def start(self) -> "MemSampler":
        if self._tracemalloc and tracemalloc is not None:
            tracemalloc.start()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        peak = max(self.peak, self._current())
        result = {
            "baseline_rss_bytes": self.baseline,
            "peak_rss_bytes": peak,
            "delta_rss_bytes": max(0, peak - self.baseline),
            "baseline_rss_mb": round(self.baseline / 1024 / 1024, 1),
            "peak_rss_mb": round(peak / 1024 / 1024, 1),
            "delta_rss_mb": round(max(0, peak - self.baseline) / 1024 / 1024, 1),
            "samples": self.samples,
            "source": "psutil" if self._proc is not None else "tracemalloc",
        }
        if self._tracemalloc and tracemalloc is not None:
            try:
                _, traced_peak = tracemalloc.get_traced_memory()
                result["tracemalloc_peak_mb"] = round(traced_peak / 1024 / 1024, 1)
                tracemalloc.stop()
            except Exception:  # pragma: no cover
                pass
        return result


# ---------------------------------------------------------------------------
# schema helpers
# ---------------------------------------------------------------------------
def extract_schema(reference: str | os.PathLike[str]) -> list[str]:
    """Return the DDL statements of a real ``.kap`` file in creation order."""
    conn = kapdb.open_connection(reference, readonly=True)
    try:
        rows = conn.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY "
            "CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 WHEN 'view' THEN 2 ELSE 3 END, name"
        ).fetchall()
    finally:
        conn.close()
    statements: list[str] = []
    for row in rows:
        sql = str(row["sql"]).strip()
        if sql:
            statements.append(sql)
    return statements


def resolve_reference(explicit: str | None) -> tuple[list[str], str]:
    """Return ``(statements, source_label)`` for the schema to use."""
    candidates: list[tuple[str, str]] = []
    if explicit:
        candidates.append((explicit, f"reference:{explicit}"))
    if DEFAULT_SAMPLE.exists():
        candidates.append((str(DEFAULT_SAMPLE), f"default-sample:{DEFAULT_SAMPLE}"))
    for path, label in candidates:
        try:
            statements = extract_schema(path)
        except Exception as exc:  # pragma: no cover - defensive
            print(f"warning: cannot read schema from {path}: {exc}", file=sys.stderr)
            continue
        if statements:
            return statements, label
    return list(EMBEDDED_SCHEMA), "embedded"


def create_schema(conn: sqlite3.Connection, statements: Sequence[str]) -> None:
    for statement in statements:
        conn.execute(statement)


def index_columns(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    try:
        indexes = conn.execute(f'PRAGMA index_list("{table}")').fetchall()
    except sqlite3.Error:
        return result
    for index in indexes:
        name = str(index[1])
        try:
            info = conn.execute(f'PRAGMA index_info("{name}")').fetchall()
        except sqlite3.Error:
            info = []
        result.append(
            {
                "name": name,
                "unique": bool(index[2]),
                "origin": str(index[3]) if len(index) > 3 else "",
                "columns": [str(row[2]) for row in info],
            }
        )
    return result


def detect_missing_indexes(conn: sqlite3.Connection) -> dict[str, Any]:
    """Report whether the hot lookups have usable indexes."""
    phrases = index_columns(conn, "Phrases")
    restable = index_columns(conn, "ResTable")

    def starts_with(indexes: list[dict[str, Any]], columns: Sequence[str]) -> bool:
        wanted = [column.lower() for column in columns]
        for index in indexes:
            have = [str(column).lower() for column in index["columns"]]
            if have[: len(wanted)] == wanted:
                return True
        return False

    return {
        "phrases_phrase_index": starts_with(phrases, ["Phrase"]),
        "phrases_cluster_sort_index": starts_with(phrases, ["Cluster", "SortOrder"]),
        "restable_parent_sort_index": starts_with(restable, ["parentID", "SortOrder"]),
        "restable_isgroup_parent_index": starts_with(restable, ["isGroup", "parentID"]),
        "phrases_indexes": phrases,
        "restable_indexes": restable,
    }


# ---------------------------------------------------------------------------
# synthetic dataset builder
# ---------------------------------------------------------------------------
def _insert_group(conn: sqlite3.Connection, name: str, parent: int, sort: int) -> int:
    encrypted = crypto.encrypt(name)
    cursor = conn.execute(
        "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, "
        "Disabled, SortOrder, idUrlSite, idTab, Comment) "
        "VALUES (?, 1, ?, ?, 0, -1, 0, ?, -1, 2, '')",
        (int(parent), encrypted, encrypted, int(sort)),
    )
    return int(cursor.lastrowid or 0)


def build_group_tree(conn: sqlite3.Connection, n_groups: int) -> list[tuple[int, str]]:
    """Create a language-category / topic / leaf tree and return the leaves."""
    n_groups = max(8, int(n_groups))
    n_cats = min(3, max(1, n_groups // 4))
    n_mids = min(8 * n_cats, max(1, n_groups // 2))
    n_leaves = max(1, n_groups - n_cats - n_mids)

    categories: list[int] = []
    for cat in range(n_cats):
        categories.append(
            _insert_group(conn, ("АНГЛИЙСКИЙ", "РУССКИЙ", "DEUTSCH")[cat], 0, cat + 1)
        )
    mids: list[tuple[int, int]] = []
    for mid in range(n_mids):
        cat = mid % n_cats
        sort = mid // n_cats + 1
        mids.append(
            (_insert_group(conn, f"topic {mid:05d}", categories[cat], sort), cat)
        )
    leaves: list[tuple[int, str]] = []
    for leaf in range(n_leaves):
        mid_id, cat = mids[leaf % len(mids)]
        sort = leaf // len(mids) + 1
        leaves.append(
            (_insert_group(conn, f"group {leaf:06d}", mid_id, sort), LANG_FOR_CAT[cat])
        )
    return leaves


def build_synthetic(
    path: str | os.PathLike[str],
    n_result: int,
    *,
    reference: str | None = None,
    seed: int = 42,
    clustered_ratio: float = 0.10,
) -> dict[str, Any]:
    """Create a synthetic ``.kap`` project with ``n_result`` result phrases.

    ``n_result`` phrases are placed in ``ResTable`` (the results tree).  An
    additional ``clustered_ratio`` share is written to ``Phrases`` with a real
    ``Cluster`` id and no ``ResTable`` row, mirroring the ratio in the real
    sample (13,889 ``Phrases`` rows for 12,246 result phrases).
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    statements, schema_source = resolve_reference(reference)
    rng = random.Random(int(seed))
    n_clustered = int(n_result * clustered_ratio)
    n_total = n_result + n_clustered
    n_groups = max(8, n_result // 200)
    chunk = 5_000

    sampler = MemSampler().start()
    started = time.perf_counter()
    conn = sqlite3.connect(str(target), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        create_schema(conn, statements)
        conn.execute(
            "INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('VersionProjectDB', '16')"
        )
        conn.execute(
            "INSERT INTO Properties (PropertyName, PropertyValue) VALUES ('CntTOP', '20')"
        )
        conn.execute(
            "INSERT INTO Tabs (Name, TypeTab, Position) VALUES ('Вкладка', 0, 0)"
        )
        conn.execute(
            "INSERT INTO Tabs (Name, TypeTab, Position) VALUES ('Вкладка', 1, 0)"
        )
        conn.execute("BEGIN")
        leaves = build_group_tree(conn, n_groups)
        # Cluster tree: the -1 "all clusters" sentinel plus real clusters.
        conn.execute(
            "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, Disabled, "
            "idUrlSite, idTab, StrongClustering, SortOrder) "
            "VALUES (-1, 0, ?, 1, -1, 0, 0, -1, 1, 0, 1)",
            (crypto.encrypt("Все кластеры"),),
        )
        n_clusters = 20
        for cluster_id in range(1, n_clusters + 1):
            conn.execute(
                "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, Disabled, "
                "idUrlSite, idTab, StrongClustering, SortOrder) "
                "VALUES (?, 0, ?, 1, -1, 0, 0, -1, 1, 0, ?)",
                (
                    cluster_id,
                    crypto.encrypt(f"cluster {cluster_id:03d}"),
                    cluster_id + 1,
                ),
            )

        phrase_rows: list[tuple[Any, ...]] = []
        meta_rows: list[tuple[Any, ...]] = []
        result_rows: list[tuple[Any, ...]] = []
        n_leaves = len(leaves)

        def flush() -> None:
            if not phrase_rows:
                return
            conn.executemany(
                "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled, "
                "idTab, SortOrder) VALUES (?, ?, ?, ?, 0, -1, 0, 1, ?)",
                phrase_rows,
            )
            conn.executemany(
                "INSERT INTO ParValueImp (ID, Phrase, P_S1, P_S2, P_S3, P_S4, P_N1) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                meta_rows,
            )
            if result_rows:
                conn.executemany(
                    "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                    "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
                    "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, 2, '')",
                    result_rows,
                )
            phrase_rows.clear()
            meta_rows.clear()
            result_rows.clear()

        for index in range(n_total):
            phrase_id = index + 1
            if index < n_result:
                gid, language = leaves[index % n_leaves]
                sort_order = index // n_leaves
                tokens = rng.choices(
                    VOCAB, cum_weights=VOCAB_CUM_WEIGHTS, k=rng.randint(4, 6)
                )
                text = " ".join(tokens)
                encrypted = crypto.encrypt(text)
                phrase_rows.append((phrase_id, encrypted, -1, 0, sort_order))
                meta_rows.append(
                    (
                        phrase_id,
                        encrypted,
                        INTENTS[index % len(INTENTS)],
                        REGIONS[index % len(REGIONS)],
                        language,
                        f"topic-{index % 97:02d}",
                        float(rng.randint(0, 5000)),
                    )
                )
                result_rows.append((gid, encrypted, phrase_id, sort_order))
            else:
                cluster_id = 1 + ((index - n_result) % n_clusters)
                tokens = rng.choices(
                    VOCAB, cum_weights=VOCAB_CUM_WEIGHTS, k=rng.randint(4, 6)
                )
                text = f"cluster {index - n_result} " + " ".join(tokens)
                encrypted = crypto.encrypt(text)
                phrase_rows.append(
                    (phrase_id, encrypted, cluster_id, 1, index - n_result)
                )
                meta_rows.append(
                    (
                        phrase_id,
                        encrypted,
                        INTENTS[index % len(INTENTS)],
                        REGIONS[index % len(REGIONS)],
                        "en",
                        f"topic-{index % 97:02d}",
                        float(rng.randint(0, 5000)),
                    )
                )
            if len(phrase_rows) >= chunk:
                flush()
        flush()
        conn.execute("COMMIT")
        size_bytes = target.stat().st_size
    finally:
        conn.close()
    elapsed = time.perf_counter() - started
    memory = sampler.stop()
    return {
        "path": str(target),
        "kind": "synthetic",
        "requested_result_phrases": n_result,
        "result_phrases": n_result,
        "clustered_phrases": n_clustered,
        "total_phrases": n_total,
        "groups": n_groups,
        "schema_source": schema_source,
        "seed_seconds": round(elapsed, 2),
        "seed_rows_per_sec": round(n_total / elapsed, 0) if elapsed else None,
        "file_bytes": size_bytes,
        "seed_memory": memory,
    }


# ---------------------------------------------------------------------------
# operation runner (subprocess)
# ---------------------------------------------------------------------------
def run_op_record(
    name: str,
    kap_path: str | os.PathLike[str],
    outdir: Path,
    *,
    timeout: float = 300.0,
    extra: Sequence[str] = (),
) -> dict[str, Any]:
    """Run one operation in a fresh subprocess and return its JSON record."""
    result_path = outdir / f"op-{name}-{uuid.uuid4().hex}.json"
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(Path(__file__).resolve()),
        "_op",
        "--name",
        name,
        "--kap",
        str(kap_path),
        "--result",
        str(result_path),
        *extra,
    ]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC_DIR)
    env["PYTHONIOENCODING"] = "utf-8"
    started = time.perf_counter()
    timed_out = False
    stdout = ""
    stderr = ""
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            cwd=str(REPO_ROOT),
        )
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
    except subprocess.TimeoutExpired:
        timed_out = True
    wall = time.perf_counter() - started
    record: dict[str, Any] = {
        "op": name,
        "kap": str(kap_path),
        "wall_seconds": round(wall, 3),
        "ok": False,
        "timed_out": timed_out,
        "stdout_tail": stdout[-500:],
        "stderr_tail": stderr[-1500:],
    }
    if result_path.exists():
        try:
            record.update(load_json(result_path))
            record["ok"] = bool(record.get("ok"))
        except Exception as exc:  # pragma: no cover - defensive
            record["error"] = f"cannot parse result: {exc}"
        finally:
            try:
                result_path.unlink()
            except OSError:
                pass
    elif timed_out:
        record["error"] = f"timeout after {timeout:.0f}s"
    else:
        record["error"] = "no result file"
    return record


def _op(args: argparse.Namespace) -> int:
    """Execute exactly one measured operation and write a JSON record."""
    name = args.name
    path = Path(args.kap)
    sampler = MemSampler().start()
    started = time.perf_counter()
    payload: dict[str, Any] = {"op": name, "kap": str(path), "ok": False}
    try:
        if name == "info":
            with KapProject(path, readonly=True) as project:
                info = project.info()
                stats = project.stats()
            payload.update(
                ok=True,
                rows=info.counts.get("phrases"),
                counts=info.counts,
                groups=stats["groups"],
                phrases=stats["phrases"],
                clusters=stats["clusters"],
                urls=stats["urls"],
                languages=stats["languages"],
                size_bytes=info.size_bytes,
            )
        elif name == "stats":
            with KapProject(path, readonly=True) as project:
                stats = project.stats()
            payload.update(ok=True, rows=stats["phrases"], extra=stats)
        elif name == "tree":
            with KapProject(path, readonly=True) as project:
                roots = project.tree()
            payload.update(ok=True, rows=count_tree(roots), roots=len(roots))
        elif name == "groups":
            with KapProject(path, readonly=True) as project:
                groups = project.groups()
            payload.update(ok=True, rows=len(groups))
        elif name == "phrases_page":
            with KapProject(path, readonly=True) as project:
                phrases = project.phrases(limit=args.limit)
            payload.update(
                ok=True,
                rows=len(phrases),
                first=(phrases[0].text[:60] if phrases else ""),
                last=(phrases[-1].text[:60] if phrases else ""),
            )
        elif name == "search_first":
            with KapProject(path, readonly=True) as project:
                phrases = project.search_phrases(args.search, limit=args.limit)
            payload.update(
                ok=True, rows=len(phrases), query=args.search, limit=args.limit
            )
        elif name == "search_all":
            with KapProject(path, readonly=True) as project:
                phrases = project.phrases(search=args.search, limit=0)
            payload.update(
                ok=True,
                rows=len(phrases),
                query=args.search,
                matched_bytes=sum(len(item.text.encode("utf-8")) for item in phrases),
            )
        elif name == "validate":
            with KapProject(path, readonly=True) as project:
                report = project.validate()
            payload.update(
                ok=True,
                rows=report["counts"].get("phrases"),
                valid=bool(report["ok"]),
                problems=len(report["problems"]),
                warnings=len(report["warnings"]),
                counts=report["counts"],
                integrity_check=report["integrity_check"],
            )
        elif name == "integrity_check":
            conn = kapdb.open_connection(path, readonly=True)
            try:
                started_check = time.perf_counter()
                result = conn.execute("PRAGMA integrity_check").fetchone()
                payload.update(
                    ok=True,
                    rows=0,
                    integrity_check=str(result[0]) if result else "unknown",
                    check_seconds=round(time.perf_counter() - started_check, 3),
                )
            finally:
                conn.close()
        elif name == "export_csv":
            destination = Path(args.out)
            with KapProject(path, readonly=True) as project:
                count = project.export_csv(destination)
            payload.update(
                ok=True,
                rows=count,
                output=str(destination),
                output_bytes=destination.stat().st_size if destination.exists() else 0,
            )
        elif name == "export_xlsx":
            destination = Path(args.out)
            with KapProject(path, readonly=True) as project:
                count = project.export_xlsx(destination)
            payload.update(
                ok=True,
                rows=count,
                output=str(destination),
                output_bytes=destination.stat().st_size if destination.exists() else 0,
            )
        elif name == "vacuum":
            with KapProject(path) as project:
                backup_started = time.perf_counter()
                backup = project.make_backup()
                backup_seconds = time.perf_counter() - backup_started
                vacuum_started = time.perf_counter()
                project.connection.execute("VACUUM")
                vacuum_seconds = time.perf_counter() - vacuum_started
            payload.update(
                ok=True,
                rows=0,
                backup=str(backup),
                backup_seconds=round(backup_seconds, 3),
                vacuum_seconds=round(vacuum_seconds, 3),
                file_bytes=path.stat().st_size,
            )
        elif name == "import":
            texts = [f"bench import keyword {index:07d}" for index in range(args.rows)]
            with KapProject(path) as project:
                started_import = time.perf_counter()
                result = project.add_phrases(args.group, texts)
                import_seconds = time.perf_counter() - started_import
            payload.update(
                ok=True,
                rows=int(result["added"]),
                requested=args.rows,
                skipped=int(result["skipped"]),
                import_seconds=round(import_seconds, 3),
                rows_per_sec=round(result["added"] / import_seconds, 1)
                if import_seconds
                else None,
            )
        elif name == "import_csv":
            with KapProject(path) as project:
                group_started = time.perf_counter()
                group_id = project.create_group("bench-import")
                group_seconds = time.perf_counter() - group_started
                import_started = time.perf_counter()
                added = project.import_csv(args.csv, group_id)
                import_seconds = time.perf_counter() - import_started
            payload.update(
                ok=True,
                rows=int(added),
                group_id=group_id,
                group_create_seconds=round(group_seconds, 3),
                import_seconds=round(import_seconds, 3),
                rows_per_sec=round(added / import_seconds, 1)
                if import_seconds
                else None,
            )
        elif name == "cluster":
            payload.update(_cluster_experiment(path, args))
        else:
            raise SystemExit(f"unknown op: {name}")
    except Exception as exc:  # noqa: BLE001 - the record must survive any failure
        payload["ok"] = False
        payload["error"] = f"{type(exc).__name__}: {exc}"
    payload["seconds"] = round(time.perf_counter() - started, 3)
    payload["memory"] = sampler.stop()
    write_json(Path(args.result), payload)
    return 0 if payload.get("ok") else 1


def _cluster_experiment(path: Path, args: argparse.Namespace) -> dict[str, Any]:
    """Tokenise phrases, build an inverted index and count candidate pairs."""
    limit = int(args.limit)
    max_df = int(args.max_df)
    min_shared = int(args.min_shared)
    conn = kapdb.open_connection(path, readonly=True)
    try:
        loaded_started = time.perf_counter()
        if limit > 0:
            rows = conn.execute(
                "SELECT Phrase FROM Phrases LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT Phrase FROM Phrases").fetchall()
        texts = [crypto.decrypt_cached(str(row[0] or "")) for row in rows]
        load_seconds = time.perf_counter() - loaded_started
    finally:
        conn.close()

    tokenize_started = time.perf_counter()
    token_lists: list[list[str]] = []
    total_tokens = 0
    for text in texts:
        tokens = [token.lower() for token in TOKEN_RE.findall(text)]
        tokens = [
            token for token in tokens if len(token) > 1 and token not in STOPWORDS
        ]
        token_lists.append(tokens)
        total_tokens += len(tokens)
    tokenize_seconds = time.perf_counter() - tokenize_started

    index_started = time.perf_counter()
    index: dict[str, list[int]] = defaultdict(list)
    for phrase_id, tokens in enumerate(token_lists):
        for token in set(tokens):
            index[token].append(phrase_id)
    index_seconds = time.perf_counter() - index_started

    candidates_started = time.perf_counter()
    pairs = 0
    skipped_tokens = 0
    max_candidates = 0
    for phrase_id, tokens in enumerate(token_lists):
        candidates: Counter[int] = Counter()
        for token in set(tokens):
            posting = index.get(token)
            if not posting:
                continue
            if len(posting) > max_df:
                skipped_tokens += 1
                continue
            candidates.update(posting)
        if phrase_id in candidates:
            candidates[phrase_id] -= 1
            if candidates[phrase_id] <= 0:
                del candidates[phrase_id]
        max_candidates = max(max_candidates, len(candidates))
        # Every pair is counted twice (once from each side); divide at the end.
        pairs += sum(1 for shared in candidates.values() if shared >= min_shared)
    pairs //= 2
    candidates_seconds = time.perf_counter() - candidates_started

    return {
        "ok": True,
        "rows": len(texts),
        "load_seconds": round(load_seconds, 3),
        "tokenize_seconds": round(tokenize_seconds, 3),
        "index_seconds": round(index_seconds, 3),
        "candidates_seconds": round(candidates_seconds, 3),
        "total_seconds": round(
            load_seconds + tokenize_seconds + index_seconds + candidates_seconds, 3
        ),
        "tokens": total_tokens,
        "unique_tokens": len(index),
        "postings": sum(len(posting) for posting in index.values()),
        "tokens_over_max_df": skipped_tokens,
        "max_df": max_df,
        "min_shared": min_shared,
        "candidate_pairs": pairs,
        "pairs_per_phrase": round(pairs / len(texts), 3) if texts else 0,
        "max_candidates_per_phrase": max_candidates,
        "estimated_pair_set_mb": round(pairs * 72 / 1024 / 1024, 1),
        "estimated_pair_arrays_mb": round(pairs * 8 / 1024 / 1024, 1),
    }


# ---------------------------------------------------------------------------
# result table rendering
# ---------------------------------------------------------------------------
def render_table(records: Sequence[dict[str, Any]]) -> str:
    lines = [
        "| dataset | op | rows | seconds | rows/s | peak RSS MB | delta MB | status |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for record in records:
        memory = record.get("memory") or {}
        rows = record.get("rows")
        seconds = record.get("seconds")
        if seconds is None:
            seconds = record.get("wall_seconds")
        rate = record.get("rows_per_sec")
        if rate is None and rows and seconds:
            try:
                rate = round(float(rows) / float(seconds), 1)
            except (TypeError, ZeroDivisionError):
                rate = None
        status = (
            "ok"
            if record.get("ok")
            else ("timeout" if record.get("timed_out") else "fail")
        )
        lines.append(
            "| {dataset} | {op} | {rows} | {seconds} | {rate} | {peak} | {delta} | {status} |".format(
                dataset=record.get("dataset", Path(str(record.get("kap", ""))).name),
                op=record.get("op", ""),
                rows=rows if rows is not None else "",
                seconds=seconds if seconds is not None else "",
                rate=rate if rate is not None else "",
                peak=memory.get("peak_rss_mb", ""),
                delta=memory.get("delta_rss_mb", ""),
                status=status,
            )
        )
    return "\n".join(lines)


def save_results(outdir: Path, name: str, payload: dict[str, Any]) -> Path:
    path = outdir / f"{name}.json"
    write_json(path, payload)
    return path


# ---------------------------------------------------------------------------
# command: env
# ---------------------------------------------------------------------------
def cmd_env(args: argparse.Namespace) -> int:
    info = environment_info()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if args.outdir:
        save_results(Path(args.outdir), "env", info)
    return 0


# ---------------------------------------------------------------------------
# command: real
# ---------------------------------------------------------------------------
REAL_OPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("info", ()),
    ("stats", ()),
    ("tree", ()),
    ("groups", ()),
    ("phrases_page", ("--limit", "500")),
    ("search_first", ("--search", "crm", "--limit", "100")),
    ("search_all", ("--search", "crm")),
    ("validate", ()),
    ("integrity_check", ()),
    ("export_csv", ()),
    ("export_xlsx", ()),
)


def cmd_real(args: argparse.Namespace) -> int:
    source = Path(args.kap).expanduser().resolve()
    if not source.exists():
        print(f"error: project not found: {source}", file=sys.stderr)
        return 2
    outdir = Path(args.outdir or DEFAULT_OUTDIR) / "real"
    outdir.mkdir(parents=True, exist_ok=True)
    work = outdir / source.name
    if args.force or not work.exists():
        copy_started = time.perf_counter()
        shutil.copy2(source, work)
        copy_seconds = time.perf_counter() - copy_started
    else:
        copy_seconds = None
    print(f"source: {source} ({human_bytes(source.stat().st_size)})")
    print(f"work copy: {work}")

    records: list[dict[str, Any]] = []
    budget = float(args.budget)
    started = time.perf_counter()

    def remaining() -> float:
        return budget - (time.perf_counter() - started)

    def run(
        name: str, extra: Sequence[str] = (), *, timeout: float | None = None
    ) -> dict[str, Any]:
        if remaining() <= 1:
            record = {
                "op": name,
                "dataset": work.name,
                "ok": False,
                "skipped": True,
                "error": "budget exhausted",
            }
            records.append(record)
            return record
        limit = min(float(timeout or args.timeout), max(5.0, remaining()))
        record = run_op_record(name, work, outdir, timeout=limit, extra=extra)
        record["dataset"] = work.name
        records.append(record)
        print(
            f"  {name:<16} {record.get('seconds', record.get('wall_seconds')):>8} s  "
            f"rows={record.get('rows', '')}  ok={record.get('ok')}"
        )
        return record

    for name, extra in REAL_OPS:
        if name == "export_csv":
            run(name, (*extra, "--out", str(outdir / "bozzone-export.csv")))
        elif name == "export_xlsx":
            if args.skip_xlsx:
                continue
            run(name, (*extra, "--out", str(outdir / "bozzone-export.xlsx")))
        else:
            run(name, extra)

    # The library import path: create a group and import a bounded CSV.
    if args.import_rows > 0:
        csv_path = outdir / f"import-{args.import_rows}.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["phrase"])
            for index in range(args.import_rows):
                writer.writerow([f"bench import phrase {index:07d}"])
        run("import_csv", ("--csv", str(csv_path)))

    # Vacuum last: it modifies the work copy and creates a backup.
    run("vacuum")

    payload = {
        "kind": "real",
        "captured_at": now_iso(),
        "environment": environment_info(),
        "source": str(source),
        "source_bytes": source.stat().st_size,
        "work_copy": str(work),
        "copy_seconds": round(copy_seconds, 3) if copy_seconds is not None else None,
        "budget_seconds": budget,
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "records": records,
    }
    path = save_results(outdir, "real-bench", payload)
    print()
    print(render_table(records))
    print(f"\nresults: {path}")
    return 0


# ---------------------------------------------------------------------------
# command: synthetic
# ---------------------------------------------------------------------------
SYNTHETIC_OPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("info", ()),
    ("stats", ()),
    ("tree", ()),
    ("groups", ()),
    ("phrases_page", ("--limit", "500")),
    ("search_first", ("--search", "kw0001", "--limit", "100")),
    ("search_all", ("--search", "kw1400")),
    ("validate", ()),
    ("integrity_check", ()),
    ("export_csv", ()),
)


def _find_leaf_group(path: Path) -> int:
    conn = kapdb.open_connection(path, readonly=True)
    try:
        row = conn.execute(
            "SELECT id FROM ResTable WHERE isGroup = 1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def cmd_synthetic(args: argparse.Namespace) -> int:
    outdir = Path(args.outdir or DEFAULT_OUTDIR) / "synthetic"
    outdir.mkdir(parents=True, exist_ok=True)
    sizes = [parse_size(value) for value in str(args.sizes).split(",") if value.strip()]
    budget = float(args.budget)
    started = time.perf_counter()
    records: list[dict[str, Any]] = []
    datasets: list[dict[str, Any]] = []

    for size in sorted(sizes):
        path = outdir / f"synthetic-{size}.kap"
        if args.force or not path.exists():
            print(f"building {path} ...")
            meta = build_synthetic(
                path,
                size,
                reference=args.schema_from,
                seed=args.seed,
                clustered_ratio=args.clustered_ratio,
            )
        else:
            meta = {
                "path": str(path),
                "kind": "synthetic",
                "requested_result_phrases": size,
                "result_phrases": size,
                "file_bytes": path.stat().st_size,
                "reused": True,
            }
        meta["dataset"] = path.name
        datasets.append(meta)
        print(
            f"dataset {path.name}: {human_bytes(meta.get('file_bytes', 0))}"
            f" seed={meta.get('seed_seconds', 'reused')}s"
        )

        def remaining() -> float:
            return budget - (time.perf_counter() - started)

        def run(
            name: str, extra: Sequence[str] = (), *, timeout: float | None = None
        ) -> None:
            if remaining() <= 1:
                records.append(
                    {
                        "op": name,
                        "dataset": path.name,
                        "ok": False,
                        "skipped": True,
                        "error": "budget exhausted",
                    }
                )
                return
            limit = min(float(timeout or args.timeout), max(5.0, remaining()))
            record = run_op_record(name, path, outdir, timeout=limit, extra=extra)
            record["dataset"] = path.name
            records.append(record)
            print(
                f"  {name:<16} {record.get('seconds', record.get('wall_seconds')):>8} s  "
                f"rows={record.get('rows', '')}  ok={record.get('ok')}"
            )

        for name, extra in SYNTHETIC_OPS:
            if name == "export_csv":
                run(name, (*extra, "--out", str(outdir / f"{path.stem}-export.csv")))
            else:
                run(name, extra)

        # Bounded measurement of the library import path at this scale.
        import_rows = int(args.import_rows)
        if import_rows <= 0:
            import_rows = max(50, min(1000, int(20_000_000 / max(1, size))))
        group_id = _find_leaf_group(path)
        run("import", ("--group", str(group_id), "--rows", str(import_rows)))
        run("vacuum")

    payload = {
        "kind": "synthetic",
        "captured_at": now_iso(),
        "environment": environment_info(),
        "sizes": sizes,
        "clustered_ratio": args.clustered_ratio,
        "schema_from": args.schema_from,
        "budget_seconds": budget,
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "datasets": datasets,
        "records": records,
    }
    label = "synthetic-bench-" + "-".join(str(size) for size in sorted(sizes))
    path = save_results(outdir, label, payload)
    print()
    print(render_table(records))
    print(f"\nresults: {path}")
    return 0


# ---------------------------------------------------------------------------
# command: import-scaling
# ---------------------------------------------------------------------------
def cmd_import_scaling(args: argparse.Namespace) -> int:
    outdir = Path(args.outdir or DEFAULT_OUTDIR) / "import-scaling"
    outdir.mkdir(parents=True, exist_ok=True)
    sizes = [parse_size(value) for value in str(args.sizes).split(",") if value.strip()]
    records: list[dict[str, Any]] = []
    started = time.perf_counter()

    for size in sorted(sizes):
        base = outdir / f"seed-{size}.kap"
        if args.force or not base.exists():
            print(f"building {base} ...")
            build_synthetic(
                base,
                size,
                reference=args.schema_from,
                seed=args.seed,
                clustered_ratio=0.0,
            )
        group_id = _find_leaf_group(base)

        # Baseline: the schema as KeyAssort writes it.
        baseline = outdir / f"import-{size}.kap"
        shutil.copy2(base, baseline)
        record = run_op_record(
            "import",
            baseline,
            outdir,
            timeout=args.timeout,
            extra=("--group", str(group_id), "--rows", str(size)),
        )
        record["dataset"] = f"synthetic-{size}"
        record["variant"] = "vendor-schema"
        record["seed_phrases"] = size
        records.append(record)
        print(
            f"  baseline {size:>8}: {record.get('seconds')} s  "
            f"{record.get('rows_per_sec')} rows/s  ok={record.get('ok')}"
        )

        # Same data plus the three indexes the hot import queries need.
        indexed = outdir / f"import-{size}-indexed.kap"
        shutil.copy2(base, indexed)
        conn = sqlite3.connect(str(indexed), isolation_level=None)
        try:
            for statement in EXTRA_INDEXES:
                conn.execute(statement)
        finally:
            conn.close()
        record = run_op_record(
            "import",
            indexed,
            outdir,
            timeout=args.timeout,
            extra=("--group", str(group_id), "--rows", str(size)),
        )
        record["dataset"] = f"synthetic-{size}"
        record["variant"] = "with-extra-indexes"
        record["seed_phrases"] = size
        records.append(record)
        print(
            f"  indexed  {size:>8}: {record.get('seconds')} s  "
            f"{record.get('rows_per_sec')} rows/s  ok={record.get('ok')}"
        )

    payload = {
        "kind": "import-scaling",
        "captured_at": now_iso(),
        "environment": environment_info(),
        "sizes": sizes,
        "extra_indexes": list(EXTRA_INDEXES),
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "records": records,
    }
    path = save_results(outdir, "import-scaling", payload)
    print()
    print(render_table(records))
    print(f"\nresults: {path}")
    return 0


# ---------------------------------------------------------------------------
# command: plans
# ---------------------------------------------------------------------------
def cmd_plans(args: argparse.Namespace) -> int:
    path = Path(args.kap).expanduser().resolve()
    if not path.exists():
        print(f"error: project not found: {path}", file=sys.stderr)
        return 2
    outdir = Path(args.outdir or DEFAULT_OUTDIR) / "plans"
    outdir.mkdir(parents=True, exist_ok=True)
    conn = kapdb.open_connection(path, readonly=True)
    try:
        with KapProject(path, readonly=True) as project:
            phrase_select = project._phrase_select()  # noqa: SLF001 - benchmark introspection
        queries: list[tuple[str, str, tuple[Any, ...]]] = [
            ("count_groups", "SELECT count(*) FROM ResTable WHERE isGroup = 1", ()),
            ("count_phrases", "SELECT count(*) FROM ResTable WHERE isGroup = 0", ()),
            (
                "res_group_rows",
                "SELECT id, parentID, NameGroup, Phrase, PhraseID, SortOrder, BackColor, "
                "Disabled, Comment, idTab FROM ResTable WHERE isGroup = 1 "
                "ORDER BY parentID, SortOrder, id",
                (),
            ),
            (
                "cluster_group_rows",
                "SELECT Id AS id, ParentID AS parentID, Name AS NameGroup, SortOrder, Visible, "
                "StrongClustering, BackColor, Disabled, idTab FROM Clusters "
                "ORDER BY ParentID, SortOrder, Id",
                (),
            ),
            (
                "res_direct_counts",
                "SELECT parentID AS gid, count(*) AS n FROM ResTable WHERE isGroup = 0 "
                "GROUP BY parentID",
                (),
            ),
            (
                "cluster_direct_counts",
                "SELECT Cluster AS gid, count(*) AS n FROM Phrases WHERE Cluster <> 0 "
                "GROUP BY Cluster",
                (),
            ),
            (
                "language_totals",
                "SELECT v.P_S3 AS language, count(*) AS n FROM ResTable r "
                "JOIN Phrases p ON p.Id = r.PhraseID "
                "LEFT JOIN ParValueImp v ON v.ID = p.Id "
                "WHERE r.isGroup = 0 GROUP BY v.P_S3 ORDER BY n DESC",
                (),
            ),
            (
                "group_language_counts",
                "SELECT r.parentID AS gid, v.P_S3 AS language, count(*) AS n FROM ResTable r "
                "JOIN Phrases p ON p.Id = r.PhraseID "
                "LEFT JOIN ParValueImp v ON v.ID = p.Id "
                "WHERE r.isGroup = 0 AND r.parentID > 0 GROUP BY r.parentID, v.P_S3",
                (),
            ),
            (
                "phrase_page",
                phrase_select + " ORDER BY r.parentID, r.SortOrder, r.id LIMIT 500",
                (),
            ),
            (
                "phrase_scan",
                phrase_select + " ORDER BY r.parentID, r.SortOrder, r.id",
                (),
            ),
            (
                "phrase_by_group",
                phrase_select
                + " AND r.parentID IN (?) ORDER BY r.parentID, r.SortOrder, r.id LIMIT 500",
                (1,),
            ),
            (
                "ensure_phrase_lookup",
                "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1",
                ("ciphertext",),
            ),
            (
                "next_phrase_store_sort",
                "SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases WHERE Cluster = -1",
                (),
            ),
            (
                "next_phrase_sort",
                "SELECT COALESCE(MAX(SortOrder), -1) FROM ResTable WHERE isGroup = 0 "
                "AND parentID = ?",
                (1,),
            ),
            (
                "next_group_sort",
                "SELECT COALESCE(MAX(SortOrder), 0) FROM ResTable WHERE isGroup = 1 "
                "AND parentID = ?",
                (1,),
            ),
            (
                "stats_empty_groups",
                "SELECT count(*) FROM ResTable g WHERE g.isGroup = 1 AND NOT EXISTS ("
                "SELECT 1 FROM ResTable c WHERE c.parentID = g.id)",
                (),
            ),
            (
                "validate_dangling_parents",
                "SELECT r.id, r.parentID FROM ResTable r WHERE r.parentID <> 0 AND NOT EXISTS ("
                "SELECT 1 FROM ResTable p WHERE p.id = r.parentID AND p.isGroup = 1)",
                (),
            ),
            (
                "validate_invalid_phrase_ids",
                "SELECT count(*) FROM ResTable r WHERE r.isGroup = 0 AND ("
                "r.PhraseID IS NULL OR r.PhraseID <= 0 OR NOT EXISTS ("
                "SELECT 1 FROM Phrases p WHERE p.Id = r.PhraseID))",
                (),
            ),
            (
                "validate_visible_mismatch",
                "SELECT count(*) FROM Phrases p WHERE ("
                "p.Id IN (SELECT PhraseID FROM ResTable WHERE isGroup = 0) AND p.Visible <> 0) "
                "OR (p.Id NOT IN (SELECT PhraseID FROM ResTable WHERE isGroup = 0) "
                "AND p.Visible <> 1)",
                (),
            ),
            (
                "validate_orphan_phrases",
                "SELECT count(*) FROM Phrases p WHERE NOT EXISTS ("
                "SELECT 1 FROM ResTable r WHERE r.PhraseID = p.Id)",
                (),
            ),
            (
                "validate_missing_metadata",
                "SELECT count(*) FROM Phrases p WHERE NOT EXISTS ("
                "SELECT 1 FROM ParValueImp v WHERE v.ID = p.Id)",
                (),
            ),
            (
                "validate_dangling_clusters",
                "SELECT count(*) FROM Phrases p WHERE p.Cluster <> -1 AND NOT EXISTS ("
                "SELECT 1 FROM Clusters c WHERE c.Id = p.Cluster)",
                (),
            ),
            (
                "release_referenced",
                "SELECT DISTINCT PhraseID FROM ResTable WHERE isGroup = 0 "
                "AND PhraseID IN (1, 2, 3)",
                (),
            ),
            (
                "purge_restable",
                "DELETE FROM ResTable WHERE isGroup = 0 AND PhraseID IN (1, 2, 3)",
                (),
            ),
        ]
        plans: list[dict[str, Any]] = []
        for name, sql, params in queries:
            try:
                rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
                plans.append(
                    {
                        "name": name,
                        "sql": sql,
                        "params": list(params),
                        "plan": [str(row[3]) for row in rows],
                    }
                )
            except sqlite3.Error as exc:
                plans.append(
                    {
                        "name": name,
                        "sql": sql,
                        "params": list(params),
                        "error": str(exc),
                    }
                )

        counts = {}
        for table in (
            "ResTable",
            "Phrases",
            "ParValueImp",
            "Clusters",
            "UrlsAll",
            "SprUrls",
            "Properties",
        ):
            try:
                counts[table] = int(
                    conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                )
            except sqlite3.Error:
                counts[table] = None
        pragmas = {}
        for pragma in (
            "page_size",
            "page_count",
            "freelist_count",
            "encoding",
            "journal_mode",
        ):
            try:
                pragmas[pragma] = conn.execute(f"PRAGMA {pragma}").fetchone()[0]
            except sqlite3.Error:
                pragmas[pragma] = None
        payload = {
            "kind": "plans",
            "captured_at": now_iso(),
            "kap": str(path),
            "file_bytes": path.stat().st_size,
            "sqlite_version": sqlite3.sqlite_version,
            "counts": counts,
            "pragmas": pragmas,
            "missing_indexes": detect_missing_indexes(conn),
            "queries": plans,
        }
    finally:
        conn.close()
    result_path = save_results(outdir, f"plans-{path.stem}", payload)
    print(f"dataset: {path.name} ({human_bytes(payload['file_bytes'])})")
    print(f"rows: {json.dumps(counts, ensure_ascii=False)}")
    print(f"pragmas: {json.dumps(pragmas, ensure_ascii=False)}")
    missing = payload["missing_indexes"]
    print(
        "indexes: "
        f"Phrases(Phrase)={missing['phrases_phrase_index']} "
        f"Phrases(Cluster,SortOrder)={missing['phrases_cluster_sort_index']} "
        f"ResTable(parentID,SortOrder)={missing['restable_parent_sort_index']} "
        f"ResTable(isGroup,parentID)={missing['restable_isgroup_parent_index']}"
    )
    print()
    for query in plans:
        print(f"[{query['name']}]")
        if "error" in query:
            print(f"  error: {query['error']}")
        else:
            for line in query["plan"]:
                print(f"  {line}")
    print(f"\nresults: {result_path}")
    return 0


# ---------------------------------------------------------------------------
# command: cluster
# ---------------------------------------------------------------------------
def cmd_cluster(args: argparse.Namespace) -> int:
    outdir = Path(args.outdir or DEFAULT_OUTDIR) / "cluster"
    outdir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    datasets: list[dict[str, Any]] = []

    if args.kap:
        for raw in str(args.kap).split(","):
            path = Path(raw).expanduser().resolve()
            if not path.exists():
                print(f"error: project not found: {path}", file=sys.stderr)
                return 2
            datasets.append({"path": str(path), "dataset": path.name, "kind": "real"})
    else:
        for value in str(args.sizes).split(","):
            if not value.strip():
                continue
            size = parse_size(value)
            path = outdir / f"cluster-{size}.kap"
            if args.force or not path.exists():
                print(f"building {path} ...")
                build_synthetic(
                    path,
                    size,
                    reference=args.schema_from,
                    seed=args.seed,
                    clustered_ratio=0.0,
                )
            datasets.append(
                {
                    "path": str(path),
                    "dataset": path.name,
                    "kind": "synthetic",
                    "result_phrases": size,
                }
            )

    for dataset in datasets:
        path = Path(dataset["path"])
        limit = args.limit or (dataset.get("result_phrases") or 0)
        record = run_op_record(
            "cluster",
            path,
            outdir,
            timeout=args.timeout,
            extra=(
                "--limit",
                str(limit or 0),
                "--max-df",
                str(args.max_df),
                "--min-shared",
                str(args.min_shared),
            ),
        )
        record["dataset"] = dataset["dataset"]
        records.append(record)
        print(
            f"{dataset['dataset']}: phrases={record.get('rows')} "
            f"pairs={record.get('candidate_pairs')} "
            f"total={record.get('total_seconds')}s ok={record.get('ok')}"
        )

    payload = {
        "kind": "cluster",
        "captured_at": now_iso(),
        "environment": environment_info(),
        "max_df": args.max_df,
        "min_shared": args.min_shared,
        "records": records,
    }
    label = f"cluster-bench-minshared{args.min_shared}-maxdf{args.max_df}"
    result_path = save_results(outdir, label, payload)
    print()
    print(render_table(records))
    print(f"\nresults: {result_path}")
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bench_kap.py",
        description="Benchmark keyassort-oss on real and synthetic .kap projects.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    env = subparsers.add_parser("env", help="print the benchmark environment")
    env.add_argument("--outdir", default=None)
    env.set_defaults(func=cmd_env)

    real = subparsers.add_parser("real", help="benchmark a copy of a real project")
    real.add_argument("--kap", required=True)
    real.add_argument("--outdir", default=None)
    real.add_argument("--budget", type=float, default=300.0)
    real.add_argument("--timeout", type=float, default=300.0)
    real.add_argument("--import-rows", type=int, default=2000)
    real.add_argument("--skip-xlsx", action="store_true")
    real.add_argument("--force", action="store_true")
    real.set_defaults(func=cmd_real)

    synthetic = subparsers.add_parser("synthetic", help="benchmark synthetic projects")
    synthetic.add_argument("--outdir", default=None)
    synthetic.add_argument("--sizes", default="100k,500k")
    synthetic.add_argument("--schema-from", default=None)
    synthetic.add_argument("--seed", type=int, default=42)
    synthetic.add_argument("--clustered-ratio", type=float, default=0.10)
    synthetic.add_argument("--import-rows", type=int, default=0, help="0 = auto")
    synthetic.add_argument("--budget", type=float, default=420.0)
    synthetic.add_argument("--timeout", type=float, default=240.0)
    synthetic.add_argument("--force", action="store_true")
    synthetic.set_defaults(func=cmd_synthetic)

    scaling = subparsers.add_parser(
        "import-scaling", help="measure the library import path and the index effect"
    )
    scaling.add_argument("--outdir", default=None)
    scaling.add_argument("--sizes", default="1k,2k,5k,10k")
    scaling.add_argument("--schema-from", default=None)
    scaling.add_argument("--seed", type=int, default=42)
    scaling.add_argument("--timeout", type=float, default=300.0)
    scaling.add_argument("--force", action="store_true")
    scaling.set_defaults(func=cmd_import_scaling)

    plans = subparsers.add_parser(
        "plans", help="print EXPLAIN QUERY PLAN and index facts"
    )
    plans.add_argument("--kap", required=True)
    plans.add_argument("--outdir", default=None)
    plans.set_defaults(func=cmd_plans)

    cluster = subparsers.add_parser("cluster", help="clustering feasibility experiment")
    cluster.add_argument("--kap", default=None, help="comma separated real projects")
    cluster.add_argument("--sizes", default="10k,50k")
    cluster.add_argument("--limit", type=int, default=0, help="0 = all phrases")
    cluster.add_argument("--max-df", type=int, default=200)
    cluster.add_argument("--min-shared", type=int, default=2)
    cluster.add_argument("--schema-from", default=None)
    cluster.add_argument("--seed", type=int, default=42)
    cluster.add_argument("--outdir", default=None)
    cluster.add_argument("--timeout", type=float, default=300.0)
    cluster.add_argument("--force", action="store_true")
    cluster.set_defaults(func=cmd_cluster)

    op = subparsers.add_parser("_op", help="internal: run one measured operation")
    op.add_argument("--name", required=True)
    op.add_argument("--kap", required=True)
    op.add_argument("--result", required=True, help="where to write the JSON record")
    op.add_argument("--out", default="", help="export destination (export ops)")
    op.add_argument("--group", type=int, default=0)
    op.add_argument("--rows", type=int, default=1000)
    op.add_argument("--limit", type=int, default=500)
    op.add_argument("--search", default="crm")
    op.add_argument("--csv", default="")
    op.add_argument("--max-df", type=int, default=200)
    op.add_argument("--min-shared", type=int, default=2)
    op.set_defaults(func=_op)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
