"""Network collection through XMLRiver-compatible endpoints.

The vendor collects SERP data, Wordstat frequencies and search suggestions
through XMLRiver.  The exact URL is account-specific, so the caller passes the
base URL copied from the XMLRiver dashboard.  This module keeps the transport
replaceable: tests use recorded XML, production uses :class:`UrllibTransport`.

Supported responses (all parsed by local tag name, namespaces ignored):

* SERP: ``<url>`` elements in document order; their index is the position.
* Wordstat: ``<word count="N">phrase</word>`` (also ``frequency``/``value``).
* Suggestions: ``<item>``/``<suggest>``/``<phrase>`` text.

A response containing a ``captcha`` element raises :class:`CollectError`; the
caller can retry with another proxy or after solving the captcha.  ``stop()``
cancels the current loop between phrases, and ``skip`` lets a resumed run avoid
already collected phrases.
"""

from __future__ import annotations

import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Protocol

from .db import KapError

__all__ = [
    "CollectError",
    "UrllibTransport",
    "XmlRiverCollector",
]

_DEFAULT_ENDPOINTS = {
    "serp": "https://xmlriver.com/search/xml",
    "wordstat": "https://xmlriver.com/wordstat/xml",
    "suggest": "https://xmlriver.com/suggest/xml",
}


class CollectError(KapError):
    """Network, authentication, captcha or response-format failure."""


class Transport(Protocol):
    """Minimal HTTP transport used by :class:`XmlRiverCollector`."""

    def get(self, url: str, params: dict[str, Any]) -> str: ...


class UrllibTransport:
    """Standard-library HTTP transport with optional proxy and retries."""

    def __init__(
        self,
        *,
        proxy: str | None = None,
        timeout: float = 30.0,
        retries: int = 2,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.proxy = proxy
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.headers = {
            "User-Agent": "keyassort-oss/1.0 (+https://github.com/nitromir/keyassort-oss)",
            **(headers or {}),
        }
        handlers: list[Any] = []
        if proxy:
            handlers.append(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
        self._opener = urllib.request.build_opener(*handlers)

    def get(self, url: str, params: dict[str, Any]) -> str:
        existing = {key for key, _ in urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)}
        clean = {key: value for key, value in params.items() if key not in existing}
        separator = "&" if "?" in url else "?"
        full = url + separator + urllib.parse.urlencode(clean)
        request = urllib.request.Request(full, headers=self.headers)
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    raw = response.read()
                return raw.decode("utf-8", errors="replace")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt >= self.retries:
                    break
        raise CollectError(f"request failed: {full}: {last_error}") from last_error


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _text(elem: ET.Element) -> str:
    return (elem.text or "").strip()


def _parse_serp(xml: str, top_n: int) -> list[str]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise CollectError(f"invalid SERP XML: {exc}") from exc
    if any(_local(elem.tag) == "captcha" for elem in root.iter()):
        raise CollectError("captcha required")
    urls: list[str] = []
    seen: set[str] = set()
    for elem in root.iter():
        if _local(elem.tag) != "url":
            continue
        url = _text(elem)
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
        if len(urls) >= top_n:
            break
    return urls


def _parse_wordstat(xml: str) -> dict[str, int]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise CollectError(f"invalid Wordstat XML: {exc}") from exc
    if any(_local(elem.tag) == "captcha" for elem in root.iter()):
        raise CollectError("captcha required")
    result: dict[str, int] = {}
    for elem in root.iter():
        if _local(elem.tag) not in ("word", "phrase", "keyword"):
            continue
        phrase = _text(elem)
        raw = elem.get("count") or elem.get("frequency") or elem.get("value")
        if not phrase or raw is None:
            continue
        try:
            result[phrase] = int(float(raw))
        except (TypeError, ValueError):
            continue
    return result


def _parse_suggestions(xml: str) -> list[str]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise CollectError(f"invalid suggestion XML: {exc}") from exc
    if any(_local(elem.tag) == "captcha" for elem in root.iter()):
        raise CollectError("captcha required")
    result: list[str] = []
    seen: set[str] = set()
    for elem in root.iter():
        if _local(elem.tag) not in ("item", "suggest", "phrase", "query"):
            continue
        text = _text(elem)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


class XmlRiverCollector:
    """Collect SERP, Wordstat and suggestion data through XMLRiver.

    Args:
        base_url: Account URL copied from XMLRiver.  It may already contain
            ``user``/``key`` query parameters; those are not duplicated.
        user: XMLRiver user id when the base URL does not include it.
        key: XMLRiver API key when the base URL does not include it.
        transport: Replaceable HTTP transport (tests use a recorded fixture).
        proxy: Proxy URL for the default transport.
        timeout: Per-request timeout in seconds.
        retries: Retries for transport errors.
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        user: str | None = None,
        key: str | None = None,
        transport: Transport | None = None,
        proxy: str | None = None,
        timeout: float = 30.0,
        retries: int = 2,
    ) -> None:
        self.base_url = (base_url or "").strip()
        self.user = (user or "").strip()
        self.key = (key or "").strip()
        self.transport = transport or UrllibTransport(
            proxy=proxy, timeout=timeout, retries=retries
        )
        self._cancelled = threading.Event()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def stop(self) -> None:
        """Cancel the current collection loop between phrases."""
        self._cancelled.set()

    def reset(self) -> None:
        """Clear a previous :meth:`stop`."""
        self._cancelled.clear()

    def collect_serp(
        self,
        phrases: Iterable[str],
        engine: str = "google",
        top_n: int = 10,
        *,
        region: str | int | None = None,
        domain: str | None = None,
        language: str | None = None,
        device: str | None = None,
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, list[str]]:
        """Return ``{phrase: [url, ...]}`` for the requested engine.

        Args:
            phrases: Queries to collect.
            engine: ``"google"`` or ``"yandex"``.
            top_n: Number of positions to keep.
            region: XMLRiver ``lr`` value.
            domain: Google domain (``google.ru``, ``google.com``, ...).
            language: Browser language.
            device: ``desktop``/``mobile``/``tablet`` when supported.
            skip: Phrases already collected by a previous run.
            progress: Called as ``(done, total, phrase)`` after each phrase.
        """
        engine_name = str(engine).strip().lower()
        if engine_name not in ("google", "yandex"):
            raise CollectError(f"unknown search engine {engine!r}")
        selected = list(
            dict.fromkeys(
                str(phrase).strip() for phrase in phrases if str(phrase).strip()
            )
        )
        skipped = skip or set()
        todo = [phrase for phrase in selected if phrase not in skipped]
        result: dict[str, list[str]] = {}
        for index, phrase in enumerate(todo, start=1):
            if self._cancelled.is_set():
                break
            params: dict[str, Any] = {
                "query": phrase,
                "engine": engine_name,
            }
            if self.user:
                params["user"] = self.user
            if self.key:
                params["key"] = self.key
            if region not in (None, ""):
                params["lr"] = region
            if domain:
                params["domain"] = domain
            if language:
                params["lang"] = language
            if device:
                params["device"] = device
            xml = self.transport.get(self._endpoint("serp"), params)
            result[phrase] = _parse_serp(xml, max(1, int(top_n)))
            if progress is not None:
                progress(index, len(todo), phrase)
        return result

    def collect_wordstat(
        self,
        phrases: Iterable[str],
        *,
        region: str | int | None = None,
        pages: int = 1,
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, int]:
        """Return ``{phrase: frequency}`` from Wordstat."""
        selected = list(
            dict.fromkeys(
                str(phrase).strip() for phrase in phrases if str(phrase).strip()
            )
        )
        skipped = skip or set()
        todo = [phrase for phrase in selected if phrase not in skipped]
        result: dict[str, int] = {}
        for index, phrase in enumerate(todo, start=1):
            if self._cancelled.is_set():
                break
            params: dict[str, Any] = {
                "query": phrase,
                "pages": max(1, int(pages)),
            }
            if self.user:
                params["user"] = self.user
            if self.key:
                params["key"] = self.key
            if region not in (None, ""):
                params["lr"] = region
            xml = self.transport.get(self._endpoint("wordstat"), params)
            result.update(_parse_wordstat(xml))
            if progress is not None:
                progress(index, len(todo), phrase)
        return result

    def collect_suggestions(
        self,
        seed: str,
        engine: str = "google",
        *,
        region: str | int | None = None,
        language: str | None = None,
        variants: Sequence[str] = ("",),
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> list[str]:
        """Return suggestions for ``seed`` plus the requested suffix variants.

        ``variants`` mirrors the vendor's alphabet/space enumeration: each
        entry is appended to the seed (``""`` means the seed itself).
        """
        engine_name = str(engine).strip().lower()
        if engine_name not in ("google", "yandex"):
            raise CollectError(f"unknown search engine {engine!r}")
        suffixes = list(dict.fromkeys(str(item) for item in variants)) or [""]
        skipped = skip or set()
        todo = [
            (suffix, f"{seed}{suffix}")
            for suffix in suffixes
            if f"{seed}{suffix}" not in skipped
        ]
        result: list[str] = []
        seen: set[str] = set()
        for index, (suffix, query) in enumerate(todo, start=1):
            if self._cancelled.is_set():
                break
            params: dict[str, Any] = {
                "query": query,
                "engine": engine_name,
            }
            if suffix:
                params["suffix"] = suffix
            if self.user:
                params["user"] = self.user
            if self.key:
                params["key"] = self.key
            if region not in (None, ""):
                params["lr"] = region
            if language:
                params["lang"] = language
            xml = self.transport.get(self._endpoint("suggest"), params)
            for item in _parse_suggestions(xml):
                if item not in seen:
                    seen.add(item)
                    result.append(item)
            if progress is not None:
                progress(index, len(todo), query)
        return result

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _endpoint(self, kind: str) -> str:
        if self.base_url:
            return self.base_url
        return _DEFAULT_ENDPOINTS[kind]
