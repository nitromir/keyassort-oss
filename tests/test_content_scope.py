"""Content scope: explicit result/cluster membership and shared URL ranking."""

from __future__ import annotations

import pytest

from keyassort.db import KapError, transaction
from keyassort.kap import KapProject
from keyassort.niche import NicheAnalysis


def _group_id(project: KapProject, name: str) -> int:
    for group in project.groups():
        if group.name == name:
            return int(group.id)
    raise AssertionError(f"group {name!r} not found")


def _add_url(project: KapProject, url: str) -> int:
    conn = project.connection
    row = conn.execute(
        "SELECT id FROM UrlsAll WHERE url = ? LIMIT 1", (url,)
    ).fetchone()
    if row is not None:
        return int(row[0])
    cursor = conn.execute(
        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
        "VALUES (?, ?, '', 'https')",
        (url, url.split("/")[2]),
    )
    return int(cursor.lastrowid or 0)


def _add_hits(
    project: KapProject,
    rows: list[tuple[int, str, int, int, int]],
) -> None:
    """Insert ``(phrase_id, url, npp, engine, disabled)`` SERP rows."""
    conn = project.connection
    with transaction(conn):
        for phrase_id, url, npp, engine, disabled in rows:
            conn.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, "
                "prNewRes, Disabled, SearchSystem) VALUES (?, ?, ?, 0, 0, 0, ?, ?)",
                (phrase_id, npp, _add_url(project, url), disabled, engine),
            )


def _duplicate_leaf(project: KapProject, source_phrase: int, group_id: int) -> None:
    """Attach the same master phrase to a second results group."""
    conn = project.connection
    row = conn.execute(
        "SELECT Phrase, idTab FROM ResTable WHERE PhraseID = ? AND isGroup = 0 LIMIT 1",
        (source_phrase,),
    ).fetchone()
    assert row is not None
    with transaction(conn):
        conn.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
            "idTab, SortOrder, Disabled) VALUES (?, 0, '', ?, ?, ?, 99, 0)",
            (group_id, row[0], source_phrase, int(row[1])),
        )


def test_group_union_counts_shared_master_once(project: KapProject) -> None:
    """A+B with one shared master gives that phrase one vote."""
    agency = _group_id(project, "agency")
    logistics = _group_id(project, "logistics")
    niche = NicheAnalysis(project)
    first = niche.resolve_group_phrases([agency])
    second = niche.resolve_group_phrases([logistics])
    shared = first[0]
    _duplicate_leaf(project, shared, logistics)

    pooled = niche.resolve_group_phrases([agency, logistics])
    assert len(pooled) == len(set(first + second))
    assert pooled.count(shared) == 1

    _add_hits(project, [(shared, "https://shared.example/page", 3, 2, 0)])
    rows = niche.scan_urls(pooled, "google", depth=10)
    assert [(row["url"], row["phrases"]) for row in rows] == [
        ("https://shared.example/page", 1)
    ]


def test_results_and_clusters_namespaces_do_not_collide(project: KapProject) -> None:
    """The same numeric id resolves by pane; a cluster id is not a group id."""
    conn = project.connection
    overlap = conn.execute(
        "SELECT r.id FROM ResTable r WHERE r.isGroup = 1 "
        "AND EXISTS (SELECT 1 FROM Clusters c WHERE c.Id = r.id) LIMIT 1"
    ).fetchone()
    assert overlap is not None
    same_id = int(overlap[0])
    niche = NicheAnalysis(project)
    result_ids = niche.resolve_group_phrases([same_id])
    cluster_ids = niche.resolve_cluster_phrases([same_id])
    assert result_ids and cluster_ids
    assert set(result_ids) != set(cluster_ids)


def test_group_tab_id_is_checked(project: KapProject) -> None:
    """A group from another workspace tab is rejected, not silently mixed."""
    agency = _group_id(project, "agency")
    row = project.connection.execute(
        "SELECT idTab FROM ResTable WHERE id = ?", (agency,)
    ).fetchone()
    assert row is not None
    tab_id = int(row[0])
    niche = NicheAnalysis(project)
    assert niche.resolve_group_phrases([agency], tab_id=tab_id)
    with pytest.raises(KapError, match="not found in tab"):
        niche.resolve_group_phrases([agency], tab_id=tab_id + 100)


def test_scan_filters_disabled_and_depth_but_keeps_exact_url(
    project: KapProject,
) -> None:
    agency = _group_id(project, "agency")
    phrase = NicheAnalysis(project).resolve_group_phrases([agency])[0]
    _add_hits(
        project,
        [
            (phrase, "https://exact.example/a", 5, 2, 0),
            (phrase, "https://exact.example/a", 12, 2, 0),
            (phrase, "https://disabled.example/a", 1, 2, 1),
        ],
    )
    niche = NicheAnalysis(project)
    ids = niche.resolve_group_phrases([agency])
    shallow = niche.scan_urls(ids, "google", depth=10)
    assert [(row["url"], row["cnt"]) for row in shallow] == [
        ("https://exact.example/a", 1)
    ]
    full = niche.scan_urls(ids, "google")
    assert [(row["url"], row["cnt"]) for row in full] == [
        ("https://exact.example/a", 2)
    ]


def test_equal_hit_count_uses_exact_url_as_tie_breaker(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    phrase = NicheAnalysis(project).resolve_group_phrases([agency])[0]
    _add_hits(
        project,
        [
            (phrase, "https://tie-z.example/page", 2, 2, 0),
            (phrase, "https://tie-a.example/page", 1, 2, 0),
            (phrase, "https://tie-m.example/page", 3, 2, 0),
        ],
    )
    niche = NicheAnalysis(project)
    ids = niche.resolve_group_phrases([agency])
    rows = niche.scan_urls(ids, "google", depth=10)
    assert [row["url"] for row in rows] == [
        "https://tie-a.example/page",
        "https://tie-m.example/page",
        "https://tie-z.example/page",
    ]
    candidates = niche.select_reference_candidates(
        ids, engine="google", depth=10, references_requested=5
    )
    assert [row["url"] for row in candidates] == [
        "https://tie-a.example/page",
        "https://tie-m.example/page",
        "https://tie-z.example/page",
    ]


def test_reference_candidates_separate_n_from_depth(project: KapProject) -> None:
    agency = _group_id(project, "agency")
    phrase = NicheAnalysis(project).resolve_group_phrases([agency])[0]
    _add_hits(
        project,
        [
            (phrase, f"https://candidate-{index}.example/", index, 2, 0)
            for index in range(1, 7)
        ],
    )
    niche = NicheAnalysis(project)
    ids = niche.resolve_group_phrases([agency])
    candidates = niche.select_reference_candidates(
        ids, engine="google", depth=3, references_requested=5
    )
    assert [row["url"] for row in candidates] == [
        "https://candidate-1.example/",
        "https://candidate-2.example/",
        "https://candidate-3.example/",
    ]
    with pytest.raises(KapError, match="between 5 and 15"):
        niche.select_reference_candidates(
            ids, engine="google", depth=3, references_requested=4
        )
