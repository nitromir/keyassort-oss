"""Contracts for lossless source-body splitting."""

from __future__ import annotations

import hashlib

import pytest

from keyassort.content_reading import split_source


def test_fitting_unicode_body_keeps_character_offsets_and_utf8_digest() -> None:
    body = "Привет 🌍\r\n"

    assert split_source(body, lambda text, start: len(text) <= 10) == [
        {
            "index": 0,
            "start": 0,
            "end": 10,
            "text": body,
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        }
    ]


def test_adjacent_headings_are_greedily_grouped_without_splitting() -> None:
    body = "p\n# A\n## B\n### C\nz\n"

    chunks = split_source(body, lambda text, start: len(text) <= 13)

    assert [chunk["text"] for chunk in chunks] == [
        "p\n# A\n## B\n",
        "### C\nz\n",
    ]


def test_oversized_unicode_block_covers_every_character_repeatably() -> None:
    body = "# Заголовок\r\n" + "é🌍漢🙂ё" * 16 + "\n# Конец\nок"

    def fits(text: str, start: int) -> bool:
        return len(text) <= 7

    chunks = split_source(body, fits)

    assert len(chunks) > 2
    assert split_source(body, fits) == chunks
    assert "".join(chunk["text"] for chunk in chunks) == body
    assert any(len(chunk["text"].encode("utf-8")) > 7 for chunk in chunks)
    position = 0
    for index, chunk in enumerate(chunks):
        assert chunk["index"] == index
        assert chunk["start"] == position
        assert chunk["end"] > position
        assert chunk["text"] == body[chunk["start"] : chunk["end"]]
        assert fits(chunk["text"], chunk["start"])
        assert (
            chunk["sha256"] == hashlib.sha256(chunk["text"].encode("utf-8")).hexdigest()
        )
        position = chunk["end"]
    assert position == len(body)


def test_oversized_block_follows_a_fitting_heading_block() -> None:
    first = "# A\nok\n"
    body = first + "# B\n" + "雪" * 30

    chunks = split_source(body, lambda text, start: len(text) <= 10)

    assert chunks[0]["text"] == first
    assert "".join(chunk["text"] for chunk in chunks) == body
    assert all(len(chunk["text"]) <= 10 for chunk in chunks)


def test_empty_body_is_an_error() -> None:
    with pytest.raises(ValueError, match="empty"):
        split_source("", lambda text, start: True)


def test_unfittable_character_is_an_error() -> None:
    with pytest.raises(ValueError, match="offset 4"):
        split_source("safe🌍rest", lambda text, start: "🌍" not in text)


def test_nonmonotonic_fits_never_emits_an_unchecked_fragment() -> None:
    def fits(text: str, start: int) -> bool:
        return len(text) in (1, 3)

    chunks = split_source("abcdefg", fits)

    assert [chunk["text"] for chunk in chunks] == ["abc", "d", "efg"]
    assert all(fits(chunk["text"], chunk["start"]) for chunk in chunks)


def test_greedy_grouping_stops_at_first_failed_heading_combination() -> None:
    def fits(text: str, start: int) -> bool:
        return len(text) in (4, 12)

    chunks = split_source("# A\n# B\n# C\n", fits)

    assert [chunk["text"] for chunk in chunks] == ["# A\n", "# B\n", "# C\n"]


def test_setext_headings_create_block_boundaries() -> None:
    first = "Title\n=====\ntext\n\n"
    second = "Next\n----\nend\n"

    chunks = split_source(first + second, lambda text, start: len(text) <= 20)

    assert [chunk["text"] for chunk in chunks] == [first, second]


def test_fenced_code_headings_do_not_create_block_boundaries() -> None:
    first = "# A\n```\n# not a heading\n```\n"
    second = "# B\nend\n"

    def fits(text: str, start: int) -> bool:
        return len(text) <= len(first) and text != "# A\n```\n"

    chunks = split_source(first + second, fits)

    assert [chunk["text"] for chunk in chunks] == [first, second]


def test_cr_only_line_endings_keep_heading_boundaries() -> None:
    body = "intro\r# A\rx\r# B\ry"

    chunks = split_source(body, lambda text, start: len(text) <= 12)

    assert [chunk["text"] for chunk in chunks] == ["intro\r# A\rx\r", "# B\ry"]


def test_long_body_can_split_down_to_individual_unicode_characters() -> None:
    body = "а🌍漢" * 2000

    chunks = split_source(body, lambda text, start: len(text) == 1)

    assert len(chunks) == len(body)
    assert "".join(chunk["text"] for chunk in chunks) == body
    assert [chunk["start"] for chunk in chunks] == list(range(len(body)))
