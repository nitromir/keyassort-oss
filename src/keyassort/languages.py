"""Language detection, grouping and splitting for ``.kap`` projects.

This module is a cleaned-up port of the reference scripts
``kap_language_groups.py`` and ``kap_split_mixed_groups.py``.  It contains no
database access: callers pass decrypted group names and ``ParValueImp.P_S3``
language counts, and receive a plan they can execute.

The detection heuristics are deliberately the same as in the reference
implementation, because they encode decisions about a real project:

* Japanese and Korean are detected by script;
* Cyrillic names are Russian unless they contain Ukrainian-specific letters;
* Latin names use the dominant phrase language when it is unambiguous,
  otherwise German/Spanish keyword lists, otherwise English.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping

__all__ = [
    "DE_RE",
    "ES_RE",
    "LANG_CODES",
    "LANG_LABELS",
    "LANG_NAMES",
    "LANG_ORDER",
    "UK_LETTERS",
    "GroupLanguageInfo",
    "SplitPlan",
    "detect_language",
    "detect_script",
    "is_language_category",
    "language_code",
    "language_label",
    "plan_split",
]

#: Display labels used by the reference project for top-level language groups.
LANG_NAMES: dict[str, str] = {
    "en": "АНГЛИЙСКИЙ",
    "ja": "ЯПОНСКИЙ",
    "ru": "РУССКИЙ",
    "de": "НЕМЕЦКИЙ",
    "es": "ИСПАНСКИЙ",
    "ko": "КОРЕЙСКИЙ",
    "uk": "УКРАИНСКИЙ",
}
#: Alias kept for readability in callers that build UI labels.
LANG_LABELS = LANG_NAMES
#: Short suffixes used when naming split subgroups, e.g. ``"group [DE]"``.
LANG_CODES: dict[str, str] = {
    "en": "EN",
    "ja": "JA",
    "ru": "RU",
    "de": "DE",
    "es": "ES",
    "ko": "KO",
    "uk": "UK",
}
#: Order in which language categories are created and displayed.
LANG_ORDER: list[str] = ["en", "ja", "ru", "de", "es", "ko", "uk"]

#: Letters that only occur in Ukrainian among Cyrillic languages.
UK_LETTERS: set[str] = set("іїєґІЇЄҐ")

DE_RE = re.compile(
    r"\b(für|und|der|die|das|mit|von|im|zur|verwaltung|handwerk|rechnung|"
    r"auftrag|kunden|personal|lager|reinigung|bau|dach|fenster|werkstatt|"
    r"vermietung|spedition|buchhaltung|steuer|termin|veranstaltung|hochzeit|"
    r"immobilien|umzug|bestattung|fotograf|forst|programm)\b"
    r"|(verwaltung|bestattung|friedhof|miet|mieter|bewerber|friseur|forst|"
    r"schüler|schuler|rechnung|buchhaltung|handwerk|werkstatt|vermietung|"
    r"spedition|steuer|termin|veranstaltung|hochzeit|immobilien|umzug|"
    r"reinigung|lager|auftrag|angebot|dach|fenster|bau|programm|kostenlos|"
    r"vergleich|mittelstand|kleinunternehmer|handwerker|kfz)",
    re.I,
)
ES_RE = re.compile(
    r"\b(para|del|la|el|los|las|gestión|gestion|reservas|citas|facturación|"
    r"facturacion|clientes|empresas|inmobiliaria|alquiler|taller|limpieza|"
    r"eventos|bodas|fotografía|fotografia|cementerio|programa|aplicación|aplicacion)\b",
    re.I,
)

_JA_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_KO_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


@dataclass(slots=True)
class GroupLanguageInfo:
    """Input record for :func:`plan_split`.

    Attributes:
        id: Group id.
        name: Decrypted group name.
        parent_id: Parent group id.
        assigned: Language code of the language category the group currently
            belongs to, or ``None`` when the group is not under one.
        counts: Phrase counts per language code taken from
            ``ParValueImp.P_S3``.
    """

    id: int
    name: str
    parent_id: int = 0
    assigned: str | None = None
    counts: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class SplitPlan:
    """One group that should be split into per-language subgroups.

    Attributes:
        group_id: Source group id.
        group_name: Decrypted source group name.
        assigned: Language code the source group is assigned to.
        counts: Full language distribution of the group.
        targets: Language code to phrase count for every slice that should be
            moved into a new subgroup.
    """

    group_id: int
    group_name: str
    assigned: str
    counts: dict[str, int]
    targets: dict[str, int]

    def new_group_name(self, language: str) -> str:
        """Return the name for the subgroup holding ``language`` phrases."""
        return f"{self.group_name} [{LANG_CODES.get(language, language.upper())}]"

    def to_dict(self) -> dict[str, object]:
        """Return a JSON serialisable representation of the plan."""
        return {
            "group_id": self.group_id,
            "group_name": self.group_name,
            "assigned": self.assigned,
            "counts": dict(self.counts),
            "targets": dict(self.targets),
            "new_groups": {lang: self.new_group_name(lang) for lang in self.targets},
        }


def detect_script(text: str) -> str:
    """Classify the writing system of ``text``.

    Returns:
        One of ``"ja"``, ``"ko"``, ``"cyr"``, ``"lat"`` or ``"other"``.
        Han-only text is reported as Japanese, matching the reference
        implementation, because the projects it was built for use Japanese.
    """
    if _JA_KANA_RE.search(text):
        return "ja"
    if _KO_HANGUL_RE.search(text):
        return "ko"
    if _HAN_RE.search(text):
        return "ja"
    if _CYRILLIC_RE.search(text):
        return "cyr"
    if _LATIN_RE.search(text):
        return "lat"
    return "other"


def language_label(code: str) -> str:
    """Return the KeyAssort category label for a language code."""
    return LANG_NAMES.get(code, code.upper())


def language_code(label: str) -> str | None:
    """Return the language code for a KeyAssort category label, if any."""
    for code, name in LANG_NAMES.items():
        if name == label:
            return code
    return None


def is_language_category(name: str) -> str | None:
    """Return the language code when ``name`` is a language category label."""
    return language_code(name.strip())


def detect_language(name: str, counts: Mapping[str, int] | None = None) -> str:
    """Infer the language of a group from its name and phrase languages.

    Args:
        name: Decrypted group name.
        counts: Phrase counts per language code from ``ParValueImp.P_S3``.

    Returns:
        A language code from :data:`LANG_NAMES`.  Unknown input falls back to
        ``"en"``, matching the reference implementation.
    """
    counts = dict(counts or {})
    script = detect_script(name)
    if script in ("ja", "ko"):
        return script
    if script == "cyr":
        if any(char in UK_LETTERS for char in name):
            return "uk"
        return "ru"
    if script == "lat":
        nonempty = sorted(((key, value) for key, value in counts.items() if key), key=lambda kv: -kv[1])
        if nonempty:
            best, count = nonempty[0]
            second = nonempty[1][1] if len(nonempty) > 1 else 0
            if count >= 2 and count > second and best in ("de", "es", "en"):
                return best
        german = bool(DE_RE.search(name))
        spanish = bool(ES_RE.search(name))
        if german and not spanish:
            return "de"
        if spanish and not german:
            return "es"
        return "en"
    nonempty = {key: value for key, value in counts.items() if key}
    if nonempty:
        return max(nonempty.items(), key=lambda kv: kv[1])[0]
    return "en"


def plan_split(
    groups: Iterable[GroupLanguageInfo],
    min_phrases: int = 5,
) -> list[SplitPlan]:
    """Build a split plan for groups that mix several languages.

    A group is split only when:

    * its phrases contain at least two distinct languages;
    * the group keeps at least ``min_phrases`` phrases in its assigned
      language (so the source group does not become a micro group);
    * each new slice holds at least ``min_phrases`` phrases.

    Args:
        groups: Group records with their language distribution.
        min_phrases: Minimum number of phrases for a group to be created or
            kept, mirroring ``kap_split_mixed_groups.py --min``.

    Returns:
        The plans, ordered like the input.
    """
    if min_phrases < 1:
        raise ValueError("min_phrases must be >= 1")
    plans: list[SplitPlan] = []
    for info in groups:
        counts = {key: value for key, value in info.counts.items() if key}
        if len(counts) < 2:
            continue
        assigned = info.assigned or detect_language(info.name, info.counts)
        primary = int(info.counts.get(assigned, 0))
        if primary < min_phrases:
            continue
        targets = {
            language: int(count)
            for language, count in counts.items()
            if language != assigned and count >= min_phrases
        }
        if not targets:
            continue
        plans.append(
            SplitPlan(
                group_id=info.id,
                group_name=info.name,
                assigned=assigned,
                counts=dict(info.counts),
                targets=targets,
            )
        )
    return plans
