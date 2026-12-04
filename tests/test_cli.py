"""CLI smoke tests for the ``ka`` entry point."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from keyassort import cli
from keyassort.cli import build_parser, main


def _group_id(project_path: Path, name: str) -> int:
    from keyassort.kap import KapProject

    with KapProject(project_path, readonly=True) as project:
        return next(group.id for group in project.groups() if group.name == name)


def test_parser_has_all_commands() -> None:
    parser = build_parser()
    actions = [action for action in parser._actions if action.dest == "command"]
    assert actions
    commands = set(actions[0].choices or {})
    assert {
        "info",
        "tree",
        "groups",
        "phrases",
        "export",
        "import",
        "add-group",
        "rename",
        "move",
        "delete",
        "split-lang",
        "validate",
        "vacuum",
        "web",
        "serp-import",
        "serp-export",
        "serp-top",
        "stopwords",
        "duplicates",
        "find",
        "replace",
        "filter",
        "filter-params",
        "no-serp",
        "find-groups",
        "mark",
        "cluster",
        "positions",
        "positions-import",
        "positions-add-column",
        "positions-report",
        "positions-duplicate",
        "positions-history",
        "positions-url-parts",
        "niche-top",
        "niche-urls",
        "niche-phrase",
        "kc4-read",
        "kc4-import",
        "export-kc-xml",
        "export-vendor",
        "export-top-urls",
        "niche-details",
        "import-structure",
        "merge",
        "export-serp-vendor",
        "collect-serp",
        "collect-wordstat",
        "collect-suggestions",
    } <= commands


def test_info_json(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["info", str(kap_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["groups"] == 6
    assert payload["stats"]["phrases"] == 17


def test_tree_and_groups(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tree", str(kap_path), "--json"]) == 0
    tree = json.loads(capsys.readouterr().out)
    assert tree[0]["name"] == "АНГЛИЙСКИЙ"
    assert tree[0]["children"][0]["name"] == "agency"

    assert main(["groups", str(kap_path), "--language", "ru"]) == 0
    out = capsys.readouterr().out
    assert "услуги" in out


def test_phrases_command(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["phrases", str(kap_path), "--search", "crm", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload
    assert all("crm" in item["text"].casefold() for item in payload)

    assert main(["phrases", str(kap_path), "--language", "de"]) == 0
    out = capsys.readouterr().out
    assert "crm für agentur" in out


def test_crud_commands(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["add-group", str(kap_path), "--name", "cli group"]) == 0
    out = capsys.readouterr().out
    assert "created group" in out
    group_id = _group_id(kap_path, "cli group")

    assert main(["rename", str(kap_path), "--group", str(group_id), "--name", "renamed"]) == 0
    assert _group_id(kap_path, "renamed") == group_id

    russian = _group_id(kap_path, "РУССКИЙ")
    assert main(["move", str(kap_path), "--group", str(group_id), "--parent", str(russian)]) == 0
    assert main(["delete", str(kap_path), "--group", str(group_id), "-y"]) == 0
    assert group_id not in {group.id for group in _all_groups(kap_path)}


def _all_groups(project_path: Path):
    from keyassort.kap import KapProject

    with KapProject(project_path, readonly=True) as project:
        return project.groups()


def test_phrase_commands(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from keyassort.kap import KapProject

    agency = _group_id(kap_path, "agency")
    with KapProject(kap_path) as project:
        row_id = project.add_phrase(agency, "cli phrase")
    assert main(["delete", str(kap_path), "--phrase", str(row_id), "-y"]) == 0
    assert "deleted phrase row" in capsys.readouterr().out


def test_export_and_import_commands(
    kap_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agency = _group_id(kap_path, "agency")
    target = tmp_path / "out.csv"
    assert main(["export", str(kap_path), "--group", str(agency), "-o", str(target)]) == 0
    assert target.exists()
    assert "exported 14 phrase(s)" in capsys.readouterr().out

    source = tmp_path / "in.csv"
    source.write_text("brand new\n", encoding="utf-8")
    assert main(["import", str(kap_path), str(source), "--group", str(agency)]) == 0
    assert "imported 1 phrase(s)" in capsys.readouterr().out


def test_validate_command(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", str(kap_path)]) == 0
    out = capsys.readouterr().out
    assert "integrity_check: ok" in out
    assert out.strip().endswith("ok")


def test_split_and_vacuum(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["split-lang", str(kap_path), "--min", "5", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["groups_split"] == 1
    assert payload["phrases_moved"] == 6

    assert main(["lang-groups", str(kap_path), "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out

    assert main(["vacuum", str(kap_path), "-y"]) == 0
    assert "vacuumed" in capsys.readouterr().out


def test_error_exit_code(kap_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["rename", str(kap_path), "--group", "999999", "--name", "x"]) == 1
    assert "error:" in capsys.readouterr().err


def test_web_command_reports_missing_package(
    kap_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        spec = importlib.util.find_spec("keyassort.web.app")
    except (ImportError, ModuleNotFoundError):  # pragma: no cover - defensive
        spec = None
    if spec is not None:
        pytest.skip("web package is installed; the web agent owns that test")
    assert main(["web", str(kap_path)]) == 2
    assert "web UI is not available" in capsys.readouterr().err


def test_collect_wordstat_writes_phrases_wordstat_edges(
    kap_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COL-17: the CLI persists the seed -> refinement tree, not just P_N1."""
    conn = sqlite3.connect(kap_path)
    conn.execute(
        "CREATE TABLE PhrasesWordstat (Id INTEGER PRIMARY KEY, ParentId INTEGER NOT NULL)"
    )
    conn.commit()
    conn.close()

    class FakeCollector:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def collect_wordstat_with_edges(self, *args: object, **kwargs: object):
            return (
                {"crm pricing": 100, "crm demo": 5},
                {"crm pricing": ["crm demo"]},
            )

    monkeypatch.setattr(cli, "XmlRiverCollector", FakeCollector)
    assert main(["collect-wordstat", str(kap_path), "--phrase", "crm pricing"]) == 0

    from keyassort import crypto
    from keyassort.kap import KapProject

    with KapProject(kap_path, readonly=True) as project:
        def pid(text: str) -> int:
            row = project.connection.execute(
                "SELECT Id FROM Phrases WHERE Phrase = ?", (crypto.encrypt(text),)
            ).fetchone()
            return int(row[0])

        seed_id = pid("crm pricing")
        child_id = pid("crm demo")
        rows = {
            tuple(row)
            for row in project.connection.execute(
                "SELECT Id, ParentId FROM PhrasesWordstat"
            )
        }
    assert (seed_id, seed_id) in rows
    assert (child_id, seed_id) in rows


def test_positions_add_column_registers_vendor_rows(tmp_path: Path) -> None:
    from keyassort.kap import KapProject

    kap_path = tmp_path / "fresh.kap"
    KapProject.create(kap_path).close()
    assert (
        main(
            [
                "positions-add-column",
                str(kap_path),
                "--name",
                "CPS_X",
                "--url",
                "https://x.example",
                "--top",
                "5",
                "--engine",
                "yandex",
            ]
        )
        == 0
    )
    conn = sqlite3.connect(kap_path)
    try:
        settings = conn.execute(
            "SELECT URL, TOP FROM PositionColumnsSettings WHERE NameIn = 'CPS_X'"
        ).fetchone()
        assert settings == ("https://x.example", 5)
        column = conn.execute(
            "SELECT ParamName, ColumnType FROM ColumnsSettings WHERE NameIn = 'CPS_X'"
        ).fetchone()
        assert column == ("Y()", 3)
        tabs = conn.execute(
            "SELECT count(*) FROM ColumnsSettingsByTabs WHERE NameIn = 'CPS_X'"
        ).fetchone()[0]
        expected = conn.execute("SELECT count(*) FROM Tabs").fetchone()[0]
        assert tabs == expected
    finally:
        conn.close()
