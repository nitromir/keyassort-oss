"""Окно «Геозависимость»: структура диалога и сравнение двух регионов.

Сверено по живому KeyAssort 3.2.5: заголовок «Задайте 2 региона для
сравнения выдачи Google», вкладки первичного/вторичного местоположения,
поля регион/домен/язык/топ/устройство, «Сохранить данные о поисковой
выдаче», кнопка «Начать сбор».
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.web.app import create_app  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]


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


def test_geo_dialog_markup(client: TestClient) -> None:
    body = client.get("/").text
    assert "Задайте 2 региона для сравнения выдачи Google" in body
    assert "Первичное местоположение" in body
    assert "Вторичное местоположение" in body
    assert 'data-geo-region="primary"' in body
    assert 'data-geo-region="secondary"' in body
    assert "Процент геозависимости" in body
    assert "Сохранить данные о поисковой выдаче" in body
    assert "Начать сбор" in body


class _FakeCollector:
    def __init__(self, url: str, **kwargs):  # noqa: ANN003
        self.url = url

    def collect_serp(self, phrases, **kwargs):  # noqa: ANN001, ANN003
        # Первичный регион — один набор URL, вторичный — другой.
        region = str(kwargs.get("region") or "")
        base = "https://a.example/" if region.startswith("1") else "https://b.example/"
        return {phrase: [base, "https://shared.example/"] for phrase in phrases}


def test_geo_compare_returns_percent_and_rows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import keyassort.web.app as web_app

    monkeypatch.setenv("XMLRIVER_URL", "http://example.invalid")
    monkeypatch.setattr(web_app, "XmlRiverCollector", _FakeCollector)
    response = client.post(
        "/api/workspace/geo/compare",
        data={
            "ids": "13,14",
            "region_primary": "1011969",
            "region_secondary": "2",
            "domain": "com",
            "language": "-",
            "top_n": "10",
            "device": "desktop",
            "save": "0",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["phrases"] == 2
    assert len(payload["rows"]) == 2
    # В объединении 3 URL (a, b, shared), совпал 1 -> зависимость 66.7%.
    assert payload["percent"] == 66.7
    assert payload["rows"][0]["matched"] == 1


def test_geo_compare_requires_phrases(client: TestClient) -> None:
    response = client.post("/api/workspace/geo/compare", data={"ids": ""})
    assert response.status_code == 400
