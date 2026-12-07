"""Test client that emulates the browser's same-origin content write session."""

from __future__ import annotations

from fastapi.testclient import TestClient


class WriteClient(TestClient):
    """Add the CSRF header and Origin that the real UI sends.

    Security tests must use the plain ``TestClient`` so a missing or hostile
    credential is still rejected by the server.
    """

    def _content_headers(self) -> dict[str, str]:
        if "ka_write_token" not in self.cookies:
            self.get("/api/content/pages")
        token = self.cookies.get("ka_write_token") or ""
        return {
            "Origin": "http://testserver",
            "X-KeyAssort-CSRF": token,
            "Sec-Fetch-Site": "same-origin",
        }

    def post(self, url: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if url.startswith("/api/content/"):
            headers = dict(kwargs.pop("headers", {}) or {})
            for key, value in self._content_headers().items():
                headers.setdefault(key, value)
            kwargs["headers"] = headers
        return super().post(url, *args, **kwargs)
