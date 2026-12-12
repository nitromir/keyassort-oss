"""text-quality 3.2: добор фактов по разрывам плана (поиск, захват, чтение)."""

from __future__ import annotations

import os
import uuid
from typing import Any, Mapping
from urllib.parse import urlsplit

from .content_authoring_common import (
    REACH_CALLS,
    REACH_PAGES,
    AuthoringBlocked,
    _canonical,
    _digest,
)
from .content_reader import JinaReaderProvider, ReaderConfigError
from .content_sources import SourceError

__all__ = ["ReachStage"]

# Служебные слова в запросе только мешают поиску.
_STOP = frozenset(
    {
        "для", "или", "и", "в", "на", "с", "по", "к", "от", "до", "за",
        "the", "a", "an", "for", "of", "and", "or", "to", "in", "with",
    }
)


class ReachStage:
    """Поиск по разрывам, захват новых страниц и слияние улик с origin reach."""

    def _reach_queries(self, payload: Mapping[str, Any]) -> list[str]:
        """Запросы из ключей голодных секций, без вызова модели.

        Текст gaps — это предложения для ревьюера, а не поисковые запросы:
        поиск по ним возвращает пусто. Запрос собирается из ключей секции
        и названий сущностей корпуса.
        """
        entities = [
            name
            for name in self._known_products()
            if isinstance(name, str) and name.strip()
        ][:1]
        queries: list[str] = []
        for section in payload.get("sections") or []:
            keys = [
                str(key).strip()
                for key in section.get("keys") or []
                if str(key).strip() and str(key).strip().lower() not in _STOP
            ]
            # Ключи секции идут парами: длинный хвост склеивается в мусор
            # («crm таблица для amoCRM») и поиск тонет в страницах вендора.
            words: list[str] = []
            for key in keys[:2]:
                words.extend(key.split())
            seen: set[str] = set()
            unique = [
                word
                for word in words
                if word.lower() not in _STOP
                and word.lower() not in seen
                and seen.add(word.lower()) is None
            ]
            query = " ".join(unique[:4] + [name for name in entities if name not in unique])
            query = query.strip()
            if query and query not in queries:
                queries.append(query)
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
        try:
            found = collector.collect_serp(
                queries, "google", REACH_PAGES, errors=errors
            )
        except Exception:
            # Поиск недоступен — это отказ reach, а не падение прогона:
            # секции без улик уйдут под срез правилом 3.1.
            return []
        urls: list[str] = []
        known = self._known_urls()
        for values in found.values():
            for url in values:
                if len(urls) >= REACH_PAGES:
                    return urls
                if url in urls:
                    continue
                host = urlsplit(url).hostname or ""
                if host.startswith("www."):
                    host = host[4:]
                if host in known:
                    continue
                urls.append(url)
        return urls

    def _known_urls(self) -> set[str]:
        """URL и хосты корпуса: вендор уже в корпусе, догребать его страницы
        не нужно — reach ищет независимые источники."""
        known: set[str] = set()
        for source_id in self.source_ids:
            meta = self._source_meta(source_id)
            for key in ("finalUrl", "requestedUrl"):
                url = str(meta.get(key) or "")
                if not url:
                    continue
                known.add(url)
                host = urlsplit(url).hostname or ""
                if host.startswith("www."):
                    host = host[4:]
                if host:
                    known.add(host)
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
                    # Идентификатор попытки — hex, как у остальных захватов.
                    attempt_id=uuid.uuid4().hex,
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
                # Источник должен пережить рестарт: попытки здесь нет в
                # task.attempts, поэтому он регистрируется в state сразу.
                self.state.setdefault("reachSources", []).append(source_id)
                self._save()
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
        # Resume до регистрации брифа зовёт reach теми же детерминированными
        # запросами (rX-r3d: 12 = 6+6). Удачный заход не повторяется; после
        # внешнего отказа (страниц 0) повтор разрешён — 429 у захвата преходящ.
        digest = _digest(_canonical(queries))
        # Источники в reachSources закрывают заход и при другом наборе
        # запросов: корпус, выросший от самого reach, меняет сущности и
        # запросы, и без этого условия каждый рестарт добирает новые
        # страницы (rX-r2j: 6+6, Capterra → bigin).
        if (
            queries
            and int(metrics.get("pages") or 0) > 0
            and (
                self.state.get("reachSources")
                or self.state.get("reachQueryDigest") == digest
            )
        ):
            return payload
        if queries:
            self.state["reachQueryDigest"] = digest
            self._save()
        metrics["queries"] = int(metrics.get("queries") or 0) + len(queries)
        urls = self._reach_urls(queries)
        added = self._capture_reach(urls)
        metrics["pages"] = int(metrics.get("pages") or 0) + len(added)
        # Поиск нашёл страницы, а захват не дал источников: это отказ reach,
        # иначе табло показывает ноль отказов при сорванном захвате.
        if urls and not added:
            metrics["refusals"] = int(metrics.get("refusals") or 0) + 1
        evidence = 0
        if added:
            try:
                self._read_reach_sources(added)
                evidence = self._mark_reach_evidence(added)
            except AuthoringBlocked:
                # Разрыв не закрыт — секция уйдёт под срез правилом 3.1.
                metrics["refusals"] = int(metrics.get("refusals") or 0) + 1
            # Непрочитанный источник в корпусе ломает план: outline требует
            # чекпоинт на каждый источник и отказывает всему прогону.
            self._drop_unread_reach(added)
        metrics["evidence"] = int(metrics.get("evidence") or 0) + evidence
        return payload

    def _drop_unread_reach(self, added: list[str]) -> None:
        """Убрать из корпуса источники reach без полного чекпоинта чтения."""
        checkpoints = self.state.get("checkpoints") or {}
        unread = [
            source_id
            for source_id in added
            if (checkpoints.get(source_id) or {}).get("complete") is not True
        ]
        if not unread:
            return
        for source_id in unread:
            if source_id in self.source_ids:
                self.source_ids.remove(source_id)
            sources = self.state.get("reachSources") or []
            if source_id in sources:
                sources.remove(source_id)
            checkpoints.pop(source_id, None)
            (self.state.get("assessments") or {}).pop(source_id, None)
            (self.state.get("sourceMaps") or {}).pop(source_id, None)
        evidence = self.state.get("evidence") or []
        self.state["evidence"] = [
            item
            for item in evidence
            if str(item.get("sourceVersionId") or "") not in set(unread)
        ]
        self._save()
