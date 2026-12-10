"""Deterministic CPU clustering of query phrases into whole-group units."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["CPU_GROUPING_VERSION", "cluster_rows", "phrase_tokens", "jaccard"]

CPU_GROUPING_VERSION = "cpu-jaccard-1"
CPU_JACCARD_THRESHOLD = 0.6

# Words that carry no subject of their own: they are modifiers or glue, so two
# phrases sharing only these are not the same question.
STOP_WORDS = frozenset(
    "the a an for of best top free app apps software system tool tools in to "
    "and my me with on your online business small".split()
)
_TOKEN = re.compile(r"[a-z0-9]+")


def phrase_tokens(text: Any) -> frozenset[str]:
    """Normalize a phrase into its subject tokens: NFKC, casefold, minus stop words."""
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return frozenset(token for token in _TOKEN.findall(value) if token not in STOP_WORDS)


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    """Overlap of two token sets; two empty sets overlap completely."""
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def cluster_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    threshold: float = CPU_JACCARD_THRESHOLD,
) -> dict[int, list[int]]:
    """Group rows by lexical closeness; every row lands in exactly one unit.

    Rows are read in snapshot order and a row joins the first cluster whose
    pivot is close enough, so the result is deterministic for the same input.
    The key of a unit is the local number of its pivot (its first member).
    """
    if not 0 < threshold <= 1:
        raise ValueError("threshold must be within (0, 1]")
    units: dict[int, list[int]] = {}
    pivots: list[tuple[frozenset[str], int]] = []
    for number, row in enumerate(rows, start=1):
        row_id = row.get("rowId")
        if type(row_id) is not int:
            raise ValueError("row has no integer rowId")
        tokens = phrase_tokens(row.get("text") or row.get("masterText"))
        for index, (pivot, key) in enumerate(pivots):
            if jaccard(tokens, pivot) >= threshold:
                units[key].append(row_id)
                break
        else:
            pivots.append((tokens, number))
            units[number] = [row_id]
    return units