"""Grouped X packets resume by stable local unit numbers."""

import json

import pytest

from keyassort.content_authoring import (
    AuthoringPaused,
    AuthoringPipeline,
)
from keyassort.content_clusters import CPU_GROUPING_VERSION
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import _capture
from test_content_tasks import _page_with_candidates


def _intent_state(rows: list[dict], groups: list[dict]) -> dict:
    return {
        "question": "Which booking system fits?",
        "action": "choose a booking system",
        "boundary": "client booking",
        "examples": [],
        "rowNumbers": [
            {"number": number, "rowId": row["rowId"]}
            for number, row in enumerate(rows, start=1)
        ],
        "groups": groups,
    }


def _group(representative: int, members: list[int], conditions=("free",)) -> dict:
    return {
        "question": "Is it free?",
        "action": "compare plans",
        "entity": "booking system",
        "conditions": list(conditions),
        "representative": representative,
        "members": list(members),
    }


def test_grouped_disposition_resumes_only_missing_units(project):
    page_id = _page_with_candidates(project, "https://example.com/grouped-resume")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    rows = [
        {
            "rowId": n,
            "phraseId": 100 + n,
            "tabId": 2,
            "tab": "results",
            "text": f"query {n}",
        }
        for n in (11, 12, 13)
    ]
    sections = [
        {"sectionId": "s1", "heading": "Bookings", "intent": "Book a client"},
        {"sectionId": "s4", "heading": "Plans", "intent": "Compare prices"},
    ]
    paused = False

    class PauseAfterFirst(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            nonlocal paused
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            paused = True
            return result

    first = PauseAfterFirst(
        [
            json.dumps(
                {
                    "groups": [
                        {"to": "section:s4", "ids": [3]},
                        {"to": "section:s1", "ids": [1]},
                    ]
                }
            )
        ]
    )
    pipeline = AuthoringPipeline(
        project, task, transport=first, control=lambda: "pause" if paused else None
    )
    with pytest.raises(AuthoringPaused):
        pipeline._dispose_rows(sections, rows)

    resumed = FakeChatTransport(
        [json.dumps({"groups": [{"to": "section:s1", "ids": [2]}]})]
    )
    result = AuthoringPipeline(project, task, transport=resumed)._dispose_rows(
        sections, rows
    )
    assert [item["rowId"] for item in result] == [11, 12, 13]
    assert [item["disposition"] for item in result] == [
        "section:s1",
        "section:s1",
        "section:s4",
    ]
    assert len(resumed.calls) == 1
    prompt = resumed.calls[0][-1]["content"]
    assert "query 12" in prompt
    assert "query 11" not in prompt and "query 13" not in prompt
    assert '"groups"' in prompt


def _rows_for_test() -> list[dict]:
    return [
        {
            "rowId": n,
            "phraseId": 100 + n,
            "tabId": 2,
            "tab": "results",
            "text": f"query {n}",
        }
        for n in (11, 12, 13, 14)
    ]


def _sections_for_test() -> list[dict]:
    return [
        {"sectionId": "s1", "heading": "Bookings", "intent": "Book a client"},
        {"sectionId": "s4", "heading": "Plans", "intent": "Compare prices"},
    ]


def test_units_are_whole_intent_groups(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/grouped-units")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    rows, sections = _rows_for_test(), _sections_for_test()
    transport = FakeChatTransport(
        [
            json.dumps({"groups": [{"to": "section:s1", "ids": [1]}]}),
            json.dumps(
                {
                    "groups": [
                        {"to": "section:s4", "ids": [4]},
                        {"to": "section:s1", "ids": [2]},
                    ]
                }
            ),
        ]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = _intent_state(rows, [_group(1, [1, 3])])
    pipeline._save()

    result = pipeline._dispose_rows(sections, rows)

    assert [item["rowId"] for item in result] == [11, 12, 13, 14]
    assert [item["disposition"] for item in result] == [
        "section:s1",
        "section:s1",
        "section:s1",
        "section:s4",
    ]
    first = transport.calls[0][-1]["content"]
    assert "1: query 11" in first
    # A group is decided as a whole: its other member is not a separate number.
    assert "query 13" not in first
    assert "[conditions: free]" in first
    second = transport.calls[1][-1]["content"]
    assert "2: query 12" in second and "4: query 14" in second
    assert "query 11" not in second and "query 13" not in second
    saved = pipeline.state["rowUnits"]
    assert saved["version"] == "intent-groups-v1"
    assert isinstance(saved["groupingVersion"], str) and saved["groupingVersion"]
    assert {item["number"]: item["rowIds"] for item in saved["units"]} == {
        1: [11, 13],
        2: [12],
        4: [14],
    }


def test_grouped_units_resume_by_exact_numbers_after_pause(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/grouped-group-pause")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    rows, sections = _rows_for_test(), _sections_for_test()
    paused = False

    class PauseAfterFirst(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            nonlocal paused
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            paused = True
            return result

    first = PauseAfterFirst(
        [json.dumps({"groups": [{"to": "section:s1", "ids": [1]}]})]
    )
    pipeline = AuthoringPipeline(
        project, task, transport=first, control=lambda: "pause" if paused else None
    )
    pipeline.state["readerIntent"] = _intent_state(rows, [_group(1, [1, 3])])
    pipeline._save()
    with pytest.raises(AuthoringPaused):
        pipeline._dispose_rows(sections, rows)
    assert [item["rowId"] for item in pipeline.state["rowDispositions"]] == [11, 13]

    resumed = FakeChatTransport(
        [
            json.dumps(
                {
                    "groups": [
                        {"to": "section:s1", "ids": [2]},
                        {"to": "section:s4", "ids": [4]},
                    ]
                }
            )
        ]
    )
    reopened = AuthoringPipeline(project, task, transport=resumed)
    result = reopened._dispose_rows(sections, rows)

    assert [item["rowId"] for item in result] == [11, 12, 13, 14]
    prompt = resumed.calls[0][-1]["content"]
    assert "2: query 12" in prompt and "4: query 14" in prompt
    assert "query 11" not in prompt and "query 13" not in prompt


@pytest.mark.parametrize(
    "reply",
    [
        {
            "groups": [
                {"to": "section:s1", "ids": [1]},
                {"to": "section:s1", "ids": [99]},
            ]
        },
        {
            "groups": [
                {"to": "section:s1", "ids": [1]},
                {"to": "section:s4", "ids": [1]},
            ]
        },
    ],
)
def test_a_foreign_or_repeated_number_keeps_only_its_units_pending(
    project, reply
) -> None:
    """A slip about identity is not a reason to cut the packet."""
    page_id = _page_with_candidates(project, "https://example.com/grouped-rejected")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    rows, sections = _rows_for_test(), _sections_for_test()
    retry = {"groups": [{"to": "section:s1", "ids": [2]}, {"to": "section:s4", "ids": [4]}]}
    transport = FakeChatTransport([json.dumps(reply), json.dumps(retry)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = _intent_state(rows, [_group(1, [1, 3])])
    pipeline._save()

    result = pipeline._dispose_rows(sections, rows)

    # The named unit was decided once; the rest is asked again, unsplit.
    assert len(transport.calls) == 2
    prompt = transport.calls[1][-1]["content"]
    assert "2: query 12" in prompt and "4: query 14" in prompt
    assert "query 11" not in prompt and "query 13" not in prompt
    assert [item["disposition"] for item in result] == [
        "section:s1",
        "section:s1",
        "section:s1",
        "section:s4",
    ]


def test_legacy_singleton_units_upgrade_keeps_accepted_groups(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/grouped-legacy")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    rows, sections = _rows_for_test()[:3], _sections_for_test()
    first = FakeChatTransport(
        [
            json.dumps(
                {
                    "groups": [
                        {"to": "section:s1", "ids": [1]},
                        {"to": "section:s4", "ids": [2]},
                        {"to": "section:s1", "ids": [3]},
                    ]
                }
            )
        ]
    )
    legacy = AuthoringPipeline(project, task, transport=first)
    legacy.state["readerIntent"] = {"question": "Which booking system?"}
    legacy._save()
    assert [item["disposition"] for item in legacy._dispose_rows(sections, rows)] == [
        "section:s1",
        "section:s4",
        "section:s1",
    ]
    assert legacy.state["rowUnits"]["version"] == CPU_GROUPING_VERSION

    upgraded = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    upgraded.state["readerIntent"] = _intent_state(rows, [_group(1, [1, 3])])
    upgraded._save()
    empty = FakeChatTransport([])
    resumed = AuthoringPipeline(project, task, transport=empty)

    result = resumed._dispose_rows(sections, rows)

    assert empty.calls == []
    assert [item["disposition"] for item in result] == [
        "section:s1",
        "section:s4",
        "section:s1",
    ]
    assert resumed.state["rowUnits"]["version"] == "intent-groups-v1"


def test_legacy_group_with_mixed_dispositions_is_decided_again(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/grouped-mixed")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    rows, sections = _rows_for_test()[:2], _sections_for_test()
    legacy = AuthoringPipeline(
        project,
        task,
        transport=FakeChatTransport(
            [
                json.dumps(
                    {
                        "groups": [
                            {"to": "section:s1", "ids": [1]},
                            {"to": "section:s4", "ids": [2]},
                        ]
                    }
                )
            ]
        ),
    )
    legacy.state["readerIntent"] = {"question": "Which booking system?"}
    legacy._save()
    legacy._dispose_rows(sections, rows)

    upgraded = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    upgraded.state["readerIntent"] = _intent_state(rows, [_group(1, [1, 2])])
    upgraded._save()
    decider = FakeChatTransport(
        [json.dumps({"groups": [{"to": "section:s1", "ids": [1]}]})]
    )

    result = AuthoringPipeline(project, task, transport=decider)._dispose_rows(
        sections, rows
    )

    assert len(decider.calls) == 1
    prompt = decider.calls[0][-1]["content"]
    assert "1: query 11" in prompt and "query 12" not in prompt
    assert [item["disposition"] for item in result] == ["section:s1", "section:s1"]
