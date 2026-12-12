"""Разделы 6 и 7 ревью: контекст автора, ключи проверок, смена версии.

Синтетика: без сети, без реальной базы, без Jina/LLM. Транспорт — FakeChatTransport.
"""

from __future__ import annotations

import json
import re

import pytest

from keyassort.content import ContentService
from keyassort.content_artifacts import ArtifactService
from keyassort.content_authoring_common import VERSION_DERIVED_DEFAULTS
from keyassort.content_authoring import (
    STAGE_VERSIONS,
    AuthoringBlocked,
    AuthoringPipeline,
    AuthoringVersionMismatch,
)
from keyassort.content_llm import ChatResult, FakeChatTransport, LLMProfile
from keyassort.content_review import _density_overload, _keyword_density, _leak_findings
from test_content_authoring import (
    _capture,
    _grouped,
    _intent_response,
    _outline,
    _reading,
    _section_body,
    _selection,
)
from test_content_tasks import _page_with_candidates

PUBLICATION = [f"s{number}" for number in range(1, 9)]
WRITE_ORDER = ["s2", "s4", "s5", "s6", "s7", "s3", "s8", "s1"]
PASSED = json.dumps({"result": "passed", "note": "checked", "issues": []})
BLOCKED = json.dumps(
    {
        "result": "blocked",
        "note": "checked",
        "issues": [{"sectionId": "s4", "problem": "fix"}],
    }
)


def _eight_sections(snapshot: dict) -> tuple[dict, dict[str, str]]:
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"}
        for sid in PUBLICATION
    ]
    outline["writeOrder"] = list(WRITE_ORDER)
    key = template["keys"][0]
    bodies = {
        sid: (
            f"{key} answers the reader's distinct question in {sid}. "
            f"The section {sid} explains its evidence without inventing product claims. "
            f"Its closing sentence remains specific to {sid}."
        )
        for sid in PUBLICATION
    }
    return outline, bodies


def _auto_fixture(project, url: str):
    page_id = _page_with_candidates(project, url)
    task = _capture(project, page_id, "draft")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline, bodies = _eight_sections(snapshot)
    prefix = (
        [_intent_response(snapshot)]
        + [_reading()] * 5
        + [json.dumps(outline), _grouped(snapshot, outline["queries"])]
        + [_selection(sid) for sid in PUBLICATION]
        + [json.dumps({"text": bodies[sid]}) for sid in WRITE_ORDER]
    )
    return page_id, task, outline, bodies, prefix


def _stage(transport: FakeChatTransport, stage: str) -> list[str]:
    return [
        call[-1]["content"]
        for call in transport.calls
        if call[-1]["content"].startswith(f"Stage: {stage}\n")
    ]


def _counts(prompts: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for prompt in prompts:
        marker = "SECTION ID: "
        start = prompt.index(marker) + len(marker)
        sid = prompt[start : prompt.index("\n", start)]
        counts[sid] = counts.get(sid, 0) + 1
    return counts


# --- 6.1 согласованный срез брифа -------------------------------------------


def _brief_text() -> str:
    return "\n".join(
        [
            "# H1",
            "",
            "## Page identity",
            "",
            "- Target URL: https://example.com/a",
            "",
            "## Answer-first and style rules",
            "",
            "- Never invent prices, first-hand experience, authors, photos or product claims.",
            "",
            "## Selected sources",
            "",
            "### src-1",
            "",
            "- URL: https://one.example/x",
            "",
            "## Sections",
            "",
            "### Heading s1",
            "",
            "- Section id: s1",
            "- Keys: alpha",
            "",
            "### Heading s2",
            "",
            "- Section id: s2",
            "- Keys: beta",
            "",
            "## Product boundaries",
            "",
            "- Excluded: payroll",
            "",
            "## Open questions",
            "",
            "- None recorded.",
        ]
    )


def test_brief_slice_keeps_globals_and_only_the_current_section(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/brief-slice")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    brief = _brief_text()

    sliced = pipeline._brief_slice("Heading s1", brief)
    assert "Never invent prices, first-hand experience" in sliced
    assert "## Product boundaries" in sliced
    assert "https://example.com/a" in sliced
    assert "### Heading s1" in sliced
    assert "- Section id: s1" in sliced
    assert "### Heading s2" not in sliced
    assert "## Selected sources" not in sliced

    # Неясная область — полный бриф, а не догадка.
    assert pipeline._brief_slice("Heading s9", brief) == brief
    manual = brief.replace(
        "## Open questions", "## Client requirement\n\n- keep X\n\n## Open questions"
    )
    assert pipeline._brief_slice("Heading s1", manual) == manual
    assert "Client requirement" in pipeline._brief_slice("Heading s1", manual)


def test_section_prompt_carries_the_slice_not_the_whole_brief(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/section-slice")
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    template = outline["sections"][0]
    outline["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"}
        for sid in ("s1", "s2")
    ]
    outline["writeOrder"] = ["s1", "s2"]
    bodies = {
        sid: (
            f"{template['keys'][0]} answers the reader's distinct question in {sid}. "
            f"The section {sid} explains its evidence without inventing product claims."
        )
        for sid in ("s1", "s2")
    }
    responses = (
        [_reading()] * 5
        + [json.dumps(outline)]
        + [json.dumps({"text": bodies[sid]}) for sid in ("s1", "s2")]
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.read_all()
    pipeline.sections()
    prompts = _stage(transport, "section")
    assert len(prompts) == 2
    for sid, prompt in zip(("s1", "s2"), prompts):
        assert f"- Section id: {sid}" in prompt
        other = "s2" if sid == "s1" else "s1"
        assert f"- Section id: {other}" not in prompt
        assert "Never invent prices" in prompt


def test_measured_block_when_required_bodies_do_not_fit(project) -> None:
    """Сначала убираются дубли фактуры, затем возвращается измеренный размер."""

    class Sizing(FakeChatTransport):
        def count_input_tokens(self, messages, *, max_output_tokens):
            text = messages[-1]["content"]
            too_big = "Reopened source fragments" in text or "FORCE_OVERFLOW" in text
            return 40000 if too_big else 100

    page_id = _page_with_candidates(project, "https://example.com/section-overflow")
    task = _capture(project, page_id, "draft")
    transport = Sizing([])
    transport.profile = LLMProfile(
        base_url="https://llm.example/v1",
        model="model-1",
        secret_ref="env:TEST_LLM_KEY",
        max_output_tokens=900,
        context_window_tokens=8000,
    )
    pipeline = AuthoringPipeline(project, task, transport=transport)
    prompt = "Requirements. FORCE_OVERFLOW"
    instruction = "Write the body."
    with pytest.raises(AuthoringBlocked, match="input=40000"):
        pipeline._bounded_section_text(
            "section", instruction, lambda with_fragments: prompt, output=900
        )
    # Без дублей фактуры запрос помещается целиком.
    reduced = pipeline._bounded_section_text(
        "section",
        instruction,
        lambda with_fragments: prompt if with_fragments else "Requirements.",
        output=900,
    )
    assert reduced == "Requirements."


def test_second_repair_sees_the_first_accepted_repair(project) -> None:
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/repair-visibility"
    )
    repaired = {
        "s4": bodies["s4"] + " The pricing detail is now attributed to its source.",
        "s5": bodies["s5"] + " The comparison now names both plans.",
    }
    editor = json.dumps(
        {
            "result": "blocked",
            "note": "reviewed",
            "issues": [
                {"sectionId": "s4", "problem": "attribute the price"},
                {"sectionId": "s5", "problem": "name both plans"},
            ],
        }
    )
    responses = (
        prefix
        + [PASSED] * len(PUBLICATION)
        + [editor]
        + [json.dumps({"text": repaired["s4"]}), json.dumps({"text": repaired["s5"]})]
        + [PASSED] * 4
        + [PASSED]
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    repairs = _stage(transport, "section_repair")
    assert len(repairs) == 2
    assert repaired["s4"] in repairs[1]
    assert repaired["s5"] not in repairs[0]
    assert result["checks"]["result"] == "passed"
    assert pipeline.state["sections"]["s4"]["text"] == repaired["s4"]
    assert pipeline.state["sections"]["s5"]["text"] == repaired["s5"]
    assert repaired["s4"] in pipeline.state["draft"]


# --- 6.2 два ключа и зависимости --------------------------------------------


def test_fact_key_is_local_and_unchanged_sections_are_not_rechecked(project) -> None:
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/fact-key-split"
    )
    repaired = bodies["s4"] + " The plan limitation is now attributed to its source."
    blocked = json.dumps(
        {
            "result": "blocked",
            "note": "checked",
            "issues": [
                {"sectionId": "s4", "problem": "Attribute the plan limitation."}
            ],
        }
    )
    responses = (
        prefix
        + [blocked if sid == "s4" else PASSED for sid in PUBLICATION]
        + [json.dumps({"text": repaired})]
        + [PASSED] * 2
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    facts = _stage(transport, "fact_check")
    counts = _counts(facts)
    # Первый проход проверяет всю статью; второй получает только новое тело:
    # принятый фактчек неизменённого раздела переиспользован.
    assert counts["s4"] == 2
    for sid in PUBLICATION:
        if sid != "s4":
            assert counts[sid] == 1, sid
    assert len(facts) == 9
    prompts = [prompt for prompt in facts if "SECTION ID: s2\n" in prompt]
    assert repaired not in prompts[0]
    assert not any("DEPENDENT SECTIONS" in prompt for prompt in facts)


def test_editor_needs_a_complete_fact_sweep(project) -> None:
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/editor-gate"
    )
    unaddressed = json.dumps(
        {"result": "blocked", "note": "checked", "issues": ["unaddressed problem"]}
    )
    # Адресованное замечание в s5 не закрывает работу: s6..s8 проверены тоже.
    responses = prefix + [PASSED] * 4 + [unaddressed] + [PASSED] * (len(PUBLICATION) - 5)
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "blocked"
    assert _stage(transport, "editor_review") == []
    assert _stage(transport, "section_repair") == []
    # Строковое замечание сохраняется для совместимости.
    assert "unaddressed problem" in result["checks"]["issues"]
    assert result["checks"]["repairable"] is False


def test_local_block_keeps_obtained_results_and_reviews_the_rest(project) -> None:
    """Локальный отказ не закрывает работу: остаток статьи проверен в том же проходе."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/local-block"
    )
    s2_blocked = json.dumps(
        {
            "result": "blocked",
            "note": "checked",
            "issues": [{"sectionId": "s2", "problem": "unsupported claim"}],
        }
    )
    repaired = bodies["s2"] + " The claim now cites its source."
    responses = (
        prefix
        + [PASSED, s2_blocked]
        + [PASSED] * (len(PUBLICATION) - 2)
        + [json.dumps({"text": repaired})]
        + [PASSED] * 2
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    facts = _stage(transport, "fact_check")
    counts = _counts(facts)
    assert counts["s2"] == 2
    # Остаток статьи проверен в первом проходе, несмотря на отказ s2, и
    # переиспользован во втором: повторно спрашивают только новое тело s2.
    assert counts["s5"] == 1
    assert counts["s1"] == 1
    order = [_counts([prompt]) for prompt in facts]
    assert order[: len(PUBLICATION)] == [{sid: 1} for sid in PUBLICATION]
    assert order[len(PUBLICATION)] == {"s2": 1}  # новый проход после правки s2
    assert len(facts) == len(PUBLICATION) + 1
    assert result["checks"]["result"] == "passed"


def test_every_finding_is_repaired_within_the_round_budget(project) -> None:
    """Три отказовые секции чинятся за один раунд: ни одна не остаётся без ремонта."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/three-findings"
    )
    faulty = ["s3", "s4", "s5"]

    def verdict(sid: str) -> str:
        if sid not in faulty:
            return PASSED
        return json.dumps(
            {
                "result": "blocked",
                "note": "checked",
                "issues": [{"sectionId": sid, "problem": f"Attribute the {sid} claim."}],
            }
        )

    repaired = {sid: bodies[sid] + " The claim now cites its source." for sid in faulty}
    responses = (
        prefix
        + [verdict(sid) for sid in PUBLICATION]
        + [json.dumps({"text": repaired[sid]}) for sid in faulty]
        + [PASSED] * len(PUBLICATION)
        + [PASSED]
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed", result["checks"].get("issues")
    for sid in faulty:
        assert pipeline.state["sections"][sid]["text"] == repaired[sid]
    assert len(_stage(transport, "section_repair")) == 3
    assert not any("rounds exhausted" in issue for issue in result["checks"]["issues"])


def test_keyword_density_counts_words_against_the_source_median() -> None:
    """Изолированный подсчёт: числа известны заранее, модель не участвует."""
    draft = " ".join(["free"] * 30 + ["software"] * 12 + ["plain"] * 58)
    bodies = ["free " + "filler " * 19, "free " + "filler " * 19]
    stats = _keyword_density(draft, bodies, ["free booking software"])
    assert stats["free"] == {"count": 30, "article": 300.0, "base": 50.0, "ratio": 6.0}
    assert stats["software"] == {"count": 12, "article": 120.0, "base": 0.0, "ratio": None}
    assert "booking" not in stats
    assert set(_density_overload(stats)) == {"free", "software"}


def _spam_word(outline: dict) -> str:
    key = outline["sections"][0]["keys"][0]
    return max(re.findall(r"[a-z]{4,}", key.lower()), key=len)


def test_keyword_density_merges_word_forms_by_script() -> None:
    """Формы слова сливаются усечением окончаний — по письму самого слова."""
    draft = "booking bookings business businesses calendar calendars free"
    bodies = ["booking businesses calendar free word"]
    stats = _keyword_density(draft, bodies, ["bookings business calendar"])
    # bookings/booking -> book; businesses/business -> busin; calendars -> calendar
    assert set(stats) == {"book", "busin", "calendar"}
    assert all(entry["count"] == 2 for entry in stats.values())
    ru = _keyword_density(
        "календаря календари календарь",
        ["календарь"],
        ["календари"],
    )
    assert list(ru) == ["календар"] and ru["календар"]["count"] == 3
    # -ies сводится к -y: множественное не отделяется от исходной формы.
    merged = _keyword_density("agencies agency", ["agency"], ["agencies"])
    assert list(merged) == ["agency"] and merged["agency"]["count"] == 2


def test_density_finding_addresses_the_sections_of_concentration(project) -> None:
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/density-finding"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    word = _spam_word(outline)
    spam = bodies["s3"] + " " + " ".join([word] * 12)
    records = {sid: {"text": spam if sid == "s3" else bodies[sid]} for sid in PUBLICATION}
    draft = "\n\n".join(bodies[sid] for sid in PUBLICATION) + " " + " ".join([word] * 12)
    findings = pipeline._density_findings(draft, outline["sections"], records)
    assert [finding["sectionId"] for finding in findings] == ["s3"]
    assert findings[0]["kind"] == "density" and findings[0]["word"] == word
    assert findings[0]["problem"].startswith('Keyword "' + word + '" is overused')
    density = pipeline.state["runMetrics"]["density"]
    assert density[word]["count"] >= 20 and density[word]["ratio"] is None


def test_keyword_overload_is_repaired_with_synonyms(project) -> None:
    """Тошнота — дефект: чинится синонимами, вердикт остаётся passed."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/density-repair"
    )
    word = _spam_word(outline)
    prefix[-3] = json.dumps({"text": bodies["s3"] + " " + " ".join([word] * 12)})
    repaired = bodies["s3"] + " The claim now cites its source."
    responses = (
        prefix
        + [PASSED] * len(PUBLICATION)
        + [PASSED]
        + [json.dumps({"text": repaired})]
        + [PASSED] * 2
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed", result["checks"].get("issues")
    assert pipeline.state["sections"]["s3"]["text"] == repaired
    repairs = _stage(transport, "section_repair")
    assert len(repairs) == 1
    assert ('Keyword "' + word + '" is overused') in repairs[0]
    assert "Replace repeats with synonyms" in repairs[0]
    assert "one heading per query keep the exact keyword" in repairs[0]
    # Ключи секции печатаются и оберегаются: синоним не сносит покрытие.
    assert "SECTION KEYS" in repairs[0]
    assert "Keep every SECTION KEYS term verbatim" in repairs[0]
    assert pipeline.state["runMetrics"]["density"] == {}


def test_spread_overload_still_addresses_a_section(project) -> None:
    """Слово по одному вхождению на секцию: находка адресована секции максимума."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/density-spread"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    word = _spam_word(outline)
    records = {sid: {"text": bodies[sid]} for sid in PUBLICATION}
    draft = " ".join([word] * 12) + "\n\n" + "\n\n".join(bodies[sid] for sid in PUBLICATION)
    findings = pipeline._density_findings(draft, outline["sections"], records)
    assert [finding["word"] for finding in findings] == [word]
    assert findings[0]["sectionId"] == "s1"
    assert "1 of them sit in this section" in findings[0]["problem"]


def test_a_twice_truncated_verdict_blocks_one_section_not_the_run(project) -> None:
    """Дважды обрезанный вердикт — потеря одной проверки, а не смерть прогона."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/truncated-verdict"
    )
    cut = ChatResult(
        text='{"result":"pas', input_tokens=10, output_tokens=5, total_tokens=15,
        model="fake", finish_reason="length",
    )
    # s3 обрезается дважды: компактный повтор тоже режется — вердикт синтетический.
    responses = (
        prefix
        + [PASSED] * 2
        + [cut, cut]
        + [PASSED] * 5
        + [PASSED]
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "blocked"
    assert any("truncated twice" in issue for issue in result["checks"]["issues"])
    facts = _stage(transport, "fact_check")
    assert len(facts) == 9  # 7 секций + два обрезанных вызова s3
    assert _stage(transport, "section_repair") == []
    # П3: статья и квитанция остались, кэш не отравлен синтетикой.
    assert result["draft"]["artifactVersionId"] in result["checks"]["artifactVersionIds"]
    assert pipeline.state["editorialReviewStages"]


def test_cyrillic_participles_are_not_first_hand_experience(project) -> None:
    """«включая проверки» — причастие, а не первое лицо автора."""
    page_id = _page_with_candidates(project, "https://example.com/cyr-experience")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    assert pipeline._invented("", "Мы сравнили планы, включая проверки календарей.") == []
    assert pipeline._invented("", "Сервис описан без опыта, включая проверяемым путём.") == []
    assert pipeline._invented("", "я протестировал сервис на своих данных")


def test_a_price_from_a_body_outside_the_evidence_registry_passes(project) -> None:
    """text-quality 4.6: факт из тела источника вне реестра цитат — не выдумка."""
    page_id = _page_with_candidates(project, "https://example.com/body-fact")
    task = _capture(project, page_id, "brief")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    body = "The Pro plan is billed at $29 per month per user."
    draft = "The Pro plan costs $29 per month."
    assert pipeline._invented(body, draft) == []
    # Без тела в корпусе та же цена — выдумка: проверка не слепа.
    assert any("invented price" in issue for issue in pipeline._invented("", draft))


def test_density_stays_visible_when_the_preflight_blocks(project) -> None:
    """rX-r3c: пречек-блокировка не прячет плотность с табло и из манифеста."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/density-preflight"
    )
    word = _spam_word(outline)
    spam = " " + " ".join([word] * 12)
    # Пречек блокирует выдуманной ценой: повтор фразы между секциями теперь
    # находка для ремонта, а не блокировщик (rX-r2j).
    prefix[-3] = json.dumps(
        {"text": bodies["s3"] + spam + " The invented plan costs $999 monthly."}
    )
    prefix[-7] = json.dumps({"text": bodies["s4"] + spam})
    transport = FakeChatTransport(prefix)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    # Пречек блокирует, но плотность посчитана ДО него: находки в вердикте,
    # числа на табло, манифест не молчит.
    assert result["checks"]["result"] == "blocked"
    assert result["checks"]["note"] == "deterministic preflight"
    assert result["checks"]["issues"]
    assert result["checks"]["findings"]
    assert result["checks"]["findings"][0]["kind"] == "density"
    assert result["checks"]["findings"][0]["word"] == word
    assert pipeline.state["runMetrics"]["density"]
    assert _stage(transport, "fact_check") == []
    text = (pipeline.root / "run-report.md").read_text(encoding="utf-8")
    assert "Тошнота" in text and word in text


def test_a_repeated_long_sentence_becomes_a_repairable_finding(project) -> None:
    """rX-r2j: повтор фразы между секциями — находка для ремонта, не блок."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/repetition-finding"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    records = {sid: {"text": bodies[sid]} for sid in PUBLICATION}
    duplicate = "This CRM keeps every client conversation in one place."
    records["s3"] = {"text": bodies["s3"] + " " + duplicate}
    records["s4"] = {"text": bodies["s4"] + " " + duplicate}
    findings = pipeline._repetition_findings(outline["sections"], records)
    assert findings
    assert findings[0]["kind"] == "repetition"
    assert findings[0]["sectionId"] == "s4"
    assert "section s3" in findings[0]["problem"]
    # Пречек больше не блокирует повтором: вердикт остаётся ремонтопригодным.
    pipeline.state["sections"] = records
    pipeline.state["outline"] = outline
    pipeline.state["draft"] = "\n\n".join(
        records[sid]["text"] for sid in PUBLICATION
    )
    issues = pipeline._draft_checks(outline)
    assert not any("repeated across sections" in issue for issue in issues)


def test_the_writer_prompt_forbids_source_denials(project) -> None:
    """rX-r2k: «ложные отрицания» — писателю прямо запрещено писать, что
    источник чего-то «не описывает» (контракт, content-authoring-9)."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/no-denials"
    )
    transport = FakeChatTransport(list(prefix) + [PASSED] * 12)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    section_texts = [
        message["content"]
        for call in transport.calls
        if call[-1]["content"].startswith("Stage: section" + chr(10))
        for message in call
    ]
    assert section_texts
    assert any(
        "does not describe, show or spell" in text for text in section_texts
    )


def test_run_report_carries_keyword_density(project) -> None:
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/density-board"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    word = _spam_word(outline)
    spam = bodies["s3"] + " " + " ".join([word] * 12)
    records = {sid: {"text": spam if sid == "s3" else bodies[sid]} for sid in PUBLICATION}
    draft = "\n\n".join(records[sid]["text"] for sid in PUBLICATION)
    assert pipeline._density_findings(draft, outline["sections"], records)
    pipeline._write_run_report()
    report = json.loads((pipeline.root / "run-report.json").read_text(encoding="utf-8"))
    assert report["density"][word]["count"] >= 12
    text = (pipeline.root / "run-report.md").read_text(encoding="utf-8")
    assert "Тошнота" in text and word in text


# --- 6.4 редакционная проверка перед passed ---------------------------------


def test_editorial_finding_keeps_sentence_and_evidence_address(project) -> None:
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/editor-address"
    )
    sentence = "CozyCal assigns appointments to the right master automatically."
    editor = json.dumps(
        {
            "result": "blocked",
            "note": "reviewed",
            "issues": [
                {
                    "sectionId": "s3",
                    "problem": "The product, condition and speaker do not match the evidence.",
                    "sentence": sentence,
                    "evidenceIds": ["e1"],
                }
            ],
        }
    )
    responses = (
        prefix
        + [PASSED] * len(PUBLICATION)
        + [editor]
        + [json.dumps({"text": bodies["s3"]})]  # неизменное тело: правка невозможна
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    checks = result["checks"]
    assert checks["result"] == "blocked"
    assert checks["repairable"] is False
    finding = checks["findings"][0]
    assert finding["sectionId"] == "s3"
    assert finding["sentence"] == sentence
    assert finding["evidenceIds"] == ["e1"]
    assert any(issue.startswith("s3: ") for issue in checks["issues"])
    assert len(_stage(transport, "editor_review")) == 1
    prompt = _stage(transport, "editor_review")[0]
    for criterion in ("product", "tariff", "conditions", "speaker", "date", "sentence"):
        assert criterion in prompt
    assert "Keys" in prompt  # подсказка покрытия, не доказательство


def test_historical_claim_cases_are_judged_on_synthetic_analogs(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/historic-cases")
    task = _capture(project, page_id, "draft")
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline.state["outline"] = {
        "sections": [
            {"sectionId": "s3", "heading": "Plans", "level": 2, "keys": ["plans"]},
            {"sectionId": "s7", "heading": "Assign", "level": 2, "keys": ["assign"]},
        ]
    }
    pipeline.state["map"] = {"queries": [{"rowId": 1, "disposition": "section:s3"}]}

    def issues(body: str) -> list[str]:
        pipeline.state["sections"] = {"s3": {"text": body}, "s7": {"text": body}}
        pipeline.state["draft"] = f"# H\n\n## Plans\n\n{body}\n"
        return pipeline._draft_checks(pipeline.state["outline"])

    # e27: чужой опыт, выданный за собственный.
    experience = issues(
        "We tested dozens of apps before writing this review of Zapier and its plans."
    )
    assert any("first-hand experience" in issue for issue in experience)
    # e61: цена, которой нет ни в одном сохранённом теле.
    price = issues("Square charges $29 per month for the standard plan.")
    assert any("invented price" in issue for issue in price)
    # s7: обещание от имени нашего продукта без собственного факта.
    promise = issues(
        "Our product can assign every booking to the right master automatically in plans."
    )
    assert any("product promise" in issue for issue in promise)
    # e50/e59/e60 и лимит «200 или unlimited» — не выдумка сама по себе:
    # решение принимает адресная редакционная проверка.
    limits = issues(
        "Setmore Free caps bookings at 200 and the paid plans remove this limit."
    )
    assert not any("invented" in issue for issue in limits)


# --- 7 предсказуемая смена версии -------------------------------------------


def _run_draft(project, url: str):
    page_id = _page_with_candidates(project, url)
    task = _capture(project, page_id, "draft")
    snapshot = ContentService(project).latest_snapshot(page_id)
    outline = json.loads(_outline(snapshot))
    body = _section_body(snapshot)
    responses = (
        [_reading()] * 5
        + [json.dumps(outline)]
        + [json.dumps({"text": body})]
        + [PASSED, PASSED]
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport(responses))
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    return page_id, task, pipeline


def _rewrite(pipeline: AuthoringPipeline, **changes) -> dict:
    state = json.loads(pipeline.path.read_text(encoding="utf-8"))
    state.update(changes)
    pipeline.path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return state


def test_version_change_reports_stages_before_any_send(project) -> None:
    page_id, task, pipeline = _run_draft(project, "https://example.com/version-block")
    _rewrite(
        pipeline,
        promptVersion="content-authoring-6",
        stageVersions={**STAGE_VERSIONS, "reading": "reading-0"},
        rowUnits={"r1": {"unit": 1}},
        rowDispositions=[{"rowId": 1, "disposition": "section:s1"}],
        rowDispositionsBinding="old",
        evidenceSelections={"s1": {"evidenceId": "e1"}},
        readerIntent={"question": "old"},
        outlinePlan={"h1": "old"},
        pendingRepairs={"inputDigest": "x", "sections": {"s1": "old"}},
        repairAttempt={"draftDigest": "x"},
        terminalReview={"inputDigest": "x"},
    )
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringVersionMismatch) as info:
        resumed.run()
    assert resumed.transport.calls == []
    report = info.value.report
    assert report["readingCompatible"] is False
    assert report["reusable"] == []
    assert {"reading", "evidence", "ranking", "draft", "review"} <= set(
        report["requiresRecompute"]
    )
    assert "reading" in str(info.value)
    # Отказ не стирает данные: перечень этапов отдаётся до перечитывания.
    assert resumed.state["checkpoints"]


def test_compatible_reading_is_reused_and_derived_state_is_invalidated(project) -> None:
    page_id, task, pipeline = _run_draft(project, "https://example.com/version-reuse")
    edited_brief = (
        "# Test article\n\n## Page identity\n\n- Manual client requirement: keep X\n"
    )
    ArtifactService(project).register(
        page_id, "brief", "brief.md", edited_brief, task_id=task["taskId"]
    )
    _rewrite(
        pipeline,
        promptVersion="content-authoring-6",
        stageVersions=dict(STAGE_VERSIONS),
        rowUnits={"r1": {"unit": 1}},
        rowDispositions=[{"rowId": 1, "disposition": "section:s1"}],
        rowDispositionsBinding="old",
        evidenceSelections={"s1": {"evidenceId": "e1"}},
        readerIntent={"question": "old"},
        outlinePlan={"h1": "old"},
        pendingRepairs={"inputDigest": "x", "sections": {"s1": "old"}},
        repairAttempt={"draftDigest": "x"},
        terminalReview={"inputDigest": "x"},
        selfCheck={"result": "passed"},
    )
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringVersionMismatch) as info:
        resumed._ensure_version_compatibility()
    report = info.value.report
    assert report["readingCompatible"] is True
    assert report["reusable"] == ["reading"]
    assert report["requiresRecompute"] == ["ranking", "draft", "review"]
    assert resumed.transport.calls == []
    assert resumed.state["checkpoints"]  # до одобрения ничего не стёрто

    approved = AuthoringPipeline(
        project,
        {**task, "plan": {**task["plan"], "versionApproval": report["digest"]}},
        transport=FakeChatTransport([]),
    )
    done = approved._ensure_version_compatibility()
    assert done["approved"] is True
    assert approved.transport.calls == []
    assert approved.state["checkpoints"]  # чтение переиспользовано
    for key, empty in (
        ("rowUnits", {}),
        ("rowDispositions", []),
        ("rowDispositionsBinding", None),
        ("evidenceSelections", {}),
        ("readerIntent", None),
        ("outlinePlan", None),
        ("pendingRepairs", None),
        ("repairAttempt", None),
        ("terminalReview", None),
        ("selfCheck", None),
        ("sections", {}),
        ("draft", None),
    ):
        assert approved.state[key] == empty, key
    # Ручная правка брифа и зарегистрированные версии сохраняются.
    assert approved._registered_brief_view()["text"] == edited_brief


def test_version_reset_gives_each_pipeline_its_own_derived_state(project) -> None:
    page_id, task, pipeline = _run_draft(project, "https://example.com/version-own-state")
    _rewrite(pipeline, promptVersion="content-authoring-6")
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringVersionMismatch) as info:
        resumed._ensure_version_compatibility()
    approved = AuthoringPipeline(
        project,
        {**task, "plan": {**task["plan"], "versionApproval": info.value.report["digest"]}},
        transport=FakeChatTransport([]),
    )
    approved._ensure_version_compatibility()
    # Кэш выборок пишет в state["evidenceSelections"] на месте: константа модуля
    # не должна копить выборки чужих задач и отдавать их следующим сбросам.
    approved.state["evidenceSelections"]["s1"] = {"inputDigest": "x"}
    assert VERSION_DERIVED_DEFAULTS["evidenceSelections"] == {}


def test_incompatible_reread_starts_only_after_approval(project) -> None:
    page_id, task, pipeline = _run_draft(project, "https://example.com/version-approve")
    _rewrite(
        pipeline,
        promptVersion="content-authoring-6",
        stageVersions={**STAGE_VERSIONS, "ranking": "ranking-0"},
    )
    resumed = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    with pytest.raises(AuthoringVersionMismatch) as info:
        resumed._ensure_version_compatibility()
    report = info.value.report
    assert report["readingCompatible"] is True
    assert report["requiresRecompute"] == ["ranking", "draft", "review"]
    assert resumed.transport.calls == []

    approved = AuthoringPipeline(
        project,
        {**task, "plan": {**task["plan"], "versionApproval": report["digest"]}},
        transport=FakeChatTransport([]),
    )
    done = approved._ensure_version_compatibility()
    assert done["approved"] is True
    assert approved.transport.calls == []
    assert approved.state["rowUnits"] in (None, {})


# --- text-quality 1.x: правила типа и анти-протечки ------------------------


def test_brief_carries_page_type_rules_without_machine_blocks(project) -> None:
    """Правила типа — в бриф; машинная диагностика — только у ревьюера."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/page-type-rules"
    )
    transport = FakeChatTransport(prefix + [PASSED] * 9)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    brief = pipeline.state["briefText"]
    assert "## Page type rules" in brief
    assert "Не писать раздел" in brief  # универсальный минимум из docs/page-types.md
    assert "## Open questions" not in brief
    assert "## Limitations" not in brief
    assert '"gaps"' not in brief
    context = pipeline._self_check_context(str(pipeline.state.get("draft") or ""))
    assert "CORPUS LIMITATIONS AND SECTION GAPS" in context


def test_leak_markers_become_findings_not_blocks() -> None:
    """Маркеры улик и словарь реестра — находка правки, не блокировка пречека."""
    sections = [{"sectionId": "s1", "keys": ["crm"]}]
    records = {
        "s1": {
            "text": (
                "Первый абзац с фактом: цена 990 рублей в месяц.\n\n"
                "Второй абзац пересказывает диагностику: в исходных картах нет "
                "двух редакционных обзоров (e2), поэтому вывод не установлен."
            )
        }
    }
    findings = _leak_findings("", sections, records)
    assert len(findings) == 1
    assert findings[0]["kind"] == "leak" and findings[0]["sectionId"] == "s1"
    assert "Registry language leaked" in findings[0]["problem"]
    assert "редакционных обзор" in findings[0]["sentence"]


def test_comparison_intent_rebuilds_the_plan_once(project) -> None:
    """Доминирует comparison без секции сравнения — один повтор плана."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/intent-gap"
    )
    classified = json.loads(prefix[6])
    classified["pageType"] = {
        "site": "media",
        "page": "comparison",
        "intents": {"comparison": 0.7, "informational": 0.3},
    }
    fixed = json.loads(prefix[6])
    fixed["pageType"] = classified["pageType"]
    fixed["sections"][0]["heading"] = "Comparison of the options"
    fixed["sections"][0]["intent"] = "compare the options side by side"
    responses = (
        prefix[:6]
        + [json.dumps(classified), json.dumps(fixed)]
        + prefix[7:]
        + [PASSED] * 9
        + [
            json.dumps(
                {
                    "text": bodies["s1"]
                    + "\n\n| Criterion | Option A | Option B |\n|---|---|---|\n"
                    "| Price | 10 | 20 |"
                }
            )
        ]
        + [PASSED] * 2
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    outlines = _stage(transport, "outline")
    assert len(outlines) == 2
    assert "dominant intent is comparison" in outlines[1]
    assert (
        pipeline.state["outline"]["sections"][0]["heading"]
        == "Comparison of the options"
    )
    assert pipeline.state["pageType"]["intents"]["comparison"] == 0.7
    assert pipeline.state["runMetrics"]["planFixes"]["intent"] == 1


def test_comparison_requires_a_table(project) -> None:
    """Classification comparison без таблицы — дефект, чинится правкой."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/comparison-table"
    )
    classified = json.loads(prefix[6])
    classified["pageType"] = {
        "site": "media",
        "page": "comparison",
        "intents": {"comparison": 0.7, "informational": 0.3},
    }
    classified["sections"][0]["heading"] = "Comparison of the options"
    classified["sections"][0]["intent"] = "compare the options side by side"
    prefix[6] = json.dumps(classified)
    table = (
        bodies["s1"]
        + "\n\n| Criterion | Option A | Option B |\n|---|---|---|\n"
        "| Price | 10 | 20 |\n| Support | chat | email |"
    )
    responses = (
        prefix
        + [PASSED] * len(PUBLICATION)
        + [PASSED]
        + [json.dumps({"text": table})]
        + [PASSED] * 2
    )
    transport = FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    result = pipeline.run()
    assert result["checks"]["result"] == "passed"
    repairs = _stage(transport, "section_repair")
    assert len(repairs) == 1
    assert "comparison table" in repairs[0]
    assert pipeline.state["sections"]["s1"]["text"] == table


def test_water_findings_decide_delete_compress_and_escape(project) -> None:
    """Вода меряется против медианы источников; факты спасают абзац."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/water-gate"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    dense = (
        "The vendor page states the price: 990 dollars per month, the trial "
        "runs 14 days, support covers chat, email and phone; limits are 3 "
        "users and 500 requests per month, with mail, site forms and two "
        "messenger channels integrated by default."
    )
    watery = (
        "It is also important to understand that this topic is really very "
        "interesting and useful for many people who want to be sure that "
        "they are making the right choice in this difficult matter of "
        "everyday work and planning in the modern world of today."
    )
    pipeline._body = lambda sid: dense
    records = {
        "s1": {"text": dense},
        "s2": {"text": watery},
        "s3": {"text": watery + "\n\n" + watery},
    }
    sections = [
        section
        for section in outline["sections"]
        if section["sectionId"] in records
    ]
    findings = pipeline._water_findings(
        "\n\n".join(record["text"] for record in records.values()),
        sections,
        records,
    )
    decisions = {
        finding["sectionId"] + ":" + str(finding["decision"])
        for finding in findings
    }
    assert "s2:compress" in decisions  # единственный абзац секции
    assert "s3:compress" in decisions  # первый абзац
    assert "s3:delete" in decisions  # второй абзац без ключа и вопроса
    assert not any(finding["sectionId"] == "s1" for finding in findings)
    assert "question to the reader" in findings[0]["problem"]
    assert pipeline.state["runMetrics"]["water"]["base"] > 0.4
    pipeline._write_run_report()
    report = (pipeline.root / "run-report.md").read_text(encoding="utf-8")
    assert "Вода: абзацев 4" in report


def test_water_enrich_for_section_without_evidence(project) -> None:
    """Секция без улик и с водой — enrich: сжать в вопрос до прихода фактов."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/water-enrich"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    dense = (
        "The vendor page states the price: 990 dollars per month, the trial "
        "runs 14 days, support covers chat, email and phone; limits are 3 "
        "users and 500 requests per month, with mail, site forms and two "
        "messenger channels integrated by default."
    )
    watery = (
        "It is also important to understand that this topic is really very "
        "interesting and useful for many people who want to be sure that "
        "they are making the right choice in this difficult matter of "
        "everyday work and planning in the modern world of today."
    )
    pipeline._body = lambda sid: dense
    section = {**outline["sections"][1], "evidenceIds": []}
    records = {"s2": {"text": watery}}
    findings = pipeline._water_findings(watery, [section], records)
    assert [finding["decision"] for finding in findings] == ["enrich"]
    assert "no evidence covers this topic" in findings[0]["problem"]


def test_brief_and_section_prompt_carry_source_bodies(project) -> None:
    """Мясо вместо крошек: тела — в бриф, в промпт секции и в факт-чек."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/source-bodies"
    )
    transport = FakeChatTransport(prefix + [PASSED] * 9)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.run()
    brief = pipeline.state["briefText"]
    assert "## Source bodies" in brief
    assert "- URL:" in brief
    prompts = _stage(transport, "section")
    assert prompts and "Source bodies" in prompts[0]
    facts = _stage(transport, "fact_check")
    assert facts and "SOURCE BODIES:" in facts[0]
    # text-quality 4.6: факт из тела вне реестра адресов проходит.
    assert "supported even when it is not among the addressed quotations" in facts[0]


def test_source_bodies_truncate_to_budget(project) -> None:
    """Корпус сверх бюджета режется поровну с меткой усечения."""
    page_id, task, outline, bodies, prefix = _auto_fixture(
        project, "https://example.com/feed-budget"
    )
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    pipeline._body = lambda sid: "word " * 40000
    fed = pipeline._source_bodies_in_budget()
    assert fed
    share = max(2000, 60000 // len(fed))
    assert all(len(body) <= share + 20 for _t, _u, body in fed)
    assert all(body.endswith("...[truncated]") for _t, _u, body in fed)
