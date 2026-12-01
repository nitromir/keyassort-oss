"""KeyAssort ``.kap`` string encryption.

KeyAssort stores group names and phrase texts as base64 encoded
AES-128-CBC ciphertext.  The key and IV are hard-coded in
``KeyAssort.Security.Encryptor``:

* key: ``b"c7pDHc4CJ6"`` padded with six NUL bytes (16 bytes total);
* IV: ``b"karatedoshotokan"`` (16 bytes);
* padding: PKCS#7, block size 16.

Encryption is deterministic (fixed IV), so equal plaintexts produce equal
ciphertexts.  That property is used by :func:`decrypt_cached` and by the
importer, which reuses an existing ``Phrases`` row when the ciphertext of a
keyword already exists in the project.

The functions are intentionally tolerant on read: real ``.kap`` files contain
rows written by older KeyAssort builds, and a handful of hand-edited projects
store plaintext.  :func:`decrypt_text` therefore falls back to the raw value
when a value does not look like base64 ciphertext, while :func:`decrypt`
stays strict so callers can detect corrupt data.
"""

from __future__ import annotations

import base64
import binascii
from functools import lru_cache

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

__all__ = [
    "BLOCK_SIZE",
    "IV",
    "KEY",
    "KapCryptoError",
    "decrypt",
    "decrypt_cached",
    "decrypt_text",
    "encrypt",
    "is_encrypted",
    "try_decrypt",
]

#: AES key used by ``KeyAssort.Security.Encryptor``.
KEY: bytes = b"c7pDHc4CJ6" + b"\x00" * 6
#: AES IV used by ``KeyAssort.Security.Encryptor``.
IV: bytes = b"karatedoshotokan"
#: AES block size in bytes.
BLOCK_SIZE: int = 16


class KapCryptoError(ValueError):
    """Raised when a value cannot be decrypted."""


def _new_cipher() -> Cipher:
    return Cipher(algorithms.AES(KEY), modes.CBC(IV))


def _pad(data: bytes) -> bytes:
    pad = BLOCK_SIZE - len(data) % BLOCK_SIZE
    return data + bytes([pad]) * pad


def _unpad(data: bytes) -> bytes:
    if not data:
        return data
    pad = data[-1]
    if 1 <= pad <= BLOCK_SIZE and data[-pad:] == bytes([pad]) * pad:
        return data[:-pad]
    # Tolerate zero padding written by some third-party tools.
    stripped = data.rstrip(b"\x00")
    return stripped if stripped else data


def encrypt(text: str) -> str:
    """Encrypt ``text`` exactly like KeyAssort does.

    Args:
        text: Plaintext group name or phrase.

    Returns:
        Base64 encoded ciphertext, safe to store in ``ResTable.NameGroup``,
        ``ResTable.Phrase``, ``Phrases.Phrase``, ``ParValueImp.Phrase`` or
        ``Clusters.Name``.

    Raises:
        TypeError: If ``text`` is not a string.
    """
    if not isinstance(text, str):
        raise TypeError(f"text must be str, got {type(text).__name__}")
    encryptor = _new_cipher().encryptor()
    ciphertext = encryptor.update(_pad(text.encode("utf-8"))) + encryptor.finalize()
    return base64.b64encode(ciphertext).decode("ascii")


def decrypt(token: str) -> str:
    """Decrypt a KeyAssort encrypted string.

    Args:
        token: Base64 ciphertext as stored in the project database.

    Returns:
        The decrypted UTF-8 plaintext.

    Raises:
        KapCryptoError: If the value is not valid base64 ciphertext or does
            not decrypt to valid UTF-8.
    """
    if not isinstance(token, str):
        raise KapCryptoError(f"expected str, got {type(token).__name__}")
    if token == "":
        return ""
    try:
        ciphertext = base64.b64decode(token, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise KapCryptoError(f"value is not base64: {token[:32]!r}") from exc
    if len(ciphertext) % BLOCK_SIZE:
        raise KapCryptoError(f"ciphertext length {len(ciphertext)} is not a multiple of {BLOCK_SIZE}")
    try:
        decryptor = _new_cipher().decryptor()
        plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    except ValueError as exc:  # pragma: no cover - defensive
        raise KapCryptoError(f"decryption failed: {exc}") from exc
    try:
        return _unpad(plaintext).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise KapCryptoError(f"plaintext is not valid UTF-8: {token[:32]!r}") from exc


def try_decrypt(token: str) -> str | None:
    """Return the decrypted value or ``None`` when decryption fails."""
    try:
        return decrypt(token)
    except KapCryptoError:
        return None


def _looks_like_ciphertext(token: str) -> bool:
    if not token or len(token) % 4:
        return False
    try:
        raw = base64.b64decode(token, validate=True)
    except (binascii.Error, ValueError):
        return False
    return bool(raw) and len(raw) % BLOCK_SIZE == 0


def decrypt_text(token: str | None) -> str:
    """Decrypt a stored value, tolerating plaintext and empty values.

    This is the read path used by :class:`keyassort.kap.KapProject`.  Values
    that are not base64 ciphertext (or that fail to decrypt) are returned
    unchanged, which keeps hand-edited and partially migrated projects
    readable instead of raising on the first odd row.
    """
    if token is None:
        return ""
    if token == "":
        return ""
    if not _looks_like_ciphertext(token):
        return token
    decrypted = try_decrypt(token)
    return token if decrypted is None else decrypted


@lru_cache(maxsize=65_536)
def decrypt_cached(token: str) -> str:
    """Cached variant of :func:`decrypt_text` for bulk read paths.

    KeyAssort encryption is deterministic, so caching by ciphertext is safe
    and makes repeated scans of large projects cheap.
    """
    return decrypt_text(token)


def is_encrypted(token: str) -> bool:
    """Return ``True`` when ``token`` decrypts to valid UTF-8 text."""
    return _looks_like_ciphertext(token) and try_decrypt(token) is not None
