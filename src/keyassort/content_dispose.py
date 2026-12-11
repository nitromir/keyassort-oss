"""Outline/dispose stage of the authoring pipeline, split verbatim from content_authoring."""


from __future__ import annotations

from .content_artifacts import validate_row_dispositions
from .content_authoring_common import AuthoringBlocked, AuthoringError, AuthoringResponseError, _canonical, _digest
from .content_clusters import CPU_GROUPING_VERSION, cluster_rows
from .content_page_rules import intent_ids, page_ids, site_ids
from .content_grouping import expand_groups
from typing import Any, Mapping

from .content_authoring_common import (
    BULK_SECTION_ROWS,
    DISPOSE_CALL_BUDGET,
    DISPOSE_STALL_ROUNDS,
    INTENT_GROUPS_VERSION,
    WORDS_FLOOR,
    WORDS_PER_EVIDENCE,
    _intent_groups,
    _keep_batch_units,
    _meaningful_words,
    _neighbour_pages,
    _pending_units,
    _row_phrase,
    accept_rows,
    BLOCK_EXCERPT,
    _integer,
    sections_for_writing,
)
import re

def _outline_row_budget() -> int:
    # OUTLINE_ROW_BUDGET: тесты патчат keyassort.content_authoring, читаем динамически.
    import keyassort.content_authoring
    return keyassort.content_authoring.OUTLINE_ROW_BUDGET


class DisposeStage:
    """Outline building and row disposal."""
    _COMPARISON_HINT_RE = re.compile(
        r"сравн|vs\.?\b|лучш|топ\b|рейтинг|compare|best|versus",
        re.IGNORECASE,
    )

    def _normalize_page_type(self, payload: dict[str, Any]) -> None:
        """Классификация страницы из ответа плана; фолбэк локальный."""
        value = payload.get("pageType")
        if isinstance(value, dict):
            site = str(value.get("site") or "").strip()
            page = str(value.get("page") or "").strip()
            intents: dict[str, float] = {}
            for key, share in (value.get("intents") or {}).items():
                if (
                    isinstance(key, str)
                    and key.strip()
                    and not isinstance(share, bool)
                    and isinstance(share, (int, float))
                    and float(share) > 0
                ):
                    intents[key.strip()] = float(share)
            total = sum(intents.values())
            if site and page and intents and total > 0:
                payload["pageType"] = {
                    "site": site,
                    "page": page,
                    "intents": {k: round(v / total, 3) for k, v in intents.items()},
                }
                return
        # План не классифицировал страницу: фолбэк не запускает повтор
        # плана, чтобы старые ответы без pageType не платили за директиву.
        rows = " ".join(
            str(row.get("text") or row.get("masterText") or "")
            for row in self.snapshot.get("rows") or []
        )
        payload["pageType"] = {
            "site": "",
            "page": "",
            "fallback": True,
            "intents": (
                {"comparison": 0.6, "informational": 0.4}
                if self._COMPARISON_HINT_RE.search(rows)
                else {"informational": 1.0}
            ),
        }
        self.state.setdefault("runMetrics", {}).setdefault("planFixes", {})[
            "pageTypeFallback"
        ] = 1

    def _intent_plan_gap(self, payload: Mapping[str, Any]) -> bool:
        """Доминирующий интент обязан получить секцию своей структуры."""
        classification = payload.get("pageType") or {}
        if classification.get("fallback"):
            return False
        intents = classification.get("intents") or {}
        if not intents or max(intents.values()) < 0.5:
            return False
        if max(intents.items(), key=lambda kv: kv[1])[0] != "comparison":
            return False
        for section in payload.get("sections") or []:
            haystack = " ".join(
                [str(section.get("heading") or ""), str(section.get("intent") or "")]
                + [str(key) for key in section.get("keys") or []]
            )
            if self._COMPARISON_HINT_RE.search(haystack):
                return False
        return True

    def _limitations(
        self, existing: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        limits = [dict(item) for item in existing or [] if isinstance(item, dict)]
        kinds = {item.get("kind") for item in limits}
        page_language = str(self.page.get("language") or "")
        target = sum(
            1
            for item in self.state.get("assessments", {}).values()
            if str((item.get("aggregate") or {}).get("language") or "") == page_language
        )
        comparable = sum(
            1
            for item in self.state.get("assessments", {}).values()
            if str((item.get("aggregate") or {}).get("language") or "") == page_language
            and (item.get("aggregate") or {}).get("comparable") is True
        )
        selected = len((self.task.get("plan") or {}).get("selectedUrls") or [])
        if target < 5 and "language" not in kinds:
            limits.append(
                {
                    "kind": "language",
                    "reason": f"only {target} target-language source(s) were retained",
                }
            )
        if comparable < 5 and "comparability" not in kinds:
            limits.append(
                {
                    "kind": "comparability",
                    "reason": f"only {comparable} comparable source(s) were retained",
                }
            )
        if len(self.source_ids) < selected and "transport" not in kinds:
            limits.append(
                {
                    "kind": "transport",
                    "reason": (
                        f"{len(self.source_ids)} saved source(s) for "
                        f"{selected} planned URL(s)"
                    ),
                }
            )
        return limits

    def outline(self) -> dict[str, Any]:
        if self.state.get("outline") and self.state.get("map"):
            return self.state["outline"]
        if any(
            item.get("complete") is not True
            for item in self.state.get("checkpoints", {}).values()
        ) or len(self.state.get("checkpoints", {})) < len(self.source_ids):
            raise AuthoringBlocked(
                self.state.get("readingIncomplete")
                or "full reading pass is not complete"
            )
        rows = self.snapshot.get("rows") or []
        # The plan needs the shape of the demand, not all 532 lines: the rows are
        # disposed separately, and a huge list only invites a huge echo.
        shown_rows = (
            rows[:_outline_row_budget()] if len(rows) > _outline_row_budget() else rows
        )
        row_text = "\n".join(
            f"row {row.get('rowId')} (tab {row.get('tabId')}) "
            f"phrase {row.get('phraseId')}: {row.get('text') or row.get('masterText')}"
            for row in shown_rows
        )
        if len(rows) > len(shown_rows):
            row_text += (
                f"\n… {len(rows) - len(shown_rows)} more rows are disposed in "
                "separate batches; do not list them."
            )
        # The plan needs the shape of the sources, not every quote: the full
        # registry is what section evidence selection reads, and pasting it here
        # only inflates the request and the answer.
        evidence_index = "\n".join(
            f"{item['evidenceId']} [{item['sourceVersionId']}]: {item['quote'][:120]}"
            for item in (self.state.get("evidence") or [])[:40]
        )
        # A real result set can hold hundreds of rows; asking for the outline and
        # every row disposition in one answer exceeds a model's output ceiling and
        # the answer is cut mid-JSON.  A large set is disposed in batches instead,
        # still exactly one disposition per row.
        batched = bool(rows) and (
            len(rows) > _outline_row_budget()
            or (self.task.get("plan") or {}).get("executionMode") == "auto"
        )
        plan_binding = self._plan_binding()
        saved_plan = self.state.get("outlinePlan") or {}
        payload: dict[str, Any] | None = None
        plan_source = "model"
        if saved_plan.get("inputDigest") == plan_binding:
            payload = dict(saved_plan["payload"])
            plan_source = str(saved_plan.get("source") or "model")
        else:
            # A plan the overview already proposed needs no second, identical
            # request: it was validated and stored before X/Y.
            payload = self._overview_plan(plan_binding)
            if payload is not None:
                plan_source = "overview"
        if payload is None:
            payload = self._call(
                "outline",
                (
                    'Design one article. Return {"intent":"...","format":"...",'
                    '"h1":"...","sections":[{"sectionId":"s1","heading":'
                    '"H2 text","level":2,"keys":["real unigram or bigram"],'
                    '"intent":"reader job","evidenceIds":["e1"],'
                    '"targetWords":300,"product":"named product or empty",'
                    '"tariff":"plan name or empty","conditions":["free"],'
                    '"tariffGap":"why no plan name","conditionsGap":"why no condition"}],'
                    '"writeOrder":["s1"],"queries":[{"rowId":456,"tabId":1,'
                    '"phraseId":123,"disposition":"section:s1|excluded",'
                    '"reason":"..."}],'
                    '"limitations":[{"kind":"language|comparability|transport",'
                    '"reason":"..."}],"exclusions":["..."]}. '
                    + (
                        'Return an empty "queries" list: the rows are disposed in '
                        "later batches."
                        if batched
                        else "Dispose every result row exactly once by its rowId."
                    )
                    + " A section about prices, plans or free options MUST name the "
                    "product it compares; when the plan name or condition is unknown, "
                    "put the reason in tariffGap/conditionsGap instead of guessing. "
                    "Every disposition is either excluded (with a reason) or "
                    "section:<id>. Keys must be real sequences from the rows. "
                    "writeOrder lists every section once in dependency order; write "
                    "facts and comparisons before the introduction. Sections remain "
                    "listed in publication order. Reconcile the source maps: name "
                    "what independent sources repeat and what only vendor pages "
                    "claim. Classify the page first: return pageType with site, "
                    "page and intents (shares between 0 and 1 that sum to 1) using "
                    "ONLY the ids from PAGE TYPE IDS; the plan must deliver the "
                    "dominant intent's structural duty (a comparison page needs a "
                    "section that compares the named products side by side; a guide "
                    "needs steps)."
                ),
                f"READER INTENT\n{_canonical(self.state.get('readerIntent') or {})}"
                f"\n\nROWS\n{row_text}\n\nEVIDENCE\n{evidence_index}"
                + f"\n\nSOURCE MAPS\n{self._source_maps_text()}"
                + "\n\nPAGE TYPE IDS\nintents: "
                + ", ".join(intent_ids() or ("informational",))
                + "\npages: "
                + ", ".join(page_ids() or ("article",))
                + "\nsites: "
                + ", ".join(site_ids() or ("media",)),
                # Эко режет план на 8192 (измерено: finish length, JSON не собран):
                # рассуждение вслух съедает запас, а вход у этого вызова мал.
                max_output_tokens=self._output_limit(self._output_ceiling()),
            )
        # text-quality 1.1/1.5: классификация едет в ответе плана; план
        # обязан обслужить доминирующий интент, иначе один повтор с директивой.
        self._normalize_page_type(payload)
        if self._intent_plan_gap(payload):
            payload = self._call(
                "outline",
                "Design one article. Return the same JSON shape as the previous "
                "plan. The dominant intent is comparison: the plan MUST include "
                "a section that compares the named products side by side; keep "
                "every other section and disposition.",
                "PREVIOUS PLAN\n"
                + _canonical(payload)
                + "\n\nREADER INTENT\n"
                + _canonical(self.state.get("readerIntent") or {}),
                max_output_tokens=self._output_limit(self._output_ceiling()),
            )
            self._normalize_page_type(payload)
            self.state.setdefault("runMetrics", {}).setdefault("planFixes", {})[
                "intent"
            ] = 1
        self.state["pageType"] = payload.get("pageType") or {}
        self._normalize_plan_sections(payload)
        self._validate_outline_structure(payload)
        payload.setdefault(
            "writeOrder", [item["sectionId"] for item in payload["sections"]]
        )
        self.state["outlinePlan"] = {
            "inputDigest": plan_binding,
            "payload": dict(payload),
            "source": plan_source,
        }
        self._save()
        if batched:
            payload["queries"] = self._dispose_rows(payload.get("sections") or [], rows)
        self._validate_outline(payload)
        if (self.task.get("plan") or {}).get("executionMode") == "auto":
            selections = self._select_evidence(payload["sections"])
            payload["evidenceSelections"] = selections
            payload["sections"] = [
                {**section, "evidenceIds": selection["evidenceIds"]}
                for section, selection in zip(payload["sections"], selections)
            ]
            self._drop_empty_sections(payload)
        self._note_source_diversity(payload)
        self.state["outline"] = payload
        self.state["map"] = self._map_payload(payload)
        self._save()
        return payload

    def _drop_empty_sections(self, payload: dict[str, Any]) -> None:
        """text-quality 3.1: секция без улик не пишется, длина идёт от фактажа."""
        sections = payload.get("sections") or []
        empty = [
            str(section.get("sectionId") or "")
            for section in sections
            if not (section.get("evidenceIds") or [])
        ]
        for section in sections:
            count = len(section.get("evidenceIds") or [])
            if count:
                section["targetWords"] = min(
                    int(section.get("targetWords") or WORDS_FLOOR),
                    max(WORDS_FLOOR, WORDS_PER_EVIDENCE * count),
                )
        if not empty:
            return
        kept = [
            section
            for section in sections
            if str(section.get("sectionId") or "") not in set(empty)
        ]
        if not kept:
            raise AuthoringBlocked("no evidence for any section")
        payload["sections"] = kept
        payload["evidenceSelections"] = [
            selection
            for selection in payload.get("evidenceSelections") or []
            if str(selection.get("sectionId") or "") not in set(empty)
        ]
        payload["writeOrder"] = [
            section_id
            for section_id in payload.get("writeOrder") or []
            if section_id not in set(empty)
        ] or [section["sectionId"] for section in kept]
        # Запросы снятых секций уходят в excluded с причиной.
        for query in payload.get("queries") or []:
            disposition = str(query.get("disposition") or "")
            if disposition.startswith("section:") and disposition[8:] in set(empty):
                query["disposition"] = "excluded"
                query["reason"] = "no confirmed evidence for the section"
        limits = list(payload.get("limitations") or [])
        limits.append(
            {
                "kind": "empty-section",
                "reason": "no confirmed evidence for the section",
                "sections": empty,
            }
        )
        payload["limitations"] = limits
        metrics = self.state.setdefault("runMetrics", {}).setdefault(
            "planFixes", {}
        )
        metrics["emptySections"] = int(metrics.get("emptySections") or 0) + len(
            empty
        )

    def _note_source_diversity(self, payload: dict[str, Any]) -> None:
        """text-quality 3.3: comparison на одних вендорах — наблюдение, не блок."""
        classification = payload.get("pageType") or {}
        if classification.get("fallback"):
            return
        intents = classification.get("intents") or {}
        if not intents or max(intents.values()) < 0.5:
            return
        if max(intents.items(), key=lambda kv: kv[1])[0] != "comparison":
            return
        maps = self.state.get("sourceMaps") or {}
        roles = [
            str((maps.get(source_id) or {}).get("role") or "")
            for source_id in self.source_ids
        ]
        if not roles or any(role != "vendor" for role in roles):
            return
        limits = list(payload.get("limitations") or [])
        limits.append(
            {
                "kind": "source-diversity",
                "reason": "comparison intent with vendor-only corpus",
            }
        )
        payload["limitations"] = limits
        metrics = self.state.setdefault("runMetrics", {}).setdefault(
            "planFixes", {}
        )
        metrics["sourceDiversity"] = 1

    def _row_units(
        self, rows: list[dict[str, Any]], intent: Mapping[str, Any]
    ) -> tuple[dict[int, list[int]], dict[int, int], str, dict[int, list[str]]]:
        """Freeze local numbers and whole-group units; ungrouped rows stay singletons."""
        row_numbers: dict[int, int] = {}
        for number, row in enumerate(rows, start=1):
            row_id = row.get("rowId")
            if type(row_id) is not int or row_id in row_numbers:
                raise AuthoringBlocked("snapshot has invalid or duplicate row IDs")
            row_numbers[row_id] = number
        numbers = {number: row_id for row_id, number in row_numbers.items()}
        if intent.get("groups"):
            try:
                groups = _intent_groups(intent.get("groups"), numbers)
            except AuthoringResponseError as exc:
                # A stored map that no longer validates is a blocked state,
                # not a paid retry: the answer was already accepted once.
                raise AuthoringBlocked(
                    f"saved reader intent groups are invalid: {exc}"
                ) from exc
        else:
            groups = []
        if not groups:
            # No question map: cluster the phrases on the CPU instead of asking
            # the model about 532 separate rows.
            clusters = cluster_rows(rows)
            return clusters, row_numbers, CPU_GROUPING_VERSION, {}
        units: dict[int, list[int]] = {}
        conditions: dict[int, list[str]] = {}
        claimed: set[int] = set()
        for group in groups:
            members = group["members"]
            if any(number not in numbers for number in members) or claimed & set(
                members
            ):
                raise AuthoringBlocked("saved intent groups do not match this snapshot")
            claimed.update(members)
            representative = group["representative"]
            units[representative] = [numbers[number] for number in sorted(members)]
            if group["conditions"]:
                conditions[representative] = list(group["conditions"])
        for row_id, number in row_numbers.items():
            if number not in claimed:
                units[number] = [row_id]
        return units, row_numbers, INTENT_GROUPS_VERSION, conditions

    @staticmethod
    def _whole_units_only(
        accepted: list[dict[str, Any]],
        rows: list[dict[str, Any]],
        unit_of_row: Mapping[int, int],
    ) -> list[dict[str, Any]]:
        """Keep a saved group only when every member agreed on one disposition."""
        by_id = {int(item["rowId"]): item for item in accepted}
        members: dict[int, list[dict[str, Any]]] = {}
        complete: dict[int, bool] = {}
        for row in rows:
            row_id = int(row["rowId"])
            number = unit_of_row[row_id]
            item = by_id.get(row_id)
            if item is None:
                complete[number] = False
                continue
            members.setdefault(number, []).append(item)
        kept: list[dict[str, Any]] = []
        for number, items in members.items():
            if not complete.get(number, True):
                continue
            targets = {
                (item["disposition"], item.get("reason") or "") for item in items
            }
            if len(targets) == 1:
                kept.extend(items)
        return kept

    def _dispose_rows(
        self, sections: list[dict[str, Any]], rows: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Validate and checkpoint each accepted packet; retry only missing units."""
        if not rows:
            return []
        neighbours = _neighbour_pages(
            self.content.list_pages().get("pages") or [], self.page
        )
        intent = self.state.get("readerIntent") or {}
        binding = _digest(
            _canonical(
                [
                    self.snapshot_id,
                    self.prompt_version,
                    sections,
                    rows,
                    intent,
                    neighbours,
                    self.state.get("outlinePlan") or {},
                ]
            )
        )
        grouped = (self.task.get("plan") or {}).get("executionMode") == "auto"
        units, _, version, conditions = self._row_units(rows, intent)
        unit_of_row = {
            row_id: number for number, ids in units.items() for row_id in ids
        }
        grouping = _digest(_canonical(list(units.items())))
        unit_binding = _digest(_canonical([version, binding, list(units.items())]))
        saved = self.state.get("rowUnits") or {}
        # A checkpoint from an older unit scheme keeps its accepted rows: the
        # units are rebuilt and only undecided ones are asked again.  Dropping
        # the paid answers because the grouping changed would lose work.
        upgrade = bool(saved) and saved.get("version") != version
        if grouped and saved and not upgrade:
            expected_units = [
                {"number": number, "rowIds": ids} for number, ids in units.items()
            ]
            if (
                saved.get("version") != version
                or saved.get("inputDigest") != unit_binding
                or saved.get("units") != expected_units
                or (
                    version == INTENT_GROUPS_VERSION
                    and saved.get("groupingVersion") != grouping
                )
            ):
                raise AuthoringBlocked("saved group units have an incompatible plan")
        bound = self.state.get("rowDispositionsBinding") == binding
        cached = self.state.get("rowDispositions") or []
        if cached and not bound and not upgrade:
            raise AuthoringBlocked("saved row dispositions have an incompatible plan")
        accepted: list[dict[str, Any]] = []
        if cached:
            try:
                accepted, _ = accept_rows(rows, cached, sections)
            except (KeyError, TypeError, ValueError) as exc:
                raise AuthoringBlocked(
                    f"saved row dispositions are invalid: {exc}"
                ) from exc
            if not bound:
                accepted = self._whole_units_only(accepted, rows, unit_of_row)
                self.state["rowDispositions"] = accepted
        if grouped and (not saved or upgrade):
            self.state["rowUnits"] = {
                "version": version,
                "groupingVersion": grouping,
                "planDigest": _digest(_canonical(self.state.get("outlinePlan") or {})),
                "inputDigest": unit_binding,
                "units": [
                    {"number": number, "rowIds": ids} for number, ids in units.items()
                ],
            }
        self.state["rowDispositionsBinding"] = binding
        pending = _pending_units(rows, unit_of_row, accepted)
        if (grouped and (not saved or upgrade)) or not pending:
            self._save()
        size = _outline_row_budget()
        # A model that keeps answering with foreign numbers must not turn the
        # whole pass into a spend storm: after this many answers the rest is
        # excluded with its reason and writing continues.
        attempts_left = DISPOSE_CALL_BUDGET
        stalled = 0
        section_list = "\n".join(
            f"{item['sectionId']}: {item.get('heading') or ''} — "
            f"{item.get('question') or item.get('intent') or ''}"
            for item in sections
        )
        while pending:
            attempts_left -= 1
            if attempts_left < 0:
                settled_now = {int(item["rowId"]) for item in accepted}
                accepted.extend(
                    {
                        "rowId": int(row["rowId"]),
                        "disposition": "excluded",
                        "reason": "not assigned: the model answer stayed unusable",
                    }
                    for row in rows
                    if int(row["rowId"]) not in settled_now
                )
                self.state["rowDispositions"] = accepted
                self._save()
                break
            batch_numbers: list[int] = []
            members = 0
            for number in pending:
                # A packet is bounded by whole units; a few large units may
                # exceed the row hint, which is cheaper than another call.
                if batch_numbers and (
                    len(batch_numbers) >= size
                    or members + len(units[number]) > size * 4
                ):
                    break
                batch_numbers.append(number)
                members += len(units[number])
            member_ids = {
                row_id for number in batch_numbers for row_id in units[number]
            }
            batch = [row for row in rows if int(row["rowId"]) in member_ids]
            if grouped:
                lines = []
                for number in batch_numbers:
                    line = f"{number}: {_row_phrase(rows[number - 1])}"
                    if conditions.get(number):
                        line += f" [conditions: {', '.join(conditions[number])}]"
                    lines.append(line)
                text = "\n".join(lines)
                instruction = (
                    "Assign each numbered unit to a section or exclude it. A number is "
                    "a whole group of the reader's question map: its members share one "
                    "decision, so never split a group. Return only "
                    '{"groups":[{"to":"section:s1|excluded","ids":[1,2],'
                    '"reason":"..."}]}. '
                    "Use only numbers in this batch. Keep every stated condition in "
                    "mind, and give a reason for exclusions and disputes. One short "
                    "reason per group, at most 12 words, no commentary."
                )
            else:
                text = "\n".join(
                    f"row {row.get('rowId')} (tab {row.get('tabId')}) "
                    f"phrase {row.get('phraseId')}: {_row_phrase(row)}"
                    for row in batch
                )
                instruction = (
                    "Assign each row to one named section or exclude it with a reason. "
                    'Return {"queries":[{"rowId":456,"disposition":"section:s1|excluded",'
                    '"reason":"..."}]}. Copy rowId exactly; never invent a row.'
                )
            try:
                payload = self._call(
                    "dispose",
                    instruction,
                    "NAMED SECTIONS:\n"
                    + section_list
                    + "\nREADER INTENT:\n"
                    + _canonical(intent)
                    + "\nPAGE BOUNDARY:\n"
                    + str(self.page.get("intentBoundary") or "")
                    + "\nEXISTING NEIGHBOURING PAGES:\n"
                    + _canonical(neighbours)
                    + "\nROWS:\n"
                    + text,
                    # Эко режет пачку на 8192 (измерено: finish length); как и
                    # outline, просим потолок профиля, деление пачки остаётся
                    # последним спасательным тросом, а не нормой.
                    max_output_tokens=self._output_limit(self._output_ceiling()),
                )
            except AuthoringResponseError as exc:
                if "truncated" not in str(exc):
                    raise
                if size > 1:
                    size = max(1, size // 2)
                    continue
                if grouped:
                    # One group still does not fit: ask for the plain per-row
                    # answer, which is far shorter, instead of failing the run.
                    grouped = False
                    continue
                # Even one row did not fit.  The rows stay disposed honestly:
                # excluded with the reason, so the article is still written.
                accepted.extend(
                    {
                        "rowId": int(rows[number - 1]["rowId"]),
                        "disposition": "excluded",
                        "reason": "not assigned: the model answer did not fit",
                    }
                    for number in pending
                )
                self.state["rowDispositions"] = accepted
                self._save()
                break
            try:
                missing_units: list[int] = []
                if grouped:
                    batch_units = {number: units[number] for number in batch_numbers}
                    disputed = {
                        unit_of_row[int(item["rowId"])]
                        for item in intent.get("examples") or []
                        if isinstance(item, dict)
                        and item.get("decision") == "exclude"
                        and type(item.get("rowId")) is int
                        and int(item["rowId"]) in unit_of_row
                    }
                    kept = _keep_batch_units(payload, set(batch_numbers), sections)
                    if kept["groups"]:
                        items, missing_units = expand_groups(
                            kept, batch, batch_units, sections, disputed
                        )
                    else:
                        # Nothing usable in this answer: every unit of the
                        # packet stays pending for the next question.
                        items, missing_units = [], list(batch_numbers)
                else:
                    # The model may echo extra identity fields; only the decision
                    # is its answer, the row identity comes from the snapshot.
                    items = [
                        {
                            "rowId": entry.get("rowId"),
                            "disposition": entry.get("disposition"),
                            "reason": entry.get("reason") or "",
                        }
                        for entry in payload.get("queries") or []
                        if isinstance(entry, dict)
                    ]
                if items:
                    checked, missing_rows = accept_rows(batch, items, sections)
                else:
                    checked, missing_rows = [], list(batch)
            except (KeyError, TypeError, ValueError):
                # The packet is not cut: it is asked again exactly as it is,
                # and the per-row shape is the last resort for an answer
                # that cannot be read at all.
                stalled += 1
                if stalled >= DISPOSE_STALL_ROUNDS:
                    if grouped:
                        grouped = False
                        stalled = 0
                        continue
                    # Honest stop: the rest is excluded with its reason and
                    # the article is still written.
                    break
                continue
            accepted_before = len(accepted)
            accepted.extend(checked)
            self.state["rowDispositions"] = accepted
            # What each packet actually covered: a round count without this
            # cannot be explained, and the packet is what pays for the call.
            rounds = self.state.setdefault("disposeRounds", [])
            rounds.append(
                {
                    "units": len(batch_numbers),
                    "members": len(batch),
                    "accepted": len(checked),
                    "grouped": grouped,
                }
            )
            del rounds[:-64]
            self._save()
            missing = set(missing_units) | {
                unit_of_row[int(row["rowId"])] for row in missing_rows
            }
            pending = _pending_units(rows, unit_of_row, accepted)
            if missing:
                # Only the units the answer missed stay pending: the packet
                # keeps its size, so a slip never shrinks the next question.
                stalled = 0 if len(accepted) > accepted_before else stalled + 1
                if stalled >= DISPOSE_STALL_ROUNDS:
                    if grouped:
                        grouped = False
                        stalled = 0
                    else:
                        break
        # Whatever is still unassigned is excluded with its reason: the row is
        # accounted for, and the article is written from what was decided.
        settled = {int(item["rowId"]) for item in accepted}
        for row in rows:
            if int(row["rowId"]) not in settled:
                accepted.append(
                    {
                        "rowId": int(row["rowId"]),
                        "disposition": "excluded",
                        "reason": "not assigned by the model within this run",
                    }
                )
        self.state["rowDispositions"] = accepted
        # Rows the model never decided stay excluded with their reason, and
        # the count travels with the article so no defect is ever silent.
        self.state["disposeUnassigned"] = [
            int(item["rowId"])
            for item in accepted
            if str(item.get("reason") or "").startswith("not assigned")
        ]
        try:
            checked = validate_row_dispositions({"rows": rows}, accepted, sections)
        except ValueError as exc:
            raise AuthoringError(str(exc)) from exc
        # Local gate: the cheapest place to stop a blind assignment is here,
        # before any authoring call is paid for.
        self._gate_row_dispositions(rows, checked, sections, intent, unit_of_row)
        by_id = {item["rowId"]: item for item in checked}
        return [by_id[int(row["rowId"])] for row in rows]

    def _gate_row_dispositions(
        self,
        rows: list[dict[str, Any]],
        checked: list[dict[str, Any]],
        sections: list[dict[str, Any]],
        intent: Mapping[str, Any],
        unit_of_row: Mapping[int, int],
    ) -> None:
        """Reject an assignment that cannot answer its rows (no model call)."""
        allowed = {section["sectionId"]: section for section in sections}
        # One decision covers a whole unit, so the gate counts units: counting
        # rows would flag a legitimate grouping whose clusters are large.
        counts: dict[str, set[int]] = {}
        for item in checked:
            target = str(item.get("disposition") or "")
            if target.startswith("section:"):
                row_id = int(item["rowId"])
                counts.setdefault(target, set()).add(unit_of_row.get(row_id, row_id))
        # A small result set may legitimately belong to one section; the rule
        # targets a real set where one H2 swallows everything.
        # The measured failure was every unit landing in one section.  A real
        # outline may still put most queries in one place, so the gate only
        # stops a near-total absorption without a stated reason.
        total_units = len(set(unit_of_row.values()))
        limit = max(8, int(total_units * 0.95))
        # Independent of the tunable batching budget: this rule is about a real
        # result set where one H2 swallows everything.
        bulk_applies = len(rows) >= BULK_SECTION_ROWS
        for target, numbers in counts.items():
            section = allowed.get(target.split(":", 1)[1]) or {}
            if (
                bulk_applies
                and len(numbers) > limit
                and not str(section.get("bulkReason") or "").strip()
            ):
                raise AuthoringResponseError(
                    f"dispose: {target} absorbs {len(numbers)} of {total_units} "
                    "units without a stated reason; split them or justify the "
                    "grouping"
                )
        # A group's condition must survive into the reason that carries it.
        by_row = {int(item["rowId"]): item for item in checked}
        for group in intent.get("groups") or []:
            conditions = [str(value) for value in group.get("conditions") or []]
            if not conditions:
                continue
            for row_id in group.get("members") or []:
                entry = by_row.get(int(row_id))
                if not entry or not str(entry.get("disposition") or "").startswith(
                    "section:"
                ):
                    continue
                reason = str(entry.get("reason") or "").casefold()
                missing = [
                    value for value in conditions if value.casefold() not in reason
                ]
                if missing:
                    raise AuthoringResponseError(
                        "dispose: a condition of the group was dropped from the "
                        f"reason ({', '.join(missing)})"
                    )
        # A section that absorbs many rows must share a word with at least one
        # of them; a purely structural assignment is not an answer.
        texts = {
            int(row["rowId"]): str(row.get("text") or row.get("masterText") or "")
            for row in rows
        }
        weak: list[int] = []
        if bulk_applies:
            # Every assigned row must link to its section's question; one
            # matching row cannot carry hundreds of foreign ones.
            for item in checked:
                target = str(item.get("disposition") or "")
                if not target.startswith("section:"):
                    continue
                section = allowed.get(target.split(":", 1)[1]) or {}
                question = _meaningful_words(
                    " ".join(
                        str(section.get(key) or "")
                        for key in ("heading", "intent", "question")
                    )
                )
                if not question:
                    continue
                words = _meaningful_words(texts.get(int(item["rowId"]), ""))
                if not question & words:
                    weak.append(int(item["rowId"]))
            if weak:
                self.state["disposeWeakLinks"] = weak[:200]

    def _validate_outline_structure(self, payload: dict[str, Any]) -> None:
        if not str(payload.get("h1") or "").strip():
            raise AuthoringError("outline has no H1")
        sections = payload.get("sections")
        if not isinstance(sections, list) or not sections:
            raise AuthoringError("outline has no sections")
        seen: set[str] = set()
        evidence_ids = {item["evidenceId"] for item in self.state.get("evidence") or []}
        row_texts = [
            str(row.get("text") or row.get("masterText") or "").casefold()
            for row in self.snapshot.get("rows") or []
        ]
        for item in sections:
            if not isinstance(item, dict):
                raise AuthoringError("outline section must be an object")
            sid = item.get("sectionId")
            if not isinstance(sid, str) or not sid.strip():
                raise AuthoringError("outline section is missing identity/heading")
            if sid in seen:
                raise AuthoringError("outline section ids must be unique")
            seen.add(sid)
            try:
                valid_level = _integer(item.get("level") or 2) in (2, 3)
                valid_length = _integer(item.get("targetWords") or 0) > 0
            except (TypeError, ValueError):
                raise AuthoringError(
                    "outline section level or length is invalid"
                ) from None
            if not str(item.get("heading") or "").strip() or not valid_level:
                raise AuthoringError("outline section is missing identity/heading")
            if not str(item.get("intent") or "").strip():
                raise AuthoringError("outline section has no reader job")
            if not valid_length:
                raise AuthoringError("outline section has no target length")
            keys = item.get("keys")
            if not isinstance(keys, list) or not all(
                isinstance(key, str) and key.strip() for key in keys
            ):
                raise AuthoringError("outline section keys are invalid")
            for key in keys:
                if not any(key.casefold() in row_text for row_text in row_texts):
                    raise AuthoringError(
                        f"outline key is not present in one real query row: {key}"
                    )
            evidence = item.get("evidenceIds") or []
            if not isinstance(evidence, list) or any(
                eid not in evidence_ids for eid in evidence
            ):
                raise AuthoringError("outline references unknown evidence")
            self._require_tariff_naming(item)
        order = payload.get("writeOrder")
        if (
            order is None
            and (self.task.get("plan") or {}).get("executionMode") != "auto"
        ):
            order = [item["sectionId"] for item in sections]
        sections_for_writing(sections, order)

    @staticmethod
    def _is_tariff_section(item: Mapping[str, Any]) -> bool:
        """A section whose answer turns on a plan, a price or a free option."""
        text = " ".join(
            str(item.get(key) or "") for key in ("heading", "intent", "question")
        ).casefold()
        # Word boundaries matter: "Planning your first appointment" is not a
        # section about plans.
        words = set(re.findall(r"[^\W_]+", text, flags=re.UNICODE))
        return any(
            word in words
            for word in (
                "tariff",
                "pricing",
                "price",
                "plan",
                "free",
                "cost",
                "cheap",
                "paid",
                "subscription",
                "trial",
                "тариф",
                "цен",
                "стоим",
                "бесплат",
                "подписк",
            )
        )

    @staticmethod
    def _require_tariff_naming(item: Mapping[str, Any]) -> None:
        """A tariff section must name its product, or state why it cannot.

        Search without a product name cannot find the tariff card at all, so the
        plan is refused here, before X and Y spend anything.
        """
        if not DisposeStage._is_tariff_section(item):
            return
        product = str(item.get("product") or "").strip()
        if not product and not str(item.get("productGap") or "").strip():
            raise AuthoringError(
                f"outline tariff section {item.get('sectionId')} has no product"
            )
        # The plan scope must be stated somehow: a plan name, a condition, or
        # an explicit gap.  Comparing several plans is legitimate, so any one
        # of them satisfies the rule.
        conditions = item.get("conditions")
        if conditions is not None and not isinstance(conditions, list):
            raise AuthoringError("outline section conditions are invalid")
        stated = (
            str(item.get("tariff") or "").strip()
            or [str(value).strip() for value in conditions or [] if str(value).strip()]
            or str(item.get("tariffGap") or "").strip()
            or str(item.get("conditionsGap") or "").strip()
        )
        if not stated:
            raise AuthoringError(
                f"outline tariff section {item.get('sectionId')} names no plan, "
                "no condition and no reason"
            )

    def _validate_outline(self, payload: dict[str, Any]) -> None:
        self._validate_outline_structure(payload)
        # Row identity always comes from the frozen snapshot, never from an
        # answer that echoed or invented one.
        identities = {int(row["rowId"]): row for row in self.snapshot.get("rows") or []}
        queries = []
        for item in payload.get("queries") or []:
            if not isinstance(item, dict):
                queries.append(item)
                continue
            try:
                row = identities.get(int(item.get("rowId")))
            except (TypeError, ValueError):
                row = None
            if row is None:
                queries.append(item)
                continue
            queries.append(
                {
                    **{
                        key: row[key]
                        for key in ("rowId", "phraseId", "tabId", "tab")
                        if key in row
                    },
                    "disposition": item.get("disposition"),
                    "reason": item.get("reason") or "",
                }
            )
        try:
            payload["queries"] = validate_row_dispositions(
                self.snapshot, queries, payload["sections"]
            )
        except ValueError as exc:
            raise AuthoringError(str(exc)) from exc

    def _map_payload(self, outline: dict[str, Any]) -> dict[str, Any]:
        reads = []
        for source_id in self.source_ids:
            checkpoint = self.state["checkpoints"][source_id]
            body = self._body(source_id)
            blocks = []
            for item in checkpoint["chunks"]:
                excerpt = body[int(item["start"]) : int(item["end"])][:BLOCK_EXCERPT]
                if excerpt:
                    blocks.append(excerpt)
            reads.append(
                {
                    "sourceVersionId": source_id,
                    "complete": True,
                    "bodySha256": checkpoint["bodySha256"],
                    "promptVersion": self.prompt_version,
                    "blocks": blocks,
                    "ranges": [
                        {"start": item["start"], "end": item["end"]}
                        for item in checkpoint["chunks"]
                    ],
                }
            )
        return {
            "schemaVersion": 1,
            "pageId": self.page_id,
            "inputSnapshotId": self.snapshot_id,
            "taskId": self.task_id,
            "promptVersion": self.prompt_version,
            "intent": outline.get("intent"),
            "readerIntent": self.state.get("readerIntent") or {},
            "format": outline.get("format"),
            "h1": outline["h1"],
            "sections": outline["sections"],
            "writeOrder": outline.get(
                "writeOrder", [section["sectionId"] for section in outline["sections"]]
            ),
            "exclusions": outline.get("exclusions") or [],
            "evidence": self.state.get("evidence") or [],
            "evidenceSelections": outline.get("evidenceSelections") or [],
            "reads": reads,
            "assessments": [
                {
                    "sourceVersionId": source_id,
                    **dict(item.get("aggregate") or {}),
                    "chunks": item.get("chunks") or [],
                }
                for source_id, item in self.state["assessments"].items()
            ],
            "queries": outline.get("queries") or [],
            "sourceMaps": self.state.get("sourceMaps") or {},
            "limitations": self._limitations(outline.get("limitations")),
        }
