"""Tests for :mod:`keyassort.cleaning`.

The suite runs on the synthetic project from ``_kap_fixture.py`` and, when the
reference project is available, on a read-only temporary copy of it.  No
network access and no writes to the reference file.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from keyassort import crypto
from keyassort.cleaning import CleaningTools
from keyassort.kap import KapError, KapProject

# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------


def _raw(project: KapProject, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return project.connection.execute(sql, params).fetchall()


def _phrase_id(project: KapProject, text: str) -> int:
    row = _raw(project, "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt(text),))
    assert row, f"phrase {text!r} not found"
    return int(row[0]["Id"])


def _add(project: KapProject, group_name: str, text: str, volume: float = 0.0) -> int:
    group_id = next(group.id for group in project.groups() if group.name == group_name)
    project.add_phrase(group_id, text)
    phrase_id = _phrase_id(project, text)
    if volume:
        project.connection.execute(
            "UPDATE ParValueImp SET P_N1 = ? WHERE ID = ?", (float(volume), phrase_id)
        )
    return phrase_id


def _master_text(project: KapProject, phrase_id: int) -> str:
    row = _raw(project, "SELECT Phrase FROM Phrases WHERE Id = ?", (phrase_id,))
    return crypto.decrypt(row[0]["Phrase"])


def _add_russian(project: KapProject, texts: list[str], volumes: dict[str, float] | None = None) -> dict[str, int]:
    volumes = volumes or {}
    return {text: _add(project, "услуги", text, volumes.get(text, 0.0)) for text in texts}


# ----------------------------------------------------------------------
# stop words
# ----------------------------------------------------------------------


def test_stop_word_lists_crud(project: KapProject) -> None:
    tools = CleaningTools(project)
    assert tools.stop_word_lists() == []

    list_id = tools.create_stop_word_list("  base  ")
    assert list_id > 0
    lists = tools.stop_word_lists()
    assert [(item["name"], item["count"]) for item in lists] == [("base", 0)]

    # "Добавить списком": newline/comma separated, case-insensitive dedupe.
    assert tools.add_stop_words(list_id, "zoho\nHubSpot, zoho") == 2
    assert tools.add_stop_words(list_id, ["ZOHO", "bitrix"]) == 1
    lists = tools.stop_word_lists()
    assert lists[0]["count"] == 3
    assert lists[0]["words"] == ["zoho", "HubSpot", "bitrix"]

    assert tools.remove_stop_words(list_id, ["HUBSPOT"]) == 1
    assert tools.remove_stop_words(list_id, ["missing"]) == 0
    assert tools.stop_word_lists()[0]["words"] == ["zoho", "bitrix"]

    assert tools.delete_stop_word_list(list_id) == 1
    assert tools.stop_word_lists() == []
    assert tools.delete_stop_word_list(list_id) == 0

    with pytest.raises(KapError):
        tools.create_stop_word_list("   ")
    with pytest.raises(KapError):
        tools.add_stop_words(999_999, ["x"])
    with pytest.raises(KapError):
        tools.apply_stop_words(999_999)


def test_stop_word_table_schema(project: KapProject) -> None:
    tools = CleaningTools(project)
    list_id = tools.create_stop_word_list("schema")
    tools.add_stop_words(list_id, ["a"])
    columns = [
        str(row["name"])
        for row in _raw(project, "PRAGMA table_info(StopWords)")
    ]
    assert columns == ["id", "TabId", "Name"]
    foreign_keys = _raw(project, "PRAGMA foreign_key_list(StopWords)")
    assert any(
        row["table"] == "StopWordsTab" and row["on_delete"] == "CASCADE"
        for row in foreign_keys
    )
    assert project.validate()["ok"] is True
    tools.delete_stop_word_list(list_id)
    assert _raw(project, "SELECT count(*) FROM StopWords")[0][0] == 0


def test_stop_word_wordforms(project: KapProject) -> None:
    """Reference modes (instructions.html#instr5_3): partial = literal
    substring, full = whole phrase, none = every inflection (lemma)."""
    ids = _add_russian(
        project,
        ["куплю услугу", "услуга под ключ", "услуга", "микроуслуга", "маркетинг"],
    )
    tools = CleaningTools(project)
    single = tools.create_stop_word_list("single")
    tools.add_stop_words(single, ["услуга"])

    # "Да (частичное вхождение)": literal substring, so "услуга" matches the
    # exact substring only; "услуги"/"услугу" are different strings.
    assert set(tools.apply_stop_words(single, wordform="partial")) == {
        ids["услуга под ключ"],
        ids["услуга"],
        ids["микроуслуга"],
    }
    # "Да (Полное вхождение)": the phrase is the stop word and nothing else.
    assert tools.apply_stop_words(single, wordform="full") == [ids["услуга"]]
    # "Нет": no word-form dependence, every inflection matches; the compound
    # "микроуслуга" is a different lemma and does not match.
    expected = {
        ids["куплю услугу"],
        ids["услуга под ключ"],
        ids["услуга"],
        _phrase_id(project, "услуги для бизнеса"),
        _phrase_id(project, "услуги бухгалтерии"),
        _phrase_id(project, "услуги маркетинга"),
    }
    assert set(tools.apply_stop_words(single, wordform="none")) == expected

    multi = tools.create_stop_word_list("multi")
    tools.add_stop_words(multi, ["услуги для бизнеса"])
    assert set(tools.apply_stop_words(multi, wordform="partial")) == {
        _phrase_id(project, "услуги для бизнеса")
    }
    assert tools.apply_stop_words(multi, wordform="full") == [
        _phrase_id(project, "услуги для бизнеса")
    ]
    assert tools.apply_stop_words(multi, wordform="none") == [
        _phrase_id(project, "услуги для бизнеса")
    ]

    with pytest.raises(KapError):
        tools.apply_stop_words(single, wordform="stems")
    with pytest.raises(KapError):
        tools.apply_stop_words(single, scope="middle")


def test_stop_word_scope(project: KapProject) -> None:
    tools = CleaningTools(project)
    list_id = tools.create_stop_word_list("cluster")
    tools.add_stop_words(list_id, ["cluster"])
    cluster_ids = {
        _phrase_id(project, "cluster phrase one"),
        _phrase_id(project, "cluster phrase two"),
    }
    assert set(tools.apply_stop_words(list_id, scope="clusters")) == cluster_ids
    assert tools.apply_stop_words(list_id, scope="results") == []
    assert set(tools.apply_stop_words(list_id, scope="all")) == cluster_ids
    assert set(tools.apply_stop_words(list_id, scope="left")) == cluster_ids


# ----------------------------------------------------------------------
# implicit duplicates
# ----------------------------------------------------------------------


def test_find_duplicates_general_and_exact(project: KapProject) -> None:
    ids = _add_russian(
        project,
        ["купить дом", "купил дома", "дом купить", "Купить дом", "купить квартиру"],
        {
            "купить дом": 30,
            "купил дома": 10,
            "дом купить": 20,
            "Купить дом": 5,
            "купить квартиру": 1,
        },
    )
    _add(project, "agency", "crm agency")
    _add(project, "услуги", "crm для agency")
    tools = CleaningTools(project)

    groups = tools.find_duplicates("general")
    dom = next(group for group in groups if ids["купить дом"] in group)
    assert dom == [
        ids["купить дом"],
        ids["дом купить"],
        ids["купил дома"],
        ids["Купить дом"],
    ]
    assert ids["купить квартиру"] not in dom

    # Function-word exclusions merge "crm for agency", "crm agency" and
    # "crm для agency".
    crm = next(group for group in groups if _phrase_id(project, "crm agency") in group)
    assert {
        _phrase_id(project, "crm for agency"),
        _phrase_id(project, "crm agency"),
        _phrase_id(project, "crm для agency"),
    } <= set(crm)

    exact = tools.find_duplicates("exact")
    dom_exact = next(group for group in exact if ids["купить дом"] in group)
    assert dom_exact == [ids["купить дом"], ids["Купить дом"]]

    # Extra exclusion words are additive: "software" turns
    # "agency crm software" into a member of the crm group.
    without = tools.find_duplicates("general")
    with_extra = tools.find_duplicates("general", exclude_words="software")
    software_id = _phrase_id(project, "agency crm software")
    assert software_id not in next(group for group in without if ids["купить дом"] in group)
    assert software_id in next(
        group for group in with_extra if _phrase_id(project, "crm agency") in group
    )

    # Scope: the дом group lives on the results tab only.
    assert not any(
        ids["купить дом"] in group
        for group in tools.find_duplicates("general", scope="clusters")
    )
    assert any(
        ids["купить дом"] in group
        for group in tools.find_duplicates("general", scope="results")
    )

    with pytest.raises(KapError):
        tools.find_duplicates("fuzzy")
    with pytest.raises(KapError):
        tools.find_duplicates("general", scope="middle")


def test_find_duplicates_tab_filter(project: KapProject) -> None:
    """«Текущая вкладка»: дубли ищутся только среди фраз выбранной вкладки."""

    def _insert(text: str, tab: int, sort: int, visible: int = 1) -> int:
        return int(
            project.connection.execute(
                "INSERT INTO Phrases (Phrase, Cluster, Visible, Marker, idTab, SortOrder) "
                "VALUES (?, -1, ?, 0, ?, ?)",
                (crypto.encrypt(text), visible, tab, sort),
            ).lastrowid
        )

    left = [_insert("аренда склада москва", 1, 1), _insert("аренда склада москва", 1, 2)]
    stray = _insert("аренда склада москва", 2, 3)
    tools = CleaningTools(project)

    everyone = next(g for g in tools.find_duplicates("general") if left[0] in g)
    assert set(everyone) == {*left, stray}

    tab1 = next(g for g in tools.find_duplicates("general", tab_id=1) if left[0] in g)
    assert set(tab1) == set(left)
    assert not any(stray in g for g in tools.find_duplicates("general", tab_id=2))

    # scope=clusters фильтрует по p.idTab
    clusters = tools.find_duplicates("general", scope="clusters", tab_id=1)
    assert any(set(left) <= set(g) for g in clusters)
    assert not any(stray in g for g in clusters)

    # scope=results фильтрует по ResTable.idTab
    group_id = int(
        project.connection.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
            "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (0, 1, ?, ?, 0, -1, 0, 1, -1, 1, '')",
            (crypto.encrypt("serp"), crypto.encrypt("serp")),
        ).lastrowid
    )

    def _leaf(text: str, tab: int, sort: int) -> int:
        phrase_id = _insert(text, tab, sort, visible=0)
        project.connection.execute(
            "INSERT INTO ResTable (parentID, isGroup, NameGroup, Phrase, PhraseID, "
            "BackColor, Disabled, SortOrder, idUrlSite, idTab, Comment) "
            "VALUES (?, 0, '', ?, ?, -1, 0, ?, -1, ?, '')",
            (group_id, crypto.encrypt(text), phrase_id, sort, tab),
        )
        return phrase_id

    res = [
        _leaf("доставка грузов спб", 1, 11),
        _leaf("доставка грузов спб", 1, 12),
        _leaf("доставка грузов спб", 2, 13),
    ]
    results = tools.find_duplicates("general", scope="results")
    assert any(set(res) <= set(g) for g in results)

    results_tab1 = tools.find_duplicates("general", scope="results", tab_id=1)
    assert any(set(res[:2]) <= set(g) for g in results_tab1)
    assert not any(res[2] in g for g in results_tab1)


def test_mark_duplicates_marker_and_restore(project: KapProject) -> None:
    """Reference "Умная отметка": Marker=1 on every member except the kept
    one; the duplicates stay visible (Disabled is not touched)."""
    ids = _add_russian(
        project,
        ["купить дом", "купил дома", "дом купить", "Купить дом"],
        {"купить дом": 30, "купил дома": 10, "дом купить": 20, "Купить дом": 5},
    )
    tools = CleaningTools(project)
    groups = tools.find_duplicates("general")
    dom = next(group for group in groups if ids["купить дом"] in group)

    assert tools.mark_duplicates([dom], keep="top") == 3
    marks = {
        int(row["Id"]): int(row["Marker"])
        for row in _raw(project, "SELECT Id, Marker FROM Phrases WHERE Id IN (?,?,?,?)", tuple(dom))
    }
    assert marks[ids["купить дом"]] == 0
    assert all(marks[pid] == 1 for pid in dom if pid != ids["купить дом"])
    assert _raw(
        project, "SELECT count(*) FROM Phrases WHERE Disabled = 1"
    )[0][0] == 0

    for keep, expected in (
        ("first", ids["купить дом"]),
        ("last", ids["Купить дом"]),
        ("bottom", ids["Купить дом"]),
    ):
        tools.set_marker(dom, False)
        assert tools.mark_duplicates([dom], keep=keep) == 3
        flags = {
            int(row["Id"]): int(row["Marker"])
            for row in _raw(
                project, "SELECT Id, Marker FROM Phrases WHERE Id IN (?,?,?,?)", tuple(dom)
            )
        }
        assert flags[expected] == 0
        assert all(flags[pid] == 1 for pid in dom if pid != expected)

    tools.set_marker(dom, False)
    assert tools.restore(dom) == 4
    assert _raw(
        project, "SELECT count(*) FROM Phrases WHERE Disabled = 1"
    )[0][0] == 0

    with pytest.raises(KapError):
        tools.mark_duplicates([dom], keep="middle")


def test_mark_duplicates_delete(project: KapProject, kap_path: Path) -> None:
    ids = _add_russian(
        project,
        ["купить дом", "купил дома", "дом купить", "Купить дом"],
        {"купить дом": 30, "купил дома": 10, "дом купить": 20, "Купить дом": 5},
    )
    tools = CleaningTools(project)
    groups = tools.find_duplicates("general")
    dom = next(group for group in groups if ids["купить дом"] in group)
    before_phrases = _raw(project, "SELECT count(*) FROM Phrases")[0][0]
    before_meta = _raw(project, "SELECT count(*) FROM ParValueImp")[0][0]
    before_leaves = _raw(project, "SELECT count(*) FROM ResTable WHERE isGroup = 0")[0][0]

    assert tools.mark_duplicates([dom], keep="top", delete=True) == 3
    assert _raw(project, "SELECT count(*) FROM Phrases")[0][0] == before_phrases - 3
    assert _raw(project, "SELECT count(*) FROM ParValueImp")[0][0] == before_meta - 3
    assert (
        _raw(project, "SELECT count(*) FROM ResTable WHERE isGroup = 0")[0][0]
        == before_leaves - 3
    )
    assert _master_text(project, ids["купить дом"]) == "купить дом"
    assert not _raw(project, "SELECT 1 FROM Phrases WHERE Id = ?", (ids["купил дома"],))
    parent = _raw(
        project, "SELECT parentID FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
        (ids["купить дом"],),
    )[0]["parentID"]
    orders = [
        int(row["SortOrder"])
        for row in _raw(
            project, "SELECT SortOrder FROM ResTable WHERE isGroup = 0 AND parentID = ? "
            "ORDER BY SortOrder",
            (parent,),
        )
    ]
    assert orders == list(range(len(orders)))
    assert list(kap_path.parent.glob("*.bak-duplicates-*"))


# ----------------------------------------------------------------------
# find / replace
# ----------------------------------------------------------------------


def test_find_modes_and_scope(project: KapProject) -> None:
    tools = CleaningTools(project)
    assert len(tools.find("crm")) == 14
    assert tools.find("CRM", case_sensitive=True) == []
    assert len(tools.find("crm", scope="results")) == 14
    assert tools.find("crm", scope="clusters") == []
    regex_hits = tools.find(r"^crm\b", regex=True)
    assert len(regex_hits) == 11
    assert all(_master_text(project, pid).startswith("crm") for pid in regex_hits)

    with pytest.raises(KapError):
        tools.find("")
    with pytest.raises(KapError):
        tools.find("(", regex=True)
    with pytest.raises(KapError):
        tools.find("crm", scope="middle")


def test_replace_updates_master_and_leaves(project: KapProject) -> None:
    """Oracle finding: only Phrases.Phrase and ResTable leaves are rewritten;
    ParValueImp.Phrase and group names stay stale."""
    tools = CleaningTools(project)
    agency_id = _phrase_id(project, "crm for agency")

    assert tools.replace("crm", "CRM") == 14
    assert _master_text(project, agency_id) == "CRM for agency"
    meta = _raw(project, "SELECT Phrase FROM ParValueImp WHERE ID = ?", (agency_id,))
    assert crypto.decrypt(meta[0]["Phrase"]) == "crm for agency"
    leaves = _raw(
        project, "SELECT Phrase FROM ResTable WHERE isGroup = 0 AND PhraseID = ?", (agency_id,)
    )
    assert len(leaves) == 1
    assert crypto.decrypt(leaves[0]["Phrase"]) == "CRM for agency"
    # Group names are not phrase text and stay untouched.
    group_name = _raw(project, "SELECT NameGroup FROM ResTable WHERE id = 1")[0]["NameGroup"]
    assert crypto.decrypt(group_name) == "АНГЛИЙСКИЙ"
    assert len(tools.find("CRM", case_sensitive=True)) == 14
    assert tools.replace("crm", "CRM") == 0
    assert project.validate()["ok"] is True


def test_replace_refuses_duplicate_text(project: KapProject) -> None:
    """The reference warns and skips a replacement that would duplicate a
    phrase text (case-insensitive), then continues with the rest."""
    tools = CleaningTools(project)
    _add(project, "agency", "crm demo two")
    # "crm demo two" -> "crm demo" collides with the existing phrase.
    assert tools.replace("demo two", "demo") == 0
    assert _master_text(project, _phrase_id(project, "crm demo two")) == "crm demo two"

    # A unique whole-phrase replacement is applied.
    demo = _phrase_id(project, "crm demo")
    assert tools.replace("crm demo", "CRM demo", match="phrase") == 1
    assert _master_text(project, demo) == "CRM demo"


def test_find_match_modes(project: KapProject) -> None:
    tools = CleaningTools(project)
    # "word" does not match substrings of longer tokens; "phrase" is exact.
    assert set(tools.find("crm", match="word")) == set(tools.find("crm"))
    assert tools.find("crm", match="phrase") == []
    assert tools.find("crm demo", match="phrase") == [_phrase_id(project, "crm demo")]
    with pytest.raises(KapError):
        tools.find("crm", match="sentence")


def test_replace_regex_and_scope(project: KapProject) -> None:
    tools = CleaningTools(project)
    assert tools.replace(r"\bcrm\b", "CRM", regex=True) == 14
    assert tools.replace(r"\bCRM\b", "crm", regex=True) == 14

    cluster_one = _phrase_id(project, "cluster phrase one")
    assert tools.replace("cluster", "CLUSTER", scope="clusters") == 2
    assert _master_text(project, cluster_one) == "CLUSTER phrase one"
    meta = _raw(project, "SELECT Phrase FROM ParValueImp WHERE ID = ?", (cluster_one,))
    assert crypto.decrypt(meta[0]["Phrase"]) == "cluster phrase one"
    assert not _raw(
        project, "SELECT 1 FROM ResTable WHERE isGroup = 0 AND PhraseID = ?", (cluster_one,)
    )
    assert tools.replace("cluster", "x", scope="results") == 0

    with pytest.raises(KapError):
        tools.replace("", "x")
    with pytest.raises(KapError):
        tools.replace("(", "x", regex=True)
    with pytest.raises(KapError):
        tools.replace("(crm)", r"\9", regex=True)


def test_find_phrase_case_sensitive(project: KapProject) -> None:
    """D8: «Фраза целиком» must honour «Учитывать регистр» like replace does."""
    tools = CleaningTools(project)
    demo = _phrase_id(project, "crm demo")
    assert tools.find("CRM demo", match="phrase") == [demo]
    assert tools.find("CRM demo", match="phrase", case_sensitive=True) == []
    assert tools.find("crm demo", match="phrase", case_sensitive=True) == [demo]
    assert tools.replace("CRM demo", "x", match="phrase", case_sensitive=True) == 0


def test_find_rows_area_tabs_metadata(project: KapProject) -> None:
    """Rows are per pane/tab/group and carry the oracle's table metadata."""
    tools = CleaningTools(project)
    rows = tools.find_rows("crm")
    assert len(rows) == 14
    assert {row["area"] for row in rows} == {"right"}
    assert all(row["tab_id"] == 2 and row["tab_name"] == "Вкладка" for row in rows)
    assert all(row["record_id"] > 0 and row["phrase_id"] > 0 for row in rows)
    assert rows[0]["group"].startswith("АНГЛИЙСКИЙ / agency")
    assert [row["order"] for row in rows] == list(range(14))

    left = tools.find_rows("cluster")
    assert [row["area"] for row in left] == ["left", "left"]
    assert {row["group"] for row in left} == {"купить", "заказать"}
    assert tools.find_rows("cluster", area="right") == []

    # A second left tab filters the working set by Phrases.idTab.
    tab_id = project.create_tab("Левая 2")
    project.connection.execute(
        "UPDATE Phrases SET idTab = ? WHERE Id = ?", (tab_id, left[0]["phrase_id"])
    )
    project.connection.commit()
    assert len(tools.find_rows("cluster", area="left")) == 2
    current = tools.find_rows("cluster", area="left", tabs="current")
    assert [row["phrase_id"] for row in current] == [left[1]["phrase_id"]]
    chosen = tools.find_rows(
        "cluster", area="left", tabs="current", left_tab_id=tab_id
    )
    assert [row["phrase_id"] for row in chosen] == [left[0]["phrase_id"]]

    with pytest.raises(KapError):
        tools.find_rows("crm", area="middle")
    with pytest.raises(KapError):
        tools.find_rows("crm", tabs="some")


def test_replace_regex_dotnet_replacement(project: KapProject) -> None:
    """CORE-06: .NET ``$1``/``${name}``/``$&`` and Python ``\\1`` both work."""
    tools = CleaningTools(project)
    demo = _phrase_id(project, "crm demo")
    report = tools.replace_phrases(
        r"(crm)\s+(demo)", "$1-$2", regex=True, phrase_ids=[demo]
    )
    assert report["replaced"] == 1
    assert report["changed_ids"] == [demo]
    assert _master_text(project, demo) == "crm-demo"

    report = tools.replace_phrases(r"crm-demo", "[$&]", regex=True, phrase_ids=[demo])
    assert report["replaced"] == 1
    assert _master_text(project, demo) == "[crm-demo]"

    named = _add(project, "agency", "alpha beta")
    report = tools.replace_phrases(
        r"(?P<first>alpha) beta", "${first}-beta", regex=True, phrase_ids=[named]
    )
    assert report["replaced"] == 1
    assert _master_text(project, named) == "alpha-beta"

    python_style = _add(project, "agency", "gamma delta")
    report = tools.replace_phrases(
        r"(gamma) delta", r"\1-delta", regex=True, phrase_ids=[python_style]
    )
    assert report["replaced"] == 1
    assert _master_text(project, python_style) == "gamma-delta"

    with pytest.raises(KapError):
        tools.replace_phrases("(crm)", r"\9", regex=True, phrase_ids=[demo])
    with pytest.raises(KapError):
        tools.replace_phrases("(crm)", "$9", regex=True, phrase_ids=[demo])


def test_replace_phrases_selection_and_skipped(project: KapProject) -> None:
    """Replace one/all use ids and report duplicate/empty skips."""
    tools = CleaningTools(project)
    demo = _phrase_id(project, "crm demo")
    pricing = _phrase_id(project, "crm pricing")

    report = tools.replace_phrases("crm", "CRM", phrase_ids=[demo])
    assert report["replaced"] == 1
    assert report["changed_ids"] == [demo]
    assert _master_text(project, demo) == "CRM demo"
    assert _master_text(project, pricing) == "crm pricing"

    two = _add(project, "agency", "crm demo two")
    report = tools.replace_phrases("demo two", "demo", phrase_ids=[two])
    assert report["replaced"] == 0
    assert report["skipped"][0]["reason"] == "duplicate"
    assert "уже существует" in report["skipped"][0]["message"]
    assert _master_text(project, two) == "crm demo two"

    empty = _add(project, "agency", "crm demo three")
    report = tools.replace_phrases(
        "crm demo three", "", match="phrase", phrase_ids=[empty]
    )
    assert report["replaced"] == 0
    assert report["skipped"][0]["reason"] == "empty"
    assert _master_text(project, empty) == "crm demo three"


# ----------------------------------------------------------------------
# filters
# ----------------------------------------------------------------------


def test_filter_language(project: KapProject) -> None:
    tools = CleaningTools(project)
    assert len(tools.filter_phrases("crm AND agency")) == 5
    assert len(tools.filter_phrases("crm -pricing")) == 13
    assert tools.filter_phrases('"crm pricing"') == [_phrase_id(project, "crm pricing")]
    assert len(tools.filter_phrases("(crm OR seo) AND agency")) == 5
    assert len(tools.filter_phrases("crm AND (pricing OR demo)")) == 2
    assert len(tools.filter_phrases("crm +agency")) == 5
    assert len(tools.filter_phrases("CRM")) == 14
    assert len(tools.filter_phrases("crm OR seo")) == 14
    # The results tab excludes the two cluster-only phrases.
    assert len(tools.filter_phrases("-crm")) == 3
    assert len(tools.filter_phrases("crm && agency")) == 5
    assert len(tools.filter_phrases("crm И agency")) == 5
    assert len(tools.filter_phrases("crm ИЛИ seo")) == 14
    assert len(tools.filter_phrases("NOT crm")) == 3
    assert len(tools.filter_phrases("НЕ crm")) == 3


def test_filter_tabs_and_group_names(project: KapProject) -> None:
    tools = CleaningTools(project)
    assert set(tools.filter_phrases("cluster", tab="clusters")) == {
        _phrase_id(project, "cluster phrase one"),
        _phrase_id(project, "cluster phrase two"),
    }
    assert tools.filter_phrases("crm", tab="clusters") == []
    assert tools.filter_phrases("АНГЛИЙСКИЙ") == []
    # CLN-12: group/category names participate when requested.
    assert len(tools.filter_phrases("АНГЛИЙСКИЙ", include_groups=True)) == 14
    assert len(tools.filter_phrases("agency", include_groups=True)) == 14


def test_filter_errors(project: KapProject) -> None:
    tools = CleaningTools(project)
    for expression in ("", "   ", "crm AND", "(crm", "crm )", '"crm'):
        with pytest.raises(KapError):
            tools.filter_phrases(expression)
    with pytest.raises(KapError):
        tools.filter_phrases("crm", tab="middle")


def test_filter_by_parameters(project: KapProject) -> None:
    tools = CleaningTools(project)
    agency = _phrase_id(project, "crm for agency")
    pricing = _phrase_id(project, "crm pricing")
    _raw(project, "UPDATE ParValueImp SET P_S3 = 'xx'")
    _raw(
        project,
        "UPDATE ParValueImp SET P_N1 = 1000, P_S3 = 'en' WHERE ID = ?",
        (agency,),
    )
    _raw(
        project,
        "UPDATE ParValueImp SET P_N1 = 10, P_S3 = 'ru' WHERE ID = ?",
        (pricing,),
    )
    assert tools.filter_by_parameters("P_N1 >= 1000") == [agency]
    assert tools.filter_by_parameters("phrase LIKE '%agency%' AND P_N1 >= 1000") == [
        agency
    ]
    assert tools.filter_by_parameters("P_S3 = 'ru' AND phrase LIKE '%pricing%'") == [
        pricing
    ]
    assert tools.filter_by_parameters("P_N1 > 1000 OR P_S3 = 'ru'") == [pricing]
    with pytest.raises(KapError):
        tools.filter_by_parameters("NoSuchColumn = 1")
    with pytest.raises(KapError):
        tools.filter_by_parameters("P_N1 >")


def test_phrases_without_serp(project: KapProject) -> None:
    tools = CleaningTools(project)
    agency = _phrase_id(project, "crm for agency")
    other = _phrase_id(project, "crm pricing")
    cursor = project.connection.execute(
        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
        "VALUES ('https://example.test/', 'example.test', '/', 'https')"
    )
    url_id = int(cursor.lastrowid or 0)
    project.connection.execute(
        "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) VALUES (?, 1, ?, 2)",
        (agency, url_id),
    )
    without = tools.phrases_without_serp("results")
    assert agency not in without
    assert other in without
    assert set(tools.phrases_without_serp("clusters")) == {
        _phrase_id(project, "cluster phrase one"),
        _phrase_id(project, "cluster phrase two"),
    }


def test_find_groups_and_markers(project: KapProject) -> None:
    tools = CleaningTools(project)
    groups = tools.find_groups("agency")
    assert groups
    assert set(tools.find_groups("")) == set(tools.find_groups("", tab="results"))
    agency = _phrase_id(project, "crm for agency")
    assert tools.set_marker([agency], True) == 1
    assert _raw(project, "SELECT Marker FROM Phrases WHERE Id = ?", (agency,))[0][0] == 1
    assert tools.set_marker([agency], False) == 1
    assert _raw(project, "SELECT Marker FROM Phrases WHERE Id = ?", (agency,))[0][0] == 0

    with KapProject(project.path, readonly=True) as readonly:
        with pytest.raises(KapError):
            CleaningTools(readonly).set_marker([agency], True)


# ----------------------------------------------------------------------
# colours and trash
# ----------------------------------------------------------------------


def test_colors(project: KapProject) -> None:
    tools = CleaningTools(project)
    phrase_id = _phrase_id(project, "crm pricing")

    assert tools.set_color([phrase_id], "red") == 1
    assert _raw(project, "SELECT BackColor FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == -65536
    assert (
        _raw(
            project, "SELECT BackColor FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
            (phrase_id,),
        )[0][0]
        == -65536
    )

    assert tools.set_color([phrase_id], "#00FF00") == 1
    assert _raw(project, "SELECT BackColor FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == -16711936
    assert tools.set_color([phrase_id], 5) == 1
    assert _raw(project, "SELECT BackColor FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 5
    assert tools.clear_color([phrase_id]) == 1
    assert _raw(project, "SELECT BackColor FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == -1
    assert tools.set_color([phrase_id], "blue") == 1
    assert tools.set_color([phrase_id], None) == 1
    assert _raw(project, "SELECT BackColor FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == -1
    assert tools.set_color([999_999], "red") == 0
    with pytest.raises(KapError):
        tools.set_color([phrase_id], "chartreuse")


def test_trash_and_restore(project: KapProject) -> None:
    tools = CleaningTools(project)
    phrase_id = _phrase_id(project, "crm demo")
    assert tools.trash([phrase_id]) == 1
    assert _raw(project, "SELECT Disabled FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 1
    assert (
        _raw(
            project, "SELECT Disabled FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
            (phrase_id,),
        )[0][0]
        == 1
    )
    assert tools.restore([phrase_id]) == 1
    assert _raw(project, "SELECT Disabled FROM Phrases WHERE Id = ?", (phrase_id,))[0][0] == 0
    assert (
        _raw(
            project, "SELECT Disabled FROM ResTable WHERE isGroup = 0 AND PhraseID = ?",
            (phrase_id,),
        )[0][0]
        == 0
    )
    assert tools.trash([999_999]) == 0


def test_readonly_project(readonly_project: KapProject) -> None:
    tools = CleaningTools(readonly_project)
    assert len(tools.find("crm")) == 14
    assert len(tools.filter_phrases("crm AND agency")) == 5
    assert tools.stop_word_lists() == []
    with pytest.raises(KapError):
        tools.remove_stop_words(1, ["x"])
    with pytest.raises(KapError):
        tools.trash([_phrase_id(readonly_project, "crm demo")])
    with pytest.raises(KapError):
        tools.create_stop_word_list("base")


# ----------------------------------------------------------------------
# reference project (read-only)
# ----------------------------------------------------------------------


def test_real_project_readonly(real_kap_path: Path) -> None:
    with KapProject(real_kap_path, readonly=True) as project:
        tools = CleaningTools(project)
        assert tools.stop_word_lists() == []
        found = tools.find("crm")
        assert found
        assert len(tools.find("crm", scope="results")) <= len(found)
        assert tools.filter_phrases("crm AND (crm OR agency)")
        exact = tools.find_duplicates("exact")
        assert exact
        assert all(len(group) >= 2 for group in exact)
        general = tools.find_duplicates("general")
        assert general
        assert all(len(group) >= 2 for group in general)
        with pytest.raises(KapError):
            tools.set_color([found[0]], "red")
