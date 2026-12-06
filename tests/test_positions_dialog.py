"""B5: диалог «Где собирать?» и инструкция столбца для проверки позиций."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.kap import KapProject  # noqa: E402
from keyassort.positions import PositionColumn, PositionStore  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402


@pytest.fixture()
def settings_db(tmp_path: Path) -> Path:
    path = tmp_path / "SettingsDB.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture()
def client(kap_path: Path, settings_db: Path):  # noqa: ANN201
    app = create_app(kap_path, settings_db=settings_db)
    with TestClient(app) as instance:
        yield instance


def _add_column(kap_path: Path) -> None:
    with KapProject(kap_path) as project:
        PositionStore(project).add_column(PositionColumn(name="CPS_1"))


def _patch_check(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the network check with a counter of the phrase set."""
    seen: list[int] = []

    def fake_check(self, collector, column_name, phrases, **kwargs):  # noqa: ANN001
        seen.append(len(list(phrases)))
        return 0

    monkeypatch.setattr(PositionStore, "check", fake_check)
    monkeypatch.setenv("XMLRIVER_URL", "http://xmlriver.invalid")
    return seen


STATIC = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"


def test_positions_check_dialog_markup(client: TestClient) -> None:
    body = client.get("/").text
    assert 'data-modal="positions-check"' in body
    assert "data-positions-column-list" in body
    assert "data-positions-check-run" in body
    assert ">Старт<" in body
    # Промежуточный шаг выбора области больше не открывается.
    assert 'data-modal="positions-place"' not in body
    assert "positions-place-scope" not in body

    script = (STATIC / "workspace-tools.js").read_text(encoding="utf-8")
    assert 'KA.registerAction("positions-check", openPositionsCheck)' in script
    assert "openPositionsPlace" not in script
    assert "data-positions-check-column" in script
    assert 'scope: "pane"' in script
    # UI-02: the dialog always targets the right pane, never the active left tab.
    assert 'tab: "results"' in script
    assert "Текущая вкладка: справа." in script


def test_positions_check_instruction_markup(client: TestClient) -> None:
    body = client.get("/").text
    assert "data-positions-instruction" in body
    assert "Способ → Сбор позиций" in body
    assert "создайте в таблице новый столбец" in body.lower()
    assert "data-positions-check-run" in body


def test_positions_payload_without_columns(client: TestClient) -> None:
    payload = client.get("/api/workspace/positions").json()
    assert payload["columns"] == []
    assert payload["total"] == 0


def test_positions_check_current_tab_scope(
    client: TestClient, kap_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_column(kap_path)
    seen = _patch_check(monkeypatch)
    response = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_1", "scope": "pane", "tab": "clusters", "tab_id": "1"},
    )
    assert response.status_code == 200, response.text
    # кластерная вкладка синтетического проекта — две фразы
    assert response.json()["phrases"] == 2
    assert seen == [2]


def test_positions_check_defaults_to_current_tab(
    client: TestClient, kap_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_column(kap_path)
    seen = _patch_check(monkeypatch)
    # scope опущен: маршрут использует текущую вкладку (pane).
    response = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_1", "tab": "clusters", "tab_id": "1"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["phrases"] == 2
    assert seen == [2]


def test_positions_check_marked_set_scope(
    client: TestClient, kap_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_column(kap_path)
    seen = _patch_check(monkeypatch)
    with KapProject(kap_path, readonly=True) as project:
        ids = [
            int(row[0])
            for row in project.connection.execute(
                "SELECT PhraseID FROM ResTable WHERE isGroup = 0 ORDER BY id LIMIT 2"
            )
        ]
    response = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_1", "ids": ",".join(str(item) for item in ids)},
    )
    assert response.status_code == 200, response.text
    assert response.json()["phrases"] == 2
    assert seen == [2]


def test_positions_check_all_tabs_scope(
    client: TestClient, kap_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_column(kap_path)
    seen = _patch_check(monkeypatch)
    response = client.post(
        "/api/workspace/positions/check",
        data={"columns": "CPS_1", "scope": "both"},
    )
    assert response.status_code == 200, response.text
    # 17 правых фраз + 2 кластерные
    assert response.json()["phrases"] == 19
    assert seen == [19]
