"""Local paragraph addresses and lexical retrieval for retained source bodies."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping


_LINES = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$")
_CONTAINER = re.compile(r"^ {0,3}(?:(?:>[ \t]?|(?:[-+*]|\d{1,9}[.)])[ \t]+) {0,3})*")
_HEADING = re.compile(r"^(#{1,6})(?:[ \t]+(.*)|$)")
_SETEXT = re.compile(r"^(=+|-+)[ \t]*$")
_LIST_ITEM = re.compile(r"^[ \t]*(?:>[ \t]?)*[ \t]*(?:[-+*]|\d{1,9}[.)])[ \t]+")
_FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")


def _terms(text: str) -> list[str]:
    words = []
    word = ""
    for character in unicodedata.normalize("NFKC", text).casefold():
        if unicodedata.category(character)[0] in "LMN":
            word += character
        elif word:
            words.append(word)
            word = ""
    if word:
        words.append(word)
    return words


# shortcut: deeply nested Markdown and HTML need a full parser when their heading context matters.
class ParagraphIndex:
    """Index source dictionaries without changing their decoded bodies.

    Each source supplies sourceVersionId, title, role, and body as strings.
    Read clean.md with read_bytes().decode("utf-8") to preserve line endings.
    Paragraph ids are one-based within each source version; offsets are Python
    Unicode character indices into that exact body, with an exclusive end.
    """

    def __init__(self, sources: Iterable[Mapping[str, str]]) -> None:
        self._bodies: dict[str, str] = {}
        self._paragraphs: list[dict] = []
        for source in sources:
            source_id = source.get("sourceVersionId")
            title = source.get("title")
            role = source.get("role")
            body = source.get("body")
            if (
                not isinstance(source_id, str)
                or not source_id
                or not isinstance(title, str)
                or not isinstance(role, str)
                or not isinstance(body, str)
            ):
                raise ValueError(
                    "sourceVersionId, title, role, and body must be strings"
                )
            if source_id in self._bodies:
                raise ValueError("duplicate sourceVersionId")
            self._bodies[source_id] = body
            self._index_source(source_id, title, role, body)

        self._by_source: dict[str, list[dict]] = {
            source_id: [] for source_id in self._bodies
        }
        self._fields: list[tuple[Counter, ...]] = []
        self._document_frequency: Counter = Counter()
        lengths = [0, 0, 0]
        for item in self._paragraphs:
            self._by_source[item["sourceVersionId"]].append(item)
            fields = tuple(
                Counter(_terms(text))
                for text in (
                    item["pageTitle"],
                    item["headingPath"][-1] if item["headingPath"] else "",
                    item["quote"],
                )
            )
            self._fields.append(fields)
            self._document_frequency.update(set().union(*fields))
            for index, field in enumerate(fields):
                lengths[index] += sum(field.values())
        count = len(self._paragraphs)
        self._averages = [length / count if count else 0 for length in lengths]

    def _index_source(self, source_id: str, title: str, role: str, body: str) -> None:
        headings: list[tuple[int, str]] = []
        start = end = None
        paragraph_id = 0

        def flush() -> None:
            nonlocal start, end, paragraph_id
            if start is not None and end is not None:
                paragraph_id += 1
                self._paragraphs.append(
                    {
                        "sourceVersionId": source_id,
                        "paragraphId": paragraph_id,
                        "pageTitle": title,
                        "headingPath": [text for _, text in headings],
                        "sourceRole": role,
                        "start": start,
                        "end": end,
                        "quote": body[start:end],
                    }
                )
            start = end = None

        fence = ""
        for match in _LINES.finditer(body):
            line = match.group().rstrip("\r\n")
            content = line[_CONTAINER.match(line).end() :]
            marker = _FENCE.match(content)
            if fence:
                if line.strip():
                    if start is None:
                        start = match.start()
                    end = match.start() + len(line)
                else:
                    flush()
                if (
                    marker
                    and marker[1][0] == fence[0]
                    and len(marker[1]) >= len(fence)
                    and not marker[2].strip()
                ):
                    fence = ""
                    flush()
                continue
            if not line.strip():
                flush()
                continue
            if marker and (marker[1][0] != "`" or "`" not in marker[2]):
                flush()
                fence = marker[1]
                start, end = match.start(), match.start() + len(line)
                continue
            heading = _HEADING.match(content)
            underline = _SETEXT.fullmatch(content)
            if heading or (underline and start is not None):
                if heading:
                    flush()
                    level = len(heading[1])
                    text = re.sub(r"[ \t]+#+[ \t]*$", "", heading[2] or "").strip()
                    start, end = match.start(), match.start() + len(line)
                else:
                    level = 1 if underline[1][0] == "=" else 2
                    text = " ".join(body[start:end].split())
                    end = match.start() + len(line)
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, text))
                flush()
            else:
                if _LIST_ITEM.match(line):
                    flush()
                if start is None:
                    start = match.start()
                end = match.start() + len(line)
        flush()

    @property
    def paragraphs(self) -> list[dict]:
        """Return source-order records; changing them cannot change the index."""
        return [
            {**item, "headingPath": item["headingPath"][:]} for item in self._paragraphs
        ]

    def body(self, source_version_id: str) -> str:
        """Return the original body; unknown versions raise KeyError."""
        return self._bodies[source_version_id]

    def context(
        self, address: tuple[str, int], *, before: int = 1, after: int = 1
    ) -> list[dict]:
        """Return the addressed paragraph and its source-local neighbors."""
        if type(before) is not int or type(after) is not int or before < 0 or after < 0:
            raise ValueError("context sizes must be nonnegative integers")
        source_id, paragraph_id = address
        paragraphs = self._by_source[source_id]
        if type(paragraph_id) is not int or not 1 <= paragraph_id <= len(paragraphs):
            raise KeyError(address)
        start = max(0, paragraph_id - 1 - before)
        end = paragraph_id + after
        return [
            {**item, "headingPath": item["headingPath"][:]}
            for item in paragraphs[start:end]
        ]

    def card(self, address: tuple[str, int]) -> list[dict]:
        """Return the paragraphs of the block that owns this address.

        A pricing card is the run of paragraphs under one heading, so the plan
        name, its price and its limits are read as one owner and never mixed
        with the neighbouring card.
        """
        source_id, paragraph_id = address
        paragraphs = self._by_source[source_id]
        if type(paragraph_id) is not int or not 1 <= paragraph_id <= len(paragraphs):
            raise KeyError(address)
        index = paragraph_id - 1
        path = paragraphs[index]["headingPath"]
        start = index
        while start > 0 and paragraphs[start - 1]["headingPath"] == path:
            start -= 1
        end = index + 1
        while end < len(paragraphs) and paragraphs[end]["headingPath"] == path:
            end += 1
        return [
            {**item, "headingPath": item["headingPath"][:]}
            for item in paragraphs[start:end]
        ]

    def within(self, source_version_id: str, start: int, end: int) -> list[dict]:
        """Return paragraphs overlapping [start, end) of one source version.

        A reading chunk needs the addresses it actually contains; an unknown
        version raises KeyError like context() does.
        """
        paragraphs = self._by_source[source_version_id]
        return [
            {**item, "headingPath": item["headingPath"][:]}
            for item in paragraphs
            if item["start"] < end and item["end"] > start
        ]

    def search(self, query: str, *, limit: int = 20) -> list[dict]:
        """Rank matching paragraphs with BM25F and return one-based ranks.

        Tokenization uses Unicode NFKC and case folding, without stemming or
        semantic inference. Weights are 1.0/1.5/1.0 for title/heading/body;
        k1=1.2 and b=0.75. Ties sort by the original paragraph address.
        """
        if type(limit) is not int or limit <= 0:
            raise ValueError("limit must be a positive integer")
        terms = sorted(set(_terms(query)))
        count = len(self._paragraphs)
        scored = []
        for item, fields in zip(self._paragraphs, self._fields):
            score = 0.0
            for term in terms:
                frequency = 0.0
                for field, average, weight in zip(
                    fields, self._averages, (1.0, 1.5, 1.0)
                ):
                    if average and term in field:
                        normalization = 0.25 + 0.75 * sum(field.values()) / average
                        frequency += weight * field[term] / normalization
                if frequency:
                    document_frequency = self._document_frequency[term]
                    idf = math.log1p(
                        (count - document_frequency + 0.5) / (document_frequency + 0.5)
                    )
                    score += idf * (2.2 * frequency) / (1.2 + frequency)
            if score:
                scored.append((score, item))
        scored.sort(
            key=lambda pair: (
                -pair[0],
                pair[1]["sourceVersionId"],
                pair[1]["paragraphId"],
            )
        )
        return [
            {
                **item,
                "headingPath": item["headingPath"][:],
                "score": score,
                "rank": rank,
            }
            for rank, (score, item) in enumerate(scored[:limit], start=1)
        ]


def rank_paragraphs_with_ranks(
    rankings: Iterable[Iterable[tuple[str, int]]], *, limit: int, rrf_k: float = 60
) -> list[dict]:
    """Fuse address rankings and retain each input rank (None means absent)."""
    if type(limit) is not int or limit <= 0 or rrf_k <= 0 or not math.isfinite(rrf_k):
        raise ValueError("positive ranking limits required")
    lists = [list(dict.fromkeys(ranking)) for ranking in rankings]
    ranks: dict[tuple[str, int], list[int | None]] = {}
    for list_index, ranking in enumerate(lists):
        for rank, address in enumerate(ranking, start=1):
            ranks.setdefault(address, [None] * len(lists))[list_index] = rank
    scores = {
        address: sum(1 / (rrf_k + rank) for rank in per_list if rank is not None)
        for address, per_list in ranks.items()
    }
    ordered = sorted(scores, key=lambda address: (-scores[address], address))[:limit]
    return [
        {
            "sourceVersionId": address[0],
            "paragraphId": address[1],
            "score": scores[address],
            "ranks": ranks[address],
            "rank": rank,
        }
        for rank, address in enumerate(ordered, start=1)
    ]


def rank_paragraphs(
    rankings: Iterable[Iterable[tuple[str, int]]], *, limit: int, rrf_k: float = 60
) -> list[tuple[str, int]]:
    """Return RRF-ordered original addresses, as in the authoring contract."""
    return [
        (item["sourceVersionId"], item["paragraphId"])
        for item in rank_paragraphs_with_ranks(rankings, limit=limit, rrf_k=rrf_k)
    ]
