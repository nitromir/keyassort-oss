"""Network collection through XMLRiver endpoints.

The vendor collects SERP data, Wordstat frequencies, search suggestions and
similar questions through XMLRiver.  The exact request URL is account-specific
(the XMLRiver dashboard prints it with ``user``/``key`` already in the query),
so the caller passes that URL.  This module keeps the transport replaceable:
tests use recorded fixtures, production uses :class:`UrllibTransport`.

Protocol sources (fetched 2026-12-02, see ``docs/behavior/collection.md``):

* Google SERP ``/search/xml``, Yandex SERP ``/search_yandex/xml``;
  ``groupby`` is ignored since 2025-09 and always returns 10 documents, so a
  TOP N collection is ``ceil(N/10)`` requests with the ``page`` parameter
  (Google pages start at 1, Yandex at 0).
* Wordstat ``/wordstat/json`` (``pagetype=words``, ``regions``, ``device``,
  ``page`` starting at 1); the response carries the left column
  (``includingPhrases``) and the right column (``phrasesAssociations``).
* Suggestions are ``POST`` requests to the search endpoint with
  ``setab=tips`` and a JSON body ``{"phrases": [...]}``; the answer is JSON
  ``{"phrases": [...]}``.
* Related questions are requested with ``setab=rq&count=N`` and returned as
  ``<relatedQuestions><item><question>``.
* Balance is ``/api/get_balance/`` and returns a plain text number.
* Delayed Yandex Search API is ``/yandex/xml``: ``delayed=1`` returns
  ``{"id": ...}`` and ``?req_id=...`` returns base64 XML in
  ``response.rawData``; polling must be at least 10 seconds apart.

Response parsing is namespace-agnostic.  ``stop()`` cancels between phrases,
``skip`` lets a resumed run avoid already collected phrases, and a ``captcha``
element raises :class:`CollectError`.

Proxy pool
----------
The vendor keeps proxies in the global ``SettingsDB.ProxyList`` table and
passes one ``Proxy in_proxy`` into every parser request
(``decompiled.cs`` 77248, 77581, 79807); ``GetProxyGoogle``/``GetProxyYandex``
(33425/33437) pick it from the pool, and ``DataCollectionSettings.ProxyIdFor*``
defaults to ``-1`` (automatic).  Our transport therefore rotates the working
pool round-robin per request attempt.  The pool is used only when
``prUseProxy`` is on (or the caller explicitly enables it); an empty pool
means direct requests.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from . import crypto, db, settingsdb
from .db import KapError, transaction
from .serp import SerpRepository

__all__ = [
    "CollectError",
    "CollectionSettings",
    "CollectionWriter",
    "DEFAULT_FREQUENCY_COLUMNS",
    "UrllibTransport",
    "XmlRiverCollector",
    "suggestion_variants",
]

#: XMLRiver returns ten documents per SERP page regardless of ``groupby``.
DOCS_PER_PAGE = 10

_DEFAULT_ENDPOINTS = {
    "google": "https://xmlriver.com/search/xml",
    "yandex": "https://xmlriver.com/search_yandex/xml",
    "wordstat": "https://xmlriver.com/wordstat/json",
    "balance": "https://xmlriver.com/api/get_balance/",
    "delayed": "https://xmlriver.com/yandex/xml",
}
_KNOWN_SEARCH_PATHS = {"/search/xml", "/search_yandex/xml"}

#: Wordstat frequency kinds from the vendor manual ("Частоты WS").
DEFAULT_FREQUENCY_COLUMNS: dict[str, str] = {
    "base": "P_N1",
    "phrase": "P_N2",
    "exact": "P_N3",
    "refined": "P_N4",
}
_FREQUENCY_QUERY = {
    "base": "{phrase}",
    "phrase": '"{phrase}"',
    "exact": '!"{phrase}"',
}

_CYRILLIC = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
_LATIN = "abcdefghijklmnopqrstuvwxyz"
_DIGITS = "0123456789"
_COLUMN_PREFIX = {"left": "includingPhrases", "right": "phrasesAssociations"}
_RETRYABLE_CODES = {110, 111, 115, 201, 202, 203, 500}


class CollectError(KapError):
    """Network, authentication, captcha or response-format failure."""

    def __init__(
        self, message: str, *, code: int | None = None, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class Transport(Protocol):
    """Minimal HTTP transport used by :class:`XmlRiverCollector`."""

    def get(self, url: str, params: dict[str, Any]) -> str: ...


class UrllibTransport:
    """Standard-library HTTP transport with optional proxy pool and retries.

    ``proxies`` is rotated round-robin once per request attempt, mirroring
    the vendor's per-request ``Proxy in_proxy`` argument.  Openers are built
    lazily and cached per proxy URL.  ``proxy`` keeps the single-proxy legacy
    behavior and is treated as a one-element pool.
    """

    def __init__(
        self,
        *,
        proxy: str | None = None,
        proxies: Sequence[str] | None = None,
        timeout: float = 30.0,
        retries: int = 2,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.proxy = proxy
        pool = [str(item).strip() for item in (proxies or ()) if str(item).strip()]
        if not pool and proxy and str(proxy).strip():
            pool = [str(proxy).strip()]
        self.proxies = pool
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.headers = {
            "User-Agent": "keyassort-oss/1.0 (+https://github.com/nitromir/keyassort-oss)",
            **(headers or {}),
        }
        self._lock = threading.Lock()
        self._cursor = 0
        self._openers: dict[str | None, Any] = {}

    def _next_proxy(self) -> str | None:
        """Return the next pool entry, ``None`` when the pool is empty."""
        if not self.proxies:
            return None
        with self._lock:
            value = self.proxies[self._cursor % len(self.proxies)]
            self._cursor += 1
        return value

    def _opener(self, proxy: str | None) -> Any:
        with self._lock:
            opener = self._openers.get(proxy)
            if opener is None:
                handlers: list[Any] = []
                if proxy:
                    handlers.append(
                        urllib.request.ProxyHandler({"http": proxy, "https": proxy})
                    )
                opener = urllib.request.build_opener(*handlers)
                self._openers[proxy] = opener
        return opener

    def _full_url(self, url: str, params: Mapping[str, Any]) -> str:
        existing = {
            key for key, _ in urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)
        }
        clean = {key: value for key, value in params.items() if key not in existing}
        separator = "&" if "?" in url else "?"
        return url + separator + urllib.parse.urlencode(clean)

    def _request(
        self,
        url: str,
        params: Mapping[str, Any],
        *,
        data: bytes | None = None,
        content_type: str | None = None,
    ) -> str:
        full = self._full_url(url, params)
        headers = dict(self.headers)
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(full, data=data, headers=headers)
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            # Each attempt takes the next pool entry: the vendor passes one
            # Proxy per request (decompiled.cs 77248/77581/79807).
            opener = self._opener(self._next_proxy())
            try:
                with opener.open(request, timeout=self.timeout) as response:
                    raw = response.read()
                return raw.decode("utf-8", errors="replace")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt >= self.retries:
                    break
        raise CollectError(f"request failed: {full}: {last_error}") from last_error

    def get(self, url: str, params: dict[str, Any]) -> str:
        return self._request(url, params)

    def post(self, url: str, params: dict[str, Any], body: str) -> str:
        return self._request(
            url,
            params,
            data=body.encode("utf-8"),
            content_type="application/json; charset=utf-8",
        )


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _text(elem: ET.Element) -> str:
    return (elem.text or "").strip()


def _loads(payload: str) -> Any:
    try:
        return json.loads(payload)
    except (TypeError, ValueError) as exc:
        raise CollectError(f"invalid JSON response: {exc}") from exc


def _to_int(value: Any) -> int | None:
    digits = re.sub(r"[^\d]", "", str(value or ""))
    return int(digits) if digits else None


def _root(xml: str, kind: str) -> ET.Element:
    try:
        return ET.fromstring(xml)
    except ET.ParseError as exc:
        raise CollectError(f"invalid {kind} XML: {exc}") from exc


def _check_captcha(root: ET.Element) -> None:
    if any(_local(elem.tag) == "captcha" for elem in root.iter()):
        raise CollectError("captcha required", retryable=True)


def _check_error(root: ET.Element) -> int:
    """Return the XMLRiver error code, 0 when absent."""
    for elem in root.iter():
        if _local(elem.tag) != "error":
            continue
        raw = elem.get("code") or ""
        try:
            code = int(raw)
        except ValueError:
            code = 0
        if code == 0:
            continue
        message = _text(elem) or f"XMLRiver error {code}"
        if code == 15:  # no results is not a failure
            return 15
        raise CollectError(
            f"XMLRiver error {code}: {message}",
            code=code,
            retryable=code in _RETRYABLE_CODES,
        )
    return 0


def _parse_serp(xml: str, limit: int) -> list[str]:
    """Return document URLs in SERP order.

    Only ``<doc><url>`` is a position; sitelink URLs are nested under
    ``<sitelink>`` and must not shift the positions.
    """
    root = _root(xml, "SERP")
    _check_captcha(root)
    if _check_error(root) == 15:
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for doc in root.iter():
        if _local(doc.tag) != "doc":
            continue
        url = ""
        for child in list(doc):
            if _local(child.tag) == "url":
                url = _text(child)
                break
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
        if len(urls) >= limit:
            break
    return urls


def _parse_wordstat_payload(
    payload: str, column: str = "left"
) -> tuple[list[tuple[str, int]], bool]:
    """Return ``([(phrase, frequency)], has_next_page)`` for one Wordstat page.

    Two response schemas exist:

    * legacy/``/wordstat/json``: ``content.includingPhrases.items`` with
      ``number``/``phrase`` and an explicit ``hasNextPage``;
    * current ``/wordstat/new/json``: top-level ``popular`` (left column) and
      ``associations`` (right column) with ``value``/``text`` and no paging
      flag.  For that schema the next page is requested while a page returns a
      full 50-phrase chunk (the Wordstat page size in the manual).
    """
    container_name = _COLUMN_PREFIX.get(column, "includingPhrases")
    text = payload.lstrip()
    if text.startswith("{"):
        data = _loads(payload)
        if not isinstance(data, dict):
            raise CollectError("unexpected Wordstat JSON")
        if "popular" in data or "associations" in data:
            key = "popular" if column == "left" else "associations"
            items = data.get(key) or []
            rows: list[tuple[str, int]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                phrase = str(item.get("text") or "").strip()
                frequency = _to_int(item.get("value"))
                if phrase and frequency is not None:
                    rows.append((phrase, frequency))
            return rows, len(rows) >= 50
        content = data.get("content")
        if isinstance(content, list):
            content = content[0] if content else {}
        if not isinstance(content, dict):
            content = data
        container = content.get(container_name) or {}
        items = container.get("items") if isinstance(container, dict) else []
        rows = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            phrase = str(item.get("phrase") or "").strip()
            frequency = _to_int(item.get("number"))
            if phrase and frequency is not None:
                rows.append((phrase, frequency))
        has_next = str(content.get("hasNextPage") or "").strip().lower() == "yes"
        return rows, has_next

    root = _root(payload, "Wordstat")
    _check_captcha(root)
    _check_error(root)
    scoped = [
        elem for elem in root.iter() if _local(elem.tag) == container_name.lower()
    ]
    rows = []
    for scope in scoped or [root]:
        for elem in scope.iter():
            if _local(elem.tag) not in ("word", "phrase", "keyword"):
                continue
            phrase = _text(elem)
            raw = elem.get("count") or elem.get("frequency") or elem.get("value")
            frequency = _to_int(raw)
            if phrase and frequency is not None:
                rows.append((phrase, frequency))
    return rows, False


def _parse_suggestions_payload(payload: str) -> list[str]:
    text = payload.lstrip()
    if text.startswith("{"):
        data = _loads(payload)
        items = data.get("phrases") if isinstance(data, dict) else None
        if items is None and isinstance(data, dict):
            content = data.get("content")
            if isinstance(content, dict):
                items = content.get("phrases")
        return [str(item).strip() for item in items or [] if str(item).strip()]

    root = _root(payload, "suggestion")
    _check_captcha(root)
    result: list[str] = []
    for elem in root.iter():
        if _local(elem.tag) not in ("item", "suggest", "phrase", "query"):
            continue
        value = _text(elem)
        if value:
            result.append(value)
    return result


def _parse_questions(xml: str) -> list[str]:
    """Parse ``Другие также ищут`` (Google) / ``Люди ищут`` (Yandex)."""
    root = _root(xml, "question")
    _check_captcha(root)
    if _check_error(root) == 15:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for elem in root.iter():
        name = _local(elem.tag)
        value = ""
        if name in ("question", "query"):
            value = _text(elem)
            if not value:
                for child in list(elem):
                    if _local(child.tag) == "title":
                        value = _text(child)
                        break
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _parse_balance(payload: str) -> float:
    match = re.search(r"-?\d+(?:[.,]\d+)?", payload.replace("\xa0", " "))
    if match is None:
        raise CollectError(f"unexpected balance response: {payload.strip()[:120]}")
    return float(match.group(0).replace(",", "."))


def suggestion_variants(
    seed: str,
    *,
    space: bool = False,
    cyrillic: bool = False,
    latin: bool = False,
    digits: bool = False,
    in_start: bool = False,
) -> list[str]:
    """Brute-force suggestion queries for the vendor's enumeration options.

    ``space`` mirrors ``Перебор с пробелом в конце``; ``in_start`` mirrors the
    ``в начале`` option.  With no alphabet selected the seed itself is the only
    query.
    """
    alphabet = ""
    if cyrillic:
        alphabet += _CYRILLIC
    if latin:
        alphabet += _LATIN
    if digits:
        alphabet += _DIGITS
    if not alphabet:
        return [seed]
    separator = " " if space else ""
    result = []
    for char in alphabet:
        if in_start:
            result.append(f"{char}{separator}{seed}")
        else:
            result.append(f"{seed}{separator}{char}")
    return result


def _stopped(text: str, stop_words: Iterable[str]) -> bool:
    folded = text.casefold()
    return any(word.casefold() in folded for word in stop_words if word)


def _in_range(value: int, low: int | None, high: int | None) -> bool:
    if low is not None and value < int(low):
        return False
    if high is not None and value > int(high):
        return False
    return True


class XmlRiverCollector:
    """Collect SERP, Wordstat, suggestion and question data through XMLRiver.

    Args:
        base_url: Account URL copied from XMLRiver.  It may already contain
            ``user``/``key`` query parameters; those are not duplicated.
        user: XMLRiver user id when the base URL does not include it.
        key: XMLRiver API key when the base URL does not include it.
        transport: Replaceable HTTP transport (tests use a recorded fixture).
        proxy: Proxy URL for the default transport (single proxy).
        proxies: Proxy pool to rotate round-robin.  Overrides ``proxy``.
        settings_db: Path to ``SettingsDB.db`` used when no explicit pool is
            given; defaults to :data:`DEFAULT_SETTINGS_DB`.
        use_proxy: Force the pool on/off.  ``None`` follows the vendor
            ``prUseProxy`` switch.
        timeout: Per-request timeout in seconds.
        retries: Retries for transport errors.
        poll_interval: Delay between delayed-mode polls; XMLRiver requires at
            least 10 seconds.
        max_polls: Delayed-mode poll attempts before giving up.
        sleep: Injectable sleep used by delayed mode.
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        user: str | None = None,
        key: str | None = None,
        transport: Transport | None = None,
        proxy: str | None = None,
        proxies: Sequence[str] | None = None,
        settings_db: str | Path | None = None,
        use_proxy: bool | None = None,
        timeout: float = 30.0,
        retries: int = 2,
        poll_interval: float = 10.0,
        max_polls: int = 30,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = (base_url or "").strip()
        self.user = (user or "").strip()
        self.key = (key or "").strip()
        self.proxies = tuple(
            self._resolve_proxies(proxy, proxies, settings_db, use_proxy)
        )
        self.transport = transport or UrllibTransport(
            proxy=proxy if not self.proxies else None,
            proxies=list(self.proxies),
            timeout=timeout,
            retries=retries,
        )
        self.poll_interval = float(poll_interval)
        self.max_polls = max(1, int(max_polls))
        self._sleep = sleep
        self._cancelled = threading.Event()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_proxies(
        proxy: str | None,
        proxies: Sequence[str] | None,
        settings_db: str | Path | None,
        use_proxy: bool | None,
    ) -> list[str]:
        """Pick the proxy pool with explicit args winning over ``SettingsDB``."""
        if proxies is not None:
            return [str(item).strip() for item in proxies if str(item).strip()]
        if proxy and str(proxy).strip():
            return [str(proxy).strip()]
        if use_proxy is False:
            return []
        path = Path(settings_db) if settings_db is not None else DEFAULT_SETTINGS_DB
        if use_proxy is None and not settingsdb.proxy_enabled(path):
            return []
        return settingsdb.collection_proxies(path)

    def stop(self) -> None:
        """Cancel the current collection loop between phrases."""
        self._cancelled.set()

    def reset(self) -> None:
        """Clear a previous :meth:`stop`."""
        self._cancelled.clear()

    def balance(self) -> float:
        """Return the XMLRiver account balance in rubles (COL-13)."""
        payload = self.transport.get(self._endpoint("balance"), self._auth())
        return _parse_balance(payload)

    def collect_serp(
        self,
        phrases: Iterable[str],
        engine: str = "google",
        top_n: int = 10,
        *,
        region: str | int | None = None,
        domain: str | None = None,
        language: str | None = None,
        country: str | int | None = None,
        device: str | None = None,
        pages: int | None = None,
        delayed: bool = False,
        threads: int = 1,
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        errors: list[tuple[str, Exception]] | None = None,
        delay: float = 0.0,
    ) -> dict[str, list[str]]:
        """Return ``{phrase: [url, ...]}`` for the requested engine.

        TOP N is collected page by page: XMLRiver has returned 10 documents per
        page since 2025-09 regardless of ``groupby``, so TOP 20 costs two
        requests per phrase.  Google pages are numbered from 1, Yandex from 0.

        Args:
            phrases: Queries to collect.
            engine: ``"google"`` or ``"yandex"``.
            top_n: Number of positions to keep.
            region: Google ``loc`` id or Yandex ``lr`` region id.
            domain: Google domain (``google.ru``) or Yandex domain (``ru``).
            language: Google ``lr`` language code or Yandex ``lang``.
            country: Google ``country`` id.
            device: ``desktop``/``mobile``/``tablet`` when supported.
            pages: Override the computed page count.
            delayed: Use the Yandex Search API delayed mode (Yandex only).
            threads: Concurrent requests; 1 keeps the original sequential loop.
            skip: Phrases already collected by a previous run.
            progress: Called as ``(done, total, phrase)`` after each phrase.
            errors: Optional sink for per-phrase failures; when given, one
                failing phrase no longer aborts the whole run.
            delay: Pause in seconds between phrases (oracle ``DelayTrys``).
        """
        engine_name = self._engine(engine)
        wanted = max(1, int(top_n))
        page_count = (
            max(1, int(pages))
            if pages is not None
            else (wanted + DOCS_PER_PAGE - 1) // DOCS_PER_PAGE
        )
        selected = self._dedupe(phrases)
        skipped = skip or set()
        todo = [phrase for phrase in selected if phrase not in skipped]

        def worker(phrase: str) -> list[str]:
            if delay and delay > 0:
                # Оракул DelayTrys: пауза между запросами к поисковику.
                time.sleep(float(delay))
            urls: list[str] = []
            for index in range(page_count):
                if self._cancelled.is_set():
                    break
                params = self._serp_params(
                    phrase,
                    engine_name,
                    region=region,
                    domain=domain,
                    language=language,
                    country=country,
                    device=device,
                )
                params["page"] = index + (1 if engine_name == "google" else 0)
                xml = self._fetch_serp(engine_name, params, delayed=delayed)
                page_urls = _parse_serp(xml, wanted - len(urls))
                urls.extend(page_urls)
                if len(urls) >= wanted or not page_urls:
                    break
            return urls[:wanted]

        return dict(self._run(todo, worker, threads, progress, errors))

    def collect_wordstat(
        self, phrases: Iterable[str], *args: Any, **kwargs: Any
    ) -> dict[str, int]:
        """Return ``{phrase: frequency}`` from Wordstat.

        See :meth:`collect_wordstat_with_edges` for the options.
        """
        return self.collect_wordstat_with_edges(phrases, *args, **kwargs)[0]

    def collect_wordstat_with_edges(
        self,
        phrases: Iterable[str],
        *,
        region: str | int | None = None,
        pages: int = 1,
        depth: int = 0,
        column: str = "left",
        device: str | None = None,
        freq_min: int | None = None,
        freq_max: int | None = None,
        stop_words: Iterable[str] = (),
        threads: int = 1,
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[dict[str, int], dict[str, list[str]]]:
        """Return ``({phrase: frequency}, {seed: [refinement, ...]})``.

        Depth 0 collects ``pages`` pages for each seed.  Depth 1 first collects
        all refinements of the seed and then ``pages`` pages for every
        refinement (the manual's 40 pages x 50 phrases example).  ``freq_min``
        and ``freq_max`` drop refinements outside the requested range; the
        explicitly requested seeds are always kept.  ``column`` selects the
        left (``includingPhrases``/``popular``) or right
        (``phrasesAssociations``/``associations``) Wordstat column.  The second
        mapping is the seed -> refinement tree used for ``PhrasesWordstat``
        (COL-17).
        """
        column_name = str(column).strip().lower()
        if column_name not in _COLUMN_PREFIX:
            raise CollectError(f"unknown Wordstat column {column!r}")
        seeds = self._dedupe(phrases)
        skipped = skip or set()
        todo = [phrase for phrase in seeds if phrase not in skipped]
        stops = [word for word in stop_words if word]
        result: dict[str, int] = {}
        edges: dict[str, list[str]] = {}
        seen = set(todo)
        frontier = todo
        for _level in range(max(0, int(depth)) + 1):
            if not frontier or self._cancelled.is_set():
                break

            def worker(phrase: str) -> list[tuple[str, int]]:
                rows: list[tuple[str, int]] = []
                seen_rows: set[str] = set()
                for page in range(1, max(1, int(pages)) + 1):
                    if self._cancelled.is_set():
                        break
                    params = self._wordstat_params(
                        phrase, region=region, device=device, page=page
                    )
                    payload = self.transport.get(self._endpoint("wordstat"), params)
                    page_rows, has_next = _parse_wordstat_payload(
                        payload, column_name
                    )
                    fresh = [
                        item for item in page_rows if item[0] not in seen_rows
                    ]
                    rows.extend(fresh)
                    seen_rows.update(item[0] for item in fresh)
                    # The current endpoint has no hasNextPage flag and may
                    # repeat the same page; stop when a page adds nothing.
                    if not fresh or not has_next:
                        break
                return rows

            collected = self._run(frontier, worker, threads, progress)
            next_frontier: list[str] = []
            for seed, rows in collected:
                children: list[str] = []
                for phrase, frequency in rows:
                    if phrase != seed:
                        if _stopped(phrase, stops):
                            continue
                        if not _in_range(frequency, freq_min, freq_max):
                            continue
                        children.append(phrase)
                    result.setdefault(phrase, frequency)
                    if phrase not in seen:
                        seen.add(phrase)
                        next_frontier.append(phrase)
                if children:
                    edges[seed] = list(dict.fromkeys(children))
            frontier = next_frontier
        return result, edges

    def collect_wordstat_frequencies(
        self,
        phrases: Iterable[str],
        *,
        kinds: Sequence[str] = ("base",),
        region: str | int | None = None,
        device: str | None = None,
        freq_min: int | None = None,
        freq_max: int | None = None,
        stop_words: Iterable[str] = (),
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, dict[str, int]]:
        """Collect several Wordstat frequency kinds for the same phrases.

        ``base`` is the plain query, ``phrase`` the quoted (фразовая) query and
        ``exact`` the ``!``-quoted (точная) query; ``refined`` is filled by the
        caller from :meth:`collect_wordstat` with ``depth`` > 0.  Each kind is
        a separate paid request.
        """
        wanted = [kind for kind in kinds if kind in _FREQUENCY_QUERY]
        selected = self._dedupe(phrases)
        skipped = skip or set()
        todo = [phrase for phrase in selected if phrase not in skipped]
        result: dict[str, dict[str, int]] = {phrase: {} for phrase in todo}
        for kind in wanted:
            for phrase, rows in self._run(
                todo,
                lambda text, kind=kind: self._wordstat_single(
                    _FREQUENCY_QUERY[kind].format(phrase=text),
                    region=region,
                    device=device,
                ),
                threads=1,
                progress=progress,
            ):
                for found, frequency in rows:
                    if _stopped(found, stop_words):
                        continue
                    if not _in_range(frequency, freq_min, freq_max):
                        continue
                    result[phrase].setdefault(kind, frequency)
        return result

    def collect_suggestions(
        self,
        seed: str,
        engine: str = "google",
        *,
        region: str | int | None = None,
        language: str | None = None,
        domain: str | None = None,
        country: str | int | None = None,
        device: str | None = None,
        variants: Sequence[str] = ("",),
        brute_force: bool = False,
        space: bool = False,
        in_start: bool = False,
        cyrillic: bool = False,
        latin: bool = False,
        digits: bool = False,
        cyrillic_only: bool = False,
        stop_words: Iterable[str] = (),
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> list[str]:
        """Return suggestions for ``seed`` and the requested query variants.

        ``variants`` are suffixes appended to the seed (legacy shape).  With
        ``brute_force`` the vendor's enumeration is generated from
        :func:`suggestion_variants` (trailing space, start of query, Cyrillic /
        Latin / digits alphabets).  ``cyrillic_only`` keeps only suggestions
        that contain a Cyrillic character.
        """
        engine_name = self._engine(engine)
        suffixes = list(dict.fromkeys(str(item) for item in variants)) or [""]
        queries = [f"{seed}{suffix}" for suffix in suffixes]
        if brute_force:
            queries.extend(
                suggestion_variants(
                    seed,
                    space=space,
                    cyrillic=cyrillic,
                    latin=latin,
                    digits=digits,
                    in_start=in_start,
                )
            )
        queries = list(dict.fromkeys(queries))
        skipped = skip or set()
        todo = [query for query in queries if query not in skipped]
        stops = [word for word in stop_words if word]

        def worker(query: str) -> list[str]:
            params = self._suggest_params(
                query,
                engine_name,
                region=region,
                language=language,
                domain=domain,
                country=country,
                device=device,
            )
            payload = self._post(self._endpoint("serp", engine_name), params, query)
            return _parse_suggestions_payload(payload)

        result: list[str] = []
        seen: set[str] = set()
        for _query, items in self._run(todo, worker, 1, progress):
            for item in items:
                if item in seen:
                    continue
                if cyrillic_only and not re.search(r"[а-яё]", item, re.IGNORECASE):
                    continue
                if _stopped(item, stops):
                    continue
                seen.add(item)
                result.append(item)
        return result

    def collect_questions(
        self,
        phrases: Iterable[str],
        engine: str = "google",
        *,
        region: str | int | None = None,
        language: str | None = None,
        domain: str | None = None,
        country: str | int | None = None,
        count: int = 20,
        stop_words: Iterable[str] = (),
        skip: set[str] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, list[str]]:
        """Collect ``Другие также ищут`` / ``Люди ищут`` questions (COL-05)."""
        engine_name = self._engine(engine)
        selected = self._dedupe(phrases)
        skipped = skip or set()
        todo = [phrase for phrase in selected if phrase not in skipped]
        limit = min(max(1, int(count)), 50)
        stops = [word for word in stop_words if word]

        def worker(phrase: str) -> list[str]:
            params = self._serp_params(
                phrase,
                engine_name,
                region=region,
                domain=domain,
                language=language,
                country=country,
                device=None,
            )
            params["setab"] = "rq"
            params["count"] = limit
            payload = self.transport.get(self._endpoint("serp", engine_name), params)
            return [item for item in _parse_questions(payload) if not _stopped(item, stops)]

        return dict(self._run(todo, worker, 1, progress))

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @staticmethod
    def _engine(engine: str) -> str:
        name = str(engine).strip().lower()
        if name not in ("google", "yandex"):
            raise CollectError(f"unknown search engine {engine!r}")
        return name

    @staticmethod
    def _dedupe(phrases: Iterable[str]) -> list[str]:
        return list(
            dict.fromkeys(
                str(phrase).strip() for phrase in phrases if str(phrase).strip()
            )
        )

    def _auth(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.user:
            params["user"] = self.user
        if self.key:
            params["key"] = self.key
        return params

    def _serp_params(
        self,
        phrase: str,
        engine: str,
        *,
        region: str | int | None,
        domain: str | None,
        language: str | None,
        country: str | int | None,
        device: str | None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"query": phrase, **self._auth()}
        if region not in (None, ""):
            params["loc" if engine == "google" else "lr"] = region
        if domain:
            params["domain"] = domain
        if language:
            params["lr" if engine == "google" else "lang"] = language
        if country not in (None, "") and engine == "google":
            params["country"] = country
        if device:
            params["device"] = device
        return params

    def _suggest_params(
        self,
        query: str,
        engine: str,
        *,
        region: str | int | None,
        language: str | None,
        domain: str | None,
        country: str | int | None,
        device: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"query": query, "setab": "tips", **self._auth()}
        if region not in (None, ""):
            params["loc" if engine == "google" else "lr"] = region
        if language:
            params["lr" if engine == "google" else "lang"] = language
        if country not in (None, "") and engine == "google":
            params["country"] = country
        if device:
            params["device"] = device
        if domain:
            params["domain"] = domain
        return params

    def _wordstat_params(
        self,
        phrase: str,
        *,
        region: str | int | None,
        device: str | None,
        page: int,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "query": phrase,
            "page": max(1, int(page)),
            "pagetype": "words",
            **self._auth(),
        }
        if region not in (None, ""):
            params["regions"] = region
        if device and str(device).lower() != "all":
            params["device"] = device
        return params

    def _wordstat_single(
        self,
        phrase: str,
        *,
        region: str | int | None,
        device: str | None,
    ) -> list[tuple[str, int]]:
        params = self._wordstat_params(
            phrase, region=region, device=device, page=1
        )
        payload = self.transport.get(self._endpoint("wordstat"), params)
        rows = _parse_wordstat_payload(payload, "left")[0]
        # Wordstat answers with the requested phrase first; quoted and exact
        # variants are normalised to the plain phrase in the response.
        return rows[:1]

    def _fetch_serp(self, engine: str, params: dict[str, Any], *, delayed: bool) -> str:
        if not delayed:
            return self.transport.get(self._endpoint("serp", engine), params)
        if engine != "yandex":
            raise CollectError("delayed mode is only supported for Yandex")
        endpoint = self._endpoint("serp", engine, delayed=True)
        submit = self.transport.get(endpoint, {**params, "delayed": "1"})
        submitted = _loads(submit)
        request_id = submitted.get("id") if isinstance(submitted, dict) else None
        if not request_id:
            raise CollectError(f"delayed request returned no id: {submit[:120]}")
        for _attempt in range(self.max_polls):
            self._sleep(self.poll_interval)
            payload = _loads(self.transport.get(endpoint, {"req_id": request_id}))
            code = int(payload.get("code") or 0)
            if code == 203:  # polled too early
                continue
            if code:
                raise CollectError(
                    f"XMLRiver error {code}: {payload.get('error', '')}",
                    code=code,
                    retryable=code in _RETRYABLE_CODES,
                )
            if payload.get("done"):
                raw = (payload.get("response") or {}).get("rawData") or ""
                try:
                    return base64.b64decode(raw).decode("utf-8", errors="replace")
                except (ValueError, TypeError) as exc:
                    raise CollectError(f"invalid delayed payload: {exc}") from exc
        raise CollectError("delayed Yandex response timed out", retryable=True)

    def _post(self, url: str, params: dict[str, Any], phrase: str) -> str:
        body = json.dumps({"phrases": [phrase]}, ensure_ascii=False)
        post = getattr(self.transport, "post", None)
        if callable(post):
            return post(url, params, body)
        # Recorded/fake transports without POST: the query is already in params.
        return self.transport.get(url, params)

    def _run(
        self,
        todo: Sequence[str],
        worker: Callable[[str], Any],
        threads: int,
        progress: Callable[[int, int, str], None] | None,
        errors: list[tuple[str, Exception]] | None = None,
    ) -> list[tuple[str, Any]]:
        """Run ``worker`` over ``todo``.

        When ``errors`` is provided, a failing phrase is recorded there and the
        run continues (the oracle counts errors instead of aborting the whole
        collection).  Without it exceptions propagate as before.
        """
        results: dict[str, Any] = {}

        def handle(phrase: str) -> None:
            try:
                results[phrase] = worker(phrase)
            except Exception as exc:  # noqa: BLE001 - режим счётчика ошибок
                if errors is None:
                    raise
                errors.append((phrase, exc))

        if threads <= 1:
            for index, phrase in enumerate(todo, start=1):
                if self._cancelled.is_set():
                    break
                handle(phrase)
                if progress is not None:
                    progress(index, len(todo), phrase)
            return [(phrase, results[phrase]) for phrase in todo if phrase in results]

        workers = max(1, int(threads))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, len(todo), workers * 4):
                if self._cancelled.is_set():
                    break
                chunk = todo[start : start + workers * 4]
                futures = {pool.submit(worker, phrase): phrase for phrase in chunk}
                for future in as_completed(futures):
                    phrase = futures[future]
                    if errors is None:
                        results[phrase] = future.result()
                    else:
                        try:
                            results[phrase] = future.result()
                        except Exception as exc:  # noqa: BLE001
                            errors.append((phrase, exc))
                    if progress is not None:
                        progress(len(results), len(todo), phrase)
        return [(phrase, results[phrase]) for phrase in todo if phrase in results]

    def _endpoint(self, kind: str, engine: str | None = None, *, delayed: bool = False) -> str:
        if kind == "balance":
            return self._derive(_DEFAULT_ENDPOINTS["balance"])
        if kind == "wordstat":
            if self.base_url and "wordstat" in urllib.parse.urlsplit(self.base_url).path:
                return self.base_url
            return self._derive(_DEFAULT_ENDPOINTS["wordstat"])
        if kind == "delayed":
            return self._derive(_DEFAULT_ENDPOINTS["delayed"])
        name = engine or "google"
        if delayed:
            return self._derive(_DEFAULT_ENDPOINTS["delayed"])
        default = _DEFAULT_ENDPOINTS.get(name, _DEFAULT_ENDPOINTS["google"])
        if not self.base_url:
            return default
        parts = urllib.parse.urlsplit(self.base_url)
        if parts.path in _KNOWN_SEARCH_PATHS:
            return urllib.parse.urlunsplit(
                (parts.scheme, parts.netloc, urllib.parse.urlsplit(default).path,
                 parts.query, "")
            )
        return self.base_url

    def _derive(self, default: str) -> str:
        if not self.base_url:
            return default
        parts = urllib.parse.urlsplit(self.base_url)
        target = urllib.parse.urlsplit(default)
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, target.path, parts.query, "")
        )


#: Global KeyAssort settings database.  The vendor keeps the collector
#: credentials and Wordstat defaults here, not in the project file.
DEFAULT_SETTINGS_DB = Path(
    os.environ.get(
        "KEYASSORT_SETTINGS_DB",
        Path.home() / "AppData/Local/KeyAssort/Settings/SettingsDB.db",
    )
)

_SETTING_PROPERTIES: dict[str, tuple[str, type]] = {
    "CntTOP": ("top", int),
    "GoogleXMLDomen": ("google_domain", str),
    "GoogleXMLCountry": ("google_country", str),
    "GoogleXMLLang": ("google_lang", str),
    "GoogleXMLUULE": ("google_uule", str),
    "ydxRegion": ("yandex_region", str),
    "ydxRegionRiver": ("yandex_region_river", str),
    "WRegionRiver": ("wordstat_region", str),
    "WDevice": ("wordstat_device", str),
}


def _top_value(value: str) -> int:
    match = re.search(r"\d+", value or "")
    if match is None:
        raise ValueError(value)
    return int(match.group(0))


def _device_value(value: Any) -> str:
    names = {0: "desktop", 1: "tablet", 2: "mobile"}
    text = str(value).strip()
    if text.isdigit():
        return names.get(int(text), "desktop")
    return text or "desktop"


def _bool_value(value: Any) -> bool:
    return str(value).strip().lower() not in ("", "0", "false", "no", "off")


#: ``SettingsDB.Params`` keys written by the original settings dialog.
_SETTING_DB: dict[str, tuple[str, Callable[[str], Any]]] = {
    "GoogleXMLUrl": ("google_url", str),
    "ydxXMLRiverURL": ("yandex_url", str),
    "WordstatRiverUrl": ("wordstat_url", str),
    "_YxmlUrl": ("delayed_url", str),
    "GoogleXMLTop": ("google_top", _top_value),
    "YdxTOPRiver": ("yandex_top", _top_value),
    "WSPages": ("ws_pages", int),
    "WSDeep": ("ws_depth", int),
    "WSFreqMin": ("ws_freq_min", int),
    "WSFreqMax": ("ws_freq_max", int),
    "WRegionRiver": ("wordstat_region", str),
    "WDevice": ("wordstat_device", str),
    "GoogleXMLCountry": ("google_country", str),
    "GoogleXMLDomen": ("google_domain", str),
    "GoogleXMLLang": ("google_lang", str),
    "GoogleXMLUULE": ("google_uule", str),
    "ydxRegionRiver": ("yandex_region_river", str),
    "ydxRegion": ("yandex_region", str),
    "GoogleXMLThreads": ("threads", int),
    "cntYdxRiverThreads": ("threads", int),
    "SearchSystem": ("search_system", int),
    "DevicesGoogleRiver": ("google_device", _device_value),
    "DeviceYandexRiver": ("yandex_device", _device_value),
    "prUseProxy": ("proxy_enabled", _bool_value),
}


def _property_values(conn: Any) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if not db.table_exists(conn, "Properties"):
        return values
    marks = ",".join("?" * len(_SETTING_PROPERTIES))
    for row in conn.execute(
        f"SELECT PropertyName, PropertyValue FROM Properties "
        f"WHERE PropertyName IN ({marks})",
        list(_SETTING_PROPERTIES),
    ):
        field, caster = _SETTING_PROPERTIES.get(str(row[0]), ("", str))
        if not field:
            continue
        try:
            values[field] = caster(row[1])
        except (TypeError, ValueError):
            continue
    return values


def _settings_db_values(settings_db: str | Path | None = None) -> dict[str, Any]:
    path = Path(settings_db) if settings_db is not None else DEFAULT_SETTINGS_DB
    if not path.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    values: dict[str, Any] = {}
    try:
        rows = conn.execute("SELECT ParamName, ParamValue FROM Params").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    for name, raw in rows:
        field_name, caster = _SETTING_DB.get(str(name), ("", str))
        if not field_name:
            continue
        try:
            text = crypto.decrypt_text(str(raw))
            values[field_name] = caster(text)
        except (TypeError, ValueError):
            continue
    values["proxies"] = (
        settingsdb.collection_proxies(path) if values.get("proxy_enabled") else []
    )
    return values


@dataclass
class CollectionSettings:
    """Collector defaults, with the vendor's precedence.

    KeyAssort reads the collector credentials and Wordstat defaults from the
    global ``SettingsDB`` (``Params`` table), while the project ``Properties``
    only mirror a subset (TOP, domain, region, device).  :meth:`load` therefore
    applies ``SettingsDB`` over the project properties; explicit CLI arguments
    override both.  ``from_properties`` remains available for project-only use.
    """

    top: int = 20
    google_domain: str = ".com"
    google_country: str = "0"
    google_lang: str = "-"
    google_uule: str = "0"
    yandex_region: str = "-1"
    yandex_region_river: str = "-1"
    wordstat_region: str = ""
    wordstat_device: str = "all"
    threads: int = 10
    google_url: str = ""
    yandex_url: str = ""
    wordstat_url: str = ""
    delayed_url: str = ""
    google_top: int = 20
    yandex_top: int = 10
    google_device: str = "desktop"
    yandex_device: str = "desktop"
    ws_pages: int = 45
    ws_depth: int = 0
    ws_freq_min: int = 0
    ws_freq_max: int = 999999999
    search_system: int = 2
    proxy_enabled: bool = False
    proxies: list[str] = field(default_factory=list)

    @classmethod
    def from_properties(cls, conn: Any) -> "CollectionSettings":
        return cls(**_property_values(conn))

    @classmethod
    def from_settings_db(
        cls, settings_db: str | Path | None = None
    ) -> "CollectionSettings":
        return cls(**_settings_db_values(settings_db))

    @classmethod
    def load(
        cls, conn: Any | None = None, settings_db: str | Path | None = None
    ) -> "CollectionSettings":
        """Load settings with the vendor precedence.

        Project ``Properties`` are the base; the global ``SettingsDB``
        overrides them because that is the file the original settings dialog
        edits.  Callers pass explicit arguments on top of this object.
        """
        values: dict[str, Any] = {}
        if conn is not None:
            values.update(_property_values(conn))
        values.update(_settings_db_values(settings_db))
        return cls(**values)

    def save(self, conn: Any) -> None:
        """Persist the project-visible keys; other ``Properties`` rows are untouched."""
        if getattr(conn, "in_transaction", False):
            self._write(conn)
            return
        with transaction(conn):
            self._write(conn)

    def _write(self, conn: Any) -> None:
        for key, (field_name, _caster) in _SETTING_PROPERTIES.items():
            conn.execute(
                "INSERT INTO Properties (PropertyName, PropertyValue) VALUES (?, ?) "
                "ON CONFLICT(PropertyName) DO UPDATE SET PropertyValue = excluded.PropertyValue",
                (key, str(getattr(self, field_name))),
            )


class CollectionWriter:
    """Write collected data into a ``.kap`` project.

    Every phrase is written in its own transaction, so an interrupted run keeps
    the previous rows of the phrases it did not reach.  Tables touched:
    ``SprUrls``/``UrlsAll`` (SERP), ``ParValueImp`` (frequencies),
    ``PhrasesWordstat`` (Wordstat expansion edges) and ``Properties``
    (settings).  ``ListUrls`` is never modified; the SERP garbage collector
    preserves pinned URLs.
    """

    def __init__(self, project: Any) -> None:
        self.project = project
        self.serp = SerpRepository(project)

    def _conn(self) -> Any:
        if getattr(self.project, "readonly", False):
            raise KapError(f"{self.project.path.name} is opened read-only")
        return self.project.connection

    def phrase_id(self, phrase: str) -> int:
        """Return the ``Phrases.Id`` for ``phrase``, creating the row if needed."""
        conn = self._conn()
        with transaction(conn):
            return int(self.serp._phrase_ids(conn, [phrase])[phrase])

    def write_serp(
        self, phrase: str, engine: str, urls: Sequence[str], top_n: int | None = None
    ) -> int:
        """Replace one phrase's SERP rows for ``engine``."""
        phrase_id = self.phrase_id(phrase)
        return self.serp.set_phrase_urls(phrase_id, engine, urls, top_n)

    def write_frequencies(
        self,
        phrase: str,
        values: Mapping[str, int | float],
        columns: Mapping[str, str] | None = None,
    ) -> int:
        """Write Wordstat frequencies into the mapped ``P_N`` columns.

        ``values`` keys are frequency kinds (``base``, ``phrase``, ``exact``,
        ``refined``); ``columns`` maps a kind to a ``P_N1..P_N10`` column.  The
        matching ``P_NxDate`` is stamped with the collection time.
        """
        mapping = dict(columns or DEFAULT_FREQUENCY_COLUMNS)
        assignments: list[tuple[str, float, str, str]] = []
        stamp = datetime.now().strftime("%Y-%m-%d 00:00:00")
        for kind, value in values.items():
            column = mapping.get(kind)
            if not column or not re.fullmatch(r"P_N(?:10|[1-9])", column):
                continue
            assignments.append((column, float(value), f"{column}Date", stamp))
        if not assignments:
            return 0
        conn = self._conn()
        with transaction(conn):
            phrase_id = int(self.serp._phrase_ids(conn, [phrase])[phrase])
            sets = ", ".join(f"{column} = ?, {date_column} = ?" for column, _, date_column, _ in assignments)
            params: list[Any] = []
            for _column, value, _date_column, date_value in assignments:
                params.extend([value, date_value])
            params.append(phrase_id)
            conn.execute(
                f"UPDATE ParValueImp SET {sets} WHERE ID = ?", params
            )
        return len(assignments)

    def write_wordstat_edges(self, seed: str, children: Iterable[str]) -> int:
        """Replace the ``PhrasesWordstat`` expansion edges under ``seed``.

        ``Id = ParentId`` marks the seed as an expansion root; each collected
        refinement becomes ``(child, seed)``.
        """
        conn = self._conn()
        if not db.table_exists(conn, "PhrasesWordstat"):
            return 0
        child_list = [child for child in dict.fromkeys(children) if child and child != seed]
        with transaction(conn):
            ids = self.serp._phrase_ids(conn, [seed, *child_list])
            seed_id = int(ids[seed])
            conn.execute(
                "INSERT OR REPLACE INTO PhrasesWordstat (Id, ParentId) VALUES (?, ?)",
                (seed_id, seed_id),
            )
            for child in child_list:
                conn.execute(
                    "INSERT OR REPLACE INTO PhrasesWordstat (Id, ParentId) VALUES (?, ?)",
                    (int(ids[child]), seed_id),
                )
            keep = [seed_id, *[int(ids[child]) for child in child_list]]
            marks = ",".join("?" * len(keep))
            conn.execute(
                f"DELETE FROM PhrasesWordstat WHERE ParentId = ? "
                f"AND Id NOT IN ({marks})",
                [seed_id, *keep],
            )
        return len(child_list) + 1

    def read_settings(self) -> CollectionSettings:
        return CollectionSettings.from_properties(self._conn())

    def save_settings(self, settings: CollectionSettings) -> None:
        settings.save(self._conn())
