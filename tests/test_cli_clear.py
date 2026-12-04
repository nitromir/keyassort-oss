"""CLI ``import --clear``: очистку разрешает только точный «Да».

Сценарий спеки ``group-operations`` («CLI --clear с подтверждением «Да»»):
иной ответ — отказ, данные целы.  Оракул: ``Import.CheckToClearLeftTab``
и ``DeletePhrasesOnActiveLeftTab`` (docs/dotnet-dump.txt:35178-35179),
живой prompt «Да (очистить вкладку) / Нет (добавить) / Отмена»
(D:/Temp/ka-ui-test/specs/FALSIFICATION.md:168).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from keyassort import cli, crypto
from keyassort.cli import main
from keyassort.kap import KapProject


class _FakeStdin:
    """Подделка stdin: ``input()`` читает строки, ``isatty`` задаётся."""

    def __init__(self, text: str = "", tty: bool = True) -> None:
        self._lines = text.splitlines(keepends=True)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


def _snapshot(path: Path) -> dict[str, object]:
    """Слепок данных: число строк и расшифрованные фразы."""
    with KapProject(path, readonly=True) as project:
        conn = project.connection
        return {
            "texts": sorted(
                crypto.decrypt(str(row[0]))
                for row in conn.execute("SELECT Phrase FROM Phrases")
            ),
            "phrases": int(conn.execute("SELECT count(*) FROM Phrases").fetchone()[0]),
            "params": int(conn.execute("SELECT count(*) FROM ParValueImp").fetchone()[0]),
            "leaves": int(
                conn.execute("SELECT count(*) FROM ResTable WHERE isGroup = 0").fetchone()[0]
            ),
            "clusters": int(conn.execute("SELECT count(*) FROM Clusters").fetchone()[0]),
        }


def _group_id(path: Path, name: str) -> int:
    with KapProject(path, readonly=True) as project:
        return next(group.id for group in project.groups() if group.name == name)


def _source(tmp_path: Path, *phrases: str) -> Path:
    target = tmp_path / "phrases.txt"
    target.write_text("\n".join(phrases) + "\n", encoding="utf-8")
    return target


def test_import_parser_has_clear() -> None:
    parser = cli.build_parser()
    command = next(action for action in parser._actions if action.dest == "command")
    import_parser = command.choices["import"]
    assert import_parser.parse_args(["p.kap", "f.txt", "--clear"]).clear is True
    assert import_parser.parse_args(["p.kap", "f.txt"]).clear is False


@pytest.mark.parametrize(
    "answer",
    ["да", "ДА", "Y", "y", "yes", "no", "", "Нет", " Да", "Да "],
)
def test_clear_refused_on_inexact_answer(
    kap_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
) -> None:
    before = _snapshot(kap_path)
    monkeypatch.setattr(sys, "stdin", _FakeStdin(answer + "\n"))
    code = main(["import", str(kap_path), str(_source(tmp_path, "new phrase")), "--clear"])
    out = capsys.readouterr().out
    assert code == 1
    assert "aborted" in out
    assert _snapshot(kap_path) == before


def test_clear_refused_when_stdin_not_tty(
    kap_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _snapshot(kap_path)
    monkeypatch.setattr(sys, "stdin", _FakeStdin("Да\n", tty=False))
    code = main(["import", str(kap_path), str(_source(tmp_path, "new phrase")), "--clear"])
    out = capsys.readouterr().out
    assert code == 1
    assert "aborted" in out
    assert _snapshot(kap_path) == before


def test_clear_with_group_is_refused(
    kap_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _snapshot(kap_path)
    agency = _group_id(kap_path, "agency")
    monkeypatch.setattr(sys, "stdin", _FakeStdin("Да\n"))
    code = main(
        [
            "import",
            str(kap_path),
            str(_source(tmp_path, "new phrase")),
            "--group",
            str(agency),
            "--clear",
        ]
    )
    err = capsys.readouterr().err
    assert code == 1
    assert "--clear" in err
    assert _snapshot(kap_path) == before


def test_clear_exact_da_replaces_left_tab(
    kap_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _snapshot(kap_path)
    monkeypatch.setattr(sys, "stdin", _FakeStdin("Да\n"))
    source = _source(tmp_path, "only surviving phrase", "second phrase")
    code = main(["import", str(kap_path), str(source), "--clear"])
    out = capsys.readouterr().out
    assert code == 0
    assert "cleared the left tab" in out
    assert "imported 2 phrase(s)" in out

    after = _snapshot(kap_path)
    # Левая вкладка заменена: старые фразы и их зависимые строки удалены.
    assert after["texts"] == ["only surviving phrase", "second phrase"]
    assert after["phrases"] == 2
    assert after["params"] == 2
    assert after["leaves"] == 0
    assert after["clusters"] == before["clusters"]
