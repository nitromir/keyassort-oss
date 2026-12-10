"""Deterministic tariff-card index over retained clean.md bodies.

П1: the program finds tariff cards, the model only attributes them. Nothing
here calls a model, reads project state or touches the network; a list of
{"sourceVersionId", "title", "role", "body"} dictionaries (plus the optional
"capturedAt" the pipeline already keeps) is the whole input.

A card is a heading that owns at least one price or seat-count line, together
with every line up to the next heading of the same or a higher level: a bare
allowance claim ("2,237,763 trees planted") marks a claim, not a plan.
Headings appear both as ATX lines ("## Start Free") and inside list items
("*   ## Start Free"), and both forms are read.

Every address is a half-open [start, end) Python character range into the
decoded body, and body[start:end] is returned unchanged. Line numbers are
one-based and physical, so a card can be checked against the saved file by eye.

Typical use::

    index = TariffCardIndex(sources)
    free = index.find("Setmore", "free")[0]      # owner, lines, capture date
    cards = index.cards("Setmore")               # every card of a product
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping

_LINES = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$")
_CONTAINER = re.compile(r"^(?:[ \t]*(?:>[ \t]?|(?:[-+*]|\d{1,9}[.)])[ \t]+))+")
_HEADING = re.compile(r"^(#{1,6})(?:[ \t]+(.*)|$)")
_CLOSING = re.compile(r"[ \t]+#+[ \t]*$")
_FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
_LIST_ITEM = re.compile(r"^[ \t]*(?:>[ \t]?)*[ \t]*(?:[-+*]|\d{1,9}[.)])[ \t]+")
# Money is a currency sign or a currency code bound to a number, so "free" in
# prose is not a price line.
_MONEY = re.compile(
    r"[$€£¥₽₴₸]\s?\d|\d[\d.,]*\s?(?:usd|eur|gbp|rub|uah|kzt)\b"
    r"|\b(?:usd|eur|gbp|rub|uah|kzt)\s?\d",
    re.IGNORECASE,
)
_USERS = re.compile(r"\b(?:users?|seats?)\b", re.IGNORECASE)
# A count or an explicit "unlimited" opens the line and names the allowance,
# so "2-way calendar sync" is a feature while "100 records" is a limit.
_QUOTA = re.compile(r"^(?:up to[ \t]+)?(?:unlimited|\d[\d.,]*)[ \t]+\S", re.IGNORECASE)
_TARIFF = ("price", "users", "quota")
_PROOF = ("price", "users")


def _terms(text: str) -> list[str]:
    """Split text into NFKC case-folded words; no stemming, no synonyms."""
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


def _kind(content: str, text: str) -> str:
    """Name what a card line carries: price, users, quota, feature or text."""
    if _MONEY.search(content):
        return "price"
    if _USERS.search(content):
        return "users"
    if _QUOTA.match(content):
        return "quota"
    return "feature" if _LIST_ITEM.match(text) else "text"


def _scan(body: str) -> list[dict]:
    """Return one record per physical line: offsets, text, container, heading."""
    records: list[dict] = []
    fence = ""
    for number, match in enumerate(_LINES.finditer(body), start=1):
        raw = match.group()
        text = raw.rstrip("\r\n")
        # The classifier reads the words after the list and quote markers;
        # the raw text keeps its prefix, so body[start:end] stays unchanged.
        container = _CONTAINER.match(text)
        content = (text[container.end() :] if container else text).strip(" \t")
        marker = _FENCE.match(content)
        heading = None
        code = bool(fence)
        if fence:
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= len(fence)
                and not marker.group(2).strip()
            ):
                fence = ""
        elif marker and (marker.group(1)[0] != "`" or "`" not in marker.group(2)):
            fence = marker.group(1)
            code = True
        elif text.strip():
            atx = _HEADING.match(content)
            if atx:
                heading = (
                    len(atx.group(1)),
                    _CLOSING.sub("", atx.group(2) or "").strip(),
                )
        records.append(
            {
                "line": number,
                "start": match.start(),
                "end": match.start() + len(text),
                "text": text,
                "content": content,
                "heading": heading,
                "code": code,
            }
        )
    return records


def _carries(record: Mapping[str, object]) -> bool:
    """Blank lines and fenced code are not part of a card."""
    return bool(record["text"].strip()) and not record["code"]


def _kind_of(record: Mapping[str, object]) -> str:
    """A heading inside a card is a subheading; the card's own head is separate."""
    if record["heading"]:
        return "subheading"
    return _kind(record["content"], record["text"])


def _line(record: Mapping[str, object], kind: str, card_id: str) -> dict:
    """Copy one line record into the public shape, with its owning card id."""
    return {
        "kind": kind,
        "cardId": card_id,
        "line": record["line"],
        "start": record["start"],
        "end": record["end"],
        "text": record["text"],
    }


def _queries(product: str | Iterable[str] | None) -> list[frozenset[str]]:
    """Normalize the product filter into token sets; no filter means no entry."""
    if product is None:
        return []
    values = [product] if isinstance(product, str) else list(product)
    queries = []
    for value in values:
        if not isinstance(value, str) or not _terms(value):
            raise ValueError("product must be a non-empty string")
        queries.append(frozenset(_terms(value)))
    return queries


class TariffCardIndex:
    """Tariff cards of every retained source, addressed in the original body.

    Sources supply sourceVersionId, title (the product the page is about), role
    and body; capturedAt is optional and copied to every card it belongs to.
    Cards keep source order, then document order, so two builds of the same
    input are equal. Read clean.md with read_bytes().decode("utf-8") to keep
    the captured line endings and therefore the captured offsets.
    """

    # shortcut: setext underlines and HTML headings are not recognized, a card
    # only owns price lines written directly in its own section, and a plan that
    # states only an allowance ("Unlimited appointments") without money or seats
    # is not a card, so a prose plan ("the free tier") or a subheading-priced one
    # is missed. Upgrade to a full Markdown parser when those pages matter.
    def __init__(self, sources: Iterable[Mapping[str, str]]) -> None:
        self._bodies: dict[str, str] = {}
        self._cards: list[dict] = []
        self._product_terms: list[frozenset[str]] = []
        self._title_terms: list[frozenset[str]] = []
        self._body_terms: list[frozenset[str]] = []
        for source in sources:
            source_id = source.get("sourceVersionId")
            title = source.get("title")
            role = source.get("role")
            body = source.get("body")
            captured_at = source.get("capturedAt")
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
            if captured_at is not None and not isinstance(captured_at, str):
                raise ValueError("capturedAt must be a string when present")
            if source_id in self._bodies:
                raise ValueError("duplicate sourceVersionId")
            self._bodies[source_id] = body
            self._index_source(source_id, title, role, body, captured_at)

    def _index_source(
        self,
        source_id: str,
        title: str,
        role: str,
        body: str,
        captured_at: str | None,
    ) -> None:
        records = _scan(body)
        headings = [
            position for position, record in enumerate(records) if record["heading"]
        ]
        for order, at in enumerate(headings):
            level, name = records[at]["heading"]
            # A nested heading opens a section of this card but ends the block
            # that has to prove the heading is a plan by itself.
            block = headings[order + 1] if order + 1 < len(headings) else len(records)
            stop = len(records)
            for later in headings[order + 1 :]:
                if records[later]["heading"][0] <= level:
                    stop = later
                    break
            card_id = f"{source_id}:{records[at]['start']}"
            head = _line(records[at], "heading", card_id)
            own = [
                _kind_of(records[position])
                for position in range(at + 1, block)
                if _carries(records[position])
            ]
            if not any(kind in _PROOF for kind in own):
                continue
            lines = [
                _line(records[position], _kind_of(records[position]), card_id)
                for position in range(at + 1, stop)
                if _carries(records[position])
            ]
            end = lines[-1]["end"]
            self._cards.append(
                {
                    "cardId": card_id,
                    "product": title,
                    "title": name,
                    "level": level,
                    "sourceVersionId": source_id,
                    "sourceRole": role,
                    "capturedAt": captured_at,
                    "start": head["start"],
                    "end": end,
                    "text": body[head["start"] : end],
                    "lines": [head, *lines],
                }
            )
            self._product_terms.append(frozenset(_terms(title)))
            self._title_terms.append(frozenset(_terms(name)))
            self._body_terms.append(
                frozenset(
                    term
                    for record in records[at + 1 : stop]
                    if not record["code"]
                    for term in _terms(record["content"])
                )
            )

    def _copy(self, position: int) -> dict:
        """Copy one card and its lines so callers cannot mutate the index."""
        record = self._cards[position]
        lines = [{**line} for line in record["lines"]]
        return {
            **record,
            "lines": lines,
            **{
                kind: [line for line in lines if line["kind"] == kind]
                for kind in _TARIFF
            },
        }

    def body(self, source_version_id: str) -> str:
        """Return the original body; unknown versions raise KeyError."""
        return self._bodies[source_version_id]

    def cards(self, product: str | Iterable[str] | None = None) -> list[dict]:
        """Return cards of the named products, or of every product if none.

        Each card is a plan name with its own lines grouped by meaning:
        "price", "users" and "quota" hold the money, the seat count and the
        record/appointment allowance, while "lines" keeps document order.
        """
        queries = _queries(product)
        return [
            self._copy(position)
            for position in range(len(self._cards))
            if not queries
            or any(query <= self._product_terms[position] for query in queries)
        ]

    def find(self, product: str, condition: str = "", *, limit: int = 5) -> list[dict]:
        """Return cards of one product matching a tariff name or condition.

        Every condition word must occur in the card; a word in the plan name
        counts twice as much as the same word met in a body line, so "free"
        returns the "Start Free" card before a plan that merely mentions a free
        plan in its billing note. conditionMatch says which it was, and each
        card keeps its own cardId so a neighbouring card's line can never be
        read as this one's.
        """
        if not isinstance(product, str) or not _terms(product):
            raise ValueError("product must be a non-empty string")
        if not isinstance(condition, str):
            raise ValueError("condition must be a string")
        product_terms = frozenset(_terms(product))
        if type(limit) is not int or limit <= 0:
            raise ValueError("limit must be a positive integer")
        wanted = list(dict.fromkeys(_terms(condition)))
        found = []
        for position, record in enumerate(self._cards):
            if not product_terms <= self._product_terms[position]:
                continue
            score = 0
            titled = 0
            for term in wanted:
                if term in self._title_terms[position]:
                    score += 2
                    titled += 1
                elif term in self._body_terms[position]:
                    score += 1
                else:
                    score = -1
                    break
            if score < 0:
                continue
            card = self._copy(position)
            card["relevance"] = score
            card["conditionMatch"] = (
                ("title" if titled == len(wanted) else "body") if wanted else None
            )
            found.append(card)
        found.sort(
            key=lambda card: (
                -card["relevance"],
                card["sourceVersionId"],
                card["start"],
            )
        )
        return found[:limit]
