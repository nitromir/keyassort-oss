"""Tests for the XMLRiver-compatible collection module.

All responses are recorded XML fixtures; no network access is required.
"""

from __future__ import annotations

import pytest

from keyassort.collect import CollectError, XmlRiverCollector


class FakeTransport:
    def __init__(self, responses: dict[str, str]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, object]]] = []

    def get(self, url: str, params: dict[str, object]) -> str:
        self.calls.append((url, dict(params)))
        return self.responses[str(params.get("query", ""))]


SERP_XML = """<?xml version="1.0" encoding="utf-8"?>
<yandexsearch>
  <response>
    <results>
      <grouping>
        <group>
          <doc><url>https://a.example/one</url></doc>
          <doc><url>https://b.example/two</url></doc>
          <doc><url>https://a.example/one</url></doc>
        </group>
      </grouping>
    </results>
  </response>
</yandexsearch>
"""

WORDSTAT_XML = """<?xml version="1.0" encoding="utf-8"?>
<wordstat>
  <words>
    <word count="1200">купить слона</word>
    <word frequency="300">слон цена</word>
  </words>
</wordstat>
"""

SUGGEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<suggest>
  <item>купить слона</item>
  <item>купить слона недорого</item>
  <item>купить слона</item>
</suggest>
"""

CAPTCHA_XML = """<?xml version="1.0" encoding="utf-8"?>
<response><captcha>https://captcha.example/</captcha></response>
"""


def test_collect_serp_parses_urls_and_passes_options() -> None:
    transport = FakeTransport({"купить слона": SERP_XML})
    collector = XmlRiverCollector(
        "https://xmlriver.example/search", user="u", key="k", transport=transport
    )
    result = collector.collect_serp(
        ["купить слона", "купить слона"], "yandex", top_n=2, region=213
    )
    assert result == {"купить слона": ["https://a.example/one", "https://b.example/two"]}
    assert len(transport.calls) == 1
    url, params = transport.calls[0]
    assert url == "https://xmlriver.example/search"
    assert params["query"] == "купить слона"
    assert params["engine"] == "yandex"
    assert params["lr"] == 213
    assert params["user"] == "u"
    assert params["key"] == "k"


def test_collect_serp_skip_and_stop() -> None:
    transport = FakeTransport({"a": SERP_XML, "b": SERP_XML})
    collector = XmlRiverCollector(transport=transport)
    assert collector.collect_serp(["a"], skip={"a"}) == {}
    assert transport.calls == []

    def stop_after_first(done: int, total: int, phrase: str) -> None:
        assert (done, total, phrase) == (1, 2, "a")
        collector.stop()

    result = collector.collect_serp(["a", "b"], progress=stop_after_first)
    assert list(result) == ["a"]
    assert len(transport.calls) == 1


def test_collect_serp_captcha_raises() -> None:
    collector = XmlRiverCollector(transport=FakeTransport({"a": CAPTCHA_XML}))
    with pytest.raises(CollectError, match="captcha"):
        collector.collect_serp(["a"])


def test_collect_wordstat_parses_counts() -> None:
    collector = XmlRiverCollector(transport=FakeTransport({"купить слона": WORDSTAT_XML}))
    assert collector.collect_wordstat(["купить слона"], region=213) == {
        "купить слона": 1200,
        "слон цена": 300,
    }


def test_collect_suggestions_dedupes_variants() -> None:
    transport = FakeTransport({"купить слона": SUGGEST_XML, "купить слона а": SUGGEST_XML})
    collector = XmlRiverCollector(transport=transport)
    result = collector.collect_suggestions(
        "купить слона", "google", variants=("", " а")
    )
    assert result == ["купить слона", "купить слона недорого"]
    assert [call[1]["query"] for call in transport.calls] == [
        "купить слона",
        "купить слона а",
    ]


def test_unknown_engine_raises() -> None:
    collector = XmlRiverCollector(transport=FakeTransport({}))
    with pytest.raises(CollectError, match="unknown search engine"):
        collector.collect_serp(["a"], "bing")
