"""A states the reader's question map before reading, for P and X to reuse."""

from __future__ import annotations

import json

import pytest

from keyassort.content import ContentService
from keyassort.content_authoring import AuthoringPipeline, AuthoringResponseError
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import _capture
from test_content_tasks import _page_with_candidates


def _intent_payload(snapshot: dict, *, groups: list | None = None) -> dict:
    payload = {
        "question": "Which booking system fits this studio?",
        "action": "choose a booking system",
        "boundary": "client booking for a small studio",
        "examples": [
            {
                "rowId": snapshot["rows"][0]["rowId"],
                "decision": "include",
                "reason": "core task",
            }
        ],
    }
    if groups is not None:
        payload["groups"] = groups
    return payload


def _group(**overrides) -> dict:
    group = {
        "question": "Is it free?",
        "action": "compare plans",
        "entity": "booking system",
        "conditions": ["free"],
        "representative": 1,
        "members": [1],
    }
    group.update(overrides)
    return group


def _reject(project, task, snapshot: dict, groups: list) -> None:
    transport = FakeChatTransport(
        [json.dumps(_intent_payload(snapshot, groups=groups))]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    with pytest.raises(AuthoringResponseError):
        pipeline.reader_intent()
    # The checkpoint is written only after the whole map validates.
    assert "readerIntent" not in pipeline.state
    assert not pipeline.path.exists()
    assert len(transport.calls) == 1


def test_reader_intent_returns_group_map_with_conditions(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-groups")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    groups = [
        _group(members=[2, 1]),
        _group(
            question="Can I self-host it?",
            action="install the software",
            conditions=["open source"],
            representative=3,
            members=[3],
        ),
    ]
    transport = FakeChatTransport(
        [json.dumps(_intent_payload(snapshot, groups=groups))]
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)

    intent = pipeline.reader_intent()

    assert intent["question"] == "Which booking system fits this studio?"
    assert intent["action"] == "choose a booking system"
    assert intent["boundary"] == "client booking for a small studio"
    assert intent["groups"] == groups
    first_row = snapshot["rows"][0]
    assert intent["rowNumbers"][0] == {"number": 1, "rowId": first_row["rowId"]}

    reopened = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    assert reopened.reader_intent()["groups"] == groups


def test_reader_intent_prompt_uses_local_numbers_and_verbatim_phrases(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-numbers")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    rows = snapshot["rows"]
    transport = FakeChatTransport([json.dumps(_intent_payload(snapshot))])

    AuthoringPipeline(project, task, transport=transport).reader_intent()

    prompt = transport.calls[0][-1]["content"]
    for number, row in enumerate(rows, start=1):
        phrase = row.get("text") or row.get("masterText")
        assert f"{number}: {phrase}" in prompt
    # Full JSON rows are gone from the request; the numbers carry the binding.
    assert '"masterText"' not in prompt
    assert '"phraseId"' not in prompt
    assert json.dumps(rows[0], ensure_ascii=False, sort_keys=True) not in prompt


def test_reader_intent_neighbours_are_same_site_and_language(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-neighbours")
    service = ContentService(project)
    service.create_page(
        title="Sibling page", target_url="https://example.com/sibling", language="en"
    )
    service.create_page(
        title="Foreign site", target_url="https://other.example/sibling", language="en"
    )
    service.create_page(
        title="German sibling", target_url="https://example.com/de", language="de"
    )
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    transport = FakeChatTransport([json.dumps(_intent_payload(snapshot))])

    AuthoringPipeline(project, task, transport=transport).reader_intent()

    prompt = transport.calls[0][-1]["content"]
    neighbours = json.loads(
        prompt.split("EXISTING NEIGHBOURING PAGES:\n", 1)[1].split("\n", 1)[0]
    )
    assert [item["targetUrl"] for item in neighbours] == ["https://example.com/sibling"]
    # A neighbour carries a registered pageId, never a result-group id.
    assert [item["pageId"] for item in neighbours] != [page_id]
    assert all(item["language"] == "en" for item in neighbours)


def test_reader_intent_allows_an_empty_neighbour_list(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-alone")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    transport = FakeChatTransport([json.dumps(_intent_payload(snapshot))])

    intent = AuthoringPipeline(project, task, transport=transport).reader_intent()

    prompt = transport.calls[0][-1]["content"]
    assert "EXISTING NEIGHBOURING PAGES:\n[]" in prompt
    assert intent["question"]


def test_reader_intent_old_shape_without_groups_still_works(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-legacy")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    transport = FakeChatTransport([json.dumps(_intent_payload(snapshot))])

    intent = AuthoringPipeline(project, task, transport=transport).reader_intent()

    assert "groups" not in intent
    assert intent["examples"][0]["decision"] == "include"
    assert len(intent["rowNumbers"]) == len(snapshot["rows"])


def test_reader_intent_rejects_a_member_shared_between_groups(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-duplicate")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)

    _reject(
        project,
        task,
        snapshot,
        [_group(members=[1, 2]), _group(representative=2, members=[2, 3])],
    )


def test_reader_intent_rejects_a_foreign_member_number(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-foreign")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    foreign = len(snapshot["rows"]) + 7

    _reject(
        project, task, snapshot, [_group(representative=foreign, members=[1, foreign])]
    )


def test_reader_intent_rejects_a_representative_outside_its_members(project) -> None:
    page_id = _page_with_candidates(
        project, "https://example.com/intent-representative"
    )
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)

    _reject(project, task, snapshot, [_group(representative=2, members=[1])])


def test_reader_intent_rejects_blank_conditions_and_entities(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-blank")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)

    _reject(project, task, snapshot, [_group(conditions=["  "])])


def test_reader_intent_rejects_a_group_without_entity(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/intent-entity")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)

    _reject(project, task, snapshot, [_group(entity="")])
