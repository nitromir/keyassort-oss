"""LLM profile persistence never stores a raw secret."""

from __future__ import annotations

import json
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


def test_cli_profile_set_stores_a_reference(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """P2-8: CLI сохраняет профиль с ссылкой на секрет, без сырого ключа."""
    from keyassort.cli import main

    monkeypatch.setenv("KEYASSORT_CONTENT_LLM_PROFILE", str(tmp_path / "llm.json"))
    code = main(
        [
            "content",
            "llm-profile-set",
            "unused",
            "--base-url",
            "https://llm.example/v1",
            "--model",
            "model-1",
            "--secret-ref",
            "env:KEYASSORT_LLM_KEY",
        ]
    )
    assert code == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["ok"] is True
    assert saved["profile"]["secret_ref"] == "env:KEYASSORT_LLM_KEY"


def test_cli_profile_set_rejects_a_raw_key(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from keyassort.cli import main

    monkeypatch.setenv("KEYASSORT_CONTENT_LLM_PROFILE", str(tmp_path / "llm.json"))
    code = main(
        [
            "content",
            "llm-profile-set",
            "unused",
            "--base-url",
            "https://llm.example/v1",
            "--model",
            "model-1",
            "--secret-ref",
            "Bearer sk-raw",
        ]
    )
    assert code == 1
    assert "secret reference" in capsys.readouterr().err


def test_cli_profile_set_rejects_raw_secret_in_argv(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """KA-AUTO-10: argv never stores a key; only an env:/os: reference exists."""
    from keyassort.cli import main

    path = tmp_path / "llm.json"
    monkeypatch.setenv("KEYASSORT_CONTENT_LLM_PROFILE", str(path))
    # KA-AUTO-10: argparse must not fold "--secret" into "--secret-ref"; the
    # abbreviation is rejected by the parser before any file is written.
    with pytest.raises(SystemExit):
        main(
            [
                "content",
                "llm-profile-set",
                "unused",
                "--base-url",
                "https://llm.example/v1",
                "--model",
                "model-1",
                "--secret",
                "sk-raw-sentinel",
            ]
        )
    assert not path.exists()
    capsys.readouterr()

    # A raw key with any prefix passed as a reference value is rejected by the
    # validator, not stored.
    code = main(
        [
            "content",
            "llm-profile-set",
            "unused",
            "--base-url",
            "https://llm.example/v1",
            "--model",
            "model-1",
            "--secret-ref",
            "not-a-reference-sentinel",
        ]
    )
    assert code == 1
    assert not path.exists()
    capsys.readouterr()

    with pytest.raises(SystemExit):
        main(["content", "llm-profile-set", "--help"])
    help_text = capsys.readouterr().out
    assert "store this secret in the OS store" not in help_text
    assert "--secret-ref" in help_text
