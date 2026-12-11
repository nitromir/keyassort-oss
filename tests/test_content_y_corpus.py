"""Y search over the whole corpus, outside the first evidence registry."""

import hashlib
import json

import pytest

from keyassort.content import ContentService
from keyassort.content_authoring import (
    AuthoringBlocked,
    AuthoringPaused,
    AuthoringPipeline,
    AuthoringResponseError,
    _source_identity,
)
from keyassort.content_corpus import CorpusStage
from keyassort.content_llm import FakeChatTransport
from keyassort.content_sources import SourceStore
from test_content_authoring import _capture, _grouped, _outline, _reading, _selection
from test_content_tasks import _page_with_candidates


# A real sentence of the synthetic retained body that no reading stub quotes.
_CANDIDATE_QUOTE = "The body exists only to verify durable capture bookkeeping."


def _first_source(project, task) -> str:
    attempt = task["attempts"][0]
    return str(attempt.get("sourceVersionId") or attempt["result"]["sourceVersionId"])


def _new_evidence(svid: str, **overrides) -> dict:
    item = {
        "sourceVersionId": svid,
        "paragraphId": 1,
        "quote": _CANDIDATE_QUOTE,
        "claimType": "source_claim",
        "note": "tariff",
    }
    item.update(overrides)
    return item


def _setup(project, page_id, sids: tuple[str, ...]):
    task = _capture(project, page_id, "brief")
    task["plan"] = {**task["plan"], "executionMode": "auto"}
    snapshot = ContentService(project).latest_snapshot(page_id)
    plan = json.loads(_outline(snapshot))
    template = plan["sections"][0]
    plan["sections"] = [
        {**template, "sectionId": sid, "heading": f"Heading {sid}"} for sid in sids
    ]
    plan["writeOrder"] = list(sids)
    return task, snapshot, plan


def _pipeline(project, task, snapshot, plan, selections, svid, *, pause=None):
    responses = [_reading()] * 5 + [
        json.dumps(plan),
        _grouped(snapshot, plan["queries"]),
    ]
    responses.extend(selections)
    transport = pause or FakeChatTransport(responses)
    pipeline = AuthoringPipeline(project, task, transport=transport)
    pipeline.state["readerIntent"] = {
        "question": "Which plan is free?",
        "boundary": "client booking",
    }
    return pipeline, transport


def test_corpus_candidate_is_verified_registered_and_cited(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-corpus-register")
    task, snapshot, plan = _setup(project, page_id, ("s1", "s2"))
    svid = _first_source(project, task)
    selection = json.loads(_selection("s1"))
    claim = selection["claims"][0]
    claim["evidenceIds"] = []
    claim["newEvidence"] = [_new_evidence(svid)]
    pipeline, transport = _pipeline(
        project,
        task,
        snapshot,
        plan,
        [json.dumps(selection), _selection("s2", "e1")],
        svid,
    )
    pipeline.read_all()
    pipeline.outline()
    registered = [
        item for item in pipeline.state["evidence"] if item.get("paragraphId")
    ]
    assert len(registered) == 1
    entry = registered[0]
    body = SourceStore(project.path).read_chunk(entry["sourceVersionId"])["content"]
    assert body[entry["start"] : entry["end"]] == entry["quote"] == _CANDIDATE_QUOTE
    assert entry["claimType"] == "source_claim"
    prompts = [
        call[-1]["content"]
        for call in transport.calls
        if call[-1]["content"].startswith("Stage: select_evidence\n")
    ]
    assert "CORPUS CANDIDATES" in prompts[0] and _CANDIDATE_QUOTE in prompts[0]
    assert "newEvidence" in prompts[0]
    _map, brief = pipeline.brief()
    assert "paragraph 1" in brief and _CANDIDATE_QUOTE in brief


def test_foreign_corpus_quote_is_rejected_without_registration(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-corpus-foreign")
    task, snapshot, plan = _setup(project, page_id, ("s1", "s2"))
    selection = json.loads(_selection("s1"))
    claim = selection["claims"][0]
    claim["evidenceIds"] = []
    claim["newEvidence"] = [
        _new_evidence(_first_source(project, task), quote="Free plan costs nothing")
    ]
    pipeline, _transport = _pipeline(
        project,
        task,
        snapshot,
        plan,
        [json.dumps(selection)],
        _first_source(project, task),
    )
    pipeline.read_all()
    # Отказ гейта не роняет прогон: claim без опоры дропается, вся секция
    # без единой опоры падает честно с классифицированным кодом.
    with pytest.raises(AuthoringResponseError, match="empty-support"):
        pipeline.outline()
    assert not any(item.get("paragraphId") for item in pipeline.state["evidence"])
    assert not pipeline.state.get("map")
    # Причина (чужая цитата) записана один раз; следствие (пустая опора) — нет.
    rules = pipeline._failure_rules["rules"]["select_evidence"]
    assert "quote-not-verbatim" in rules and "empty-support" not in rules
    events = pipeline.state["refusalEvents"]
    assert any(event.get("quote") == "Free plan costs nothing" for event in events)
    assert events[-1]["section"] == "s1"


def test_product_fact_candidate_is_demoted(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-corpus-demotion")
    task, snapshot, plan = _setup(project, page_id, ("s1",))
    selection = json.loads(_selection("s1"))
    claim = selection["claims"][0]
    claim["evidenceIds"] = []
    claim["newEvidence"] = [
        _new_evidence(_first_source(project, task), claimType="product_fact")
    ]
    pipeline, _transport = _pipeline(
        project,
        task,
        snapshot,
        plan,
        [json.dumps(selection)],
        _first_source(project, task),
    )
    pipeline.read_all()
    pipeline.outline()
    entry = next(item for item in pipeline.state["evidence"] if item.get("paragraphId"))
    assert entry["claimType"] == "source_claim"
    assert entry["declaredClaimType"] == "product_fact"
    assert entry["demotionReason"]


def test_registered_candidate_is_not_registered_twice(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-corpus-dedupe")
    task, snapshot, plan = _setup(project, page_id, ("s1", "s2"))
    svid = _first_source(project, task)
    first = json.loads(_selection("s1"))
    claim = first["claims"][0]
    claim["evidenceIds"] = []
    claim["newEvidence"] = [_new_evidence(svid)]
    second = json.loads(_selection("s2", "e1"))
    second["claims"][0]["evidenceIds"] = ["e6"]
    pipeline, _transport = _pipeline(
        project,
        task,
        snapshot,
        plan,
        [json.dumps(first), json.dumps(second)],
        svid,
    )
    pipeline.read_all()
    result = pipeline.outline()
    candidates = [
        item for item in pipeline.state["evidence"] if item.get("paragraphId")
    ]
    assert len(candidates) == 1
    sections = {item["sectionId"]: item["evidenceIds"] for item in result["sections"]}
    assert sections["s1"] == ["e6"] and sections["s2"] == ["e6"]


def test_resume_with_registered_candidate_does_not_repeat_selection(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-corpus-resume")
    task, snapshot, plan = _setup(project, page_id, ("s1", "s2"))
    svid = _first_source(project, task)
    paused = False

    class PauseAfterSelection(FakeChatTransport):
        def complete(self, messages, *, max_output_tokens=None):
            nonlocal paused
            result = super().complete(messages, max_output_tokens=max_output_tokens)
            if messages[-1]["content"].startswith("Stage: select_evidence\n"):
                paused = True
            return result

    selection = json.loads(_selection("s1"))
    claim = selection["claims"][0]
    claim["evidenceIds"] = []
    claim["newEvidence"] = [_new_evidence(svid)]
    responses = [_reading()] * 5 + [
        json.dumps(plan),
        _grouped(snapshot, plan["queries"]),
        json.dumps(selection),
    ]
    transport = PauseAfterSelection(responses)
    pipeline = AuthoringPipeline(
        project, task, transport=transport, control=lambda: "pause" if paused else None
    )
    pipeline.state["readerIntent"] = {
        "question": "Which plan is free?",
        "boundary": "client booking",
    }
    pipeline.read_all()
    with pytest.raises(AuthoringPaused):
        pipeline.outline()
    resumed = AuthoringPipeline(
        project, task, transport=FakeChatTransport([_selection("s2", "e6")])
    )
    result = resumed.outline()
    sections = {item["sectionId"]: item["evidenceIds"] for item in result["sections"]}
    assert sections["s1"] == ["e6"] and sections["s2"] == ["e6"]
    assert len(resumed.transport.calls) == 1
    assert "Heading s2" in resumed.transport.calls[0][-1]["content"]


# r5-like material: one vendor pricing card plus one editorial review of it.
_VENDOR_BODY = (
    "# Setmore Pricing\n"
    "\n"
    "*   ## Start Free\n"
    "*   Up to 4 users\n"
    "*   $0 per month\n"
    "*   Unlimited appointments\n"
    "\n"
    "*   ## Get Pro\n"
    "*   $9 per user\n"
    "*   Unlimited appointments\n"
)
_REVIEW_BODY = (
    "# The Best Booking Apps\n"
    "\n"
    "Zapier tested dozens of apps; Setmore Free allows 200 appointments.\n"
)
_VENDOR_URL = "https://www.setmore.com/pricing"
_REVIEW_URL = "https://zapier.com/blog/best-booking-apps"


def _tariff_setup(project, page_id):
    """A vendor card, an editorial review of it and two H2 questions."""
    task, snapshot, plan = _setup(project, page_id, ("s1", "s2"))
    pipeline = AuthoringPipeline(project, task, transport=FakeChatTransport([]))
    vendor, review = pipeline.source_ids[0], pipeline.source_ids[1]
    for source_id, body, title, url in (
        (vendor, _VENDOR_BODY, "Setmore Pricing", _VENDOR_URL),
        (review, _REVIEW_BODY, "The Best Booking Apps", _REVIEW_URL),
    ):
        (pipeline.sources.root / source_id / "clean.md").write_bytes(
            body.encode("utf-8")
        )
        meta_path = pipeline.sources.root / source_id / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["title"] = title
        meta["finalUrl"] = url
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    template = plan["sections"][0]
    plan["sections"] = [
        {
            **template,
            "sectionId": "s1",
            "heading": "Free plan appointments",
            "product": "Setmore",
            "conditions": ["free"],
        },
        {**template, "sectionId": "s2", "heading": "Payments"},
    ]
    plan["writeOrder"] = ["s1", "s2"]
    return pipeline, task, snapshot, plan, vendor, review


def _tariff_read(pipeline) -> None:
    pipeline.transport = FakeChatTransport(
        [
            _reading("Setmore Pricing"),
            _reading(
                "Zapier tested dozens of apps; Setmore Free allows 200 appointments."
            ),
            _reading(),
            _reading(),
            _reading(),
        ]
    )
    pipeline.state["readerIntent"] = {
        "question": "Which booking plan is free?",
        "boundary": "client booking",
    }
    pipeline.read_all()


def _tariff_outline(pipeline, snapshot, plan, selections) -> dict:
    _tariff_read(pipeline)
    responses = [
        json.dumps(plan),
        _grouped(snapshot, plan["queries"]),
    ]
    responses.extend(selections)
    pipeline.transport = FakeChatTransport(responses)
    return pipeline.outline()


def _card_line(paragraph_id: int, quote: str, vendor: str, **overrides) -> dict:
    entry = {
        "sourceVersionId": vendor,
        "paragraphId": paragraph_id,
        "quote": quote,
        "claimType": "source_claim",
        "product": "Setmore",
        "conditions": "Free",
        "speaker": "Setmore",
        "note": "free card",
    }
    entry.update(overrides)
    return entry


def _free_claim(vendor: str, evidence: list[dict]) -> dict:
    return {
        "claim": "Setmore Free costs nothing and allows unlimited appointments.",
        "product": "Setmore",
        "speaker": "Setmore",
        "conditions": "Free",
        "evidenceIds": [],
        "newEvidence": evidence,
    }


def _tariff_selection(claims: list[dict]) -> str:
    return json.dumps(
        {
            "sectionId": "s1",
            "claims": claims,
            "gaps": [],
            "contradictions": [],
        }
    )


def test_free_plan_card_lines_are_registered_with_one_owner(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-card")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claim = _free_claim(
        vendor,
        [
            _card_line(2, "Start Free", vendor),
            _card_line(3, "Up to 4 users", vendor),
            _card_line(4, "$0", vendor),
            _card_line(5, "Unlimited appointments", vendor),
        ],
    )
    result = _tariff_outline(
        pipeline, snapshot, plan, [_tariff_selection([claim]), _selection("s2", "e1")]
    )

    entries = [item for item in pipeline.state["evidence"] if item.get("paragraphId")]
    assert len(entries) == 4
    assert [item["quote"] for item in entries] == [
        "Start Free",
        "Up to 4 users",
        "$0",
        "Unlimited appointments",
    ]
    # One tariff card owns every line of the answer.
    assert {item["heading"] for item in entries} == {"Start Free"}
    assert len({item["cardStart"] for item in entries}) == 1
    assert {item["sourceRole"] for item in entries} == {"vendor"}
    assert {item["publisher"] for item in entries} == {"setmore.com"}
    for item in entries:
        assert item["capturedAt"]
        assert item["paragraphId"] in (2, 3, 4, 5)
    sections = {item["sectionId"]: item["evidenceIds"] for item in result["sections"]}
    assert len(sections["s1"]) == 4
    prompts = [
        call[-1]["content"]
        for call in pipeline.transport.calls
        if call[-1]["content"].startswith("Stage: select_evidence\n")
    ]
    assert "SHOWN ADDRESSES" in prompts[0]
    assert "Unlimited appointments" in prompts[0]


def test_bad_candidate_is_dropped_without_killing_the_run(project) -> None:
    """Атомарность сохранена по-другому: валидный кандидат выживает,

    отказанный дропается со следом на claim; реестр получает только правду.
    """
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-atomic")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claims = [
        _free_claim(
            vendor,
            [
                _card_line(2, "Start Free", vendor),
                _card_line(3, "a line that is not on the card", vendor),
            ],
        )
    ]
    _tariff_read(pipeline)

    pipeline.transport = FakeChatTransport(
        [
            json.dumps(plan),
            _grouped(snapshot, plan["queries"]),
            _tariff_selection(claims),
            json.dumps({"newEvidence": []}),
            _selection("s2", "e1"),
        ]
    )
    result = pipeline.outline()
    candidates = [
        item for item in pipeline.state["evidence"] if item.get("paragraphId")
    ]
    assert [item["quote"] for item in candidates] == ["Start Free"]
    selection = next(
        item
        for item in pipeline.state["map"]["evidenceSelections"]
        if item["sectionId"] == "s1"
    )
    assert selection["claims"][0]["droppedEvidence"]
    assert (sections := {item["sectionId"]: item["evidenceIds"] for item in result["sections"]})
    assert sections["s1"] and sections["s2"]
    # Верифицированный отказ уехал в правила и вернётся recall'ом на следующей задаче.
    assert (
        pipeline._failure_rules["rules"]["select_evidence"]["quote-not-verbatim"]["count"]
        == 1
    )


def test_tariff_from_a_neighbouring_card_is_refused(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-neighbour")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claims = [
        _free_claim(
            vendor,
            [_card_line(5, "Unlimited appointments", vendor, conditions="$9")],
        )
    ]
    _tariff_read(pipeline)

    before = list(pipeline.state["evidence"])
    pipeline.transport = FakeChatTransport(
        [
            json.dumps(plan),
            _grouped(snapshot, plan["queries"]),
            _tariff_selection(claims),
        ]
    )
    # Claim-level гейт больше не вешает прогон: claim дропается с правилом,
    # секция без единой опоры падает честно с кодом empty-support.
    with pytest.raises(AuthoringResponseError, match="empty-support"):
        pipeline.outline()
    assert pipeline.state["evidence"] == before


def test_substituted_speaker_is_refused(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-speaker")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claims = [
        _free_claim(
            vendor,
            [_card_line(5, "Unlimited appointments", vendor, speaker="Zapier")],
        )
    ]
    _tariff_read(pipeline)

    before = list(pipeline.state["evidence"])
    pipeline.transport = FakeChatTransport(
        [
            json.dumps(plan),
            _grouped(snapshot, plan["queries"]),
            _tariff_selection(claims),
        ]
    )
    # Claim-level гейт больше не вешает прогон: claim дропается с правилом,
    # секция без единой опоры падает честно с кодом empty-support.
    with pytest.raises(AuthoringResponseError, match="empty-support"):
        pipeline.outline()
    assert pipeline.state["evidence"] == before


def test_registered_quote_keeps_the_condition_it_was_verified_with() -> None:
    """Та же цитата с тем же условием ссылается на запись реестра, с другим — отказ."""
    record = {
        "product": "Calendly",
        "conditions": "Premium",
        "tariff": "Calendly Pricing",
        "speaker": "EmailTooltester",
    }
    CorpusStage._same_attribution(record, "Calendly", "Premium", "EmailTooltester")
    with pytest.raises(AuthoringResponseError, match="tariff attribution differs"):
        CorpusStage._same_attribution(record, "Calendly", "Pro", "EmailTooltester")
    with pytest.raises(AuthoringResponseError, match="product attribution differs"):
        CorpusStage._same_attribution(record, "Acuity", "Premium", "EmailTooltester")
    # Запись без условия сверяется с заголовком карточки, как и раньше.
    CorpusStage._same_attribution(
        {"product": "Calendly", "heading": "Get Pro"}, "Calendly", "Pro", ""
    )
    # Условие записи — не всегда название тарифа («no credit card required»):
    # заголовок карточки остаётся запасным и при заполненном условии.
    CorpusStage._same_attribution(
        {
            "product": "Cal.com",
            "conditions": "no credit card required",
            "heading": "Free scheduling software",
        },
        "Cal.com",
        "Free",
        "",
    )


def test_known_refusals_are_recalled_into_the_selection_prompt(project) -> None:
    """Принудительный recall: отказы прошлого попадают в инструкцию этапа."""
    page_id = _page_with_candidates(project, "https://example.com/y-rules-recall")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    pipeline._record_failure_rule(
        "select_evidence",
        "select_evidence: newEvidence conditions 'free plan' do not resolve "
        "in the source card 'Get Pro'",
    )
    claims = [_free_claim(vendor, [_card_line(4, "$0", vendor)])]
    _tariff_outline(
        pipeline, snapshot, plan, [_tariff_selection(claims), _selection("s2", "e1")]
    )
    prompts = [
        call[-1]["content"]
        for call in pipeline.transport.calls
        if call[-1]["content"].startswith("Stage: select_evidence\n")
    ]
    assert prompts
    assert all("KNOWN REFUSALS OF THIS STAGE" in prompt for prompt in prompts)
    assert all("conditions-not-in-card" in prompt for prompt in prompts)


def test_claim_level_refusal_is_dropped_not_fatal(project) -> None:
    """Claim с чужим speaker дропается, секция живёт на остальных claim'ах."""
    page_id = _page_with_candidates(project, "https://example.com/y-claim-salvage")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    good = _free_claim(vendor, [_card_line(4, "$0", vendor)])
    bad = {
        "claim": "A review reports a 200 appointment limit on the free plan.",
        "product": None,
        "speaker": "EmailTooltester",
        "conditions": None,
        "evidenceIds": ["e1"],
        "newEvidence": [],
    }
    result = _tariff_outline(
        pipeline,
        snapshot,
        plan,
        [_tariff_selection([bad, good]), _selection("s2", "e1")],
    )
    entries = [item for item in pipeline.state["evidence"] if item.get("paragraphId")]
    assert [item["quote"] for item in entries] == ["$0"]
    sections = {item["sectionId"]: item["evidenceIds"] for item in result["sections"]}
    assert sections["s1"] and sections["s2"]
    rules = pipeline._failure_rules["rules"]["select_evidence"]
    assert rules["claim-speaker-mismatch"]["count"] == 1
    salvage = pipeline.state["runMetrics"]["salvage"]
    assert salvage["claimsDropped"] == 1
    # Журнал называет ответ модели и попадает в табло текстом, не числами JSON.
    event = pipeline.state["refusalEvents"][-1]
    assert event["section"] == "s1"
    assert event["claim"].startswith("A review reports a 200 appointment limit")
    pipeline._write_run_report()
    text = (pipeline.root / "run-report.md").read_text(encoding="utf-8")
    assert "События отказов" in text and "A review reports a 200 appointment limit" in text
    raw = (pipeline.root / "run-report.json").read_text(encoding="utf-8")
    assert "refusalEvents" not in raw and "200 appointment limit" not in raw


def test_run_report_is_numbers_only(project) -> None:
    """Табло: run-report.json/md числа, salvage и полы видны."""
    page_id = _page_with_candidates(project, "https://example.com/y-run-report")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claim = _free_claim(vendor, [_card_line(4, "$0", vendor)])
    _tariff_outline(
        pipeline, snapshot, plan, [_tariff_selection([claim]), _selection("s2", "e1")]
    )
    pipeline._save()
    report = json.loads(
        (pipeline.root / "run-report.json").read_text(encoding="utf-8")
    )
    assert report["calls"]["select_evidence"] == 2
    assert report["calls"]["reading"] >= 1
    assert report["outTokens"]["select_evidence"] > 0
    assert report["seconds"]["select_evidence"] >= 0
    assert (
        report["refusals"].get("select_evidence", {}).get("claim-speaker-mismatch")
        is None
    )
    text = (pipeline.root / "run-report.md").read_text(encoding="utf-8")
    assert "Вызовы:" in text and "Отказы" in text
    assert "События отказов" not in text  # без отказов журнал не печатается


def test_mixed_memory_digest_is_traced(project) -> None:
    """Резюме с подросшей памятью пишется в трассу, а не остаётся невидимым."""
    page_id = _page_with_candidates(project, "https://example.com/y-mixed-memory")
    pipeline, _task, _snapshot, _plan, _vendor, _review = _tariff_setup(
        project, page_id
    )
    pipeline._save()
    assert "memoryDigest" in pipeline.state
    first = pipeline.state["memoryDigest"]
    # Память выросла между смертями задачи: резюме честно фиксирует смесь.
    pipeline._record_failure_rule(
        "select_evidence",
        "select_evidence: newEvidence conditions 'free' do not resolve "
        "in the source card 'Get Pro'",
    )
    reopened = AuthoringPipeline(
        project, pipeline.task, transport=FakeChatTransport([])
    )
    # Инициализация видит подросшие файлы против дайджеста в state задачи —
    # и честно пишет смесь в трассу, а не тащит невидимый сдвиг.
    assert reopened.state["memoryDigest"] != first
    memory = [
        item for item in reopened.state.get("stageTrace") or [] if item.get("mixed")
    ]
    assert memory and memory[0]["atStart"] == first
    assert reopened._failure_rules["rules"]["select_evidence"]["conditions-not-in-card"]


def test_dropped_claim_takes_its_staged_evidence_and_frees_the_id(project) -> None:
    """Дропнутый claim не оставляет в реестре верифицированную сироту."""
    page_id = _page_with_candidates(project, "https://example.com/y-orphan-rollback")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    # Плохой claim: его newEvidence валидна и уже застейджена, а сам он
    # отказывает по speaker. Хороший claim идёт следом и должен занять
    # освободившийся evidenceId, без дыр и коллизий.
    bad = {
        "claim": "A review reports a 200 appointment limit on the free plan.",
        "product": None,
        "speaker": "EmailTooltester",
        "conditions": None,
        "evidenceIds": [],
        "newEvidence": [_card_line(5, "Unlimited appointments", vendor)],
    }
    good = _free_claim(vendor, [_card_line(4, "$0", vendor)])
    _tariff_outline(
        pipeline, snapshot, plan, [_tariff_selection([bad, good]), _selection("s2", "e1")]
    )
    candidates = [item for item in pipeline.state["evidence"] if item.get("paragraphId")]
    # Только цитата выжившего claim: запись дропнутого ушла вместе с ним.
    assert [item["quote"] for item in candidates] == ["$0"]
    ids = [item["evidenceId"] for item in pipeline.state["evidence"]]
    assert len(ids) == len(set(ids)), "evidenceId collision after rollback"
    assert candidates[0]["evidenceId"] == f"e{len(ids)}"


def test_a_claim_with_a_null_speaker_keeps_the_evidence_voice(project) -> None:
    """Шаблон инструкции разрешает "speaker":null: это не подмена голоса."""
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-null-speaker")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claims = [
        {
            **_free_claim(vendor, [_card_line(4, "$0", vendor)]),
            "speaker": None,
        }
    ]
    result = _tariff_outline(
        pipeline, snapshot, plan, [_tariff_selection(claims), _selection("s2", "e1")]
    )
    assert result["sections"][0]["evidenceIds"]
    selection = pipeline.state["map"]["evidenceSelections"][0]
    assert selection["claims"][0]["speaker"] is None


def test_two_ranges_of_one_paragraph_get_separate_addresses(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-ranges")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    claims = [
        _free_claim(
            vendor,
            [
                _card_line(4, "$0", vendor),
                _card_line(4, "per month", vendor),
            ],
        )
    ]
    result = _tariff_outline(
        pipeline, snapshot, plan, [_tariff_selection(claims), _selection("s2", "e1")]
    )
    entries = [item for item in pipeline.state["evidence"] if item.get("paragraphId")]
    assert len(entries) == 2
    assert {item["paragraphId"] for item in entries} == {4}
    assert entries[0]["start"] != entries[1]["start"]
    assert [item["quote"] for item in entries] == ["$0", "per month"]
    assert len(result["sections"][0]["evidenceIds"]) == 2


def test_a_paragraph_that_was_not_shown_cannot_be_cited(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-unshown")
    pipeline, _task, _snapshot, _plan, vendor, _review = _tariff_setup(project, page_id)
    _tariff_read(pipeline)

    pending: list[dict] = []
    with pytest.raises(AuthoringResponseError, match="not shown"):
        pipeline._register_corpus_evidence(
            [_card_line(5, "Unlimited appointments", vendor)],
            shown={(vendor, 2)},
            pending=pending,
        )
    assert pending == []


def test_a_divergent_review_keeps_its_own_attribution(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-review")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    vendor_claim = _free_claim(
        vendor,
        [
            _card_line(2, "Start Free", vendor),
            _card_line(5, "Unlimited appointments", vendor),
        ],
    )
    review_claim = {
        "claim": "A review reports a 200 appointment limit on the free plan.",
        "product": None,
        "speaker": None,
        "conditions": None,
        "evidenceIds": ["e2"],
        "newEvidence": [],
    }
    selection = json.dumps(
        {
            "sectionId": "s1",
            "claims": [vendor_claim, review_claim],
            "gaps": [],
            "contradictions": ["the review reports 200 appointments"],
        }
    )
    _tariff_outline(pipeline, snapshot, plan, [selection, _selection("s2", "e1")])
    _map, brief = pipeline.brief()

    evidence_lines = [
        line for line in brief.splitlines() if line.startswith("- Evidence e")
    ]
    vendor_line = next(
        line for line in evidence_lines if "Unlimited appointments" in line
    )
    assert "setmore.com" in vendor_line and "vendor" in vendor_line
    review_line = next(line for line in evidence_lines if "200 appointments" in line)
    assert "zapier.com" in review_line and "independent" in review_line
    assert "the review reports 200 appointments" in brief


def test_repeated_address_in_two_sections_keeps_one_id(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-tariff-repeat")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    line = _card_line(5, "Unlimited appointments", vendor)
    first = _tariff_selection([_free_claim(vendor, [line])])
    second = json.loads(_selection("s2", "e1"))
    second["claims"][0]["evidenceIds"] = []
    second["claims"][0]["newEvidence"] = [dict(line)]
    second["claims"][0].update(
        {"product": "Setmore", "speaker": "Setmore", "conditions": "Free"}
    )
    result = _tariff_outline(pipeline, snapshot, plan, [first, json.dumps(second)])
    entries = [item for item in pipeline.state["evidence"] if item.get("paragraphId")]
    assert len(entries) == 1
    sections = {item["sectionId"]: item["evidenceIds"] for item in result["sections"]}
    assert sections["s1"] == sections["s2"] == [entries[0]["evidenceId"]]


# The saved r5 H2 keeps its own question; production code must not special-case
# the wording or the product name used by the fixture below.
_SAVED_H2 = "Best free appointment scheduling and booking options"
_SAVED_INTENT = (
    "Identify free plans and low-cost options, while understanding their "
    "booking limits and feature restrictions."
)
# A pricing page whose Pro card compares itself with the free plan, which is
# exactly how a quote from Pro used to borrow the Free condition.
_PRO_BODY = (
    "# Setmore Pricing\n"
    "\n"
    "*   ## Start Free\n"
    "*   Up to 4 users\n"
    "*   $0 per month\n"
    "*   Unlimited appointments\n"
    "\n"
    "*   ## Get Pro\n"
    "*   $9 per user\n"
    "*   Unlimited appointments\n"
    "*   Compare with the free plan $0 per month.\n"
)


def _saved_section(plan, **overrides) -> dict:
    section = {
        **plan["sections"][0],
        "sectionId": "s4",
        "heading": _SAVED_H2,
        "intent": _SAVED_INTENT,
    }
    # A general question about free booking carries no product or tariff hint.
    section.pop("product", None)
    section.pop("conditions", None)
    section.update(overrides)
    return section


def _write_body(pipeline, source_id: str, body: str, title: str, url: str) -> None:
    (pipeline.sources.root / source_id / "clean.md").write_bytes(body.encode("utf-8"))
    meta_path = pipeline.sources.root / source_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["title"] = title
    meta["finalUrl"] = url
    meta_path.write_text(json.dumps(meta), encoding="utf-8")


def _reading_with_map(quote: str, entities: list[str]) -> str:
    answer = json.loads(_reading(quote))
    answer["map"] = {
        "role": "source",
        "entities": entities,
        "conditions": [],
        "divergences": [],
        "gaps": [],
    }
    return json.dumps(answer)


def test_saved_h2_reaches_the_whole_card_through_reading_maps(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-card")
    pipeline, _task, _snapshot, plan, vendor, review = _tariff_setup(project, page_id)
    # Three competing sources answer the general question far better, which is
    # what pushed the primary card out of the shown set on r5.
    guide = (
        "Free appointment scheduling options and low cost booking plans "
        "line 1 of the guide"
    )
    for source_id in pipeline.source_ids[2:]:
        body = (
            "# Booking guide\n\n"
            + "\n\n".join(
                "Free appointment scheduling options and low cost booking "
                f"plans line {index} of the guide"
                for index in range(1, 13)
            )
            + "\n"
        )
        _write_body(
            pipeline, source_id, body, "Booking guide", "https://example.com/guide"
        )
    section = _saved_section(plan)
    required = {(vendor, 2), (vendor, 3), (vendor, 4), (vendor, 5)}

    _lines, baseline = pipeline._corpus_candidates(
        pipeline._corpus_queries(section, {"question": _SAVED_H2})
    )
    assert len(required & baseline) < len(required)

    # P names the product of this H2 while reading; Y gets it from the results.
    quotes = [
        "Setmore Pricing",
        _REVIEW_BODY.strip().split("\n")[-1],
        guide,
        guide,
        guide,
    ]
    pipeline.state["readerIntent"] = {"question": _SAVED_H2}
    pipeline.transport = FakeChatTransport(
        [_reading_with_map(quote, ["Setmore"]) for quote in quotes]
    )
    pipeline.read_all()
    assert pipeline.state["sourceMaps"][vendor]["entities"] == ["Setmore"]

    lines, shown = pipeline._corpus_candidates(
        pipeline._corpus_queries(section, {"question": _SAVED_H2})
    )
    assert required <= shown
    text = "\n".join(lines)
    # A price and a user limit are read with their units, at their own addresses.
    price = next(line for line in text.splitlines() if f"[{vendor} p4]" in line)
    users = next(line for line in text.splitlines() if f"[{vendor} p3]" in line)
    assert "$0 per month" in price
    assert "Up to 4 users" in users


def test_plan_products_reach_the_corpus_queries(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-product")
    pipeline, _task, _snapshot, plan, vendor, review = _tariff_setup(project, page_id)
    pipeline.state["sourceMaps"] = {
        vendor: {"sourceVersionId": vendor, "entities": ["Setmore"]},
        review: {"sourceVersionId": review, "entities": ["Setmore"]},
    }

    queries = pipeline._corpus_queries(_saved_section(plan), {"question": _SAVED_H2})

    assert "Setmore" in queries
    _lines, shown = pipeline._corpus_candidates(queries)
    assert {(vendor, 2), (vendor, 5)} <= shown


def test_independent_review_keeps_its_own_place_and_attribution(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-review")
    pipeline, _task, _snapshot, plan, vendor, review = _tariff_setup(project, page_id)

    lines, shown = pipeline._corpus_candidates(
        pipeline._corpus_queries(_saved_section(plan), {"question": _SAVED_H2})
    )

    assert (review, 2) in shown
    review_line = next(
        line for line in lines if f"[{review}" in line and "200 appointments" in line
    )
    assert "independent" in review_line and "zapier.com" in review_line
    vendor_lines = [line for line in lines if f"[{vendor}" in line]
    assert vendor_lines
    assert all("vendor" in line and "setmore.com" in line for line in vendor_lines)


def test_source_role_follows_the_product_it_talks_about() -> None:
    review = {
        "finalUrl": "https://zapier.com/blog/setmore-pricing",
        "title": "Zapier's guide to Setmore pricing",
    }
    vendor = {
        "finalUrl": "https://www.setmore.com/pricing",
        "title": "Setmore Pricing",
    }

    # The publisher does not own the product it describes, so it reviews it.
    assert _source_identity(review, ["Setmore"]) == ("independent", "zapier.com")
    assert _source_identity(vendor, ["Setmore"]) == ("vendor", "setmore.com")
    # Without a known product the confirmed origin remains the only evidence.
    assert _source_identity(vendor) == ("vendor", "setmore.com")


def test_review_cannot_speak_for_the_product_it_reviews(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-author")
    pipeline, _task, _snapshot, _plan, _vendor, review = _tariff_setup(project, page_id)
    review_quote = "Zapier tested dozens of apps; Setmore Free allows 200 appointments."

    refused: list[dict] = []
    with pytest.raises(AuthoringResponseError, match="speaker"):
        pipeline._register_corpus_evidence(
            [
                _card_line(
                    2,
                    review_quote,
                    review,
                    product="Setmore",
                    conditions="",
                    speaker="Setmore",
                )
            ],
            shown={(review, 2)},
            pending=refused,
        )
    assert refused == []

    accepted: list[dict] = []
    pipeline._register_corpus_evidence(
        [
            _card_line(
                2,
                review_quote,
                review,
                product="Setmore",
                conditions="",
                speaker="Zapier",
            )
        ],
        shown={(review, 2)},
        pending=accepted,
    )
    assert accepted[0]["sourceRole"] == "independent"
    assert accepted[0]["publisher"] == "zapier.com"
    assert accepted[0]["speaker"] == "Zapier"


def test_pro_card_line_cannot_be_registered_as_free(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-pro")
    pipeline, _task, _snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    _write_body(pipeline, vendor, _PRO_BODY, "Setmore Pricing", _VENDOR_URL)

    pending: list[dict] = []
    with pytest.raises(AuthoringResponseError, match="conditions"):
        pipeline._register_corpus_evidence(
            [_card_line(8, "Unlimited appointments", vendor, conditions="Free")],
            shown={(vendor, 8)},
            pending=pending,
        )
    assert pending == []
    assert not [item for item in pipeline.state["evidence"] if item.get("paragraphId")]

    # The same line is admissible as its real owner, the Pro card.
    pipeline._register_corpus_evidence(
        [_card_line(8, "Unlimited appointments", vendor, conditions="Pro")],
        shown={(vendor, 8)},
        pending=pending,
    )
    assert pending[0]["tariff"] == "Get Pro"
    assert pending[0]["conditions"] == "Pro"
    assert pending[0]["product"] == "Setmore"
    assert pending[0]["capturedAt"]


def test_refused_new_evidence_is_clarified_then_dropped(project) -> None:
    """A refused item costs a clarify call, not the run."""
    page_id = _page_with_candidates(project, "https://example.com/y-salvage-drop")
    pipeline, _task, _snapshot, _plan, vendor, _review = _tariff_setup(project, page_id)
    _write_body(pipeline, vendor, _PRO_BODY, "Setmore Pricing", _VENDOR_URL)
    claim = {
        "claim": "Setmore Pro allows unlimited appointments.",
        "evidenceIds": ["e1"],
        "newEvidence": [
            _card_line(8, "Unlimited appointments", vendor, conditions="Free")
        ],
    }
    pipeline.transport = FakeChatTransport([json.dumps({"newEvidence": []})])
    staged: list[dict] = []
    ids = pipeline._salvage_new_evidence(claim, shown={(vendor, 8)}, pending=staged)
    assert ids == []
    assert claim["droppedEvidence"] and "conditions" in claim["droppedEvidence"][0]
    assert staged == []


def test_refused_new_evidence_is_repaired_by_the_clarify(project) -> None:
    """The clarify sees the exact paragraph text and can save the support."""
    page_id = _page_with_candidates(project, "https://example.com/y-salvage-repair")
    pipeline, _task, _snapshot, _plan, vendor, _review = _tariff_setup(project, page_id)
    _write_body(pipeline, vendor, _PRO_BODY, "Setmore Pricing", _VENDOR_URL)
    claim = {
        "claim": "Setmore Pro allows unlimited appointments.",
        "evidenceIds": ["e1"],
        "newEvidence": [
            _card_line(8, "Unlimited appointments", vendor, conditions="Free")
        ],
    }
    pipeline.transport = FakeChatTransport(
        [
            json.dumps(
                {
                    "newEvidence": [
                        _card_line(
                            8, "Unlimited appointments", vendor, conditions="Pro"
                        )
                    ]
                }
            )
        ]
    )
    staged: list[dict] = []
    ids = pipeline._salvage_new_evidence(claim, shown={(vendor, 8)}, pending=staged)
    assert len(ids) == 1
    assert staged[0]["tariff"] == "Get Pro" and staged[0]["conditions"] == "Pro"
    # Исходный отказ задокументирован на claim, даже если уточнение спасло.
    assert claim["droppedEvidence"]


def test_registered_pro_line_cannot_be_rewritten_as_free(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-owned")
    pipeline, _task, _snapshot, _plan, vendor, _review = _tariff_setup(project, page_id)
    _write_body(pipeline, vendor, _PRO_BODY, "Setmore Pricing", _VENDOR_URL)
    pending: list[dict] = []
    pipeline._register_corpus_evidence(
        [_card_line(8, "Unlimited appointments", vendor, conditions="Pro")],
        shown={(vendor, 8)},
        pending=pending,
    )
    # The verified Pro record is committed, exactly as the H2 save would do it.
    pipeline.state["evidence"] = list(pending)
    before = list(pending)

    refused: list[dict] = []
    with pytest.raises(AuthoringResponseError, match="attribution"):
        pipeline._register_corpus_evidence(
            [_card_line(8, "Unlimited appointments", vendor, conditions="Free")],
            shown={(vendor, 8)},
            pending=refused,
        )
    assert refused == []
    assert before == pending


def test_registry_is_ranked_and_packed_within_the_measured_budget(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-budget")
    pipeline, _task, snapshot, plan, vendor, _review = _tariff_setup(project, page_id)
    filler = [
        {
            "evidenceId": f"x{index}",
            "sourceVersionId": vendor,
            "start": 100000 + index,
            "end": 100001 + index,
            "quote": f"inventory note {index} " + "z" * 400,
            "product": None,
            "conditions": None,
            "speaker": None,
        }
        for index in range(60)
    ]
    relevant = {
        "evidenceId": "e1",
        "sourceVersionId": vendor,
        "start": 200000,
        "end": 200005,
        "quote": "Unlimited appointments on the free plan",
        "product": "Setmore",
        "conditions": "Free",
        "speaker": "Setmore",
    }
    claim = _free_claim(vendor, [])
    claim["evidenceIds"] = ["e1"]
    # П2: a tariff H2 must name its product, otherwise the plan is refused.
    plan["sections"][0] = _saved_section(
        plan, sectionId="s1", product="Setmore", conditions=["free"]
    )
    _tariff_read(pipeline)
    pipeline.state["evidence"] = filler + [relevant]
    pipeline.transport = FakeChatTransport(
        [
            json.dumps(plan),
            _grouped(snapshot, plan["queries"]),
            _tariff_selection([claim]),
            _selection("s2", "x0"),
        ]
    )
    pipeline.outline()

    select_calls = [
        call
        for call in pipeline.transport.calls
        if call[-1]["content"].startswith("Stage: select_evidence\n")
    ]
    prompt = select_calls[0][-1]["content"]
    assert "e1" in prompt
    assert prompt.count("inventory note") < len(filler)
    measured = pipeline.transport.count_input_tokens(
        select_calls[0], max_output_tokens=1600
    )
    assert measured <= pipeline._corpus_budget()


def test_source_outside_the_task_capture_is_refused_before_reading(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-member")
    pipeline, _task, _snapshot, _plan, vendor, _review = _tariff_setup(project, page_id)
    foreign = "0123456789abcdef0123456789abcdef"
    body = "# Другой источник\n\nТекст.\n"
    directory = pipeline.sources.root / foreign
    directory.mkdir(parents=True)
    (directory / "clean.md").write_bytes(body.encode("utf-8"))
    (directory / "meta.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "sourceVersionId": foreign,
                "taskId": "another-task",
                "pageId": page_id,
                "attemptId": "attempt-foreign",
                "captureStatus": "ok",
                "title": "Other",
                "cleanSha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            }
        ),
        encoding="utf-8",
    )
    pipeline.source_ids = [vendor, foreign]

    with pytest.raises(AuthoringBlocked, match="not captured"):
        pipeline.read_all()


def test_evidence_date_comes_from_this_task_capture(project) -> None:
    page_id = _page_with_candidates(project, "https://example.com/y-h2-date")
    pipeline, _task, _snapshot, _plan, vendor, _review = _tariff_setup(project, page_id)
    own = pipeline.sources.membership(vendor, page_id=page_id, task_id=pipeline.task_id)
    later = {
        "sourceVersionId": vendor,
        "pageId": page_id,
        "taskId": "another-task",
        "attemptId": "later-attempt",
        "capturedAt": "2030-01-01T00:00:00+00:00",
    }
    (pipeline.sources.root / vendor / "captures").mkdir(exist_ok=True)
    (pipeline.sources.root / vendor / "captures" / "later-attempt.json").write_text(
        json.dumps(later), encoding="utf-8"
    )

    pending: list[dict] = []
    pipeline._register_corpus_evidence(
        [_card_line(2, "Start Free", vendor)], shown={(vendor, 2)}, pending=pending
    )

    assert pending[0]["capturedAt"] == own["capturedAt"]
    assert pending[0]["capturedAt"] != later["capturedAt"]
