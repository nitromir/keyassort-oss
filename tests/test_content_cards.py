"""Tariff cards found by the program, not by the model (П1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keyassort.content_cards import TariffCardIndex

# Saved r5 corpus, written outside this repository by the paid run.
_SOURCES = (
    Path(__file__).resolve().parents[2]
    / "vikna-apk"
    / "review-checks"
    / "real-base-e2e"
    / "r5"
    / "real-base.kap.content"
    / "sources"
)
_SETMORE = _SOURCES / "07465d9b854b9541148d06bce84434b2"

_PLANS = (
    "# Plans\n\n"
    "Intro text without money\n\n"
    "*   ## Get Pro \n"
    "Unlimited users\n\n"
    "**$12 and $5**user / month\n\n"
    "    *   Unlimited appointments\n"
    "    *   2-way calendar sync\n\n"
    "*   ## Start Free \n"
    "Up to 4 users\n\n"
    "**$0**user / month\n\n"
    "    *   Unlimited appointments\n"
    "    *   Accept payments\n"
)


def _source(body: str, **overrides: object) -> dict:
    source = {
        "sourceVersionId": "version-plans",
        "title": "Acme Scheduling",
        "role": "vendor",
        "body": body,
        "capturedAt": "2026-12-08T17:06:29+00:00",
    }
    source.update(overrides)
    return source


def test_nested_heading_list_items_become_separate_cards() -> None:
    index = TariffCardIndex([_source(_PLANS)])
    cards = index.cards()

    assert [card["title"] for card in cards] == ["Get Pro", "Start Free"]
    assert [card["product"] for card in cards] == ["Acme Scheduling"] * 2
    assert [card["level"] for card in cards] == [2, 2]
    assert [card["capturedAt"] for card in cards] == ["2026-12-08T17:06:29+00:00"] * 2
    assert [card["sourceRole"] for card in cards] == ["vendor"] * 2

    free = cards[1]
    assert [line["text"] for line in free["lines"]] == [
        "*   ## Start Free ",
        "Up to 4 users",
        "**$0**user / month",
        "    *   Unlimited appointments",
        "    *   Accept payments",
    ]
    assert [line["kind"] for line in free["lines"]] == [
        "heading",
        "users",
        "price",
        "quota",
        "feature",
    ]
    assert [line["line"] for line in free["lines"]] == [13, 14, 16, 18, 19]
    assert [item["text"].strip() for item in free["users"]] == ["Up to 4 users"]
    assert [item["text"].strip() for item in free["price"]] == ["**$0**user / month"]
    assert [item["line"] for item in free["quota"]] == [18]

    pro = cards[0]
    assert [item["line"] for item in pro["quota"]] == [10]
    assert pro["quota"][0]["text"] == free["quota"][0]["text"]
    assert pro["quota"][0]["start"] != free["quota"][0]["start"]
    assert pro["cardId"] != free["cardId"]
    assert [line["cardId"] for line in free["lines"]] == [free["cardId"]] * 5

    assert index.cards() == TariffCardIndex([_source(_PLANS)]).cards()


def test_every_address_is_an_exact_half_open_slice_of_the_same_body() -> None:
    index = TariffCardIndex([_source(_PLANS)])
    body = index.body("version-plans")

    assert body == _PLANS
    for card in index.cards():
        assert body[card["start"] : card["end"]] == card["text"]
        assert 0 <= card["start"] < card["end"] <= len(body)
        lines = card["lines"]
        assert card["start"] == lines[0]["start"]
        assert card["end"] == lines[-1]["end"]
        for line in lines:
            assert body[line["start"] : line["end"]] == line["text"]
            assert line["cardId"] == card["cardId"]
        for earlier, later in zip(lines, lines[1:]):
            assert earlier["end"] <= later["start"]


def test_crlf_deeper_headings_and_fences_keep_offsets_and_line_numbers() -> None:
    body = (
        "# Pricing\r\n\r\n"
        "## Plans\r\n\r\n"
        "### Free\r\n"
        "$0\r\n"
        "Up to 2 users\r\n\r\n"
        "### Pro\r\n"
        "$19\r\n"
        "100 records\r\n\r\n"
        "~~~\r\n"
        "## not a card\r\n"
        "~~~\r\n\r\n"
        "## FAQ\r\n"
        "No prices here\r\n"
    )
    index = TariffCardIndex([_source(body, sourceVersionId="version-crlf")])
    cards = index.cards()

    assert [card["title"] for card in cards] == ["Free", "Pro"]
    assert [card["level"] for card in cards] == [3, 3]
    assert [line["line"] for line in cards[0]["lines"]] == [5, 6, 7]
    assert [line["kind"] for line in cards[0]["lines"]] == ["heading", "price", "users"]
    assert [line["text"] for line in cards[1]["lines"]] == [
        "### Pro",
        "$19",
        "100 records",
    ]
    assert [line["kind"] for line in cards[1]["lines"]] == ["heading", "price", "quota"]
    for card in cards:
        assert "\r\n" in card["text"]
        for line in card["lines"]:
            assert "\r" not in line["text"]
            assert body[line["start"] : line["end"]] == line["text"]
    assert index.find("Acme", "not") == []
    assert index.find("Acme", "card") == []


def test_a_bare_claim_is_not_a_plan() -> None:
    body = "## Impact\n2,237,763 trees planted\n\n## Business\n$29\n100 records\n"
    index = TariffCardIndex([_source(body, sourceVersionId="version-claim")])

    assert [
        (card["title"], [line["line"] for line in card["lines"]])
        for card in (index.cards())
    ] == [("Business", [4, 5, 6])]


def test_find_prefers_the_tariff_title_over_a_body_mention_of_the_condition() -> None:
    body = _PLANS.replace(
        "    *   2-way calendar sync\n",
        "    *   2-way calendar sync\n"
        "annual billing - free plan $0 per month, pro plan $5 per user\n",
    )
    index = TariffCardIndex([_source(body)])

    found = index.find("Acme", "free")

    assert [card["title"] for card in found] == ["Start Free", "Get Pro"]
    assert [card["conditionMatch"] for card in found] == ["title", "body"]
    free, trapped = found
    annual = [line["line"] for line in trapped["price"] if "annual" in line["text"]]
    assert annual == [12]
    assert trapped["cardId"] != free["cardId"]
    assert free["quota"][0]["start"] not in [line["start"] for line in trapped["lines"]]

    pro_titles = [card["title"] for card in index.find("Acme scheduling", "pro")]
    assert pro_titles == ["Get Pro"]
    assert index.find("Other", "free") == []
    assert [card["title"] for card in index.find("Acme", "", limit=1)] == ["Get Pro"]
    assert [card["title"] for card in index.cards("Acme")] == ["Get Pro", "Start Free"]
    assert index.cards(["Other", "Acme"]) == index.cards("Acme")
    assert index.cards([]) == index.cards()


def test_index_rejects_ambiguous_sources_and_bad_arguments() -> None:
    source = _source(_PLANS)
    with pytest.raises(ValueError):
        TariffCardIndex([source, source])
    with pytest.raises(ValueError):
        TariffCardIndex([{**source, "body": None}])
    with pytest.raises(ValueError):
        TariffCardIndex([{**source, "sourceVersionId": ""}])
    with pytest.raises(ValueError):
        TariffCardIndex([{**source, "capturedAt": 1}])
    empty = TariffCardIndex([])
    assert empty.cards() == []
    assert empty.find("Acme", "free") == []
    index = TariffCardIndex([source])
    with pytest.raises(ValueError):
        index.find("", "free")
    with pytest.raises(ValueError):
        index.find("Acme", "free", limit=0)
    with pytest.raises(ValueError):
        index.cards("  ")
    assert TariffCardIndex([_source("No headings at all\n")]).cards() == []


def test_saved_setmore_cards_keep_owner_and_capture_date() -> None:
    if not (_SETMORE / "clean.md").is_file():
        pytest.skip("saved r5 Setmore body is not present")
    meta = json.loads((_SETMORE / "meta.json").read_text(encoding="utf-8"))
    body = (_SETMORE / "clean.md").read_bytes().decode("utf-8")
    index = TariffCardIndex(
        [
            {
                "sourceVersionId": meta["sourceVersionId"],
                "title": meta["title"],
                "role": "vendor",
                "body": body,
                "capturedAt": meta["capturedAt"],
            }
        ]
    )

    found = index.find("Setmore", "free")
    free = found[0]
    assert free["title"] == "Start Free"
    assert free["conditionMatch"] == "title"
    assert free["capturedAt"] == meta["capturedAt"]

    by_number = {line["line"]: line for line in free["lines"]}
    expected = {
        228: ("heading", "*   ## Start Free"),
        229: ("users", "Up to 4 users"),
        231: ("price", "**$0**user / month"),
        235: ("quota", "    *   Unlimited appointments"),
    }
    for number, (kind, text) in expected.items():
        assert by_number[number]["kind"] == kind
        assert by_number[number]["text"].strip() == text.strip()
        assert (
            body[by_number[number]["start"] : by_number[number]["end"]]
            == (by_number[number]["text"])
        )
        assert by_number[number]["cardId"] == free["cardId"]
    assert [item["line"] for item in free["price"]] == [231]
    assert [item["line"] for item in free["users"]] == [229]
    assert [item["line"] for item in free["quota"]] == [235]

    pro = index.find("Setmore", "pro")[0]
    assert pro["title"] == "Get Pro"
    assert pro["conditionMatch"] == "title"
    assert pro["cardId"] != free["cardId"]
    pro_quota = [(line["line"], line["text"]) for line in pro["quota"]]
    assert pro_quota == [(211, "    *   Unlimited appointments")]
    assert pro["quota"][0]["start"] != free["quota"][0]["start"]
    assert pro["quota"][0]["start"] not in [line["start"] for line in free["lines"]]
    assert "Start Free" not in [card["title"] for card in index.find("Setmore", "pro")]
