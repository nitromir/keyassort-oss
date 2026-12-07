"""LLM profile and Chat Completions transport are bounded and secret-safe."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from keyassort.content_llm import (
    FakeChatTransport,
    LLMError,
    LLMProfile,
    LLMProfileError,
    OpenAIChatTransport,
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
