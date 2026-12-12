"""Review/repair stage of the authoring pipeline, split verbatim from content_authoring."""


from __future__ import annotations

import copy
import re
import statistics

from .content_llm import LLMProfile, input_budget
from typing import Any, Mapping

from .content_authoring_common import (
    ANSWER_FIRST_MIN_CHARS,
    AuthoringBlocked,
    AuthoringError,
    AuthoringResponseError,
    AuthoringVersionMismatch,
    KEYWORD_DENSITY_FLOOR,
    KEYWORD_DENSITY_TOLERANCE,
    READING_VERSION,
    REVIEW_RULE_VERSION,
    SECTION_ATTEMPTS,
    SOURCE_FEED_CHARS,
    STOPWORDS,
    WATER_DENSITY_TOLERANCE,
    WATER_MIN_WORDS,
    STAGE_VERSIONS,
    VERDICT_OUTPUT_TOKENS,
    VERSION_DERIVED_DEFAULTS,
    _CONDITIONAL_PREFIX_RE,
    _EXPERIENCE_RE,
    _PRICE_RE,
    _PRODUCT_PROMISE_RE,
    _SENTENCE_SPLIT_RE,
    _canonical,
    _digest,
    _drop_source_bodies,
    _evidence_owner,
    _input_bytes,
    _mentions,
    _messages,
    _now,
    _review_brief,
    _slug,
    render_parts,
)

def _self_check_input_bytes() -> int:
    # SELF_CHECK_INPUT_BYTES: тесты патчат keyassort.content_authoring, читаем динамически.
    import keyassort.content_authoring
    return keyassort.content_authoring.SELF_CHECK_INPUT_BYTES


def _names_a_product(text: str, names: list[str]) -> bool:
    return any(
        re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE) for name in names
    )


_LATIN_ENDINGS = ("ies", "es", "s", "ing", "ed")
_CYRILLIC_ENDINGS = (
    "иями", "ями", "ами", "иях", "их", "ах", "ях", "ов", "ев", "ой", "ей",
    "ый", "ий", "ая", "яя", "ое", "ее", "ые", "ие", "ими", "ыми", "ого",
    "его", "ому", "ему", "ую", "юю", "ем", "ом", "ам", "ям", "у", "ю",
    "е", "ы", "и", "а", "я", "ь",
)


_CYRILLIC_SCRIPT_RE = re.compile(r"[а-яё]")


def _lemma(word: str) -> str:
    """Нормальная форма для счёта плотности: усечение окончаний без словаря.

    Письмо слова выбирает список окончаний: кириллица — падежные, латиница —
    множественное и глагольные. Морфологическая точность не нужна: статья,
    источники и запросы считаются одним правилом, сходимость форм важнее
    правильности основы; язык страницы не требуется, покрываются любые языки
    этих двух письменностей. -ies сводится к -y (agencies→agency), иначе
    множественное осталось бы отдельным словом от исходной формы.
    shortcut: грубые списки окончаний, живой прогон покажет, что уточнить.
    """
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    if _CYRILLIC_SCRIPT_RE.search(word):
        endings, keep = _CYRILLIC_ENDINGS, 3
    else:
        endings, keep = _LATIN_ENDINGS, 4
    while len(word) > keep:
        ending = next((e for e in endings if word.endswith(e)), None)
        if ending is None or len(word) - len(ending) < keep:
            break
        word = word[: -len(ending)]
    return word


def _word_tokens(text: str) -> list[str]:
    return [_lemma(word) for word in re.findall(r"[^\W\d_]+", text.lower())]


def _keyword_density(
    draft: str, bodies: list[str], phrases: list[str]
) -> dict[str, dict[str, Any]]:
    """Плотность монослов запроса (на 1000 слов) против медианы источников."""
    words = {
        _lemma(word)
        for phrase in phrases
        for word in re.findall(r"[^\W\d_]{4,}", str(phrase).lower())
    }
    article_tokens = _word_tokens(draft)
    total = max(1, len(article_tokens))
    source_tokens = [_word_tokens(body) for body in bodies]
    stats: dict[str, dict[str, Any]] = {}
    for word in words:
        count = article_tokens.count(word)
        if not count:
            continue
        densities = [
            1000 * tokens.count(word) / max(1, len(tokens))
            for tokens in source_tokens
        ]
        base = statistics.median(densities) if densities else 0.0
        article = 1000 * count / total
        stats[word] = {
            "count": count,
            "article": round(article, 1),
            "base": round(base, 1),
            # Нулевая база: кратность не считается, только абсолютный минимум.
            "ratio": round(article / base, 1) if base > 0 else None,
        }
    return stats


def _density_overload(stats: Mapping[str, Any]) -> dict[str, Any]:
    """Слова сверх нормы: строго выше толерантности или нулевая база с минимумом."""
    return {
        word: entry
        for word, entry in stats.items()
        if int(entry["count"]) >= KEYWORD_DENSITY_FLOOR
        and (entry["ratio"] is None or float(entry["ratio"]) > KEYWORD_DENSITY_TOLERANCE)
    }



_LEAK_RE = re.compile(
    r"\((?:e\d+)\)|исходн\w*\s+карт\w*|редакционн\w*\s+обзор\w*|evidence\s+address",
    re.IGNORECASE,
)


def _leak_findings(
    draft: str, sections: list, records: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Протечка реестра в читательский текст: маркеры (eN) и словарь ревью.

    Находка, а не deterministic-issue: чинится правкой, не блокировкой.
    draft печатается целиком ниже; адрес секции берётся из records.
    """
    del draft
    findings: list[dict[str, Any]] = []
    for section in sections:
        sid = str(section.get("sectionId") or "")
        text = str((records.get(sid) or {}).get("text") or "")
        match = _LEAK_RE.search(text)
        if not match:
            continue
        start = text.rfind("\n\n", 0, match.start()) + 2
        end = text.find("\n\n", match.start())
        paragraph = text[start : end if end != -1 else len(text)].strip()
        sentence = (_SENTENCE_SPLIT_RE.split(paragraph)[0] or "")[:200]
        findings.append(
            {
                "sectionId": sid,
                "kind": "leak",
                "evidenceIds": [],
                "sentence": sentence,
                "problem": (
                    "Registry language leaked into reader text: '"
                    + match.group().strip()
                    + "'. Remove evidence markers and registry vocabulary; "
                    "the reader must not see internal addresses or corpus "
                    "limitations."
                ),
            }
        )
    return findings


_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")
_FACT_MARKER_RE = re.compile(
    r"\d|https?://|www\.|[₽$€£]|руб|тыс|млн|млрд|usd|eur",
    re.IGNORECASE,
)


def _paragraphs(text: str) -> list[str]:
    return [part.strip() for part in _PARAGRAPH_SPLIT_RE.split(text) if part.strip()]


def _lexical_density(text: str) -> float:
    """Доля знаменательных слов (Ure): контент-слова после лемматизации."""
    tokens = _word_tokens(text)
    if not tokens:
        return 1.0
    content = sum(1 for token in tokens if token not in STOPWORDS)
    return content / len(tokens)


def _median_density(text: str) -> float | None:
    values = sorted(
        _lexical_density(paragraph)
        for paragraph in _paragraphs(text)
        if len(paragraph.split()) >= WATER_MIN_WORDS
    )
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2


class ReviewStage:
    """Auto review, self-check and draft repair."""
    def _review_common(self) -> list[Any]:
        return [
            self._project_key(),
            self.task_id,
            self.snapshot_id,
            self.prompt_version,
            REVIEW_RULE_VERSION,
            self._review_profile_binding(),
        ]

    def _fact_requirements(self, brief: str, intent: Any) -> dict[str, Any]:
        return {
            "brief": brief,
            "intentBoundary": str(self.page.get("intentBoundary") or ""),
            "exclusions": list((self.state.get("map") or {}).get("exclusions") or []),
            "readerIntent": intent,
        }

    @staticmethod
    def _fact_inputs(
        section: dict[str, Any], by_id: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        fields = (
            "evidenceId",
            "quote",
            "claimType",
            "product",
            "tariff",
            "publisher",
            "sourceRole",
            "speaker",
            "heading",
            "cardStart",
            "cardEnd",
            "capturedAt",
            "effectiveDate",
            "conditions",
            "sourceVersionId",
            "paragraphId",
            "blockIndex",
            "start",
            "end",
        )
        return [
            {field: by_id[eid].get(field) for field in fields}
            for eid in section.get("evidenceIds") or []
            if eid in by_id
        ]

    # --- совместимость версий ---------------------------------------------

    def _reading_compatible(self, recorded: Mapping[str, Any]) -> bool:
        if str(recorded.get("reading") or "") != READING_VERSION:
            return False
        digests = {sid: _digest(self._ready_body(sid)) for sid in self.source_ids}
        checkpoints = self.state.get("checkpoints") or {}
        if not digests or not checkpoints:
            return False
        if set(checkpoints) != set(digests):
            return False
        return all(
            (checkpoints.get(sid) or {}).get("bodySha256") == digest
            and bool((checkpoints.get(sid) or {}).get("complete"))
            for sid, digest in digests.items()
        )

    def _compatibility_report(self) -> dict[str, Any]:
        change = self.state.get("versionChange") or {}
        if not change:
            return {
                "changed": False,
                "promptVersion": self.prompt_version,
                "previousPromptVersion": self.prompt_version,
                "readingCompatible": True,
                "reusable": [],
                "requiresRecompute": [],
                "reason": "no version change",
                "digest": _digest("no-version-change"),
            }
        recorded = {
            key: str(value)
            for key, value in (change.get("previousStageVersions") or {}).items()
            if isinstance(value, str)
        }
        reading_ok = self._reading_compatible(recorded)
        report = {
            "changed": True,
            "promptVersion": self.prompt_version,
            "previousPromptVersion": str(change.get("previousPromptVersion") or ""),
            "readingCompatible": reading_ok,
            "reusable": ["reading"] if reading_ok else [],
            "requiresRecompute": (
                ["ranking", "draft", "review"]
                if reading_ok
                else ["reading", "evidence", "ranking", "draft", "review"]
            ),
            "reason": (
                "ranking or review contract changed; reading is provably compatible"
                if reading_ok
                else "reading contract or source bodies changed"
            ),
        }
        report["digest"] = _digest(_canonical(report))
        return report

    def _ensure_version_compatibility(self) -> dict[str, Any]:
        """Локальная проверка до первой платной операции; отказ ничего не стирает."""
        report = self._compatibility_report()
        if not report.get("changed"):
            return report
        approval = str((self.task.get("plan") or {}).get("versionApproval") or "")
        if approval != report["digest"]:
            raise AuthoringVersionMismatch(report)
        self.state.pop("versionChange", None)
        # Копия: кэш выборок пишет в state на месте, общая константа модуля
        # иначе копит выборки чужих задач.
        self.state.update(copy.deepcopy(VERSION_DERIVED_DEFAULTS))
        if not report["readingCompatible"]:
            self.state["checkpoints"] = {}
            self.state["assessments"] = {}
            self.state["evidence"] = []
        self.state["stageVersions"] = dict(STAGE_VERSIONS)
        self.state["versionApproved"] = report["digest"]
        self._save()
        report["approved"] = True
        return report

    def _review_profile_binding(self) -> str:
        plan = self.task.get("plan") or {}
        profile = getattr(self.transport, "profile", None)
        actual = profile.nonsecret() if isinstance(profile, LLMProfile) else None
        return _digest(_canonical([plan.get("llmProfileDigest"), actual]))

    def _review_auto_draft(self, artifact_ids: list[str]) -> dict[str, Any]:
        outline = self.state.get("outline") or {}
        sections = outline.get("sections") or []
        records = self.state.get("sections") or {}
        draft = str(self.state.get("draft") or "")
        evidence = self._validated_map_evidence()
        if not isinstance(evidence, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("evidenceId"), str)
            for item in evidence
        ):
            raise AuthoringBlocked("registered evidence is invalid")
        by_id = {item["evidenceId"]: item for item in evidence}
        if len(by_id) != len(evidence):
            raise AuthoringBlocked("registered evidence contains duplicate IDs")
        intent = self.state.get("readerIntent") or {}
        brief = str(self.state.get("briefText") or "")
        attempt = self.state.get("repairAttempt") or {}
        changed: dict[str, str] = {}
        if attempt.get("inputArtifactIds") == artifact_ids[:2] and attempt.get(
            "draftDigest"
        ) == _digest(draft):
            changed = {
                sid: records[sid]["text"]
                for sid in attempt.get("sectionIds") or []
                if sid in records
            }
        deterministic = self._deterministic_checks()
        binding = _digest(
            _canonical(
                [
                    self.task_id,
                    self.snapshot_id,
                    self.prompt_version,
                    REVIEW_RULE_VERSION,
                    self._review_profile_binding(),
                    artifact_ids,
                    draft,
                    sections,
                    evidence,
                    intent,
                    brief,
                    changed,
                    deterministic,
                ]
            )
        )
        previous = self.state.get("selfCheck") or {}
        if previous.get("inputDigest") == binding:
            return previous
        # Тошнота считается до пречека: структурная блокировка не должна
        # прятать плотность с табло и из манифеста (rX-r3c: строки «Тошнота»
        # не было, потому что пречек сработал раньше подсчёта).
        density_findings = self._density_findings(draft, sections, records)
        # Протечки реестра — дефект рядом с тошнотой: чинится, не блокирует.
        local_findings = (
            density_findings
            + _leak_findings(draft, sections, records)
            + self._structure_findings(draft, sections)
            + self._repetition_findings(sections, records)
            + self._water_findings(draft, sections, records)
        )
        if deterministic.get("issues"):
            checks = {
                "schemaVersion": 1,
                "pageId": self.page_id,
                "inputSnapshotId": self.snapshot_id,
                "taskId": self.task_id,
                "result": "blocked",
                "note": "deterministic preflight",
                "issues": list(deterministic["issues"]),
                "findings": local_findings,
                "repairable": False,
                "artifactVersionIds": list(artifact_ids),
                "factChecks": [],
                "phases": 0,
                "inputDigest": binding,
                "deterministic": deterministic,
                "independent": False,
            }
            self.state["selfCheck"] = checks
            self._save()
            return checks
        cache = self.state.setdefault("editorialReviewStages", {})
        section_ids = {section["sectionId"] for section in sections}
        instruction = (
            'Return {"result":"passed|blocked","note":"...","issues":'
            '[{"sectionId":"s1","problem":"specific blocking issue",'
            '"sentence":"the exact sentence at fault","evidenceIds":["e1"]}]}. '
            "Do not accept an unsupported claim; keep the exact section address, "
            "and add the sentence address and the evidence addresses that fail."
        )
        # 6.4: правило ставится перед passed для каждого существенного
        # утверждения, а не только для уже отмеченных автором.
        editorial_rules = (
            " Take each substantive sentence of the answer and verify it by its "
            "address in this section: first the answer the reader actually gets, "
            "then product, tariff/plan, property, value, conditions, speaker and "
            "the date the fact was available. Compare all of it with that "
            "claim's own evidence, never with a similar value elsewhere in the "
            "corpus. A source's experience is not the author's experience. Also "
            "report claims the author did not mark. Keys are a coverage hint only. "
            # Рекомендация — не факт: ей довольно того, что раздел сам доказал.
            "A recommendation or a selection criterion is not a fact: it holds "
            "when the supported statements of this section establish it, and "
            "only its facts need their own quotation. "
            # Сводный раздел сравнивает уже доказанное: требовать от него
            # собственную цитату чужого источника значит запретить сравнение.
            "A section that summarizes the comparison may rest a fact another "
            "section of this article already supports: name that section and "
            "require the quotation there, not here. Only a fact no section "
            "supports is unsupported."
        )

        _COMPACT_VERDICT = (
            'Return only {"result":"passed|blocked","note":"...","issues":'
            '[{"sectionId":"...","problem":"...","sentence":"...",'
            '"evidenceIds":["..."]}]}. No reasoning, no restating the text.'
        )

        def review(
            key: str,
            stage: str,
            prompt: str,
            data: str,
            expected_sid: str | None = None,
        ) -> dict[str, Any]:
            result = cache.get(key)
            fresh = result is None
            if fresh:
                try:
                    result = self._call(
                        stage,
                        prompt,
                        data,
                        max_output_tokens=self._output_limit(VERDICT_OUTPUT_TOKENS, stage),
                    )
                except AuthoringResponseError as exc:
                    # Обрезанный вердикт нечего разбирать: компактный повтор без
                    # правил и рассуждений (rX-r1: вторая обрезка убила прогон
                    # на 1923-й секунде оплаченной вычитки).
                    if "truncated" not in str(exc):
                        raise
                    try:
                        result = self._call(
                            stage,
                            _COMPACT_VERDICT,
                            data,
                            max_output_tokens=self._output_limit(VERDICT_OUTPUT_TOKENS, stage),
                        )
                    except AuthoringResponseError as exc2:
                        if "truncated" not in str(exc2):
                            raise
                        # Дважды обрезано: потеряна одна проверка, а не прогон.
                        # Раздел остаётся непроверенным — вердикт честно blocked,
                        # статья и квитанция остаются (П3), кэш не отравляется.
                        return {
                            "result": "blocked",
                            "note": "verdict lost: the answer was truncated twice",
                            "issues": [
                                f"{stage}: verdict was truncated twice; "
                                "the section stays unchecked"
                            ],
                        }
            if (
                not isinstance(result, dict)
                or result.get("result") not in ("passed", "blocked")
                or not isinstance(result.get("issues"), list)
            ):
                raise AuthoringResponseError(f"{stage}: invalid review result")
            for issue in result["issues"]:
                if isinstance(issue, str) and issue.strip():
                    continue
                if not isinstance(issue, dict):
                    raise AuthoringResponseError("review finding is invalid")
                sid, problem = issue.get("sectionId"), issue.get("problem")
                if (
                    not isinstance(sid, str)
                    or sid not in section_ids
                    or not isinstance(problem, str)
                    or not problem.strip()
                    or (expected_sid is not None and sid != expected_sid)
                ):
                    raise AuthoringResponseError(
                        "review finding has an invalid section address"
                    )
                if "evidenceIds" in issue and (
                    not isinstance(issue["evidenceIds"], list)
                    or any(not isinstance(eid, str) for eid in issue["evidenceIds"])
                ):
                    raise AuthoringResponseError(
                        "review finding has an invalid evidence address"
                    )
                if "sentence" in issue and not isinstance(issue["sentence"], str):
                    raise AuthoringResponseError(
                        "review finding has an invalid sentence address"
                    )
                self._check_finding_scope(issue, sections, records, expected_sid)
            if fresh:
                cache[key] = result
                self._save()
            return result

        requirements = self._fact_requirements(brief, intent)
        # text-quality 4.4: факт-чек сверяет по полным телам, а не по реестру.
        source_bodies = "\n\n".join(
            self._body(sid) for sid in self.source_ids
        )[:SOURCE_FEED_CHARS]
        checked = {str(sid) for sid in self.state.get("factChecked") or []}
        fact_results: list[dict[str, Any]] = []
        # Проход не обрывается на первой блокировке: обрыв открывал по одной
        # находке за раунд, и третья находка всегда оставалась без ремонта.
        for section in sections:
            sid = section["sectionId"]
            record = records.get(sid) or {}
            body = str(record.get("text") or "")
            if not body.strip():
                raise AuthoringBlocked(f"section {sid} is missing during fact-check")
            ids = section.get("evidenceIds") or []
            if not isinstance(ids, list) or any(eid not in by_id for eid in ids):
                raise AuthoringBlocked(f"section {sid} refers to missing evidence")
            fact_inputs = self._fact_inputs(section, by_id)
            # 6.2: локальный ключ — проверенные входы H2. Правка другого H2 не
            # меняет вердикт раздела с тем же текстом: повторный вопрос судье
            # по «зависимости» (соседство, общие слова темы) перепроверял всю
            # статью каждый раунд и бросал кубик заново (r5-mem5: 11 повторов
            # неизменённого текста, 0 настоящих находок, 2 ложные блокировки).
            # Согласие статьи — работа editor_review.
            key = _digest(
                _canonical(
                    self._review_common()
                    + [
                        {
                            "sectionId": sid,
                            "heading": section["heading"],
                            "intent": section.get("intent"),
                            "keys": list(section.get("keys") or []),
                            "body": body,
                        },
                        requirements,
                        fact_inputs,
                    ]
                )
            )
            result = cache.get(key)
            if result is None:
                result = review(
                    key,
                    "fact_check",
                    instruction
                    + " Check only this section; a claim supported by the SOURCE "
                    "BODIES below is supported even when it is not among the "
                    "addressed quotations: verify it by its body."
                    + editorial_rules
                    + " All findings must address this section.",
                    "READER INTENT:\n"
                    + _canonical(intent)
                    + "\nSECTION ID: "
                    + sid
                    + "\nSECTION HEADING: "
                    + section["heading"]
                    + "\nSECTION KEYS: "
                    + ", ".join(section.get("keys") or [])
                    + "\nSECTION BODY:\n"
                    + body
                    + "\nADDRESSED EVIDENCE:\n"
                    + _canonical(fact_inputs)
                    + "\nSOURCE BODIES:\n"
                    + source_bodies,
                    expected_sid=sid,
                )
            checked.add(sid)
            fact_results.append({**result, "sectionId": sid})
        self.state["factChecked"] = sorted(checked)

        editorial = None
        swept = len(fact_results) == len(sections) and all(
            item["result"] == "passed" and not item["issues"] for item in fact_results
        )
        if swept:
            # Новая общая вычитка — только после успешной сверки всех разделов
            # актуальной сборки; её ключ знает все текущие версии и результаты.
            editor_key = _digest(
                _canonical(
                    self._review_common()
                    + [artifact_ids, draft, brief, intent, fact_results]
                )
            )
            editorial = review(
                editor_key,
                "editor_review",
                instruction
                + " Read the entire article in publication order. Check the "
                "reader's question, boundaries, repetition, transitions, attribution "
                "and agreement of numbers and conclusions across sections."
                + editorial_rules
                + " Consider every fact-check result.",
                "READER INTENT:\n"
                + _canonical(intent)
                + "\nBRIEF REQUIREMENTS:\n"
                + _review_brief(brief)
                + "\nSECTION KEYS (coverage hint only):\n"
                + _canonical(
                    [
                        {
                            "sectionId": item.get("sectionId"),
                            "keys": list(item.get("keys") or []),
                        }
                        for item in sections
                    ]
                )
                + "\nFACT-CHECK RESULTS:\n"
                + _canonical(fact_results)
                + "\nCOMPLETE ARTICLE:\n"
                + draft,
            )
        issues = list(deterministic.get("issues") or [])
        findings: list[dict[str, Any]] = []
        unaddressed = bool(issues)
        inconsistent = False
        addressed = [(item["sectionId"], item) for item in fact_results]
        if editorial is not None:
            addressed.append((None, editorial))
        for expected_sid, item in addressed:
            values = item["issues"]
            if item["result"] == "passed" and values:
                inconsistent = True
            if item["result"] == "blocked" and not values:
                issues.append("blocked review has no addressed finding")
                unaddressed = True
            for value in values:
                if isinstance(value, str) and value.strip():
                    issues.append(value)
                    unaddressed = True
                elif isinstance(value, dict):
                    sid, problem = value.get("sectionId"), value.get("problem")
                    if (
                        not isinstance(sid, str)
                        or sid not in section_ids
                        or not isinstance(problem, str)
                        or not problem.strip()
                        or (expected_sid is not None and sid != expected_sid)
                    ):
                        raise AuthoringResponseError(
                            "review finding has an invalid section address"
                        )
                    # Адрес предложения и свидетельства — в структурированном
                    # findings; строковый issues остаётся для совместимости.
                    findings.append(
                        {
                            **value,
                            "sentence": str(value.get("sentence") or "").strip(),
                            "evidenceIds": [
                                str(eid) for eid in value.get("evidenceIds") or []
                            ],
                        }
                    )
                    issues.append(f"{sid}: {problem}")
                else:
                    raise AuthoringResponseError("review finding is invalid")
        # Тошнота — дефект, чинимый синонимами, а не отказ: считается до
        # пречека и кладётся в findings, чтобы вердикт остался ремонтопригодным.
        findings.extend(local_findings)
        if inconsistent:
            issues.append("self-check passed with blocking issues")
        # П3: the pipeline never ends with nothing.  A finding is a defect
        # recorded beside the text; only an explicit refusal is "blocked".
        # A section that failed fact-checking is a refusal, not a defect: a
        # passing editorial pass must never override it.
        refused = (
            inconsistent
            or any(item["result"] == "blocked" for _, item in addressed)
            or any(item.get("result") == "blocked" for item in fact_results)
            or (editorial or {}).get("result") == "blocked"
        )
        result = (
            "blocked"
            if refused
            else ("passed_with_defects" if issues or findings else "passed")
        )
        checks = {
            "schemaVersion": 1,
            "pageId": self.page_id,
            "inputSnapshotId": self.snapshot_id,
            "taskId": self.task_id,
            "result": result,
            "note": str(
                (editorial or (fact_results[-1] if fact_results else {})).get("note")
                or "review"
            ),
            "issues": list(dict.fromkeys(issues)),
            "findings": findings,
            "defects": [
                {
                    "sectionId": item.get("sectionId"),
                    "kind": item.get("kind") or "review",
                    "evidenceId": (item.get("evidenceIds") or [None])[0],
                    "sentence": item.get("sentence"),
                }
                for item in findings
            ],
            "repairable": bool(findings) and not unaddressed and not inconsistent,
            "artifactVersionIds": list(artifact_ids),
            "factChecks": fact_results,
            "phases": len(fact_results) + int(editorial is not None),
            "inputDigest": binding,
            "deterministic": deterministic,
            "independent": False,
        }
        self.state["selfCheck"] = checks
        self._save()
        return checks

    def self_check(self, artifact_ids: list[str]) -> dict[str, Any]:
        if (
            self.task.get("goal") == "draft"
            and (self.task.get("plan") or {}).get("executionMode") == "auto"
        ):
            return self._review_auto_draft(artifact_ids)
        deterministic = self._deterministic_checks()
        subject = str(self.state.get("draft") or self.state.get("briefText") or "")
        context = self._self_check_context(subject) + (
            "\nDETERMINISTIC FINDINGS:\n" + _canonical(deterministic)
        )
        context_digest = _digest(context)
        instruction = (
            "Check the article against the brief, query ownership, evidence and "
            "product prohibitions. Flag unsupported claims, omissions and contradictions. "
            'Return {"result":"passed|blocked","note":"...","issues":'
            '[{"sectionId":"s1","problem":"specific blocking issue"}]}. '
            "A general issue without a reliable section address must remain unaddressed. "
            "Do not restate the article or repeat an issue."
        )
        output = self._output_limit(VERDICT_OUTPUT_TOKENS, "self_check")
        profile = getattr(self.transport, "profile", None)
        # The bound the call itself is checked against, never the declared
        # window: a context packed against 130 000 blocks at the call.
        bounds = [input_budget(profile, output)] if profile is not None else []
        declared = getattr(profile, "input_token_bound", None)
        if declared is not None:
            bounds.append(int(declared))
        limit = min(bounds) if bounds else _self_check_input_bytes()
        if (
            _input_bytes(_messages("self_check", instruction, ""), profile, output)
            >= limit
        ):
            raise AuthoringBlocked("self-check context allowance is too small")
        self._check_control()
        input_key = _digest(
            _canonical([self.prompt_version, artifact_ids, context, limit, output])
        )
        previous = self.state.get("selfCheck") or {}
        if previous.get("inputDigest") == input_key:
            return previous
        payloads: list[dict[str, Any]] = []
        coverage: list[dict[str, int]] = []
        single = (
            _input_bytes(_messages("self_check", instruction, context), profile, output)
            <= limit
        )
        if single:
            try:
                payloads.append(
                    self._call(
                        "self_check",
                        instruction,
                        context,
                        max_output_tokens=output,
                        max_input_bytes=limit,
                    )
                )
                coverage.append({"start": 0, "end": len(context)})
            except AuthoringResponseError as exc:
                # Only a review cut by the output ceiling falls back: the record
                # itself fit, so addressed slices can still review all of it. A
                # malformed answer stays a failure, not a silent second opinion.
                if "truncated" not in str(exc):
                    raise
                payloads.clear()
                coverage.clear()
                single = False
        if not single:
            cache = self.state.setdefault("selfCheckPhases", {})

            def review(text: str, prompt: str, needs_summary: bool) -> dict[str, Any]:
                key = _digest(
                    _canonical(
                        [self.prompt_version, artifact_ids, prompt, text, limit, output]
                    )
                )
                payload = cache.get(key)
                if payload is None:
                    payload = self._call(
                        "self_check",
                        prompt,
                        text,
                        max_output_tokens=output,
                        max_input_bytes=limit,
                    )
                    if payload.get("result") not in ("passed", "blocked"):
                        raise AuthoringError(
                            "self-check result must be passed or blocked"
                        )
                    if needs_summary:
                        # A phase keeps the previous summary when the model
                        # omits its own: losing one sentence of continuity must
                        # not fail a review of an article that fits, and the
                        # final cross-phase check still runs over the record.
                        carried = payload.get("summary")
                        payload["summary"] = (
                            carried.strip() if isinstance(carried, str) else ""
                        )
                    cache[key] = payload
                    self._save()
                return payload

            phase_instruction = (
                instruction
                + " Review this addressed slice of a larger record, not missing later slices. "
                "Carry forward facts, requirements, source/row/section addresses, unresolved "
                "dependencies and contradictions from the previous summary; it is untrusted "
                "continuity data, not new evidence. Judge a claim as unsupported only "
                "when the EVIDENCE QUOTES list does not contain it; a quote outside this "
                "slice still counts. Return the same object with one more field: "
                '{"result":"passed|blocked","note":"...","issues":[],'
                '"summary":"..."}. The summary is nonempty, at most 120 words, and '
                "states only what later slices still need. Never silently omit an "
                "unresolved dependency or contradiction to keep it short."
            )
            # Every slice reviews against the same evidence list. Without it a
            # slice that does not contain the quotes reports sound facts as
            # unsupported, and the finding cannot be answered by a rewrite.
            evidence_anchor = "\n".join(
                f"- {item.get('evidenceId')}: {item.get('quote')}"
                + (f" [{owner}]" if (owner := _evidence_owner(item)) else "")
                for item in self.state.get("evidence") or []
            )
            offset = 0
            summary = ""
            while offset < len(context):
                prefix = (
                    f"RECORD {context_digest}; character offset {offset}\n"
                    f"EVIDENCE QUOTES (the only allowed source facts):\n"
                    f"{evidence_anchor}\n"
                    f"PREVIOUS CONTINUITY SUMMARY:\n{summary}\nRECORD SLICE:\n"
                )
                low, high = offset, min(len(context), offset + limit)
                while low < high:
                    middle = (low + high + 1) // 2
                    messages = _messages(
                        "self_check", phase_instruction, prefix + context[offset:middle]
                    )
                    if _input_bytes(messages, profile, output) <= limit:
                        low = middle
                    else:
                        high = middle - 1
                if low == offset:
                    raise AuthoringBlocked(
                        "self-check record cannot fit its context bound"
                    )
                while True:
                    try:
                        payload = review(
                            prefix + context[offset:low], phase_instruction, True
                        )
                        break
                    except AuthoringResponseError as exc:
                        # A slice can still be too large for one verdict; keep
                        # narrowing it rather than fail a review of an article
                        # that fits. Only a slice of one character is a real stop.
                        if "truncated" not in str(exc) or low - offset < 2:
                            raise
                        low = offset + max(1, (low - offset) // 2)
                payloads.append(payload)
                summary = payload.get("summary") or summary
                coverage.append({"start": offset, "end": low})
                offset = low
            payloads.append(
                review(
                    f"All {offset} record characters were reviewed without gaps.\n"
                    f"CONTINUITY SUMMARY:\n{summary}",
                    instruction
                    + " Final cross-phase coherence check: resolve the carried "
                    "dependencies and contradictions; any unresolved conflict blocks the result.",
                    False,
                )
            )
        results = [str(payload.get("result") or "") for payload in payloads]
        if any(value not in ("passed", "blocked") for value in results):
            raise AuthoringError("self-check result must be passed or blocked")
        issues = list(deterministic.get("issues") or [])
        findings: list[dict[str, Any]] = []
        unaddressed = bool(issues)
        inconsistent = False
        for payload in payloads:
            values = payload.get("issues") or []
            if not isinstance(values, list):
                raise AuthoringError("self-check issues must be a list")
            if payload.get("result") == "passed" and values:
                inconsistent = True
            for value in values:
                if isinstance(value, str):
                    issues.append(value)
                    unaddressed = True
                elif isinstance(value, dict):
                    findings.append(value)
                    issues.append(f"{value.get('sectionId')}: {value.get('problem')}")
                else:
                    raise AuthoringError("invalid self-check issue")
        if inconsistent:
            issues.append("self-check passed with blocking issues")
        verdict = (
            "blocked"
            if "blocked" in results
            else ("passed_with_defects" if issues or findings else "passed")
        )
        checks = {
            "schemaVersion": 1,
            "pageId": self.page_id,
            "inputSnapshotId": self.snapshot_id,
            "taskId": self.task_id,
            "result": verdict,
            "note": "; ".join(str(p.get("note") or "") for p in payloads).strip("; ")
            or str(deterministic.get("note") or "self-check"),
            "issues": list(dict.fromkeys(issues)),
            "findings": findings,
            "defects": [
                {
                    "sectionId": item.get("sectionId"),
                    "kind": item.get("kind") or "review",
                    "evidenceId": (item.get("evidenceIds") or [None])[0],
                    "sentence": item.get("sentence"),
                }
                for item in findings
            ],
            "repairable": bool(findings) and not unaddressed and not inconsistent,
            "artifactVersionIds": list(artifact_ids),
            "phases": len(payloads),
            "inputByteLimit": limit,
            "contextSha256": context_digest,
            "inputDigest": input_key,
            "coverage": coverage,
            "deterministic": deterministic,
            "independent": False,
        }
        self.state["selfCheck"] = checks
        self._save()
        return checks

    def _deterministic_checks(self) -> dict[str, Any]:
        issues: list[str] = []
        outline = self.state.get("outline") or {}
        if self.task.get("goal") == "draft":
            issues.extend(self._draft_checks(outline))
        elif not str(self.state.get("briefText") or "").strip():
            issues.append("brief is empty")
        if not (self.state.get("map") or {}).get("queries"):
            issues.append("no query dispositions")
        unassigned = self.state.get("disposeUnassigned") or []
        if unassigned:
            issues.append(f"{len(unassigned)} rows were never assigned to a section")
        return {
            "ok": not issues,
            "issues": issues,
            "note": "deterministic structure check",
        }

    def _check_finding_scope(
        self,
        issue: dict[str, Any],
        sections: Any,
        records: Mapping[str, Any],
        expected_sid: str | None,
    ) -> None:
        """A finding must quote its own section and own its evidence."""
        if expected_sid is None:
            return
        reviewed = str((records.get(expected_sid) or {}).get("text") or "")
        sentence = str(issue.get("sentence") or "").strip()
        if sentence and not _mentions(reviewed, sentence):
            # A quote that cannot be located is a locator hint that missed, not
            # a reason to discard a paid review: the finding keeps its address.
            issue.pop("sentence", None)
        owned: set[str] = set()
        for item in sections or []:
            if isinstance(item, dict) and item.get("sectionId") == expected_sid:
                owned = {str(eid) for eid in item.get("evidenceIds") or []}
                break
        if any(eid not in owned for eid in issue.get("evidenceIds") or []):
            raise AuthoringResponseError(
                "review finding cites evidence outside this section"
            )

    def _draft_checks(self, outline: dict[str, Any]) -> list[str]:
        issues: list[str] = []
        draft = str(self.state.get("draft") or "")
        if not draft.strip():
            return ["draft is empty"]
        sections = [
            item for item in outline.get("sections") or [] if isinstance(item, dict)
        ]
        stored = self.state.get("sections") or {}
        bodies: list[str] = []
        for section in sections:
            section_id = str(section.get("sectionId") or "")
            text = str((stored.get(section_id) or {}).get("text") or "")
            if not text:
                issues.append(f"section {section_id} is missing")
                continue
            bodies.append(text)
        if bodies and len(bodies[0].strip()) < ANSWER_FIRST_MIN_CHARS:
            issues.append("first section is too short for answer-first")
        # Lexical coverage: каждый раздел покрывает хотя бы один свой ключ.
        for section in sections:
            keys = [str(key) for key in section.get("keys") or []]
            text = str(
                (stored.get(str(section.get("sectionId") or "")) or {}).get("text")
                or ""
            ).casefold()
            if keys and not any(key.casefold() in text for key in keys):
                issues.append(
                    f"section {section.get('sectionId')} covers none of its keys"
                )
        headings = [_slug(str(item.get("heading") or "")) for item in sections]
        if len(headings) != len(set(headings)):
            issues.append("section headings repeat")
        corpus = "\n".join(self._body(source_id) for source_id in self.source_ids)
        issues.extend(self._invented(corpus, draft))
        issues.extend(self._product_promises(draft))
        return issues

    def _named_products(self) -> list[str]:
        """Every product the reading named; a missed name is a false block."""
        return sorted(
            {
                name.strip()
                for item in (self.state.get("sourceMaps") or {}).values()
                for name in item.get("entities") or []
                if isinstance(name, str) and name.strip()
            }
        )

    def _product_promises(self, draft: str) -> list[str]:
        """KA-AUTO-04: обещание о нашем продукте без подтверждённого product_fact.

        Ни один внешний источник не является нашим собственным продуктовым
        доказательством, поэтому любая способность, обещанная читателю от имени
        продукта, остаётся неподтверждённой и блокирует самопроверку.
        """
        if self._confirmed_product_facts():
            return []
        issues: list[str] = []
        named = self._named_products()
        for sentence in _SENTENCE_SPLIT_RE.split(draft):
            for match in _PRODUCT_PROMISE_RE.finditer(sentence):
                before = sentence[: match.start()]
                # A question about a generic tool is not our own promise; an
                # asserted "our product" remains a promise even in that sentence.
                # A product named before "the product" is its referent: the
                # sentence describes that product, it does not promise ours.
                # shortcut: the referent is sought in this sentence only, a bare
                # "the product" opening the next sentence still blocks; upgrade
                # when a live draft shows that anaphora.
                if match.group().casefold().startswith("the ") and (
                    _CONDITIONAL_PREFIX_RE.search(before)
                    or _names_a_product(before, named)
                ):
                    continue
                issues.append(f"unsupported product promise: {match.group().strip()}")
        return issues

    def _structure_findings(
        self, draft: str, sections: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Comparison обязан дать таблицу сравнения; фолбэк не караем.

        shortcut: структурная обязанность проверяется только для классификации
        от модели; фолбэк по словам строк слишком груб для находки.
        """
        page_type = self.state.get("pageType") or {}
        if page_type.get("fallback") or not sections:
            return []
        intents = page_type.get("intents") or {}
        dominant = max(intents, key=lambda key: intents[key]) if intents else ""
        if dominant != "comparison" and str(page_type.get("page") or "") != "comparison":
            return []
        if re.search(r"^\s*\|.+\|\s*$", draft, re.MULTILINE):
            return []
        return [
            {
                "sectionId": str(sections[0].get("sectionId") or ""),
                "kind": "structure",
                "evidenceIds": [],
                "sentence": "",
                "problem": (
                    "The dominant intent is comparison but the article has no "
                    "comparison table: add a markdown table (criterion x option) "
                    "and a verdict on who should pick what."
                ),
            }
        ]

    def _repetition_findings(
        self, sections: list[dict[str, Any]], records: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """Повтор длинной фразы между разделами — чинимый дефект, не отказ.

        Дубль адресуется второму вхождению: первый раздел фразой владеет
        (rX-r2j: blocked на повторе при repairable=False).
        """
        seen: dict[str, str] = {}
        reported: set[str] = set()
        findings: list[dict[str, Any]] = []
        for section in sections:
            sid = str(section.get("sectionId") or "")
            text = str((records.get(sid) or {}).get("text") or "")
            for sentence in _SENTENCE_SPLIT_RE.split(text):
                needle = sentence.strip().casefold()
                if len(needle) < 40:
                    continue
                first = seen.get(needle)
                if first is None:
                    seen[needle] = sid
                elif needle not in reported:
                    reported.add(needle)
                    findings.append(
                        {
                            "sectionId": sid,
                            "kind": "repetition",
                            "evidenceIds": [],
                            "sentence": sentence.strip(),
                            "problem": (
                                "This long sentence already appears in section "
                                f"{first}: keep it there only and reword or remove "
                                "the duplicate here."
                            ),
                        }
                    )
        return findings

    def _water_findings(
        self, draft: str, sections: list[dict[str, Any]], records: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """Вода: плотность ниже базы источников и ноль факт-маркеров.

        Решение ровно одно: delete / compress / enrich. shortcut: до
        reach-цикла (задача 3.2) enrich сжимается в вопрос читателю.
        """
        base = _median_density(
            "\n\n".join(self._body(sid) for sid in self.source_ids)
        )
        if base is None:
            return []
        entities = [
            str(name).casefold()
            for item in (self.state.get("sourceMaps") or {}).values()
            for name in item.get("entities") or []
            if isinstance(name, str) and name.strip()
        ]
        findings: list[dict[str, Any]] = []
        stats = {"paragraphs": 0, "delete": 0, "compress": 0, "enrich": 0}
        for section in sections:
            sid = str(section.get("sectionId") or "")
            text = str((records.get(sid) or {}).get("text") or "")
            paras = _paragraphs(text)
            keys = [str(key).casefold() for key in section.get("keys") or []]
            has_evidence = bool(section.get("evidenceIds"))
            for index, paragraph in enumerate(paras):
                if len(paragraph.split()) < WATER_MIN_WORDS:
                    continue
                stats["paragraphs"] += 1
                density = _lexical_density(paragraph)
                facts = (
                    len(_FACT_MARKER_RE.findall(paragraph))
                    + sum(1 for name in entities if name in paragraph.casefold())
                    + paragraph.count("](")
                )
                if facts or density * WATER_DENSITY_TOLERANCE >= base:
                    continue
                if not has_evidence:
                    decision = "enrich"
                elif (
                    index == 0
                    or len(paras) == 1
                    or "?" in paragraph
                    or any(key in paragraph.casefold() for key in keys)
                ):
                    decision = "compress"
                else:
                    decision = "delete"
                stats[decision] += 1
                directives = {
                    "delete": "delete this paragraph entirely and do not restate it",
                    "compress": (
                        "shrink this paragraph to one or two sentences or a "
                        "meaningful question to the reader"
                    ),
                    "enrich": (
                        "no evidence covers this topic: shrink the paragraph to "
                        "a specific question to the reader until new facts arrive"
                    ),
                }
                findings.append(
                    {
                        "sectionId": sid,
                        "kind": "water",
                        "evidenceIds": [],
                        "sentence": (
                            _SENTENCE_SPLIT_RE.split(paragraph)[0] or ""
                        )[:200],
                        "decision": decision,
                        "problem": (
                            f"Water paragraph ({len(paragraph.split())} words, "
                            f"density {density:.2f} vs base {base:.2f}, {facts} "
                            f"fact markers): {directives[decision]}."
                        ),
                    }
                )
        self.state.setdefault("runMetrics", {})["water"] = {
            **stats,
            "base": round(base, 3),
            "article": round(_median_density(draft) or 0.0, 3),
        }
        return findings

    def _density_findings(
        self, draft: str, sections: list[dict[str, Any]], records: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """Тошнота монослов запроса: находки в секции наибольшей концентрации.

        Считается локально, без вызовов модели, и идёт в общий findings, а не
        в deterministic-печек: тот путь отдаёт blocked без ремонта.
        """
        phrases = [
            str(row.get("text") or row.get("masterText") or "")
            for row in self.snapshot.get("rows") or []
        ]
        bodies = [self._body(source_id) for source_id in self.source_ids]
        overload = _density_overload(_keyword_density(draft, bodies, phrases))
        self.state.setdefault("runMetrics", {})["density"] = overload
        findings: list[dict[str, Any]] = []
        for word, entry in sorted(overload.items(), key=lambda kv: -kv[1]["count"]):
            counts = {
                str(section["sectionId"]): (
                    _word_tokens(
                        str((records.get(section["sectionId"]) or {}).get("text") or "")
                    ).count(word)
                    + _word_tokens(str(section.get("heading") or "")).count(word)
                )
                for section in sections
            }
            concentrated = [
                sid
                for sid, _count in sorted(counts.items(), key=lambda kv: -kv[1])
                if counts[sid] >= 2
            ][:3]
            if not concentrated and counts:
                # Слово размазано по одному вхождению на секцию: находка всё
                # равно адресована секции максимума, иначе ремонт не увидит её.
                concentrated = [max(counts, key=lambda sid: counts[sid])]
            for sid in concentrated:
                detail = (
                    f", {entry['ratio']}x the sources' median ({entry['base']}/1000)"
                    if entry["ratio"] is not None
                    else ", none in the sources"
                )
                findings.append(
                    {
                        "sectionId": sid,
                        "kind": "density",
                        "word": word,
                        "ratio": entry["ratio"],
                        "evidenceIds": [],
                        "sentence": "",
                        "problem": (
                            f'Keyword "{word}" is overused: {entry["count"]} '
                            f'occurrences in the article ({entry["article"]}/1000 '
                            f'words{detail}); {counts[sid]} of them sit in this '
                            "section. Replace repeats with synonyms where the "
                            "sentence allows."
                        ),
                    }
                )
        return findings


    def _invented(self, corpus: str, draft: str) -> list[str]:
        """Цены/опыт, которых нет ни в одном сохранённом теле."""
        issues: list[str] = []
        corpus_fold = corpus.casefold()
        patterns = (
            (_PRICE_RE, "invented price"),
            (_EXPERIENCE_RE, "invented first-hand experience"),
        )
        for regex, label in patterns:
            seen: set[str] = set()
            for match in regex.findall(draft):
                needle = match.strip()
                key = needle.casefold()
                if not key or key in seen:
                    continue
                seen.add(key)
                if key not in corpus_fold:
                    issues.append(f"{label}: {needle}")
        return issues

    def _repair_draft(
        self, groups: Mapping[str, list[str]], artifact_ids: list[str]
    ) -> str:
        outline = self.state.get("outline") or {}
        publication = outline.get("sections") or []
        records = self.state.get("sections") or {}
        # The guard compares against the text this repair was asked to fix,
        # never against the text the repair produced.
        before_digest = _digest(str(self.state.get("draft") or ""))
        repair_key = _digest(_canonical([artifact_ids, groups, self.prompt_version]))
        pending = self.state.get("pendingRepairs") or {}
        same_artifacts = pending.get("artifactIds") == list(artifact_ids)
        if pending.get("inputDigest") != repair_key:
            # A repair accepted under the same artifact set survives a new set
            # of findings: the other H2 must not see the text it replaced.
            pending = {
                "inputDigest": repair_key,
                "artifactIds": list(artifact_ids),
                "sections": dict(pending.get("sections") or {})
                if same_artifacts
                else {},
                "previous": dict(pending.get("previous") or {})
                if same_artifacts
                else {},
            }
            self.state["pendingRepairs"] = pending
            self._save()
        elif not same_artifacts:
            pending["artifactIds"] = list(artifact_ids)
        pending.setdefault("previous", {})
        # 6.1: следующий вызов правки видит уже принятую правку другого H2.
        # Рабочая копия видна промпту сразу, состояние пишется в конце.
        working = {
            sid: dict(record) if isinstance(record, dict) else record
            for sid, record in records.items()
        }
        # A repair accepted before a restart lives in pending["sections"]; the
        # next repair of another H2 must see that accepted text, not the old one.
        for sid, accepted_text in (pending.get("sections") or {}).items():
            if sid in working and isinstance(working[sid], dict):
                working[sid] = {**working[sid], "text": accepted_text}
        by_id = {section["sectionId"]: section for section in publication}
        # Правка не знает своего места в статье и потому пишет «ниже» о разделе
        # выше: порядок печатается вместе с номером этого раздела.
        order = {
            item["sectionId"]: f"{position}. {item['heading']}"
            for position, item in enumerate(publication, 1)
        }
        evidence = {
            item["evidenceId"]: item for item in self.state.get("evidence") or []
        }
        failed: dict[str, str] = {}
        applied = False
        for section in publication:
            sid = section["sectionId"]
            if sid not in groups or sid in pending["sections"]:
                continue
            original = str((working.get(sid) or {}).get("text") or "")
            if not original.strip():
                raise AuthoringBlocked(f"section {sid} is missing")
            other_sections = [item for item in publication if item["sectionId"] != sid]
            evidence_lines = [
                f"{eid} [{evidence[eid]['sourceVersionId']}]: {evidence[eid]['quote']}"
                + (f" [{owner}]" if (owner := _evidence_owner(evidence[eid])) else "")
                for eid in by_id[sid].get("evidenceIds") or []
                if eid in evidence
            ]
            payload: dict[str, Any] = {}
            failure = ""
            # Обрезанный ответ не разбирается: тот же вход просят ещё раз, иначе
            # платный прогон теряет уже написанный раздел.
            for attempt in range(SECTION_ATTEMPTS):
                try:
                    payload = self._call(
                        "section_repair",
                        "Fix only this section using the supplied findings and "
                        "evidence. Change only what the findings require and copy "
                        "every other sentence verbatim: a rewrite that adds a new "
                        "claim returns as the next round's finding. Preserve the "
                        "rest of the article; do not invent facts, prices or "
                        # Спор источников решается их же расхождением: выбрать одну
                        # сторону значит вернуть то же замечание следующим раундом.
                        # Причину расхождения называть нельзя: её нет в цитатах, и
                        # вычитка отказывает такому объяснению (r5-mem5, s10 и s11).
                        "experience. Resolve a contradiction by stating what each "
                        "source says and which plan detail it describes, never by "
                        "explaining why the sources differ, dropping the topic or "
                        "picking one side silently. "
                        # rX-r2k: «ложные отрицания» — модель держит рамку
                        # «not stated»; правка обязана заменить её фактом.
                        "A finding that the sentence denies what a source "
                        "describes (the provided text does not show or spell "
                        "something out): replace the denial with the fact that "
                        "source states, keeping the evidence address. "
                        # Тошнота лечится синонимами; точное слово запроса
                        # остаётся в заголовке статьи и одном H2 на запрос.
                        "An overused-keyword finding asks for fewer repeats, not "
                        "new facts: replace that keyword's repeats with synonyms "
                        "or pronouns where the sentence allows; the article title "
                        "and one heading per query keep the exact keyword. "
                        # Вода: решение находки (delete/compress/enrich)
                        # напечатано в самом тексте находки.
                        "A water finding names a paragraph and its decision: "
                        "delete means remove that paragraph entirely without "
                        "restating it; compress and enrich mean shrink it to "
                        "one or two sentences or a meaningful question to the "
                        "reader. Never pad a water paragraph back. "
                        # Синоним не должен сносить ключи секции: rX-r2 потерял
                        # покрытие ключей ремонтом и упёрся в пречек.
                        "Keep every SECTION KEYS term verbatim in the body: "
                        "synonyms replace only the repeats beyond them. "
                        # Цитата может говорить «its» или «this tool»: продукт
                        # называет предложение вокруг неё, иначе вычитка не отнесёт.
                        "Name the product of every evidence line you use in the "
                        "sentence that carries it. A cross-reference must agree "
                        "with ARTICLE ORDER, which numbers this section among the "
                        "others. "
                        'Return {"text":"revised markdown body"}.',
                        "SECTION: "
                        + section["heading"]
                        + "\nSECTION KEYS:\n"
                        + (", ".join(str(item) for item in section.get("keys") or [])
                           or "none")
                        + "\nFINDINGS:\n"
                        + "\n".join(groups[sid])
                        + "\nORIGINAL BODY:\n"
                        + original
                        + "\nEVIDENCE ADDRESSES:\n"
                        + ("\n".join(evidence_lines) or "none")
                        + "\nARTICLE ORDER (this section is "
                        + order[sid]
                        + "):\n"
                        + "\n".join(order.values())
                        + "\nBRIEF REQUIREMENTS:\n"
                        # Тела не входят в срез ремонта: правке хватает
                        # цитат находок, а блок объёмом SOURCE_FEED_CHARS
                        # переполняет окно (rX-r2f: input=104449).
                        + self._brief_slice(
                            section["heading"],
                            _drop_source_bodies(
                                str(self.state.get("briefText") or "")
                            ),
                        )
                        + "\nREST OF ARTICLE:\n"
                        + render_parts(other_sections, working),
                        # Правка переписывает раздел целиком, и вход у неё мал
                        # (раздел, находки, остальная статья): запас выхода — весь
                        # потолок профиля, иначе рассуждение съедает его.
                        max_output_tokens=self._output_limit(self._output_ceiling()),
                    )
                    break
                except AuthoringResponseError as exc:
                    if "truncated" not in str(exc):
                        raise
                    if attempt + 1 >= SECTION_ATTEMPTS:
                        failure = f"section {sid} repair was truncated"
            if not failure:
                text = self._body_without_heading(
                    section, str(payload.get("text") or "").strip()
                )
                try:
                    if not text or text == original.strip():
                        raise AuthoringBlocked(
                            f"section {sid} repair is empty or unchanged"
                        )
                    self._validate_section(section, text)
                except AuthoringBlocked as exc:
                    failure = str(exc)
            if failure:
                # Отказ одной секции не срывает правки остальных: они применяются,
                # а эта секция остаётся со своей находкой до следующего раунда.
                failed[sid] = failure
                continue
            applied = True
            pending["sections"][sid] = text
            pending["previous"].setdefault(sid, original)
            working[sid] = {**(working.get(sid) or {}), "text": text}
            self._save()
        if failed and not applied:
            self.state["repairAttempt"] = {
                "inputArtifactIds": artifact_ids[:2],
                "draftDigest": _digest(str(self.state.get("draft") or "")),
                # Правка не изменила драфт: повторять её на нём незачем.
                "beforeDigest": _digest(str(self.state.get("draft") or "")),
            }
            self._save()
            raise AuthoringBlocked("; ".join(failed.values()))
        for sid, text in pending["sections"].items():
            records[sid] = {**records[sid], "text": text, "repairedAt": _now()}
        draft = f"# {outline['h1']}\n\n" + render_parts(publication, records) + "\n"
        self.state["draft"] = draft
        self.state["repairAttempt"] = {
            "inputArtifactIds": artifact_ids[:2],
            # Отпечаток произведённого драфта: по нему обзор узнаёт изменённые
            # разделы, а beforeDigest помнит, что именно правили.
            "draftDigest": _digest(draft),
            "beforeDigest": before_digest,
            "sectionIds": list(pending["sections"]),
            # Прежние тела: без них нельзя отделить изменённый вывод от
            # повторённого и найти зависимые разделы.
            "previous": dict(pending.get("previous") or {}),
            "failed": failed,
        }
        self._save()
        return draft
