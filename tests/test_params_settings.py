"""Batch 4 parameters: data-type override, clear-append, dialog filters."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from keyassort import crypto  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402

STATIC = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "static"
TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "keyassort" / "web" / "templates"

CSV_HEADER = "phrase;P_S1\n"


@pytest.fixture()
def client(kap_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    app = create_app(kap_path, settings_db=settings)
    with TestClient(app) as test_client:
        yield test_client


def _sql(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def _params(path: Path, phrase: str) -> sqlite3.Row:
    rows = _sql(
        path,
        "SELECT * FROM ParValueImp WHERE Phrase = ?",
        (crypto.encrypt(phrase),),
    )
    assert rows, phrase
    return rows[0]


def _import(client: TestClient, body: str, **fields) -> dict:
    data = {
        "phrase_column": "0",
        "param_mapping": ["1:P_S1"],
        "target": "left",
        "update_params": "0",
        "header": "1",
        "delimiter": ";",
        "encoding": "utf-8",
    }
    data.update(fields)
    response = client.post(
        "/api/workspace/import/params",
        files={"file": ("params.csv", (CSV_HEADER + body).encode("utf-8"), "text/csv")},
        data=data,
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 4.5 Clear-append
# ---------------------------------------------------------------------------


def test_clear_append_wipes_previous_values(client: TestClient, kap_path: Path) -> None:
    first = _import(client, "clear append phrase;OLD\n")
    assert first["rows"] == 1
    row = _params(kap_path, "clear append phrase")
    assert row["P_S1"] == "OLD"
    assert row["P_S2"] == ""  # untouched column

    second = _import(client, "clear append phrase;\n", clear_append="1")
    assert second["clear_append"] is True
    row = _params(kap_path, "clear append phrase")
    assert row["P_S1"] == ""
    assert row["P_S2"] == ""


def test_plain_append_keeps_previous_blank(client: TestClient, kap_path: Path) -> None:
    _import(client, "clear append phrase;OLD\n")
    _import(client, "clear append phrase;\n")
    assert _params(kap_path, "clear append phrase")["P_S1"] == "OLD"


def test_clear_append_writes_only_new_values(client: TestClient, kap_path: Path) -> None:
    _import(client, "clear append phrase;OLD\n")
    _import(client, "clear append phrase;NEW\n", clear_append="1")
    assert _params(kap_path, "clear append phrase")["P_S1"] == "NEW"


# ---------------------------------------------------------------------------
# 4.5 Data-type override
# ---------------------------------------------------------------------------


def test_type_override_persists_in_columns_settings(client: TestClient, kap_path: Path) -> None:
    _import(client, "clear append phrase;42\n", type_overrides=["1:NUM"])
    row = _sql(kap_path, "SELECT ParamType FROM ColumnsSettings WHERE NameIn = 'P_S1'")
    assert row and row[0]["ParamType"] == "числовое"
    payload = client.get("/api/workspace/params-settings").json()
    by_name = {item["name"]: item for item in payload["columns"]}
    assert by_name["P_S1"]["type"] == "числовое"


def test_params_settings_endpoint_updates_type(client: TestClient, kap_path: Path) -> None:
    _import(client, "clear append phrase;42\n")
    response = client.post(
        "/api/workspace/params-settings",
        data={"settings": '{"P_S1": "числовое"}'},
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 1
    row = _sql(kap_path, "SELECT ParamType FROM ColumnsSettings WHERE NameIn = 'P_S1'")
    assert row[0]["ParamType"] == "числовое"
    # Column API exposes the override for display/aggregation.
    columns = client.get(
        "/api/workspace/columns", params={"tab": "results"}
    ).json()["columns"]
    by_key = {item["key"]: item for item in columns}
    assert by_key["P_S1"]["param_type"] == "числовое"


def test_params_settings_rejects_unknown_column(client: TestClient) -> None:
    _import(client, "clear append phrase;42\n")
    response = client.post(
        "/api/workspace/params-settings",
        data={"settings": '{"P_S9": "числовое"}'},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 5.5 File dialog filters / params dialog markup
# ---------------------------------------------------------------------------


def test_file_dialog_filters() -> None:
    html = (TEMPLATES / "workspace.html").read_text(encoding="utf-8")
    # .kap выбирается нативным диалогом: браузерный input не отдаёт полный путь.
    assert 'data-browse-project' in html
    assert 'accept=".xlsx,.csv"' in html
    script = (STATIC / "workspace-import.js").read_text(encoding="utf-8")
    assert 'accept: ".csv,.txt,.tsv,.xlsx,.xlsm"' in script  # serp
    assert 'accept: ".csv,.tsv,.xlsx,.xlsm"' in script  # params
    assert "data-import-clear-append" in script
    assert "data-import-type" in script
    tools = (STATIC / "workspace-tools.js").read_text(encoding="utf-8")
    # S1/S2: the column manager is the oracle's action/side/tab/list dialog;
    # the old data-type override controls are not part of it.
    assert "data-columns-action" in html
    assert "data-param-type" not in tools
