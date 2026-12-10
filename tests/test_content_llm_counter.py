"""The production token bound covers the options the profile actually sends."""

from __future__ import annotations

import pytest

from keyassort.content_llm import (
    CHAT_FRAME_TOKENS,
    CHAT_MESSAGE_TOKENS,
    INPUT_BOUND_VERSION,
    LLMProfile,
    OpenAIChatTransport,
    encode_chat_request,
    fits_call,
    input_token_upper_bound,
)


def _profile(**overrides) -> LLMProfile:
    values = {
        "base_url": "https://llm.example/v1",
        "model": "model-1",
        "secret_ref": "env:TEST_LLM_KEY",
        "max_output_tokens": 1200,
        "context_window_tokens": 130000,
    }
    values.update(overrides)
    return LLMProfile(**values).validate()


def _messages(text: str = "Read this source body.") -> list[dict[str, str]]:
    return [
        {"role": "system", "content": "Return JSON."},
        {"role": "user", "content": text},
    ]


def test_the_bound_is_the_encoded_size_plus_framing() -> None:
    messages = _messages()
    expected = CHAT_FRAME_TOKENS + sum(
        len(item["role"].encode("utf-8"))
        + len(item["content"].encode("utf-8"))
        + CHAT_MESSAGE_TOKENS
        for item in messages
    )
    assert input_token_upper_bound(messages) == expected


def test_the_bound_counts_only_the_options_the_model_reads() -> None:
    plain = _profile()
    with_tools = _profile(extra={"tools": [{"type": "function", "function": {"name": "read"}}]})
    messages = _messages()
    assert input_token_upper_bound(messages, with_tools) > input_token_upper_bound(messages, plain)
    assert input_token_upper_bound(messages) < input_token_upper_bound(messages, with_tools)


def test_the_transport_reports_bound_kind_and_version() -> None:
    transport = OpenAIChatTransport(_profile(), secret="secret", opener=lambda *_: None)
    assert transport.token_count_kind == "upper_bound"
    assert transport.token_count_version == INPUT_BOUND_VERSION
    counted = transport.count_input_tokens(_messages(), max_output_tokens=900)
    assert counted == input_token_upper_bound(_messages(), transport.profile)


def test_options_are_counted_through_the_transport_too() -> None:
    messages = _messages()
    plain = OpenAIChatTransport(_profile(), secret="secret", opener=lambda *_: None)
    with_tools = OpenAIChatTransport(
        _profile(extra={"response_format": {"type": "json_object"}}),
        secret="secret",
        opener=lambda *_: None,
    )
    assert with_tools.count_input_tokens(messages, max_output_tokens=900) > (
        plain.count_input_tokens(messages, max_output_tokens=900)
    )


@pytest.mark.parametrize(
    "text",
    [
        "Which free booking plan suits a small studio?",
        "\u042f\u043a\u0438\u0439 \u0431\u0435\u0437\u043a\u043e\u0448\u0442\u043e\u0432\u043d\u0438\u0439 \u0442\u0430\u0440\u0438\u0444 \u043f\u0456\u0434\u0445\u043e\u0434\u0438\u0442\u044c?",
        "\u042f\u043a\u043e\u0439 \u0431\u0435\u0441\u043f\u043b\u0430\u0442\u043d\u044b\u0439 \u0442\u0430\u0440\u0438\u0444 \u043f\u043e\u0434\u0445\u043e\u0434\u0438\u0442?",
        "Welcher kostenlose Tarif passt zu einem kleinen Studio?",
        "\u091b\u094b\u091f\u0947 \u0938\u094d\u091f\u0942\u0921\u093f\u092f\u094b \u0915\u0947 \u0932\u093f\u090f \u0915\u094c\u0928 \u0938\u093e \u092e\u0941\u092b\u094d\u0924 \u092a\u094d\u0932\u093e\u0928?",
    ],
)
def test_the_bound_never_undercounts_multilingual_input(text: str) -> None:
    transport = OpenAIChatTransport(_profile(), secret="secret", opener=lambda *_: None)
    messages = _messages(text)
    counted = transport.count_input_tokens(messages, max_output_tokens=900)
    assert counted >= len(text.encode("utf-8"))
    # The same calculation decides packing and admission.
    assert fits_call(transport.profile, counted, 900) is True
    assert counted + 900 <= 120_000


def test_sampling_options_do_not_inflate_the_bound_but_tools_do() -> None:
    messages = _messages("body")
    base = input_token_upper_bound(messages, _profile())
    sampling = input_token_upper_bound(
        messages, _profile(extra={"top_p": 0.9, "temperature": 0.2})
    )
    tools = input_token_upper_bound(
        messages, _profile(extra={"tools": [{"type": "function"}]})
    )
    # The model never reads sampling values as tokens; it does read a schema.
    assert sampling == base
    assert tools > base


def test_a_smaller_profile_ceiling_is_enforced_before_any_send() -> None:
    profile = _profile(context_window_tokens=4000, max_output_tokens=1200)
    transport = OpenAIChatTransport(profile, secret="secret", opener=lambda *_: None)
    small = transport.count_input_tokens(_messages("short"), max_output_tokens=1200)
    large = transport.count_input_tokens(_messages("x" * 4000), max_output_tokens=1200)
    assert fits_call(profile, small, 1200) is True
    assert fits_call(profile, large, 1200) is False