"""One OpenAI-compatible Chat Completions profile for content authoring.

The transport is server-side and deliberately small: one endpoint, one model,
bounded timeout/response, no browser key, no legacy completions API and no
automatic retry of an ambiguous delivery.  Secrets are resolved from an
explicit ``env:NAME`` reference or the OS secret store, never serialized.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

from .content_secret import SecretStore, SecretStoreError

__all__ = [
    "ChatResult",
    "FakeChatTransport",
    "LLMError",
    "LLMProfile",
    "LLMProfileError",
    "OpenAIChatTransport",
    "profile_digest",
    "profile_from_mapping",
    "resolve_secret",
]

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class LLMProfileError(ValueError):
    """Invalid or unsafe LLM profile."""


class LLMError(RuntimeError):
    """Typed provider/transport failure safe to show after redaction."""

    def __init__(
        self,
        message: str,
        *,
        kind: str,
        retryable: bool = False,
        delivery_uncertain: bool = False,
        http_status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable
        self.delivery_uncertain = delivery_uncertain
        self.http_status = http_status
        self.retry_after = retry_after


@dataclass(frozen=True)
class ChatResult:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    model: str
    finish_reason: str | None = None
    raw_usage: dict[str, Any] | None = None


@dataclass(frozen=True)
class LLMProfile:
    base_url: str
    model: str
    secret_ref: str
    timeout_seconds: float = 120.0
    max_output_tokens: int = 4096
    context_window_tokens: int | None = None
    temperature: float | None = None
    config_version: int = 1
    allow_loopback: bool = False
    allowed_private_hosts: tuple[str, ...] = ()
    input_token_bound: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> "LLMProfile":
        base = str(self.base_url or "").strip()
        parsed = urlsplit(base)
        if parsed.username or parsed.password:
            raise LLMProfileError("LLM URL must not contain credentials")
        if parsed.scheme not in ("https", "http"):
            raise LLMProfileError("LLM URL must be HTTP(S)")
        host = (parsed.hostname or "").lower()
        if not host:
            raise LLMProfileError("LLM URL has no host")
        if parsed.scheme != "https" and host not in _LOOPBACK:
            raise LLMProfileError("LLM URL must use HTTPS")
        if host in _LOOPBACK and not self.allow_loopback:
            raise LLMProfileError("loopback LLM endpoint needs allow_loopback")
        if host not in _LOOPBACK:
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                address = None
            if address is not None and (
                address.is_private or address.is_link_local or address.is_reserved
            ):
                allowed = {str(item).lower() for item in self.allowed_private_hosts}
                if host not in allowed:
                    raise LLMProfileError(
                        "private LLM endpoint is not in the explicit allowlist"
                    )
        if parsed.fragment or parsed.query:
            raise LLMProfileError("LLM URL must not contain query or fragment")
        if not str(self.model or "").strip():
            raise LLMProfileError("LLM model is required")
        if not str(self.secret_ref or "").strip():
            raise LLMProfileError("LLM secret reference is required")
        if self.secret_ref.strip().startswith(("sk-", "Bearer ")):
            raise LLMProfileError("store a secret reference, not a raw key")
        if not (1 <= int(self.timeout_seconds) <= 600):
            raise LLMProfileError("LLM timeout must be 1..600 seconds")
        if not (1 <= int(self.max_output_tokens) <= 200000):
            raise LLMProfileError("LLM max output tokens are invalid")
        if self.context_window_tokens is not None and int(
            self.context_window_tokens
        ) <= int(self.max_output_tokens):
            raise LLMProfileError("context window must exceed max output")
        if self.temperature is not None and not (0 <= float(self.temperature) <= 2):
            raise LLMProfileError("LLM temperature must be 0..2")
        return self

    def endpoint(self) -> str:
        parsed = urlsplit(str(self.base_url).strip().rstrip("/"))
        path = parsed.path.rstrip("/")
        if path.endswith("/chat/completions"):
            target = path
        elif path.endswith("/v1"):
            target = path + "/chat/completions"
        else:
            target = path + "/v1/chat/completions"
        return urlunsplit((parsed.scheme, parsed.netloc, target, "", ""))

    def nonsecret(self) -> dict[str, Any]:
        value = asdict(self)
        value.pop("secret_ref", None)
        return value

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _looks_secret(name: str) -> bool:
    normalized = "".join(character for character in name.lower() if character.isalnum())
    return any(
        marker in normalized
        for marker in ("apikey", "secret", "token", "password", "authorization",
                       "credential", "bearer")
    )


def profile_digest(profile: LLMProfile) -> str:
    payload = profile.validate().to_dict()
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def profile_from_mapping(value: Mapping[str, Any]) -> LLMProfile:
    """Accept camelCase storage keys or snake_case service fields."""
    known = {
        "baseUrl": "base_url",
        "base_url": "base_url",
        "model": "model",
        "secretRef": "secret_ref",
        "secret_ref": "secret_ref",
        "timeoutSeconds": "timeout_seconds",
        "timeout_seconds": "timeout_seconds",
        "maxOutputTokens": "max_output_tokens",
        "max_output_tokens": "max_output_tokens",
        "contextWindowTokens": "context_window_tokens",
        "context_window_tokens": "context_window_tokens",
        "temperature": "temperature",
        "configVersion": "config_version",
        "config_version": "config_version",
        "allowLoopback": "allow_loopback",
        "allow_loopback": "allow_loopback",
        "allowedPrivateHosts": "allowed_private_hosts",
        "allowed_private_hosts": "allowed_private_hosts",
        "inputTokenBound": "input_token_bound",
        "input_token_bound": "input_token_bound",
        "extra": "extra",
    }
    kwargs: dict[str, Any] = {}
    extra: dict[str, Any] = {}
    for key, item in value.items():
        target = known.get(str(key))
        if target:
            kwargs[target] = item
        else:
            if _looks_secret(str(key)):
                raise LLMProfileError(
                    "profile must not contain raw secret fields"
                )
            extra[str(key)] = item
    if "extra" not in kwargs:
        kwargs["extra"] = extra
    return LLMProfile(**kwargs).validate()


def resolve_secret(
    profile: LLMProfile,
    *,
    environ: Mapping[str, str] | None = None,
    store: SecretStore | None = None,
) -> str:
    ref = profile.secret_ref.strip()
    env = environ if environ is not None else os.environ
    if ref.startswith("env:"):
        name = ref[4:].strip()
        value = str(env.get(name) or "").strip()
        if not value:
            raise LLMProfileError(f"secret environment variable {name} is empty")
        return value
    if ref.startswith("os:"):
        name = ref[3:].strip()
        try:
            value = (store or SecretStore()).get(name)
        except SecretStoreError as exc:
            raise LLMProfileError(str(exc)) from exc
        if not value:
            raise LLMProfileError("OS secret reference is not configured")
        return value
    raise LLMProfileError("secret reference must be env:NAME or os:NAME")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise LLMError(
            "LLM endpoint redirected; automatic redirects are disabled",
            kind="endpoint_redirect",
            retryable=False,
            http_status=code,
        )


class OpenAIChatTransport:
    """Minimal Chat Completions transport, one attempt per call."""

    def __init__(
        self,
        profile: LLMProfile,
        *,
        secret: str | None = None,
        opener: Callable[[urllib.request.Request, float], Any] | None = None,
    ) -> None:
        self.profile = profile.validate()
        self.secret = secret if secret is not None else resolve_secret(profile)
        self._opener = opener or self._open

    def _open(self, request: urllib.request.Request, timeout: float):  # noqa: ANN001
        opener = urllib.request.build_opener(_NoRedirect())
        return opener.open(request, timeout=timeout)

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_output_tokens: int | None = None,
    ) -> ChatResult:
        limit = (
            int(self.profile.max_output_tokens)
            if max_output_tokens is None
            else int(max_output_tokens)
        )
        if limit <= 0 or limit > self.profile.max_output_tokens:
            raise LLMError(
                "requested output exceeds the pinned profile limit",
                kind="invalid_request",
            )
        for message in messages:
            if str(message.get("role") or "") not in ("system", "user", "assistant"):
                raise LLMError(
                    "unsupported message role", kind="incompatible"
                )
        body: dict[str, Any] = dict(self.profile.extra)
        body.update(
            {
                "model": self.profile.model,
                "messages": messages,
                "max_tokens": limit,
            }
        )
        if self.profile.temperature is not None:
            body["temperature"] = self.profile.temperature
        request = urllib.request.Request(
            self.profile.endpoint(),
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.secret}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            response = self._opener(request, self.profile.timeout_seconds)
            try:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except LLMError:
            raise
        except urllib.error.HTTPError as exc:
            detail = self._safe_error(exc)
            retry_after = None
            try:
                retry_after = float(exc.headers.get("Retry-After") or "")
            except (TypeError, ValueError):
                pass
            kind = {
                401: "auth",
                402: "quota",
                403: "auth",
                429: "rate_limit",
            }.get(exc.code, "provider_http")
            raise LLMError(
                detail,
                kind=kind,
                retryable=exc.code in (408, 429, 500, 502, 503, 504),
                http_status=exc.code,
                retry_after=retry_after,
            ) from None
        except (TimeoutError, socket.timeout) as exc:
            raise LLMError(
                "LLM request timed out; delivery is unknown",
                kind="timeout",
                retryable=False,
                delivery_uncertain=True,
            ) from exc
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise LLMError(
                    "LLM request timed out; delivery is unknown",
                    kind="timeout",
                    retryable=False,
                    delivery_uncertain=True,
                ) from exc
            raise LLMError(
                f"LLM connection failed: {reason}",
                kind="transport",
                retryable=True,
                delivery_uncertain=True,
            ) from None
        except OSError as exc:
            raise LLMError(
                f"LLM transport failed: {exc}",
                kind="transport",
                retryable=True,
                delivery_uncertain=True,
            ) from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise LLMError("LLM response exceeds the response limit", kind="too_large")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LLMError("LLM response is not valid JSON", kind="bad_response") from exc
        return self._parse(payload)

    @staticmethod
    def _safe_error(exc: urllib.error.HTTPError) -> str:
        try:
            raw = exc.read(4096).decode("utf-8", "replace")
            payload = json.loads(raw)
            message = (
                (payload.get("error") or {}).get("message")
                if isinstance(payload, dict)
                else None
            )
        except (OSError, ValueError, AttributeError):
            message = None
        return f"LLM provider HTTP {exc.code}: {message or exc.reason}"

    def _parse(self, payload: Any) -> ChatResult:
        if not isinstance(payload, dict):
            raise LLMError("LLM response must be an object", kind="bad_response")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError("LLM response has no choices", kind="bad_response")
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        text = message.get("content")
        if not isinstance(text, str):
            raise LLMError("LLM response has no text", kind="bad_response")
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        input_tokens = _token(usage, "prompt_tokens", "input_tokens")
        output_tokens = _token(usage, "completion_tokens", "output_tokens")
        total_tokens = _token(usage, "total_tokens")
        if total_tokens is None and input_tokens is not None and output_tokens is not None:
            total_tokens = input_tokens + output_tokens
        return ChatResult(
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            model=str(payload.get("model") or self.profile.model),
            finish_reason=str(first.get("finish_reason") or "") or None,
            raw_usage=usage or None,
        )


def _token(usage: Mapping[str, Any], *names: str) -> int | None:
    for name in names:
        value = usage.get(name)
        if isinstance(value, int) and value >= 0:
            return value
    return None


class FakeChatTransport:
    """Deterministic transport for tests; never reaches the network."""

    def __init__(self, responses: list[str | ChatResult | LLMError] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[list[dict[str, str]]] = []

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_output_tokens: int | None = None,
    ) -> ChatResult:
        self.calls.append([dict(item) for item in messages])
        if not self.responses:
            raise LLMError("fake transport has no response", kind="fake_exhausted")
        value = self.responses.pop(0)
        if isinstance(value, LLMError):
            raise value
        if isinstance(value, ChatResult):
            return value
        input_tokens = sum(len(item.get("content", "")) // 4 for item in messages)
        output_tokens = len(str(value)) // 4
        return ChatResult(
            text=str(value),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            model="fake",
        )
