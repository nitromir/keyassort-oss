"""Oracle-derived parity tests for :mod:`keyassort.cleaning`.

Evidence for the expectations in this file:

* ``docs/behavior/cleaning.md`` protocols CLN-01/02/03/05/11/12.
* Vendor documentation ``https://keyassort.com/instructions.html#instr5_3``
  (stop-word wordform labels) and ``#instr5_2`` (implicit duplicates,
  "Умная отметка").
* Oracle run 2026-12-02 on ``clean-fixture-work.kap``: find/replace rewrote
  only ``Phrases.Phrase`` and ``ResTable.Phrase`` leaves (25 + 14 rows),
  left ``ParValueImp.Phrase`` and group names unchanged, and skipped
  replacements that would duplicate a phrase text.
"""

from __future__ import annotations

import sqlite3

import pytest

from keyassort import crypto
from keyassort.cleaning import CleaningTools
from keyassort.kap import KapError, KapProject


def _raw(project: KapProject, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return project.connection.execute(sql, params).fetchall()


def _add_visible(project: KapProject, text: str, cluster: int = -1, volume: float = 0.0) -> int:
    """Insert a left-pane working-set phrase (Visible=1, no ResTable leaf)."""
    conn = project.connection
    phrase_id = int(conn.execute("SELECT COALESCE(MAX(Id), 0) FROM Phrases").fetchone()[0]) + 1
    sort_order = int(conn.execute("SELECT COALESCE(MAX(SortOrder), 0) FROM Phrases").fetchone()[0]) + 1
    encrypted = crypto.encrypt(text)
    conn.execute(
        "INSERT INTO Phrases (Id, Phrase, Cluster, Visible, Marker, BackColor, Disabled, "
        "idTab, SortOrder) VALUES (?, ?, ?, 1, 0, -1, 0, 1, ?)",
        (phrase_id, encrypted, cluster, sort_order),
    )
    conn.execute(
        "INSERT INTO ParValueImp (ID, Phrase, P_N1) VALUES (?, ?, ?)",
        (phrase_id, encrypted, float(volume)),
    )
    return phrase_id


def _add_assigned(project: KapProject, group_name: str, text: str) -> int:
    group_id = next(group.id for group in project.groups() if group.name == group_name)
    project.add_phrase(group_id, text)
    row = _raw(project, "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt(text),))
    return int(row[0]["Id"])


# ----------------------------------------------------------------------
# CLN-01/03/05/12: left pane = working set (Visible=1), not Cluster>0
# ----------------------------------------------------------------------


def test_working_set_scope_includes_unclustered_visible(project: KapProject) -> None:
    tools = CleaningTools(project)
    unclustered = _add_visible(project, "scope probe unclustered")
    clustered = _add_visible(project, "scope probe clustered", cluster=1)
    assigned = _add_assigned(project, "agency", "scope probe assigned")

    left = set(tools.find("scope probe", scope="clusters"))
    assert left == {unclustered, clustered}
    assert assigned not in left
    assert set(tools.find("scope probe", scope="results")) == {assigned}
    assert set(tools.find("scope probe", scope="all")) == {
        unclustered,
        clustered,
        assigned,
    }
    # The inline filter and the boolean filter use the same working set.
    assert set(tools.filter_phrases("scope probe", tab="clusters")) == left
    assert set(tools.inline_filter("scope probe", tab="clusters")) == left
    # The fixture has no SprUrls rows, so the two probes are in the no-SERP set.
    assert left <= set(tools.phrases_without_serp("clusters"))


def test_disabled_phrases_are_not_in_pane_scopes(project: KapProject) -> None:
    tools = CleaningTools(project)
    phrase_id = _add_visible(project, "hidden probe")
    assert tools.find("hidden probe", scope="clusters") == [phrase_id]
    assert tools.trash([phrase_id]) == 1
    assert tools.find("hidden probe", scope="clusters") == []
    assert tools.restore([phrase_id]) == 1
    assert tools.find("hidden probe", scope="clusters") == [phrase_id]


# ----------------------------------------------------------------------
# CLN-01: wordform modes from instructions.html#instr5_3
# ----------------------------------------------------------------------


def test_stop_word_wordform_modes_match_vendor_docs(project: KapProject) -> None:
    ids = {
        text: _add_visible(project, text)
        for text in ("типичный", "логотип", "тип", "типы", "типов", "типа")
    }
    tools = CleaningTools(project)
    list_id = tools.create_stop_word_list("тип")
    tools.add_stop_words(list_id, ["тип"])

    # "Да (частичное вхождение)": literal substring, so every form that
    # contains "тип" matches, including the compound words.
    assert set(tools.apply_stop_words(list_id, wordform="partial")) == set(ids.values())
    # "Да (Полное вхождение)": the phrase is the stop word and nothing else.
    assert tools.apply_stop_words(list_id, wordform="full") == [ids["тип"]]
    # "Нет": every inflection, but not the compound "типичный"/"логотип".
    assert set(tools.apply_stop_words(list_id, wordform="none")) == {
        ids["тип"],
        ids["типы"],
        ids["типов"],
        ids["типа"],
    }


# ----------------------------------------------------------------------
# CLN-02/11: duplicates and smart marking
# ----------------------------------------------------------------------


def test_implicit_duplicates_exact_vs_general(project: KapProject) -> None:
    ids = {
        text: _add_visible(project, text)
        for text in ("купить дом", "дом купить", "Купить дом", "купить дома")
    }
    tools = CleaningTools(project)
    exact = tools.find_duplicates("exact")
    exact_group = next(group for group in exact if ids["купить дом"] in group)
    assert set(exact_group) == {ids["купить дом"], ids["Купить дом"]}

    general = tools.find_duplicates("general")
    general_group = next(group for group in general if ids["купить дом"] in group)
    assert set(general_group) == set(ids.values())


def test_smart_mark_sets_marker_not_disabled(project: KapProject) -> None:
    ids = {
        text: _add_visible(project, text, volume=volume)
        for text, volume in (("купить дом", 30), ("дом купить", 20), ("купил дома", 10))
    }
    tools = CleaningTools(project)
    group = next(
        group for group in tools.find_duplicates("general") if ids["купить дом"] in group
    )
    assert tools.mark_duplicates([group], keep="top") == 2
    marks = {
        int(row["Id"]): int(row["Marker"])
        for row in _raw(project, "SELECT Id, Marker FROM Phrases WHERE Id IN (?,?,?)", tuple(group))
    }
    assert marks[ids["купить дом"]] == 0
    assert marks[ids["дом купить"]] == 1
    assert marks[ids["купил дома"]] == 1
    assert _raw(project, "SELECT count(*) FROM Phrases WHERE Disabled = 1")[0][0] == 0


# ----------------------------------------------------------------------
# CLN-03: find/replace columns verified on the oracle fixture
# ----------------------------------------------------------------------


def test_replace_columns_match_oracle(project: KapProject) -> None:
    tools = CleaningTools(project)
    phrase_id = int(
        _raw(
            project,
            "SELECT Id FROM Phrases WHERE Phrase = ?",
            (crypto.encrypt("crm for agency"),),
        )[0]["Id"]
    )
    group_row = _raw(project, "SELECT id, NameGroup FROM ResTable WHERE isGroup = 1 LIMIT 1")[0]
    group_name = crypto.decrypt(group_row["NameGroup"])

    assert tools.replace("crm", "CRM") == 14
    assert crypto.decrypt_text(
        _raw(project, "SELECT Phrase FROM Phrases WHERE Id = ?", (phrase_id,))[0]["Phrase"]
    ) == "CRM for agency"
    assert crypto.decrypt_text(
        _raw(project, "SELECT Phrase FROM ParValueImp WHERE ID = ?", (phrase_id,))[0]["Phrase"]
    ) == "crm for agency"
    leaves = _raw(
        project, "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND PhraseID = ?", (phrase_id,)
    )
    assert [crypto.decrypt_text(row["Phrase"]) for row in leaves] == ["CRM for agency"]
    assert crypto.decrypt_text(
        _raw(project, "SELECT NameGroup FROM ResTable WHERE id = ?", (group_row["id"],))[0]["NameGroup"]
    ) == group_name


def test_replace_skips_duplicate_text(project: KapProject) -> None:
    tools = CleaningTools(project)
    _add_assigned(project, "agency", "crm demo two")
    assert tools.replace("demo two", "demo") == 0
    assert tools.replace("crm demo", "CRM demo", match="phrase") == 1


def test_find_match_modes(project: KapProject) -> None:
    tools = CleaningTools(project)
    assert tools.find("crm", match="phrase") == []
    assert tools.find("crm demo", match="phrase") == [
        int(_raw(project, "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt("crm demo"),))[0]["Id"])
    ]
    with pytest.raises(KapError):
        tools.find("crm", match="sentence")


# ----------------------------------------------------------------------
# CLN-05/12: inline filter operators
# ----------------------------------------------------------------------


def test_inline_filter_operators_and_word_count(project: KapProject) -> None:
    ids = {
        text: _add_visible(project, text)
        for text in ("crm", "crm pricing", "seo pricing")
    }
    tools = CleaningTools(project)
    assert set(tools.inline_filter("crm", "contains")) == {ids["crm"], ids["crm pricing"]}
    missing = set(tools.inline_filter("crm", "не содержит"))
    assert ids["seo pricing"] in missing
    assert not ({ids["crm"], ids["crm pricing"]} & missing)
    assert tools.inline_filter("crm", "состоит из") == [ids["crm"]]
    assert set(tools.inline_filter("pricing", "contains", words=2)) == {
        ids["crm pricing"],
        ids["seo pricing"],
    }
    with pytest.raises(KapError):
        tools.inline_filter("", "contains")
    with pytest.raises(KapError):
        tools.inline_filter("crm", "matches")
