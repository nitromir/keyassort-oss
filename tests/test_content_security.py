"""KA-CONTENT-05: content writes need a real server-side write policy."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytest.importorskip("fastapi.testclient", reason="fastapi test client is required")

from fastapi.testclient import TestClient  # noqa: E402

from _kap_fixture import build_project  # noqa: E402
from _web_client import WriteClient  # noqa: E402
from keyassort.kap import KapProject  # noqa: E402
from keyassort.web.app import create_app  # noqa: E402


def _app(kap_path: Path, tmp_path: Path, *, readonly: bool = False):
    settings = tmp_path / "SettingsDB.db"
    sqlite3.connect(settings).close()
    return create_app(kap_path, readonly=readonly, settings_db=settings)


def _browser_headers(client: TestClient, origin: str = "http://testserver"):
    if "ka_write_token" not in client.cookies:
        client.get("/api/content/pages")
    token = client.cookies.get("ka_write_token") or ""
    return {
        "Origin": origin,
        "X-KeyAssort-CSRF": token,
        "Sec-Fetch-Site": "same-origin",
    }


def _page_form(target: str = "https://ours.example/audit") -> dict[str, str]:
    return {"title": "Synthetic security probe", "target_url": target, "language": "en"}


def test_balance_uses_only_the_selected_app_settings(kap_path: Path, tmp_path: Path, monkeypatch) -> None:
    from keyassort.collect import CollectionSettings

    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    monkeypatch.setenv("KEYASSORT_AUTOCHECK_DAEMON", "0")
    for name in ("XMLRIVER_URL", "XMLRIVER_KEY", "XMLRIVER_USER"):
        monkeypatch.delenv(name, raising=False)
    selected = tmp_path / "SettingsDB.db"
    seen = []

    def settings(cls, path=None):
        assert path == selected
        seen.append(path)
        return CollectionSettings()

    monkeypatch.setattr(CollectionSettings, "from_settings_db", classmethod(settings))
    with TestClient(_app(kap_path, tmp_path)) as client:
        assert client.get("/api/workspace/balance").json() == {"balance": None}
    assert selected in seen


def test_content_write_rejects_untrusted_origin_before_side_effect(
    kap_path: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    app = _app(kap_path, tmp_path)
    with TestClient(app) as client:
        hostile = _browser_headers(client, "https://untrusted.example")
        response = client.post(
            "/api/content/pages", data=_page_form(), headers=hostile
        )
        assert response.status_code == 403, response.text
        assert client.get("/api/content/pages").json()["pages"] == []

        # A trusted origin is not enough without the write-session token.
        response = client.post(
            "/api/content/pages",
            data=_page_form(),
            headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        )
        assert response.status_code == 403, response.text
        assert client.get("/api/content/pages").json()["pages"] == []

        # Arbitrary Host is rejected even with the other headers present.
        response = client.post(
            "/api/content/pages",
            data=_page_form(),
            headers={
                **_browser_headers(client),
                "Host": "evil.example",
                "Origin": "http://evil.example",
            },
        )
        assert response.status_code == 403, response.text
        assert client.get("/api/content/pages").json()["pages"] == []


def test_trusted_browser_write_session_succeeds(
    kap_path: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    app = _app(kap_path, tmp_path)
    with TestClient(app) as client:
        response = client.post(
            "/api/content/pages",
            data=_page_form(),
            headers=_browser_headers(client),
        )
        assert response.status_code == 200, response.text
        pages = client.get("/api/content/pages").json()["pages"]
        assert len(pages) == 1
        assert pages[0]["targetUrl"] == "https://ours.example/audit"


def test_external_token_is_explicit_and_bound_to_one_project(
    kap_path: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    monkeypatch.setenv("KEYASSORT_CONTENT_WRITE_TOKEN", "test-scoped-token")
    monkeypatch.setenv("KEYASSORT_CONTENT_WRITE_PROJECT", str(kap_path))
    app = _app(kap_path, tmp_path)
    with TestClient(app) as client:
        missing = client.post("/api/content/pages", data=_page_form())
        assert missing.status_code == 403
        wrong = client.post(
            "/api/content/pages",
            data=_page_form(),
            headers={"Authorization": "Bearer not-the-token"},
        )
        assert wrong.status_code == 403
        accepted = client.post(
            "/api/content/pages",
            data=_page_form(),
            headers={"Authorization": "Bearer test-scoped-token"},
        )
        assert accepted.status_code == 200, accepted.text

        second = build_project(tmp_path / "second.kap")
        opened = client.post("/api/workspace/open", data={"path": str(second)})
        assert opened.status_code == 200, opened.text
        rejected = client.post(
            "/api/content/pages",
            data=_page_form("https://ours.example/other-project"),
            headers={"Authorization": "Bearer test-scoped-token"},
        )
        assert rejected.status_code == 403, rejected.text
        with KapProject(second) as project:
            from keyassort.content import ContentService

            assert ContentService(project).list_pages()["pages"] == []


def test_readonly_rejects_a_valid_write_token(
    kap_path: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    monkeypatch.setenv("KEYASSORT_CONTENT_WRITE_TOKEN", "test-scoped-token")
    monkeypatch.setenv("KEYASSORT_CONTENT_WRITE_PROJECT", str(kap_path))
    app = _app(kap_path, tmp_path, readonly=True)
    with TestClient(app) as client:
        response = client.post(
            "/api/content/pages",
            data=_page_form(),
            headers={"Authorization": "Bearer test-scoped-token"},
        )
        assert response.status_code == 403
        assert "только для чтения" in response.text


@pytest.mark.parametrize(
    ("path", "data"),
    [
        ("/api/content/pages", _page_form()),
        ("/api/content/pages/{page}/assignments", {"group_id": "1"}),
        ("/api/content/pages/{page}/snapshot", {"engine": "google"}),
        ("/api/content/pages/{page}/artifacts", {"kind": "brief"}),
        ("/api/content/pages/{page}/export", {"destination": "D:/Temp/x.zip"}),
        ("/api/content/tasks", {"page_id": "{page}", "provider": "fake"}),
        ("/api/content/tasks/{task}/pause", {}),
        ("/api/content/tasks/{task}/cancel", {}),
        ("/api/content/tasks/{task}/resume", {}),
        ("/api/content/tasks/{task}/recover", {"action": "skip"}),
        (
            "/api/content/llm/profile",
            {"base_url": "https://llm.example/v1", "model": "m"},
        ),
        (
            "/api/content/batches/prepare",
            {"page_ids": "[]", "goal": "brief", "max_total_tokens": "100"},
        ),
        (
            "/api/content/batches",
            {
                "page_ids": "[]",
                "goal": "brief",
                "max_total_tokens": "100",
                "plan_digest": "c" * 32,
            },
        ),
        ("/api/content/batches/{task}/pause", {}),
    ],
)
def test_every_content_write_route_rejects_the_same_bad_policy(
    kap_path: Path,
    tmp_path: Path,
    monkeypatch,
    path: str,
    data: dict[str, str],
) -> None:
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    app = _app(kap_path, tmp_path)
    filled = path.format(page="a" * 32, task="b" * 32)
    payload = {key: value.format(page="a" * 32) for key, value in data.items()}
    with TestClient(app) as client:
        response = client.post(
            filled,
            data=payload,
            headers={
                **_browser_headers(client),
                "Origin": "https://untrusted.example",
            },
        )
        assert response.status_code == 403, (filled, response.text)


@pytest.mark.parametrize("context,input_bound", [("", ""), ("250000", "240000")])
def test_llm_profile_round_trip_never_returns_a_secret(
    kap_path: Path, tmp_path: Path, monkeypatch, context: str, input_bound: str
) -> None:
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    monkeypatch.setenv(
        "KEYASSORT_CONTENT_LLM_PROFILE", str(tmp_path / "llm-profile.json")
    )
    monkeypatch.setenv(
        "KEYASSORT_CONTENT_LLM_SECRET", str(tmp_path / "llm-secret.bin")
    )
    app = _app(kap_path, tmp_path)
    with WriteClient(app) as client:
        saved = client.post(
            "/api/content/llm/profile",
            data={
                "base_url": "https://llm.example/v1",
                "model": "model-1",
                "secret_ref": "env:TEST_LLM_KEY",
                "timeout_seconds": "900",
                "max_output_tokens": "8192",
                "context_window_tokens": context,
                "input_token_bound": input_bound,
            },
        )
        assert saved.status_code == 200, saved.text
        assert "TEST_LLM_KEY" in saved.text
        stored = (tmp_path / "llm-profile.json").read_text(encoding="utf-8")
        assert "TEST_LLM_KEY" in stored
        assert "sk-" not in stored
        readback = client.get("/api/content/llm/profile")
        assert readback.status_code == 200
        assert readback.json()["configured"] is True
        profile = readback.json()["profile"]
        assert profile["timeout_seconds"] == 900
        assert profile["max_output_tokens"] == 8192
        assert profile["context_window_tokens"] == (int(context) if context else None)
        assert profile["input_token_bound"] == (int(input_bound) if input_bound else None)
        assert "sk-" not in readback.text


def test_llm_loopback_form_cannot_widen_server_permissions(
    kap_path: Path, tmp_path: Path, monkeypatch
) -> None:
    """KA-AUTO-09: the browser may request loopback, but only the server flag
    grants it, so a page cannot point the transport at a private endpoint."""
    monkeypatch.setenv("KEYASSORT_CONTENT_WORKER", "0")
    monkeypatch.setenv(
        "KEYASSORT_CONTENT_LLM_PROFILE", str(tmp_path / "llm-profile.json")
    )
    monkeypatch.delenv("KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK", raising=False)
    app = _app(kap_path, tmp_path)
    with WriteClient(app) as client:
        denied = client.post(
            "/api/content/llm/profile",
            data={
                "base_url": "https://llm.example/v1",
                "model": "model-1",
                "secret_ref": "env:TEST_LLM_KEY",
                "allow_loopback": "on",
            },
        )
        assert denied.status_code == 200, denied.text
        assert denied.json()["profile"]["allow_loopback"] is False

    monkeypatch.setenv("KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK", "1")
    app = _app(kap_path, tmp_path)
    with WriteClient(app) as client:
        granted = client.post(
            "/api/content/llm/profile",
            data={
                "base_url": "http://127.0.0.1:9000/v1",
                "model": "model-1",
                "secret_ref": "env:TEST_LLM_KEY",
                "allow_loopback": "on",
            },
        )
        assert granted.status_code == 200, granted.text
        assert granted.json()["profile"]["allow_loopback"] is True
