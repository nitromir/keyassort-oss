"""Vendor seed rows for a brand-new ``.kap`` project.

Generated from a clean KeyAssort project (``col-base.kap``, 21 tables,
38 schema objects) and kept as plain tuples so ``KapProject.create`` does not
depend on a binary template.  Update together with ``schema.sql`` and
``docs/schema.sql``.
"""

from __future__ import annotations

#: ``(PropertyName, PropertyValue, Description)`` — 45 rows.
PROPERTIES: tuple[tuple[str, str, str], ...] = [('AutoCollectEnabled', '0', ''),
 ('AutoCollectFriday', '0', ''),
 ('AutoCollectMonday', '0', ''),
 ('AutoCollectSaturday', '0', ''),
 ('AutoCollectSunday', '0', ''),
 ('AutoCollectThursday', '0', ''),
 ('AutoCollectTimeStart', '01.01.2000 00:00:00', ''),
 ('AutoCollectTuesday', '0', ''),
 ('AutoCollectWednesday', '0', ''),
 ('CntTOP', '20', 'Текущий ТОП для Яндекса'),
 ('GoogleXMLCountry', '0', ''),
 ('GoogleXMLDomen', '.com', ''),
 ('GoogleXMLLang', '-', ''),
 ('GoogleXMLUULE', '0', ''),
 ('URLRelevantPage', '', ''),
 ('VersionProjectDB', '16', ''),
 ('WDevice', 'all', ''),
 ('WRegionRiver', '', ''),
 ('WidthLeft_CountItems', '148', ''),
 ('WidthLeft_GeoMatchesGoogle', '60', ''),
 ('WidthLeft_GeoMatchesYandex', '60', ''),
 ('WidthLeft_Location', '186', ''),
 ('WidthLeft_P_N1', '159', ''),
 ('WidthLeft_P_N2', '60', ''),
 ('WidthLeft_P_N3', '60', ''),
 ('WidthLeft_P_N4', '101', ''),
 ('WidthLeft_P_S1', '60', ''),
 ('WidthLeft_P_S2', '60', ''),
 ('WidthLeft_P_S3', '127', ''),
 ('WidthLeft_P_S4', '149', ''),
 ('WidthLeft_Phrase', '389', ''),
 ('WidthLeft_SearchPhrase', '125', ''),
 ('WidthLeft_StrongClustering', '50', ''),
 ('WidthRight_CountItems', '90', ''),
 ('WidthRight_P_N1', '114', ''),
 ('WidthRight_P_N2', '60', ''),
 ('WidthRight_P_N3', '60', ''),
 ('WidthRight_P_N4', '60', ''),
 ('WidthRight_P_S1', '60', ''),
 ('WidthRight_P_S2', '60', ''),
 ('WidthRight_P_S3', '60', ''),
 ('WidthRight_P_S4', '60', ''),
 ('WidthRight_Phrase', '273', ''),
 ('ydxRegion', '-1', ''),
 ('ydxRegionRiver', '-1', '')]

#: ``(ParamName, ParamType, NameIn, ParamNameNew, GrOper, prImp, WSType,
#: Position, Visible, ColumnType)`` — 15 rows.
COLUMNS_SETTINGS: tuple[tuple[object, ...], ...] = [('Keyword', 'строковое', 'Phrase', 'Кластер/Фраза', '', 1, '', 1, 1, 2),
 ('кол-во', 'строковое', 'CountItems', 'кол-во', '', 0, '', 2, 1, 1),
 ('Я - Geo', 'числовое', 'GeoMatchesYandex', 'Я - Geo', '', 0, '', 3, 0, 1),
 ('G - Geo', 'числовое', 'GeoMatchesGoogle', 'G - Geo', '', 0, '', 4, 0, 1),
 ('Гл-х Страниц', 'строковое', 'CntMainPage', 'Гл-х Страниц Яндекс', '', 0, '', 5, 0, 1),
 ('Релевантная страница', 'строковое', 'RelevantPage', 'Релевантная страница', '', 0, '', 6, 0, 1),
 ('Комментарий', 'строковое', 'Comment', 'Комментарий', '', 0, '', 7, 0, 1),
 ('Min search volume', 'числовое', 'P_N1', 'Min search volume', '', 1, '', 7, 1, 0),
 ('Max search volume', 'числовое', 'P_N2', 'Max search volume', '', 1, '', 8, 1, 0),
 ('Competition', 'строковое', 'P_S1', 'Competition', '', 1, '', 9, 1, 0),
 ('Competition index', 'числовое', 'P_N3', 'Competition index', '', 1, '', 10, 1, 0),
 ('CPC', 'числовое', 'P_N4', 'CPC', '', 1, '', 11, 1, 0),
 ('Market', 'строковое', 'P_S2', 'Market', '', 1, '', 12, 1, 0),
 ('Language', 'строковое', 'P_S3', 'Language', '', 1, '', 13, 1, 0),
 ('Vertical', 'строковое', 'P_S4', 'Vertical', '', 1, '', 14, 1, 0)]

#: ``(IdTab, NameIn, Visible, Position, AdvancedColumnMode)`` — 15 columns ×
#: the two base tabs.
COLUMNS_SETTINGS_BY_TABS: tuple[tuple[int, str, int, int, int], ...] = [(1, 'Phrase', 1, 0, 0),
 (1, 'CountItems', 1, 1, 0),
 (1, 'GeoMatchesYandex', 0, 2, 0),
 (1, 'GeoMatchesGoogle', 0, 3, 0),
 (1, 'CntMainPage', 0, 4, 0),
 (1, 'RelevantPage', 0, 5, 0),
 (1, 'Comment', 0, 6, 0),
 (1, 'P_N1', 1, 7, 0),
 (1, 'P_N2', 1, 8, 0),
 (1, 'P_S1', 1, 9, 0),
 (1, 'P_N3', 1, 10, 0),
 (1, 'P_N4', 1, 11, 0),
 (1, 'P_S2', 1, 12, 0),
 (1, 'P_S3', 1, 13, 0),
 (1, 'P_S4', 1, 14, 0),
 (2, 'Phrase', 1, 0, 0),
 (2, 'CountItems', 1, 1, 0),
 (2, 'GeoMatchesYandex', 0, 2, 0),
 (2, 'GeoMatchesGoogle', 0, 3, 0),
 (2, 'CntMainPage', 0, 4, 0),
 (2, 'RelevantPage', 0, 5, 0),
 (2, 'Comment', 0, 6, 0),
 (2, 'P_N1', 1, 7, 0),
 (2, 'P_N2', 1, 8, 0),
 (2, 'P_S1', 1, 9, 0),
 (2, 'P_N3', 1, 10, 0),
 (2, 'P_N4', 1, 11, 0),
 (2, 'P_S2', 1, 12, 0),
 (2, 'P_S3', 1, 13, 0),
 (2, 'P_S4', 1, 14, 0)]

#: ``(id, Name, TypeTab, URLforClustering, Disabled, Position)``.
TABS: tuple[tuple[object, ...], ...] = (
    (1, "Вкладка", 0, "", 0, 0),
    (2, "Вкладка", 1, "", 0, 0),
)

#: The vendor's empty-URL placeholder referenced by ``ListUrls``.
EMPTY_URL_ID = 18
