"""Acceptance A1-A3 from the rewrite spec, on the saved r5 corpus."""

import json
from pathlib import Path

import pytest

from keyassort.content_authoring import AuthoringPipeline
from keyassort.content_cards import TariffCardIndex
from keyassort.content_llm import FakeChatTransport

R5 = Path(
    "C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82"
    "/vikna-apk/review-checks/real-base-e2e/r5/real-base.kap.content/sources"
)
SETMORE = "07465d9b854b9541148d06bce84434b2"
# Document lines of the Free card, as the saved Setmore body numbers them.
FREE_LINES = (228, 229, 231, 235)

needs_corpus = pytest.mark.skipif(
    not (R5 / SETMORE / "clean.md").exists(),
    reason="saved r5 corpus is not present",
)


def _bodies() -> dict[str, str]:
    return {
        path.parent.name: path.read_bytes().decode("utf-8")
        for path in R5.glob("*/clean.md")
    }


@needs_corpus
def test_a1_the_free_card_is_found_by_product_without_a_text_hint() -> None:
    bodies = _bodies()
    index = TariffCardIndex(
        [
            {
                "sourceVersionId": source_id,
                "title": "Setmore" if source_id == SETMORE else "Independent review",
                "role": "vendor" if source_id == SETMORE else "independent",
                "body": body,
                "capturedAt": "2026-12-08T17:06:29+00:00",
            }
            for source_id, body in bodies.items()
        ]
    )
    cards = index.find("Setmore", "free", limit=2)
    assert cards, "the free card must be found by the product name alone"
    free = cards[0]
    starts = [line["start"] for line in free["lines"]]
    body = bodies[SETMORE]
    lines = {body.count("\n", 0, start) + 1 for start in starts}
    assert set(FREE_LINES) <= lines, (sorted(lines), FREE_LINES)
    assert len({line["cardId"] for line in free["lines"]}) == 1
    # The neighbouring Pro card owns its own "Unlimited appointments".
    pro = [card for card in index.cards("Setmore") if card["cardId"] != free["cardId"]]
    assert pro, "the Get Pro card must stay a different owner"


@needs_corpus
def test_a1_the_pipeline_shows_the_card_lines_as_addresses(project) -> None:
    bodies = _bodies()
    pipeline = AuthoringPipeline.__new__(AuthoringPipeline)
    pipeline.source_ids = list(bodies)
    pipeline._paragraphs = None
    pipeline._cards = None
    pipeline.transport = FakeChatTransport([])
    pipeline.state = {}
    pipeline.sources = type("S", (), {})()
    pipeline._ready_body = lambda source_id: bodies[source_id]  # type: ignore[method-assign]
    pipeline._source_meta = lambda source_id: {  # type: ignore[method-assign]
        "title": "Setmore" if source_id == SETMORE else "Review",
        "capturedAt": "2026-12-08T17:06:29+00:00",
        "finalUrl": "https://setmore.com/pricing",
    }
    pipeline._source_products = lambda source_id: (["Setmore"] if source_id == SETMORE else [])  # type: ignore[method-assign]
    section = {"sectionId": "s4", "product": "Setmore", "conditions": ["free"]}
    blocks, shown = pipeline._card_candidates(section, {})
    assert blocks, "the named product must yield its card"
    addresses = {address for address in shown if address[0] == SETMORE}
    paragraphs = {
        int(line.split(" p", 1)[1].split("]")[0])
        for block in blocks
        for line in block.splitlines()
        if line.startswith("[" + SETMORE)
    }
    assert len(addresses) >= 4
    assert "Unlimited appointments" in " ".join(blocks)
    assert any(block.startswith("CARD Setmore — Start Free") for block in blocks)
    # The captured date travels with the card.
    assert "2026-12-08" in blocks[0]
    assert paragraphs