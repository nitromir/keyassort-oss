"""OS-backed secret storage for the content LLM profile.

On Windows secrets are encrypted with DPAPI under the current user.  Other
platforms report the backend as unavailable instead of inventing a plaintext
file or home-grown encryption.  Callers may still use an explicit env
reference (``env:NAME``); that mode is separate and is never described as a
saved secret.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import tempfile
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .content import replace_retrying

__all__ = ["SecretStore", "SecretStoreError", "default_secret_path", "available"]


class SecretStoreError(RuntimeError):
    """Secret backend unavailable or secret operation failed."""


def default_secret_path() -> Path:
    override = os.environ.get("KEYASSORT_CONTENT_LLM_SECRET", "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("LOCALAPPDATA", "").strip()
    if base:
        return Path(base) / "keyassort-oss" / "content_llm_secret.bin"
    return Path.home() / ".config" / "keyassort-oss" / "content_llm_secret.bin"


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def available() -> bool:
    return os.name == "nt"


def _blob(data: bytes) -> _DataBlob:
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob._buffer = buffer  # keep the backing bytes alive for the call
    return blob


def _crypt32() -> Any:
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    return crypt32


def _kernel32() -> Any:
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    return kernel32


def _protect(data: bytes) -> bytes:
    if not available():
        raise SecretStoreError(
            "OS secret backend is unavailable; configure env:NAME instead"
        )
    crypt32 = _crypt32()
    kernel32 = _kernel32()
    source = _blob(data)
    output = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(source),
        "keyassort-oss content LLM",
        None,
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(output),
    ):
        raise SecretStoreError("DPAPI encryption failed")
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(output.pbData)


def _unprotect(data: bytes) -> bytes:
    if not available():
        raise SecretStoreError(
            "OS secret backend is unavailable; configure env:NAME instead"
        )
    crypt32 = _crypt32()
    kernel32 = _kernel32()
    source = _blob(data)
    output = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(output),
    ):
        raise SecretStoreError("DPAPI decryption failed")
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(output.pbData)


class SecretStore:
    """Named secrets encrypted for the current OS user."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path).expanduser() if path is not None else default_secret_path()

    @property
    def available(self) -> bool:
        return available()

    def _load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SecretStoreError(f"cannot read secret store: {exc}") from exc
        if not isinstance(payload, dict):
            raise SecretStoreError("secret store must be an object")
        if payload.get("schemaVersion") != 1:
            raise SecretStoreError("unsupported secret store schema")
        encrypted = payload.get("secrets")
        if not isinstance(encrypted, dict):
            raise SecretStoreError("secret store is missing secrets")
        values: dict[str, str] = {}
        for name, value in encrypted.items():
            if not isinstance(value, str):
                raise SecretStoreError("secret value is not encrypted text")
            values[str(name)] = _unprotect(base64.b64decode(value)).decode("utf-8")
        return values

    def _save(self, values: dict[str, str]) -> None:
        payload: dict[str, Any] = {
            "schemaVersion": 1,
            "secrets": {
                name: base64.b64encode(_protect(value.encode("utf-8"))).decode("ascii")
                for name, value in values.items()
            },
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".tmp-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            replace_retrying(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def get(self, name: str) -> str | None:
        if not name:
            raise SecretStoreError("secret name is required")
        return self._load().get(name)

    def set(self, name: str, value: str) -> None:
        if not name or not value:
            raise SecretStoreError("secret name and value are required")
        values = self._load()
        values[name] = value
        self._save(values)

    def delete(self, name: str) -> None:
        values = self._load()
        if values.pop(name, None) is not None:
            self._save(values)
