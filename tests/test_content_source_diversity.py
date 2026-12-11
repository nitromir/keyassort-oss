"""text-quality 3.3: comparison на вендорском корпусе — limitation, не блок."""

from __future__ import annotations

from keyassort.content_authoring import AuthoringPipeline
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import _capture, _page_with_candidates, _reading


def _pipeline(project, roles):
    page_id = _page_with_candidates(project, "https://example.com/diversity")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(
        project, task, transport=FakeChatTransport([_reading()] * 5)
    )
    pipeline.read_all()
    pipeline.state["sourceMaps"] = {
        source_id: {"role": role}
        for source_id, role in zip(pipeline.source_ids, roles)
    }
    return pipeline


def _comparison_payload(fallback=False):
    return {
        "pageType": {
            "site": "saas",
            "page": "comparison",
            "fallback": fallback,
            "intents": {"comparison": 0.7, "informational": 0.3},
        },
        "limitations": [],
    }


def test_a_vendor_only_comparison_corpus_is_recorded(project) -> None:
    pipeline = _pipeline(project, ["vendor"] * 5)
    payload = _comparison_payload()
    pipeline._note_source_diversity(payload)
    limits = [item for item in payload["limitations"] if item["kind"] == "source-diversity"]
    assert limits and limits[0]["reason"] == "comparison intent with vendor-only corpus"
    assert pipeline.state["runMetrics"]["planFixes"]["sourceDiversity"] == 1


def test_an_independent_source_clears_the_limitation(project) -> None:
    pipeline = _pipeline(project, ["vendor", "vendor", "independent"])
    payload = _comparison_payload()
    pipeline._note_source_diversity(payload)
    assert payload["limitations"] == []


def test_a_non_comparison_page_records_nothing(project) -> None:
    pipeline = _pipeline(project, ["vendor"] * 5)
    payload = _comparison_payload()
    payload["pageType"]["intents"] = {"informational": 0.8, "comparison": 0.2}
    pipeline._note_source_diversity(payload)
    assert payload["limitations"] == []


def test_a_fallback_classification_records_nothing(project) -> None:
    pipeline = _pipeline(project, ["vendor"] * 5)
    payload = _comparison_payload(fallback=True)
    pipeline._note_source_diversity(payload)
    assert payload["limitations"] == []
