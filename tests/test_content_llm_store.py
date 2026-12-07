"""LLM profile persistence never stores a raw secret."""

from __future__ import annotations

from pathlib import Path

import pytest

from keyassort.content_llm_store import LLMProfileStore, LLMProfileStoreError


def test_profile_round_trip_is_nonsecret(tmp_path: Path) -> None:
    store = LLMProfileStore(tmp_path / "llm.json")
    profile = {
        "baseUrl": "https://llm.example/v1",
        "model": "model-1",
        "timeoutSeconds": 60,
        "maxOutputTokens": 2000,
        "secretRef": "env:KEYASSORT_LLM_KEY",
    }
    assert store.save(profile) == profile
    assert store.load() == profile
    assert store.path.is_file()
    assert "KEYASSORT_LLM_KEY" in store.path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "profile",
    [
        {"api_key": "secret"},
        {"nested": {"authorization": "Bearer secret"}},
        {"secretRefs": [{"token": "secret"}]},
    ],
)
def test_profile_store_rejects_secret_fields(
    tmp_path: Path, profile: object
) -> None:
    store = LLMProfileStore(tmp_path / "llm.json")
    with pytest.raises(LLMProfileStoreError, match="secret"):
        store.save(profile)  # type: ignore[arg-type]
    assert not store.path.exists()


def test_profile_store_reports_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "llm.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(LLMProfileStoreError, match="cannot read"):
        LLMProfileStore(path).load()
