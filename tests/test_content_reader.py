"""Reader provider and immutable source store contracts."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from keyassort.content_reader import (
    JinaReaderProvider,
    ReaderUrlError,
    validate_source_url,
)
from keyassort.content_sources import SourceError, SourceStore


def _public_dns(monkeypatch) -> None:
    monkeypatch.setattr(
        "keyassort.content_reader.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )


class _Response:
    def __init__(self, payload: dict, status: int = 200):
        self.status = status
        self.headers = {"Content-Type": "application/json"}
        self._body = json.dumps(payload).encode("utf-8")

    def read(self, limit: int) -> bytes:
        return self._body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


def test_source_store_is_content_addressed_and_chunked(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "sample.kap")
    text = "A" * 700 + "B" * 700
    result = {
        "status": "ok",
        "title": "Title",
        "text": text,
        "raw_text": json.dumps({"content": text}),
        "truncated": False,
        "httpStatus": 200,
        "contentType": "text/markdown",
        "usage": {"tokens": 4},
    }
    first = store.save_capture(
        project_id="p" * 32,
        page_id="a" * 32,
        task_id="t" * 32,
        attempt_id="b" * 32,
        input_snapshot_id="s" * 32,
        requested_url="https://example.com/a",
        provider="fake",
        result=result,
    )
    again = store.save_capture(
        project_id="p" * 32,
        page_id="e" * 32,
        task_id="f" * 32,
        attempt_id="c" * 32,
        input_snapshot_id="d" * 32,
        requested_url="https://example.com/a",
        provider="fake",
        result=result,
    )
    assert first["sourceVersionId"] == again["sourceVersionId"]
    assert first["pageId"] == "a" * 32
    assert again["pageId"] == "e" * 32
    assert again["attemptId"] == "c" * 32
    assert first["language"] is None
    assert first["rawBytes"] > first["cleanBytes"]

    # One immutable version keeps both capture memberships.
    meta = store.get_meta(first["sourceVersionId"])
    assert meta["pageId"] == "a" * 32
    assert meta["attemptId"] == "b" * 32
    page_a = store.list_sources(page_id="a" * 32)
    page_b = store.list_sources(page_id="e" * 32)
    assert [item["attemptId"] for item in page_a["sources"]] == ["b" * 32]
    assert [item["attemptId"] for item in page_b["sources"]] == ["c" * 32]
    assert page_a["sources"][0]["inputSnapshotId"] == "s" * 32
    assert page_b["sources"][0]["inputSnapshotId"] == "d" * 32
    assert store.find_by_attempt("t" * 32, "b" * 32)["pageId"] == "a" * 32
    assert store.find_by_attempt("f" * 32, "c" * 32)["pageId"] == "e" * 32
    assert store.membership(
        first["sourceVersionId"], page_id="e" * 32, input_snapshot_id="d" * 32
    )["attemptId"] == "c" * 32
    assert (
        store.membership(
            first["sourceVersionId"], page_id="a" * 32, input_snapshot_id="d" * 32
        )
        is None
    )

    chunk = store.read_chunk(first["sourceVersionId"], offset=0, limit=500)
    assert len(chunk["content"]) == 500
    assert chunk["nextOffset"] == 500
    assert chunk["done"] is False
    rest = store.read_chunk(
        first["sourceVersionId"], offset=chunk["nextOffset"], limit=500
    )
    assert rest["content"] == "A" * 200 + "B" * 300
    assert rest["done"] is False
    with pytest.raises(SourceError, match="invalid source"):
        store.read_chunk("../../meta")


def test_old_sidecar_source_without_receipts_still_reads_and_extends(
    tmp_path: Path,
) -> None:
    import shutil

    store = SourceStore(tmp_path / "sample.kap")
    result = {
        "status": "ok",
        "title": "Old",
        "text": "Old retained body",
        "raw_text": "Old raw body",
        "truncated": False,
        "httpStatus": 200,
    }
    old = store.save_capture(
        project_id="p" * 32,
        page_id="a" * 32,
        task_id="t" * 32,
        attempt_id="b" * 32,
        input_snapshot_id="s" * 32,
        requested_url="https://example.com/old",
        provider="fake",
        result=result,
    )
    source_id = old["sourceVersionId"]
    # Pre-receipt sidecar: only the immutable meta exists.
    shutil.rmtree(store.root / source_id / "captures")
    assert store.list_sources(page_id="a" * 32)["total"] == 1
    assert store.find_by_attempt("t" * 32, "b" * 32)["pageId"] == "a" * 32

    new = store.save_capture(
        project_id="p" * 32,
        page_id="e" * 32,
        task_id="f" * 32,
        attempt_id="c" * 32,
        input_snapshot_id="d" * 32,
        requested_url="https://example.com/old",
        provider="fake",
        result=result,
    )
    assert new["pageId"] == "e" * 32
    assert store.get_meta(source_id)["pageId"] == "a" * 32
    assert store.list_sources(page_id="a" * 32)["total"] == 1
    assert store.list_sources(page_id="e" * 32)["total"] == 1
    assert store.find_by_attempt("t" * 32, "b" * 32)["pageId"] == "a" * 32
    assert store.find_by_attempt("f" * 32, "c" * 32)["pageId"] == "e" * 32


def test_jina_success_keeps_raw_and_clean(monkeypatch) -> None:
    _public_dns(monkeypatch)
    payload = {
        "code": 200,
        "status": 20000,
        "data": {
            "title": "Example",
            "url": "https://example.com/",
            "finalUrl": "https://example.com/",
            "content": "# Example\n\nBody",
            "httpStatus": 200,
            "usage": {"tokens": 12},
        },
    }
    monkeypatch.setattr(
        "keyassort.content_reader.urllib.request.urlopen",
        lambda request, timeout: _Response(payload),
    )
    provider = JinaReaderProvider("test-key", timeout=5)
    result = provider.capture("https://example.com/")
    assert result["status"] == "ok"
    assert result["kind"] is None
    assert result["title"] == "Example"
    assert result["text"].startswith("# Example")
    assert json.loads(result["raw_text"])["data"]["title"] == "Example"
    assert result["httpStatus"] == 200
    assert result["usage"] == {"tokens": 12}
    assert result["finalUrl"] == "https://example.com/"
    assert "test-key" not in json.dumps(result)




def test_jina_reader_requests_main_content_only(monkeypatch) -> None:
    _public_dns(monkeypatch)
    seen: dict[str, str] = {}
    payload = {
        "code": 200,
        "status": 20000,
        "data": {
            "title": "Example",
            "url": "https://example.com/",
            "finalUrl": "https://example.com/",
            "content": "# Example\n\nBody",
            "httpStatus": 200,
            "usage": {"tokens": 12},
        },
    }

    def fake_urlopen(request, timeout):
        seen.update(request.headers)
        return _Response(payload)

    monkeypatch.setattr(
        "keyassort.content_reader.urllib.request.urlopen", fake_urlopen
    )
    provider = JinaReaderProvider("test-key", timeout=5)
    result = provider.capture("https://example.com/")
    assert result["status"] == "ok"
    header = {key.lower(): value for key, value in seen.items()}.get(
        "x-remove-selector"
    )
    assert header == "nav, footer, aside"


def test_jina_denied_and_timeout_are_distinct(monkeypatch) -> None:
    _public_dns(monkeypatch)
    error = urllib.error.HTTPError(
        "https://r.jina.ai/https://example.com/",
        401,
        "Unauthorized",
        {"Content-Type": "application/json"},
        __import__("io").BytesIO(
            json.dumps({"message": "Authentication required"}).encode("utf-8")
        ),
    )

    def denied(request, timeout):
        raise error

    monkeypatch.setattr("keyassort.content_reader.urllib.request.urlopen", denied)
    result = JinaReaderProvider("test-key", timeout=5).capture("https://example.com/")
    assert result["status"] == "failed"
    assert result["kind"] == "denied"
    assert result["httpStatus"] == 401

    def timeout(request, timeout):
        raise TimeoutError("slow")

    monkeypatch.setattr("keyassort.content_reader.urllib.request.urlopen", timeout)
    unknown = JinaReaderProvider("test-key", timeout=5).capture("https://example.com/")
    assert unknown["status"] == "unknown"
    assert unknown["kind"] == "timeout_unknown"


def test_jina_distinguishes_provider_error_partial_and_empty(monkeypatch) -> None:
    _public_dns(monkeypatch)
    error = urllib.error.HTTPError(
        "https://r.jina.ai/https://example.com/",
        503,
        "Unavailable",
        {"Content-Type": "application/json"},
        __import__("io").BytesIO(b'{"message": "upstream unavailable"}'),
    )

    def unavailable(request, timeout):
        raise error

    monkeypatch.setattr("keyassort.content_reader.urllib.request.urlopen", unavailable)
    result = JinaReaderProvider("test-key", timeout=5).capture("https://example.com/")
    assert result["status"] == "failed"
    assert result["kind"] == "provider_error"
    assert result["httpStatus"] == 503

    payload = {
        "code": 200,
        "data": {
            "title": "Long",
            "finalUrl": "https://example.com/",
            "content": "x" * 40,
            "httpStatus": 200,
        },
    }
    monkeypatch.setattr(
        "keyassort.content_reader.urllib.request.urlopen",
        lambda request, timeout: _Response(payload),
    )
    monkeypatch.setattr("keyassort.content_reader.MAX_CLEAN_CHARS", 20)
    partial = JinaReaderProvider("test-key", timeout=5).capture("https://example.com/")
    assert partial["status"] == "partial"
    assert partial["kind"] == "clean_truncated"
    assert partial["truncated"] is True
    assert len(partial["text"]) == 20

    empty = dict(payload)
    empty["data"] = dict(payload["data"], content="")
    monkeypatch.setattr(
        "keyassort.content_reader.urllib.request.urlopen",
        lambda request, timeout: _Response(empty),
    )
    failed = JinaReaderProvider("test-key", timeout=5).capture("https://example.com/")
    assert failed["status"] == "failed"
    assert failed["kind"] == "empty_body"


def test_reader_rejects_local_and_private_urls(monkeypatch) -> None:
    _public_dns(monkeypatch)
    for url in (
        "http://127.0.0.1/x",
        "http://localhost/x",
        "http://10.0.0.5/x",
        "file:///etc/passwd",
        "https://user:pass@example.com/x",
    ):
        with pytest.raises(ReaderUrlError):
            validate_source_url(url)
    assert validate_source_url("https://example.com/a#frag") == (
        "https://example.com/a"
    )
