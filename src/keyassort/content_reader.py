"""Real Jina Reader provider with SSRF guards and explicit outcome kinds.

The provider performs one HTTP GET to Jina's Reader endpoint.  It never uses
XMLRiver credentials or balance.  The API key is read from ``JINA_API_KEY``
only; it is never stored in the project, task record or source metadata.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .content import ContentError

__all__ = ["JinaReaderProvider", "ReaderConfigError", "ReaderUrlError"]

DEFAULT_ENDPOINT = "https://r.jina.ai"
MAX_RAW_BYTES = 4 * 1024 * 1024
MAX_CLEAN_CHARS = 1_000_000


class ReaderConfigError(ContentError):
    """Reader cannot start without its explicit configuration."""


class ReaderUrlError(ContentError):
    """Source URL is not safe or not an HTTP(S) resource."""


def _is_private_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def validate_source_url(url: str) -> str:
    """Return a fragment-free URL or reject it before any network request."""
    raw = str(url or "").strip()
    if not raw:
        raise ReaderUrlError("source URL is empty")
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ReaderUrlError("source URL must be an absolute HTTP(S) URL")
    if parts.username or parts.password:
        raise ReaderUrlError("source URL must not contain credentials")
    host = parts.hostname.lower().rstrip(".")
    if (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    ):
        raise ReaderUrlError("source URL points to a local host")
    if _is_private_ip(host):
        raise ReaderUrlError("source URL points to a private address")
    try:
        addresses = socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ReaderUrlError(f"source host cannot be resolved: {host}") from exc
    for address in addresses:
        if _is_private_ip(str(address[4][0])):
            raise ReaderUrlError("source URL resolves to a private address")
    clean = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))
    return clean


def _message_from_body(raw: str) -> str:
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("readableMessage", "message", "name"):
        value = payload.get(key)
        if value:
            return str(value)
    return ""


class JinaReaderProvider:
    """One Reader request per capture, with bounded raw and clean bodies."""

    name = "jina"
    network = True
    paid = True

    def __init__(self, api_key: str, *, endpoint: str = "", timeout: float = 40.0):
        key = str(api_key or "").strip()
        if not key:
            raise ReaderConfigError("JINA_API_KEY is not configured")
        self.api_key = key
        self.endpoint = (endpoint or DEFAULT_ENDPOINT).rstrip("/")
        self.timeout = max(5.0, float(timeout))

    @classmethod
    def from_env(cls) -> "JinaReaderProvider | None":
        key = os.environ.get("JINA_API_KEY", "").strip()
        if not key:
            return None
        return cls(key, endpoint=os.environ.get("JINA_READER_URL", ""))

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "network": True,
            "paid": True,
            "endpoint": self.endpoint,
            "note": "pricing depends on the Jina account; failed requests are not billed",
        }

    def capture(self, url: str) -> dict[str, Any]:
        try:
            target = validate_source_url(url)
        except ReaderUrlError as exc:
            return {
                "status": "failed",
                "kind": "url_rejected",
                "error": str(exc),
                "title": None,
                "text": "",
                "raw_text": "",
                "truncated": False,
                "httpStatus": None,
                "finalUrl": None,
                "contentType": None,
                "usage": None,
            }
        request = urllib.request.Request(
            self.endpoint + "/" + target,
            headers={
                "Accept": "application/json",
                "X-Return-Format": "markdown",
                # text-quality 4.5: основной контент без обвязки страниц.
                "X-Remove-Selector": "nav, footer, aside",
                "X-Timeout": str(int(self.timeout)),
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "keyassort-oss-content-reader/1",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = int(response.status)
                content_type = response.headers.get("Content-Type", "")
                raw_bytes = response.read(MAX_RAW_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raw_bytes = exc.read(MAX_RAW_BYTES + 1)
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            message = _message_from_body(raw_text)
            if exc.code in (401, 403):
                kind = "denied"
            elif exc.code == 429:
                kind = "rate_limited"
            elif 500 <= exc.code < 600:
                kind = "provider_error"
            else:
                kind = "request_error"
            return {
                "status": "failed",
                "kind": kind,
                "error": message or f"Jina Reader HTTP {exc.code}",
                "httpStatus": exc.code,
                "title": None,
                "text": "",
                "raw_text": raw_text[:MAX_RAW_BYTES],
                "truncated": len(raw_bytes) > MAX_RAW_BYTES,
                "finalUrl": None,
                "contentType": exc.headers.get("Content-Type", "")
                if exc.headers
                else "",
                "usage": None,
            }
        except (TimeoutError, socket.timeout) as exc:
            return {
                "status": "unknown",
                "kind": "timeout_unknown",
                "error": f"reader timed out after dispatch: {exc.__class__.__name__}",
                "httpStatus": None,
                "title": None,
                "text": "",
                "raw_text": "",
                "truncated": False,
                "finalUrl": None,
                "contentType": None,
                "usage": None,
            }
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                return {
                    "status": "unknown",
                    "kind": "timeout_unknown",
                    "error": "reader timed out after dispatch",
                    "httpStatus": None,
                    "title": None,
                    "text": "",
                    "raw_text": "",
                    "truncated": False,
                    "finalUrl": None,
                    "contentType": None,
                    "usage": None,
                }
            return {
                "status": "failed",
                "kind": "transport_error",
                "error": f"reader transport error: {reason}",
                "httpStatus": None,
                "title": None,
                "text": "",
                "raw_text": "",
                "truncated": False,
                "finalUrl": None,
                "contentType": None,
                "usage": None,
            }
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        if len(raw_bytes) > MAX_RAW_BYTES:
            return {
                "status": "partial",
                "kind": "response_too_large",
                "error": "Jina response exceeded the raw byte limit",
                "httpStatus": status,
                "title": None,
                "text": "",
                "raw_text": raw_text[:MAX_RAW_BYTES],
                "truncated": True,
                "finalUrl": None,
                "contentType": content_type,
                "usage": None,
            }
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return {
                "status": "failed",
                "kind": "invalid_json",
                "error": f"Jina response is not JSON: {exc}",
                "httpStatus": status,
                "title": None,
                "text": "",
                "raw_text": raw_text,
                "truncated": False,
                "finalUrl": None,
                "contentType": content_type,
                "usage": None,
            }
        if not isinstance(payload, dict):
            return {
                "status": "failed",
                "kind": "invalid_json",
                "error": "Jina response has no data object",
                "httpStatus": status,
                "title": None,
                "text": "",
                "raw_text": raw_text,
                "truncated": False,
                "finalUrl": None,
                "contentType": content_type,
                "usage": None,
            }
        data = payload.get("data")
        if not isinstance(data, dict):
            return {
                "status": "failed",
                "kind": "provider_error",
                "error": _message_from_body(raw_text) or "Jina returned no data",
                "httpStatus": int(payload.get("code") or status),
                "title": None,
                "text": "",
                "raw_text": raw_text,
                "truncated": False,
                "finalUrl": None,
                "contentType": content_type,
                "usage": payload.get("meta"),
            }
        content = str(data.get("content") or "")
        title = data.get("title")
        final_url = data.get("finalUrl") or data.get("url") or target
        target_status = int(data.get("httpStatus") or status)
        usage = data.get("usage") or payload.get("meta")
        try:
            final_url = validate_source_url(str(final_url))
        except ReaderUrlError as exc:
            return {
                "status": "failed",
                "kind": "unsafe_final_url",
                "error": str(exc),
                "httpStatus": target_status,
                "title": str(title) if title else None,
                "text": "",
                "raw_text": raw_text,
                "truncated": False,
                "finalUrl": None,
                "contentType": content_type,
                "usage": usage,
            }
        truncated = False
        status_value = "ok"
        kind = None
        error = None
        if target_status >= 400:
            status_value = "failed"
            kind = "target_http"
            error = f"target returned HTTP {target_status}"
        elif not content.strip():
            status_value = "failed"
            kind = "empty_body"
            error = "reader returned an empty body"
        elif len(content) > MAX_CLEAN_CHARS:
            content = content[:MAX_CLEAN_CHARS]
            truncated = True
            status_value = "partial"
            kind = "clean_truncated"
            error = "clean body exceeded the character limit"
        return {
            "status": status_value,
            "kind": kind,
            "error": error,
            "httpStatus": target_status,
            "title": str(title) if title else None,
            "text": content,
            "raw_text": raw_text,
            "truncated": truncated,
            "finalUrl": str(final_url),
            "contentType": content_type or "text/markdown",
            "usage": usage,
        }
