"""Oracle-derived structure parity tests.

The rules exercised here come from ``docs/behavior/structure.md`` and were
measured on the reference ``bozzone.kap`` project:

* the left pane shows ``Phrases.Visible = 1`` and ``Clusters.Visible = 1``
  rows only (1,643 phrases / 203 rows in the reference project);
* the right pane shows every ``ResTable`` row (12,246 phrases / 462 groups);
* mixed-language groups are split only when the created slice and the
  remaining group keep at least five phrases;
* ``Tabs.TypeTab`` is 0 for the clusters (left) pane and 1 for the results
  (right) pane; ``+`` creates an empty tab named ``ВкладкаN``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from keyassort import crypto, languages
from keyassort.kap import (
    TAB_TYPE_CLUSTERS,
    TAB_TYPE_RESULTS,
    KapError,
    KapProject,
)


def _group_id(project: KapProject, name: str) -> int:
    return next(group.id for group in project.groups() if group.name == name)


def _add_res_phrases(
    project: KapProject,
    group_id: int,
    language: str,
    count: int,
    prefix: str,
) -> None:
    """Insert ``count`` right-pane phrases with a ``ParValueImp.P_S3`` code."""
    conn = project.connection
    next_pid = int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]) + 1
    next_sort = int(
        conn.execute(
            "SELECT COALESCE(MAX(SortOrder), -1) FROM ResTable "
            "WHERE isGroup = 0 AND parentID = ?",
            (group_id,),
        ).fetchone()[0]
    ) + 1
    for offset in range(count):
        text = f"{prefix} {offset}"
        encrypted = crypto.encrypt(text)
        phrase_id = next_pid + offset
        conn.execute(
            "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, "
            "Disabled, idTab, SortOrder) VALUES (?, ?, -1, 0, 0, -1, 0, 1, ?)",
            (phrase_id, encrypted, offset),
        )
        conn.execute(
            "INSERT INTO ParValueImp (ID, Phrase, P_S3) VALUES (?, ?, ?)",
            (phrase_id, encrypted, language),
        )
        conn.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
            "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, 2, '')",
            (group_id, encrypted, phrase_id, next_sort + offset),
        )


# ---------------------------------------------------------------------------
# visible scope: left pane = Phrases.Visible=1 / Clusters.Visible=1
# ---------------------------------------------------------------------------
def test_pane_counts_use_visible_scope(project: KapProject) -> None:
    clusters = project.pane_counts("clusters")
    # Fixture: two Visible=1 cluster phrases, three Visible=1 cluster rows
    # (sentinel -1 plus clusters 1 and 2).  The 17 ResTable phrases are
    # Visible=0 because they live in the right pane.
    assert clusters == {"phrases": 2, "groups": 3}
    results = project.pane_counts("results")
    assert results == {"phrases": 17, "groups": 6}


def test_visible_tree_excludes_hidden_clusters(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        project.set_cluster_visible(1, False)
        visible = project.clusters(visible_only=True)
        assert {cluster.id for cluster in visible} == {-1, 2}
        assert sum(cluster.phrase_count for cluster in visible) == 1
        assert project.pane_counts("clusters")["groups"] == 2
        # The unfiltered view still contains the hidden cluster.
        assert {cluster.id for cluster in project.clusters()} == {-1, 1, 2}

        roots = project.tree("clusters", visible_only=True)
        names = [root.name for root in roots]
        assert "купить" not in names
        assert "заказать" in names
        assert project.groups(tab="clusters", visible_only=True)


def test_sentinel_is_never_hidden(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        for cluster_id in (-1, 1, 2):
            project.set_cluster_visible(cluster_id, False)
        visible = project.clusters(visible_only=True)
        assert [cluster.id for cluster in visible] == [-1]
        assert project.pane_counts("clusters")["groups"] == 1
        # Hiding the sentinel itself does not remove it from the tree.
        roots = project.tree("clusters", visible_only=True)
        assert [root.id for root in roots] == [-1]


def test_visible_phrase_filter(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        phrase = project.cluster_phrases(1)[0]
        assert len(project.cluster_phrases(1, visible_only=True)) == 1
        project.set_phrase_visible(phrase.phrase_id, False)
        assert project.cluster_phrases(1, visible_only=True) == []
        assert len(project.cluster_phrases(1)) == 1
        assert len(project.phrases(tab="clusters", visible_only=True)) == 1
        assert project.pane_counts("clusters")["phrases"] == 1
        project.set_phrase_visible(phrase.phrase_id, True)
        assert len(project.phrases(tab="clusters", visible_only=True)) == 2


def test_visibility_setters_validate_input(project: KapProject) -> None:
    with pytest.raises(KapError):
        project.set_cluster_visible(999_999, False)
    with pytest.raises(KapError):
        project.set_phrase_visible(999_999, False)


def test_readonly_rejects_visibility_and_tabs(readonly_project: KapProject) -> None:
    cluster_id = readonly_project.clusters()[0].id
    phrase_id = readonly_project.cluster_phrases(1)[0].phrase_id
    with pytest.raises(KapError):
        readonly_project.set_cluster_visible(cluster_id, False)
    with pytest.raises(KapError):
        readonly_project.set_phrase_visible(phrase_id, False)
    with pytest.raises(KapError):
        readonly_project.create_tab()
    with pytest.raises(KapError):
        readonly_project.rename_tab(1, "x")
    with pytest.raises(KapError):
        readonly_project.delete_tab(1)


# ---------------------------------------------------------------------------
# language split: the five-phrase micro-group threshold
# ---------------------------------------------------------------------------
def test_split_respects_min_phrases_threshold(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        # Split the fixture's own 6 EN + 6 DE ``agency`` first so the summary
        # below describes only the two groups added by this test.
        project.split_mixed_languages(min_phrases=5)
        english = _group_id(project, "АНГЛИЙСКИЙ")
        four = project.create_group("mixed four", english)
        five = project.create_group("mixed five", english)
        _add_res_phrases(project, four, "en", 6, "four en")
        _add_res_phrases(project, four, "de", 4, "four de")
        _add_res_phrases(project, five, "en", 6, "five en")
        _add_res_phrases(project, five, "de", 5, "five de")

        summary = project.split_mixed_languages(min_phrases=5)
        assert summary["groups_split"] == 1
        assert summary["groups_created"] == 1
        assert summary["phrases_moved"] == 5
        # The baseline split already created НЕМЕЦКИЙ.
        assert summary["created_categories"] == {}

        # The 6+4 group is below the threshold on both sides: it stays mixed.
        assert project.group(four).phrase_count == 10
        assert {phrase.language for phrase in project.phrases(group_id=four)} == {
            "en",
            "de",
        }
        # The 6+5 group is split; the source keeps its six English phrases.
        assert project.group(five).phrase_count == 6
        assert {phrase.language for phrase in project.phrases(group_id=five)} == {"en"}
        german = next(
            group for group in project.groups() if group.name == "НЕМЕЦКИЙ"
        )
        subgroup = next(
            group
            for group in project.groups(parent_id=german.id)
            if group.name == "mixed five [DE]"
        )
        assert subgroup.phrase_count == 5
        assert {
            phrase.language for phrase in project.phrases(group_id=subgroup.id)
        } == {"de"}
        assert project.validate()["ok"] is True


def test_split_keeps_exactly_five_phrase_slice(kap_path: Path) -> None:
    """A five-phrase slice is created; a four-phrase slice is not."""
    with KapProject(kap_path) as project:
        project.split_mixed_languages(min_phrases=5)  # fixture's own agency
        english = _group_id(project, "АНГЛИЙСКИЙ")
        group_id = project.create_group("boundary", english)
        _add_res_phrases(project, group_id, "en", 5, "boundary en")
        _add_res_phrases(project, group_id, "ru", 4, "boundary ru")
        assert project.split_mixed_languages(min_phrases=5)["groups_split"] == 0
        _add_res_phrases(project, group_id, "ru", 1, "boundary ru extra")
        summary = project.split_mixed_languages(min_phrases=5)
        assert summary["groups_split"] == 1
        assert summary["phrases_moved"] == 5


def test_split_keeps_source_above_threshold() -> None:
    """A large slice is not split when the source would drop below five."""
    info = languages.GroupLanguageInfo(
        id=1,
        name="beauty salon crm",
        parent_id=10,
        assigned="en",
        counts={"en": 3, "ru": 19},
    )
    assert languages.plan_split([info], min_phrases=5) == []


# ---------------------------------------------------------------------------
# tabs: TypeTab mapping and create/rename/delete
# ---------------------------------------------------------------------------
def test_tab_type_mapping_constants() -> None:
    # docs/dotnet-api.md: ``LeftTab = 0`` (clusters), ``RightTab = 1``
    # (results); the reference Tabs rows and idTab references agree.
    assert TAB_TYPE_CLUSTERS == 0
    assert TAB_TYPE_RESULTS == 1


def test_tab_crud_matches_oracle(project: KapProject) -> None:
    initial = project.tabs()
    assert [(tab["id"], tab["type"]) for tab in initial] == [(1, 0), (2, 1)]

    new_id = project.create_tab()
    created = next(tab for tab in project.tabs() if tab["id"] == new_id)
    # The original ``+`` produced exactly this row: Вкладка2, TypeTab 0,
    # Disabled 0, Position 1.
    assert created == {
        "id": new_id,
        "name": "Вкладка2",
        "type": TAB_TYPE_CLUSTERS,
        "position": 1,
        "disabled": False,
    }

    second = project.create_tab(type_tab=TAB_TYPE_RESULTS)
    assert next(tab for tab in project.tabs() if tab["id"] == second)["name"] == "Вкладка3"

    project.rename_tab(new_id, "Переименована")
    assert next(tab for tab in project.tabs() if tab["id"] == new_id)["name"] == (
        "Переименована"
    )

    project.delete_tab(new_id)
    assert next(tab for tab in project.tabs() if tab["id"] == new_id)["disabled"] is True

    project.delete_tab(new_id, hard=True)
    assert new_id not in {tab["id"] for tab in project.tabs()}


def test_tab_hard_delete_guards(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        # Tab 1 still owns Clusters and Phrases rows.
        with pytest.raises(KapError, match="still owns"):
            project.delete_tab(1, hard=True)
        conn = project.connection
        conn.execute("DELETE FROM ResTable")
        conn.execute("DELETE FROM Clusters")
        conn.execute("DELETE FROM Phrases")
        # Tab 1 is now empty but it is the last tab of type 0.
        with pytest.raises(KapError, match="last tab"):
            project.delete_tab(1, hard=True)


def test_create_tab_copies_column_settings(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        conn = project.connection
        conn.execute(
            "CREATE TABLE ColumnsSettingsByTabs (IdTab INTEGER NOT NULL, "
            "NameIn TEXT NOT NULL, Visible INTEGER NOT NULL DEFAULT 1, "
            "Position INTEGER NOT NULL DEFAULT 0, "
            "AdvancedColumnMode INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "INSERT INTO ColumnsSettingsByTabs VALUES (1, 'Phrase', 1, 0, 0)"
        )
        conn.execute(
            "INSERT INTO ColumnsSettingsByTabs VALUES (1, 'CountItems', 1, 1, 0)"
        )
        new_id = project.create_tab()
        rows = conn.execute(
            "SELECT IdTab, NameIn, Visible, Position FROM ColumnsSettingsByTabs "
            "WHERE IdTab = ? ORDER BY Position",
            (new_id,),
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (new_id, "Phrase", 1, 0),
            (new_id, "CountItems", 1, 1),
        ]
        project.delete_tab(new_id, hard=True)
        assert (
            conn.execute(
                "SELECT count(*) FROM ColumnsSettingsByTabs WHERE IdTab = ?",
                (new_id,),
            ).fetchone()[0]
            == 0
        )


# ---------------------------------------------------------------------------
# reference project: exact oracle counts
# ---------------------------------------------------------------------------
def test_reference_pane_counts(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        assert project.pane_counts("clusters") == {"phrases": 1643, "groups": 203}
        assert project.pane_counts("results") == {"phrases": 12246, "groups": 462}

        visible = project.clusters(visible_only=True)
        assert len(visible) == 203
        assert next(item for item in visible if item.id == -1).phrase_count == 1019
        assert sum(item.phrase_count for item in visible if item.id != -1) == 624
        assert len(project.cluster_phrases(limit=0, visible_only=True)) == 624

        roots = project.tree("results")
        assert [root.total_phrase_count for root in roots] == [
            6930,
            2014,
            1641,
            979,
            451,
            160,
            71,
        ]


def test_reference_tabs(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        tabs = project.tabs()
        assert [(tab["id"], tab["type"], tab["disabled"]) for tab in tabs] == [
            (1, TAB_TYPE_CLUSTERS, False),
            (2, TAB_TYPE_RESULTS, False),
            (3, TAB_TYPE_CLUSTERS, True),
        ]
        assert tabs[2]["position"] == 1

        # Derive the mapping from the data instead of trusting the constants:
        # the tab that owns Clusters rows is the clusters pane and the tab that
        # owns ResTable rows is the results pane.  ``idTab`` is a Tabs.id
        # reference, not a TypeTab value.
        conn = project.connection
        cluster_type = conn.execute(
            "SELECT t.TypeTab FROM Tabs t JOIN Clusters c ON c.idTab = t.id "
            "GROUP BY t.TypeTab"
        ).fetchone()[0]
        result_type = conn.execute(
            "SELECT t.TypeTab FROM Tabs t JOIN ResTable r ON r.idTab = t.id "
            "GROUP BY t.TypeTab"
        ).fetchone()[0]
        assert cluster_type == TAB_TYPE_CLUSTERS
        assert result_type == TAB_TYPE_RESULTS
