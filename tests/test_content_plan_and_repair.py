"""A bad overview plan keeps its reading; two repairs share accepted text."""

import json

import pytest

from keyassort.content import ContentService
from keyassort.content_authoring import (
    AuthoringPipeline,
    AuthoringResponseError,
)
from keyassort.content_authoring_common import _drop_source_bodies
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import _capture, _outline, _reading
from test_content_plan_overview import _overview, _profile, _stages
from test_content_tasks import _page_with_candidates


@pytest.mark.parametrize("bad", [[], "a plan", 17])
def test_an_unusable_overview_plan_keeps_the_paid_reading(project, bad) -> None:
    page_id = _page_with_candidates(project, f"https://example.com/plan-shape-{bad is None}")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    response = _overview(pipeline.source_ids)
    response["plan"] = bad
    transport = FakeChatTransport([json.dumps(response), json.dumps(plan)])
    transport.profile = _profile()
    pipeline.transport = transport

    pipeline.read_all()
    # The reading answer was paid for and stays on disk before the plan shape
    # is judged, so the next stage reads from the checkpoint instead of again.
    saved = journal = None
    journal = pipeline.state
    saved = journal.get("checkpoints") or {}
    assert saved and all((saved[sid] or {}).get("complete") for sid in pipeline.source_ids)
    assert journal["overviewPlanRejected"]
    assert journal.get("overviewPlan") is None
    assert _stages(transport) == ["Stage: reading_overview"]


def test_a_second_unusable_plan_stops_before_any_assignment(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/plan-shape-twice")
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    ContentService(project).latest_snapshot(page_id)
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    response = _overview(pipeline.source_ids)
    response["plan"] = []
    transport = FakeChatTransport([json.dumps(response), json.dumps({"h1": ""})])
    transport.profile = _profile()
    pipeline.transport = transport
    pipeline.read_all()
    with pytest.raises(Exception):
        pipeline.outline()
    stages = _stages(transport)
    assert stages.count("Stage: outline") == 1
    assert not any(stage.startswith("Stage: dispose") for stage in stages)
    assert not any(stage.startswith("Stage: select_evidence") for stage in stages)


def _repair_setup(project, page_id: str):
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"} for sid in ("s4", "s8")
    ]
    outline["writeOrder"] = ["s4", "s8"]
    return task, snapshot, outline


def test_an_accepted_repair_is_visible_to_the_next_repair_after_restart(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/repair-restart")
    task, _snapshot, outline = _repair_setup(project, page_id)
    first = AuthoringPipeline(
        project, task, transport=FakeChatTransport([json.dumps({"text": "Accepted fixed s4 body."})])
    )
    first.state["outline"] = outline
    first.state["sections"] = {
        "s4": {"text": "Old s4 body.", "bindingDigest": "x"},
        "s8": {"text": "Old s8 body.", "bindingDigest": "x"},
    }
    first._save()
    first._repair_draft({"s4": ["fix the limit"]}, ["artifact"])
    # A stop between accepting the repair and writing the records leaves the
    # accepted text only in the pending repairs.
    stopped = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    stopped.state["sections"]["s4"] = {"text": "Old s4 body.", "bindingDigest": "x"}
    stopped.state["sections"]["s8"] = {"text": "Old s8 body.", "bindingDigest": "x"}
    stopped.state["draft"] = "# Old\n\nOld s4 body.\n\nOld s8 body.\n"
    stopped._save()

    transport = FakeChatTransport([json.dumps({"text": "New s8 body."})])
    restarted = AuthoringPipeline(project, task, transport=transport)
    restarted._repair_draft({"s8": ["tighten the conclusion"]}, ["artifact"])
    prompt = transport.calls[0][-1]["content"]
    assert "Accepted fixed s4 body." in prompt
    assert "Old s4 body." not in prompt


def _readings() -> list[str]:
    return [_reading() for _ in range(5)]


def test_body_headings_stay_data_inside_their_brief_block(project) -> None:
    """«##» внутри тела — данные блока, а не рубрики брифа: блок тел
    вырезается целиком, срез ремонта не получает весь бриф (rX-r2g)."""
    page_id = _page_with_candidates(project, "https://example.com/body-headings")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    pipeline = AuthoringPipeline(
        project, task, transport=FakeChatTransport(_readings() + [_outline(snapshot)])
    )
    pipeline.read_all()
    source_id = pipeline.source_ids[0]
    path = pipeline.sources.root / source_id / "clean.md"
    path.write_text(
        "# Real page title\n\n## Join the sales experts\n\n"
        "Big vendor body with pricing 42.\n",
        encoding="utf-8",
    )
    _map_payload, brief = pipeline.brief()
    # Заголовки тела не стали рубриками брифа.
    assert "\n## Join the sales experts" not in brief
    assert "> ## Join the sales experts" in brief
    # Блок тел вырезается из ремонта целиком, вместе с телом.
    stripped = _drop_source_bodies(brief)
    assert "Join the sales experts" not in stripped
    assert "Big vendor body with pricing 42." not in stripped
    # Срез секции не решает, что встретил ручную рубрику, и не тащит весь бриф.
    heading = (pipeline.state.get("outline") or {})["sections"][0]["heading"]
    assert "Big vendor body with pricing 42." not in pipeline._brief_slice(
        heading, stripped
    )


def test_repair_prompt_drops_the_source_bodies_block(project) -> None:
    """Правке хватает цитат находок: блок тел объёмом SOURCE_FEED_CHARS
    переполняет окно ремонта (rX-r2f: input=104449)."""
    page_id = _page_with_candidates(project, "https://example.com/repair-bodies")
    task, _snapshot, outline = _repair_setup(project, page_id)
    transport = FakeChatTransport([json.dumps({"text": "Fixed s4 body."})])
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["outline"] = outline
    pipeline.state["sections"] = {
        "s4": {"text": "Old s4 body.", "bindingDigest": "x"},
        "s8": {"text": "Old s8 body.", "bindingDigest": "x"},
    }
    pipeline.state["briefText"] = (
        "## Page identity\n\n- Page: pricing\n\n"
        "## Source bodies\n\n### Body title\n\n"
        "- URL: https://example.com/x\n\nVendor body quote 42.\n\n"
        "## Sections\n\n### Heading s4\n\n- Manual requirement\n"
    )
    pipeline._save()
    pipeline._repair_draft({"s4": ["fix the limit"]}, ["artifact"])
    prompt = transport.calls[0][-1]["content"]
    assert "Vendor body quote 42." not in prompt
    assert "Manual requirement" in prompt
    # rX-r2k: директива против «ложных отрицаний» доходит до ремонта.
    assert "replace the denial with the fact that" in prompt


def test_repair_with_full_bodies_fits_the_model_window(project) -> None:
    """rX-r2f: срез ремонта с телами упирался в окно и гвард убивал правку
    (input=104449); без тел вызов проходит под профилем."""
    page_id = _page_with_candidates(project, "https://example.com/repair-window")
    task, _snapshot, outline = _repair_setup(project, page_id)
    transport = FakeChatTransport([json.dumps({"text": "Fixed s4 body."})])
    transport.profile = _profile(window=20000)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["outline"] = outline
    pipeline.state["sections"] = {
        "s4": {"text": "Old s4 body.", "bindingDigest": "x"},
        "s8": {"text": "Old s8 body.", "bindingDigest": "x"},
    }
    pipeline.state["briefText"] = (
        "## Source bodies\n\n### Body title\n\n"
        + "Vendor body quote. " * 3000
        + "\n\n## Sections\n\n### Heading s4\n\n- Manual requirement\n"
    )
    pipeline._save()
    pipeline._repair_draft({"s4": ["fix the limit"]}, ["artifact"])
    assert _stages(transport) == ["Stage: section_repair"]

def test_one_unchanged_repair_does_not_block_the_other_sections(project) -> None:
    """Отказ одной секции не срывает принятые правки остальных."""
    from keyassort.content_authoring import AuthoringBlocked

    page_id = _page_with_candidates(project, "https://example.com/repair-partial")
    task, _snapshot, outline = _repair_setup(project, page_id)
    pipeline = AuthoringPipeline(
        project,
        task,
        transport=FakeChatTransport([
            json.dumps({"text": "Fixed s4 body."}),
            json.dumps({"text": "Old s8 body."}),  # модель вернула то же тело
        ]),
    )
    pipeline.state["outline"] = outline
    pipeline.state["sections"] = {
        "s4": {"text": "Old s4 body.", "bindingDigest": "x"},
        "s8": {"text": "Old s8 body.", "bindingDigest": "x"},
    }
    pipeline._save()
    pipeline._repair_draft({"s4": ["fix the limit"], "s8": ["tighten"]}, ["artifact"])
    assert pipeline.state["sections"]["s4"]["text"] == "Fixed s4 body."
    assert pipeline.state["sections"]["s8"]["text"] == "Old s8 body."
    assert pipeline.state["repairAttempt"]["sectionIds"] == ["s4"]
    assert pipeline.state["repairAttempt"]["failed"] == {
        "s8": "section s8 repair is empty or unchanged"
    }

    # Ни одной принятой правки: раунд честно отказывает, как и раньше.
    stubborn = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    stubborn.state["outline"] = outline
    stubborn.state["sections"] = dict(pipeline.state["sections"])
    stubborn.transport = FakeChatTransport([json.dumps({"text": "Old s8 body."})])
    with pytest.raises(AuthoringBlocked, match="s8 repair is empty or unchanged"):
        stubborn._repair_draft({"s8": ["tighten"]}, ["artifact"])
    assert "sectionIds" not in stubborn.state["repairAttempt"]

def _finding_pipeline(project, page_id: str) -> tuple[AuthoringPipeline, list[dict]]:
    task, _snapshot, outline = _repair_setup(project, page_id)
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.state["outline"] = outline
    records = {"s4": {"text": "The free plan allows unlimited appointments."}}
    return pipeline, records


def test_a_finding_must_quote_the_reviewed_section(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/repair-finding")
    pipeline, records = _finding_pipeline(project, page_id)
    sections = [{"sectionId": "s4", "evidenceIds": ["e1"]}]
    # A locator hint that missed keeps the finding but loses the sentence
    # (see test_a_finding_quote_that_cannot_be_located_keeps_the_finding).
    pipeline._check_finding_scope(
        {"sectionId": "s4", "problem": "limit", "sentence": "not in the body"},
        sections, records, "s4",
    )
    # The real sentence of that section is accepted.
    pipeline._check_finding_scope(
        {"sectionId": "s4", "problem": "limit",
         "sentence": "The free plan allows unlimited appointments.",
         "evidenceIds": ["e1"]},
        sections, records, "s4",
    )


def test_a_finding_cannot_cite_evidence_of_another_section(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/repair-evidence")
    pipeline, records = _finding_pipeline(project, page_id)
    sections = [{"sectionId": "s4", "evidenceIds": ["e1"]},
                {"sectionId": "s8", "evidenceIds": ["e2"]}]
    with pytest.raises(AuthoringResponseError, match="outside this section"):
        pipeline._check_finding_scope(
            {"sectionId": "s4", "problem": "limit", "evidenceIds": ["e2"]},
            sections, records, "s4",
        )