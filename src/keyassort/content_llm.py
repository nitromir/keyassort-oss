"""One OpenAI-compatible Chat Completions profile for content authoring.

The transport is server-side and deliberately small: one endpoint, one model,
bounded timeout/response, no browser key, no legacy completions API and no
automatic retry of an ambiguous delivery.  Secrets are resolved from an
explicit ``env:NAME`` reference or the OS secret store, never serialized.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

from .content_secret import SecretStore, SecretStoreError

__all__ = [
    "ChatResult",
    "FakeChatTransport",
    "INPUT_BOUND_VERSION",
    "input_token_upper_bound",
    "LLMError",
    "LLMProfile",
    "LLMProfileError",
    "OpenAIChatTransport",
    "encode_chat_request",
    "fits_call",
    "profile_digest",
    "profile_from_mapping",
    "resolve_secret",
]

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024

# Provider text is untrusted: it may echo the credential we sent.  Redact the
# live secret plus any credential-shaped fragment, regardless of key prefix.
_CREDENTIAL_URL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^/@\s]+@")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+")


def _redact(text: Any, secret: str | None) -> str:
    value = str(text or "")
    # Bearer first: the ``[redacted]`` marker would otherwise break the token
    # character class, and ``Bearer <token>`` can be echoed without the raw key.
    value = _BEARER_RE.sub("Bearer [redacted]", value)
    secret = str(secret or "")
    if secret:
        value = value.replace(secret, "[redacted]")
    value = _CREDENTIAL_URL_RE.sub(r"\1[redacted]@", value)
    return value


def _default_resolve(host: str, port: int) -> list[str]:
    """All A/AAAA addresses for a host, de-duplicated in resolver order."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        address = str(sockaddr[0])
        if address not in addresses:
            addresses.append(address)
    return addresses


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
        dispatched: bool = False,
        http_status: int | None = None,
        retry_after: float | None = None,
        total_tokens: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable
        self.delivery_uncertain = delivery_uncertain
        # True once the request actually reached the opener.  A dispatched
        # attempt may already have been billed even when the answer is
        # unusable, so callers must not treat its failure as free.
        self.dispatched = dispatched
        self.http_status = http_status
        self.retry_after = retry_after
        # KA-AUTO-03: a valid ``usage`` block is kept even when the rest of the
        # answer is unusable, so a known charge is never reported as unknown.
        self.total_tokens = total_tokens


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
        reference = str(self.secret_ref or "").strip()
        if not reference:
            raise LLMProfileError("LLM secret reference is required")
        prefix, _, name = reference.partition(":")
        if prefix not in ("env", "os") or not name.strip():
            # KA-AUTO-10: even a non-``sk-`` raw key must never reach storage;
            # only an env:/os: reference is a valid secret reference.
            raise LLMProfileError(
                "secret reference must be env:NAME or os:NAME, not a raw key"
            )
        if (
            not isinstance(self.timeout_seconds, (int, float))
            or isinstance(self.timeout_seconds, bool)
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise LLMProfileError("LLM timeout must be a positive finite number")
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


# shortcut: a documented byte bound, not a model tokenizer.  Every token of a
# byte-level BPE covers at least one UTF-8 byte, so the encoded size of the
# role and content bounds the content tokens; the constants cover the short
# literal markers a chat template adds per message and the assistant primer.
# Options the model reads as input (tools, response_format) are counted by
# their encoded size; sampling parameters are not, because they never become
# tokens.  Upgrade to a real tokenizer adapter when a profile must pack
# tighter.
CHAT_MESSAGE_TOKENS = 8
CHAT_FRAME_TOKENS = 16
# Version of the bounding rule itself; recorded with every call so a change of
# the estimate is visible instead of silently reinterpreting old numbers.
INPUT_BOUND_VERSION = "byte-upper-1"


def input_token_upper_bound(
    messages: list[dict[str, str]], profile: "LLMProfile | None" = None
) -> int:
    """Upper bound for one chat request under a byte-level chat template.

    The bound is deliberately conservative: it is larger than real token
    counts, so a request that fits here also fits the model window.  It
    covers the messages and every option the profile sends along with them.
    A profile may narrow it by supplying a real counter to the transport.
    """
    total = CHAT_FRAME_TOKENS
    for message in messages:
        total += len(str(message.get("role") or "").encode("utf-8"))
        total += len(str(message.get("content") or "").encode("utf-8"))
        total += CHAT_MESSAGE_TOKENS
    extra = getattr(profile, "extra", None)
    if extra:
        # Only the options the model actually reads count: tool schemas and a
        # response format.  Sampling parameters such as top_p or temperature
        # never become tokens, so counting them would inflate the bound.
        for key in ("tools", "response_format"):
            value = extra.get(key)
            if value is None:
                continue
            try:
                encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
            except (TypeError, ValueError):
                encoded = str(value)
            total += len(encoded.encode("utf-8"))
    return total


# A declared window above this is not trusted: one request never reserves more
# than this, so packing and the call check agree on one number.
MAX_REQUEST_WINDOW = 120_000


def input_budget(profile: "LLMProfile | None", output_tokens: int) -> int:
    """Input tokens one call may use while it reserves output_tokens."""
    declared = getattr(profile, "context_window_tokens", None) or MAX_REQUEST_WINDOW
    return max(min(MAX_REQUEST_WINDOW, declared) - int(output_tokens), 0)


def fits_call(profile: LLMProfile, input_tokens: int, output_tokens: int) -> bool:
    """Check counts; input includes framing and must be exact or a proven upper bound."""
    return (
        input_tokens >= 0
        and 0 < output_tokens <= profile.max_output_tokens
        and (
            profile.input_token_bound is None
            or input_tokens <= profile.input_token_bound
        )
        and input_tokens <= input_budget(profile, output_tokens)
    )


def encode_chat_request(
    profile: LLMProfile | None, messages: list[dict[str, str]], limit: int
) -> bytes:
    body: dict[str, Any] = dict(profile.extra) if profile else {}
    body.update(
        model=profile.model if profile else "fake", messages=messages, max_tokens=limit
    )
    if profile is not None and profile.temperature is not None:
        body["temperature"] = profile.temperature
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _looks_secret(name: str) -> bool:
    normalized = "".join(character for character in name.lower() if character.isalnum())
    return any(
        marker in normalized
        for marker in (
            "apikey",
            "secret",
            "token",
            "password",
            "authorization",
            "credential",
            "bearer",
        )
    )


def profile_digest(profile: LLMProfile) -> str:
    payload = profile.validate().to_dict()
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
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
                raise LLMProfileError("profile must not contain raw secret fields")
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


def _server_allows_loopback(environ: Mapping[str, str] | None = None) -> bool:
    """Live server-side permission for loopback LLM endpoints (KA-AUTO-09)."""
    env = environ if environ is not None else os.environ
    return str(env.get("KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK", "")).strip().lower() in (
        "1",
        "true",
        "on",
        "yes",
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise LLMError(
            "LLM endpoint redirected; automatic redirects are disabled",
            kind="endpoint_redirect",
            retryable=False,
            http_status=code,
        )


class _EndpointPolicyError(LLMError):
    """The endpoint was rejected before any request left the process.

    Distinct from a dispatched failure so the caller never holds a reservation
    for a request that was never sent (KA-AUTO-09 vs KA-AUTO-03).
    """


class _PinnedConnectionMixin:
    """Connect to the verified IP; ``host`` still drives TLS SNI/cert checks."""

    def __init__(self, host: str, *, pinned_address: str, connector, **kwargs):  # noqa: ANN001
        super().__init__(host, **kwargs)
        self._pinned_address = pinned_address
        self._pin_connector = connector
        # ``HTTPConnection.__init__`` binds the *instance* attribute
        # ``self._create_connection`` to ``socket.create_connection``.  Re-point
        # that exact seam at the verified address, so a DNS rebind between
        # validation and connect cannot reach a different IP.
        self._create_connection = self._connect_pinned  # type: ignore[method-assign]

    def _connect_pinned(self, address, timeout, source_address=None):  # noqa: ANN001
        return self._pin_connector(
            (self._pinned_address, address[1]), timeout, source_address
        )


class _PinnedHTTPSConnection(_PinnedConnectionMixin, http.client.HTTPSConnection):
    pass


class _PinnedHTTPConnection(_PinnedConnectionMixin, http.client.HTTPConnection):
    pass


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_address: str, connector) -> None:  # noqa: ANN001
        super().__init__()
        self._pinned_address = pinned_address
        self._connector = connector

    def https_open(self, req):  # noqa: ANN001
        def factory(host, **kwargs):  # noqa: ANN001
            return _PinnedHTTPSConnection(
                host,
                pinned_address=self._pinned_address,
                connector=self._connector,
                **kwargs,
            )

        return self.do_open(factory, req, context=self._context)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, pinned_address: str, connector) -> None:  # noqa: ANN001
        super().__init__()
        self._pinned_address = pinned_address
        self._connector = connector

    def http_open(self, req):  # noqa: ANN001
        def factory(host, **kwargs):  # noqa: ANN001
            return _PinnedHTTPConnection(
                host,
                pinned_address=self._pinned_address,
                connector=self._connector,
                **kwargs,
            )

        return self.do_open(factory, req)


class OpenAIChatTransport:
    """Minimal Chat Completions transport, one attempt per call."""

    def __init__(
        self,
        profile: LLMProfile,
        *,
        secret: str | None = None,
        opener: Callable[[urllib.request.Request, float], Any] | None = None,
        resolver: Callable[[str, int], list[str]] | None = None,
        connector: Callable[..., Any] | None = None,
        token_counter: Callable[..., int] | None = None,
    ) -> None:
        self.profile = profile.validate()
        # KA-AUTO-09: a saved/stored profile may carry allow_loopback=True from an
        # earlier permission.  The live server-side permission is re-checked here
        # at use time, so revoking it (or a restart without it) also revokes the
        # stored flag instead of trusting a stale one.
        if self.profile.allow_loopback and not _server_allows_loopback():
            self.profile = replace(self.profile, allow_loopback=False)
        self.secret = secret if secret is not None else resolve_secret(profile)
        self._opener = opener or self._open
        self._resolver = resolver
        self._connector = connector or socket.create_connection
        # A real tokenizer adapter may replace the conservative byte bound.
        # token_count_kind is recorded per call so an estimate is never
        # reported as a measured count.
        self._token_counter = token_counter
        self.token_count_kind = "declared" if token_counter else "upper_bound"
        self.token_count_version = "declared" if token_counter else INPUT_BOUND_VERSION

    def count_input_tokens(
        self, messages: list[dict[str, str]], *, max_output_tokens: int
    ) -> int:
        """Return measured tokens or a proven upper bound, never a guess."""
        if self._token_counter is not None:
            value = int(
                self._token_counter(messages, max_output_tokens=max_output_tokens)
            )
            if value < 0:
                raise LLMError(
                    "declared token counter returned a negative count",
                    kind="invalid_request",
                )
            return value
        return input_token_upper_bound(messages, self.profile)

    def _addresses(self, host: str, port: int) -> list[str]:
        if self._resolver is not None:
            return [str(item) for item in self._resolver(host, port)]
        return _default_resolve(host, port)

    def _permitted(self, host: str, address: str, allowed: set[str]) -> bool:
        if host in allowed or address.lower() in allowed:
            return True  # an operator explicitly allowlisted this endpoint
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            return False
        if parsed.is_global and not parsed.is_multicast:
            return True
        if parsed.is_loopback and self.profile.allow_loopback and host in _LOOPBACK:
            return True
        return False

    def _verified_address(self, url: str) -> str:
        """Resolve every A/AAAA record and pin the connection to a permitted one.

        All answers are checked (a mixed public/private reply is rejected), then
        the chosen address is the one the socket connects to, so a second lookup
        between validation and connect cannot rebind it.
        """
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        allowed = {str(item).lower() for item in self.profile.allowed_private_hosts}
        try:
            addresses = self._addresses(host, port)
        except OSError as exc:
            raise _EndpointPolicyError(
                f"LLM endpoint did not resolve: {host}",
                kind="endpoint_policy",
            ) from exc
        if not addresses:
            raise _EndpointPolicyError(
                "LLM endpoint did not resolve", kind="endpoint_policy"
            )
        for address in addresses:
            if not self._permitted(host, address, allowed):
                raise _EndpointPolicyError(
                    "LLM endpoint resolves to a non-public address",
                    kind="endpoint_policy",
                )
        return addresses[0]

    def _open(self, request: urllib.request.Request, timeout: float):  # noqa: ANN001
        address = self._verified_address(request.full_url)
        opener = urllib.request.build_opener(
            # KA-AUTO-12: an explicit empty ProxyHandler disables any
            # environment/registry proxy.  Without it urllib would route the
            # pinned request through the proxy host while the pin rewrote only
            # the address, producing the "provider IP + proxy port" hybrid and
            # sending the Authorization header to an unverified destination.
            urllib.request.ProxyHandler({}),
            _NoRedirect(),
            _PinnedHTTPSHandler(address, self._connector),
            _PinnedHTTPHandler(address, self._connector),
        )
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
                raise LLMError("unsupported message role", kind="incompatible")
        request = urllib.request.Request(
            self.profile.endpoint(),
            data=encode_chat_request(self.profile, messages, limit),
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
        except LLMError as exc:
            # A rejected endpoint never left the process, so its reservation
            # must stay free (KA-AUTO-09); every other failure reached the wire.
            if not isinstance(exc, _EndpointPolicyError):
                exc.dispatched = True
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
                # A transient server-side failure (a crashed or restarted model
                # backend) is retryable, so it must not be recorded as an
                # unclassified provider error: that kind is not retryable and
                # would make every already-accepted chunk unusable.
                500: "transport",
                502: "transport",
                503: "transport",
                504: "transport",
            }.get(exc.code, "provider_http")
            raise LLMError(
                detail,
                kind=kind,
                retryable=exc.code in (408, 429, 500, 502, 503, 504),
                dispatched=True,
                http_status=exc.code,
                retry_after=retry_after,
            ) from None
        except (TimeoutError, socket.timeout) as exc:
            raise LLMError(
                "LLM request timed out; delivery is unknown",
                kind="timeout",
                retryable=False,
                delivery_uncertain=True,
                dispatched=True,
            ) from exc
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise LLMError(
                    "LLM request timed out; delivery is unknown",
                    kind="timeout",
                    retryable=False,
                    delivery_uncertain=True,
                    dispatched=True,
                ) from exc
            raise LLMError(
                _redact(f"LLM connection failed: {reason}", self.secret),
                kind="transport",
                retryable=True,
                delivery_uncertain=True,
                dispatched=True,
            ) from None
        except OSError as exc:
            raise LLMError(
                _redact(f"LLM transport failed: {exc}", self.secret),
                kind="transport",
                retryable=True,
                delivery_uncertain=True,
                dispatched=True,
            ) from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise LLMError(
                "LLM response exceeds the response limit",
                kind="too_large",
                dispatched=True,
            )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LLMError(
                "LLM response is not valid JSON",
                kind="bad_response",
                dispatched=True,
            ) from exc
        try:
            return self._parse(payload)
        except LLMError as exc:
            # The provider answered (200 with a body); the answer is just
            # unusable.  Delivery is certain even though usage may be unknown.
            exc.dispatched = True
            raise

    def _safe_error(self, exc: urllib.error.HTTPError) -> str:
        # Never echo the provider's free text verbatim: it may contain the
        # credential we sent.  Redact before the value becomes an LLMError.
        try:
            payload = json.loads(exc.read(4096).decode("utf-8", "replace"))
            message = (
                (payload.get("error") or {}).get("message")
                if isinstance(payload, dict)
                else None
            )
        except (OSError, ValueError, AttributeError):
            message = None
        detail = str(message).strip() if message else str(exc.reason or "").strip()
        text = f"LLM provider HTTP {exc.code}"
        if detail:
            text = f"{text}: {detail}"
        return _redact(text, self.secret)

    def _parse(self, payload: Any) -> ChatResult:
        if not isinstance(payload, dict):
            raise LLMError("LLM response must be an object", kind="bad_response")
        # KA-AUTO-03: read usage before judging the content, so a valid usage
        # block survives even when the choices/text are unusable.
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        input_tokens = _token(usage, "prompt_tokens", "input_tokens")
        output_tokens = _token(usage, "completion_tokens", "output_tokens")
        total_tokens = _token(usage, "total_tokens")
        if (
            total_tokens is None
            and input_tokens is not None
            and output_tokens is not None
        ):
            total_tokens = input_tokens + output_tokens

        def unusable(reason: str) -> LLMError:
            return LLMError(reason, kind="bad_response", total_tokens=total_tokens)

        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise unusable("LLM response has no choices")
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        text = message.get("content")
        if not isinstance(text, str):
            raise unusable("LLM response has no text")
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

    def __init__(
        self, responses: list[str | ChatResult | LLMError] | None = None
    ) -> None:
        self.responses = list(responses or [])
        self.calls: list[list[dict[str, str]]] = []

    def count_input_tokens(
        self, messages: list[dict[str, str]], *, max_output_tokens: int
    ) -> int:
        # The fake's usage calculation is its tokenizer; real transports need
        # an adapter for the actual provider's framing and model.
        return sum(len(item.get("content", "")) // 4 for item in messages)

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
