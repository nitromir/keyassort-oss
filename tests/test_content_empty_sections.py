"""text-quality 3.1: секция без улик не пишется, длина идёт от фактажа."""

from __future__ import annotations

import pytest

from keyassort.content_authoring import AuthoringBlocked, AuthoringPipeline
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import (
    _capture,
    _page_with_candidates,
    _reading,
)


def _pipeline(project):
    page_id = _page_with_candidates(project, "https://example.com/empty-sections")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(
        project, task, transport=FakeChatTransport([_reading()] * 5)
    )
    pipeline.read_all()
    return pipeline


def _payload(sections):
    return {
        "sections": sections,
        "evidenceSelections": [
            {"sectionId": item["sectionId"], "evidenceIds": item["evidenceIds"]}
            for item in sections
        ],
        "writeOrder": [item["sectionId"] for item in sections],
        "queries": [
            {"rowId": 1, "disposition": f"section:{item['sectionId']}"}
            for item in sections
        ],
        "limitations": [],
    }


def test_a_section_without_evidence_is_cut_with_its_reason(project) -> None:
    pipeline = _pipeline(project)
    payload = _payload(
        [
            {"sectionId": "s1", "evidenceIds": ["e1"], "targetWords": 600},
            {"sectionId": "s2", "evidenceIds": [], "targetWords": 600},
        ]
    )
    pipeline._drop_empty_sections(payload)
    assert [item["sectionId"] for item in payload["sections"]] == ["s1"]
    assert payload["writeOrder"] == ["s1"]
    assert payload["queries"][1]["disposition"] == "excluded"
    assert payload["queries"][1]["reason"] == "no confirmed evidence for the section"
    limits = [item for item in payload["limitations"] if item["kind"] == "empty-section"]
    assert limits and limits[0]["sections"] == ["s2"]
    assert pipeline.state["runMetrics"]["planFixes"]["emptySections"] == 1


def test_the_section_length_follows_the_evidence(project) -> None:
    pipeline = _pipeline(project)
    payload = _payload(
        [{"sectionId": "s1", "evidenceIds": ["e1", "e2"], "targetWords": 900}]
    )
    pipeline._drop_empty_sections(payload)
    # Две улики — не больше 300 слов, сколько бы ни просил план.
    assert payload["sections"][0]["targetWords"] == 300


def test_a_plan_without_any_evidence_is_refused(project) -> None:
    pipeline = _pipeline(project)
    payload = _payload([{"sectionId": "s1", "evidenceIds": [], "targetWords": 300}])
    with pytest.raises(AuthoringBlocked, match="no evidence for any section"):
        pipeline._drop_empty_sections(payload)
