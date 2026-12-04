"""Vendor seed rows for a brand-new ``.kap`` project.

Generated from an actually fresh KeyAssort project (``oracle-empty.kap``,
created with ``Файл → Создать новый проект`` and closed before any import)
and kept as plain tuples so ``KapProject.create`` does not depend on a binary
template.  The schema itself is identical to ``schema.sql``; only the seed
rows differ from an in-use project (``col-base.kap`` had 45 properties, 15
columns and a sentinel cluster because it had been opened and edited).

Update together with ``schema.sql`` and ``docs/schema.sql``.
"""

from __future__ import annotations

#: ``(PropertyName, PropertyValue, Description)`` — 24 rows.
PROPERTIES: tuple[tuple[str, str, str], ...] = [
    ("CntTOP", "10", "Текущий ТОП для Яндекса"),
    ("VersionProjectDB", "16", ""),
    ("ydxRegion", "-1", ""),
    ("GoogleXMLDomen", ".com", ""),
    ("GoogleXMLCountry", "0", ""),
    ("GoogleXMLLang", "-", ""),
    ("GoogleXMLUULE", "0", ""),
    ("WRegionRiver", "", ""),
    ("WDevice", "all", ""),
    ("URLRelevantPage", "", ""),
    ("AutoCollectEnabled", "0", ""),
    ("AutoCollectTimeStart", "01.01.2000 00:00:00", ""),
    ("AutoCollectMonday", "0", ""),
    ("AutoCollectTuesday", "0", ""),
    ("AutoCollectWednesday", "0", ""),
    ("AutoCollectThursday", "0", ""),
    ("AutoCollectFriday", "0", ""),
    ("AutoCollectSaturday", "0", ""),
    ("AutoCollectSunday", "0", ""),
    ("WidthLeft_Phrase", "302", ""),
    ("WidthLeft_StrongClustering", "50", ""),
    ("WidthLeft_CountItems", "60", ""),
    ("WidthRight_Phrase", "320", ""),
    ("WidthRight_CountItems", "60", ""),
]

#: ``(ParamName, ParamType, NameIn, ParamNameNew, GrOper, prImp, WSType,
#: Position, Visible, ColumnType)`` — the 7 columns of a fresh project.
COLUMNS_SETTINGS: tuple[tuple[object, ...], ...] = [
    ("Кластер/Фраза", "строковое", "Phrase", "Кластер/Фраза", "", 1, "", 1, 1, 2),
    ("кол-во", "строковое", "CountItems", "кол-во", "", 1, "", 2, 1, 1),
    ("Я - Geo", "числовое", "GeoMatchesYandex", "Я - Geo", "", 1, "", 3, 0, 1),
    ("G - Geo", "числовое", "GeoMatchesGoogle", "G - Geo", "", 1, "", 4, 0, 1),
    ("Гл-х Страниц", "строковое", "CntMainPage", "Гл-х Страниц Яндекс", "", 1, "", 5, 0, 1),
    ("Релевантная страница", "строковое", "RelevantPage", "Релевантная страница", "", 1, "", 6, 0, 1),
    ("Комментарий", "строковое", "Comment", "Комментарий", "", 1, "", 7, 0, 1),
]

#: ``(IdTab, NameIn, Visible, Position, AdvancedColumnMode)`` — 7 columns ×
#: the two base tabs, positions 1..7 (the oracle numbering starts at 1).
COLUMNS_SETTINGS_BY_TABS: tuple[tuple[int, str, int, int, int], ...] = [
    (1, "Phrase", 1, 1, 0),
    (1, "CountItems", 1, 2, 0),
    (1, "GeoMatchesYandex", 0, 3, 0),
    (1, "GeoMatchesGoogle", 0, 4, 0),
    (1, "CntMainPage", 0, 5, 0),
    (1, "RelevantPage", 0, 6, 0),
    (1, "Comment", 0, 7, 0),
    (2, "Phrase", 1, 1, 0),
    (2, "CountItems", 1, 2, 0),
    (2, "GeoMatchesYandex", 0, 3, 0),
    (2, "GeoMatchesGoogle", 0, 4, 0),
    (2, "CntMainPage", 0, 5, 0),
    (2, "RelevantPage", 0, 6, 0),
    (2, "Comment", 0, 7, 0),
]

#: ``(id, Name, TypeTab, URLforClustering, Disabled, Position)``.
TABS: tuple[tuple[object, ...], ...] = (
    (1, "Вкладка", 0, "", 0, 0),
    (2, "Вкладка", 1, "", 0, 0),
)

#: The single top-level right-pane group every fresh project contains.
#: ``(parentID, isGroup, NameGroup, Phrase, PhraseID, BackColor, Disabled,
#: SortOrder, idUrlSite, idTab, Comment)``.  ``NameGroup`` is encrypted at
#: insert time; ``Phrase`` stays empty for groups (oracle).
ROOT_GROUP: tuple[object, ...] = (
    0,
    1,
    "Новая категория",
    "",
    0,
    -1,
    0,
    1,
    -1,
    2,
    "",
)
