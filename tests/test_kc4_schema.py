"""Full Key Collector XML schema check for :func:`keyassort.formats.write_kc_xml`.

The reference is the real oracle export
``D:/Temp/ka-ui-test/export-test.kc4`` (42.8 MB, 12 246 phrases): it has no
``tags``/``markers``/``target url``/``geo`` nodes — the full schema is exactly
the nine elements and six attribute sets pinned below.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from keyassort.db import transaction
from keyassort.formats import import_kc4, write_kc_xml
from keyassort.kap import KapProject
from _kap_fixture import build_project

ROOT = Path(__file__).resolve().parents[1]
ORACLE_KC4 = ROOT / "tests" / "data" / "oracle-export.kc4"

#: Every node of the oracle export with its exact attribute set.
ELEMENT_ATTRIBUTES: dict[str, set[str]] = {
    "XMLFieldsKC": set(),
    "groups": set(),
    "group": {"name"},
    "phrases": set(),
    "phrase": {"text"},
    "params": set(),
    "param": {"Name", "Label", "DataType"},
    "urls": set(),
    "url": {"engine", "position"},
}

NUMERIC_PARAMS = {f"P_N{index}" for index in range(1, 11)} | {
    f"P_N{index}Date" for index in range(1, 11)
}


def _walk(element: ET.Element):
    yield element
    for child in element:
        yield from _walk(child)


def test_export_schema_matches_oracle_full_set(tmp_path):
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        import_kc4(project, ORACLE_KC4)
        output = tmp_path / "export.xml"
        write_kc_xml(project, output)

    root = ET.parse(output).getroot()
    assert root.tag == "XMLFieldsKC"
    assert set(root.attrib) == set()
    assert {element.tag for element in _walk(root)} == set(ELEMENT_ATTRIBUTES)
    for element in _walk(root):
        assert set(element.attrib) == ELEMENT_ATTRIBUTES[element.tag], element.tag

    # Oracle child order: phrases first, nested groups second; params first.
    for group in root.iter("group"):
        assert [child.tag for child in group] == ["phrases", "groups"]
    for phrase in root.iter("phrase"):
        assert phrase[0].tag == "params"
        assert [child.tag for child in phrase][1:] in ([], ["urls"])


def test_export_writes_full_numeric_param_block(tmp_path):
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        import_kc4(project, ORACLE_KC4)
        leaf = next(
            group
            for group in project.groups()
            if group.name == "lms learning management system"
        )
        output = tmp_path / "leaf.xml"
        assert write_kc_xml(project, output, int(leaf.id)) == 2

    root = ET.parse(output).getroot()
    for phrase in root.iter("phrase"):
        params = {param.get("Name"): param for param in phrase.iter("param")}
        assert NUMERIC_PARAMS <= params.keys()
        for name in NUMERIC_PARAMS:
            assert params[name].get("DataType") == "numeric"
            assert params[name].text is not None
        for name, param in params.items():
            expected = "numeric" if name.upper().startswith("P_N") else "string"
            assert param.get("DataType") == expected


def test_export_data_type_override(tmp_path):
    target = build_project(tmp_path / "target.kap")
    with KapProject(target) as project:
        with transaction(project.connection):
            project.connection.execute(
                "CREATE TABLE IF NOT EXISTS ColumnsSettings "
                "(NameIn TEXT, ParamType TEXT, ParamName TEXT)"
            )
            project.connection.executemany(
                "INSERT INTO ColumnsSettings (NameIn, ParamType, ParamName) "
                "VALUES (?, ?, ?)",
                [("P_N1", "строковое", "Min search volume"), ("P_S1", "числовое", "Competition")],
            )
        output = tmp_path / "override.xml"
        write_kc_xml(project, output)

    root = ET.parse(output).getroot()
    first_phrase = next(root.iter("phrase"))
    params = {param.get("Name"): param for param in first_phrase.iter("param")}
    assert params["P_N1"].get("DataType") == "string"
    assert params["P_S1"].get("DataType") == "numeric"
    # Columns without an override keep the oracle default rule.
    assert params["P_N2"].get("DataType") == "numeric"
    assert params["P_S3"].get("DataType") == "string"
