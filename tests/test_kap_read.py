"""Read-path tests for :class:`keyassort.kap.KapProject`."""

from __future__ import annotations

import pytest

from keyassort import crypto
from keyassort.kap import KapProject


def test_info_counts(project: KapProject) -> None:
    info = project.info()
    assert info.counts["groups"] == 6
    assert info.counts["phrases"] == 17
    assert info.counts["clusters"] == 3
    assert info.version == "16"
    assert info.readonly is False
    assert info.size_bytes > 0
    assert len(info.tabs) == 2


def test_stats(project: KapProject) -> None:
    stats = project.stats()
    assert stats["groups"] == 6
    assert stats["top_level_groups"] == 2
    assert stats["phrases"] == 17
    assert stats["clustered_phrases"] == 2
    assert stats["unclustered_phrases"] == 17
    assert stats["cluster_phrases"] == 19
    assert stats["languages"]["en"] == 8
    assert stats["languages"]["de"] == 6
    assert stats["languages"]["ru"] == 3


def test_tree_returns_hierarchy(project: KapProject) -> None:
    roots = project.tree()
    assert [root.name for root in roots] == ["АНГЛИЙСКИЙ", "РУССКИЙ"]
    english = roots[0]
    assert english.sort_order == 1
    assert english.depth == 0
    assert english.child_count == 2
    assert [child.name for child in english.children] == ["agency", "logistics"]
    agency = english.children[0]
    assert agency.depth == 1
    assert agency.path == "АНГЛИЙСКИЙ / agency"
    assert agency.phrase_count == 12
    assert agency.total_phrase_count == 14
    assert [child.name for child in agency.children] == ["crm"]


def test_tree_clusters(project: KapProject) -> None:
    roots = project.tree(tab="clusters")
    names = [root.name for root in roots]
    assert "НЕ СГРУППИРОВАНО" in names
    assert {"купить", "заказать"}.issubset(set(names))


def test_groups_filters(project: KapProject) -> None:
    all_groups = project.groups()
    assert len(all_groups) == 6
    english = project.groups(language="en")
    assert {group.name for group in english} >= {"agency", "crm"}
    agency_id = next(group.id for group in all_groups if group.name == "agency")
    children = project.groups(parent_id=agency_id)
    assert [group.name for group in children] == ["crm"]


def test_group_lookup_and_errors(project: KapProject) -> None:
    group = project.group(project.tree()[0].id)
    assert group.name == "АНГЛИЙСКИЙ"
    with pytest.raises(Exception):
        project.group(999_999)


def test_phrases_by_group(project: KapProject) -> None:
    agency = next(group for group in project.groups() if group.name == "agency")
    phrases = project.phrases(group_id=agency.id)
    assert len(phrases) == 12
    assert [phrase.sort_order for phrase in phrases] == list(range(12))
    assert all(crypto.decrypt(crypto.encrypt(phrase.text)) == phrase.text for phrase in phrases)
    languages = {phrase.language for phrase in phrases}
    assert languages == {"en", "de"}
    volumes = {phrase.volume for phrase in phrases}
    assert 100.0 in volumes


def test_phrases_recursive(project: KapProject) -> None:
    english = project.tree()[0]
    agency = english.children[0]
    phrases = project.phrases(group_id=english.id, recursive=True, limit=0)
    assert len(phrases) == 14
    assert {phrase.group_id for phrase in phrases} == {agency.id, agency.children[0].id}


def test_phrase_search(project: KapProject) -> None:
    found = project.phrases(search="CRM", limit=100)
    assert len(found) >= 8
    assert all("crm" in phrase.text.casefold() for phrase in found)
    assert project.phrases(search="nothing-matches", limit=10) == []


def test_phrase_language_filter(project: KapProject) -> None:
    german = project.phrases(language="de", limit=100)
    assert len(german) == 6
    assert {phrase.language for phrase in german} == {"de"}


def test_phrase_pagination(project: KapProject) -> None:
    first = project.phrases(limit=5)
    second = project.phrases(limit=5, offset=5)
    assert len(first) == 5
    assert len(second) == 5
    assert {phrase.row_id for phrase in first}.isdisjoint({phrase.row_id for phrase in second})
    assert len(project.phrases(limit=0)) == 17


def test_cluster_phrases(project: KapProject) -> None:
    clusters = project.clusters()
    assert len(clusters) == 3
    bucket = next(cluster for cluster in clusters if cluster.id == -1)
    assert bucket.phrase_count == 17  # KeyAssort's "not grouped" bucket
    clustered = [cluster for cluster in clusters if cluster.phrase_count and cluster.id != -1]
    assert len(clustered) == 2
    phrases = project.cluster_phrases(clustered[0].id)
    assert len(phrases) == 1
    assert phrases[0].tab == "clusters"
    assert len(project.phrases(tab="clusters", limit=0)) == 2


def test_readonly_project(readonly_project: KapProject) -> None:
    assert readonly_project.info().readonly is True
    assert len(readonly_project.tree()) == 2
    with pytest.raises(Exception):
        readonly_project.create_group("nope")
    with pytest.raises(Exception):
        readonly_project.rename_group(readonly_project.tree()[0].id, "nope")


def test_closed_project_rejects_calls(kap_path) -> None:
    project = KapProject(kap_path)
    project.close()
    project.close()
    with pytest.raises(Exception):
        project.info()


def test_invalid_project(tmp_path) -> None:
    import sqlite3

    bogus = tmp_path / "bogus.kap"
    conn = sqlite3.connect(bogus)
    conn.execute("CREATE TABLE Other (id INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(Exception):
        KapProject(bogus)
