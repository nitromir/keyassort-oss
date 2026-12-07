"""OS-backed secret storage does not write plaintext."""

from __future__ import annotations

from pathlib import Path

import pytest

from keyassort.content_secret import SecretStore, SecretStoreError, available


def test_unavailable_backend_fails_honestly(tmp_path: Path, monkeypatch) -> None:
    import keyassort.content_secret as secret_module

    monkeypatch.setattr(secret_module, "available", lambda: False)
    with pytest.raises(SecretStoreError, match="OS secret backend"):
        SecretStore(tmp_path / "secret.bin").set("llm", "value")


@pytest.mark.skipif(not available(), reason="DPAPI is Windows-only")
def test_dpapi_round_trip_and_delete(tmp_path: Path) -> None:
    path = tmp_path / "secret.bin"
    store = SecretStore(path)
    store.set("llm", "sk-not-in-plaintext")
    assert store.get("llm") == "sk-not-in-plaintext"
    assert store.get("missing") is None
    raw = path.read_text(encoding="utf-8")
    assert "sk-not-in-plaintext" not in raw
    store.delete("llm")
    assert store.get("llm") is None


@pytest.mark.skipif(not available(), reason="DPAPI is Windows-only")
def test_dpapi_rejects_empty_secret(tmp_path: Path) -> None:
    with pytest.raises(SecretStoreError, match="required"):
        SecretStore(tmp_path / "secret.bin").set("llm", "")
