"""Non-secret storage for the single content LLM profile.

The profile lives outside the project: it is module configuration, not page
data.  Secrets are never accepted here; only an opaque secret reference name
may be stored.  The file is ordinary JSON with an atomic commit marker.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from .content import replace_retrying

__all__ = [
    "LLMProfileStore",
    "LLMProfileStoreError",
    "default_profile_path",
    "PROFILE_SCHEMA_VERSION",
]

PROFILE_SCHEMA_VERSION = 1
_SECRET_KEYS = {
    "apikey",
    "api_key",
    "authorization",
    "bearer",
    "key",
    "password",
    "secret",
    "token",
    "accesstoken",
    "access_token",
    "refreshtoken",
    "refresh_token",
    "clientsecret",
    "client_secret",
    "privatekey",
    "private_key",
}


class LLMProfileStoreError(ValueError):
    """Invalid profile path or unsafe profile payload."""


def default_profile_path() -> Path:
    override = os.environ.get("KEYASSORT_CONTENT_LLM_PROFILE", "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("LOCALAPPDATA", "").strip()
    if base:
        return Path(base) / "keyassort-oss" / "content_llm_profile.json"
    return Path.home() / ".config" / "keyassort-oss" / "content_llm_profile.json"


def _reject_secrets(value: Any, path: str = "profile") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key).strip().lower().replace("-", "_")
            if name in _SECRET_KEYS:
                raise LLMProfileStoreError(
                    f"{path}.{key} is secret; store only a secret reference"
                )
            _reject_secrets(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_secrets(item, f"{path}[{index}]")


class LLMProfileStore:
    """Read/write one non-secret JSON profile at ``path``."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path).expanduser()
            if path is not None
            else default_profile_path()
        )

    def load(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LLMProfileStoreError(f"cannot read LLM profile: {exc}") from exc
        if not isinstance(payload, dict):
            raise LLMProfileStoreError("LLM profile must be an object")
        if payload.get("schemaVersion") != PROFILE_SCHEMA_VERSION:
            raise LLMProfileStoreError("unsupported LLM profile schema")
        profile = payload.get("profile")
        if not isinstance(profile, dict):
            raise LLMProfileStoreError("LLM profile is missing")
        _reject_secrets(profile)
        return profile

    def save(self, profile: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(profile, Mapping):
            raise LLMProfileStoreError("LLM profile must be an object")
        value = dict(profile)
        _reject_secrets(value)
        payload = {
            "schemaVersion": PROFILE_SCHEMA_VERSION,
            "profile": value,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".tmp-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                try:
                    json.dump(
                        payload, handle, ensure_ascii=False, indent=2, sort_keys=True
                    )
                except (TypeError, ValueError) as exc:
                    raise LLMProfileStoreError(
                        f"LLM profile is not JSON serializable: {exc}"
                    ) from exc
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            replace_retrying(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return value
