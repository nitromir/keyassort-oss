"""Tests for the ``SettingsDB.ProxyList`` pool used by collection (P2a 3.1).

Oracle evidence (``D:/Temp/ka-ui-test/ilspy/KeyAssort.decompiled.cs``):
``XMLRiver.GetProxyGoogle`` 33437 / ``GetProxyYandex`` 33425 pick a
``Proxy`` from the pool, and every parser request receives one
``Proxy in_proxy`` (77248, 77581, 79807).  ``DataCollectionSettings``
``ProxyIdFor*`` defaults to ``-1``, i.e. automatic selection.

Run with::

    PYTHONPATH=src python -m pytest tests/test_proxy_pool.py -o addopts="" -q
"""

from __future__ import annotations

import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from keyassort import settingsdb
from keyassort.collect import CollectionSettings, UrllibTransport, XmlRiverCollector
from keyassort.crypto import encrypt

ENDPOINT = "https://xmlriver.com/search/xml"


def _settings_db(
    path: Path,
    proxies: list[tuple[str, str, str, str, int, int]],
    *,
    enabled: bool = True,
) -> Path:
    """Create a minimal vendor ``SettingsDB.db`` with a proxy pool."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE Params (ParamName TEXT NOT NULL PRIMARY KEY, ParamValue TEXT)"
        )
        conn.execute(
            "CREATE TABLE ProxyList (ID INTEGER PRIMARY KEY AUTOINCREMENT, "
            "IP TEXT, Port TEXT, Login TEXT, Password TEXT, "
            "TypeProxy INTEGER NOT NULL DEFAULT 0, "
            "isWorking INTEGER NOT NULL DEFAULT 1, "
            "cntCaptchas INTEGER NOT NULL DEFAULT 0, "
            "ReasonOff TEXT NOT NULL DEFAULT '')"
        )
        conn.execute(
            "INSERT INTO Params (ParamName, ParamValue) VALUES ('prUseProxy', ?)",
            (encrypt("1" if enabled else "0"),),
        )
        for row in proxies:
            conn.execute(
                "INSERT INTO ProxyList (IP, Port, Login, Password, TypeProxy, isWorking) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                row,
            )
        conn.commit()
    finally:
        conn.close()
    return path


class _FakeResponse:
    def __init__(self, payload: str) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload.encode("utf-8")

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False


def _install_fake_opener(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[str | None],
    *,
    payload: str = "<ok/>",
    fail_first: bool = False,
) -> None:
    """Record the proxy of every ``open`` call instead of touching the network."""
    state = {"first": True}

    def build_opener(*handlers: object) -> object:
        proxy: str | None = None
        for handler in handlers:
            mapping = getattr(handler, "proxies", None)
            if isinstance(mapping, dict):
                proxy = mapping.get("https") or mapping.get("http")
        opener_cls = type(
            "_RecordingOpener",
            (),
            {
                "open": lambda self, request, timeout=None: _open(proxy),
            },
        )
        return opener_cls()

    def _open(proxy: str | None) -> _FakeResponse:
        calls.append(proxy)
        if fail_first and state["first"]:
            state["first"] = False
            raise urllib.error.URLError("simulated transport failure")
        return _FakeResponse(payload)

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)


PROXIES = [
    ("1.1.1.1", "8080", "user", "p@ss", 0, 1),
    ("2.2.2.2", "3128", "", "", 1, 1),
    ("3.3.3.3", "1080", "", "", 3, 1),  # SOCKS5: unsupported by stdlib
    ("4.4.4.4", "9090", "", "", 0, 0),  # not working
]


def test_collection_proxies_builds_working_http_urls(tmp_path: Path) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES)

    assert settingsdb.collection_proxies(path) == [
        "http://user:p%40ss@1.1.1.1:8080",
        "http://2.2.2.2:3128",
    ]
    assert settingsdb.collection_proxies(path, include_socks=True) == [
        "http://user:p%40ss@1.1.1.1:8080",
        "http://2.2.2.2:3128",
        "socks5://3.3.3.3:1080",
    ]


def test_proxy_pool_status_still_hides_passwords(tmp_path: Path) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES)

    pool = settingsdb.proxy_pool(path)

    assert len(pool) == 4
    assert "password" not in pool[0]
    assert pool[0]["working"] is True
    assert pool[3]["working"] is False


def test_proxy_enabled_reads_vendor_switch(tmp_path: Path) -> None:
    enabled = _settings_db(tmp_path / "on.db", PROXIES, enabled=True)
    disabled = _settings_db(tmp_path / "off.db", PROXIES, enabled=False)

    assert settingsdb.proxy_enabled(enabled) is True
    assert settingsdb.proxy_enabled(disabled) is False
    assert settingsdb.proxy_enabled(tmp_path / "missing.db") is False


def test_collector_uses_settings_db_pool(tmp_path: Path) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES)

    collector = XmlRiverCollector(ENDPOINT, settings_db=path)

    assert collector.proxies == (
        "http://user:p%40ss@1.1.1.1:8080",
        "http://2.2.2.2:3128",
    )
    assert collector.transport.proxies == list(collector.proxies)


def test_collection_settings_carry_pool_and_switch(tmp_path: Path) -> None:
    on = _settings_db(tmp_path / "on.db", PROXIES, enabled=True)
    off = _settings_db(tmp_path / "off.db", PROXIES, enabled=False)

    enabled = CollectionSettings.from_settings_db(on)
    disabled = CollectionSettings.from_settings_db(off)

    assert enabled.proxy_enabled is True
    assert enabled.proxies == [
        "http://user:p%40ss@1.1.1.1:8080",
        "http://2.2.2.2:3128",
    ]
    assert disabled.proxy_enabled is False
    assert disabled.proxies == []


def test_collector_direct_when_pool_disabled(tmp_path: Path) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES, enabled=False)

    collector = XmlRiverCollector(ENDPOINT, settings_db=path)

    assert collector.proxies == ()
    assert collector.transport.proxies == []


def test_collector_direct_without_settings_db(tmp_path: Path) -> None:
    collector = XmlRiverCollector(ENDPOINT, settings_db=tmp_path / "missing.db")

    assert collector.proxies == ()
    assert collector.transport.proxies == []


def test_explicit_pool_overrides_settings_db(tmp_path: Path) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES)

    collector = XmlRiverCollector(
        ENDPOINT, settings_db=path, proxies=["http://manual.example:8000"]
    )

    assert collector.proxies == ("http://manual.example:8000",)


def test_use_proxy_true_forces_pool_when_switch_is_off(tmp_path: Path) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES, enabled=False)

    collector = XmlRiverCollector(ENDPOINT, settings_db=path, use_proxy=True)

    assert collector.proxies == (
        "http://user:p%40ss@1.1.1.1:8080",
        "http://2.2.2.2:3128",
    )


def test_legacy_single_proxy_is_a_one_element_pool(tmp_path: Path) -> None:
    collector = XmlRiverCollector(ENDPOINT, proxy="http://single.example:8080")

    assert collector.proxies == ("http://single.example:8080",)
    assert collector.transport.proxies == ["http://single.example:8080"]


def test_transport_rotates_round_robin(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str | None] = []
    _install_fake_opener(monkeypatch, calls)
    proxies = ["http://p1.example:1", "http://p2.example:2", "http://p3.example:3"]
    transport = UrllibTransport(proxies=proxies, retries=0)

    for _ in range(7):
        transport.get(ENDPOINT, {"query": "x"})

    assert calls == [proxies[index % 3] for index in range(7)]


def test_transport_direct_without_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str | None] = []
    _install_fake_opener(monkeypatch, calls)
    transport = UrllibTransport(retries=0)

    assert transport.get(ENDPOINT, {"query": "x"}) == "<ok/>"
    assert calls == [None]


def test_retry_takes_next_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str | None] = []
    _install_fake_opener(monkeypatch, calls, fail_first=True)
    proxies = ["http://p1.example:1", "http://p2.example:2"]
    transport = UrllibTransport(proxies=proxies, retries=1)

    assert transport.get(ENDPOINT, {"query": "x"}) == "<ok/>"
    assert calls == proxies


def test_collect_serp_rotates_per_phrase(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = _settings_db(tmp_path / "SettingsDB.db", PROXIES)
    calls: list[str | None] = []
    _install_fake_opener(
        monkeypatch,
        calls,
        payload="<serp><doc><url>https://r.example/1</url></doc></serp>",
    )
    collector = XmlRiverCollector(ENDPOINT, settings_db=path)

    result = collector.collect_serp(["a", "b"], engine="google", top_n=1)

    assert result == {"a": ["https://r.example/1"], "b": ["https://r.example/1"]}
    assert calls == [
        "http://user:p%40ss@1.1.1.1:8080",
        "http://2.2.2.2:3128",
    ]
