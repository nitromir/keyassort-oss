"""P2c-b: устойчивая шапка (5.3) и eager cut (5.4).

Шапка проверяется статически: разметка/JS/CSS + API ширин (jsdom в проекте нет).
Cut проверяется поведенчески теми же endpoint'ами, что зовёт workspace.js:
сначала visibility → узел исчез из дерева, потом transfer → появился в цели,
undo возвращает. Плюс статическая сверка проводки JS.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src" / "keyassort" / "web" / "static" / "workspace.js"
TEMPLATE = ROOT / "src" / "keyassort" / "web" / "templates" / "workspace.html"


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as test_client:
        yield test_client


def _script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _template() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _function_body(script: str, name: str) -> str:
    match = re.search(rf"(?:async )?function {name}\([^)]*\)\s*\{{(.*?)\n  \}}", script, re.S)
    assert match is not None, name
    return match.group(1)


def _walk(nodes) -> Iterator[dict]:
    for node in nodes or []:
        yield node
        yield from _walk(node.get("children"))


def _tree_ids(client: TestClient, tab: str) -> set[int]:
    response = client.get("/api/workspace/tree", params={"tab": tab})
    assert response.status_code == 200, response.text
    return {int(node["id"]) for node in _walk(response.json()["nodes"])}


def _phrase_counts(client: TestClient, tab: str) -> dict[int, int]:
    response = client.get("/api/workspace/tree", params={"tab": tab})
    assert response.status_code == 200, response.text
    return {
        int(node["id"]): int(node["count"]) for node in _walk(response.json()["nodes"])
    }


def _sql(path: Path, query: str, params: tuple = ()) -> sqlite3.Row:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(query, params).fetchone()
    finally:
        conn.close()
    assert row is not None, query
    return row


def _group_id(client: TestClient, tab: str, name: str) -> int:
    response = client.get("/api/workspace/tree", params={"tab": tab})
    assert response.status_code == 200, response.text
    for node in _walk(response.json()["nodes"]):
        if node.get("name") == name:
            return int(node["id"])
    raise AssertionError(f"group {name!r} not found in {tab}")


def _visibility(client: TestClient, kind: str, row_id: int, value: str) -> None:
    response = client.post(
        "/api/workspace/visibility",
        data={"kind": kind, "id": str(row_id), "value": value},
    )
    assert response.status_code == 200, response.text


def _transfer(client: TestClient, entries: list[dict], target: str, target_id: int) -> dict:
    response = client.post(
        "/api/workspace/group-ops",
        data={
            "action": "transfer",
            "entries": json.dumps(entries, ensure_ascii=False),
            "target": target,
            "target_id": str(target_id),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 5.3 Шапка 1fr: один скроллер, один grid-шаблон, без гибкой колонки
# ---------------------------------------------------------------------------


def test_header_lives_inside_body_scroller() -> None:
    """Шапка — ребёнок .ka-table: одна ширина, один горизонтальный скролл."""
    template = _template()
    for tab in ("clusters", "results"):
        pattern = (
            r'<div class="ka-table" data-table="' + tab
            + r'" role="tree" tabindex="0">\s*<div class="ka-grid-head" data-grid-head="'
            + tab + r'"'
        )
        assert re.search(pattern, template), f"{tab}: шапка не в скроллере тела"


def test_header_sticky_and_shared_width_css() -> None:
    template = _template()
    assert ".ka-table > .ka-grid-head" in template
    assert "position: sticky" in template
    # Строки и шапка одинаково растянуты до max(колонки, видимая часть).
    assert ".ka-table > .ka-row" in template
    assert "width: max-content" in template
    assert "min-width: 100%" in template


def test_one_width_source_without_fr_or_scroll_sync() -> None:
    script = _script()
    layout = _function_body(script, "columnLayout")
    assert "minmax(" not in layout
    assert " 1fr)" not in layout
    # Вендорские дефолты WidthLeft/Right_Phrase.
    assert '"302px"' in layout
    assert '"320px"' in layout
    # Один шаблон на шапку и строки, без дублирования расчёта ширин.
    assert "head.style.gridTemplateColumns = layout.template;" in script
    assert script.count('columnLayout(tab).template') >= 2
    # Старая синхронизация скроллом удалена — иначе двойной сдвиг.
    assert "head.scrollLeft" not in script
    # Шапка переживает пересборку строк.
    assert "if (head) table.appendChild(head);" in script


def test_resize_reuses_single_template(client: TestClient) -> None:
    """Растяжка колонки пишется в один applyWidths → шапка и строки рядом."""
    response = client.post(
        "/api/workspace/column-width",
        data={"tab": "results", "key": "P_N1", "width": "140"},
    )
    assert response.status_code == 200, response.text
    payload = client.get("/api/workspace/columns", params={"tab": "results"}).json()
    assert payload["widths"]["P_N1"] == 140

    script = _script()
    apply_widths = _function_body(script, "applyWidths")
    assert "columnLayout(tab).template" in apply_widths
    assert "head.style.gridTemplateColumns = template;" in apply_widths
    assert "row.style.gridTemplateColumns = template;" in apply_widths
    assert "applyWidths(tab);" in _function_body(script, "startColumnResize")
    # Ширины из API попадают в шаблон как px.
    assert 'data.widths[key] = String(payload.widths[key]) + "px";' in script


# ---------------------------------------------------------------------------
# 5.4 Eager cut: узлы уходят из дерева при вырезании
# ---------------------------------------------------------------------------


def test_cut_js_hides_eagerly_and_paste_shows_first() -> None:
    script = _script()
    cut = _function_body(script, "cutSelection")
    assert "/api/workspace/visibility" not in cut  # вызов внутри applyVisibility
    assert cut.index("state.clipboard = entries.map") < cut.index(
        "await applyVisibility(state.clipboardHidden, false);"
    )
    assert "reloadBothTabs()" in cut
    # Повторный cut отменяет старый (возвращает видимость).
    assert "await applyVisibility(state.clipboardHidden, true);" in cut

    paste = _function_body(script, "pasteSelection")
    show = paste.index("await applyVisibility(state.clipboardHidden, true);")
    move = paste.index('"/api/workspace/group-ops"')
    assert show < move, "paste обязан показать строки до transfer"
    assert 'action: "transfer"' in paste
    helper = _function_body(script, "applyVisibility")
    assert 'value: visible ? "1" : "0"' in helper


def test_cut_left_phrase_leaves_tree_and_paste_restores_at_target(
    client: TestClient, kap_path: Path
) -> None:
    row = _sql(
        kap_path,
        "SELECT Id, Phrase FROM Phrases WHERE Cluster = 1 ORDER BY SortOrder, Id LIMIT 1",
    )
    phrase_id = int(row["Id"])
    text = crypto.decrypt(str(row["Phrase"]))
    before = _phrase_counts(client, "clusters")
    assert before.get(1, 0) >= 1

    # Cut: прячем сразу — счётчик кластера в дереве уменьшился.
    _visibility(client, "phrase", phrase_id, "0")
    after_cut = _phrase_counts(client, "clusters")
    assert after_cut.get(1, 0) == before.get(1, 0) - 1
    hidden = _sql(kap_path, "SELECT Cluster, Visible, Phrase FROM Phrases WHERE Id = ?", (phrase_id,))
    assert int(hidden["Visible"]) == 0
    assert crypto.decrypt(str(hidden["Phrase"])) == text  # строка жива, не удалена

    # Paste: показать + перенести в кластер 2.
    _visibility(client, "phrase", phrase_id, "1")
    payload = _transfer(
        client,
        [{"tab": "clusters", "kind": "phrase", "id": phrase_id, "phrase_id": phrase_id}],
        "clusters",
        2,
    )
    assert payload["moved"] >= 1
    after_paste = _phrase_counts(client, "clusters")
    assert after_paste.get(2, 0) == before.get(2, 0) + 1
    stored = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (phrase_id,))
    assert (int(stored["Cluster"]), int(stored["Visible"])) == (2, 1)

    # Undo вставки: строка вернулась в исходный кластер видимой.
    undo = client.post("/api/workspace/undo")
    assert undo.status_code == 200, undo.text
    assert undo.json()["ok"] is True
    stored = _sql(kap_path, "SELECT Cluster, Visible FROM Phrases WHERE Id = ?", (phrase_id,))
    assert (int(stored["Cluster"]), int(stored["Visible"])) == (1, 1)


def test_cut_result_group_leaves_tree_and_paste_restores_at_target(
    client: TestClient,
) -> None:
    group_id = _group_id(client, "results", "logistics")
    target_id = _group_id(client, "results", "agency")
    assert group_id in _tree_ids(client, "results")

    # Cut: ResTable.Disabled=1 — правая панель прячет узел и поддерево.
    _visibility(client, "result", group_id, "0")
    assert group_id not in _tree_ids(client, "results")

    # Paste: вернуть видимость и перенести в agency.
    _visibility(client, "result", group_id, "1")
    payload = _transfer(
        client, [{"tab": "results", "kind": "group", "id": group_id}], "results", target_id
    )
    assert payload["moved"] >= 1
    response = client.get("/api/workspace/tree", params={"tab": "results"})
    nodes = {int(node["id"]): node for node in _walk(response.json()["nodes"])}
    assert group_id in nodes
    assert int(nodes[group_id]["parent_id"]) == target_id

    undo = client.post("/api/workspace/undo")
    assert undo.status_code == 200, undo.text
    assert undo.json()["ok"] is True
    assert group_id in _tree_ids(client, "results")
