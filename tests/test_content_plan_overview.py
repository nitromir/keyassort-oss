"""One comparative plan after reading the corpus as a whole or by pages."""

import json

import pytest

from keyassort.content import ContentService
from keyassort.content_authoring import AuthoringError, AuthoringPipeline, _digest
from keyassort.content_llm import FakeChatTransport, LLMProfile
from test_content_authoring import _capture, _outline, _reading
from test_content_tasks import _page_with_candidates


def _profile(*, window: int = 120_000, output: int = 8192) -> LLMProfile:
    return LLMProfile(
        base_url="https://llm.example/v1",
        model="fake",
        secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=output,
        context_window_tokens=window,
    )


def _overview(sources: list[str], quote: str = "Fake retained body") -> dict:
    answer = json.loads(_reading(quote))
    return {"sources": [{"sourceVersionId": sid, **answer} for sid in sources]}


def _stages(transport: FakeChatTransport) -> list[str]:
    return [call[-1]["content"].split("\n", 1)[0] for call in transport.calls]


def test_overview_returns_the_plan_and_no_second_outline_is_paid(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/plan-from-overview")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    response = _overview(pipeline.source_ids)
    response["plan"] = plan
    transport = FakeChatTransport([json.dumps(response)])
    transport.profile = _profile()
    pipeline.transport = transport

    pipeline.read_all()
    result = pipeline.outline()

    assert _stages(transport) == ["Stage: reading_overview"]
    assert result["h1"] == plan["h1"]
    assert pipeline.state["outlinePlan"]["source"] == "overview"
    # The snapshot adds its own identity fields; the decision is what matches.
    assert [
        (item["rowId"], item["disposition"])
        for item in pipeline.state["map"]["queries"]
    ] == [(item["rowId"], item["disposition"]) for item in plan["queries"]]
    prompt = transport.calls[0][-1]["content"]
    assert "PARAGRAPH" not in prompt.split("Stage:")[0]
    assert all(sid in prompt for sid in pipeline.source_ids)
    # One index travels with the unchanged text
    assert '"paragraphs"' in prompt


def test_incomplete_overview_plan_costs_one_comparative_outline(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/plan-comparative")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    broken = json.loads(json.dumps(plan))
    broken["sections"][0]["keys"] = ["a phrase that no row contains"]
    answer = json.loads(_reading())
    answer["entities"] = ["Setmore"]
    answer["conditions"] = ["free plan"]
    answer["divergences"] = ["a review reports another limit"]
    overview = {"sources": [{"sourceVersionId": sid, **answer} for sid in []]}
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    overview["sources"] = [
        {"sourceVersionId": sid, **answer} for sid in pipeline.source_ids
    ]
    overview["plan"] = broken
    transport = FakeChatTransport([json.dumps(overview), json.dumps(plan)])
    transport.profile = _profile()
    pipeline.transport = transport

    pipeline.read_all()
    result = pipeline.outline()

    assert _stages(transport) == ["Stage: reading_overview", "Stage: outline"]
    assert pipeline.state["overviewPlanRejected"]
    assert pipeline.state["outlinePlan"]["source"] == "model"
    assert result["h1"] == plan["h1"]
    comparative = transport.calls[1][-1]["content"]
    assert "SOURCE MAPS" in comparative
    assert "a review reports another limit" in comparative
    maps = pipeline.state["sourceMaps"]
    assert all(item["conditions"] == ["free plan"] for item in maps.values())


def test_five_pages_are_read_separately_then_one_comparative_plan(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/plan-five-pages")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    bodies = {}
    answers = []
    for index, source_id in enumerate(pipeline.source_ids, start=1):
        body = (
            f"# Page {index}\n\n"
            + (f"Paragraph {index} filler sentence that exists only in this body. ")
            * 40
        )
        bodies[source_id] = body
        answer = json.loads(_reading(f"Page {index}"))
        answer["map"] = {
            "role": f"source {index}",
            "entities": [f"Product {index}"],
            "conditions": [f"condition {index}"],
            "divergences": [],
            "gaps": [f"gap {index}"],
        }
        answers.append(json.dumps(answer))
    transport = FakeChatTransport(answers + [json.dumps(plan)])
    transport.profile = _profile(window=6000, output=4000)
    pipeline.transport = transport
    for source_id, body in bodies.items():
        (pipeline.sources.root / source_id / "clean.md").write_bytes(
            body.encode("utf-8")
        )

    pipeline.read_all()
    pipeline.outline()

    stages = _stages(transport)
    assert stages.count("Stage: reading") == len(pipeline.source_ids)
    assert stages.count("Stage: outline") == 1
    assert "Stage: reading_overview" not in stages
    comparative = transport.calls[-1][-1]["content"]
    assert "SOURCE MAPS" in comparative
    for index in range(1, len(pipeline.source_ids) + 1):
        assert f"Product {index}" in comparative
    maps = pipeline.state["sourceMaps"]
    assert len(maps) == len(pipeline.source_ids)
    for index, source_id in enumerate(pipeline.source_ids, start=1):
        assert maps[source_id]["describedRole"] == f"source {index}"
        assert maps[source_id]["entities"] == [f"Product {index}"]


def test_an_invalid_plan_stops_before_any_disposition_or_selection(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/plan-invalid")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    plan.pop("writeOrder")
    transport = FakeChatTransport([_reading()] * 5 + [json.dumps(plan)])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = {"question": "Which plan is free?"}

    pipeline.read_all()
    with pytest.raises(AuthoringError, match="write order"):
        pipeline.outline()

    stages = _stages(transport)
    assert "Stage: dispose" not in stages
    assert "Stage: select_evidence" not in stages
    assert not pipeline.state.get("map")


def test_long_page_ranges_restore_every_character(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/plan-ranges")
    task = _capture(project, page_id, "brief")

    class Sized(FakeChatTransport):
        def count_input_tokens(self, messages, *, max_output_tokens):
            content = messages[-1]["content"]
            tail = content.split("SOURCE BODY START OFFSET: ", 1)[1]
            offset, text = tail.split("\n\n", 1)
            return 40 + len(offset) + len(text)

    transport = Sized([])
    transport.profile = _profile(window=1500, output=1200)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    body = (
        "# Прайс\r\n\r\n"
        + "Тариф Start Free — $0 за пользователя. 😀\r\n"
        + "\r\n## Ограничения\r\n"
        + ("Строка без заголовка и с юникодом: ünïcödé 😀. " * 30)
        + "\r\n\r\n## Итог\r\n"
        + ("Финальный абзац, который тоже обязан попасть в диапазоны. " * 20)
    )
    chunks = pipeline._measured_reading_chunks(body, pipeline.source_ids[0])

    assert len(chunks) > 1
    assert "".join(item["text"] for item in chunks) == body
    cursor = 0
    for index, item in enumerate(chunks):
        assert item["index"] == index and item["start"] == cursor
        assert item["end"] == item["start"] + len(item["text"])
        assert body[item["start"] : item["end"]] == item["text"]
        assert item["sha256"] == _digest(item["text"])
        cursor = item["end"]
    assert cursor == len(body)
