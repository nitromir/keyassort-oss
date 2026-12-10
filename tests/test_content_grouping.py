"""Contracts for expanding grouped row dispositions."""

from copy import deepcopy

import pytest

from keyassort.content_authoring import accept_rows
from keyassort.content_grouping import expand_groups


def test_partial_response_follows_snapshot_with_shared_phrase() -> None:
    batch = [
        {"rowId": 11, "phraseId": 101, "tabId": 2, "tab": "results"},
        {"rowId": 12, "phraseId": 101, "tabId": 2, "tab": "results"},
        {"rowId": 13, "phraseId": 103, "tabId": 2, "tab": "results"},
        {"rowId": 14, "phraseId": 104, "tabId": 2, "tab": "results"},
        {"rowId": 15, "phraseId": 101, "tabId": 3, "tab": "results"},
    ]
    units = {2: [14, 12], 3: [13], 1: [15, 11]}
    sections = [{"sectionId": "s1"}, {"sectionId": "s4"}]
    response = {
        "groups": [
            {"to": "section:s4", "ids": [3], "reason": "pricing"},
            {"to": "section:s1", "ids": [1]},
        ]
    }

    items, missing_units = expand_groups(response, batch, units, sections)

    assert items == [
        {"rowId": 11, "disposition": "section:s1", "reason": ""},
        {"rowId": 13, "disposition": "section:s4", "reason": "pricing"},
        {"rowId": 15, "disposition": "section:s1", "reason": ""},
    ]
    assert missing_units == [2]
    accepted, missing_rows = accept_rows(batch, items, sections)
    assert [(row["rowId"], row["phraseId"], row["tabId"]) for row in accepted] == [
        (11, 101, 2),
        (13, 103, 2),
        (15, 101, 3),
    ]
    assert [(row["rowId"], row["phraseId"]) for row in missing_rows] == [
        (12, 101),
        (14, 104),
    ]


@pytest.mark.parametrize(
    "response",
    [
        None,
        [],
        {},
        {"groups": [], "queries": []},
        {"groups": None},
        {"groups": []},
        {"groups": [None]},
        {"groups": [{"ids": [1]}]},
        {"groups": [{"to": "section:s1"}]},
        {"groups": [{"to": "section:s1", "ids": [1], "extra": 1}]},
        {"groups": [{"to": "section:s1", "ids": 1}]},
        {"groups": [{"to": "section:s1", "ids": []}]},
        {"groups": [{"to": "section:s1", "ids": [1], "reason": None}]},
        {"groups": [{"to": "section:s1", "ids": [1]}, None]},
    ],
)
def test_rejects_invalid_response_shape(response) -> None:
    batch = [{"rowId": 11}, {"rowId": 12}]
    units = {1: [11], 2: [12]}
    with pytest.raises(ValueError):
        expand_groups(response, batch, units, [{"sectionId": "s1"}])


@pytest.mark.parametrize(
    ("batch", "units"),
    [
        ([], {}),
        ([{"rowId": 11}, {"rowId": 12}], {}),
        ([{"rowId": 11}, {"rowId": 12}], {1: [], 2: [11, 12]}),
        ([{"rowId": 11}, {"rowId": 12}], {1: [11, 11], 2: [12]}),
        ([{"rowId": 11}, {"rowId": 12}], {1: [11], 2: [11, 12]}),
        ([{"rowId": 11}, {"rowId": 12}], {1: [11]}),
        ([{"rowId": 11}, {"rowId": 12}], {1: [11], 2: [12, 13]}),
        ([{"rowId": 11}, {"rowId": 11}], {1: [11]}),
        ([{"rowId": 11}, {}], {1: [11]}),
        ([{"rowId": True}], {1: [True]}),
        ([{"rowId": 1}], {2: [True]}),
        ([{"rowId": 11}], {True: [11]}),
        ([{"rowId": 11}], {1.0: [11]}),
        ([{"rowId": 11}], {"1": [11]}),
        ([{"rowId": 11}], {1: 11}),
        ([{"rowId": 11}], {1: ["11"]}),
    ],
)
def test_rejects_invalid_batch_membership(batch, units) -> None:
    response = {"groups": [{"to": "section:s1", "ids": [1]}]}
    with pytest.raises(ValueError):
        expand_groups(response, batch, units, [{"sectionId": "s1"}])


@pytest.mark.parametrize(
    "groups",
    [
        [{"to": "section:s9", "ids": [1]}],
        [{"to": "section:None", "ids": [1]}],
        [{"to": "excluded", "ids": [1]}],
        [{"to": "excluded", "ids": [1], "reason": " \t"}],
        [{"to": "section:s1", "ids": [2]}],
        [{"to": "section:s1", "ids": [1, 2]}],
        [{"to": "section:s1", "ids": [1, 1]}],
        [{"to": "section:s1", "ids": [1]}, {"to": "section:s1", "ids": [1]}],
        [{"to": "section:s1", "ids": [1]}, {"to": "section:s1", "ids": [99]}],
        [{"to": "section:s1", "ids": [True]}],
        [{"to": "section:s1", "ids": [1.0]}],
        [{"to": "section:s1", "ids": ["1"]}],
        [{"to": "section:s1", "ids": [[1]]}],
    ],
)
def test_rejects_invalid_or_duplicate_decisions(groups) -> None:
    batch = [{"rowId": 11}, {"rowId": 12}]
    units = {1: [11], 2: [12]}
    sections = [{"sectionId": "s1"}, {"sectionId": None}]
    with pytest.raises(ValueError):
        expand_groups({"groups": groups}, batch, units, sections, disputed={2})


@pytest.mark.parametrize("disputed", [{True}, {1.0}, {"1"}, [None]])
def test_rejects_noninteger_disputed_numbers(disputed) -> None:
    with pytest.raises(ValueError):
        expand_groups(
            {"groups": [{"to": "section:s1", "ids": [1], "reason": "ok"}]},
            [{"rowId": 11}],
            {1: [11]},
            [{"sectionId": "s1"}],
            disputed=disputed,
        )


def test_excluded_and_disputed_groups_keep_their_reasons() -> None:
    batch = [{"rowId": 11}, {"rowId": 12}, {"rowId": 13}, {"rowId": 14}]
    units = {1: [11, 13], 2: [12], 3: [14]}
    response = {
        "groups": [
            {"to": "excluded", "ids": [3, 2], "reason": "other task"},
            {"to": "section:s1", "ids": [1], "reason": "resolve dispute"},
        ]
    }
    items, missing = expand_groups(response, batch, units, [{"sectionId": "s1"}], {1})
    assert items == [
        {"rowId": 11, "disposition": "section:s1", "reason": "resolve dispute"},
        {"rowId": 12, "disposition": "excluded", "reason": "other task"},
        {"rowId": 13, "disposition": "section:s1", "reason": "resolve dispute"},
        {"rowId": 14, "disposition": "excluded", "reason": "other task"},
    ]
    assert missing == []


def test_missing_unit_ids_follow_first_member_in_snapshot_not_dict_order() -> None:
    batch = [{"rowId": n} for n in (11, 12, 13, 14)]
    units = {8: [14], 7: [13], 9: [12], 3: [11]}
    items, missing = expand_groups(
        {"groups": [{"to": "section:s1", "ids": [8]}]},
        batch,
        units,
        [{"sectionId": "s1"}],
        disputed={7, 99},
    )
    assert items == [{"rowId": 14, "disposition": "section:s1", "reason": ""}]
    assert missing == [3, 9, 7]


def test_invalid_late_group_does_not_mutate_inputs() -> None:
    batch = [{"rowId": 11}, {"rowId": 12}]
    units = {1: [11], 2: [12]}
    sections = [{"sectionId": "s1"}]
    response = {
        "groups": [
            {"to": "section:s1", "ids": [1]},
            {"to": "section:s1", "ids": [99]},
        ]
    }
    before = deepcopy((response, batch, units, sections))
    with pytest.raises(ValueError):
        expand_groups(response, batch, units, sections)
    assert (response, batch, units, sections) == before


def test_full_identity_validation_belongs_to_accept_rows() -> None:
    batch = [{"rowId": 11, "phraseId": "not-an-id", "tabId": 2}]
    sections = [{"sectionId": "s1"}]
    items, missing = expand_groups(
        {"groups": [{"to": "section:s1", "ids": [1]}]}, batch, {1: [11]}, sections
    )
    assert missing == []
    with pytest.raises(ValueError):
        accept_rows(batch, items, sections)
