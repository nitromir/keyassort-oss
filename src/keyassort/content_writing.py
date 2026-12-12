"""Brief/sections stage of the authoring pipeline, split verbatim from content_authoring."""


from __future__ import annotations

from .content import ContentError
from .content_page_rules import page_rules_text
from .content_review import _lemma
from .content_llm import fits_call
from typing import Any
import json
import re

from .content_authoring_common import (
    _drop_rules_block,
    _drop_source_bodies,
    ANSWER_FIRST_MIN_CHARS,
    AuthoringBlocked,
    AuthoringError,
    AuthoringResponseError,
    BLOCK_EXCERPT,
    BRIEF_DROPPED_BLOCKS,
    BRIEF_GLOBAL_BLOCKS,
    BRIEF_OPTIONAL_BLOCKS,
    BRIEF_SECTION_BLOCK,
    FRAGMENT_CHARS,
    RETRIEVE_CHARS,
    RETRIEVE_CHUNKS_MAX,
    RETRIEVE_LINE_RE,
    RETRIEVE_WINDOW,
    SOURCE_FEED_CHARS,
    SECTION_ATTEMPTS,
    _HEADING_LINE_RE,
    _LEADING_HEADING_RE,
    _MD_LINK_RE,
    _canonical,
    _digest,
    _evidence_owner,
    _input_bytes,
    _messages,
    _now,
    _slug,
    render_parts,
    sections_for_writing,
)

class WritingStage:
    """Brief building and section writing."""
    def brief(self) -> tuple[dict[str, Any], str]:
        outline = self.outline()
        map_payload = self.state["map"]
        evidence = {
            item["evidenceId"]: item for item in self.state.get("evidence") or []
        }
        page = self.page
        plan = self.task.get("plan") or {}
        lines: list[str] = []
        add = lines.append

        add(f"# {outline['h1']}")
        add("")
        add("## Page identity")
        add("")
        add(
            f"- Page working label (not the required article H1): {page.get('workingTitle') or 'not set'}"
        )
        add(f"- Target URL: {page.get('targetUrl') or 'not set'}")
        add(f"- Language: {page.get('language') or 'not set'}")
        add(f"- Page type: {page.get('pageType') or 'not set'}")
        add(f"- Main reader job: {page.get('mainReaderJob') or 'not set'}")
        add(f"- Intent boundary: {page.get('intentBoundary') or 'not set'}")
        add(f"- Page id: {self.page_id}")
        add(f"- Input snapshot: {self.snapshot_id}")
        add(f"- Planned URLs: {len(plan.get('selectedUrls') or [])}")
        add("")

        add("## Answer-first and style rules")
        add("")
        add("- Lead with the direct answer to the main query; background comes after.")
        add(
            f"- The opening paragraph runs at least {ANSWER_FIRST_MIN_CHARS} characters."
        )
        add("- One reader job per section; never drift outside the intent boundary.")
        add("- Write in the page language and keep the stated format.")
        add("- Plain concrete prose, short paragraphs, no marketing filler.")
        add(
            "- Never invent prices, first-hand experience, authors, photos or product claims."
        )
        add("- Every factual sentence must trace to an evidence address listed below.")
        add(f"- Overall intent: {outline.get('intent') or 'not stated'}")
        add(f"- Format: {outline.get('format') or 'not stated'}")

        # text-quality 1.2: жёсткие правила типа страницы — в писательский бриф.
        page_type = self.state.get("pageType") or {}
        rules = page_rules_text(
            str(page_type.get("site") or ""), str(page_type.get("page") or "")
        )
        if page_type or rules:
            add("## Page type rules")
            add("")
            add(f"- Site type: {page_type.get('site') or 'unclassified'}")
            add(f"- Page type: {page_type.get('page') or 'unclassified'}")
            intents = page_type.get("intents") or {}
            if intents:
                add(
                    "- Intent shares: "
                    + ", ".join(
                        f"{key} {round(float(value), 2)}"
                        for key, value in sorted(
                            intents.items(), key=lambda kv: -kv[1]
                        )
                    )
                )
            add(
                "- Tables, numbered lists and links to the listed sources are "
                "expected where these rules require them."
            )
            if rules:
                add("")
                add(rules)
            add("")

        # text-quality 4.1/4.2: писателя кормят телами, а не дистиллятом.
        fed_bodies = self._source_bodies_in_budget()
        if fed_bodies:
            add("## Source bodies")
            add("")
            for title, url, body in fed_bodies:
                add(f"### {title}")
                add("")
                add(f"- URL: {url}")
                add("")
                # «##» внутри тела — данные блока, а не рубрики брифа: без
                # экранирования они рвут блок, срез ремонта получает весь
                # бриф, и гвард окна убивает правку до вызова (rX-r2g).
                add(
                    "\n".join(
                        "> " + line if line.startswith("#") else line
                        for line in body.splitlines()
                    )
                )
                add("")

        add("## Selected sources")
        add("")
        for source_id in self.source_ids:
            aggregate = (self.state["assessments"].get(source_id) or {}).get(
                "aggregate"
            ) or {}
            meta = self._source_meta(source_id)
            add(f"### {source_id}")
            add("")
            add(
                f"- URL: {meta.get('finalUrl') or meta.get('requestedUrl') or 'unknown'}"
            )
            add(f"- Title: {meta.get('title') or 'untitled'}")
            add(f"- Language: {aggregate.get('language') or 'unknown'}")
            add(f"- Relevance: {aggregate.get('relevance') or 'unknown'}")
            add(f"- Body status: {aggregate.get('bodyStatus') or 'unknown'}")
            add(f"- Comparable: {aggregate.get('comparable')}")
            add(f"- Material type: {aggregate.get('materialType') or 'unknown'}")
            add(f"- Dependency: {aggregate.get('dependency') or 'unknown'}")
            add(f"- Why useful: {aggregate.get('usefulness') or 'not stated'}")
            add("")

        add("## Length rationale")
        add("")
        counts = sorted(
            len(self._body(source_id).split())
            for source_id in self.source_ids
            if (
                (self.state["assessments"].get(source_id) or {}).get("aggregate") or {}
            ).get("comparable")
            is True
        )
        if counts:
            add(f"- Comparable clean bodies: {len(counts)}")
            add(
                "- Word-count sample (min/median/max): "
                f"{counts[0]}/{counts[len(counts) // 2]}/{counts[-1]}"
            )
            add(
                f"- Source median: about {counts[len(counts) // 2]} words (reference only, not the article target)."
            )
            add("- Uncertainty: sample is small; extraction may drop text.")
        else:
            add("- No comparable body sample; length is an explicit guess.")
        add(
            "- Planned section total: about "
            f"{sum(int(item.get('targetWords') or 0) for item in outline['sections'])} words."
        )
        add("")

        add("## Sections")
        add("")
        for section in outline["sections"]:
            add(f"### {section['heading']}")
            add("")
            add(f"- Section id: {section['sectionId']}")
            add(f"- Level: H{int(section.get('level') or 2)}")
            add(f"- Reader task: {section.get('intent') or 'not stated'}")
            add(f"- Target length: about {section.get('targetWords')} words")
            add(f"- Keys: {', '.join(section.get('keys') or []) or 'none'}")
            selection = next(
                (
                    item
                    for item in outline.get("evidenceSelections") or []
                    if item.get("sectionId") == section["sectionId"]
                ),
                None,
            )
            if selection is not None:
                # text-quality 1.3: gaps — диагностика ревью, писателю не показываем.
                shown = {k: v for k, v in selection.items() if k != "gaps"}
                add("- Evidence selection: " + _canonical(shown))
            for evidence_id in section.get("evidenceIds") or []:
                item = evidence.get(evidence_id)
                if item:
                    address = (
                        f"paragraph {item['paragraphId']}"
                        if item.get("paragraphId") is not None
                        else f"block {item['blockIndex']}"
                    )
                    owner = _evidence_owner(item)
                    add(
                        f"- Evidence {evidence_id} ({item['sourceVersionId']} {address}): "
                        f"{item['quote']}" + (f" [{owner}]" if owner else "")
                    )
            add("")
            add("Examples and entities:")
            add("")
            examples = [
                evidence[evidence_id]
                for evidence_id in section.get("evidenceIds") or []
                if evidence_id in evidence
            ]
            if examples:
                for item in examples:
                    add(f"- {item.get('claimType') or 'source_claim'}: {item['quote']}")
            else:
                add("- None; this section has no resolved evidence address.")
            add("")

        add("## Product boundaries")
        add("")
        add(f"- Intent boundary: {page.get('intentBoundary') or 'not set'}")
        for exclusion in outline.get("exclusions") or []:
            add(f"- Excluded: {exclusion}")
        add("- A competitor description is not our product capability.")
        add(
            "- Product promises require our own confirmed facts; none means no promise."
        )
        add("")

        # text-quality 1.3: машинная диагностика не протекает в бриф писателя;
        # ревьюер берёт её из state (см. _self_check_context).
        text = "\n".join(lines).rstrip() + "\n"
        self.state["briefSha256"] = _digest(text)
        self.state["briefText"] = text
        self._save()
        return map_payload, text

    def _source_bodies_in_budget(self) -> list[tuple[str, str, str]]:
        """Тела источников в бюджете; comparable — по краям порядка."""
        comparable: list[tuple[str, str, str]] = []
        rest: list[tuple[str, str, str]] = []
        for source_id in self.source_ids:
            meta = self._source_meta(source_id)
            aggregate = (
                (self.state["assessments"].get(source_id) or {}).get("aggregate")
                or {}
            )
            record = (
                str(meta.get("title") or "untitled"),
                str(meta.get("finalUrl") or meta.get("requestedUrl") or "unknown"),
                self._body(source_id),
            )
            if aggregate.get("comparable") is True:
                comparable.append(record)
            else:
                rest.append(record)
        # lost-in-the-middle: сравнимые тела — первым и последним.
        ordered = comparable[:1] + rest + comparable[1:]
        if not ordered:
            return []
        share = max(2000, SOURCE_FEED_CHARS // len(ordered))
        result: list[tuple[str, str, str]] = []
        for title, url, body in ordered:
            if len(body) > share:
                body = body[:share].rstrip() + "\n...[truncated]"
            result.append((title, url, body))
        return result

    def _bodies_are_truncated(self) -> bool:
        """Есть ли в брифе усечённые тела: только тогда писатель зовёт ретрив."""
        return any(
            body.rstrip().endswith("...[truncated]")
            for _title, _url, body in self._source_bodies_in_budget()
        )

    def _retrieved_chunks(self, queries: list[str]) -> tuple[str, int]:
        """Чанки полных тел по словам запроса, с провенансом [title, offset]."""
        words = {
            _lemma(word)
            for query in queries
            for word in re.findall(r"[^\W\d_]{3,}", str(query).lower())
        }
        if not words:
            return "", 0
        chunks: list[str] = []
        spent = 0
        for source_id in self.source_ids:
            meta = self._source_meta(source_id)
            title = str(meta.get("title") or "untitled")
            body = self._body(source_id)
            tokens = [
                (match.start(), _lemma(match.group(0)))
                for match in re.finditer(r"[^\W\d_]{3,}", body.lower())
            ]
            for offset, lemma in tokens:
                if lemma not in words:
                    continue
                start = max(0, offset - RETRIEVE_WINDOW)
                chunk = body[start : offset + RETRIEVE_WINDOW].strip()
                if not chunk or spent + len(chunk) > RETRIEVE_CHARS:
                    continue
                chunks.append(f"[{title}, {start}]\n{chunk}")
                spent += len(chunk)
                if len(chunks) >= RETRIEVE_CHUNKS_MAX:
                    return "\n\n".join(chunks), len(chunks)
        return "\n\n".join(chunks), len(chunks)

    def _allowed_links(self) -> set[str]:
        plan = self.task.get("plan") or {}
        allowed = {str(url) for url in plan.get("selectedUrls") or []}
        target = str(self.page.get("targetUrl") or "")
        if target:
            allowed.add(target)
        # text-quality 4: читателю разрешены ссылки на скачанные источники.
        for source_id in self.source_ids:
            meta = self._source_meta(source_id)
            for key in ("finalUrl", "requestedUrl"):
                url = str(meta.get(key) or "")
                if url and url not in ("unknown", "None"):
                    allowed.add(url)
        return allowed

    def _outline_anchors(self) -> set[str]:
        outline = self.state.get("outline") or {}
        anchors = set()
        for item in outline.get("sections") or []:
            heading = _slug(str(item.get("heading") or ""))
            if heading:
                anchors.add(heading)
        return anchors

    def _fragment(self, source_id: str, start: int) -> str:
        """Reopen a bounded fragment near an evidence address."""
        body = self._body(source_id)
        begin = max(0, int(start))
        return body[begin : begin + FRAGMENT_CHARS].strip()

    def _drop_repeated_headings(self) -> None:
        """Тело раздела не повторяет заголовок, который печатает сборка."""
        records = self.state.get("sections") or {}
        dropped = False
        for section in (self.state.get("outline") or {}).get("sections") or []:
            record = records.get(str(section.get("sectionId") or ""))
            if isinstance(record, dict) and str(record.get("text") or "").strip():
                text = str(record["text"])
                trimmed = self._body_without_heading(section, text)
                if trimmed != text:
                    record["text"] = trimmed
                    dropped = True
        if dropped:
            # Сборка печатает заголовок: без пересборки кеш вычитки видит старый дубль
            # и правка получает замечание к тексту, которого в разделе уже нет.
            self.state["draft"] = self._partial_draft()
            self._save()

    def _body_without_heading(self, section: dict[str, Any], text: str) -> str:
        """Drop a body heading that is not deeper than the one assembly prints."""
        match = _LEADING_HEADING_RE.match(text)
        if match and len(match.group(1)) <= int(section.get("level") or 2):
            return text[match.end() :].strip()
        return text

    def _validate_section(self, section: dict[str, Any], text: str) -> None:
        """EX-05: серверная проверка структуры/ссылок до принятия секции."""
        section_id = str(section.get("sectionId") or "")
        if re.search(r"^#\s+\S", text, re.MULTILINE):
            raise AuthoringBlocked(f"section {section_id} carries a stray H1 heading")
        own_slug = _slug(str(section.get("heading") or ""))
        body_slugs = {_slug(value) for value in _HEADING_LINE_RE.findall(text)}
        if own_slug and own_slug in body_slugs:
            raise AuthoringBlocked(
                f"section {section_id} repeats its own heading in the body"
            )
        anchors = self._outline_anchors()
        allowed = self._allowed_links()
        for target in _MD_LINK_RE.findall(text):
            link = target.strip()
            if link.startswith("#"):
                if _slug(link[1:]) not in anchors:
                    raise AuthoringBlocked(
                        f"section {section_id} links to an unknown anchor: {link}"
                    )
            elif link not in allowed:
                raise AuthoringBlocked(
                    f"section {section_id} links to a non-selected URL: {link}"
                )

    def sections(self) -> str:
        if self.task.get("goal") != "draft":
            raise AuthoringError("sections are only for a commissioned draft")
        if not (self.task.get("plan") or {}).get("commissionDraft"):
            raise AuthoringError("draft was not commissioned")
        outline = self.outline()
        _, internal_brief = self.brief()
        # QA17: a corrected brief re-registered through the supported service
        # path is an input to the sections; a changed registered version must
        # rewrite the affected sections instead of reusing the internal brief.
        registered = self._registered_brief_view()
        brief = registered["text"] if registered else internal_brief
        evidence = {
            item["evidenceId"]: item for item in self.state.get("evidence") or []
        }
        publication = outline["sections"]
        writing = sections_for_writing(
            publication,
            outline.get("writeOrder", [item.get("sectionId") for item in publication]),
        )

        def section_binding(section: dict[str, Any]) -> str:
            return _digest(
                _canonical(
                    {
                        "brief": _digest(brief),
                        "map": _digest(_canonical(self.state["map"])),
                        "evidence": _digest(
                            _canonical(self.state.get("evidence") or [])
                        ),
                        "registered": registered
                        and {
                            key: registered[key]
                            for key in (
                                "briefVersionId",
                                "briefDigest",
                                "mapVersionId",
                                "mapDigest",
                            )
                        },
                        "section": section,
                        "promptVersion": self.prompt_version,
                    }
                )
            )

        # Признак усечения тел один на прогон: тела читаются с диска.
        truncated_bodies = self._bodies_are_truncated()
        accepted: list[str] = []
        accepted_records = {
            section["sectionId"]: self.state["sections"][section["sectionId"]]
            for section in writing
            if isinstance(self.state["sections"].get(section["sectionId"]), dict)
            and self.state["sections"][section["sectionId"]].get("bindingDigest")
            == section_binding(section)
            and str(
                self.state["sections"][section["sectionId"]].get("text") or ""
            ).strip()
        }
        for section in writing:
            section_id = section["sectionId"]
            input_digest = _digest(
                _canonical(
                    {
                        "brief": _digest(brief),
                        "map": _digest(_canonical(self.state["map"])),
                        "evidence": _digest(
                            _canonical(self.state.get("evidence") or [])
                        ),
                        "registered": (
                            {
                                "briefVersionId": registered["briefVersionId"],
                                "briefDigest": registered["briefDigest"],
                                "mapVersionId": registered["mapVersionId"],
                                "mapDigest": registered["mapDigest"],
                            }
                            if registered
                            else None
                        ),
                        "section": section,
                        "previous": accepted,
                        # A revision round must rewrite, not reuse the answer
                        # that the review just rejected.
                        "revision": list(self.state.get("revisionNotes") or []),
                        "promptVersion": self.prompt_version,
                    }
                )
            )
            binding_digest = section_binding(section)
            previous = self.state["sections"].get(section_id)
            if previous and (
                previous.get("bindingDigest") == binding_digest
                or (
                    not previous.get("bindingDigest")
                    and previous.get("inputDigest") == input_digest
                )
            ):
                accepted.append(str(previous["text"]))
                accepted_records[section_id] = previous
                continue
            evidence_lines = [
                f"{evidence_id} [{item['sourceVersionId']} "
                + (
                    f"paragraph {item['paragraphId']}"
                    if item.get("paragraphId") is not None
                    else f"block {item['blockIndex']}"
                )
                + f"]: {item['quote']}"
                for evidence_id in section.get("evidenceIds") or []
                if (item := evidence.get(evidence_id))
            ]
            fragments = []
            for evidence_id in section.get("evidenceIds") or []:
                item = evidence.get(evidence_id)
                if item:
                    fragment = self._fragment(
                        item["sourceVersionId"], int(item["start"]) - BLOCK_EXCERPT
                    )
                    if fragment:
                        fragments.append(f"[{evidence_id}]\n{fragment}")
            boundaries = "; ".join(
                [str(self.page.get("intentBoundary") or "").strip()]
                + [str(value) for value in self.state["map"].get("exclusions") or []]
            ).strip("; ")
            target_words = int(section.get("targetWords") or 300)
            revision = list(self.state.get("revisionNotes") or [])
            row_by_id = {
                row.get("rowId"): row for row in self.snapshot.get("rows") or []
            }
            assigned = [
                {**row_by_id[item["rowId"]], "reason": item.get("reason")}
                for item in self.state["map"].get("queries") or []
                if item.get("disposition") == f"section:{section_id}"
                and item.get("rowId") in row_by_id
            ]
            selection = next(
                (
                    item
                    for item in self.state["map"].get("evidenceSelections") or []
                    if item.get("sectionId") == section_id
                ),
                None,
            )
            # 6.1: срез зарегистрированного брифа вокруг этого H2 — глобальные и
            # ручные требования сохраняются целиком (см. _brief_slice).
            brief_slice = self._brief_slice(section["heading"], brief)
            reopened = "\n\n".join(fragments) or "none"
            # Measured on r5: 361 rows of one section weigh 89 KB of a 152 KB
            # request, and the section needs its keys, not the row records.
            assigned_block = "Assigned query rows: " + _canonical(assigned)
            assigned_short = "Assigned query rows: " + _canonical(
                [str(row.get("text") or "") for row in assigned]
            )
            user_text = "\n".join(
                [
                    f"Article H1: {outline['h1']}",
                    f"Overall intent: {outline.get('intent') or 'not stated'}",
                    "Reader task: " + _canonical(self.state.get("readerIntent") or {}),
                    f"Page language: {self.page.get('language') or 'unknown'}",
                    f"Page type: {self.page.get('pageType') or 'unknown'}",
                    f"Section: {section['heading']}",
                    f"Publication position: {publication.index(section) + 1} of {len(publication)}",
                    f"Section role: {section.get('intent') or 'not stated'}",
                    f"Keys to cover: {', '.join(section.get('keys') or []) or 'none'}",
                    assigned_block,
                    "Evidence selection: " + _canonical(selection),
                    f"Volume range: {max(1, int(target_words * 0.6))}-"
                    f"{int(target_words * 1.5)} words",
                    f"Product boundaries: {boundaries or 'not stated'}",
                    "Brief requirements:",
                    brief_slice,
                    "Evidence addresses:",
                    "\n".join(evidence_lines) or "none",
                    "Reopened source fragments:",
                    reopened,
                    (
                        "Accepted previous sections for continuity:\n"
                        + render_parts(
                            [
                                item
                                for item in publication
                                if item["sectionId"] in accepted_records
                                and item["sectionId"] != section_id
                            ],
                            accepted_records,
                        )
                        if accepted_records
                        else ""
                    ),
                    (
                        "Review findings that THIS section must fix. Resolve a "
                        "contradiction by stating the difference in the source and "
                        "the plan/billing detail it depends on, never by dropping the "
                        "topic; remove an unsupported promise instead of weakening "
                        "it into a general claim. Attribute every capability to the "
                        "named app it comes from, never to 'the software' in general, "
                        "and do not repeat a whole sentence an accepted section "
                        "already used:\n" + "\n".join(f"- {note}" for note in revision)
                        if revision
                        else ""
                    ),
                ]
            )
            instruction = (
                "Write only the markdown body of this one section. Lead with the "
                "direct answer and cover the keys naturally. Include at least one "
                "assigned key verbatim in the body so its lexical coverage is explicit. "
                "The source bodies in the brief and the quotes under Evidence "
                "addresses authorize factual claims: use any fact stated there and "
                "name its source page. Do not invent facts beyond them. Never "
                "state that a source does not describe, show or spell something "
                "out: against the full bodies such denials are usually false. "
                "Write only what the cited bodies and quotes do say, or leave "
                "the claim out. Do not add a heading "
                "for this section. Do not reuse a full sentence from accepted "
                "previous sections; avoid restating their explanations. Do not invent "
                "product facts, prices, links or first-hand experience. Return "
                '{"text":"markdown body"}.'
            )
            # text-quality 4.3: усечённые тела — писатель может догрести чанки.
            if truncated_bodies:
                instruction += (
                    " If you need facts not present in the truncated bodies, add "
                    f"lines `RETRIEVE: <query>` (at most {RETRIEVE_CHUNKS_MAX}) "
                    "before the JSON."
                )
            # Модель рассуждает вслух: телу раздела нужен запас и на это.
            budget = max(8192, target_words * 3)

            def build(level: int) -> str:
                # Дубли фактуры (фрагмент уже дан в addresses) уходят первыми,
                # затем подробности строк: разделу нужны ключи, не записи.
                text = user_text
                if level >= 1:
                    text = text.replace("Reopened source fragments:\n" + reopened, "")
                if level >= 2:
                    text = text.replace(assigned_block, assigned_short)
                if retrieved_block:
                    text += "\n\nRETRIEVED CHUNKS:\n" + retrieved_block
                return text

            limited = self._output_limit(budget, "section")
            retrieved_block = ""
            for attempt in range(SECTION_ATTEMPTS):
                attempt_instruction = (
                    instruction
                    if attempt == 0
                    else instruction
                    + f" Stay within {int(target_words * 1.5)} words; a longer "
                    "answer is cut off and unusable."
                )
                try:
                    payload = self._call(
                        "section",
                        attempt_instruction,
                        self._bounded_section_text(
                            "section", attempt_instruction, build, output=limited
                        ),
                        max_output_tokens=limited,
                    )
                    break
                except AuthoringResponseError as exc:
                    # A cut section is recoverable: ask again for a shorter body
                    # instead of discarding every accepted section before it.
                    if "truncated" not in str(exc) or attempt + 1 >= SECTION_ATTEMPTS:
                        raise
            # text-quality 4.3: писатель попросил чанки — один повтор с ними.
            queries = RETRIEVE_LINE_RE.findall(self._last_response_text or "")[
                :RETRIEVE_CHUNKS_MAX
            ]
            if queries and not retrieved_block:
                retrieved_block, chunk_count = self._retrieved_chunks(queries)
                metrics = self.state.setdefault("runMetrics", {}).setdefault(
                    "retriev", {"queries": 0, "chunks": 0}
                )
                metrics["queries"] = int(metrics.get("queries") or 0) + len(queries)
                metrics["chunks"] = int(metrics.get("chunks") or 0) + chunk_count
                if retrieved_block:
                    # Обрезанный повтор не должен ронять прогон: первый ответ
                    # с RETRIEVE уже разобран, его тело и есть раздел.
                    try:
                        payload = self._call(
                            "section",
                            instruction,
                            self._bounded_section_text(
                                "section", instruction, build, output=limited
                            ),
                            max_output_tokens=limited,
                        )
                    except AuthoringResponseError as exc:
                        if "truncated" not in str(exc):
                            raise
                        retrieved_block = ""
            text = self._body_without_heading(
                section, str(payload.get("text") or "").strip()
            )
            if not text:
                raise AuthoringBlocked(f"section {section_id} is empty")
            self._validate_section(section, text)
            self.state["sections"][section_id] = {
                "inputDigest": input_digest,
                "bindingDigest": binding_digest,
                "text": text,
                "acceptedAt": _now(),
            }
            self._save()
            accepted.append(text)
            accepted_records[section_id] = self.state["sections"][section_id]
        draft = (
            f"# {outline['h1']}\n\n"
            + render_parts(publication, accepted_records)
            + "\n"
        )
        self.state["draft"] = draft
        self._save()
        return draft

    def _read_version_text(self, version_id: str) -> str:
        """Read an immutable version to its end (QA17: no 4000-char truncation)."""
        parts: list[str] = []
        offset = 0
        while True:
            chunk = self.artifacts.read_content(version_id, offset=offset)
            parts.append(str(chunk.get("content") or ""))
            next_offset = chunk.get("nextOffset")
            if chunk.get("done") or not next_offset:
                break
            offset = int(next_offset)
        return "".join(parts)

    def _registered_brief_view(self) -> dict[str, Any] | None:
        """Latest registered brief (+ map) as the authoritative input (QA17).

        Both bodies are read to the end so a long registered brief is never
        silently truncated to one page.  The map payload is returned too, so a
        corrected registered map drives sections and the self-check.
        """
        try:
            view = self.artifacts.read_page(
                self.page_id,
                input_snapshot_id=self.snapshot_id,
                task_id=self.task_id,
            )
            latest = view.get("latest") or {}
            brief_meta = latest.get("brief")
            map_meta = latest.get("map")
            if not brief_meta or not map_meta:
                return None
            text = self._read_version_text(str(brief_meta["artifactVersionId"]))
            map_payload = json.loads(
                self._read_version_text(str(map_meta["artifactVersionId"]))
            )
            if not isinstance(map_payload, dict):
                return None
            return {
                "briefVersionId": brief_meta.get("artifactVersionId"),
                "briefDigest": brief_meta.get("contentDigest"),
                "mapVersionId": map_meta.get("artifactVersionId"),
                "mapDigest": map_meta.get("contentDigest"),
                "text": text,
                "map": map_payload,
                "briefMeta": brief_meta,
                "mapMeta": map_meta,
            }
        except (ContentError, KeyError, TypeError, ValueError):
            return None

    def _confirmed_product_facts(self) -> list[dict[str, Any]]:
        """KA-AUTO-04: только собственное подтверждённое продуктовое доказательство."""
        return [
            item
            for item in self.state.get("evidence") or []
            if str(item.get("claimType") or "") == "product_fact"
        ]

    def _self_check_context(self, subject: str) -> str:
        """KA-AUTO-04: self-check получает бриф, диспозиции, факты и запреты."""
        map_payload = self.state.get("map") or {}
        outline = self.state.get("outline") or {}
        # Правила типа — контракт писателя: ревьюеру они не нужны, а контекст
        # вычитки не должен пересекать границу куска из-за них.
        # Тела подтверждает факт-чек своими SOURCE BODIES: в контексте
        # ручной вычитки они лишь дублируют цитаты и рвут байтовый лимит.
        brief_text = _drop_rules_block(
            _drop_source_bodies(str(self.state.get("briefText") or ""))
        )
        lines = [
            "ARTICLE UNDER REVIEW:",
            subject or "(empty)",
            "",
            "BRIEF REQUIREMENTS:",
            "(same text as ARTICLE UNDER REVIEW)"
            if subject == brief_text
            else brief_text or "(no brief text recorded)",
            "",
            "QUERY DISPOSITIONS:",
            json.dumps(
                map_payload.get("queries") or outline.get("queries") or [],
                ensure_ascii=False,
            ),
            "",
            "SNAPSHOT RESULT ROWS (identity and text of every scoped row):",
            json.dumps(
                [
                    {
                        "rowId": row.get("rowId"),
                        "phraseId": row.get("phraseId"),
                        "tab": row.get("tab"),
                        "tabId": row.get("tabId"),
                        "text": row.get("text"),
                        "masterText": row.get("masterText"),
                    }
                    for row in self.snapshot.get("rows") or []
                ],
                ensure_ascii=False,
            ),
            "",
            "ALLOWED FACTS (claim type, declared type and any demotion):",
            json.dumps(
                [
                    {
                        "evidenceId": item.get("evidenceId"),
                        "sourceVersionId": item.get("sourceVersionId"),
                        "claimType": item.get("claimType"),
                        "declaredClaimType": item.get("declaredClaimType"),
                        "demotionReason": item.get("demotionReason"),
                        "quote": item.get("quote"),
                    }
                    for item in self.state.get("evidence") or []
                ],
                ensure_ascii=False,
            ),
            "",
            "CORPUS LIMITATIONS AND SECTION GAPS (reviewer-only, never article text):",
            *(
                f"- limitation {item.get('kind')}: {item.get('reason')}"
                for item in map_payload.get("limitations") or []
            ),
            *(
                f"- section {item.get('sectionId')}: {gap}"
                for item in map_payload.get("evidenceSelections") or []
                for gap in item.get("gaps") or []
            ),
            "",
            "PRODUCT PROHIBITIONS:",
            "- A competitor description is not our product capability.",
            "- Product promises require our own confirmed facts; none means no promise.",
            f"- Intent boundary: {self.page.get('intentBoundary') or 'not set'}",
        ]
        for exclusion in map_payload.get("exclusions") or []:
            lines.append(f"- Excluded: {exclusion}")
        lines += [
            "",
            "CONFIRMED OWN PRODUCT FACTS:",
            json.dumps(self._confirmed_product_facts(), ensure_ascii=False),
            "",
            "AVAILABLE SOURCE FRAGMENTS:",
        ]
        fragments = [
            f"[{read.get('sourceVersionId')} block {index}] {block}"
            for read in map_payload.get("reads") or []
            for index, block in enumerate(read.get("blocks") or [])
        ]
        lines.append("\n".join(fragments) or "none")
        return "\n".join(lines)

    # --- согласованный срез брифа ----------------------------------------

    @staticmethod
    def _brief_blocks(brief: str) -> list[tuple[str, str]]:
        blocks: list[tuple[str, list[str]]] = []
        for line in (brief or "").splitlines():
            if line.startswith("## "):
                blocks.append((line[3:].strip(), [line]))
            elif blocks:
                blocks[-1][1].append(line)
            else:
                blocks.append(("", [line]))
        return [(title, "\n".join(lines)) for title, lines in blocks]

    @staticmethod
    def _brief_subsections(text: str) -> list[tuple[str, str]]:
        subs: list[tuple[str, list[str]]] = []
        for line in text.splitlines():
            if line.startswith("### "):
                subs.append((line[4:].strip(), [line]))
            elif subs:
                subs[-1][1].append(line)
        return [(title, "\n".join(lines)) for title, lines in subs]

    def _brief_slice(self, heading: str, brief: str) -> str:
        """Срез брифа для одного H2: глобальные и ручные требования целиком."""
        kept: list[str] = []
        found = False
        for title, text in self._brief_blocks(brief):
            if title in BRIEF_GLOBAL_BLOCKS or title in BRIEF_OPTIONAL_BLOCKS:
                kept.append(text.rstrip())
            elif title in BRIEF_DROPPED_BLOCKS:
                continue
            elif not title:
                kept.append(text.rstrip())
            elif title == BRIEF_SECTION_BLOCK:
                match = [
                    block
                    for name, block in self._brief_subsections(text)
                    if name == heading
                ]
                if not match:
                    return brief
                found = True
                kept.append("## " + BRIEF_SECTION_BLOCK + "\n\n" + match[0].strip())
            else:
                # Незнакомая рубрика — ручное требование: отдаём полный бриф.
                return brief
        if not found:
            return brief
        return "\n\n".join(kept).rstrip() + "\n"

    # --- измеренная вложимость запроса раздела ----------------------------

    def _prompt_fits(
        self, stage: str, instruction: str, text: str, output: int
    ) -> tuple[bool, int, int]:
        messages = _messages(stage, instruction, text)
        profile = getattr(self.transport, "profile", None)
        counter = getattr(self.transport, "count_input_tokens", None)
        tokens = (
            int(counter(messages, max_output_tokens=output)) if callable(counter) else 0
        )
        wire_bytes = _input_bytes(messages, profile, output)
        if profile is None:
            return True, tokens, wire_bytes
        return fits_call(profile, tokens, output), tokens, wire_bytes

    def _bounded_section_text(
        self, stage: str, instruction: str, build: Any, *, output: int
    ) -> str:
        """Сначала дубли фактуры и подробности строк, затем причина."""
        levels = (0, 1, 2)
        for level in levels:
            text = build(level)
            fits, tokens, wire_bytes = self._prompt_fits(
                stage, instruction, text, output
            )
            if fits:
                return text
            if level == levels[-1]:
                raise AuthoringBlocked(
                    f"{stage}: required bodies do not fit the model window: "
                    f"input={tokens} tokens, output={output}, bytes={wire_bytes}; "
                    "shorten the brief or split the section"
                )
        raise AuthoringBlocked(f"{stage}: required bodies do not fit the model window")
