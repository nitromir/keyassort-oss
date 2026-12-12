"""text-quality 3.2: reach добирает факты по разрывам плана."""

from __future__ import annotations

import json

import pytest

from keyassort.content import ContentService
from keyassort.content_authoring import AuthoringBlocked, AuthoringPipeline
from keyassort.content_llm import FakeChatTransport
from test_content_authoring import (
    _capture,
    _outline,
    _page_with_candidates,
    _reading,
)


def _pipeline(project):
    page_id = _page_with_candidates(project, "https://example.com/reach")
    task = _capture(project, page_id, "brief")
    snapshot = ContentService(project).latest_snapshot(page_id)
    pipeline = AuthoringPipeline(
        project,
        task,
        transport=FakeChatTransport(
            [_reading() for _ in range(5)] + [_outline(snapshot)]
        ),
    )
    pipeline.read_all()
    return pipeline


def _hungry_payload():
    return {
        "sections": [
            {
                "sectionId": "s1",
                "heading": "Pricing",
                "keys": ["pricing", "plans"],
                "evidenceIds": [],
                "targetWords": 300,
            }
        ],
        "evidenceSelections": [
            {"sectionId": "s1", "evidenceIds": [], "gaps": ["no pricing facts"]}
        ],
    }


def test_queries_come_from_keys_without_a_model_call(project) -> None:
    pipeline = _pipeline(project)
    pipeline._known_products = lambda: ["FakeApp"]
    queries = pipeline._reach_queries(_hungry_payload())
    # Запрос — ключи секции плюс сущности корпуса, а не текст gap.
    assert queries == ["pricing plans FakeApp"]
    # Ни одного вызова модели: запросы формулируются детерминированно.
    assert len(pipeline.transport.calls) == 5


def test_reach_merges_evidence_with_origin_reach(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: ["https://new.example/pricing"]
    )
    monkeypatch.setattr(
        pipeline, "_capture_reach", lambda urls: ["new-source-id"]
    )
    def fake_read(added):
        # Чтение дошло до конца: чекпоинт полный, источник остаётся в корпусе.
        for source_id in added:
            pipeline.state.setdefault("checkpoints", {})[source_id] = {
                "complete": True
            }
        return len(added)

    monkeypatch.setattr(pipeline, "_read_reach_sources", fake_read)
    pipeline.state["evidence"].append(
        {
            "evidenceId": "e99",
            "sourceVersionId": "new-source-id",
            "quote": "The free plan is $0.",
            "claimType": "source_claim",
        }
    )
    pipeline.reach(_hungry_payload())
    added = [
        item
        for item in pipeline.state["evidence"]
        if item["sourceVersionId"] == "new-source-id"
    ]
    assert added and all(item["origin"] == "reach" for item in added)
    metrics = pipeline.state["runMetrics"]["reach"]
    assert metrics["queries"] == 1
    assert metrics["pages"] == 1
    assert metrics["evidence"] == 1


def test_an_empty_search_leaves_the_section_for_the_cut(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    monkeypatch.setattr(pipeline, "_reach_urls", lambda queries: [])
    payload = _hungry_payload()
    pipeline.reach(payload)
    assert pipeline.state["runMetrics"]["reach"]["pages"] == 0
    # Секция осталась без улик: единственная секция плана уходит под срез, а
    # план без секций — честный отказ, а не пустая статья.
    with pytest.raises(AuthoringBlocked, match="no evidence for any section"):
        pipeline._drop_empty_sections(payload)


def test_the_budget_is_not_exceeded(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    payload = _hungry_payload()
    payload["sections"][0]["keys"] = [f"key{index}" for index in range(20)]
    queries = pipeline._reach_queries(payload)
    assert len(queries) <= 6

    # Бюджет страниц проверяется на настоящем _reach_urls: сборщик отдаёт
    # девять ссылок, конвейер берёт не больше REACH_PAGES.
    monkeypatch.setenv("XMLRIVER_USER", "user")
    monkeypatch.setenv("XMLRIVER_KEY", "key")

    class _Collector:
        def __init__(self, *args, **kwargs):
            pass

        def collect_serp(self, phrases, engine, top, *, errors=None):
            return {
                phrase: [f"https://n{index}.test" for index in range(9)]
                for phrase in phrases
            }

    monkeypatch.setattr("keyassort.collect.XmlRiverCollector", _Collector)
    urls = pipeline._reach_urls(queries)
    assert len(urls) == 3


def test_a_vendor_claim_from_reach_keeps_its_attribution(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    monkeypatch.setattr(pipeline, "_reach_urls", lambda queries: [])
    # Улика вендора приходит с claimType product_fact: reach не поднимает её
    # до установленного факта и не меняет тип.
    pipeline.state["evidence"].append(
        {
            "evidenceId": "e100",
            "sourceVersionId": "vendor-source",
            "quote": "We offer unlimited bookings.",
            "claimType": "product_fact",
            "origin": "reading",
        }
    )
    pipeline._mark_reach_evidence(["vendor-source"])
    item = next(
        entry
        for entry in pipeline.state["evidence"]
        if entry["sourceVersionId"] == "vendor-source"
    )
    assert item["claimType"] == "product_fact"
    assert item["origin"] == "reach"


def test_a_captured_page_is_saved_with_a_valid_attempt_id(project, monkeypatch) -> None:
    pipeline = _pipeline(project)

    class _Provider:
        name = "jina"

        def capture(self, url):
            return {
                "status": "ok",
                "text": "Independent review body with pricing facts.",
                "raw_text": "Independent review body with pricing facts.",
                "title": "Independent review",
                "truncated": False,
                "finalUrl": url,
                "httpStatus": 200,
            }

    monkeypatch.setattr(
        "keyassort.content_reach.JinaReaderProvider.from_env",
        classmethod(lambda cls: _Provider()),
    )
    added = pipeline._capture_reach(["https://independent.test/review"])
    # save_capture принимает только hex-идентификатор попытки.
    assert len(added) == 1
    assert added[0] in pipeline.source_ids


def test_the_vendor_domain_already_in_the_corpus_is_not_fetched_again(
    project, monkeypatch
) -> None:
    pipeline = _pipeline(project)
    vendor_url = str(
        (pipeline._source_meta(pipeline.source_ids[0]) or {}).get("requestedUrl") or ""
    )
    host = vendor_url.split("//")[1].split("/")[0].removeprefix("www.")
    assert host in pipeline._known_urls()

    monkeypatch.setenv("XMLRIVER_USER", "user")
    monkeypatch.setenv("XMLRIVER_KEY", "key")

    class _Collector:
        def __init__(self, *args, **kwargs):
            pass

        def collect_serp(self, phrases, engine, top, *, errors=None):
            return {
                phrase: [
                    f"https://{host}/buy",
                    "https://independent.test/review",
                ]
                for phrase in phrases
            }

    monkeypatch.setattr("keyassort.collect.XmlRiverCollector", _Collector)
    urls = pipeline._reach_urls(["anything"])
    assert urls == ["https://independent.test/review"]


def test_an_unread_reach_source_leaves_the_corpus(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: ["https://new.example/pricing"]
    )
    monkeypatch.setattr(pipeline, "_capture_reach", lambda urls: ["new-source-id"])

    def failing_read(added):
        # Чтение упало: чекпоинта нет, источник в корпусе остаться не может.
        raise AuthoringBlocked("reading of new-source-id chunk 0 was not accepted")

    monkeypatch.setattr(pipeline, "_read_reach_sources", failing_read)
    pipeline.state["evidence"].append(
        {
            "evidenceId": "e99",
            "sourceVersionId": "new-source-id",
            "quote": "The free plan is $0.",
            "claimType": "source_claim",
        }
    )
    pipeline.reach(_hungry_payload())
    assert "new-source-id" not in pipeline.source_ids
    assert all(
        item["sourceVersionId"] != "new-source-id"
        for item in pipeline.state["evidence"]
    )
    # План строится: чекпоинт есть на каждый источник корпуса.
    assert len(pipeline.state["checkpoints"]) >= len(pipeline.source_ids)
    assert pipeline.state["runMetrics"]["reach"]["refusals"] == 1


def test_a_failed_capture_is_counted_as_a_refusal(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    # Поиск нашёл страницы, захват не дал источников (например, Jina 429).
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: ["https://new.example/pricing"]
    )
    monkeypatch.setattr(pipeline, "_capture_reach", lambda urls: [])
    pipeline.reach(_hungry_payload())
    metrics = pipeline.state["runMetrics"]["reach"]
    assert metrics["pages"] == 0
    assert metrics["refusals"] == 1


def test_the_board_carries_a_reach_line(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    monkeypatch.setattr(pipeline, "_reach_urls", lambda queries: [])
    pipeline.reach(_hungry_payload())
    pipeline._write_run_report()
    report = json.loads(
        (pipeline.root / "run-report.json").read_text(encoding="utf-8")
    )
    assert report["reach"]["queries"] == 1
    assert "Reach:" in (pipeline.root / "run-report.md").read_text(encoding="utf-8")


def test_the_same_queries_do_not_repeat_after_a_successful_pass(
    project, monkeypatch
) -> None:
    pipeline = _pipeline(project)
    searches: list[list[str]] = []
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: searches.append(queries) or []
    )
    monkeypatch.setattr(pipeline, "_read_reach_sources", lambda added: len(added))
    captured: list[list[str]] = []
    monkeypatch.setattr(
        pipeline, "_capture_reach", lambda urls: captured.pop(0) if captured else []
    )
    payload = _hungry_payload()
    pipeline.reach(payload)
    # Внешний отказ (страниц 0): тот же запрос на resume повторяется —
    # 429 у захвата преходящ, отказ не должен заморозить разрыв навсегда.
    pipeline.reach(payload)
    assert len(searches) == 2
    captured.append(["new-source-id"])
    pipeline.reach(payload)
    assert pipeline.state["runMetrics"]["reach"]["pages"] == 1
    # Удачный заход теми же запросами не повторяется (rX-r3d: 12 = 6+6).
    pipeline.reach(payload)
    assert len(searches) == 3
    assert pipeline.state["runMetrics"]["reach"]["queries"] == 3


class _RestartReader:
    """Читатель для тестов рестарта: одна успешная страница."""

    name = "jina"

    def capture(self, url):
        return {
            "status": "ok",
            "text": "Independent review body with pricing facts.",
            "raw_text": "Independent review body with pricing facts.",
            "title": "Independent review",
            "truncated": False,
            "finalUrl": url,
            "httpStatus": 200,
        }


def test_a_restart_does_not_reach_again_after_a_successful_pass(
    project, monkeypatch
) -> None:
    pipeline = _pipeline(project)
    # Рестарт после удачного захода: источники уже в корпусе, а набор запросов
    # мог измениться вместе с выросшим корпусом — повторный поиск не нужен.
    pipeline.state["reachSources"] = ["reach-source-id"]
    pipeline.state["runMetrics"] = {
        "reach": {"queries": 6, "pages": 1, "evidence": 0, "refusals": 0}
    }
    searches: list[list[str]] = []
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: searches.append(queries) or []
    )
    pipeline.reach(_hungry_payload())
    assert searches == []
    # Счётчик запросов не вырос: новый поиск не запускался.
    assert pipeline.state["runMetrics"]["reach"]["queries"] == 6


def test_a_reach_source_survives_a_process_restart(project, monkeypatch) -> None:
    pipeline = _pipeline(project)
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: ["https://new.example/pricing"]
    )
    monkeypatch.setattr(
        "keyassort.content_reach.JinaReaderProvider.from_env",
        classmethod(lambda cls: _RestartReader()),
    )

    def fake_read(added):
        # Чтение дошло до конца: чекпоинт полный, источник остаётся в корпусе.
        for source_id in added:
            pipeline.state.setdefault("checkpoints", {})[source_id] = {
                "complete": True
            }
        return len(added)

    monkeypatch.setattr(pipeline, "_read_reach_sources", fake_read)
    pipeline.reach(_hungry_payload())
    source_id = pipeline.state["reachSources"][0]
    assert source_id in pipeline.source_ids
    # Рестарт процесса: попытки reach нет в task.attempts, источник
    # восстанавливается из state — карта и корпус остаются совместимы
    # (rX-r2i: registered map evidence address does not resolve).
    restart = AuthoringPipeline(
        project, pipeline.task, transport=FakeChatTransport([])
    )
    assert source_id in restart.source_ids


def test_an_unread_reach_source_is_not_restored_by_a_restart(
    project, monkeypatch
) -> None:
    pipeline = _pipeline(project)
    before = list(pipeline.source_ids)
    monkeypatch.setattr(
        pipeline, "_reach_urls", lambda queries: ["https://new.example/pricing"]
    )
    monkeypatch.setattr(
        "keyassort.content_reach.JinaReaderProvider.from_env",
        classmethod(lambda cls: _RestartReader()),
    )
    monkeypatch.setattr(pipeline, "_read_reach_sources", lambda added: len(added))
    pipeline.reach(_hungry_payload())
    # Чтение не дошло до конца: источник выброшен и из корпуса, и из state.
    assert pipeline.state.get("reachSources") == []
    restart = AuthoringPipeline(
        project, pipeline.task, transport=FakeChatTransport([])
    )
    assert restart.source_ids == before
