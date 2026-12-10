"""Paragraph addresses and local retrieval contracts."""

from __future__ import annotations

import pytest

from keyassort.content_paragraphs import (
    ParagraphIndex,
    rank_paragraphs,
    rank_paragraphs_with_ranks,
)


def test_unicode_crlf_paragraphs_keep_original_addresses_and_heading_paths() -> None:
    body = (
        "# Тарифы 🌍\r\n\r\n"
        "## Бесплатно\r\n\r\n"
        "Цена $0\r\nup to 4 users\r\n\r\n"
        "### Таблица\r\n\r\n"
        "| Условие | Значение |\r\n| --- | --- |\r\n| Запись | ∞ |\r\n"
    )
    index = ParagraphIndex(
        [
            {
                "sourceVersionId": "version-a",
                "title": "Страница",
                "role": "primary",
                "body": body,
            }
        ]
    )

    assert index.body("version-a") == body
    paragraphs = index.paragraphs
    assert [item["paragraphId"] for item in paragraphs] == [1, 2, 3, 4, 5]
    assert [item["quote"] for item in paragraphs] == [
        "# Тарифы 🌍",
        "## Бесплатно",
        "Цена $0\r\nup to 4 users",
        "### Таблица",
        "| Условие | Значение |\r\n| --- | --- |\r\n| Запись | ∞ |",
    ]
    assert paragraphs[2]["headingPath"] == ["Тарифы 🌍", "Бесплатно"]
    assert paragraphs[4]["headingPath"] == ["Тарифы 🌍", "Бесплатно", "Таблица"]
    for item in paragraphs:
        assert item["sourceVersionId"] == "version-a"
        assert item["pageTitle"] == "Страница"
        assert item["sourceRole"] == "primary"
        assert body[item["start"] : item["end"]] == item["quote"]
    assert (
        ParagraphIndex(
            [
                {
                    "sourceVersionId": "version-a",
                    "title": "Страница",
                    "role": "primary",
                    "body": body,
                }
            ]
        ).paragraphs
        == paragraphs
    )


def test_markdown_headings_fences_and_content() -> None:
    body = (
        "# Plans\n\n"
        "*   ## Get Pro\nUnlimited users\n\n"
        "~~~\n## not a heading\n\nstill code\n~~~\n\n"
        "*   ## Start Free\nUp to 4 users\n\n"
        "**$0** user / month\n\n"
        "    *   Unlimited appointments\n    *   Accept payments\n\n"
        "Comparison\n==========\nSummary\n\n"
        "Copyright 2025\n"
    )
    index = ParagraphIndex(
        [
            {
                "sourceVersionId": "plans",
                "title": "Setmore",
                "role": "vendor",
                "body": body,
            }
        ]
    )
    by_quote = {item["quote"]: item for item in index.paragraphs}

    assert by_quote["Unlimited users"]["headingPath"] == ["Plans", "Get Pro"]
    assert by_quote["~~~\n## not a heading"]["headingPath"] == ["Plans", "Get Pro"]
    assert by_quote["Up to 4 users"]["headingPath"] == ["Plans", "Start Free"]
    assert by_quote["**$0** user / month"]["headingPath"] == ["Plans", "Start Free"]
    assert by_quote["    *   Unlimited appointments"]["headingPath"] == [
        "Plans",
        "Start Free",
    ]
    assert by_quote["    *   Accept payments"]["headingPath"] == ["Plans", "Start Free"]
    assert by_quote["Summary"]["headingPath"] == ["Comparison"]
    assert "Copyright 2025" in by_quote
    assert all(
        body[item["start"] : item["end"]] == item["quote"] for item in index.paragraphs
    )


def test_search_finds_unregistered_setmore_free_plan_and_its_conditions() -> None:
    body = (
        "# Plans\n\n"
        "*   ## Get Pro\nUnlimited users\n\n"
        "**$5** user / month\n\n"
        "    *   Unlimited appointments\n    *   Priority support\n\n"
        "*   ## Start Free\nUp to 4 users\n\n"
        "**$0** user / month\n\n"
        "[Start FREE](https://example.test)\n\n"
        "    *   Unlimited appointments\n    *   Accept payments\n"
    )
    index = ParagraphIndex(
        [
            {
                "sourceVersionId": "setmore-v1",
                "title": "Setmore",
                "role": "vendor",
                "body": body,
            }
        ]
    )

    results = index.search(
        "Setmore Start Free $0 up to 4 users Unlimited appointments", limit=8
    )
    free = [item for item in results if item["headingPath"][-1] == "Start Free"]
    assert {
        "Up to 4 users",
        "**$0** user / month",
        "    *   Unlimited appointments",
    } <= {item["quote"] for item in free}
    assert [item["rank"] for item in results] == list(range(1, len(results) + 1))
    assert all(body[item["start"] : item["end"]] == item["quote"] for item in results)

    appointments = next(
        item for item in free if "Unlimited appointments" in item["quote"]
    )
    around = index.context(
        ("setmore-v1", appointments["paragraphId"]), before=3, after=1
    )
    assert [item["quote"] for item in around] == [
        "Up to 4 users",
        "**$0** user / month",
        "[Start FREE](https://example.test)",
        "    *   Unlimited appointments",
        "    *   Accept payments",
    ]


def test_search_indexes_title_heading_and_unicode() -> None:
    index = ParagraphIndex(
        [
            {
                "sourceVersionId": "z",
                "title": "Café",
                "role": "vendor",
                "body": "## Price\n\nStraße café",
            },
            {
                "sourceVersionId": "a",
                "title": "Café",
                "role": "review",
                "body": "## Other\n\nStraße café",
            },
        ]
    )

    assert index.search("missing") == []
    tied = [
        item
        for item in index.search("strasse cafe\u0301")
        if item["quote"] == "Straße café"
    ]
    assert [item["sourceVersionId"] for item in tied] == ["a", "z"]
    price = index.search("price strasse")
    assert price[0]["sourceVersionId"] == "z"
    assert price[0]["quote"] == "Straße café"
    assert index.search("CAFE\u0301")


def test_rrf_deduplicates_per_search_and_preserves_individual_ranks() -> None:
    a, b, c = ("a", 1), ("b", 3), ("c", 2)
    rankings = [[b, b, a], [a, c, b], [c, c]]

    assert rank_paragraphs(rankings, limit=3) == [a, c, b]
    details = rank_paragraphs_with_ranks(rankings, limit=2)
    assert [(row["sourceVersionId"], row["paragraphId"]) for row in details] == [a, c]
    assert [row["ranks"] for row in details] == [[2, 1, None], [None, 2, 1]]
    assert [row["rank"] for row in details] == [1, 2]
    assert details[0]["score"] == pytest.approx(1 / 62 + 1 / 61)
    assert rank_paragraphs(iter(rankings), limit=3, rrf_k=10) == [a, c, b]


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 1, "rrf_k": 0}])
def test_rrf_rejects_nonpositive_limits(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        rank_paragraphs([[("v", 1)]], **kwargs)


def test_bm25f_title_weight_and_saturation_follow_field_normalization() -> None:
    index = ParagraphIndex(
        [
            {
                "sourceVersionId": "z",
                "title": "needle",
                "role": "vendor",
                "body": "needle",
            },
            {"sourceVersionId": "a", "title": "", "role": "review", "body": "needle"},
        ]
    )
    results = index.search("needle")
    assert [row["sourceVersionId"] for row in results] == ["z", "a"]
    assert results[1]["score"] == pytest.approx(0.1823215567939546)
    assert results[0]["score"] > results[1]["score"]
    assert index.search("needle needle") == results


def test_all_nonblank_characters_are_indexed_without_merging_source_addresses() -> None:
    body = "# Free\r\n\r\n  $0\r\n\r\n## Pro\r\n\r\n  $0\r\n\r\n© 2025\r\n"
    sources = [
        {"sourceVersionId": "v1", "title": "A", "role": "vendor", "body": body},
        {"sourceVersionId": "v2", "title": "B", "role": "review", "body": body},
    ]
    index = ParagraphIndex(sources)
    records = [item for item in index.paragraphs if item["sourceVersionId"] == "v1"]
    covered = {
        position for item in records for position in range(item["start"], item["end"])
    }
    assert all(
        character.isspace() or position in covered
        for position, character in enumerate(body)
    )
    prices = [item for item in index.search("0") if item["quote"] == "  $0"]
    assert len(prices) == 4
    assert {
        (item["sourceVersionId"], tuple(item["headingPath"])) for item in prices
    } == {
        ("v1", ("Free",)),
        ("v1", ("Free", "Pro")),
        ("v2", ("Free",)),
        ("v2", ("Free", "Pro")),
    }
    assert sorted(
        index.paragraphs,
        key=lambda item: (item["sourceVersionId"], item["paragraphId"]),
    ) == sorted(
        ParagraphIndex(reversed(sources)).paragraphs,
        key=lambda item: (item["sourceVersionId"], item["paragraphId"]),
    )


def test_list_items_have_individual_addresses_and_keep_continuations() -> None:
    body = "# Benefits\r\n\r\n- First\r\n  details\r\n- Second\r\n\r\n| A | B |\r\n|---|---|\r\n"
    index = ParagraphIndex(
        [{"sourceVersionId": "v", "title": "", "role": "vendor", "body": body}]
    )

    assert [item["quote"] for item in index.paragraphs] == [
        "# Benefits",
        "- First\r\n  details",
        "- Second",
        "| A | B |\r\n|---|---|",
    ]
    assert all(
        body[item["start"] : item["end"]] == item["quote"] for item in index.paragraphs
    )


def test_invalid_sources_context_and_search_limits_fail_loudly() -> None:
    source = {"sourceVersionId": "v1", "title": "A", "role": "vendor", "body": "text"}
    with pytest.raises(ValueError, match="duplicate"):
        ParagraphIndex([source, source])
    with pytest.raises(ValueError, match="sourceVersionId"):
        ParagraphIndex([{**source, "sourceVersionId": ""}])
    index = ParagraphIndex([source])
    with pytest.raises(KeyError):
        index.context(("v1", 2))
    with pytest.raises(ValueError):
        index.context(("v1", 1), before=-1)
    with pytest.raises(ValueError):
        index.search("text", limit=0)
    assert ParagraphIndex([]).search("anything") == []


def test_card_returns_the_lines_of_one_tariff_block_only() -> None:
    body = (
        "# Pricing\r\n\r\n"
        "## Start Free\r\n\r\n"
        "Up to 4 users\r\n\r\n"
        "$0 per month\r\n\r\n"
        "## Get Pro\r\n\r\n"
        "$9 per user\r\n"
    )
    index = ParagraphIndex(
        [
            {
                "sourceVersionId": "v1",
                "title": "Setmore Pricing",
                "role": "vendor",
                "body": body,
            }
        ]
    )

    card = index.card(("v1", 4))
    assert [item["paragraphId"] for item in card] == [2, 3, 4]
    assert [item["quote"] for item in card] == [
        "## Start Free",
        "Up to 4 users",
        "$0 per month",
    ]
    # The neighbouring card is a different owner and stays out of this one.
    neighbour = index.card(("v1", 6))
    assert [item["paragraphId"] for item in neighbour] == [5, 6]
    assert [item["quote"] for item in neighbour] == ["## Get Pro", "$9 per user"]
    assert all(body[item["start"] : item["end"]] == item["quote"] for item in card)
    with pytest.raises(KeyError):
        index.card(("v1", 99))
    with pytest.raises(KeyError):
        index.card(("missing", 1))
