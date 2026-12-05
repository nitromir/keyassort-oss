"""Батч B3: окно «Сбор поисковых подсказок» (collect-dialogs, п.3).

Проверяется разметка окна с вкладками «Общие»/«Регион»/«Настройки», чистая
генерация вариантов перебора и передача параметров в маршрут сбора. Сетевой
парсинг заменён мок-коллектором.

Прогон::

    PYTHONPATH=src python -m pytest tests/test_tips_dialog.py -q
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort.web import app as app_module  # noqa: E402
from keyassort.web.app import _tips_variants, create_app  # noqa: E402

STATIC = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "templates"


# ----------------------------------------------------------------------
# Разметка окна и проводка скрипта
# ----------------------------------------------------------------------
def test_tips_dialog_has_three_tabs_and_all_fields() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    start = html.index('data-modal="tips"')
    block = html[start : html.index('data-modal="geo"', start)]

    assert "Сбор поисковых подсказок Google" in block
    for tab in ("general", "region", "settings"):
        assert f'data-tips-tab="{tab}"' in block
        assert f'data-tips-panel="{tab}"' in block
    assert ">Общие</button>" in block
    assert ">Регион</button>" in block
    assert ">Настройки</button>" in block

    # «Общие»: варианты и наборы перебора, язык, поле фраз.
    assert "Варианты перебора" in block
    for value in ("start", "space_end", "no_space_end", "inside"):
        assert f'data-tips-position="{value}"' in block
    for label in ("в начале", "с пробелом в конце", "без пробела в конце", "внутри фразы"):
        assert label in block
    assert "Использование перебора" in block
    for value in ("digits", "latin", "cyrillic", "custom"):
        assert f'data-tips-alphabet="{value}"' in block
    for label in ("Цифры", "Латиница", "Кириллица", "Свой набор"):
        assert label in block
    assert "data-tips-custom" in block
    assert "data-tips-language" in block
    assert "data-tips-phrases" in block

    # «Регион».
    assert "data-tips-region" in block

    # «Настройки»: доменная зона, язык, глубина, устройство.
    assert "Доменная зона google." in block
    assert "data-tips-domain" in block
    assert '<option value="com" selected>.com</option>' in block
    assert "data-tips-settings-language" in block
    assert "Глубина парсинга" in block
    assert "data-tips-depth" in block
    assert 'data-tips-depth value="1"' in block
    assert "Устройство" in block
    assert "data-tips-device" in block
    assert '<option value="desktop" selected>desktop</option>' in block

    # Кнопки окна.
    assert 'data-confirm="tips"' in block
    assert "Собрать" in block


def test_tips_script_opens_dialog_and_posts_parameters() -> None:
    script = (STATIC / "workspace-tools.js").read_text(encoding="utf-8")
    assert 'KA.openModal("tips")' in script
    assert '"/api/workspace/collect"' in script
    assert 'kind === "suggestions"' in script
    for field in (
        "tips_positions",
        "tips_alphabets",
        "tips_custom",
        "depth",
        "region",
        "domain",
        "language",
        "device",
    ):
        assert field + ":" in script
    assert "runTipsCollect" in script
    assert "data-tips-tab" in script
    assert "data-tips-panel" in script


# ----------------------------------------------------------------------
# Генерация вариантов перебора (3.2)
# ----------------------------------------------------------------------
def test_variants_start_with_space_and_without() -> None:
    variants = _tips_variants("слон", ("start",), ("digits",), depth=1)
    assert variants[:3] == ["слон", "0 слон", "0слон"]
    assert len(variants) == 1 + 10 * 2


def test_variants_end_positions() -> None:
    spaced = _tips_variants("слон", ("space_end",), ("digits",), depth=1)
    assert spaced[1] == "слон 0"
    assert "слон0" not in spaced
    assert len(spaced) == 11

    joined = _tips_variants("слон", ("no_space_end",), ("digits",), depth=1)
    assert joined[1] == "слон0"
    assert "слон 0" not in joined
    assert len(joined) == 11


def test_variants_inside_between_words() -> None:
    variants = _tips_variants("купить окна", ("inside",), ("latin",), depth=1)
    assert "купить a окна" in variants
    assert "a купить окна" not in variants
    assert "купить окна a" not in variants
    # Одно слово — промежутков нет, остаётся только сама фраза.
    assert _tips_variants("слон", ("inside",), ("latin",)) == ["слон"]


def test_variants_all_positions_together() -> None:
    variants = _tips_variants(
        "купить окна",
        ("start", "space_end", "no_space_end", "inside"),
        ("digits",),
        depth=1,
    )
    assert variants[0] == "купить окна"
    for expected in (
        "0 купить окна",
        "0купить окна",
        "купить окна 0",
        "купить окна0",
        "купить 0 окна",
    ):
        assert expected in variants
    assert len(variants) == 1 + 10 * (2 + 1 + 1 + 1)


def test_variants_alphabets_and_custom_set() -> None:
    digits = _tips_variants("x", ("no_space_end",), ("digits",))
    assert digits[1:] == [f"x{index}" for index in range(10)]

    latin = _tips_variants("x", ("no_space_end",), ("latin",))
    assert len(latin) == 1 + 26
    assert latin[1] == "xa"
    assert latin[-1] == "xz"

    cyrillic = _tips_variants("x", ("no_space_end",), ("cyrillic",))
    assert len(cyrillic) == 1 + 33
    assert "xа" in cyrillic
    assert "xя" in cyrillic

    custom = _tips_variants("x", ("no_space_end",), ("custom",), "ab!")
    assert custom == ["x", "xa", "xb", "x!"]

    # Наборы складываются, дубли символов схлопываются.
    mixed = _tips_variants("x", ("no_space_end",), ("custom", "digits"), "01!")
    assert mixed[1:] == [f"x{index}" for index in range(10)] + ["x!"]


def test_variants_depth_and_empty_options() -> None:
    deep = _tips_variants("x", ("no_space_end",), ("digits",), depth=2)
    assert len(deep) == 1 + 100
    assert "x00" in deep
    assert "x99" in deep

    # Глубина ограничена тремя уровнями.
    capped = _tips_variants("x", ("no_space_end",), ("custom",), "ab", depth=99)
    assert len(capped) == 1 + 2**3

    assert _tips_variants("  слон  ") == ["слон"]
    assert _tips_variants("слон", ("start",), ()) == ["слон"]


# ----------------------------------------------------------------------
# Передача параметров в маршрут (мок сети)
# ----------------------------------------------------------------------
class _FakeCollector:
    calls: list[dict] = []

    def __init__(
        self,
        url: str,
        user: str | None = None,
        key: str | None = None,
        retries: int = 2,
    ):
        self.url = url
        self.user = user
        self.key = key
        self.retries = retries

    def collect_suggestions(self, seed: str, engine: str = "google", **kwargs):
        _FakeCollector.calls.append({"seed": seed, "engine": engine, **kwargs})
        return ["подсказка 1", "подсказка 2"]


def test_collect_route_passes_tip_parameters(
    kap_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    monkeypatch.setenv("XMLRIVER_URL", "https://example.test/search/xml")
    monkeypatch.setattr(app_module, "XmlRiverCollector", _FakeCollector)
    _FakeCollector.calls = []

    with TestClient(create_app(kap_path, settings_db=settings)) as client:
        response = client.post(
            "/api/workspace/collect",
            data={
                "kind": "suggestions",
                "text": "купить окна\nзаказать окна",
                "engine": "google",
                "region": "213",
                "domain": "ru",
                "language": "ru",
                "device": "desktop",
                "depth": "1",
                "tips_positions": "start,no_space_end",
                "tips_alphabets": "digits",
                "tips_custom": "",
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == ["подсказка 1", "подсказка 2"]
    assert len(_FakeCollector.calls) == 1
    call = _FakeCollector.calls[0]
    assert call["seed"] == ""
    assert call["engine"] == "google"
    variants = call["variants"]
    assert variants[0] == "купить окна"
    assert "0 купить окна" in variants
    assert "0купить окна" in variants
    assert "купить окна0" in variants
    assert "заказать окна" in variants
    assert call["region"] == "213"
    assert call["domain"] == "ru"
    assert call["language"] == "ru"
    assert call["device"] == "desktop"
    assert callable(call["progress"])
