"""Батч B2: «Сравнение ТОП-ов» — матрица позиций.

Проверяется маршрут ``/api/workspace/compare`` (валидация 2–10 фраз,
матрица позиций URL, подсветка совпадающих доменов, глубина TOP 10/TOP 20)
и разметка окна.  Данные — синтетический ``.kap`` из ``_kap_fixture``.

Прогон::

    PYTHONPATH=src python -m pytest tests/test_compare_tops.py -q
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from _kap_fixture import build_project  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

STATIC = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "templates"

MESSAGE = "Фраз для сравнения должно быть минимум 2 и максимум 10."
GOOGLE = 2
YANDEX = 1


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    with TestClient(create_app(kap_path, settings_db=settings)) as test_client:
        yield test_client


def _phrase_ids(path: Path, count: int) -> list[int]:
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            "SELECT Id FROM Phrases ORDER BY Id LIMIT ?", (int(count),)
        ).fetchall()
        return [int(row[0]) for row in rows]
    finally:
        conn.close()


def _add_url(conn: sqlite3.Connection, url: str) -> int:
    parts = urlsplit(url)
    cursor = conn.execute(
        "INSERT INTO UrlsAll (url, host, LocalPath, Protocol) VALUES (?, ?, ?, ?)",
        (url, parts.hostname or "", parts.path, parts.scheme),
    )
    return int(cursor.lastrowid)


def _add_top(
    conn: sqlite3.Connection,
    phrase_id: int,
    urls: list[str],
    *,
    start: int = 1,
    system: int = GOOGLE,
) -> None:
    for offset, url in enumerate(urls):
        conn.execute(
            "INSERT INTO SprUrls (id_phrase, npp, id_url, SearchSystem) "
            "VALUES (?, ?, ?, ?)",
            (phrase_id, start + offset, _add_url(conn, url), system),
        )


def _project(tmp_path: Path, tops: dict[int, list[str]]) -> tuple[Path, list[int]]:
    """Синтетический проект: по одному словоформу на key с топом URL."""
    path = build_project(tmp_path / "compare.kap")
    ids = _phrase_ids(path, len(tops))
    conn = sqlite3.connect(str(path))
    try:
        for phrase_id, urls in zip(ids, tops.values()):
            _add_top(conn, phrase_id, urls)
        conn.commit()
    finally:
        conn.close()
    return path, ids


def _client_for(path: Path, tmp_path: Path) -> TestClient:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    return TestClient(create_app(path, settings_db=settings))


def _column(matrix: dict, index: int) -> dict:
    return matrix["columns"][index]


def _cell(column: dict, position: int) -> dict | None:
    for item in column["cells"]:
        if int(item["position"]) == position:
            return item
    return None


def test_compare_rejects_out_of_range_phrase_count(client, kap_path: Path) -> None:
    ids = _phrase_ids(kap_path, 11)
    assert len(ids) == 11

    one = client.post(
        "/api/workspace/compare", data={"ids": str(ids[0]), "sources": "google"}
    )
    assert one.status_code == 400
    assert one.json()["error"] == MESSAGE

    eleven = client.post(
        "/api/workspace/compare",
        data={"ids": ",".join(str(item) for item in ids), "sources": "google"},
    )
    assert eleven.status_code == 400
    assert eleven.json()["error"] == MESSAGE


def test_matrix_has_positions_as_rows_and_phrases_as_columns(
    client, kap_path: Path
) -> None:
    ids = _phrase_ids(kap_path, 3)
    conn = sqlite3.connect(str(kap_path))
    try:
        _add_top(
            conn,
            ids[0],
            ["https://shared.example/a", "https://own-a.example/a2"],
        )
        _add_top(
            conn,
            ids[1],
            ["https://other.example/b1", "https://shared.example/a"],
        )
        _add_top(conn, ids[2], ["https://third.example/c1"], start=3)
        conn.commit()
    finally:
        conn.close()

    response = client.post(
        "/api/workspace/compare",
        data={"ids": ",".join(str(item) for item in ids), "top_n": "10", "sources": "google"},
    )
    assert response.status_code == 200, response.text
    matrix = response.json()["matrix"]
    assert matrix["top_n"] == 10
    assert matrix["rows"] == 10
    assert [_column(matrix, index)["phrase_id"] for index in range(3)] == ids

    first = _column(matrix, 0)
    assert _cell(first, 1)["url"] == "https://shared.example/a"
    assert _cell(first, 2)["url"] == "https://own-a.example/a2"
    assert _cell(first, 5) is None
    assert _cell(_column(matrix, 1), 2)["url"] == "https://shared.example/a"
    # Позиция без URL остаётся пустой строкой матрицы.
    third = _column(matrix, 2)
    assert _cell(third, 1) is None
    assert _cell(third, 3)["url"] == "https://third.example/c1"
    assert _cell(third, 2) is None


def test_matrix_highlights_matching_urls(client, kap_path: Path) -> None:
    """Один URL — один цвет; одинаковый хост с разными URL различается."""
    ids = _phrase_ids(kap_path, 3)
    conn = sqlite3.connect(str(kap_path))
    try:
        _add_top(
            conn,
            ids[0],
            [
                "https://shared.example/one",
                "https://a-only.example/page",
                "https://pair.example/left",
            ],
        )
        _add_top(
            conn,
            ids[1],
            [
                "https://shared.example/one",
                "https://b-only.example/page",
                "https://pair.example/right",
            ],
        )
        _add_top(conn, ids[2], ["https://shared.example/two"])
        conn.commit()
    finally:
        conn.close()

    matrix = client.post(
        "/api/workspace/compare",
        data={"ids": ",".join(str(item) for item in ids), "top_n": "10", "sources": "google"},
    ).json()["matrix"]

    shared_url_1 = _cell(_column(matrix, 0), 1)
    shared_url_2 = _cell(_column(matrix, 1), 1)
    same_host_other_url = _cell(_column(matrix, 2), 1)
    assert shared_url_1["host"] == shared_url_2["host"] == same_host_other_url["host"] == (
        "shared.example"
    )
    # Ключ цвета — полный URL, а не хост.
    assert shared_url_1["color"] == shared_url_2["color"] >= 0
    assert same_host_other_url["color"] >= 0
    assert same_host_other_url["color"] != shared_url_1["color"]
    assert 0 <= shared_url_1["color"] < 62

    pair_left = _cell(_column(matrix, 0), 3)
    pair_right = _cell(_column(matrix, 1), 3)
    assert pair_left["color"] >= 0
    assert pair_left["color"] != pair_right["color"]
    assert pair_left["color"] != shared_url_1["color"]

    # Уникальные URL тоже получают цвет из палитры DictColors.
    assert _cell(_column(matrix, 0), 2)["color"] >= 0
    assert _cell(_column(matrix, 1), 2)["color"] >= 0


def test_depth_switch_rebuilds_matrix(client, kap_path: Path) -> None:
    ids = _phrase_ids(kap_path, 2)
    first_urls = [f"https://deep.example/{position}" for position in range(1, 21)]
    conn = sqlite3.connect(str(kap_path))
    try:
        _add_top(conn, ids[0], first_urls)
        _add_top(conn, ids[1], ["https://other.example/1"])
        conn.commit()
    finally:
        conn.close()

    shallow = client.post(
        "/api/workspace/compare",
        data={"ids": ",".join(str(item) for item in ids), "top_n": "10", "sources": "google"},
    ).json()["matrix"]
    assert shallow["top_n"] == 10
    assert shallow["rows"] == 10
    assert max(int(cell["position"]) for cell in _column(shallow, 0)["cells"]) == 10
    assert _cell(_column(shallow, 0), 15) is None

    deep = client.post(
        "/api/workspace/compare",
        data={"ids": ",".join(str(item) for item in ids), "top_n": "20", "sources": "google"},
    ).json()["matrix"]
    assert deep["top_n"] == 20
    assert deep["rows"] == 20
    assert _cell(_column(deep, 0), 15)["url"] == "https://deep.example/15"
    assert _cell(_column(deep, 0), 20)["url"] == "https://deep.example/20"


def test_missing_phrase_keeps_empty_column(client, kap_path: Path) -> None:
    ids = _phrase_ids(kap_path, 2)
    conn = sqlite3.connect(str(kap_path))
    try:
        _add_top(conn, ids[0], ["https://only-first.example/1"])
        conn.commit()
    finally:
        conn.close()

    payload = client.post(
        "/api/workspace/compare",
        data={"ids": ",".join(str(item) for item in ids), "top_n": "10", "sources": "google"},
    ).json()
    assert payload["missing"] == [ids[1]]
    matrix = payload["matrix"]
    assert len(matrix["columns"]) == 2
    absent = _column(matrix, 1)
    assert absent["phrase_id"] == ids[1]
    assert absent["missing"] is True
    assert absent["cells"] == []
    assert absent["text"] == "agency crm software"


def test_matrix_is_present_for_each_selected_source(tmp_path: Path) -> None:
    path, ids = _project(
        tmp_path,
        {
            "first": ["https://g.example/1"],
            "second": ["https://g.example/1"],
        },
    )
    conn = sqlite3.connect(str(path))
    try:
        for index, phrase_id in enumerate(ids):
            _add_top(
                conn, phrase_id, [f"https://yandex-{index}.example/1"], system=YANDEX
            )
        conn.commit()
    finally:
        conn.close()

    with _client_for(path, tmp_path) as client:
        payload = client.post(
            "/api/workspace/compare",
            data={
                "ids": ",".join(str(item) for item in ids),
                "top_n": "10",
                "sources": "google,yandex",
            },
        ).json()

    assert set(payload["by_source"]) == {"google", "yandex"}
    google = payload["by_source"]["google"]["matrix"]
    yandex = payload["by_source"]["yandex"]["matrix"]
    assert _cell(_column(google, 0), 1)["url"] == "https://g.example/1"
    assert _cell(_column(yandex, 0), 1)["url"] == "https://yandex-0.example/1"
    assert _cell(_column(google, 0), 1)["color"] >= 0
    # Разные URL получают цвета по URL, даже если хосты уникальны.
    assert _cell(_column(yandex, 0), 1)["color"] >= 0


def test_compare_dialog_markup_and_script_wiring() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    assert 'data-modal="compare-warning"' in html
    assert MESSAGE in html
    assert 'data-modal="compare"' in html
    assert "Сравнение ТОП-ов" in html
    assert "data-compare-depth" in html
    assert '<option value="20">TOP 20</option>' in html
    assert "ka-compare-matrix" in html
    # Две вкладки Yandex/Google вместо чекбоксов источников.
    assert 'data-compare-engine="yandex"' in html
    assert 'data-compare-engine="google"' in html
    assert "ka-topics-engines" in html
    assert "data-compare-source" not in html

    script = (STATIC / "workspace-tools.js").read_text(encoding="utf-8")
    assert 'KA.openModal("compare-warning")' in script
    assert '"/api/workspace/compare"' in script
    assert "data-compare-depth" in script
    assert "compareColors" in script
    assert "data-compare-engine" in script
    assert 'sources: "yandex,google"' in script


def test_compare_export_xlsx_has_urls_and_colors(client, kap_path: Path) -> None:
    """«Экспорт в Excel»: лист источника, URL по позициям, заливка DictColors."""
    from io import BytesIO

    from openpyxl import load_workbook

    ids = _phrase_ids(kap_path, 2)
    conn = sqlite3.connect(str(kap_path))
    try:
        _add_top(conn, ids[0], ["https://a.example/1", "https://b.example/2"])
        _add_top(conn, ids[1], ["https://b.example/2", "https://a.example/1"])
        conn.commit()
    finally:
        conn.close()

    response = client.get(
        "/api/workspace/compare.xlsx",
        params={"ids": ",".join(str(item) for item in ids), "top_n": "5", "sources": "google"},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == ["Google"]
    sheet = workbook["Google"]
    assert sheet.cell(row=1, column=1).value == "Поз."
    assert sheet.cell(row=1, column=2).value
    assert sheet.cell(row=2, column=1).value == 1
    assert sheet.cell(row=2, column=2).value == "https://a.example/1"
    assert sheet.cell(row=3, column=2).value == "https://b.example/2"
    assert sheet.cell(row=2, column=3).value == "https://b.example/2"
    # Один URL — одна заливка во всех ячейках листа.
    color_a = sheet.cell(row=2, column=2).fill.start_color.rgb
    color_b = sheet.cell(row=2, column=3).fill.start_color.rgb
    assert color_a != color_b
    assert sheet.cell(row=3, column=2).fill.start_color.rgb == color_b
    assert sheet.cell(row=3, column=3).fill.start_color.rgb == color_a


def test_compare_export_xlsx_rejects_bad_phrase_count(client) -> None:
    response = client.get(
        "/api/workspace/compare.xlsx", params={"ids": "1", "sources": "google"}
    )
    assert response.status_code == 400
    assert response.json()["error"] == MESSAGE


def test_compare_export_button_markup_and_wiring() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    assert "data-compare-export" in html
    assert "Экспорт в Excel" in html
    script = (STATIC / "workspace-tools.js").read_text(encoding="utf-8")
    assert "/api/workspace/compare.xlsx" in script
    assert "data-compare-export" in script
