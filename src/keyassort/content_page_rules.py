# -*- coding: utf-8 -*-
"""Типы сайтов/страниц из docs/page-types.md — правила для брифа писателя.

Документ правят люди; конвейер читает его целиком и берёт блоки по id.
id стабильны: на них ссылаются openspec/changes/text-quality и тесты.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

_DOC_PATH = Path(__file__).resolve().parents[2] / "docs" / "page-types.md"
_TABLE_ROW_RE = re.compile(r"^\|\s*([a-z0-9-]+)\s*\|", re.MULTILINE)
_SITE_HEADER_RE = re.compile(r"^###\s+([a-z0-9-]+)\s*[—–-]", re.MULTILINE)


@functools.lru_cache(maxsize=1)
def _doc() -> str:
    # Процесс конвейера короткоживущий: кэша на процесс достаточно.
    try:
        return _DOC_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""


def _sections(text: str) -> list[tuple[str, str]]:
    """Разбивка по «## » заголовкам; тело рубрики — до следующего «## »."""
    parts: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            parts.append((line[3:].strip(), [line]))
        elif parts:
            parts[-1][1].append(line)
        else:
            parts.append(("", [line]))
    return [(title, "\n".join(lines)) for title, lines in parts]


def _part(prefix: str) -> str:
    for title, text in _sections(_doc()):
        if title.startswith(prefix):
            return text
    return ""


def _ids_from_table(text: str) -> tuple[str, ...]:
    cells = {
        match.group(1)
        for match in _TABLE_ROW_RE.finditer(text)
        if match.group(1) != "id" and set(match.group(1)) != {"-"}
    }
    return tuple(sorted(cells))


def intent_ids() -> tuple[str, ...]:
    return _ids_from_table(_part("1."))


def page_ids() -> tuple[str, ...]:
    return _ids_from_table(_part("2."))


def site_ids() -> tuple[str, ...]:
    return tuple(sorted(set(_SITE_HEADER_RE.findall(_part("3.")))))


def page_rules_text(site: str, page: str) -> str:
    """Универсальный минимум + строка типа страницы + секция типа сайта."""
    blocks: list[str] = []
    # Заголовок «## 0.» срезается: парсер брифа делит блоки по «## » и чужой
    # заголовок внутри правил разворачивает срез секции в весь бриф.
    minimum_lines = _part("0.").splitlines()
    if minimum_lines and minimum_lines[0].startswith("## "):
        minimum_lines = minimum_lines[1:]
    minimum = "\n".join(minimum_lines).strip()
    if minimum:
        blocks.append(minimum)
    if page:
        for line in _part("2.").splitlines():
            if re.match(r"^\|\s*" + re.escape(page) + r"\s*\|", line):
                blocks.append("Тип страницы " + line.strip())
                break
    if site:
        match = re.search(
            r"^###\s+" + re.escape(site) + r"\s*[—–-].*?(?=^###\s|\Z)",
            _part("3."),
            re.MULTILINE | re.DOTALL,
        )
        if match:
            blocks.append(match.group(0).strip())
    return "\n\n".join(block for block in blocks if block)
