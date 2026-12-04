"""Батч 5: SERP-импорт, merge, clamp глубины и реальная ``.kc4``-фикстура.

Фикстура ``tests/data/oracle-export.kc4`` — фрагмент настоящего экспорта
оракула ``D:/Temp/ka-ui-test/export-test.kc4`` (KeyAssort 3.2.5, меню
«Экспорт → Key Collector XML»): группа ``lms learning management system``
с двумя фразами и TOP-10 сохранена байт-в-байт, обёртка ``XMLFieldsKC``
повторяет структуру исходника.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import xml.etree.ElementTree as ET

from keyassort.crypto import encrypt
from keyassort.db import transaction
from keyassort.formats import (
    MAX_IMPORT_DEPTH,
    _collapse_serp_rows,
    import_kc4,
    import_structure_groups,
    import_structure_txt,
    merge_projects,
    read_kc4,
    write_kc_xml,
)
from keyassort.kap import KapProject
from _kap_fixture import build_project

ROOT = Path(__file__).resolve().parents[1]
ORACLE_KC4 = ROOT / "tests" / "data" / "oracle-export.kc4"


def _ensure_listurls(project: KapProject) -> None:
    with transaction(project.connection):
        project.connection.execute("CREATE TABLE IF NOT EXISTS ListUrls (id_url INTEGER NULL)")


def _build_kc4_serp(path: Path, *, deep_groups: int = 0) -> Path:
    """KC4 SQLite с флагами SERP, дублем хоста и закреплённым URL."""
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE Groups (Id INTEGER PRIMARY KEY, ParentId INTEGER, Name TEXT)"
        )
        if deep_groups:
            for index in range(1, deep_groups + 1):
                conn.execute(
                    "INSERT INTO Groups (Id, ParentId, Name) VALUES (?, ?, ?)",
                    (index, index - 1, f"Группа {index}"),
                )
            group_id = deep_groups
        else:
            conn.execute(
                "INSERT INTO Groups (Id, ParentId, Name) VALUES (1, 0, 'Серп')"
            )
            group_id = 1
        conn.execute(
            "CREATE TABLE Keywords (Id INTEGER PRIMARY KEY, Keyword TEXT, GroupId INTEGER)"
        )
        conn.execute(
            "INSERT INTO Keywords (Id, Keyword, GroupId) VALUES (1, 'глубокая фраза', ?)",
            (group_id,),
        )
        conn.execute("CREATE TABLE SearchEngines (Id INTEGER PRIMARY KEY, Name TEXT)")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (1, 'Yandex')")
        conn.execute("INSERT INTO SearchEngines (Id, Name) VALUES (2, 'Google')")
        conn.execute(
            "CREATE TABLE SerpUrls (KeywordId INTEGER, SearchEngineId INTEGER, "
            "Position INTEGER, Url TEXT, nps INTEGER, prSpectr INTEGER, "
            "prNewRes INTEGER, Disabled INTEGER)"
        )
        conn.executemany(
            "INSERT INTO SerpUrls (KeywordId, SearchEngineId, Position, Url, nps, "
            "prSpectr, prNewRes, Disabled) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 2, 1, "https://a.example/one", 0, 1, 0, 0),
                (1, 2, 2, "https://www.a.example/two", 1, 0, 1, 0),
                (1, 2, 3, "https://b.example/three", 0, 0, 0, 1),
                (1, 1, 1, "https://c.example/one", 0, 0, 0, 0),
            ],
        )
        conn.execute("CREATE TABLE UrlsAll (Id INTEGER PRIMARY KEY, Url TEXT)")
        conn.execute(
            "INSERT INTO UrlsAll (Id, Url) VALUES (1, 'https://pinned.example/page')"
        )
        conn.execute("CREATE TABLE ListUrls (Id_url INTEGER)")
        conn.execute("INSERT INTO ListUrls (Id_url) VALUES (1)")
        conn.commit()
    finally:
        conn.close()
    return path


def _serp_rows(project: KapProject, phrase_id: int, engine: int) -> list[tuple]:
    return [
        tuple(row)
        for row in project.connection.execute(
            "SELECT npp, nps, prSpectr, prNewRes, Disabled FROM SprUrls "
            "WHERE id_phrase = ? AND SearchSystem = ? ORDER BY npp",
            (phrase_id, engine),
        )
    ]


def test_kc4_serp_fields_hosts_and_list_urls(tmp_path):
    source = _build_kc4_serp(tmp_path / "serp.kc4")
    imported = read_kc4(source)
    phrase = imported.phrases[0]
    assert phrase.serp["Google"] == [
        "https://a.example/one",
        "https://b.example/three",
    ]
    assert [row["position"] for row in phrase.serp_details["Google"]] == [1, 3]
    assert phrase.serp_details["Google"][0]["prSpectr"] == 1
    assert phrase.serp_details["Google"][1]["Disabled"] == 1
    assert imported.list_urls == ["https://pinned.example/page"]

    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        _ensure_listurls(project)
        summary = import_kc4(project, source)
        assert summary["serp_rows"] == 3
        assert summary["list_urls"] == 1
        phrase_id = int(
            project.connection.execute(
                "SELECT id_phrase FROM SprUrls ORDER BY id_phrase DESC LIMIT 1"
            ).fetchone()[0]
        )
        assert _serp_rows(project, int(phrase_id), 2) == [
            (1, 0, 1, 0, 0),
            (2, 0, 0, 0, 1),
        ]
        assert _serp_rows(project, int(phrase_id), 1) == [(1, 0, 0, 0, 0)]
        assert project.connection.execute("SELECT count(*) FROM ListUrls").fetchone()[0] == 1


def test_kc4_serp_reimport_replaces_instead_of_accumulating(tmp_path):
    source = _build_kc4_serp(tmp_path / "serp.kc4")
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        _ensure_listurls(project)
        first = import_kc4(project, source)
        phrase_id = int(
            project.connection.execute(
                "SELECT id_phrase FROM SprUrls ORDER BY id_phrase LIMIT 1"
            ).fetchone()[0]
        )
        before = _serp_rows(project, phrase_id, 2)
        second = import_kc4(project, source)
        assert first["serp_rows"] == second["serp_rows"] == 3
        assert _serp_rows(project, phrase_id, 2) == before
        assert (
            project.connection.execute(
                "SELECT count(*) FROM SprUrls WHERE id_phrase = ? AND SearchSystem = 2",
                (phrase_id,),
            ).fetchone()[0]
            == 2
        )


def test_oracle_kc4_fixture_is_real_export_shape():
    assert ORACLE_KC4.is_file()
    raw = ORACLE_KC4.read_bytes()
    assert raw.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
    assert b"\r\n" in raw
    root = ET.fromstring(raw.decode("utf-8"))
    assert root.tag == "XMLFieldsKC"
    groups = root.find("groups")
    assert groups is not None and len(groups) == 1
    top = groups[0]
    assert top.get("name") == "АНГЛИЙСКИЙ"
    child = top.find("groups/group")
    assert child.get("name") == "lms learning management system"
    phrases = child.findall("phrases/phrase")
    assert [phrase.get("text") for phrase in phrases] == [
        "learning management systems lms",
        "lms crm",
    ]
    for phrase in phrases:
        params = phrase.findall("params/param")
        assert params and all(
            set(param.attrib) == {"Name", "Label", "DataType"} for param in params
        )
        urls = phrase.findall("urls/url")
        assert [url.get("position") for url in urls] == [str(index) for index in range(1, 11)]
        assert {url.get("engine") for url in urls} == {"Google"}

    imported = read_kc4(ORACLE_KC4)
    assert imported.container == "xml"
    assert [group.name for group in imported.groups] == [
        "АНГЛИЙСКИЙ",
        "lms learning management system",
    ]
    assert imported.phrases[0].serp_details["Google"][0]["position"] == 1


def test_import_oracle_kc4_writes_sprurls(tmp_path):
    imported = read_kc4(ORACLE_KC4)
    expected = sum(len(rows) for phrase in imported.phrases for rows in phrase.serp_details.values())
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        summary = import_kc4(project, ORACLE_KC4)
        assert summary["serp_rows"] == expected
        assert (
            project.connection.execute("SELECT count(*) FROM SprUrls").fetchone()[0]
            == expected
        )
        positions = [
            int(row[0])
            for row in project.connection.execute(
                "SELECT npp FROM SprUrls ORDER BY npp"
            )
        ]
        assert positions == sorted(positions)
        assert all(row[0] in (1, 2) for row in project.connection.execute(
            "SELECT DISTINCT SearchSystem FROM SprUrls"
        ))


def test_merge_dedup_mapping_and_source_engine(tmp_path):
    target_path = build_project(tmp_path / "target.kap")
    source_path = build_project(tmp_path / "source.kap")
    with KapProject(target_path) as target, KapProject(source_path) as source:
        with transaction(source.connection):
            source.connection.execute(
                "INSERT INTO Properties (PropertyName, PropertyValue) "
                "VALUES ('SearchSystem', '1')"
            )
        agency = next(group for group in source.groups() if group.name == "agency")
        source.add_phrase(int(agency.id), "merge batch5 unique")
        phrase_id = int(
            source.connection.execute(
                "SELECT Id FROM Phrases WHERE Phrase = ?",
                (encrypt(
                    "merge batch5 unique"
                ),),
            ).fetchone()[0]
        )
        with transaction(source.connection):
            source.connection.execute(
                "UPDATE ParValueImp SET P_N1 = 321 WHERE ID = ?", (phrase_id,)
            )
            source.connection.execute(
                "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) "
                "VALUES ('https://merge5.example/page', 'merge5.example', '/page', 'https')"
            )
            url_id = int(
                source.connection.execute(
                    "SELECT id FROM UrlsAll WHERE url = 'https://merge5.example/page'"
                ).fetchone()[0]
            )
            # SearchSystem=0 -> движок берётся из Properties источника (1).
            source.connection.execute(
                "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
                "VALUES (?, 1, ?, 0)",
                (phrase_id, url_id),
            )
        existing = target.connection.execute(
            "SELECT count(*) FROM Phrases WHERE Phrase = ?",
            (encrypt("crm pricing"),),
        ).fetchone()[0]
        summary = merge_projects(target, source, mapping={"P_N1": "P_N3"})
        assert summary["serp_engine"] == 1
        assert summary["serp_rows_added"] >= 1
        assert summary["phrases_reused"] > 0
        new_id = int(
            target.connection.execute(
                "SELECT Id FROM Phrases WHERE Phrase = ?",
                (encrypt(
                    "merge batch5 unique"
                ),),
            ).fetchone()[0]
        )
        assert target.connection.execute(
            "SELECT P_N3 FROM ParValueImp WHERE ID = ?", (new_id,)
        ).fetchone()[0] == 321
        assert _serp_rows(target, new_id, 1) == [(1, 0, 0, 0, 0)]
        assert (
            target.connection.execute(
                "SELECT count(*) FROM Phrases WHERE Phrase = ?",
                (encrypt("crm pricing"),),
            ).fetchone()[0]
            == existing
            == 1
        )


def test_structure_txt_clamps_too_deep_tree(tmp_path):
    path = tmp_path / "deep.txt"
    lines = ["\t" * depth + f"G{depth}" for depth in range(MAX_IMPORT_DEPTH + 11)]
    path.write_text("\n".join(lines), encoding="utf-8")
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        created = import_structure_txt(project, path)
        assert created == len(lines)
        names = {group.name for group in project.groups()}
        assert {"G0", f"G{MAX_IMPORT_DEPTH + 10}"} <= names
        assert max(group.depth for group in project.groups()) <= MAX_IMPORT_DEPTH


def test_import_structure_groups_clamps_and_keeps_phrase(tmp_path):
    target = build_project(tmp_path / "target.kap")
    deep_path = "/".join(f"L{index}" for index in range(MAX_IMPORT_DEPTH + 8))
    with KapProject(target) as project:
        summary = import_structure_groups(
            project, [(deep_path, "фраза на дне")]
        )
        assert summary["phrases_added"] == 1
        assert any(
            phrase.text == "фраза на дне" for phrase in project.phrases(limit=0)
        )
        assert max(group.depth for group in project.groups()) <= MAX_IMPORT_DEPTH


def test_import_kc4_clamps_deep_groups_and_keeps_phrases(tmp_path):
    source = _build_kc4_serp(tmp_path / "deep.kc4", deep_groups=MAX_IMPORT_DEPTH + 6)
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        summary = import_kc4(project, source)
        assert summary["phrases"] == 1
        assert any(
            phrase.text == "глубокая фраза" for phrase in project.phrases(limit=0)
        )
        assert max(group.depth for group in project.groups()) <= MAX_IMPORT_DEPTH


def _skeleton(element: ET.Element) -> tuple:
    return (
        element.tag.rsplit("}", 1)[-1],
        sorted(element.attrib.items()),
        (element.text or "").strip(),
        [_skeleton(child) for child in element],
    )


def test_write_kc_xml_matches_oracle_fixture_structure(tmp_path):
    fixture_root = ET.fromstring(ORACLE_KC4.read_bytes().decode("utf-8"))
    fixture_phrases = fixture_root.findall("groups/group/groups/group/phrases/phrase")
    labels: dict[str, str] = {}
    for phrase in fixture_phrases:
        for param in phrase.findall("params/param"):
            labels[param.get("Name")] = param.get("Label")

    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        with transaction(project.connection):
            project.connection.execute(
                "CREATE TABLE IF NOT EXISTS ColumnsSettings "
                "(NameIn TEXT, ParamName TEXT)"
            )
            project.connection.executemany(
                "INSERT INTO ColumnsSettings (NameIn, ParamName) VALUES (?, ?)",
                sorted(labels.items()),
            )
        import_kc4(project, ORACLE_KC4)
        leaf = next(
            group
            for group in project.groups()
            if group.name == "lms learning management system"
        )
        output = tmp_path / "export.xml"
        assert write_kc_xml(project, output, int(leaf.id)) == 2

    raw = output.read_bytes()
    assert raw.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
    raw.decode("utf-8")
    produced = ET.fromstring(raw.decode("utf-8"))
    assert produced.tag == fixture_root.tag
    expected = fixture_root.find("groups/group/groups/group")
    # Оракул пишет хосты без схлопывания; импорт схлопывает дубли хостов,
    # поэтому эталон приводим тем же правилом (npp 1..N после схлопывания).
    for phrase in expected.findall("phrases/phrase"):
        urls_element = phrase.find("urls")
        rows = [
            {"url": url.text or "", "position": int(url.get("position") or 0)}
            for url in urls_element.findall("url")
        ]
        collapsed = _collapse_serp_rows(rows)
        urls_element.clear()
        for position, row in enumerate(collapsed, start=1):
            element = ET.SubElement(
                urls_element,
                "url",
                {"engine": "Google", "position": str(position)},
            )
            element.text = row["url"]
    assert _skeleton(produced.find("groups/group")) == _skeleton(expected)


@pytest.mark.parametrize("group_count", [2, MAX_IMPORT_DEPTH + 3])
def test_kc4_group_depth_limit_matches_constant(tmp_path, group_count):
    source = _build_kc4_serp(tmp_path / f"g{group_count}.kc4", deep_groups=group_count)
    target = build_project(tmp_path / f"t{group_count}.kap")
    with KapProject(target) as project:
        import_kc4(project, source)
        depths = [group.depth for group in project.groups()]
        assert max(depths) <= MAX_IMPORT_DEPTH
        if group_count <= MAX_IMPORT_DEPTH:
            assert max(depths) == group_count
