"""Tests for :mod:`keyassort.clustering`.

The synthetic projects use the real KeyAssort schema from
``tests/_kap_fixture.py`` and insert controlled ``SprUrls``/``UrlsAll`` rows.
Every expectation below is derived from the documented semantics in
``docs/audit/website-features.md`` §3; the golden JSON files carry the same
caveat (calibration against KeyAssort 3.2.5 is still pending).

Run with::

    PYTHONPATH=src python -m pytest tests/test_clustering.py -o addopts="" -q
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit

import pytest

from _kap_fixture import SCHEMA
from keyassort.cli import main
from keyassort.clustering import ClusterEngine, ClusterResult, apply_clusters
from keyassort.crypto import decrypt_text, encrypt
from keyassort.kap import KapProject

GOLDEN_DIR = Path(__file__).parent / "fixtures" / "golden" / "clustering"


def _build_project(
    path: Path,
    phrases: dict[str, list[str]],
    *,
    flags: dict[tuple[str, str], dict[str, int]] | None = None,
    systems: dict[tuple[str, str], int] | None = None,
    engine: int = 2,
    list_urls: Iterable[str] = (),
) -> dict[str, int]:
    """Create a ``.kap`` project with one phrase per key and its SERP rows."""
    conn = sqlite3.connect(str(path))
    try:
        for statement in SCHEMA:
            conn.execute(statement)
        conn.execute("CREATE TABLE IF NOT EXISTS ListUrls (id_url INTEGER NOT NULL)")
        conn.execute(
            "INSERT INTO Properties (PropertyName, PropertyValue) "
            "VALUES ('VersionProjectDB', '16')"
        )
        group = conn.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
            "SortOrder, idTab) VALUES (0, 1, ?, ?, 0, 1, 2)",
            (encrypt("serp"), encrypt("serp")),
        )
        group_id = int(group.lastrowid)

        phrase_ids: dict[str, int] = {}
        url_ids: dict[str, int] = {}
        for index, (text, urls) in enumerate(phrases.items(), start=1):
            phrase_ids[text] = index
            encrypted = encrypt(text)
            conn.execute(
                "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, idTab, "
                "SortOrder) VALUES (?, ?, -1, 0, 0, 1, ?)",
                (index, encrypted, index),
            )
            conn.execute(
                "INSERT INTO ParValueImp (ID, Phrase) VALUES (?, ?)",
                (index, encrypted),
            )
            conn.execute(
                "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
                "SortOrder, idTab) VALUES (?, 0, '', ?, ?, ?, 2)",
                (group_id, encrypted, index, index),
            )
            for npp, url in enumerate(urls, start=1):
                if url not in url_ids:
                    parts = urlsplit(url)
                    local_path = parts.path
                    if parts.query:
                        local_path += "?" + parts.query
                    cursor = conn.execute(
                        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
                        "VALUES (?, ?, ?, ?)",
                        (url, parts.hostname or "", local_path, parts.scheme),
                    )
                    url_ids[url] = int(cursor.lastrowid)
                row_flags = (flags or {}).get((text, url), {})
                system = (systems or {}).get((text, url), engine)
                conn.execute(
                    "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, "
                    "prNewRes, Disabled, SearchSystem) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        index,
                        npp,
                        url_ids[url],
                        row_flags.get("nps", 0),
                        row_flags.get("prSpectr", 0),
                        row_flags.get("prNewRes", 0),
                        row_flags.get("Disabled", 0),
                        system,
                    ),
                )
        for url in list_urls:
            conn.execute("INSERT INTO ListUrls (id_url) VALUES (?)", (url_ids[url],))
        conn.commit()
    finally:
        conn.close()
    return phrase_ids


@contextlib.contextmanager
def _engine(
    tmp_path: Path,
    phrases: dict[str, list[str]],
    *,
    name: str = "clustering.kap",
    **kwargs: object,
):
    path = tmp_path / name
    ids = _build_project(path, phrases, **kwargs)
    with KapProject(path) as project:
        yield ClusterEngine(project), ids


def _groups(results: list[ClusterResult]) -> set[frozenset[int]]:
    return {frozenset(result.phrase_ids) for result in results}


def _assigned(results: list[ClusterResult]) -> set[int]:
    return {phrase_id for result in results for phrase_id in result.phrase_ids}


# ---------------------------------------------------------------------------
# synthetic SERP scenarios: soft / middle / hard
# ---------------------------------------------------------------------------
PATH_PHRASES = {
    "a": ["https://a.example/1", "https://a.example/2", "https://a.example/3"],
    "b": [
        "https://a.example/1",
        "https://a.example/2",
        "https://a.example/3",
        "https://b.example/1",
        "https://b.example/2",
        "https://b.example/3",
    ],
    "c": [
        "https://b.example/1",
        "https://b.example/2",
        "https://b.example/3",
        "https://c.example/1",
        "https://c.example/2",
    ],
    "d": ["https://b.example/3", "https://c.example/1", "https://c.example/2"],
}


def test_soft_transitive_merges_path(tmp_path: Path) -> None:
    with _engine(tmp_path, PATH_PHRASES) as (engine, ids):
        results = engine.cluster(
            [ids[key] for key in "abcd"], mode="soft", strength=3, migration=False
        )
    assert _groups(results) == {frozenset(ids[key] for key in "abcd")}
    # Oracle evidence: a soft component's top is its lowest phrase id.
    assert results[0].top_phrase == ids["a"]
    assert set(results[0].evidence) == {ids[key] for key in "bcd"}
    assert all(len(urls) >= 3 for urls in results[0].evidence.values())


def test_middle_id_order_splits_path_into_stars(tmp_path: Path) -> None:
    """Middle is a seed star partition processed in phrase-id order.

    Oracle evidence (docs/behavior/clustering.md, fx300-m3-default.kap): the
    original took the lowest-id unassigned phrase as the seed, claimed every
    still-unassigned phrase sharing >= strength top-20 URLs with it, and
    repeated.  On the a-b-c-d path this yields two stars, {a,b} and {c,d};
    the degree-ordered variant merged them into {a,b,c} and left d out.
    """
    with _engine(tmp_path, PATH_PHRASES) as (engine, ids):
        results = engine.cluster(
            [ids[key] for key in "abcd"], mode="middle", strength=3, migration=False
        )
    assert _groups(results) == {
        frozenset({ids["a"], ids["b"]}),
        frozenset({ids["c"], ids["d"]}),
    }
    assert {result.top_phrase for result in results} == {ids["a"], ids["c"]}
    assert _assigned(results) == set(ids.values())


def test_hard_clique_splits_path(tmp_path: Path) -> None:
    with _engine(tmp_path, PATH_PHRASES) as (engine, ids):
        results = engine.cluster(
            [ids[key] for key in "abcd"], mode="hard", strength=3, migration=False
        )
    assert _groups(results) == {
        frozenset({ids["a"], ids["b"]}),
        frozenset({ids["c"], ids["d"]}),
    }
    # Same id-order seed rule as middle: a and c are the lowest ids of their
    # stars.  Oracle evidence in docs/behavior/clustering.md.
    assert {result.top_phrase for result in results} == {ids["a"], ids["c"]}


HARD_PHRASES = {
    "a": [
        "https://a.example/1",
        "https://a.example/2",
        "https://a.example/3",
        "https://a.example/4",
    ],
    "b": [
        "https://a.example/1",
        "https://a.example/2",
        "https://a.example/3",
        "https://b.example/1",
    ],
    "c": [
        "https://a.example/1",
        "https://a.example/2",
        "https://a.example/4",
        "https://b.example/1",
    ],
    "d": [
        "https://a.example/1",
        "https://a.example/2",
        "https://a.example/3",
        "https://d.example/1",
    ],
    "e": ["https://e.example/1", "https://e.example/2", "https://e.example/3"],
}


def test_hard_intersection_rejects_partial_member(tmp_path: Path) -> None:
    """Hard keeps the common URL intersection, not pairwise overlaps.

    Oracle evidence (docs/behavior/clustering.md §5.3, matrix fixture
    ``hi a/b/c``): a, b and c share 3 URLs pairwise but only 2 in common, and
    the original grouped {a,b} and left c out.
    """
    with _engine(tmp_path, HARD_PHRASES) as (engine, ids):
        results = engine.cluster(
            [ids[key] for key in "abcde"], mode="hard", strength=3, migration=False
        )
    # d shares the same 3-URL core as a and b, so it stays; c does not.
    assert _groups(results) == {frozenset({ids["a"], ids["b"], ids["d"]})}
    assert results[0].top_phrase == ids["a"]
    assert _assigned(results) == {ids["a"], ids["b"], ids["d"]}


def test_strength_threshold(tmp_path: Path) -> None:
    phrases = {
        "a": ["https://shared.example/1", "https://shared.example/2"],
        "b": ["https://shared.example/1", "https://shared.example/2"],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        at_two = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=2)
        at_three = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=3)
    assert _groups(at_two) == {frozenset({ids["a"], ids["b"]})}
    assert at_three == []


def test_apply_clusters_writes_left_tree_only(tmp_path: Path) -> None:
    with _engine(tmp_path, PATH_PHRASES) as (engine, ids):
        results = engine.cluster(
            [ids[key] for key in "abcd"], mode="middle", strength=3, migration=False
        )
        conn = engine.project.connection
        res_before = int(conn.execute("SELECT count(*) FROM ResTable").fetchone()[0])
        stats = apply_clusters(engine.project, results)
        # Id-order middle splits the path into {a,b} and {c,d}.
        assert stats == {"clusters": 2, "phrases": 4, "deleted": 0}

        clusters = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM Clusters WHERE Id <> -1 AND Disabled = 0 ORDER BY Id"
            )
        ]
        assert len(clusters) == 2
        cluster = clusters[0]
        assert decrypt_text(cluster["Name"]) == "a"
        assert cluster["StrongClustering"] == 3
        assert cluster["ParentID"] == 0
        assert cluster["idTab"] == 1
        assert cluster["idUrlSite"] == -1
        assert cluster["Visible"] == 1

        assigned = {
            int(row[0])
            for row in conn.execute(
                "SELECT Id FROM Phrases WHERE Cluster = ?", (cluster["Id"],)
            )
        }
        assert assigned == {ids["a"], ids["b"]}
        assert (
            int(
                conn.execute(
                    "SELECT Cluster FROM Phrases WHERE Id = ?", (ids["d"],)
                ).fetchone()[0]
            )
            == clusters[1]["Id"]
        )
        assert (
            int(conn.execute("SELECT count(*) FROM ResTable").fetchone()[0])
            == res_before
        )

        sentinel = conn.execute("SELECT Name FROM Clusters WHERE Id = -1").fetchone()
        assert sentinel is not None
        assert decrypt_text(sentinel[0]) == "НЕ СГРУППИРОВАНО"

        again = apply_clusters(engine.project, results)
        assert again == {"clusters": 2, "phrases": 4, "deleted": 2}
        # The vendor keeps retired rows and disables them instead of deleting.
        retired = conn.execute(
            "SELECT count(*) FROM Clusters WHERE Id <> -1 AND Disabled = 1"
        ).fetchone()[0]
        assert retired == 2
        active = conn.execute(
            "SELECT count(*) FROM Clusters WHERE Id <> -1 AND Disabled = 0"
        ).fetchone()[0]
        assert active == 2


def test_apply_clusters_visible_scope_is_additive(tmp_path: Path) -> None:
    """Partial-scope runs reset visible phrases but keep old cluster rows.

    Oracle evidence in ``docs/behavior/clustering.md``: a visible-scope run on
    ``cluster-test.kap`` went from 564 to 784 cluster rows and 203 to 423
    visible rows.  No cluster row is deleted, even when it becomes empty.
    """
    with _engine(tmp_path, PATH_PHRASES) as (engine, ids):
        conn = engine.project.connection
        conn.execute(
            "UPDATE Phrases SET Visible = 1 WHERE Id IN (?, ?, ?)",
            (ids["a"], ids["b"], ids["c"]),
        )
        conn.execute("UPDATE Phrases SET Visible = 0 WHERE Id = ?", (ids["d"],))
        conn.execute(
            "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, "
            "Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
            "VALUES (5, 0, ?, 1, -1, 0, 0, -1, 1, 2, 1)",
            (encrypt("old-visible"),),
        )
        conn.execute("UPDATE Phrases SET Cluster = 5 WHERE Id = ?", (ids["c"],))
        conn.execute(
            "INSERT INTO Clusters (Id, ParentID, Name, Visible, BackColor, PhraseID, "
            "Disabled, idUrlSite, idTab, StrongClustering, SortOrder) "
            "VALUES (6, 0, ?, 1, -1, 0, 0, -1, 1, 3, 1)",
            (encrypt("old-invisible"),),
        )
        conn.execute("UPDATE Phrases SET Cluster = 6 WHERE Id = ?", (ids["d"],))
        conn.commit()

        results = engine.cluster(
            [ids["a"], ids["b"]], mode="middle", strength=3, migration=False
        )
        stats = apply_clusters(engine.project, results, visible_scope=True)

        assert stats == {"clusters": 1, "phrases": 2, "deleted": 0}
        assert (
            conn.execute("SELECT count(*) FROM Clusters WHERE Id IN (5, 6)").fetchone()[
                0
            ]
            == 2
        )
        assert (
            conn.execute(
                "SELECT Cluster FROM Phrases WHERE Id = ?", (ids["c"],)
            ).fetchone()[0]
            == -1
        )
        assert (
            conn.execute(
                "SELECT Cluster FROM Phrases WHERE Id = ?", (ids["d"],)
            ).fetchone()[0]
            == 6
        )
        new_cluster = conn.execute("SELECT Id FROM Clusters WHERE Id > 6").fetchone()[0]
        members = {
            int(row[0])
            for row in conn.execute(
                "SELECT Id FROM Phrases WHERE Cluster = ?", (new_cluster,)
            )
        }
        assert members == {ids["a"], ids["b"]}


# ---------------------------------------------------------------------------
# migration
# ---------------------------------------------------------------------------
MIGRATION_PHRASES = {
    "c1": [f"https://one.example/{index}" for index in range(1, 7)],
    "m1": [f"https://one.example/{index}" for index in range(1, 4)],
    "x": [f"https://one.example/{index}" for index in range(4, 7)]
    + [f"https://two.example/{index}" for index in range(1, 6)],
    "c2": [f"https://two.example/{index}" for index in range(1, 9)],
    "m2": [f"https://two.example/{index}" for index in range(6, 9)],
}


def test_migration_moves_to_stronger_group(tmp_path: Path) -> None:
    with _engine(tmp_path, MIGRATION_PHRASES) as (engine, ids):
        results = engine.cluster(
            list(ids.values()), mode="middle", strength=3, migration=True
        )
    assert _groups(results) == {
        frozenset({ids["c1"], ids["m1"]}),
        frozenset({ids["c2"], ids["m2"], ids["x"]}),
    }
    moved = next(result for result in results if ids["x"] in result.phrase_ids)
    assert moved.top_phrase == ids["c2"]
    assert len(moved.evidence[ids["x"]]) == 5


def test_migration_disabled_keeps_initial_assignment(tmp_path: Path) -> None:
    with _engine(tmp_path, MIGRATION_PHRASES) as (engine, ids):
        results = engine.cluster(
            list(ids.values()), mode="middle", strength=3, migration=False
        )
    assert _groups(results) == {
        frozenset({ids["c1"], ids["m1"], ids["x"]}),
        frozenset({ids["c2"], ids["m2"]}),
    }


def test_middle_migrates_to_singleton_seed(tmp_path: Path) -> None:
    """A singleton seed is a valid migration target (oracle fx300 case).

    Oracle evidence: docs/behavior/clustering.md §5.2.  The lowest-id phrase
    ``a`` claims ``b`` in the base pass; ``c`` stays a singleton seed.  The
    oracle then moves ``b`` to ``c`` because 7 shared URLs beat 3, and drops
    ``a``.  Dropping singleton seeds before migration loses that move.
    """
    phrases = {
        "a": [f"https://a.example/{index}" for index in range(1, 5)],
        "b": [f"https://b.example/{index}" for index in range(1, 8)]
        + [f"https://a.example/{index}" for index in range(1, 4)],
        "c": [f"https://b.example/{index}" for index in range(1, 8)]
        + [f"https://c.example/{index}" for index in range(1, 4)],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        results = engine.cluster(
            list(ids.values()), mode="middle", strength=3, migration=True
        )
    assert _groups(results) == {frozenset({ids["b"], ids["c"]})}
    assert next(result for result in results).top_phrase == ids["c"]


def test_hard_migration_uses_greedy_max_common(tmp_path: Path) -> None:
    """Hard migration picks the phrase that keeps the largest common URL set.

    Oracle evidence (real 13,889-phrase project, Hard strength 2 / TOP 20):
    migration is not a connected-component merge.  The seed greedily takes the
    candidate with the largest intersection against the current common set;
    the lowest phrase id breaks ties.  Here ``b`` has the lower id but ``c``
    preserves four URLs, so migration keeps ``{a, c}`` and the static id-order
    run keeps ``{a, b}``.
    """
    phrases = {
        "a": [f"https://a.example/{index}" for index in range(1, 7)],
        "b": [f"https://a.example/{index}" for index in range(1, 4)]
        + ["https://b.example/1", "https://b.example/2"],
        "c": [
            "https://a.example/1",
            "https://a.example/2",
            "https://a.example/4",
            "https://a.example/5",
            "https://c.example/1",
        ],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        static = engine.cluster(
            list(ids.values()), mode="hard", strength=3, migration=False
        )
        migrated = engine.cluster(
            list(ids.values()), mode="hard", strength=3, migration=True
        )
    assert _groups(static) == {frozenset({ids["a"], ids["b"]})}
    assert _groups(migrated) == {frozenset({ids["a"], ids["c"]})}


# ---------------------------------------------------------------------------
# markers
# ---------------------------------------------------------------------------
# Insertion order is a, b, m1 on purpose: without markers the id-order seed
# rule starts at a and claims b and m1; with the marker set, m1 is seeded
# first and claims a, leaving b out.  That is the oracle-supported contrast.
MARKER_PHRASES = {
    "a": [
        "https://m.example/1",
        "https://m.example/2",
        "https://m.example/3",
        "https://a.example/1",
        "https://a.example/2",
        "https://a.example/3",
    ],
    "b": ["https://a.example/1", "https://a.example/2", "https://a.example/3"],
    "m1": ["https://m.example/1", "https://m.example/2", "https://m.example/3"],
}


def test_markers_become_tops_and_seeds(tmp_path: Path) -> None:
    with _engine(tmp_path, MARKER_PHRASES) as (engine, ids):
        without = engine.cluster(
            list(ids.values()), mode="middle", strength=3, migration=False
        )
        with_markers = engine.cluster(
            list(ids.values()),
            mode="middle",
            strength=3,
            migration=False,
            markers={ids["m1"]},
        )
        hard_markers = engine.cluster(
            list(ids.values()),
            mode="hard",
            strength=3,
            migration=False,
            markers={ids["m1"]},
        )
    assert _groups(without) == {frozenset(ids.values())}
    assert without[0].top_phrase == ids["a"]
    assert _groups(with_markers) == {frozenset({ids["m1"], ids["a"]})}
    assert with_markers[0].top_phrase == ids["m1"]
    assert ids["b"] not in _assigned(with_markers)
    assert _groups(hard_markers) == {frozenset({ids["m1"], ids["a"]})}
    assert hard_markers[0].top_phrase == ids["m1"]


def test_markers_preferred_as_soft_top(tmp_path: Path) -> None:
    with _engine(tmp_path, MARKER_PHRASES) as (engine, ids):
        results = engine.cluster(
            list(ids.values()),
            mode="soft",
            strength=3,
            migration=False,
            markers={ids["m1"]},
        )
    assert _groups(results) == {frozenset(ids.values())}
    assert results[0].top_phrase == ids["m1"]


def test_marker_outside_selection_is_ignored(tmp_path: Path) -> None:
    with _engine(tmp_path, MARKER_PHRASES) as (engine, ids):
        results = engine.cluster(
            list(ids.values()),
            mode="middle",
            strength=3,
            migration=False,
            markers={999_999},
        )
    assert _groups(results) == {frozenset(ids.values())}
    assert results[0].top_phrase == ids["a"]


# ---------------------------------------------------------------------------
# TOP-N
# ---------------------------------------------------------------------------
def test_top_n_limits_serp_depth(tmp_path: Path) -> None:
    phrases = {
        "a": [f"https://a.example/{index}" for index in range(1, 11)]
        + [f"https://shared.example/{index}" for index in range(1, 4)],
        "b": [f"https://shared.example/{index}" for index in range(1, 4)]
        + [f"https://b.example/{index}" for index in range(1, 8)],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        shallow = engine.cluster(
            [ids["a"], ids["b"]], mode="middle", strength=3, top_n=10
        )
        deep = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=3, top_n=13)
    assert shallow == []
    assert _groups(deep) == {frozenset({ids["a"], ids["b"]})}


def test_top_n_includes_early_shared_urls(tmp_path: Path) -> None:
    phrases = {
        "a": [f"https://shared.example/{index}" for index in range(1, 4)]
        + [f"https://a.example/{index}" for index in range(1, 8)],
        "b": [f"https://shared.example/{index}" for index in range(1, 4)]
        + [f"https://b.example/{index}" for index in range(1, 8)],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        results = engine.cluster(
            [ids["a"], ids["b"]], mode="middle", strength=3, top_n=10
        )
    assert _groups(results) == {frozenset({ids["a"], ids["b"]})}


# ---------------------------------------------------------------------------
# site clustering (CLU-07)
# ---------------------------------------------------------------------------
def test_cluster_by_site_groups_by_target_page(tmp_path: Path) -> None:
    phrases = {
        "a": ["https://shop.example/catalog/1", "https://other.example/x"],
        "b": ["https://shop.example/catalog/1", "https://other.example/y"],
        "c": ["https://shop.example/catalog/1", "https://other.example/z"],
        "d": ["https://shop.example/catalog/2"],
        "e": ["https://other.example/only"],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        results = engine.cluster_by_site(
            [ids["a"], ids["b"], ids["c"], ids["d"], ids["e"]], "shop.example"
        )
    assert len(results) == 1
    assert results[0].phrase_ids == [ids["a"], ids["b"], ids["c"]]
    assert results[0].site_url_id > 0
    assert results[0].mode == "site"


def test_cluster_by_site_path_prefix_and_subdomains(tmp_path: Path) -> None:
    phrases = {
        "a": ["https://shop.example/shop/1", "https://shop.example/blog/1"],
        "b": ["https://shop.example/shop/1"],
        "c": ["https://shop.example/blog/1"],
        "d": ["https://shop.example/blog/1"],
        "e": ["https://cdn.shop.example/blog/1"],
        "f": ["https://cdn.shop.example/blog/1"],
    }
    with _engine(tmp_path, phrases) as (engine, ids):
        scoped = engine.cluster_by_site(list(ids.values()), "https://shop.example/shop")
        host = engine.cluster_by_site(list(ids.values()), "shop.example")
    assert [result.phrase_ids for result in scoped] == [[ids["a"], ids["b"]]]
    assert _groups(host) == {
        frozenset({ids["a"], ids["b"]}),
        frozenset({ids["c"], ids["d"]}),
        frozenset({ids["e"], ids["f"]}),
    }


def test_cluster_by_site_drops_singletons(tmp_path: Path) -> None:
    phrases = {"a": ["https://shop.example/1"], "b": ["https://shop.example/2"]}
    with _engine(tmp_path, phrases) as (engine, ids):
        results = engine.cluster_by_site([ids["a"], ids["b"]], "shop.example")
    assert results == []


# ---------------------------------------------------------------------------
# exclusions
# ---------------------------------------------------------------------------
def _shared(host: str) -> dict[str, list[str]]:
    return {
        "a": [f"https://{host}/{index}" for index in range(1, 4)],
        "b": [f"https://{host}/{index}" for index in range(1, 4)],
    }


def test_exclusion_domain_covers_subdomains(tmp_path: Path) -> None:
    with _engine(tmp_path, _shared("site.ru")) as (engine, ids):
        kept = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=3)
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"site.ru"},
        )
    assert _groups(kept) == {frozenset({ids["a"], ids["b"]})}
    assert removed == []

    with _engine(tmp_path, _shared("sub.site.ru"), name="sub.kap") as (engine, ids):
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"site.ru"},
        )
    assert removed == []


def test_exclusion_section(tmp_path: Path) -> None:
    with _engine(tmp_path, _shared("site.ru/shop"), name="shop.kap") as (engine, ids):
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"site.ru/shop"},
        )
        kept = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"site.ru/blog"},
        )
    assert removed == []
    assert _groups(kept) == {frozenset({ids["a"], ids["b"]})}


def test_exclusion_exact_url(tmp_path: Path) -> None:
    phrases = _shared("exact.example")
    with _engine(tmp_path, phrases) as (engine, ids):
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions=set(phrases["a"]),
        )
    assert removed == []


def test_exclusion_yandex_services(tmp_path: Path) -> None:
    with _engine(tmp_path, _shared("market.yandex.ru"), name="yandex.kap") as (
        engine,
        ids,
    ):
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"@yandex-services"},
        )
    assert removed == []


def test_exclusion_main_pages(tmp_path: Path) -> None:
    phrases = {
        "a": ["https://site.ru/", "https://site.ru/?utm=1", "http://site.ru/"],
        "b": ["https://site.ru/", "https://site.ru/?utm=1", "http://site.ru/"],
    }
    with _engine(tmp_path, phrases, name="main.kap") as (engine, ids):
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"@main-pages"},
        )
    assert removed == []


def test_exclusion_list_urls(tmp_path: Path) -> None:
    phrases = _shared("list.example")
    with _engine(tmp_path, phrases, list_urls=phrases["a"]) as (engine, ids):
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={"@list-urls"},
        )
    assert removed == []


@pytest.mark.parametrize(
    ("token", "flag"),
    [("@nps", "nps"), ("@spectr", "prSpectr"), ("@new-results", "prNewRes")],
)
def test_exclusion_spr_flags(tmp_path: Path, token: str, flag: str) -> None:
    phrases = _shared("flags.example")
    flags = {
        (phrase, url): {flag: 1} for phrase in ("a", "b") for url in phrases[phrase]
    }
    with _engine(tmp_path, phrases, flags=flags, name=f"{flag}.kap") as (engine, ids):
        kept = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=3)
        removed = engine.cluster(
            [ids["a"], ids["b"]],
            mode="middle",
            strength=3,
            exclusions={token},
        )
    assert _groups(kept) == {frozenset({ids["a"], ids["b"]})}
    assert removed == []


def test_disabled_rows_are_always_ignored(tmp_path: Path) -> None:
    phrases = _shared("disabled.example")
    flags = {
        (phrase, url): {"Disabled": 1}
        for phrase in ("a", "b")
        for url in phrases[phrase]
    }
    with _engine(tmp_path, phrases, flags=flags) as (engine, ids):
        results = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=3)
    assert results == []


def test_unknown_exclusion_token_raises(tmp_path: Path) -> None:
    with _engine(tmp_path, _shared("token.example")) as (engine, ids):
        with pytest.raises(ValueError, match="unknown exclusion token"):
            engine.cluster(
                [ids["a"], ids["b"]],
                mode="middle",
                strength=3,
                exclusions={"@nope"},
            )


# ---------------------------------------------------------------------------
# engine filter
# ---------------------------------------------------------------------------
def test_search_system_filter(tmp_path: Path) -> None:
    phrases = {
        "ga": [
            "https://google.example/1",
            "https://google.example/2",
            "https://google.example/3",
        ],
        "gb": [
            "https://google.example/1",
            "https://google.example/2",
            "https://google.example/3",
        ],
        "ya": [
            "https://yandex.example/1",
            "https://yandex.example/2",
            "https://yandex.example/3",
        ],
        "yb": [
            "https://yandex.example/1",
            "https://yandex.example/2",
            "https://yandex.example/3",
        ],
    }
    systems = {(phrase, url): 1 for phrase in ("ya", "yb") for url in phrases[phrase]}
    with _engine(tmp_path, phrases, systems=systems) as (engine, ids):
        google = engine.cluster(
            list(ids.values()), mode="middle", strength=3, engine="google"
        )
        yandex = engine.cluster(
            list(ids.values()), mode="middle", strength=3, engine="yandex"
        )
    assert _groups(google) == {frozenset({ids["ga"], ids["gb"]})}
    assert _groups(yandex) == {frozenset({ids["ya"], ids["yb"]})}

    with _engine(tmp_path, phrases, systems=systems, name="tops.kap") as (engine, ids):
        google_tops = engine.compare_tops(list(ids.values()), top_n=10, engine="google")
    assert {entry["phrase_id"] for entry in google_tops["phrases"]} == {
        ids["ga"],
        ids["gb"],
    }
    assert set(google_tops["missing"]) == {ids["ya"], ids["yb"]}


def test_default_engine_is_single(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI clusters one engine by default; --all-engines is the union opt-in.

    Oracle evidence: ``ParamsClast.SearchSystem`` binds a run to the single
    active engine (docs/behavior/clustering.md §5 item 5).  The Google side
    has three phrases, the Yandex side two, so the assigned counts prove which
    engine was read.
    """
    phrases = {
        "ga": [f"https://google.example/{index}" for index in range(1, 4)],
        "gb": [f"https://google.example/{index}" for index in range(1, 4)],
        "gc": [f"https://google.example/{index}" for index in range(1, 4)],
        "ya": [f"https://yandex.example/{index}" for index in range(1, 4)],
        "yb": [f"https://yandex.example/{index}" for index in range(1, 4)],
    }
    systems = {(phrase, url): 1 for phrase in ("ya", "yb") for url in phrases[phrase]}
    path = tmp_path / "dual.kap"
    _build_project(path, phrases, systems=systems)
    conn = sqlite3.connect(str(path))
    conn.execute("UPDATE Phrases SET Visible = 1")
    conn.commit()
    conn.close()

    def run(*extra: str) -> dict[str, object]:
        assert (
            main(
                [
                    "cluster",
                    str(path),
                    "--mode",
                    "middle",
                    "--strength",
                    "3",
                    "--top-n",
                    "10",
                    "--no-migration",
                    "--dry-run",
                    "--json",
                    *extra,
                ]
            )
            == 0
        )
        return json.loads(capsys.readouterr().out)

    default = run()
    assert default["engine"] == "google"
    assert default["clusters"] == 1
    assert default["assigned"] == 3

    google = run("--engine", "google")
    assert google["engine"] == "google"
    assert (google["clusters"], google["assigned"]) == (1, 3)

    yandex = run("--engine", "yandex")
    assert yandex["engine"] == "yandex"
    assert (yandex["clusters"], yandex["assigned"]) == (1, 2)

    combined = run("--all-engines")
    assert combined["engine"] == "all"
    assert (combined["clusters"], combined["assigned"]) == (2, 5)


# ---------------------------------------------------------------------------
# compare tops / expansion
# ---------------------------------------------------------------------------
def test_compare_tops_reports_overlaps(tmp_path: Path) -> None:
    phrases = {
        "a": ["https://x.example/1", "https://x.example/2"],
        "b": ["https://x.example/1", "https://y.example/1"],
        "c": [],
    }
    with _engine(tmp_path, phrases, name="compare.kap") as (engine, ids):
        data = engine.compare_tops([ids["a"], ids["b"], ids["c"]], top_n=10)
        shallow = engine.compare_tops([ids["a"], ids["b"]], top_n=1)
    assert data["missing"] == [ids["c"]]
    assert {entry["phrase_id"] for entry in data["phrases"]} == {ids["a"], ids["b"]}
    assert all(entry["text"] in {"a", "b"} for entry in data["phrases"])
    overlap = next(
        item
        for item in data["overlaps"]
        if {item["left"], item["right"]} == {ids["a"], ids["b"]}
    )
    first_url_id = next(
        entry["urls"][0]["id"]
        for entry in data["phrases"]
        if entry["phrase_id"] == ids["a"]
    )
    assert overlap["count"] == 1
    assert overlap["url_ids"] == [first_url_id]
    assert shallow["top_n"] == 1
    assert all(len(entry["urls"]) == 1 for entry in shallow["phrases"])


EXPAND_PHRASES = {
    "e1": ["https://g.example/1", "https://g.example/2", "https://g.example/3"],
    "e2": ["https://h.example/1", "https://h.example/2", "https://h.example/3"],
    "n1": [
        "https://g.example/1",
        "https://g.example/2",
        "https://g.example/3",
        "https://g.example/4",
    ],
    "n2": ["https://h.example/1", "https://h.example/2"],
    "n3": [
        "https://g.example/1",
        "https://h.example/1",
        "https://h.example/2",
        "https://h.example/3",
    ],
    "n4": [
        "https://g.example/1",
        "https://g.example/2",
        "https://g.example/3",
        "https://h.example/1",
        "https://h.example/2",
        "https://h.example/3",
    ],
}


def test_expand_assigns_new_phrases_to_existing_groups(tmp_path: Path) -> None:
    with _engine(tmp_path, EXPAND_PHRASES, name="expand.kap") as (engine, ids):
        data = engine.expand(
            [ids["n1"], ids["n2"], ids["n3"], ids["n4"], ids["e1"]],
            {10: [ids["e1"]], 20: [ids["e2"]]},
            strength=3,
        )
    assert data["assignments"] == {
        ids["n1"]: 10,
        ids["n3"]: 20,
        ids["n4"]: 10,
    }
    assert data["unassigned"] == [ids["n2"]]
    assert data["skipped"] == [ids["e1"]]
    assert data["matches"][ids["n1"]]["shared"] == 3
    assert data["matches"][ids["n3"]]["shared"] == 3
    assert data["matches"][ids["n4"]]["shared"] == 3


def test_expand_respects_exclusions(tmp_path: Path) -> None:
    phrases = {
        "e1": [f"https://site.ru/{index}" for index in range(1, 4)]
        + [f"https://good.example/{index}" for index in range(1, 4)],
        "n1": [f"https://site.ru/{index}" for index in range(1, 4)],
        "n2": [f"https://good.example/{index}" for index in range(1, 4)],
    }
    with _engine(tmp_path, phrases, name="expand_exclusions.kap") as (engine, ids):
        data = engine.expand(
            [ids["n1"], ids["n2"]],
            {7: [ids["e1"]]},
            strength=3,
            exclusions={"site.ru"},
        )
    assert data["assignments"] == {ids["n2"]: 7}
    assert data["unassigned"] == [ids["n1"]]


def test_soft_mode_ignores_migration(tmp_path: Path) -> None:
    with _engine(tmp_path, PATH_PHRASES) as (engine, ids):
        enabled = engine.cluster(
            [ids[key] for key in "abcd"], mode="soft", strength=3, migration=True
        )
        disabled = engine.cluster(
            [ids[key] for key in "abcd"], mode="soft", strength=3, migration=False
        )
    assert _groups(enabled) == _groups(disabled)


# ---------------------------------------------------------------------------
# validation and result shape
# ---------------------------------------------------------------------------
def test_cluster_result_to_dict(tmp_path: Path) -> None:
    phrases = _shared("result.example")
    with _engine(tmp_path, phrases) as (engine, ids):
        results = engine.cluster([ids["a"], ids["b"]], mode="middle", strength=3)
    data = results[0].to_dict()
    assert data["mode"] == "middle"
    assert data["top_phrase"] == ids["a"]
    assert data["strength"] == 3
    assert data["max_shared"] == 3
    assert all(isinstance(key, str) for key in data["evidence"])
    assert data["evidence"][str(ids["b"])]


def test_empty_and_missing_serp(tmp_path: Path) -> None:
    with _engine(tmp_path, {"a": [], "b": []}) as (engine, ids):
        assert engine.cluster([]) == []
        assert engine.cluster([ids["a"], ids["b"]]) == []
        assert engine.last_stats["phrases_with_urls"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "unknown"},
        {"strength": 0},
        {"top_n": 0},
        {"engine": "bing"},
    ],
)
def test_invalid_arguments_raise(tmp_path: Path, kwargs: dict[str, object]) -> None:
    with _engine(tmp_path, _shared("invalid.example")) as (engine, ids):
        with pytest.raises(ValueError):
            engine.cluster([ids["a"], ids["b"]], **kwargs)


def test_expand_requires_mapping(tmp_path: Path) -> None:
    with _engine(tmp_path, EXPAND_PHRASES) as (engine, ids):
        with pytest.raises(TypeError):
            engine.expand([ids["n1"]], [(10, [ids["e1"]])])  # type: ignore[arg-type]


def test_candidate_caps_are_reported(tmp_path: Path) -> None:
    phrases = {
        "a": [
            "https://cap.example/1",
            "https://cap.example/2",
            "https://cap.example/3",
        ],
        "b": [
            "https://cap.example/1",
            "https://cap.example/2",
            "https://cap.example/3",
        ],
        "c": [
            "https://cap.example/1",
            "https://cap.example/2",
            "https://cap.example/3",
        ],
    }
    with _engine(tmp_path, phrases, name="cap_pairs.kap") as (engine, ids):
        engine.MAX_CANDIDATE_PAIRS = 1
        results = engine.cluster(list(ids.values()), mode="middle", strength=3)
    assert results == []
    assert engine.last_stats["truncated"] is True
    assert engine.last_stats["candidate_pairs"] == 0

    with _engine(tmp_path, phrases, name="cap_postings.kap") as (engine, ids):
        engine.MAX_POSTINGS_PER_URL = 1
        results = engine.cluster(list(ids.values()), mode="middle", strength=3)
    assert results == []
    assert engine.last_stats["skipped_postings"] == 3


# ---------------------------------------------------------------------------
# golden fixtures
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fixture_path",
    sorted(GOLDEN_DIR.glob("*.json")),
    ids=lambda path: path.stem,
)
def test_golden_clustering_fixture(fixture_path: Path, tmp_path: Path) -> None:
    spec = json.loads(fixture_path.read_text(encoding="utf-8"))
    phrases: dict[str, list[str]] = spec["phrases"]
    ids = _build_project(tmp_path / f"{fixture_path.stem}.kap", phrases)
    reverse = {phrase_id: name for name, phrase_id in ids.items()}
    markers = {ids[name] for name in spec.get("markers", [])} or None

    with KapProject(tmp_path / f"{fixture_path.stem}.kap") as project:
        engine = ClusterEngine(project)
        results = engine.cluster(
            list(ids.values()),
            mode=spec["mode"],
            strength=spec["strength"],
            migration=spec.get("migration", True),
            markers=markers,
            top_n=spec.get("top_n", 10),
            exclusions=set(spec.get("exclusions", [])),
        )

    actual = {
        frozenset(reverse[phrase_id] for phrase_id in result.phrase_ids): reverse[
            result.top_phrase
        ]
        for result in results
    }
    expected = {
        frozenset(group["phrases"]): group["top"]
        for group in spec["expected"]["groups"]
    }
    assert actual == expected
    assigned = set().union(*(set(group) for group in actual)) if actual else set()
    assert set(phrases) - assigned == set(spec["expected"]["unassigned"])

    for result in results:
        assert result.strength == spec["strength"]
        assert all(
            len(url_ids) >= spec["strength"] for url_ids in result.evidence.values()
        )


# ---------------------------------------------------------------------------
# real project subset
# ---------------------------------------------------------------------------
def test_real_project_subset(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        conn = project.connection
        if not any(
            row[0] == "SprUrls"
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ):
            pytest.skip("reference project has no SprUrls table")
        ids = [
            int(row[0])
            for row in conn.execute(
                "SELECT id_phrase FROM SprUrls GROUP BY id_phrase "
                "ORDER BY id_phrase LIMIT 50"
            )
        ]
        if len(ids) < 2:
            pytest.skip("reference project has too few phrases with SERP data")

        engine = ClusterEngine(project)
        for mode, strength in (("hard", 2), ("middle", 3), ("soft", 4)):
            started = time.perf_counter()
            results = engine.cluster(ids, mode=mode, strength=strength, top_n=10)
            elapsed = time.perf_counter() - started
            print(
                f"\nreal project: {mode} strength={strength} -> "
                f"{len(results)} groups in {elapsed:.3f}s"
            )

            assigned: set[int] = set()
            for result in results:
                assert len(result.phrase_ids) >= 2
                assert result.top_phrase in result.phrase_ids
                assert set(result.evidence) == set(result.phrase_ids) - {
                    result.top_phrase
                }
                assert all(
                    len(url_ids) >= strength for url_ids in result.evidence.values()
                )
                assert result.max_shared >= strength
                assert not assigned & set(result.phrase_ids)
                assigned |= set(result.phrase_ids)
            assert assigned <= set(ids)
            assert engine.last_stats["phrases_with_urls"] > 0
