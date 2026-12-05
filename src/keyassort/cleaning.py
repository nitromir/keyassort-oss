"""Cleaning tools for KeyAssort ``.kap`` projects.

The module implements the cleaning surface described in
``docs/audit/website-features.md`` §2 (CLN-01 … CLN-12) on top of an open
:class:`keyassort.kap.KapProject`:

* named stop-word lists stored in ``StopWordsTab`` / ``StopWords``;
* implicit-duplicate detection and smart marking;
* find and replace over encrypted phrase texts;
* the boolean/colour filter language;
* row colours and the trash state.

Identifier contract
-------------------
Every method that returns phrase identifiers returns **``Phrases.Id``**, the
master keyword id.  ``ResTable.PhraseID`` points at the same value, so a
master id can always be resolved to the result-tree leaves that display it.
``filter_phrases`` also returns master ids.  Scope names follow the reference
panes (``docs/behavior/README.md``, "Domain model"):

* ``clusters`` / ``left`` / ``visible`` / ``working`` — the left-pane working
  set, ``Phrases.Visible = 1`` (phrases not yet assigned to ``ResTable``).
  This includes the unclustered sentinel rows, not only ``Cluster > 0``.
* ``results`` / ``right`` — the right-pane assigned structure, phrases with a
  ``ResTable`` leaf.
* ``all`` / ``both`` — both panes (visible working set plus assigned leaves).

Disabled phrases (the trash state) are excluded from every pane scope.

Schema and crypto
-----------------
``Phrases.Phrase``, ``ParValueImp.Phrase`` and ``ResTable.Phrase`` are
AES-encrypted (see :mod:`keyassort.crypto`).  The reference find/replace
rewrites **only** ``Phrases.Phrase`` and the ``ResTable.Phrase`` leaves; it
leaves ``ParValueImp.Phrase`` stale (verified 2026-12-02 on
``clean-fixture-work.kap``: 25 ``Phrases`` and 14 ``ResTable`` rows changed,
``ParValueImp`` unchanged).  Group names (``ResTable.NameGroup`` /
``ResTable.Phrase`` on ``isGroup = 1``) and ``Clusters.Name`` are not touched.

``StopWordsTab`` / ``StopWords`` exist in every real project but are absent
from some synthetic fixtures; the write path creates them with the exact DDL
from ``docs/schema.sql`` when they are missing.  Reads tolerate their
absence.

Stop-word wordform modes
------------------------
The reference labels and semantics are documented at
``https://keyassort.com/instructions.html#instr5_3``:

``"partial"``
    "Да (частичное вхождение)": the stop word is a case-insensitive literal
    substring of the phrase ("тип" matches "типичный", "логотип").
``"full"``
    "Да (Полное вхождение)": the phrase consists of the stop word and
    nothing else (whole-phrase match after punctuation/space normalisation).
``"none"``
    "Нет": no word-form dependence, so every inflection matches ("тип"
    matches "типы", "типов", "типа").  Implemented as lemma containment of
    every stop-word token in the phrase.

Russian lemmatisation uses ``pymorphy3``; other languages fall back to
casefolded tokens.  See ``_lemma`` for the exact approximation.

Implicit duplicates
-------------------
``mode="general"`` groups phrases by the set of lemmatised content tokens,
ignoring word order and the default function-word exclusions (prepositions,
conjunctions and articles).  The reference calls this "общая" wordform and
promises every inflection of the search word.  ``mode="exact"`` groups only
text that is identical after casefold, ``ё``→``е`` and punctuation
normalisation ("точная" wordform).  Synonym and transliteration tolerance
(the CLU-17 claim) is **not** implemented; the token set is the ceiling.
"Умная отметка" sets ``Phrases.Marker`` on every group member except the
kept one; deleting the extra members is a separate action.

Filter grammar
--------------
``filter_phrases`` accepts a small boolean language over case-insensitive
substrings::

    expr    := or_expr
    or_expr := and_expr (("OR" | "ИЛИ" | "||") and_expr)*
    and_expr:= unary (("AND" | "И" | "&&")? unary)*   # adjacency = AND
    unary   := ("NOT" | "НЕ" | "-") unary
             | ("+") unary                            # explicit include
             | "(" expr ")"
             | quoted | term

Quoted phrases use ``"…"`` or ``'…'``.  ``+`` is accepted as the reference
UI's "must contain" operator and is a no-op because adjacency is already
conjunctive.  ``-`` excludes.  A term matches when it is a case-insensitive
substring of the phrase text; with ``include_groups=True`` the decrypted
group path is appended to the text before evaluation (CLN-12).  The
reference's "whole word" and "whole phrase" find modes are expressed as
regular expressions (``\\bquery\\b`` / ``^query$``).

The inline pane filter is a separate, simpler tool: ``inline_filter``
implements the reference operators ``Содержит`` (substring), ``Не содержит``
(negated substring) and ``Состоит из`` (the phrase consists only of the given
words) plus the optional word-count constraint.  It is view-only; it never
changes ``Phrases.Visible``.

Trash
-----
The schema has no trash table.  KeyAssort 3.2.5 documents ``Disabled`` as the
"excluded" flag on ``Phrases``, ``ResTable`` and ``Clusters``; this module
uses ``Phrases.Disabled=1`` and ``ResTable.Disabled=1`` as the trash state.
``trash`` sets the flags, ``restore`` clears them.  The reference's basket
node is a view over these flags (inferred: no trash table exists in
``docs/schema.sql`` and no disabled rows were present in the reference
project).

Colours
-------
``BackColor`` is a signed ARGB integer, ``-1`` = no fill.  The named palette
below is a convenience only; any 32-bit integer is accepted.  Colour marks
are written to the master phrase and to every result-tree leaf, which is how
the reference propagates marks between tabs.

Divergences from the reference UI (not implementable without the GUI):
the special "stop words" / "implicit duplicates" result tabs, clipboard
copy, sorting controls, and per-list "global/local" scoping.  The data model
and the operations are equivalent.
"""

from __future__ import annotations

import re
import threading
from collections import defaultdict, namedtuple
from functools import lru_cache
from typing import Any, Iterable, Iterator, Mapping, Sequence

from . import crypto, db
from .db import KapError, transaction

__all__ = ["CleaningTools"]

#: ``StopWordsTab`` DDL, copied from ``docs/schema.sql``.
_STOP_WORDS_TAB_DDL = (
    "CREATE TABLE IF NOT EXISTS StopWordsTab ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,"
    " Name TEXT NOT NULL)"
)
#: ``StopWords`` DDL, copied from ``docs/schema.sql``.
_STOP_WORDS_DDL = (
    "CREATE TABLE IF NOT EXISTS StopWords ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,"
    " TabId INTEGER NOT NULL,"
    " Name TEXT NOT NULL,"
    " FOREIGN KEY (TabId) REFERENCES StopWordsTab(id) ON DELETE CASCADE)"
)

#: Function words ignored when building the "general" duplicate key.
#: The reference exposes the same list as editable "слова исключения".
_DEFAULT_EXCLUSIONS: tuple[str, ...] = (
    "и", "в", "во", "на", "для", "с", "со", "по", "не", "а", "или", "из",
    "от", "до", "у", "к", "ко", "о", "об", "обо", "за", "под", "над", "при",
    "без", "через", "что", "как", "это", "же", "ли", "бы",
    "the", "a", "an", "of", "for", "and", "or", "to", "in", "on", "with",
    "by", "at", "from",
)

#: Default fill colours.  KeyAssort lets the user edit its eight swatches;
#: the stored value is plain ARGB, so these are just readable defaults.
_COLOR_PALETTE: dict[str, int] = {
    "red": 0xFFFF0000,
    "orange": 0xFFFFA500,
    "yellow": 0xFFFFFF00,
    "green": 0xFF00B050,
    "cyan": 0xFF00B0F0,
    "blue": 0xFF0070C0,
    "purple": 0xFF7030A0,
    "gray": 0xFFA6A6A6,
    "grey": 0xFFA6A6A6,
}

_HEX_COLOR_RE = re.compile(r"^#?(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_CYRILLIC_RE = re.compile(r"[а-я]")
_PARAM_TOKEN_RE = re.compile(
    r"""\s*(>=|<=|!=|<>|=|>|<|\(|\)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s()<>=!]+)"""
)

_SCOPES = {
    "all": "all",
    "both": "all",
    "results": "results",
    "result": "results",
    "right": "results",
    "clusters": "clusters",
    "cluster": "clusters",
    "left": "clusters",
    "visible": "clusters",
    "working": "clusters",
}
_WORDFORMS = {
    "partial": "partial",
    "частичное": "partial",
    "full": "full",
    "полное": "full",
    "none": "none",
    "no": "none",
    "нет": "none",
}
_MATCH_MODES = {
    "part": "part",
    "часть": "part",
    "substring": "part",
    "word": "word",
    "слово": "word",
    "phrase": "phrase",
    "фраза": "phrase",
}
#: Search area: both panes, left working set or right result tree.
_AREAS = {
    "both": "both",
    "all": "both",
    "все": "both",
    "left": "left",
    "clusters": "left",
    "cluster": "left",
    "слева": "left",
    "только слева": "left",
    "right": "right",
    "results": "right",
    "result": "right",
    "справа": "right",
    "только справа": "right",
}
#: Tab scope: active tab of each pane or every tab.
_TAB_MODES = {
    "all": "all",
    "all_tabs": "all",
    "все": "all",
    "все вкладки": "all",
    "current": "current",
    "current_tab": "current",
    "текущая": "current",
    "текущая вкладка": "current",
}
_AREA_SCOPE = {"all": "both", "clusters": "left", "results": "right"}
#: KeyAssort's caption for phrases without a cluster/group.
_UNGROUPED = "НЕ СГРУППИРОВАНО"

#: .NET replacement tokens (``$1``, ``${name}``, ``$&``) used by the oracle.
_DOTNET_REPLACEMENT_RE = re.compile(
    r"\$(?:(\$)|(&)|(?:\{([A-Za-z_][A-Za-z0-9_]*)\})|(\d+))"
)
_INLINE_OPERATORS = {
    "contains": "contains",
    "содержит": "contains",
    "not_contains": "not_contains",
    "не содержит": "not_contains",
    "not contains": "not_contains",
    "equals": "equals",
    "состоит из": "equals",
    "consists": "equals",
}
_DUPLICATE_MODES = {
    "general": "general",
    "inflected": "general",
    "all": "general",
    "exact": "exact",
    "точная": "exact",
    "точный": "exact",
}
_KEEP_MODES = {"top", "bottom", "first", "last"}

_PhraseRec = namedtuple(
    "_PhraseRec", "pid text sort_order volume cluster in_results"
)

_ANALYZER: Any = None
_ANALYZER_TRIED = False
_ANALYZER_LOCK = threading.Lock()


def _analyzer() -> Any:
    """Return a shared ``pymorphy3`` analyzer, or ``None`` when unavailable."""
    global _ANALYZER, _ANALYZER_TRIED
    if not _ANALYZER_TRIED:
        with _ANALYZER_LOCK:
            if not _ANALYZER_TRIED:
                # ponytail: optional dependency. Ceiling: no lemmatisation
                # without pymorphy3; upgrade path: ship a precomputed lemma
                # dictionary or use pymorphy2-dicts directly.
                try:
                    import pymorphy3

                    _ANALYZER = pymorphy3.MorphAnalyzer()
                except Exception:  # pragma: no cover - dependency is present here
                    _ANALYZER = None
                _ANALYZER_TRIED = True
    return _ANALYZER


@lru_cache(maxsize=262_144)
def _lemma(token: str) -> str:
    """Return the Russian lemma of ``token`` or the casefolded token.

    ``pymorphy3`` is only consulted for Cyrillic tokens.  The first parse
    result is used, which is the reference-quality choice for keyword
    morphology; ambiguous words may pick the wrong POS, a known approximation
    of the reference's wordform matching as well.
    """
    analyzer = _analyzer()
    if analyzer is None or not _CYRILLIC_RE.search(token):
        return token
    try:
        return str(analyzer.parse(token)[0].normal_form).casefold().replace("ё", "е")
    except Exception:  # pragma: no cover - defensive
        return token


def _tokens(text: str) -> list[str]:
    """Split ``text`` into casefolded letter/digit tokens."""
    return _TOKEN_RE.findall((text or "").casefold().replace("ё", "е"))


def _lemmas(text: str) -> list[str]:
    """Return the lemma sequence of ``text``."""
    return [_lemma(token) for token in _tokens(text)]


def _normalize_text(text: str) -> str:
    """Normalise text for the ``exact`` duplicate mode."""
    return " ".join(_tokens(text))


@lru_cache(maxsize=1)
def _default_exclusions() -> frozenset[str]:
    """Return the lemmatised default exclusion set."""
    words: set[str] = set()
    for word in _DEFAULT_EXCLUSIONS:
        words.update(_lemma(token) for token in _tokens(word))
    return frozenset(words)


def _split_words(words: str | Iterable[str]) -> list[str]:
    """Normalise a stop-word batch from text or an iterable."""
    if isinstance(words, str):
        items = re.split(r"[\n,;]+", words)
    else:
        items = [str(item) for item in words]
    result: list[str] = []
    for item in items:
        clean = " ".join(item.split())
        if clean:
            result.append(clean)
    return result


def _chunks(values: Sequence[int], size: int = 500) -> Iterator[Sequence[int]]:
    """Yield ``values`` in chunks small enough for SQLite ``IN`` lists."""
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _signed32(value: int) -> int:
    """Convert an unsigned 32-bit ARGB value to the signed SQLite form."""
    return value - 0x100000000 if value >= 0x80000000 else value


def _parse_color(color: Any) -> int:
    """Convert a colour name, hex string or integer to a stored ARGB value."""
    if color is None:
        return -1
    if isinstance(color, str):
        value = color.strip().lower()
        if value in ("", "none", "clear", "default"):
            return -1
        if value in _COLOR_PALETTE:
            return _signed32(_COLOR_PALETTE[value])
        if not _HEX_COLOR_RE.match(value):
            raise KapError(f"unknown colour {color!r}")
        digits = value.lstrip("#")
        number = int(digits, 16)
        if len(digits) == 6:
            number |= 0xFF000000
        return _signed32(number)
    if isinstance(color, int):
        if color == -1:
            return -1
        if -(2**31) <= color < -1:
            return color
        if 0 <= color <= 0xFFFFFFFF:
            return _signed32(color)
        raise KapError(f"colour {color} is outside the 32-bit ARGB range")
    raise KapError(f"unsupported colour value {color!r}")


def _normalize_choice(value: str, table: dict[str, str], label: str) -> str:
    key = (value or "").strip().lower()
    if key not in table:
        raise KapError(f"unknown {label} {value!r}; expected one of {sorted(set(table.values()))}")
    return table[key]


def _dotnet_replacement(value: str) -> str:
    """Translate .NET replacement tokens to Python ``re.sub`` syntax.

    The oracle uses ``Regex.Replace``: ``$1``/``${name}`` are groups, ``$&``
    is the whole match and ``$$`` is a literal dollar.  Python spells the same
    things ``\\g<1>``/``\\g<name>``/``\\g<0>``.
    """

    def swap(match: "re.Match[str]") -> str:
        if match.group(1):
            return "$"
        if match.group(2):
            return r"\g<0>"
        name = match.group(3) or match.group(4)
        return rf"\g<{name}>"

    return _DOTNET_REPLACEMENT_RE.sub(swap, value)


# ----------------------------------------------------------------------
# filter language
# ----------------------------------------------------------------------


def _tokenize_filter(expression: str) -> list[tuple[str, str]]:
    """Tokenise the boolean filter language documented in the module docstring."""
    if not isinstance(expression, str):
        raise KapError("filter expression must be a string")
    tokens: list[tuple[str, str]] = []
    index = 0
    length = len(expression)
    while index < length:
        char = expression[index]
        if char.isspace():
            index += 1
            continue
        if char in "()":
            tokens.append((char, char))
            index += 1
            continue
        if char in "\"'":
            quote = char
            index += 1
            buffer: list[str] = []
            closed = False
            while index < length:
                current = expression[index]
                if current == "\\" and index + 1 < length:
                    buffer.append(expression[index + 1])
                    index += 2
                    continue
                if current == quote:
                    closed = True
                    index += 1
                    break
                buffer.append(current)
                index += 1
            if not closed:
                raise KapError("unterminated quoted phrase in filter")
            tokens.append(("term", "".join(buffer)))
            continue
        if char in "+-":
            tokens.append(("plus" if char == "+" else "not", char))
            index += 1
            continue
        end = index
        while end < length and not expression[end].isspace() and expression[end] not in "()":
            end += 1
        word = expression[index:end]
        index = end
        lowered = word.casefold()
        if lowered in ("and", "и", "&&"):
            tokens.append(("and", word))
        elif lowered in ("or", "или", "||"):
            tokens.append(("or", word))
        elif lowered in ("not", "не"):
            tokens.append(("not", word))
        else:
            tokens.append(("term", word))
    return tokens


class _FilterParser:
    """Recursive-descent parser for the filter language."""

    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self) -> tuple[str, str] | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def _take(self) -> tuple[str, str] | None:
        token = self._peek()
        if token is not None:
            self._pos += 1
        return token

    def _accept(self, kind: str) -> bool:
        token = self._peek()
        if token is not None and token[0] == kind:
            self._pos += 1
            return True
        return False

    def parse(self) -> tuple:
        node = self._parse_or()
        token = self._peek()
        if token is not None:
            raise KapError(f"unexpected token {token[1]!r} in filter")
        return node

    def _parse_or(self) -> tuple:
        node = self._parse_and()
        while self._accept("or"):
            node = ("or", node, self._parse_and())
        return node

    def _parse_and(self) -> tuple:
        node = self._parse_unary()
        while True:
            token = self._peek()
            if token is None or token[0] in (")", "or"):
                break
            if token[0] == "and":
                self._take()
            node = ("and", node, self._parse_unary())
        return node

    def _parse_unary(self) -> tuple:
        token = self._peek()
        if token is None:
            raise KapError("unexpected end of filter expression")
        if token[0] == "not":
            self._take()
            return ("not", self._parse_unary())
        if token[0] == "plus":
            self._take()
            return self._parse_unary()
        return self._parse_primary()

    def _parse_primary(self) -> tuple:
        token = self._take()
        if token is None:
            raise KapError("unexpected end of filter expression")
        if token[0] == "(":
            node = self._parse_or()
            if not self._accept(")"):
                raise KapError("missing ')' in filter expression")
            return node
        if token[0] == "term":
            if not token[1].strip():
                raise KapError("empty search term in filter expression")
            return ("term", token[1])
        raise KapError(f"unexpected token {token[1]!r} in filter expression")


def _compile_node(node: tuple) -> Any:
    """Turn a parsed filter node into a predicate over text."""
    kind = node[0]
    if kind == "term":
        needle = node[1].casefold()
        return lambda text: needle in text.casefold()
    if kind == "not":
        inner = _compile_node(node[1])
        return lambda text: not inner(text)
    if kind == "and":
        left = _compile_node(node[1])
        right = _compile_node(node[2])
        return lambda text: left(text) and right(text)
    left = _compile_node(node[1])
    right = _compile_node(node[2])
    return lambda text: left(text) or right(text)


def _compile_filter(expression: str) -> Any:
    """Compile a filter expression into a text predicate."""
    tokens = _tokenize_filter(expression)
    if not tokens:
        raise KapError("filter expression is empty")
    return _compile_node(_FilterParser(tokens).parse())


def _param_tokens(expression: str) -> list[str]:
    if not isinstance(expression, str):
        raise KapError("parameter filter expression must be a string")
    tokens: list[str] = []
    position = 0
    while position < len(expression):
        match = _PARAM_TOKEN_RE.match(expression, position)
        if match is None:
            if expression[position:].strip():
                raise KapError(f"unexpected character {expression[position]!r} in filter")
            break
        tokens.append(match.group(1))
        position = match.end()
    if not tokens:
        raise KapError("parameter filter expression is empty")
    return tokens


class _ParamParser:
    """Recursive-descent parser for ``field OP value`` filters."""

    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self) -> str | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def _take(self) -> str | None:
        token = self._peek()
        if token is not None:
            self._pos += 1
        return token

    def parse(self) -> tuple:
        node = self._parse_or()
        if self._peek() is not None:
            raise KapError(f"unexpected token {self._peek()!r} in filter")
        return node

    def _parse_or(self) -> tuple:
        node = self._parse_and()
        while (self._peek() or "").casefold() in ("or", "или", "||"):
            self._take()
            node = ("or", node, self._parse_and())
        return node

    def _parse_and(self) -> tuple:
        node = self._parse_unary()
        while True:
            token = self._peek()
            if token is None or token == ")" or token.casefold() in ("or", "или", "||"):
                break
            if token.casefold() in ("and", "и", "&&"):
                self._take()
            node = ("and", node, self._parse_unary())
        return node

    def _parse_unary(self) -> tuple:
        token = self._peek()
        if token is None:
            raise KapError("unexpected end of filter")
        if token.casefold() in ("not", "не", "-"):
            self._take()
            return ("not", self._parse_unary())
        if token == "+":
            self._take()
            return self._parse_unary()
        return self._parse_primary()

    def _parse_primary(self) -> tuple:
        token = self._take()
        if token is None:
            raise KapError("unexpected end of filter")
        if token == "(":
            node = self._parse_or()
            if self._take() != ")":
                raise KapError("missing ')' in filter")
            return node
        field = token
        operator = self._take()
        value = self._take()
        if operator is None or value is None:
            raise KapError(f"expected 'field OP value' near {field!r}")
        operator = operator.upper()
        if operator == "<>":
            operator = "!="
        if operator not in ("=", "!=", ">", ">=", "<", "<=", "LIKE"):
            raise KapError(f"unsupported operator {operator!r}")
        return ("cmp", field, operator, value)


def _param_fields(node: tuple) -> Iterator[str]:
    kind = node[0]
    if kind == "cmp":
        yield node[1]
    elif kind == "not":
        yield from _param_fields(node[1])
    else:
        yield from _param_fields(node[1])
        yield from _param_fields(node[2])


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    return value


def _param_compare(value: Any, operator: str, expected: str) -> bool:
    right = _unquote(expected)
    if operator == "LIKE":
        pattern = re.escape(right).replace("%", ".*").replace("_", ".")
        return re.fullmatch(pattern, str(value or ""), flags=re.IGNORECASE | re.DOTALL) is not None
    if operator in (">", ">=", "<", "<="):
        try:
            left_number = float(str(value).replace(",", "."))
            right_number = float(right.replace(",", "."))
        except (TypeError, ValueError) as exc:
            raise KapError(f"cannot compare {value!r} {operator} {right!r} numerically") from exc
        return {
            ">": left_number > right_number,
            ">=": left_number >= right_number,
            "<": left_number < right_number,
            "<=": left_number <= right_number,
        }[operator]
    try:
        left_number = float(str(value).replace(",", "."))
        right_number = float(right.replace(",", "."))
        equal = left_number == right_number
    except (TypeError, ValueError):
        equal = str(value or "").casefold() == right.casefold()
    return equal if operator == "=" else not equal


def _eval_param(node: tuple, row: Mapping[str, Any]) -> bool:
    kind = node[0]
    if kind == "cmp":
        field = node[1].casefold()
        if field not in row:
            raise KapError(f"unknown filter field {node[1]!r}")
        return _param_compare(row[field], node[2], node[3])
    if kind == "not":
        return not _eval_param(node[1], row)
    if kind == "and":
        return _eval_param(node[1], row) and _eval_param(node[2], row)
    return _eval_param(node[1], row) or _eval_param(node[2], row)


class CleaningTools:
    """Cleaning operations on one :class:`keyassort.kap.KapProject`.

    Args:
        project: An open ``KapProject`` (read-only projects support every
            read method; write methods raise :class:`KapError`).

    Example:
        >>> from keyassort.cleaning import CleaningTools  # doctest: +SKIP
        >>> tools = CleaningTools(project)  # doctest: +SKIP
        >>> tools.find("crm", scope="results")  # doctest: +SKIP
        [12, 13, 14]
    """

    def __init__(self, project: Any) -> None:
        self.project = project
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @property
    def _conn(self) -> Any:
        return self.project.connection

    def _write_conn(self) -> Any:
        if getattr(self.project, "readonly", False):
            name = getattr(getattr(self.project, "path", None), "name", "project")
            raise KapError(f"{name} is opened read-only")
        return self.project.connection

    def _ensure_stop_tables(self, conn: Any) -> None:
        conn.execute(_STOP_WORDS_TAB_DDL)
        conn.execute(_STOP_WORDS_DDL)

    def _require_stop_list(self, conn: Any, list_id: int) -> None:
        row = conn.execute(
            "SELECT 1 FROM StopWordsTab WHERE id = ? LIMIT 1", (int(list_id),)
        ).fetchone()
        if row is None:
            raise KapError(f"stop-word list {list_id} does not exist")

    def _iter_phrases(
        self, scope: str = "all", tab_id: int | None = None
    ) -> Iterator[_PhraseRec]:
        """Yield every master phrase selected by ``scope``.

        ``clusters`` is the left-pane working set (``Phrases.Visible = 1``),
        ``results`` is the right-pane assigned structure (a ``ResTable``
        leaf).  ``all`` is their union.  Trashed phrases (``Disabled = 1``)
        are not shown in either pane and are skipped.  ``tab_id`` ограничивает
        выборку текущей вкладкой панели.
        """
        scope = _normalize_choice(scope, _SCOPES, "scope")
        sql = (
            "SELECT p.Id AS pid, p.Phrase AS cipher, p.SortOrder AS sort_order, "
            "COALESCE(v.P_N1, 0) AS volume, p.Cluster AS cluster, "
            "EXISTS(SELECT 1 FROM ResTable r WHERE r.isGroup = 0 AND r.PhraseID = p.Id) "
            "AS in_results FROM Phrases p LEFT JOIN ParValueImp v ON v.ID = p.Id "
            "WHERE p.Disabled = 0"
        )
        args: list[Any] = []
        if scope == "results":
            sql += (
                " AND EXISTS (SELECT 1 FROM ResTable r WHERE r.isGroup = 0 "
                "AND r.PhraseID = p.Id"
            )
            if tab_id is not None:
                sql += " AND r.idTab = ?"
                args.append(int(tab_id))
            sql += ")"
        elif scope == "clusters":
            sql += " AND p.Visible = 1"
            if tab_id is not None:
                sql += " AND p.idTab = ?"
                args.append(int(tab_id))
        else:
            sql += (
                " AND (p.Visible = 1 OR EXISTS (SELECT 1 FROM ResTable r "
                "WHERE r.isGroup = 0 AND r.PhraseID = p.Id))"
            )
            if tab_id is not None:
                # фраза вкладки: левая (p.idTab) или правая (лист ResTable)
                sql += (
                    " AND (p.idTab = ? OR EXISTS (SELECT 1 FROM ResTable rt "
                    "WHERE rt.isGroup = 0 AND rt.PhraseID = p.Id AND rt.idTab = ?))"
                )
                args.extend([int(tab_id), int(tab_id)])
        sql += " ORDER BY p.Id"
        for row in self._conn.execute(sql, args):
            yield _PhraseRec(
                pid=int(row["pid"]),
                text=crypto.decrypt_text(str(row["cipher"] or "")),
                sort_order=int(row["sort_order"] or 0),
                volume=float(row["volume"] or 0),
                cluster=int(row["cluster"] or 0),
                in_results=bool(row["in_results"]),
            )

    def _group_paths(self, tab: str) -> dict[int, str]:
        """Return ``{group_id: decrypted path}`` for one tab."""
        conn = self._conn
        if tab == db.RESULT_TAB:
            rows = conn.execute(
                "SELECT id, parentID, NameGroup, Phrase FROM ResTable WHERE isGroup = 1"
            ).fetchall()
            names = {
                int(row["id"]): (
                    crypto.decrypt_text(str(row["NameGroup"] or ""))
                    or crypto.decrypt_text(str(row["Phrase"] or ""))
                )
                for row in rows
            }
            parents = {int(row["id"]): int(row["parentID"]) for row in rows}
        else:
            rows = conn.execute("SELECT Id, ParentID, Name FROM Clusters").fetchall()
            names = {
                int(row["Id"]): crypto.decrypt_text(str(row["Name"] or "")) for row in rows
            }
            parents = {int(row["Id"]): int(row["ParentID"]) for row in rows}
        paths: dict[int, str] = {}
        for group_id in names:
            chain: list[str] = []
            current = group_id
            seen: set[int] = set()
            while current in names and current not in seen:
                seen.add(current)
                chain.append(names[current])
                current = parents.get(current, 0)
            paths[group_id] = " / ".join(reversed(chain))
        return paths

    def _phrase_group_ids(self, tab: str) -> dict[int, set[int]]:
        """Return ``{phrase_id: {group_id, ...}}`` for one tab."""
        conn = self._conn
        result: dict[int, set[int]] = defaultdict(set)
        if tab == db.RESULT_TAB:
            for row in conn.execute(
                "SELECT PhraseID, parentID FROM ResTable WHERE isGroup = 0"
            ):
                result[int(row["PhraseID"])].add(int(row["parentID"]))
        else:
            for row in conn.execute(
                "SELECT Id, Cluster FROM Phrases WHERE Cluster > 0"
            ):
                result[int(row["Id"])].add(int(row["Cluster"]))
        return result

    # ------------------------------------------------------------------
    # stop words
    # ------------------------------------------------------------------
    def stop_word_lists(self) -> list[dict]:
        """Return the named stop-word lists with their words.

        Returns:
            ``[{"id": int, "name": str, "count": int, "words": [str, ...]}]``
            ordered by list id.  Empty when the tables are absent.
        """
        with self._lock:
            conn = self._conn
            if not db.table_exists(conn, "StopWordsTab"):
                return []
            words: dict[int, list[str]] = defaultdict(list)
            if db.table_exists(conn, "StopWords"):
                for row in conn.execute("SELECT TabId, Name FROM StopWords ORDER BY id"):
                    words[int(row["TabId"])].append(str(row["Name"]))
            return [
                {
                    "id": int(row["id"]),
                    "name": str(row["Name"]),
                    "count": len(words.get(int(row["id"]), [])),
                    "words": words.get(int(row["id"]), []),
                }
                for row in conn.execute("SELECT id, Name FROM StopWordsTab ORDER BY id")
            ]

    def create_stop_word_list(self, name: str) -> int:
        """Create a named stop-word list and return its id.

        Raises:
            KapError: If ``name`` is empty or the project is read-only.
        """
        clean = (name or "").strip()
        if not clean:
            raise KapError("stop-word list name must not be empty")
        conn = self._write_conn()
        with self._lock, transaction(conn):
            self._ensure_stop_tables(conn)
            cursor = conn.execute("INSERT INTO StopWordsTab (Name) VALUES (?)", (clean,))
            return int(cursor.lastrowid or 0)

    def delete_stop_word_list(self, list_id: int) -> int:
        """Delete a stop-word list and all its words; return rows removed."""
        conn = self._write_conn()
        with self._lock, transaction(conn):
            if not db.table_exists(conn, "StopWordsTab"):
                return 0
            conn.execute("DELETE FROM StopWords WHERE TabId = ?", (int(list_id),))
            return int(
                conn.execute(
                    "DELETE FROM StopWordsTab WHERE id = ?", (int(list_id),)
                ).rowcount
                or 0
            )

    def add_stop_words(self, list_id: int, words: str | Iterable[str]) -> int:
        """Add words to a list, skipping case-insensitive duplicates.

        ``words`` may be an iterable or a newline/comma/semicolon separated
        string (the reference's "Добавить списком" input).

        Returns:
            Number of words inserted.

        Raises:
            KapError: If the list is missing or the project is read-only.
        """
        batch = _split_words(words)
        if not batch:
            return 0
        conn = self._write_conn()
        with self._lock, transaction(conn):
            self._ensure_stop_tables(conn)
            self._require_stop_list(conn, list_id)
            existing = {
                str(row[0]).casefold()
                for row in conn.execute(
                    "SELECT Name FROM StopWords WHERE TabId = ?", (int(list_id),)
                )
            }
            added = 0
            for word in batch:
                key = word.casefold()
                if key in existing:
                    continue
                conn.execute(
                    "INSERT INTO StopWords (TabId, Name) VALUES (?, ?)",
                    (int(list_id), word),
                )
                existing.add(key)
                added += 1
            return added

    def remove_stop_words(self, list_id: int, words: str | Iterable[str]) -> int:
        """Remove words from a list; return the number of rows deleted."""
        batch = _split_words(words)
        if not batch:
            return 0
        conn = self._write_conn()
        with self._lock, transaction(conn):
            if not db.table_exists(conn, "StopWords"):
                return 0
            self._require_stop_list(conn, list_id)
            wanted = {word.casefold() for word in batch}
            ids = [
                int(row[0])
                for row in conn.execute(
                    "SELECT id, Name FROM StopWords WHERE TabId = ?", (int(list_id),)
                )
                if str(row[1]).casefold() in wanted
            ]
            deleted = 0
            for chunk in _chunks(ids):
                placeholders = ",".join("?" * len(chunk))
                deleted += int(
                    conn.execute(
                        f"DELETE FROM StopWords WHERE id IN ({placeholders})", chunk
                    ).rowcount
                    or 0
                )
            return deleted

    def apply_stop_words(
        self,
        list_id: int,
        scope: str = "all",
        wordform: str = "partial",
        tab_id: int | None = None,
    ) -> list[int]:
        """Return phrases that match a stop-word list (preview, no writes).

        Args:
            list_id: ``StopWordsTab.id``.
            scope: ``"all"``, ``"results"`` (right tab) or ``"clusters"``
                (left tab).
            wordform: ``"partial"``, ``"full"`` or ``"none"``; see the module
                docstring for the exact semantics.
            tab_id: Restrict to one tab (``None`` = all tabs).

        Returns:
            Sorted master ``Phrases.Id`` values.

        Raises:
            KapError: If the list is missing or ``scope``/``wordform`` is
                unknown.
        """
        scope = _normalize_choice(scope, _SCOPES, "scope")
        mode = _normalize_choice(wordform, _WORDFORMS, "wordform")
        conn = self._conn
        if not db.table_exists(conn, "StopWords"):
            raise KapError(f"stop-word list {list_id} does not exist")
        self._require_stop_list(conn, list_id)
        words = [
            str(row[0])
            for row in conn.execute(
                "SELECT Name FROM StopWords WHERE TabId = ? ORDER BY id", (int(list_id),)
            )
        ]
        matchers: list[tuple[str, Any]] = []
        for word in words:
            tokens = _tokens(word)
            if not tokens:
                continue
            if mode == "partial":
                # "Да (частичное вхождение)": literal substring.
                matchers.append(("partial", " ".join(word.casefold().split())))
            elif mode == "full":
                # "Да (Полное вхождение)": the phrase is the stop word only.
                matchers.append(("full", _normalize_text(word)))
            else:
                # "Нет": every word form of every stop-word token matches.
                matchers.append(("none", frozenset(_lemma(token) for token in tokens)))
        if not matchers:
            return []
        matches: list[int] = []
        for record in self._iter_phrases(scope, tab_id=tab_id):
            lemmas: list[str] | None = None
            for kind, data in matchers:
                if kind == "partial":
                    if data in " ".join(record.text.casefold().split()):
                        matches.append(record.pid)
                        break
                    continue
                if kind == "full":
                    if _normalize_text(record.text) == data:
                        matches.append(record.pid)
                        break
                    continue
                if lemmas is None:
                    lemmas = _lemmas(record.text)
                if data <= set(lemmas):
                    matches.append(record.pid)
                    break
        return sorted(matches)

    # ------------------------------------------------------------------
    # implicit duplicates
    # ------------------------------------------------------------------
    def find_duplicates(
        self,
        mode: str = "general",
        *,
        scope: str = "all",
        exclude_words: str | Iterable[str] | None = None,
        tab_id: int | None = None,
    ) -> list[list[int]]:
        """Return groups of duplicate phrases as master ids.

        Args:
            mode: ``"general"`` groups inflections (lemmatised token set);
                ``"exact"`` groups identical normalised text only.
            scope: ``"all"``, ``"results"`` or ``"clusters"``.
            exclude_words: Extra function words to ignore in ``general``
                mode; they are added to the built-in exclusion list.

        Returns:
            Groups with at least two members.  Members are ordered by
            descending volume, then sort order, then id; groups are ordered
            by their first member.  Word order is ignored in ``general``
            mode, and synonyms/transliterations are not resolved.
        """
        mode = _normalize_choice(mode, _DUPLICATE_MODES, "duplicate mode")
        scope = _normalize_choice(scope, _SCOPES, "scope")
        exclusions = set(_default_exclusions())
        if exclude_words:
            for word in _split_words(exclude_words):
                exclusions.update(_lemma(token) for token in _tokens(word))
        buckets: dict[Any, list[_PhraseRec]] = defaultdict(list)
        records: dict[int, _PhraseRec] = {}
        for record in self._iter_phrases(scope, tab_id=tab_id):
            if mode == "exact":
                key: Any = _normalize_text(record.text)
            else:
                # ponytail: token-set key. Ceiling: no synonym or
                # transliteration layer (CLU-17); upgrade path: add a synonym
                # dictionary before building the key.
                key = tuple(sorted(set(_lemmas(record.text)) - exclusions))
            if not key:
                continue
            buckets[key].append(record)
            records[record.pid] = record
        groups: list[list[int]] = []
        for members in buckets.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda item: (-item.volume, item.sort_order, item.pid))
            groups.append([item.pid for item in members])
        groups.sort(key=lambda ids: (-records[ids[0]].volume, ids[0]))
        return groups

    def mark_duplicates(
        self, groups: Iterable[Iterable[int]], keep: str = "top", *, delete: bool = False
    ) -> int:
        """Keep one phrase per duplicate group and mark (or delete) the rest.

        This is the reference "Умная отметка": every group member except the
        kept one gets ``Phrases.Marker = 1``; the kept member is left
        unmarked.  The reference does not hide the duplicates, so
        ``Disabled`` is not touched.

        Args:
            groups: Groups of master ``Phrases.Id`` values, typically from
                :meth:`find_duplicates`.
            keep: Which member to keep: ``"top"`` (highest volume),
                ``"bottom"`` (lowest volume), ``"first"`` (lowest sort order)
                or ``"last"`` (highest sort order).
            delete: Delete the remaining phrases instead of marking them.
                Deletion removes the master row, its ``ParValueImp`` row and
                every ``ResTable`` leaf (the existing
                :meth:`KapProject._purge_phrases` path) and creates a backup.

        Returns:
            Number of phrases marked or deleted.

        Raises:
            KapError: If ``keep`` is unknown or the project is read-only.
        """
        keep = (keep or "top").strip().lower()
        if keep not in _KEEP_MODES:
            raise KapError(f"unknown keep mode {keep!r}; expected {sorted(_KEEP_MODES)}")
        conn = self._write_conn()
        records = {record.pid: record for record in self._iter_phrases("all")}
        kept: set[int] = set()
        dropped: set[int] = set()
        for group in groups:
            members = [
                records[pid]
                for pid in dict.fromkeys(int(value) for value in group)
                if pid in records
            ]
            if len(members) < 2:
                continue
            if keep == "top":
                chosen = min(members, key=lambda item: (-item.volume, item.sort_order, item.pid))
            elif keep == "bottom":
                chosen = min(members, key=lambda item: (item.volume, item.sort_order, item.pid))
            elif keep == "first":
                chosen = min(members, key=lambda item: (item.sort_order, item.pid))
            else:
                chosen = max(members, key=lambda item: (item.sort_order, item.pid))
            kept.add(chosen.pid)
            dropped.update(item.pid for item in members if item.pid != chosen.pid)
        dropped -= kept
        if not dropped:
            return 0
        ordered = sorted(dropped)
        if delete:
            self.project.make_backup("duplicates")
        with self._lock, transaction(conn):
            if delete:
                parents: set[int] = set()
                for chunk in _chunks(ordered):
                    placeholders = ",".join("?" * len(chunk))
                    parents.update(
                        int(row[0])
                        for row in conn.execute(
                            f"SELECT DISTINCT parentID FROM ResTable WHERE isGroup = 0 "
                            f"AND PhraseID IN ({placeholders})",
                            chunk,
                        )
                    )
                self.project._purge_phrases(ordered)
                for parent in sorted(parents):
                    self.project._renumber_phrases(parent)
            else:
                for chunk in _chunks(ordered):
                    placeholders = ",".join("?" * len(chunk))
                    conn.execute(
                        f"UPDATE Phrases SET Marker = 1 WHERE Id IN ({placeholders})",
                        chunk,
                    )
        return len(ordered)

    # ------------------------------------------------------------------
    # find / replace
    # ------------------------------------------------------------------
    def _compile_regex(
        self, query: str, case_sensitive: bool, match: str = "part"
    ) -> Any:
        """Compile the user query with the oracle's word-mode wrappers."""
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            if match == "phrase":
                return re.compile(f"^(?:{query})$", flags)
            if match == "word":
                return re.compile(f"(?<!\\w)(?:{query})(?!\\w)", flags)
            return re.compile(query, flags)
        except re.error as exc:
            raise KapError(f"invalid regular expression: {exc}") from exc

    def _matcher(
        self, query: str, regex: bool, case_sensitive: bool, match: str = "part"
    ) -> Any:
        if not isinstance(query, str) or not query:
            raise KapError("search query must not be empty")
        match = _normalize_choice(match, _MATCH_MODES, "match mode")
        flags = 0 if case_sensitive else re.IGNORECASE
        if regex:
            pattern = self._compile_regex(query, case_sensitive, match)
            return lambda text: pattern.search(text) is not None
        if match == "phrase":
            # The oracle honours «Учитывать регистр» in every words mode.
            if case_sensitive:
                return lambda text: text.strip() == query.strip()
            return lambda text: text.strip().casefold() == query.strip().casefold()
        if match == "word":
            try:
                pattern = re.compile(f"(?<!\\w){re.escape(query)}(?!\\w)", flags)
            except re.error as exc:  # pragma: no cover - escape cannot fail
                raise KapError(f"invalid word pattern: {exc}") from exc
            return lambda text: pattern.search(text) is not None
        if case_sensitive:
            return lambda text: query in text
        needle = query.casefold()
        return lambda text: needle in text.casefold()

    def _tab_names(self) -> dict[int, str]:
        """Return ``{tab_id: name}`` for the project's tab registry."""
        if not db.table_exists(self._conn, "Tabs"):
            return {}
        return {
            int(row[0]): str(row[1] or "")
            for row in self._conn.execute("SELECT id, Name FROM Tabs")
        }

    def _active_tab_id(self, pane: str, requested: int | None = None) -> int | None:
        """Return the active tab id of ``pane`` (``left``/``right``).

        Mirrors the web workspace: the requested id is honoured when it is an
        enabled tab of that pane, otherwise the first enabled tab wins.
        """
        if not db.table_exists(self._conn, "Tabs"):
            return None
        # Tabs.TypeTab: 0 = clusters (left), 1 = results (right).
        type_tab = 0 if pane == "left" else 1
        rows = self._conn.execute(
            "SELECT id, Disabled FROM Tabs WHERE TypeTab = ? ORDER BY Position, id",
            (type_tab,),
        ).fetchall()
        enabled = [int(row[0]) for row in rows if not row[1]]
        if requested is not None and int(requested) in enabled:
            return int(requested)
        return enabled[0] if enabled else None

    def find_rows(
        self,
        query: str,
        regex: bool = False,
        case_sensitive: bool = False,
        area: str = "both",
        tabs: str = "all",
        match: str = "part",
        left_tab_id: int | None = None,
        right_tab_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return per-pane/per-tab found rows, like the oracle's ``List<Found>``.

        One row is produced for every left working-set phrase and every right
        ``ResTable`` leaf, so a phrase present in both panes yields two rows.
        Each row carries ``id``/``phrase_id``, ``record_id`` (the ``ResTable``
        leaf id, ``0`` on the left), ``area`` (``left``/``right``), ``tab_id``,
        ``tab_name``, ``group``, ``text`` and ``order``.

        Args:
            query: Literal substring or regular expression.
            regex: Treat ``query`` as a regular expression.
            case_sensitive: Disable case folding.
            area: ``"both"``, ``"left"`` or ``"right"``.  Legacy ``scope``
                aliases (``all``/``clusters``/``results``) are accepted.
            tabs: ``"all"`` or ``"current"``.
            match: ``"part"``, ``"word"`` or ``"phrase"``.
            left_tab_id: Active left tab for ``tabs="current"``.
            right_tab_id: Active right tab for ``tabs="current"``.

        Raises:
            KapError: If the query is empty, the regex is invalid, or the
                area/tabs/match mode is unknown.
        """
        matcher = self._matcher(query, regex, case_sensitive, match)
        area = _normalize_choice(area, _AREAS, "area")
        tabs = _normalize_choice(tabs, _TAB_MODES, "tabs")
        left_id = self._active_tab_id("left", left_tab_id) if tabs == "current" else None
        right_id = self._active_tab_id("right", right_tab_id) if tabs == "current" else None
        tab_names = self._tab_names()
        found: list[dict[str, Any]] = []
        conn = self._conn

        if area in ("both", "left"):
            cluster_paths = self._group_paths("clusters")
            sql = (
                "SELECT p.Id, p.Phrase, p.Cluster, p.idTab FROM Phrases p "
                "WHERE p.Disabled = 0 AND p.Visible = 1"
            )
            params: list[Any] = []
            if left_id is not None:
                sql += " AND p.idTab = ?"
                params.append(int(left_id))
            sql += " ORDER BY p.idTab, p.SortOrder, p.Id"
            for row in conn.execute(sql, params):
                text = crypto.decrypt_cached(str(row[1] or ""))
                if not matcher(text):
                    continue
                tab_id = int(row[3] or db.CLUSTER_TAB_ID)
                found.append(
                    {
                        "id": int(row[0]),
                        "phrase_id": int(row[0]),
                        "record_id": 0,
                        "area": "left",
                        "tab_id": tab_id,
                        "tab_name": tab_names.get(tab_id, f"Вкладка {tab_id}"),
                        "group": cluster_paths.get(int(row[2] or 0)) or _UNGROUPED,
                        "text": text,
                    }
                )

        if area in ("both", "right"):
            group_paths = self._group_paths("results")
            sql = (
                "SELECT r.id, r.PhraseID, r.Phrase, r.parentID, r.idTab, "
                "p.Phrase AS master, p.Disabled AS pdisabled "
                "FROM ResTable r LEFT JOIN Phrases p ON p.Id = r.PhraseID "
                "WHERE r.isGroup = 0 AND p.Id IS NOT NULL"
            )
            params = []
            if right_id is not None:
                sql += " AND r.idTab = ?"
                params.append(int(right_id))
            sql += " ORDER BY r.idTab, r.parentID, r.SortOrder, r.id"
            for row in conn.execute(sql, params):
                if row["master"] is not None and int(row["pdisabled"] or 0):
                    continue
                text = crypto.decrypt_cached(
                    str(row["master"] if row["master"] is not None else row["Phrase"] or "")
                )
                if not matcher(text):
                    continue
                tab_id = int(row["idTab"] or db.RESULT_TAB_ID)
                found.append(
                    {
                        "id": int(row["PhraseID"]),
                        "phrase_id": int(row["PhraseID"]),
                        "record_id": int(row["id"]),
                        "area": "right",
                        "tab_id": tab_id,
                        "tab_name": tab_names.get(tab_id, f"Вкладка {tab_id}"),
                        "group": group_paths.get(int(row["parentID"] or 0)) or _UNGROUPED,
                        "text": text,
                    }
                )

        for index, row in enumerate(found):
            row["order"] = index
        return found

    def find(
        self,
        query: str,
        regex: bool = False,
        case_sensitive: bool = False,
        scope: str = "all",
        match: str = "part",
    ) -> list[int]:
        """Return master ids of phrases matching ``query``.

        Args:
            query: Literal substring or regular expression.
            regex: Treat ``query`` as a Python regular expression.
            case_sensitive: Disable case folding.
            scope: ``"all"`` (both panes), ``"results"`` (right) or
                ``"clusters"`` (left working set).
            match: Reference search granularity: ``"part"`` (part of a
                phrase, the default), ``"word"`` (whole word) or ``"phrase"``
                (whole phrase).

        Returns:
            Sorted master ``Phrases.Id`` values.

        Raises:
            KapError: If the query is empty, the regex is invalid, or the
                scope/match is unknown.
        """
        scope = _normalize_choice(scope, _SCOPES, "scope")
        matcher = self._matcher(query, regex, case_sensitive, match)
        return [record.pid for record in self._iter_phrases(scope) if matcher(record.text)]

    def replace(
        self,
        query: str,
        replacement: str,
        regex: bool = False,
        case_sensitive: bool = False,
        scope: str = "all",
        match: str = "part",
    ) -> int:
        """Replace text in every matching phrase and return the change count.

        Thin backwards-compatible wrapper around :meth:`replace_phrases`; the
        oracle's «Заменить всё» uses the structured result.  See that method
        for the duplicate/empty rules.

        Args:
            query: Literal substring or regular expression.
            replacement: Replacement text.  In regex mode both Python
                backreferences (``\\1``) and .NET tokens (``$1``, ``${name}``,
                ``$&``) are accepted.
            regex: Treat ``query`` as a regular expression.
            case_sensitive: Disable case folding.
            scope: ``"all"`` (both panes), ``"results"`` (right) or
                ``"clusters"`` (left working set).
            match: ``"part"``, ``"word"`` or ``"phrase"``.

        Returns:
            Number of phrases whose text changed.

        Raises:
            KapError: If the query is empty, the regex is invalid, the
                scope/match is unknown, or the project is read-only.
        """
        scope = _normalize_choice(scope, _SCOPES, "scope")
        return self.replace_phrases(
            query,
            replacement,
            regex=regex,
            case_sensitive=case_sensitive,
            area=_AREA_SCOPE[scope],
            tabs="all",
            match=match,
        )["replaced"]

    def replace_phrases(
        self,
        query: str,
        replacement: str,
        regex: bool = False,
        case_sensitive: bool = False,
        area: str = "both",
        tabs: str = "all",
        match: str = "part",
        left_tab_id: int | None = None,
        right_tab_id: int | None = None,
        phrase_ids: Sequence[int] | None = None,
    ) -> dict[str, Any]:
        """Replace matching phrase texts and return a structured report.

        Only ``Phrases.Phrase`` and the ``ResTable`` leaves that reference the
        phrase are rewritten; ``ParValueImp.Phrase``, group names and
        ``Clusters.Name`` stay stale (verified against the oracle).

        A replacement that would create a second phrase with the same text
        (case-insensitive) is skipped and reported in ``skipped`` with the
        oracle's warning text; processing continues.  An empty result is
        skipped the same way.  ``phrase_ids`` restricts the operation to the
        found rows selected in the UI (``Заменить (F1)``); ``None`` means every
        phrase matching the search parameters.

        Args:
            query: Literal substring or regular expression.
            replacement: Replacement text; .NET ``$1``/``${name}``/``$&`` work
                in regex mode.
            regex: Treat ``query`` as a regular expression.
            case_sensitive: Disable case folding.
            area: ``"both"``, ``"left"`` or ``"right"``.
            tabs: ``"all"`` or ``"current"``.
            match: ``"part"``, ``"word"`` or ``"phrase"``.
            left_tab_id: Active left tab for ``tabs="current"``.
            right_tab_id: Active right tab for ``tabs="current"``.
            phrase_ids: Optional master ids to restrict the replacement.

        Returns:
            ``{"replaced": int, "results": [...], "skipped": [...],
            "changed_ids": [...]}``.

        Raises:
            KapError: If the query is empty, the regex is invalid, a mode is
                unknown, or the project is read-only.
        """
        area = _normalize_choice(area, _AREAS, "area")
        tabs = _normalize_choice(tabs, _TAB_MODES, "tabs")
        match = _normalize_choice(match, _MATCH_MODES, "match mode")
        if not isinstance(query, str) or not query:
            raise KapError("search query must not be empty")
        replacement = "" if replacement is None else str(replacement)
        flags = 0 if case_sensitive else re.IGNORECASE

        if regex:
            pattern = self._compile_regex(query, case_sensitive, match)
            template = _dotnet_replacement(replacement)

            def new_text(text: str) -> str:
                return pattern.sub(template, text)

        elif match == "phrase":
            if case_sensitive:
                def new_text(text: str) -> str:
                    return replacement if text.strip() == query.strip() else text
            else:
                needle = query.strip().casefold()

                def new_text(text: str) -> str:
                    return replacement if text.strip().casefold() == needle else text

        elif match == "word":
            pattern = re.compile(f"(?<!\\w){re.escape(query)}(?!\\w)", flags)

            def new_text(text: str) -> str:
                # A lambda keeps backslashes in ``replacement`` literal.
                return pattern.sub(lambda _match: replacement, text)

        elif case_sensitive:

            def new_text(text: str) -> str:
                return text.replace(query, replacement)

        else:
            pattern = re.compile(re.escape(query), re.IGNORECASE)

            def new_text(text: str) -> str:
                # A lambda keeps backslashes in ``replacement`` literal.
                return pattern.sub(lambda _match: replacement, text)

        if phrase_ids is None:
            wanted = sorted(
                {
                    int(row["phrase_id"])
                    for row in self.find_rows(
                        query,
                        regex=regex,
                        case_sensitive=case_sensitive,
                        area=area,
                        tabs=tabs,
                        match=match,
                        left_tab_id=left_tab_id,
                        right_tab_id=right_tab_id,
                    )
                }
            )
        else:
            wanted = list(dict.fromkeys(int(item) for item in phrase_ids))

        texts: dict[int, str] = {}
        for chunk in _chunks(wanted):
            marks = ",".join("?" * len(chunk))
            for row in self._conn.execute(
                f"SELECT Id, Phrase FROM Phrases WHERE Id IN ({marks})", tuple(chunk)
            ):
                texts[int(row[0])] = crypto.decrypt_text(str(row[1] or ""))

        existing: dict[str, set[int]] = defaultdict(set)
        for record in self._iter_phrases("all"):
            existing[record.text.strip().casefold()].add(record.pid)
        taken: set[str] = set()
        results: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        updates: list[tuple[int, str]] = []
        try:
            for phrase_id in wanted:
                text = texts.get(phrase_id)
                if text is None:
                    skipped.append(
                        {
                            "phrase_id": phrase_id,
                            "phrase": "",
                            "replacement": "",
                            "reason": "missing",
                            "message": f"Фраза #{phrase_id} не найдена",
                        }
                    )
                    continue
                updated = new_text(text)
                if updated == text:
                    continue
                if not updated.strip():
                    skipped.append(
                        {
                            "phrase_id": phrase_id,
                            "phrase": text,
                            "replacement": updated,
                            "reason": "empty",
                            "message": f'Замена фразы "{text}" пропущена: пустой результат',
                        }
                    )
                    continue
                key = updated.strip().casefold()
                # The reference refuses to create a duplicate phrase; the
                # phrase's own old text is not a conflict.
                if key in taken or existing.get(key, set()) - {phrase_id}:
                    skipped.append(
                        {
                            "phrase_id": phrase_id,
                            "phrase": text,
                            "replacement": updated,
                            "reason": "duplicate",
                            "message": (
                                f'Замена фразы "{text}" на фразу "{updated}" не может '
                                f'быть произведена, так как фраза "{updated}" уже существует'
                            ),
                        }
                    )
                    continue
                taken.add(key)
                updates.append((phrase_id, updated))
                results.append(
                    {
                        "phrase_id": phrase_id,
                        "old_phrase": text,
                        "new_phrase": updated,
                        "replaced": True,
                    }
                )
        except re.error as exc:
            raise KapError(f"invalid regular expression replacement: {exc}") from exc

        if updates:
            conn = self._write_conn()
            with self._lock, transaction(conn):
                for phrase_id, text in updates:
                    encrypted = crypto.encrypt(text)
                    conn.execute(
                        "UPDATE Phrases SET Phrase = ? WHERE Id = ?",
                        (encrypted, phrase_id),
                    )
                    conn.execute(
                        "UPDATE ResTable SET Phrase = ? WHERE isGroup = 0 AND PhraseID = ?",
                        (encrypted, phrase_id),
                    )
        return {
            "replaced": len(updates),
            "results": results,
            "skipped": skipped,
            "changed_ids": [phrase_id for phrase_id, _text in updates],
        }

    # ------------------------------------------------------------------
    # filters
    # ------------------------------------------------------------------
    def filter_phrases(
        self, expression: str, tab: str = "results", *, include_groups: bool = False
    ) -> list[int]:
        """Return master ids of phrases matching a boolean filter.

        The grammar is documented in the module docstring.  Matching is a
        case-insensitive substring test per term.

        Args:
            expression: Filter expression (``AND``/``OR``/``+``/``-``,
                quotes, parentheses).
            tab: ``"results"`` or ``"clusters"``; selects which phrases are
                considered.
            include_groups: CLN-12 parity.  When true, the decrypted group
                path is appended to the phrase text before evaluation, so a
                term can match a group or category name.

        Returns:
            Sorted master ``Phrases.Id`` values.

        Raises:
            KapError: If the expression is invalid or the tab is unknown.
        """
        tab = db.normalize_tab(tab)
        predicate = _compile_filter(expression)
        paths: dict[int, str] = {}
        parents: dict[int, set[int]] = {}
        if include_groups:
            paths = self._group_paths(tab)
            parents = self._phrase_group_ids(tab)
        result: list[int] = []
        for record in self._iter_phrases(tab):
            text = record.text
            if include_groups:
                extra = " ".join(
                    paths.get(group_id, "")
                    for group_id in sorted(parents.get(record.pid, ()))
                )
                if extra:
                    text = f"{text} {extra}"
            if predicate(text):
                result.append(record.pid)
        return result

    def inline_filter(
        self,
        text: str,
        operator: str = "contains",
        *,
        words: int | None = None,
        tab: str = "clusters",
        include_groups: bool = False,
    ) -> list[int]:
        """Return master ids matching the reference inline pane filter.

        The reference filter bar offers ``Содержит`` (contains),
        ``Не содержит`` (does not contain) and ``Состоит из`` (consists of)
        plus a word-count constraint.  The filter is view-only: it never
        changes ``Phrases.Visible``.

        Args:
            text: Filter text.
            operator: ``"contains"``, ``"not_contains"`` or ``"equals"``
                (``"Состоит из"``); Russian labels are accepted.
            words: Exact word count the phrase must have, or ``None``.
            tab: ``"clusters"`` (left working set) or ``"results"``.
            include_groups: CLN-12: also match the decrypted group path.

        Returns:
            Sorted master ``Phrases.Id`` values.

        Raises:
            KapError: If the text is empty, the operator is unknown or the
                tab is unknown.
        """
        tab = db.normalize_tab(tab)
        choice = _normalize_choice(operator, _INLINE_OPERATORS, "filter operator")
        needle = " ".join((text or "").casefold().split())
        if not needle:
            raise KapError("filter text must not be empty")
        if words is not None and int(words) < 0:
            raise KapError("word count must not be negative")
        paths: dict[int, str] = {}
        parents: dict[int, set[int]] = {}
        if include_groups:
            paths = self._group_paths(tab)
            parents = self._phrase_group_ids(tab)
        result: list[int] = []
        for record in self._iter_phrases(tab):
            candidate = record.text
            if include_groups:
                extra = " ".join(
                    paths.get(group_id, "")
                    for group_id in sorted(parents.get(record.pid, ()))
                )
                if extra:
                    candidate = f"{candidate} {extra}"
            normalized = " ".join(candidate.casefold().split())
            if choice == "contains":
                matched = needle in normalized
            elif choice == "not_contains":
                matched = needle not in normalized
            else:
                # "Состоит из": the phrase consists of exactly these words.
                matched = _tokens(candidate) == _tokens(needle)
            if matched and words is not None:
                matched = len(_tokens(record.text)) == int(words)
            if matched:
                result.append(record.pid)
        return result

    def filter_by_parameters(
        self, expression: str, tab: str = "results"
    ) -> list[int]:
        """Return phrase ids matching ``field OP value`` comparisons (CLN-06).

        Fields are ``ParValueImp`` columns (``P_N1``, ``CPC``, ...) plus
        ``phrase``/``text``, ``marker``, ``cluster`` and ``sort_order``.
        Operators are ``= != > >= < <= LIKE``; combine with AND/OR/NOT and
        parentheses.  Numeric operators require numeric values.
        """
        tab = db.normalize_tab(tab)
        tree = _ParamParser(_param_tokens(expression)).parse()
        conn = self._conn
        allowed = {
            str(row[1]).casefold()
            for row in conn.execute("PRAGMA table_info(ParValueImp)")
        }
        allowed |= {"pid", "phrase", "text", "marker", "cluster", "sort_order"}
        for field in _param_fields(tree):
            if field.casefold() not in allowed:
                raise KapError(f"unknown filter field {field!r}")
        sql = (
            "SELECT p.Id AS pid, p.Phrase AS p_phrase, p.Marker AS marker, "
            "p.SortOrder AS sort_order, p.Cluster AS cluster, v.* "
            "FROM Phrases p LEFT JOIN ParValueImp v ON v.ID = p.Id "
            "WHERE p.Disabled = 0"
        )
        if tab == db.RESULT_TAB:
            sql += (
                " AND EXISTS (SELECT 1 FROM ResTable r WHERE r.isGroup = 0 "
                "AND r.PhraseID = p.Id)"
            )
        else:
            sql += " AND p.Visible = 1"
        result: list[int] = []
        for row in conn.execute(sql):
            values = {str(key).casefold(): row[key] for key in row.keys()}
            text = crypto.decrypt_text(str(row["p_phrase"] or ""))
            values["pid"] = int(row["pid"])
            values["phrase"] = text
            values["text"] = text
            if _eval_param(tree, values):
                result.append(int(row["pid"]))
        return sorted(result)

    def phrases_without_serp(self, tab: str = "results") -> list[int]:
        """Return phrase ids with no ``SprUrls`` rows (CLN-07)."""
        tab = db.normalize_tab(tab)
        conn = self._conn
        if not db.table_exists(conn, "SprUrls"):
            return [record.pid for record in self._iter_phrases(tab)]
        sql = (
            "SELECT p.Id FROM Phrases p WHERE p.Disabled = 0 AND NOT EXISTS "
            "(SELECT 1 FROM SprUrls s WHERE s.id_phrase = p.Id)"
        )
        if tab == db.RESULT_TAB:
            sql += (
                " AND EXISTS (SELECT 1 FROM ResTable r WHERE r.isGroup = 0 "
                "AND r.PhraseID = p.Id)"
            )
        else:
            sql += " AND p.Visible = 1"
        return sorted(int(row[0]) for row in conn.execute(sql + " ORDER BY p.Id"))

    def find_groups(self, query: str, tab: str = "results") -> list[int]:
        """Return group ids whose name or path contains ``query`` (CLN-10)."""
        tab = db.normalize_tab(tab)
        needle = (query or "").casefold()
        paths = self._group_paths(tab)
        return sorted(
            group_id
            for group_id, path in paths.items()
            if not needle or needle in path.casefold()
        )

    def set_marker(self, phrase_ids: Iterable[int], marker: bool = True) -> int:
        """Set or clear ``Phrases.Marker`` for ``phrase_ids`` (CLN-11)."""
        ids = sorted({int(phrase_id) for phrase_id in phrase_ids})
        if not ids:
            return 0
        conn = self._write_conn()
        changed = 0
        with self._lock, transaction(conn):
            for chunk in _chunks(ids):
                marks = ",".join("?" * len(chunk))
                cursor = conn.execute(
                    f"UPDATE Phrases SET Marker = ? WHERE Id IN ({marks})",
                    (1 if marker else 0, *chunk),
                )
                changed += int(cursor.rowcount or 0)
        return changed

    # ------------------------------------------------------------------
    # colours
    # ------------------------------------------------------------------
    def set_color(self, phrase_ids: Iterable[int], color: Any) -> int:
        """Set the row colour of phrases on both tabs.

        Args:
            phrase_ids: Master ``Phrases.Id`` values.
            color: Integer ARGB value, ``-1``/``None``/``"none"`` to clear,
                a name from the default palette, or ``#RRGGBB`` /
                ``#AARRGGBB``.

        Returns:
            Number of existing master phrases updated.
        """
        value = _parse_color(color)
        ids = sorted({int(item) for item in phrase_ids})
        if not ids:
            return 0
        conn = self._write_conn()
        updated = 0
        with self._lock, transaction(conn):
            for chunk in _chunks(ids):
                placeholders = ",".join("?" * len(chunk))
                updated += int(
                    conn.execute(
                        f"UPDATE Phrases SET BackColor = ? WHERE Id IN ({placeholders})",
                        [value, *chunk],
                    ).rowcount
                    or 0
                )
                conn.execute(
                    f"UPDATE ResTable SET BackColor = ? WHERE isGroup = 0 "
                    f"AND PhraseID IN ({placeholders})",
                    [value, *chunk],
                )
        return updated

    def clear_color(self, phrase_ids: Iterable[int]) -> int:
        """Clear the row colour of phrases; return the number updated."""
        return self.set_color(phrase_ids, -1)

    # ------------------------------------------------------------------
    # trash
    # ------------------------------------------------------------------
    def trash(self, phrase_ids: Iterable[int]) -> int:
        """Move phrases to the trash state (``Disabled=1`` on both tables).

        The operation is idempotent and reversible with :meth:`restore`.
        The reference's basket node is approximated by the documented
        ``Disabled`` flags; the tree position is preserved.

        Returns:
            Number of existing master phrases affected.
        """
        return self._set_disabled(phrase_ids, 1)

    def restore(self, phrase_ids: Iterable[int]) -> int:
        """Restore phrases from the trash state; return the number affected."""
        return self._set_disabled(phrase_ids, 0)

    def _set_disabled(self, phrase_ids: Iterable[int], value: int) -> int:
        ids = sorted({int(item) for item in phrase_ids})
        if not ids:
            return 0
        conn = self._write_conn()
        affected = 0
        with self._lock, transaction(conn):
            for chunk in _chunks(ids):
                placeholders = ",".join("?" * len(chunk))
                affected += int(
                    conn.execute(
                        f"UPDATE Phrases SET Disabled = ? WHERE Id IN ({placeholders})",
                        [int(value), *chunk],
                    ).rowcount
                    or 0
                )
                conn.execute(
                    f"UPDATE ResTable SET Disabled = ? WHERE isGroup = 0 "
                    f"AND PhraseID IN ({placeholders})",
                    [int(value), *chunk],
                )
        return affected
