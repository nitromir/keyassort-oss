"""Tests for the KeyAssort AES helper."""

from __future__ import annotations

import base64

import pytest

from keyassort import crypto

#: Ciphertext of "АНГЛИЙСКИЙ" taken from a real KeyAssort project.
REAL_CIPHERTEXT = "1q2zDfolzwWRq7c1j8zdJhncdEreZP1QHAZQ3OrdB7I="


def test_known_vector_from_real_project() -> None:
    assert crypto.decrypt(REAL_CIPHERTEXT) == "АНГЛИЙСКИЙ"
    assert crypto.encrypt("АНГЛИЙСКИЙ") == REAL_CIPHERTEXT


@pytest.mark.parametrize(
    "text",
    ["", "agency", "crm для агентства", "レンタル 管理アプリ", "услуги", "emoji ✅ test", "a" * 200],
)
def test_roundtrip(text: str) -> None:
    token = crypto.encrypt(text)
    assert crypto.decrypt(token) == text


def test_ciphertext_is_block_aligned() -> None:
    for text in ("", "x", "123456789012345"):
        raw = base64.b64decode(crypto.encrypt(text))
        assert len(raw) % crypto.BLOCK_SIZE == 0


def test_encryption_is_deterministic() -> None:
    assert crypto.encrypt("agency") == crypto.encrypt("agency")


def test_decrypt_rejects_garbage() -> None:
    with pytest.raises(crypto.KapCryptoError):
        crypto.decrypt("not-base64!!")
    with pytest.raises(crypto.KapCryptoError):
        crypto.decrypt("YWJj")  # valid base64, wrong length


def test_decrypt_text_tolerates_plaintext() -> None:
    assert crypto.decrypt_text("plain name") == "plain name"
    assert crypto.decrypt_text("") == ""
    assert crypto.decrypt_text(None) == ""
    assert crypto.decrypt_text(crypto.encrypt("шифр")) == "шифр"


def test_is_encrypted() -> None:
    assert crypto.is_encrypted(crypto.encrypt("agency"))
    assert not crypto.is_encrypted("agency")
    assert not crypto.is_encrypted("")


def test_try_decrypt() -> None:
    assert crypto.try_decrypt(crypto.encrypt("x")) == "x"
    assert crypto.try_decrypt("!!") is None


def test_key_and_iv_shape() -> None:
    assert len(crypto.KEY) == 16
    assert len(crypto.IV) == 16
