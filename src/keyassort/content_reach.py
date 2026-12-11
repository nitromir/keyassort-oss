"""text-quality 3.2: добор фактов по разрывам плана (поиск, захват, чтение)."""

from __future__ import annotations

import os
import uuid
from typing import Any, Mapping

from .content_authoring_common import (
    REACH_CALLS,
    REACH_PAGES,
    AuthoringBlocked,
)
from .content_reader import JinaReaderProvider, ReaderConfigError
from .content_sources import SourceError

__all__ = ["ReachStage"]


class ReachStage:
    """Поиск по разрывам, захват новых страниц и слияние улик с origin reach."""

    def _reach_queries(self, payload: Mapping[str, Any]) -> list[str]:
        """Запросы из разрывов и ключей секций, без вызова модели."""
        queries: list[str] = []
        for selection in payload.get("evidenceSelections") or []:
            for gap in selection.get("gaps") or []:
                text = str(gap).strip()
                if text and text not in queries:
                    queries.append(text)
        for section in payload.get("sections") or []:
            if section.get("evidenceIds"):
                continue
            keys = [str(key).strip() for key in section.get("keys") or []]
            keys = [key for key in keys if key]
            if keys:
                text = " ".join(keys[:3])
                if text not in queries:
                    queries.append(text)
        return queries[:REACH_CALLS]

    def _reach_urls(self, queries: list[str]) -> list[str]:
        """Поиск через существующий сборщик; без ключей — честный отказ."""
        if not queries:
            return []
        user = os.environ.get("XMLRIVER_USER", "").strip()
        key = os.environ.get("XMLRIVER_KEY", "").strip()
        if not user or not key:
            return []
        from .collect import XmlRiverCollector

        collector = XmlRiverCollector(
            base_url=os.environ.get(
                "XMLRIVER_URL", "https://xmlriver.com/search/xml"
            ),
            user=user,
            key=key,
            use_proxy=False,
        )
        errors: list[tuple[str, Exception]] = []
        found = collector.collect_serp(
            queries, "google", REACH_PAGES, errors=errors
        )
        urls: list[str] = []
        known = self._known_urls()
        for values in found.values():
            for url in values:
                if len(urls) >= REACH_PAGES:
                    return urls
                if url not in urls and url not in known:
                    urls.append(url)
        return urls

    def _known_urls(self) -> set[str]:
        known: set[str] = set()
        for source_id in self.source_ids:
            meta = self._source_meta(source_id)
            for key in ("finalUrl", "requestedUrl"):
                url = str(meta.get(key) or "")
                if url:
                    known.add(url)
        return known

    def _capture_reach(self, urls: list[str]) -> list[str]:
        """Захват новых страниц и запись их как источников этой задачи."""
        if not urls:
            return []
        provider = JinaReaderProvider.from_env()
        if provider is None:
            return []
        registry = self.content.read_registry()
        project_id = str(registry.get("projectId") or "")
        added: list[str] = []
        for url in urls:
            try:
                result = provider.capture(url)
            except (ReaderConfigError, OSError):
                continue
            if result.get("status") not in ("ok", "partial"):
                continue
            if not str(result.get("text") or "").strip():
                continue
            try:
                meta = self.sources.save_capture(
                    project_id=project_id,
                    page_id=self.page_id,
                    task_id=self.task_id,
                    attempt_id=f"reach-{uuid.uuid4().hex}",
                    input_snapshot_id=self.snapshot_id,
                    requested_url=url,
                    provider=provider.name,
                    result=result,
                )
            except (SourceError, OSError):
                continue
            source_id = str(meta.get("sourceVersionId") or "")
            if source_id and source_id not in self.source_ids:
                self.source_ids.append(source_id)
                added.append(source_id)
        return added

    def _read_reach_sources(self, added: list[str]) -> int:
        """Чтение новых источников существующим ReadingStage."""
        if not added:
            return 0
        self.read_all()
        return len(added)

    def _mark_reach_evidence(self, added: list[str]) -> int:
        """Улики новых источников получают origin reach."""
        marked = 0
        targets = set(added)
        for item in self.state.get("evidence") or []:
            if str(item.get("sourceVersionId") or "") in targets:
                item["origin"] = "reach"
                marked += 1
        return marked

    def reach(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Добор фактов по разрывам: поиск, захват, чтение, слияние."""
        metrics = self.state.setdefault("runMetrics", {}).setdefault(
            "reach", {"queries": 0, "pages": 0, "evidence": 0, "refusals": 0}
        )
        queries = self._reach_queries(payload)
        metrics["queries"] = int(metrics.get("queries") or 0) + len(queries)
        urls = self._reach_urls(queries)
        added = self._capture_reach(urls)
        metrics["pages"] = int(metrics.get("pages") or 0) + len(added)
        evidence = 0
        if added:
            try:
                self._read_reach_sources(added)
                evidence = self._mark_reach_evidence(added)
            except AuthoringBlocked:
                # Разрыв не закрыт — секция уйдёт под срез правилом 3.1.
                metrics["refusals"] = int(metrics.get("refusals") or 0) + 1
        metrics["evidence"] = int(metrics.get("evidence") or 0) + evidence
        return payload
