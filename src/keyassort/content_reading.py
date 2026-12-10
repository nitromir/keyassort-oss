"""Lossless source-body splitting."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable


# shortcut: nested Markdown containers and HTML need a full parser when required.
def _heading_starts(body: str) -> list[int]:
    starts = [0]
    paragraph_start = None
    fence = ""
    for match in re.finditer(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$", body):
        line = match.group().rstrip("\r\n")
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if (
                marker
                and marker[1][0] == fence[0]
                and len(marker[1]) >= len(fence)
                and not marker[2].strip(" \t")
            ):
                fence = ""
            continue
        if marker and (marker[1][0] != "`" or "`" not in marker[2]):
            fence = marker[1]
            paragraph_start = None
        elif re.match(r"^ {0,3}#{1,6}(?:[ \t]|$)", line):
            if match.start():
                starts.append(match.start())
            paragraph_start = None
        elif paragraph_start is not None and re.fullmatch(
            r" {0,3}(?:=+|-+)[ \t]*", line
        ):
            if paragraph_start:
                starts.append(paragraph_start)
            paragraph_start = None
        elif not line.strip() or line.startswith(("    ", "\t")):
            paragraph_start = None
        elif paragraph_start is None:
            paragraph_start = match.start()
    return starts


def split_source(body: str, fits: Callable[[str, int], bool]) -> list[dict]:
    """Split a source without altering its text or assuming monotonic ``fits``.

    ``fits`` must be deterministic and accept a candidate and its source offset.
    Top-level ATX and Setext heading blocks outside fenced code are combined
    in order until the next combination fails. Oversized blocks are bisected
    until their pieces fit; every returned chunk is explicitly checked.
    Bisection and greedy grouping do not guarantee globally maximal chunks,
    even for monotonic predicates. This raises ValueError for an empty body
    or an encountered one-character fragment that does not fit, even if
    another split could.

    Offsets are zero-based, half-open Python Unicode string indices; callers
    must preserve original line endings when reading clean.md. sha256 is the
    hex digest of the chunk encoded as UTF-8. Markdown containers and HTML
    are not fully parsed.
    """
    if not body:
        raise ValueError("source body is empty")
    boundaries = _heading_starts(body) + [len(body)]

    spans = []
    start = end = 0

    def append_block(block_end: int) -> None:
        nonlocal start, end
        if fits(body[start:block_end], start):
            end = block_end
        elif start < end:
            spans.append((start, end))
            start = end
            append_block(block_end)
        elif block_end - start == 1:
            raise ValueError(f"source character at offset {start} does not fit")
        else:
            midpoint = (start + block_end) // 2
            append_block(midpoint)
            append_block(block_end)

    for block_end in boundaries[1:]:
        append_block(block_end)
    spans.append((start, end))
    return [
        {
            "index": index,
            "start": start,
            "end": end,
            "text": body[start:end],
            "sha256": hashlib.sha256(body[start:end].encode("utf-8")).hexdigest(),
        }
        for index, (start, end) in enumerate(spans)
    ]
