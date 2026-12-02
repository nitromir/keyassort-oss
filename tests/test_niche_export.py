"""Tests for the NIC-04 TOP-by-group details and NIC-06/IO-23 export path."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from keyassort.db import KapError, transaction
from keyassort.formats import export_top_urls
from keyassort.kap import KapProject
from keyassort.niche import NicheAnalysis


def _add_serp_rows(
    project: KapProject,
    rows: list[tuple[int, int, str, int]],
) -> None:
    """Insert ``(phrase_id, position, url, engine)`` SERP rows."""
    conn = project.connection
    with transaction(conn):
        for phrase_id, position, url, engine in rows:
            row = conn.execute(
                "SELECT id FROM UrlsAll WHERE url = ? LIMIT 1", (url,)
            ).fetchone()
            if row is None:
                parts = urlsplit(url)
                cursor = conn.execute(
                    "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
                    "VALUES (?, ?, ?, ?)",
                    (url, parts.netloc, parts.path, parts.scheme),
                )
                url_id = int(cursor.lastrowid or 0)
            else:
                url_id = int(row[0])
            conn.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, nps, prSpectr, prNewRes, "
                "Disabled, SearchSystem) VALUES (?, ?, ?, 0, 0, 0, 0, ?)",
                (phrase_id, position, url_id, engine),
            )


def _group_id(project: KapProject, name: str) -> int:
    for group in project.groups():
        if group.name == name:
            return int(group.id)
    raise AssertionError(f"group {name!r} not found")


def test_top_urls_with_phrases_group(project):
    agency = _group_id(project, "agency")
    phrases = project.phrases(group_id=agency, limit=0)
    first, second = phrases[0], phrases[1]
    _add_serp_rows(
        project,
        [
            (first.phrase_id, 3, "https://top.example/a", 2),
            (second.phrase_id, 1, "https://top.example/a", 2),
            (first.phrase_id, 2, "https://top.example/b", 2),
            (second.phrase_id, 1, "https://top.example/c", 1),
        ],
    )

    result = NicheAnalysis(project).top_urls_with_phrases(
        group_id=agency, engine="google", top_n=10
    )
    assert [item["url"] for item in result] == [
        "https://top.example/a",
        "https://top.example/b",
    ]
    assert result[0]["count"] == 2
    assert [item["id"] for item in result[0]["phrases"]] == [
        second.phrase_id,
        first.phrase_id,
    ]
    assert [item["text"] for item in result[0]["phrases"]] == [
        second.text,
        first.text,
    ]
    assert [item["position"] for item in result[0]["phrases"]] == [1, 3]

    # top_n is the SERP depth: position 2 and 3 rows disappear.
    limited = NicheAnalysis(project).top_urls_with_phrases(
        group_id=agency, engine="google", top_n=1
    )
    assert [(item["url"], item["count"]) for item in limited] == [
        ("https://top.example/a", 1)
    ]


def test_top_urls_with_phrases_cluster(project):
    cluster_phrases = project.cluster_phrases(limit=0)
    phrase = next(item for item in cluster_phrases if item.text == "cluster phrase one")
    _add_serp_rows(
        project, [(phrase.phrase_id, 4, "https://cluster.example/page", 2)]
    )

    result = NicheAnalysis(project).top_urls_with_phrases(
        cluster_id=1, engine="google", top_n=10
    )
    assert result == [
        {
            "url": "https://cluster.example/page",
            "count": 1,
            "phrases": [
                {
                    "id": phrase.phrase_id,
                    "text": "cluster phrase one",
                    "position": 4,
                }
            ],
        }
    ]


def test_top_urls_with_phrases_requires_one_scope(project):
    niche = NicheAnalysis(project)
    with pytest.raises(KapError, match="exactly one"):
        niche.top_urls_with_phrases()
    with pytest.raises(KapError, match="exactly one"):
        niche.top_urls_with_phrases(group_id=1, cluster_id=1)


def test_export_top_urls_cluster(project, tmp_path):
    cluster_phrases = project.cluster_phrases(limit=0)
    phrase = next(item for item in cluster_phrases if item.text == "cluster phrase two")
    _add_serp_rows(
        project, [(phrase.phrase_id, 2, "https://cluster.example/export", 2)]
    )
    target = tmp_path / "cluster_top.xlsx"
    assert export_top_urls(project, target, cluster_id=2, top_n=10) == 1

    import openpyxl

    worksheet = openpyxl.load_workbook(target)["ТОП по группе"]
    assert [cell.value for cell in worksheet[1]] == [
        "URL",
        "Кол-во фраз",
        "Фраза",
        "Позиция",
    ]
    assert [cell.value for cell in worksheet[2]] == [
        "https://cluster.example/export",
        1,
        "cluster phrase two",
        2,
    ]
