"""LLM profile and Chat Completions transport are bounded and secret-safe."""

from __future__ import annotations

import io
import json
import socket
import urllib.error
import urllib.request
from dataclasses import replace

import pytest

from keyassort.content_llm import (
    FakeChatTransport,
    LLMError,
    LLMProfile,
    LLMProfileError,
    OpenAIChatTransport,
    fits_call,
    input_budget,
    profile_digest,
    resolve_secret,
)


def _profile(**overrides) -> LLMProfile:
    values = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "timeout_seconds": 10,
        "max_output_tokens": 1000,
    }
    values.update(overrides)
    return LLMProfile(**values).validate()


def test_input_budget_uses_the_window_the_call_is_checked_against() -> None:
    # A profile that declares more than the trusted ceiling must not widen the
    # packing: 130 000 - 32 768 - reserve is 96 720, which the call itself
    # refuses, and that is exactly how a packed evidence request blocked.
    profile = _profile(context_window_tokens=130_000, max_output_tokens=32_768)
    assert fits_call(profile, 96_720, 32_768) is False
    assert input_budget(profile, 32_768) == 87_232
    assert fits_call(profile, 87_232, 32_768) is True
    assert fits_call(profile, 87_233, 32_768) is False


@pytest.mark.parametrize("input_tokens, expected", [(119100, True), (119101, False)])
def test_fits_call_enforces_120k_window(input_tokens: int, expected: bool) -> None:
    assert fits_call(_profile(), input_tokens, 900) is expected


@pytest.mark.parametrize(
    "window, input_tokens, expected",
    [
        (200_000, 119_100, True),
        (200_000, 119_101, False),
        (4096, 3196, True),
        (4096, 3197, False),
    ],
)
def test_fits_call_respects_profile_window(
    window: int, input_tokens: int, expected: bool
) -> None:
    assert fits_call(_profile(context_window_tokens=window), input_tokens, 900) is expected


def test_fits_call_uses_default_for_zero_context() -> None:
    profile = replace(_profile(), context_window_tokens=0)
    assert fits_call(profile, 119_100, 900) is True
    assert fits_call(profile, 119_101, 900) is False


@pytest.mark.parametrize(
    "bound, input_tokens, expected",
    [
        (1000, 1000, True),
        (1000, 1001, False),
        (0, 0, True),
        (0, 1, False),
        (-1, 0, False),
    ],
)
def test_fits_call_respects_input_bound(bound: int, input_tokens: int, expected: bool) -> None:
    assert fits_call(_profile(input_token_bound=bound), input_tokens, 900) is expected


@pytest.mark.parametrize(
    "input_tokens, output_tokens, expected",
    [
        (0, 1, True),
        (-1, 1, False),
        (0, 0, False),
        (0, -1, False),
        (0, 800, True),
        (0, 801, False),
    ],
)
def test_fits_call_requires_valid_token_counts(
    input_tokens: int, output_tokens: int, expected: bool
) -> None:
    assert fits_call(_profile(max_output_tokens=800), input_tokens, output_tokens) is expected


def test_endpoint_does_not_double_v1() -> None:
    assert _profile().endpoint() == "https://llm.example/v1/chat/completions"
    assert (
        _profile(base_url="https://llm.example").endpoint()
        == "https://llm.example/v1/chat/completions"
    )
    assert (
        _profile(base_url="https://llm.example/api/v1/").endpoint()
        == "https://llm.example/api/v1/chat/completions"
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"base_url": "http://llm.example/v1"},
        {"base_url": "https://user:pass@llm.example/v1"},
        {"base_url": "https://llm.example/v1?key=x"},
        {"base_url": "http://127.0.0.1:9000/v1"},
        {"secret_ref": "sk-raw-key"},
        {"max_output_tokens": 0},
    ],
)
def test_profile_rejects_unsafe_values(overrides) -> None:
    with pytest.raises(LLMProfileError):
        _profile(**overrides)


def test_loopback_needs_explicit_allow() -> None:
    profile = _profile(
        base_url="http://127.0.0.1:9000/v1",
        allow_loopback=True,
    )
    assert profile.endpoint().startswith("http://127.0.0.1:9000/")


def test_secret_resolution_never_serializes_value() -> None:
    profile = _profile()
    assert (
        resolve_secret(profile, environ={"TEST_LLM_KEY": "sk-live-value"})
        == "sk-live-value"
    )
    assert "sk-live-value" not in json.dumps(profile.to_dict())
    assert "TEST_LLM_KEY" not in json.dumps(profile.nonsecret())
    assert len(profile_digest(profile)) == 32
    with pytest.raises(LLMProfileError, match="empty"):
        resolve_secret(profile, environ={})


class _Response:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self, limit: int = -1) -> bytes:
        return self._raw[:limit] if limit >= 0 else self._raw


def test_private_endpoint_needs_explicit_allowlist() -> None:
    with pytest.raises(LLMProfileError, match="allowlist"):
        _profile(base_url="https://192.168.1.5/v1")
    assert _profile(
        base_url="https://192.168.1.5/v1",
        allowed_private_hosts=("192.168.1.5",),
    ).endpoint().startswith("https://192.168.1.5/")


def test_raw_secret_key_in_extra_is_rejected() -> None:
    from keyassort.content_llm import profile_from_mapping

    with pytest.raises(LLMProfileError, match="secret"):
        profile_from_mapping(
            {
                "baseUrl": "https://llm.example/v1",
                "model": "model-1",
                "secretRef": "env:TEST_LLM_KEY",
                "apiKey": "sk-raw",
            }
        )


def test_extra_cannot_override_request_bounds() -> None:
    seen = {}

    def opener(request, timeout):
        seen["body"] = json.loads(request.data.decode("utf-8"))
        return _Response({"choices": [{"message": {"content": "ok"}}]})

    profile = _profile(extra={"max_tokens": 99999})
    OpenAIChatTransport(profile, secret="secret", opener=opener).complete(
        [{"role": "user", "content": "Hi"}], max_output_tokens=50
    )
    assert seen["body"]["max_tokens"] == 50


def test_zero_output_tokens_is_rejected_not_defaulted() -> None:
    transport = OpenAIChatTransport(
        _profile(), secret="secret", opener=lambda *_: _Response({})
    )
    with pytest.raises(LLMError, match="exceeds"):
        transport.complete([{"role": "user", "content": "Hi"}], max_output_tokens=0)


def test_transport_parses_usage_and_sends_profile() -> None:
    seen = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data.decode("utf-8"))
        seen["auth"] = request.headers.get("Authorization")
        return _Response(
            {
                "model": "model-1",
                "choices": [
                    {
                        "message": {"content": "Answer"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 4,
                    "total_tokens": 14,
                },
            }
        )

    transport = OpenAIChatTransport(_profile(), secret="secret", opener=opener)
    result = transport.complete([{"role": "user", "content": "Hi"}])
    assert result.text == "Answer"
    assert result.total_tokens == 14
    assert seen["url"].endswith("/v1/chat/completions")
    assert seen["body"]["max_tokens"] == 1000
    assert seen["auth"] == "Bearer secret"


def test_explicit_long_timeout_reaches_the_transport() -> None:
    seen = []

    def opener(request, timeout):
        seen.append(timeout)
        return _Response({"choices":[{"message":{"content":"ok"}, "finish_reason":"stop"}]})

    OpenAIChatTransport(_profile(timeout_seconds=1800), secret="secret", opener=opener).complete([{"role":"user", "content":"read"}])
    assert seen == [1800]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_timeout_stays_positive_and_finite(timeout) -> None:
    with pytest.raises(LLMProfileError, match="positive finite"):
        _profile(timeout_seconds=timeout).validate()


def test_transport_typed_timeout_is_unknown_delivery() -> None:
    def opener(request, timeout):
        raise TimeoutError("slow")

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret="secret", opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == "timeout"
    assert caught.value.delivery_uncertain is True


def test_transport_does_not_expose_auth_on_http_error() -> None:
    def opener(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error":{"message":"bad key"}}'),
        )

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret="secret", opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == "auth"
    assert "secret" not in str(caught.value)
    assert "Bearer" not in str(caught.value)


def test_fake_transport_is_deterministic() -> None:
    fake = FakeChatTransport(["one", "two"])
    assert fake.complete([{"role": "user", "content": "a"}]).text == "one"
    assert fake.complete([{"role": "user", "content": "b"}]).text == "two"
    assert len(fake.calls) == 2
    with pytest.raises(LLMError, match="no response"):
        fake.complete([])


def test_transport_rejects_output_above_profile_limit() -> None:
    transport = OpenAIChatTransport(_profile(), secret="secret", opener=lambda *_: None)
    with pytest.raises(LLMError, match="profile limit"):
        transport.complete([{"role": "user", "content": "x"}], max_output_tokens=1001)


# KA-AUTO-07: provider free text is untrusted and is redacted before it becomes
# an LLMError.  Assertions return only bool/code so a failure never prints the
# synthetic secret value.
_SENTINEL = "sentinel-secret-42abc"


def _leaked(exc: BaseException, needle: str) -> bool:
    return needle in str(exc)


@pytest.mark.parametrize(
    "body",
    [
        b'{"error": {"message": "bad key sentinel-secret-42abc"}}',
        b'bad key sentinel-secret-42abc',  # non-JSON provider body
        b'{"error": {"message": "Bearer sentinel-secret-42abc"}}',
        b'{"error": {"message": "https://u:sentinel-secret-42abc@llm.example/v1"}}',
        b'{"error": {"message": ""}}',  # falls back to exc.reason
    ],
)
def test_provider_http_error_never_retains_the_secret(body: bytes) -> None:
    def opener(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized sentinel-secret-42abc",
            {}, io.BytesIO(body),
        )

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret=_SENTINEL, opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == "auth"
    assert caught.value.http_status == 401
    assert _leaked(caught.value, _SENTINEL) is False


@pytest.mark.parametrize(
    "code, expected",
    [(500, "transport"), (502, "transport"), (503, "transport"), (504, "transport")],
)
def test_transient_provider_failure_is_classified_as_retryable(
    code: int, expected: str
) -> None:
    """A crashed model backend is retryable; its kind must say so."""

    def opener(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, code, "boom", {}, io.BytesIO(b"{}")
        )

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret=_SENTINEL, opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == expected
    assert caught.value.retryable is True
    assert caught.value.http_status == code


def test_permanent_provider_failure_stays_unclassified() -> None:
    def opener(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 400, "bad request", {}, io.BytesIO(b"{}")
        )

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret=_SENTINEL, opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == "provider_http"
    assert caught.value.retryable is False


def test_provider_connection_error_never_retains_the_secret() -> None:
    def opener(request, timeout):
        raise urllib.error.URLError(OSError(f"socket refused {_SENTINEL}"))

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret=_SENTINEL, opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == "transport"
    assert _leaked(caught.value, _SENTINEL) is False


def test_transport_oserror_never_retains_the_secret() -> None:
    def opener(request, timeout):
        raise OSError(f"socket failed {_SENTINEL}")

    with pytest.raises(LLMError) as caught:
        OpenAIChatTransport(_profile(), secret=_SENTINEL, opener=opener).complete(
            [{"role": "user", "content": "Hi"}]
        )
    assert caught.value.kind == "transport"
    assert _leaked(caught.value, _SENTINEL) is False


# KA-AUTO-09: the endpoint is resolved, every A/AAAA answer is checked, and the
# socket is pinned to the verified address, so a DNS name cannot smuggle a
# private/loopback address past ``LLMProfile.validate``.  No real DNS or socket
# is used here: ``resolver``/``connector`` are injected and the default ``_open``
# runs, so the acceptance path (resolve -> check -> pin -> connect) is exercised.
class _Connector:
    """Records the address the transport tried to connect to, then refuses."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, address, timeout, source_address=None):  # noqa: ANN001
        self.calls.append((address, timeout, source_address))
        raise OSError("no socket in tests")


def _resolver_for(*addresses: str):
    def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    return resolve


def test_public_answer_pins_the_socket_to_the_verified_address() -> None:
    connector = _Connector()
    transport = OpenAIChatTransport(
        _profile(), secret="secret",
        resolver=_resolver_for("8.8.8.8"), connector=connector,
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "transport"
    # Connected to the resolved IP, never the hostname ``llm.example``.
    assert [call[0] for call in connector.calls] == [("8.8.8.8", 443)]


def test_private_answer_is_rejected_before_any_socket() -> None:
    connector = _Connector()
    transport = OpenAIChatTransport(
        _profile(), secret="secret",
        resolver=_resolver_for("10.0.0.5"), connector=connector,
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "endpoint_policy"
    assert caught.value.dispatched is False
    assert connector.calls == []


def test_mixed_public_and_private_answers_are_rejected() -> None:
    connector = _Connector()
    transport = OpenAIChatTransport(
        _profile(), secret="secret",
        resolver=_resolver_for("8.8.8.8", "10.0.0.5"), connector=connector,
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "endpoint_policy"
    assert connector.calls == []


def test_unresolvable_host_never_reaches_the_socket() -> None:
    connector = _Connector()

    def resolve(host: str, port: int) -> list[str]:
        raise socket.gaierror("name or service not known")

    transport = OpenAIChatTransport(
        _profile(), secret="secret", resolver=resolve, connector=connector
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "endpoint_policy"
    assert connector.calls == []


def test_loopback_answer_needs_allow_loopback(monkeypatch) -> None:
    with pytest.raises(LLMProfileError):
        _profile(base_url="https://127.0.0.1/v1")  # no allow_loopback
    # KA-AUTO-09: the server-side permission must be live, not only the stored
    # profile flag.
    monkeypatch.setenv("KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK", "1")
    connector = _Connector()
    transport = OpenAIChatTransport(
        _profile(base_url="https://127.0.0.1/v1", allow_loopback=True),
        secret="secret",
        resolver=_resolver_for("127.0.0.1"), connector=connector,
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "transport"
    assert connector.calls[0][0] == ("127.0.0.1", 443)


def test_stored_loopback_profile_is_refused_without_live_permission(monkeypatch) -> None:
    # KA-AUTO-09: a legacy/stored profile with allow_loopback=True must not
    # bypass a revoked server permission at use time.
    monkeypatch.delenv("KEYASSORT_CONTENT_LLM_ALLOW_LOOPBACK", raising=False)
    connector = _Connector()
    transport = OpenAIChatTransport(
        _profile(base_url="https://127.0.0.1/v1", allow_loopback=True),
        secret="secret",
        resolver=_resolver_for("127.0.0.1"), connector=connector,
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "endpoint_policy"
    assert connector.calls == []


def test_server_allowlist_permits_a_named_private_host() -> None:
    connector = _Connector()
    transport = OpenAIChatTransport(
        _profile(
            base_url="https://internal.example/v1",
            allowed_private_hosts=("internal.example",),
        ),
        secret="secret",
        resolver=_resolver_for("10.0.0.5"), connector=connector,
    )
    with pytest.raises(LLMError) as caught:
        transport.complete([{"role": "user", "content": "Hi"}])
    assert caught.value.kind == "transport"
    assert connector.calls[0][0] == ("10.0.0.5", 443)


def test_connection_seam_is_rebound_to_the_pinned_address() -> None:
    from keyassort.content_llm import _PinnedHTTPSConnection

    connector = _Connector()
    connection = _PinnedHTTPSConnection(
        "llm.example", pinned_address="203.0.113.9", connector=connector, timeout=5
    )
    # ``HTTPConnection.__init__`` binds ``_create_connection`` to
    # ``socket.create_connection``; the pin must replace that instance binding.
    assert connection._create_connection != socket.create_connection
    with pytest.raises(OSError):
        connection._create_connection(("llm.example", 8443), 5, None)
    assert connector.calls[0][0] == ("203.0.113.9", 8443)


def test_redirects_are_refused_without_following() -> None:
    from keyassort.content_llm import _NoRedirect

    with pytest.raises(LLMError) as caught:
        _NoRedirect().redirect_request(
            urllib.request.Request("https://llm.example/v1"),
            None, 302, "Found", {}, "https://evil.example/v1",
        )
    assert caught.value.kind == "endpoint_redirect"
