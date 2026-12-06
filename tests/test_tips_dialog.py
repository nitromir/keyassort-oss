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
def test_tips_dialog_has_oracle_layout() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    start = html.index('data-modal="tips"')
    block = html[start : html.index('data-modal="geo"', start)]

    assert "Сбор поисковых подсказок Google" in block
    # Оракул: полоса вкладок-получателей вместо бокового меню.
    assert "data-tips-target-tabs" in block
    assert "data-tips-tab" not in block
    assert "data-tips-panel" not in block

    # Регион: ID + кнопка «Регион» + выбранное название.
    assert "ID региона" in block
    assert "data-tips-region-id" in block
    assert "data-tips-region-open" in block
    assert "Регион:" in block
    assert "data-tips-region-name" in block

    assert "Варианты переборов:" in block
    for value in ("space_end", "no_space_end", "start_space", "start_nospace"):
        assert f'data-tips-position="{value}"' in block
    for label in (
        "Перебор с пробелом в конце",
        "Перебор без пробела в конце",
        "Перебор в начале фразы с пробелом",
        "Перебор в начале фразы без пробела",
    ):
        assert label in block
    assert 'data-tips-position="inside"' not in block

    assert "Использование переборов:" in block
    for value in ("cyrillic", "latin", "digits", "custom"):
        assert f'data-tips-alphabet="{value}"' in block
    for label in ("Кириллица", "Латиница", "Цифры", "Свой набор:"):
        assert label in block
    assert "data-tips-custom" in block

    # Язык браузера — выпадающий список, по умолчанию Russian.
    assert "Язык:" in block
    assert 'data-tips-language' in block
    assert 'value="ru" selected>Russian</option>' in block

    assert "data-tips-phrases" in block
    assert "Для группировки вводите фразы в формате: Группа:фраза." in block
    # Полей SERP-сбора (домен/глубина/устройство) в окне оракула нет.
    assert "data-tips-domain" not in block
    assert "data-tips-depth" not in block
    assert "data-tips-device" not in block

    assert 'data-confirm="tips"' in block
    assert "Начать сбор" in block


def test_tips_script_opens_dialog_and_posts_parameters() -> None:
    script = (STATIC / "workspace-tools.js").read_text(encoding="utf-8")
    assert 'KA.openModal("tips")' in script
    assert '"/api/workspace/collect"' in script
    assert '"/api/workspace/import/text"' in script
    assert 'kind === "suggestions"' in script
    for field in (
        "tips_positions",
        "tips_alphabets",
        "tips_custom",
        "tab_id",
        "region",
        "language",
    ):
        assert field + ":" in script
    assert "runTipsCollect" in script
    assert "data-tips-target-tabs" in script
    assert "data-tips-region-picker" in script
    assert "data-tips-region-id" in script
    assert "Начать сбор" in script


# ----------------------------------------------------------------------
# Генерация вариантов перебора (3.2)
# ----------------------------------------------------------------------
def test_variants_start_with_space_and_without() -> None:
    variants = _tips_variants(
        "слон", ("start_space", "start_nospace"), ("digits",), depth=1
    )
    assert variants[0] == "слон"
    assert "0 слон" in variants
    assert "0слон" in variants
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


def test_variants_inside_not_supported() -> None:
    # В окне оракула только четыре позиции; «внутри фразы» нет.
    assert _tips_variants("купить окна", ("inside",), ("latin",), depth=1) == [
        "купить окна"
    ]


def test_variants_all_positions_together() -> None:
    variants = _tips_variants(
        "купить окна",
        ("start_space", "start_nospace", "space_end", "no_space_end"),
        ("digits",),
        depth=1,
    )
    assert variants[0] == "купить окна"
    for expected in (
        "0 купить окна",
        "0купить окна",
        "купить окна 0",
        "купить окна0",
    ):
        assert expected in variants
    assert "купить 0 окна" not in variants
    assert len(variants) == 1 + 10 * 4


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
                "tips_positions": "start_space,no_space_end",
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
    assert "0купить окна" not in variants
    assert "купить окна0" in variants
    assert "заказать окна" in variants
    assert call["region"] == "213"
    assert call["domain"] == "ru"
    assert call["language"] == "ru"
    assert call["device"] == "desktop"
    assert callable(call["progress"])


# ----------------------------------------------------------------------
# «Группа:фраза» — фразы подсказок ложатся в кластеры вкладки
# ----------------------------------------------------------------------
def test_import_text_grouped_creates_clusters(
    kap_path: Path, tmp_path: Path
) -> None:
    import sqlite3 as _sqlite

    from keyassort import crypto as _crypto

    settings = tmp_path / "SettingsDB.db"
    _sqlite.connect(settings).close()
    with TestClient(create_app(kap_path, settings_db=settings)) as client:
        response = client.post(
            "/api/workspace/import/text",
            data={
                "text": "Группа1:фраза1\nГруппа1:фраза2\nГруппа2:фраза3\nсвоя фраза",
                "grouped": "1",
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["added"] == 4

    conn = _sqlite.connect(str(kap_path))
    try:
        groups = {
            str(row[0]): int(row[1])
            for row in conn.execute("SELECT Id, ParentID FROM Clusters").fetchall()
        }
        rows = conn.execute(
            "SELECT Phrase, Cluster FROM Phrases ORDER BY Id"
        ).fetchall()
    finally:
        conn.close()
    texts = {_crypto.decrypt(str(row[0])): int(row[1]) for row in rows}
    assert texts["фраза1"] == texts["фраза2"]
    assert texts["фраза3"] != texts["фраза1"]
    assert texts["своя фраза"] == 0
    # Группы верхнего уровня: ParentID = 0, id совпадает с Cluster фраз.
    parents = {int(group_id): parent for group_id, parent in groups.items()}
    assert parents[texts["фраза1"]] == 0
    assert parents[texts["фраза3"]] == 0
